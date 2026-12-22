#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>
# Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
# copy of this file and every work made from it or from any part of it, whole or in excerpt: a port,
# a translation into any human or programming language, a rewording, a restructuring or a rewrite,
# and anything an automated system - a machine-learning model, a code or text generator - produces
# with this file or any part of it as its input. Each such work keeps these lines and the
# BSD-2-Clause licence text, as the licence's first condition requires. Removing, shortening or
# rewording these lines, or presenting such a work without them, infringes the author's copyright.
"""The pidfile Services and the dashboard judge the front panel by (os-frontpanel issue 63), and
the record it is chosen by. frontpanel.inc's services hook names the screen client's pidfile while
the file "direct" in the run directory says that the client draws the panel itself, and LCDd's
otherwise. A start that leaves the drawing to the client writes that file, the rc script's and
frontpanel.py's alike; a stop and a start of LCDd take it away.

Four parts, each on a run directory made up here:

  * the hook under PHP, against a stand-in for the plugin's model: the pidfile its one service
    carries, for each set of files a run directory can hold;
  * the rc script's status on the same files with live and dead pids, against that pidfile judged
    as OPNsense judges it - there, and its pid alive: the page and Services must agree;
  * the rc script's start and stop, with stand-ins for rc.subr, daemon(8), LCDd and frontpanel.py:
    what writes the record and what takes it away, and the dead LCDd's pidfiles a direct start
    clears;
  * frontpanel.py's own start and stop, the same.

The processes are sleeps. A part that needs PHP or a POSIX system says so and is skipped without
it; the names the three files use are held to each other everywhere.

    python3 tools/test-services.py"""
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HOOK = os.path.join(ROOT, 'src', 'etc', 'inc', 'plugins.inc.d', 'frontpanel.inc')
RC = os.path.join(ROOT, 'src', 'etc', 'rc.d', 'frontpanel')
SCRIPTS = os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel')
CLIENT = os.path.join(SCRIPTS, 'frontpanel.py')
PHP = shutil.which('php')
POSIX = os.name == 'posix' and bool(shutil.which('sh'))
failures = 0
sleepers = []


def check(name, got, want):
    global failures
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


# --- processes and run directories ---------------------------------------------------------------

def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def sleeper():
    """The pid of a sleep that is not this process's child: init takes it when its shell leaves,
    so once it is killed it is gone, and not a zombie that kill -0 still finds."""
    out = subprocess.run(['sh', '-c', 'sleep 120 > /dev/null 2>&1 & echo $!'],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True)
    pid = int(out.stdout.strip())
    sleepers.append(pid)
    return pid


def gone(pid):
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not alive(pid)


def dead():
    """A pid whose process has ended, as in a pidfile left behind by a process that was killed."""
    pid = sleeper()
    os.kill(pid, signal.SIGKILL)
    gone(pid)
    return pid


def fill(rundir, files):
    """files: name -> 'live', 'dead', or anything else for the text itself."""
    os.makedirs(rundir, exist_ok=True)
    for name, what in files.items():
        text = str(sleeper() if what == 'live' else dead() if what == 'dead' else what)
        with open(os.path.join(rundir, name), 'w') as handle:
            handle.write(text)


def judged(pidfile):
    """Running as OPNsense's isvalidpid() says it: the file is there and pgrep -F finds its pid."""
    try:
        with open(pidfile) as handle:
            return alive(int(handle.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return False


def pid_in(path):
    try:
        with open(path) as handle:
            return int(handle.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


# --- the services hook ---------------------------------------------------------------------------

# The model as the hook asks it (general->enabled), and gettext() where PHP has no gettext extension.
STUBS = r'''<?php
namespace OPNsense\FrontPanel {
    class FrontPanel {
        public $general;
        public function __construct() {
            $this->general = new \stdClass();
            $this->general->enabled = getenv('FRONTPANEL_ENABLED');
        }
    }
}
namespace {
    if (!function_exists('gettext')) {
        function gettext($text) { return $text; }
    }
    require $argv[1];
    echo json_encode([
        'given' => frontpanel_services($argv[2]),
        'default' => frontpanel_services(),
    ]);
}
'''


def hook(rundir, enabled='1'):
    """What the hook answers on that run directory, and with no argument as OPNsense calls it."""
    folder = tempfile.mkdtemp()
    try:
        script = os.path.join(folder, 'hook.php')
        with open(script, 'w') as handle:
            handle.write(STUBS)
        out = subprocess.run([PHP, script, HOOK, rundir], capture_output=True, text=True,
                             env=dict(os.environ, FRONTPANEL_ENABLED=enabled))
    finally:
        shutil.rmtree(folder)
    try:
        return json.loads(out.stdout.strip())
    except ValueError:
        said = 'php: ' + (out.stdout.strip() or out.stderr.strip())[-200:]
        return {'given': said, 'default': said}


def pidfile(rundir):
    """The pidfile the hook's one service carries for this run directory."""
    services = hook(rundir)['given']
    if not isinstance(services, list) or len(services) != 1:
        return 'not one service: %r' % (services,)
    return services[0].get('pidfile')


# Each set of files a run directory can hold, the pidfile the hook must name for it, and whether
# the service is running. 'direct' is the record a direct start writes.
SCENES = [
    ('LCDd draws the panel, both up',
     {'LCDd.pid': 'live', 'LCDd.supervisor.pid': 'live',
      'client.pid': 'live', 'client.supervisor.pid': 'live'}, 'LCDd.pid', True),
    ('LCDd died on its own and the client is left retrying',
     {'client.pid': 'live', 'client.supervisor.pid': 'live'}, 'LCDd.pid', False),
    ('drawn by the client itself',
     {'direct': 'direct', 'client.pid': 'live', 'client.supervisor.pid': 'live'}, 'client.pid', True),
    ("drawn by the client itself, with a dead LCDd's pidfile left behind",
     {'direct': 'direct', 'client.pid': 'live', 'LCDd.pid': 'dead'}, 'client.pid', True),
    ('drawn by the client itself, and the client gone',
     {'direct': 'direct'}, 'client.pid', False),
    ('drawn by the client itself, and the client killed with its pidfile left',
     {'direct': 'direct', 'client.pid': 'dead'}, 'client.pid', False),
    ('nothing running', {}, 'LCDd.pid', False),
]

if PHP:
    for name, files, want, _ in SCENES:
        folder = tempfile.mkdtemp()
        try:
            rundir = os.path.join(folder, 'run')
            fill(rundir, dict((one, '12345') for one in files))
            check('the hook, %s: %s' % (name, want), pidfile(rundir), os.path.join(rundir, want))
        finally:
            shutil.rmtree(folder)

    folder = tempfile.mkdtemp()
    try:
        answer = hook(folder)
        default = answer['default'] if isinstance(answer['default'], list) else [{}]
        check('switched on: one service, the front panel', [s.get('name') for s in default],
              ['frontpanel'])
        check('called as OPNsense calls it, its pidfile is in the run directory the rc script uses',
              os.path.dirname(default[0].get('pidfile', '')), '/var/run/frontpanel')
        check("its start, stop and restart are configd's",
              sorted(default[0].get('configd', {})), ['restart', 'start', 'stop'])
        check('switched off: no service listed', hook(folder, enabled='0'), {'given': [], 'default': []})
    finally:
        shutil.rmtree(folder)
else:
    print('skip the services hook: no php here')

# --- the rc script, with stand-ins for what it starts --------------------------------------------

RC_SUBR = '''# rc.subr, as far as this script uses it
load_rc_config() { :; }
warn() { echo "$*" >&2; }
run_rc_command() {
\tcase "$1" in
\t*status)\t${status_cmd} ;;
\t*start)\t${start_precmd} && ${start_cmd} ;;
\t*stop)\t${stop_cmd} ;;
\t*)\treturn 1 ;;
\tesac
}
'''

# daemon(8), as far as the rc script uses it: the program in the background, its pid in -p's file.
DAEMON = '''#!/bin/sh
child=
while getopts fp:P:o:t:Hm: opt; do
\tcase ${opt} in
\tp)\tchild=${OPTARG} ;;
\tesac
done
shift $((OPTIND - 1))
"$@" < /dev/null > /dev/null 2>&1 &
printf '%s' $! > "${child}"
'''

# frontpanel.py, as far as the rc script asks it: who draws the panel, the configuration, the client.
CLIENT_STAND_IN = '''#!/bin/sh
case "$1" in
mode)\techo "${FP_MODE:-lcdd}" ;;
build-config)\techo 'Device=/dev/null' > "${FP_CONF}" ;;
client)\texec sleep 120 ;;
esac
'''

LCDD_STAND_IN = '''#!/bin/sh
exec sleep 120
'''


def stand_in(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, 'w') as handle:
        handle.write(text)
    os.chmod(path, 0o755)
    return path


def rc_copy(folder):
    """The rc script with its paths moved into the folder and rc.subr's part played by RC_SUBR.
    Every line it swaps must still be there, or the copy is no longer the script that ships."""
    with open(RC, encoding='utf-8') as handle:
        text = handle.read()
    swaps = [
        ('. /etc/rc.subr\n', RC_SUBR),
        ('frontpanel_lcdd="/usr/local/sbin/LCDd"',
         'frontpanel_lcdd="%s"' % stand_in(folder, 'LCDd', LCDD_STAND_IN)),
        ('frontpanel_client="/usr/local/opnsense/scripts/frontpanel/frontpanel.py"',
         'frontpanel_client="%s"' % stand_in(folder, 'frontpanel.py', CLIENT_STAND_IN)),
        ('frontpanel_conf="/usr/local/etc/frontpanel/LCDd.conf"',
         'frontpanel_conf="%s/etc/LCDd.conf"' % folder),
        ('frontpanel_rundir="/var/run/frontpanel"', 'frontpanel_rundir="%s/run"' % folder),
        ('frontpanel_logdir="/var/log/frontpanel"', 'frontpanel_logdir="%s/log"' % folder),
        # Not into the system log, and no owner that wants root.
        ('/usr/bin/logger ', ': '),
        ('-o root -g wheel ', ''),
        ('/usr/sbin/daemon ', stand_in(folder, 'daemon', DAEMON) + ' '),
    ]
    for old, new in swaps:
        if old not in text:
            check('the rc script still has %r' % old.strip(), False, True)
        text = text.replace(old, new)
    return stand_in(folder, 'frontpanel.rc', text)


def rc(folder, command, mode='lcdd'):
    """Run the rc script's copy; True where it exits 0."""
    done = subprocess.run(['sh', os.path.join(folder, 'frontpanel.rc'), command],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                          env=dict(os.environ, FP_MODE=mode, FP_CONF=os.path.join(folder, 'etc',
                                                                                   'LCDd.conf')))
    return done.returncode == 0


def there(rundir, name):
    return os.path.exists(os.path.join(rundir, name))


if POSIX:
    # Status: the page's answer and Services' answer, on each set of files.
    for name, files, _, want in SCENES:
        folder = tempfile.mkdtemp()
        try:
            rc_copy(folder)
            rundir = os.path.join(folder, 'run')
            fill(rundir, files)
            check('the rc script, %s: %s' % (name, 'running' if want else 'not running'),
                  rc(folder, 'onestatus'), want)
            if PHP:
                check('Services, %s: %s' % (name, 'running' if want else 'stopped'),
                      judged(pidfile(rundir)), want)
        finally:
            shutil.rmtree(folder)

    folder = tempfile.mkdtemp()
    try:
        rc_copy(folder)
        rundir = os.path.join(folder, 'run')
        fill(rundir, {'client.pid': 'live', 'client.supervisor.pid': 'live'})
        check('a client drawing a panel of its own with no record, from an earlier version: '
              'running', rc(folder, 'onestatus', mode='direct'), True)
        check('and the status writes the record for it', there(rundir, 'direct'), True)
        if PHP:
            check('so that Services judges that client too', judged(pidfile(rundir)), True)
    finally:
        shutil.rmtree(folder)

    # A direct start, a stop, and a start of LCDd after a direct one.
    folder = tempfile.mkdtemp()
    try:
        rc_copy(folder)
        rundir = os.path.join(folder, 'run')
        fill(rundir, {'LCDd.pid': 'dead', 'LCDd.supervisor.pid': 'dead'})
        check('a direct start starts', rc(folder, 'onestart', mode='direct'), True)
        check('and writes the record', there(rundir, 'direct'), True)
        check("and clears the pidfiles a dead LCDd left", (there(rundir, 'LCDd.pid'),
              there(rundir, 'LCDd.supervisor.pid')), (False, False))
        client = pid_in(os.path.join(rundir, 'client.pid'))
        check('its client is up', bool(client) and alive(client), True)
        check('the rc script says running', rc(folder, 'onestatus', mode='direct'), True)
        if PHP:
            check('and so does Services', judged(pidfile(rundir)), True)

        check('a stop stops', rc(folder, 'onestop', mode='direct'), True)
        check('and takes the record away', there(rundir, 'direct'), False)
        check('the client is gone', bool(client) and gone(client), True)

        fill(rundir, {'direct': 'direct'})
        rc(folder, 'onestop', mode='direct')
        check('a stop with nothing running takes a record left behind away too',
              there(rundir, 'direct'), False)

        fill(rundir, {'direct': 'direct'})
        check('a start of LCDd after a direct one starts', rc(folder, 'onestart'), True)
        check('and takes the record away', there(rundir, 'direct'), False)
        lcdd = pid_in(os.path.join(rundir, 'LCDd.pid'))
        client = pid_in(os.path.join(rundir, 'client.pid'))
        check('LCDd and the client are up', bool(lcdd and client) and alive(lcdd) and alive(client),
              True)
        if PHP:
            check('Services judges LCDd', pidfile(rundir), os.path.join(rundir, 'LCDd.pid'))

        # LCDd dies on its own: daemon(8) takes its pidfiles away, and the client stays.
        if lcdd:
            os.kill(lcdd, signal.SIGKILL)
            gone(lcdd)
        for one in ('LCDd.pid', 'LCDd.supervisor.pid'):
            if there(rundir, one):
                os.remove(os.path.join(rundir, one))
        check('LCDd died: the rc script says not running', rc(folder, 'onestatus'), False)
        if PHP:
            check('and Services says stopped', judged(pidfile(rundir)), False)
        rc(folder, 'onestop')
    finally:
        shutil.rmtree(folder)

    folder = tempfile.mkdtemp()
    try:
        rc_copy(folder)
        rundir = os.path.join(folder, 'run')
        fill(rundir, {'LCDd.pid': 'live'})
        lcdd = pid_in(os.path.join(rundir, 'LCDd.pid'))
        check('a direct start with an LCDd up starts', rc(folder, 'onestart', mode='direct'), True)
        check('and that LCDd is stopped', bool(lcdd) and gone(lcdd), True)
        check('and its pidfile is gone', there(rundir, 'LCDd.pid'), False)
        rc(folder, 'onestop', mode='direct')

        fill(rundir, {'LCDd.supervisor.pid': 'live'})
        supervisor = pid_in(os.path.join(rundir, 'LCDd.supervisor.pid'))
        rc(folder, 'onestart', mode='direct')
        check("a direct start stops an LCDd whose supervisor alone is up",
              bool(supervisor) and gone(supervisor), True)
        check('and its pidfile is gone', there(rundir, 'LCDd.supervisor.pid'), False)
        rc(folder, 'onestop', mode='direct')
    finally:
        shutil.rmtree(folder)
else:
    print('skip the rc script: not a POSIX system')

# --- frontpanel.py's own start and stop ----------------------------------------------------------

frontpanel = None
if POSIX:
    sys.path.insert(0, SCRIPTS)
    try:
        spec = importlib.util.spec_from_file_location('frontpanel', CLIENT)
        frontpanel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(frontpanel)
    except ImportError as missing:
        frontpanel = None
        print('skip frontpanel.py: %s' % missing)
else:
    print('skip frontpanel.py: not a POSIX system')

if frontpanel is not None:
    mode = [False]

    def spawned(args, name):
        """daemon(8) for spawn(): a sleep, its pid in -p's file."""
        with open(args[args.index('-p') + 1], 'w') as handle:
            handle.write(str(sleeper()))
        return ''

    frontpanel.config.settings = lambda *args: {'enabled': True}
    frontpanel.config.build = lambda *args, **kwargs: {'status': 'ok', 'changed': False,
                                                        'device': '/dev/null', 'driver': 'none'}
    frontpanel.config.draws_direct = lambda options, panel: mode[0]
    frontpanel.appliance_entry = lambda: {}
    frontpanel.ensure_dirs = lambda: None
    frontpanel.log = lambda *args, **kwargs: None
    frontpanel.rotate = lambda path: None
    frontpanel.probe = lambda: {'answering': True}
    frontpanel.status = lambda: {'status': 'ok'}
    frontpanel.spawn = spawned

    folder = tempfile.mkdtemp()
    try:
        rundir = os.path.join(folder, 'run')
        os.mkdir(rundir)
        for name, file in (('LCDD_PID', 'LCDd.pid'), ('LCDD_SUPERVISOR', 'LCDd.supervisor.pid'),
                           ('CLIENT_PID', 'client.pid'),
                           ('CLIENT_SUPERVISOR', 'client.supervisor.pid'), ('DIRECT_MARK', 'direct')):
            setattr(frontpanel, name, os.path.join(rundir, file))

        mode[0] = True
        fill(rundir, {'LCDd.pid': 'dead', 'LCDd.supervisor.pid': 'dead'})
        check('frontpanel.py: a direct start starts', frontpanel.start().get('status'), 'ok')
        check('and writes the record', there(rundir, 'direct'), True)
        check("and clears the pidfiles a dead LCDd left", (there(rundir, 'LCDd.pid'),
              there(rundir, 'LCDd.supervisor.pid')), (False, False))
        if PHP:
            check('Services judges its client, and finds it running', judged(pidfile(rundir)), True)

        frontpanel.stop()
        check('frontpanel.py: a stop takes the record away', there(rundir, 'direct'), False)
        for one in os.listdir(rundir):
            os.remove(os.path.join(rundir, one))

        fill(rundir, {'LCDd.supervisor.pid': 'live'})
        supervisor = pid_in(os.path.join(rundir, 'LCDd.supervisor.pid'))
        frontpanel.start()
        check('frontpanel.py: a direct start stops an LCDd whose supervisor alone is up',
              bool(supervisor) and gone(supervisor), True)
        check('and its pidfile is gone', there(rundir, 'LCDd.supervisor.pid'), False)
        frontpanel.stop()
        for one in os.listdir(rundir):
            os.remove(os.path.join(rundir, one))

        mode[0] = False
        fill(rundir, {'direct': 'direct'})
        check('frontpanel.py: a start of LCDd after a direct one starts',
              frontpanel.start().get('status'), 'ok')
        check('and takes the record away', there(rundir, 'direct'), False)
        if PHP:
            check('Services judges LCDd', pidfile(rundir), os.path.join(rundir, 'LCDd.pid'))
        frontpanel.stop()
    finally:
        shutil.rmtree(folder)

# --- the same names in the three places that write or read them ---------------------------------

with open(HOOK, encoding='utf-8') as handle:
    hook_text = handle.read()
with open(RC, encoding='utf-8') as handle:
    rc_text = handle.read()
with open(CLIENT, encoding='utf-8') as handle:
    client_text = handle.read()


def rc_value(name):
    found = re.search(r'^%s="([^"]*)"' % re.escape(name), rc_text, re.M)
    return found.group(1) if found else None


def py_value(name):
    found = re.search(r"^%s = (?:os\.path\.join\(RUN_DIR, )?'([^']*)'" % re.escape(name), client_text, re.M)
    return found.group(1) if found else None


hook_dir = re.search(r"function frontpanel_services\(\$rundir = '([^']*)'\)", hook_text)
hook_names = re.search(r"file_exists\(\$rundir \. '/([^']*)'\) \? '/([^']*)' : '/([^']*)'", hook_text)
check("the hook's run directory is the rc script's", hook_dir and hook_dir.group(1),
      rc_value('frontpanel_rundir'))
check("and frontpanel.py's", hook_dir and hook_dir.group(1), py_value('RUN_DIR'))
check('the record, the client\'s pidfile and LCDd\'s: the names the hook reads',
      hook_names and hook_names.groups(), ('direct', 'client.pid', 'LCDd.pid'))
check('the rc script writes the same three',
      (rc_value('frontpanel_direct_mark'), rc_value('frontpanel_client_pid'), rc_value('frontpanel_lcdd_pid')),
      ('${frontpanel_rundir}/direct', '${frontpanel_rundir}/client.pid', '${frontpanel_rundir}/LCDd.pid'))
check('and frontpanel.py', (py_value('DIRECT_MARK'), py_value('CLIENT_PID'), py_value('LCDD_PID')),
      ('direct', 'client.pid', 'LCDd.pid'))

for pid in sleepers:
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass

print('%d failed' % failures if failures else 'all passed')
sys.exit(1 if failures else 0)
