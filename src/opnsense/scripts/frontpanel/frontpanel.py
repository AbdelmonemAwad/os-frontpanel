#!/usr/local/bin/python3
"""
    SPDX-License-Identifier: BSD-2-Clause
    Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>
    Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
    copy of this file and every work made from it or from any part of it, whole or in excerpt: a
    port, a translation into any human or programming language, a rewording, a restructuring or a
    rewrite, and anything an automated system - a machine-learning model, a code or text generator -
    produces with this file or any part of it as its input. Each such work keeps these lines and the
    BSD-2-Clause licence text, as the licence's first condition requires. Removing, shortening or
    rewording these lines, or presenting such a work without them, infringes the author's copyright.
    All rights reserved.

    Redistribution and use in source and binary forms, with or without
    modification, are permitted provided that the following conditions are met:

    1. Redistributions of source code must retain the above copyright notice,
       this list of conditions and the following disclaimer.

    2. Redistributions in binary form must reproduce the above copyright
       notice, this list of conditions and the following disclaimer in the
       documentation and/or other materials provided with the distribution.

    THIS SOFTWARE IS PROVIDED ``AS IS'' AND ANY EXPRESS OR IMPLIED WARRANTIES,
    INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
    AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
    AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY,
    OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
    SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
    INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
    CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
    ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
    POSSIBILITY OF SUCH DAMAGE.

    --------------------------------------------------------------------------

    Front Panel - the command every other part of the plugin goes through.

        frontpanel.py build-config     write LCDd.conf from the settings
        frontpanel.py start            build it, then start LCDd and the client
        frontpanel.py stop             stop both
        frontpanel.py restart          stop, then start
        frontpanel.py status           what is running, and what the panel says
        frontpanel.py test [line]      write one line to the panel and take it back
        frontpanel.py screens          what each screen would show right now
        frontpanel.py keys             what the driver has reported since it started
        frontpanel.py learn [seconds]  stop the feeder, listen, say which key spoke
        frontpanel.py learn-keys [k,k] ask for each key on the glass, say which byte it sent
        frontpanel.py buttons          the button rows this appliance starts from
        frontpanel.py presses          the presses the screen client has recorded
        frontpanel.py align <what>     line up the text on a ring panel: show, hide, or 0-39
        frontpanel.py panels           the appliance table, joined to this machine
        frontpanel.py diagnostics      the keys and the panels report in one answer
        frontpanel.py client           the screen client itself (started by `start`)
        frontpanel.py takeover         asked by a running client before it goes over to this code
        frontpanel.py mode             who draws the panel: lcdd, or direct - the plugin itself

    ---------------------------------------------------------------------------

    Why this file speaks LCDd's protocol itself instead of running the client
    that comes in the package.

    LCDproc ships a client, /usr/local/bin/lcdproc, and it is a good one - the
    first working panel here was drawn by it. But its screens are the ones
    it was compiled with: clock, CPU, memory, uptime, load. There is no way to
    add "the WAN address and whether the gateway answers", or "the worst port
    os-linkhealth can see", because a screen in that client is C code, not
    configuration. Everything this plugin exists to show would have to be left
    out, and what it would show instead is the part a firewall's own dashboard
    already shows better.

    The alternative is not expensive. LCDd's protocol is one line of text per
    command over a TCP socket on the loopback address:

        hello                                 -> connect LCDproc 0.5.9 ... wid 16 hgt 2 ...
        client_set -name frontpanel           -> success
        screen_add wan                        -> success
        screen_set wan -priority foreground   -> success
        widget_add wan l1 string              -> success
        widget_set wan l1 1 1 "WAN ok 14ms"   -> success

    and the server pushes three things back without being asked: `listen <id>`
    when a screen becomes the visible one, `ignore <id>` when it stops being,
    and `key <name>` when a key the client reserved is pressed. That is the
    whole of what is needed here, it is a documented, stable protocol, and it
    keeps every decision about what the panel says inside this plugin where the
    settings page can reach it.

    Two consequences worth stating plainly:

      * between one minute and the next, only the screen on the glass is
        recomputed. `listen` is the signal to refresh it, and it is refreshed
        again every couple of seconds after that. Once a minute every screen is
        generated, because asking a screen whether it still has anything to say
        means generating it - that is how the ports screen appears by itself
        when somebody installs os-linkhealth, and how it leaves again if they
        remove it.

      * the rotation speed is not ours. screen_seconds is written into LCDd's
        own WaitTime and LCDd does the rotating, so the number on the settings
        page is the number the server is using, not an approximation of it kept
        in a loop here.
"""

import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import syslog
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bridge    # noqa: E402
import config    # noqa: E402
import keys as keypad  # noqa: E402
import menu as panelmenu  # noqa: E402
import screens   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHON = '/usr/local/bin/python3'
DAEMON = '/usr/sbin/daemon'
LCDD = '/usr/local/sbin/LCDd'

RUN_DIR = '/var/run/frontpanel'
LOG_DIR = '/var/log/frontpanel'
STATE_DIR = '/var/db/frontpanel'

LCDD_PID = os.path.join(RUN_DIR, 'LCDd.pid')
LCDD_SUPERVISOR = os.path.join(RUN_DIR, 'LCDd.supervisor.pid')
CLIENT_PID = os.path.join(RUN_DIR, 'client.pid')
CLIENT_SUPERVISOR = os.path.join(RUN_DIR, 'client.supervisor.pid')

# How the running service was started: there while the screen client draws the
# panel itself, written by a start that leaves the drawing to it and taken away
# by a stop and by a start of LCDd - here and in the rc script alike. The
# services hook in frontpanel.inc reads it to choose the pidfile Services and
# the dashboard judge, and the rc script's status reads it for the same answer
# (os-frontpanel issue 63).
DIRECT_MARK = os.path.join(RUN_DIR, 'direct')

# The pid of a screen client that goes over to an update's code by itself. The
# installers read it: a client that a version before that one started is not in
# it, and needs a restart.
RENEWS = os.path.join(RUN_DIR, 'client.renews')

LCDD_LOG = keypad.LOG
CLIENT_LOG = os.path.join(LOG_DIR, 'client.log')

CLIENT_NAME = 'frontpanel'
TEST_SCREEN = '_test'
EMPTY_SCREEN = '_empty'
MENU_SCREEN = '_menu'
LEARN_SCREEN = '_learn'

# Screens the plugin puts up for its own reasons. None of them is part of the
# rotation the keys step through.
INTERNAL_SCREENS = (TEST_SCREEN, EMPTY_SCREEN, MENU_SCREEN, LEARN_SCREEN)

# Of those, the ones somebody else is holding open. The availability sweep must
# not take a menu off the glass from under a finger; the "nothing to show"
# screen is the sweep's own and does come and go with it.
HELD_SCREENS = (TEST_SCREEN, MENU_SCREEN, LEARN_SCREEN)

# How long a menu stays open with nobody pressing anything. Same reasoning as
# the pin watchdog: a panel in a rack must always find its own way back.
MENU_SECONDS = 30

# How long to wait for LCDd to open its socket after being started. The serial
# driver initialises the panel first, and on a 2400 baud line that is not
# instant.
STARTUP_SECONDS = 12

# How often the visible screen is recomputed. Fast enough that a throughput
# figure feels live, slow enough that seven sysctl calls a second never happen.
# Recomputing is not the same as writing: a value that has not changed is not
# sent to the panel at all.
CONTENT_SECONDS = 2

# How long the loop waits for the server to say something. Short inside a menu,
# where a person is standing there pressing buttons; longer while idle, where
# nothing is expected and a wakeup every half second is already generous.
MENU_POLL = 0.1
IDLE_POLL = 0.5

# How often the client asks again which screens have something to say, so that
# installing os-linkhealth makes the ports screen appear without a restart.
AVAILABILITY_SECONDS = 60

# How often the client looks at whether the settings were saved. One stat of
# config.xml, so it can be often: a button given a new action on the page is
# then doing it on the panel within a few seconds, with nothing restarted.
RELOAD_SECONDS = 5

# A key press stops the rotation on the screen it finds on the glass, so that
# whoever pressed it can read the value there (os-xgs-npu issue 901). This is
# how long the rotation stays stopped after the last press: long enough to
# read a figure and step through a few more, and a rack panel that somebody
# brushed past must not still be frozen on one screen an hour later. Fixed
# rather than a setting, as the menu's own timeout is: it is not a pace of the
# display anybody tunes, and every press starts it again.
PINNED_SECONDS = 120

# The files the screen client runs. Python reads them once, when it starts, so
# an update that puts new ones in their place changes nothing in a client that
# is running: it looks at them itself, this often, and goes over to the new ones
# (Client.renew). New ones that do not start here, or would draw this panel
# another way, are asked again after the longer wait. CODE_WAIT is how long an
# answer is waited for, with nothing drawn meanwhile.
CODE = ('frontpanel.py', 'bridge.py', 'config.py', 'keys.py', 'menu.py', 'safemode.py',
        'screens.py', 'panels.json')
CODE_SECONDS = 60
CODE_RETRY_SECONDS = 600
CODE_WAIT = 15

# In the environment of a client that takes the place of the one before it: the
# number of the open connection that one leaves it.
HANDOVER = 'FRONTPANEL_HANDOVER'

# The four names this plugin was written against, behind everything else. They
# are the ones panels.json ships for the appliance whose keypad was measured,
# and the ones keys.py gives an action to when nobody has said otherwise.
DEFAULT_KEYS = ['Enter', 'Up', 'Down', 'Escape']

# The order the learning asks for the keys in when the grid names none: the
# four every panel of this family has, in the order the XGS 3300 has them.
LEARN_ORDER = ['Enter', 'Escape', 'Up', 'Down']

# How long the learning waits for each key before moving on without it.
LEARN_SECONDS = 15

# In the menu a key moves, opens or goes back; which of those it does follows
# from what it does outside the menu, and from its name where that says nothing.
ROLE_BY_ACTION = {'previous': 'up', 'next': 'down', 'menu': 'select', 'back': 'back'}
ROLE_BY_NAME = {'Up': 'up', 'Down': 'down', 'Enter': 'select', 'Right': 'select',
                'Escape': 'back', 'Left': 'back'}

# A key name as LCDd.conf may spell one. Narrow on purpose: these go into a
# command line sent to the server, where a space would start another argument.
_KEY_NAME = re.compile(r'^[A-Za-z0-9_]{1,32}$')

_GREETING = re.compile(r'\bwid\s+(\d+)\s+hgt\s+(\d+)')
_VERSION = re.compile(r'^connect\s+LCDproc\s+(\S+)\s+protocol\s+(\S+)')

_stopping = False


# The name this plugin's lines carry in the system log: "front-panel", as the rc script's, and not
# "frontpanel". OPNsense's syslog-ng files a line by its program name, matched as an unanchored
# pattern, and its NTP filter is program("ntp") - which "frontpanel" contains, so these lines went to
# the NTP log, where nobody looking into the panel would read them. The hyphen breaks that match, and
# no other filter of OPNsense's takes the name (tools/test-log-tag.py). menu.py logs under the same.
SYSLOG_TAG = 'front-panel'


def log(message, level=syslog.LOG_NOTICE):
    syslog.openlog(SYSLOG_TAG, syslog.LOG_PID, syslog.LOG_DAEMON)
    syslog.syslog(level, message)
    syslog.closelog()


# ---------------------------------------------------------------------------
# The socket
# ---------------------------------------------------------------------------

class Panel(object):
    """A client connection to LCDd, as a handful of lines of text."""

    def __init__(self, host=config.BIND, port=config.PORT):
        self.host = host
        self.port = port
        self.sock = None
        self.buffer = b''
        self.width = 0
        self.height = 0
        self.version = ''
        self.protocol = ''

    def open(self, name=CLIENT_NAME, timeout=5.0):
        """Connect and complete the handshake, or raise.

        The greeting carries the size the driver reported, which is the only
        authority on how wide the display really is. The settings page's `size`
        is what LCDd was asked for; this is what it got.
        """
        self.sock = socket.create_connection((self.host, self.port), timeout)
        self.sock.settimeout(None)
        self.send('hello')

        greeting = self.readline(timeout)
        if not greeting or not greeting.startswith('connect'):
            raise IOError('LCDd did not answer hello: %s' % (greeting or 'nothing at all'))

        found = _GREETING.search(greeting)
        if found:
            self.width, self.height = int(found.group(1)), int(found.group(2))
        found = _VERSION.match(greeting)
        if found:
            self.version, self.protocol = found.group(1), found.group(2)

        self.send('client_set -name %s' % name)
        return greeting

    def send(self, line):
        if self.sock is None:
            raise IOError('not connected')
        self.sock.sendall((line + '\n').encode('ascii', 'replace'))

    def _fill(self, timeout):
        ready, _, _ = select.select([self.sock], [], [], max(0.0, timeout))
        if not ready:
            return False
        chunk = self.sock.recv(4096)
        if not chunk:
            raise IOError('LCDd closed the connection')
        self.buffer += chunk
        return True

    def readline(self, timeout=5.0):
        """One line from the server, or None when the wait ran out."""
        deadline = time.monotonic() + timeout
        while True:
            if b'\n' in self.buffer:
                line, _, self.buffer = self.buffer.partition(b'\n')
                return line.decode('ascii', 'replace').strip()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._fill(remaining)

    def drain(self, timeout=0.0):
        """Every line waiting right now, without blocking for more."""
        lines = []
        while True:
            if b'\n' in self.buffer:
                line, _, self.buffer = self.buffer.partition(b'\n')
                lines.append(line.decode('ascii', 'replace').strip())
                continue
            if not self._fill(timeout):
                return lines
            timeout = 0.0

    def close(self):
        """Leave. Closing the socket is how a client says goodbye to LCDd -
        the server drops the client and every screen it owned."""
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def quoted(text):
    """A string LCDd's line parser will read back as one argument.

    The parser takes double quotes around an argument containing spaces. Rather
    than depend on how it treats an escaped quote inside one, the two
    characters that could end the argument early are swapped for ones that
    cannot: a straight quote becomes an apostrophe and a backslash a stroke.
    On a sixteen-column panel neither substitution loses anything a reader
    would miss.
    """
    safe = screens.fold(text).replace('\\', '/').replace('"', "'")
    return '"%s"' % safe


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

def ensure_dirs():
    for path, mode in ((RUN_DIR, 0o755), (LOG_DIR, 0o750), (STATE_DIR, 0o750)):
        os.makedirs(path, mode=mode, exist_ok=True)
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def read_pid(path):
    try:
        with open(path, 'r') as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return None


def alive(pid):
    if not pid or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # somebody else's, but it exists


def running(path):
    pid = read_pid(path)
    return (pid if alive(pid) else None)


def remove(*paths):
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass


def mark_direct(direct):
    """Write or take away DIRECT_MARK: whether the screen client draws the panel."""
    if not direct:
        remove(DIRECT_MARK)
        return
    try:
        with open(DIRECT_MARK, 'w') as handle:
            handle.write('direct\n')
    except OSError:
        pass


def spawn(args, name):
    """Start something under daemon(8) and let it detach.

    daemon(8) rather than a bare fork: it writes the pid files this module
    reads back, and it owns the redirection of the child's output into a log
    file - which for LCDd is not a nicety, because everything LCDd reports,
    including every key the driver sees, comes out on its standard error.

    Every caller passes -f, and it is not optional. Without it daemon(8) leaves
    its own standard output and error as it found them, which here are the
    pipes this function is reading: the read then does not finish until the
    process being supervised does, so starting something that is meant to run
    for weeks would sit here until the timeout and then be reported as a
    failure that had in fact succeeded. Measured on this machine, 2026-09-21:
    daemon -f returned immediately, the same command without it took exactly as
    long as the child it was supervising. -o still writes the child's output to
    the log either way, which was measured at the same time.
    """
    try:
        done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as failure:
        return 'could not start %s: %s' % (name, failure)

    if done.returncode != 0:
        detail = (done.stderr or done.stdout or '').strip()
        return 'could not start %s: %s' % (name, detail or 'exit %d' % done.returncode)
    return ''


def terminate(supervisor_path, child_path, name, grace=6.0):
    """Ask a supervised process to stop, and make sure it did.

    The supervisor is asked first because it forwards the signal and then stops
    restarting anything; the child is only signalled directly if it outlives
    it. SIGKILL is a last resort and is reported, because a panel driver that
    will not answer SIGTERM is worth knowing about.
    """
    stopped = []
    for path in (supervisor_path, child_path):
        pid = running(path)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
                stopped.append(pid)
            except OSError:
                pass

    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if not running(supervisor_path) and not running(child_path):
            return ''
        time.sleep(0.2)

    killed = []
    for path in (supervisor_path, child_path):
        pid = running(path)
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
                killed.append(pid)
            except OSError:
                pass

    if killed:
        message = '%s did not answer SIGTERM and was killed (%s)' % (
            name, ', '.join(str(pid) for pid in killed))
        log(message, syslog.LOG_WARNING)
        return message
    return ''


def rotate(path):
    """Keep one previous log and start the current one empty.

    Two reasons. The key test reports what has arrived "since it started", and
    that is only true if the log it reads starts when the service does. And
    with the keypad switched on LCDd is asked for a level at which it writes a
    line per keystroke - quiet on a rack appliance, but a file nobody ever
    truncated would still grow for as long as the panel runs.
    """
    try:
        if os.path.exists(path):
            os.replace(path, path + '.1')
    except OSError:
        pass


def log_tail(path, lines=12, only_errors=False):
    """The last few lines of a log, for a status answer that explains itself."""
    text = keypad.tail(path, 64 * 1024)
    found = [line.rstrip() for line in text.splitlines() if line.strip()]
    if only_errors:
        found = [line for line in found
                 if re.search(r'error|cannot|could not|fail|unable|invalid', line, re.I)]
    return found[-lines:]


# ---------------------------------------------------------------------------
# The screen client
# ---------------------------------------------------------------------------

def appliance_entry():
    """This machine's entry in the appliance table, or {} when it cannot be read."""
    try:
        _, panel = config.match_panel()
    except Exception:
        panel = {}
    return panel or {}


def wanted_keys(options):
    """The key names to ask LCDd for, for this installation's own keypad.

    Not a fixed four. The name written beside each matrix position is the
    owner's - that column exists because a map measured on a Sophos XG 330 is
    not a fact about anybody else's metal - and a position LCDd.conf calls
    `Left` arrives from the server as `Left`. A client that reserved only the
    four names this plugin was written against would leave that press to the
    server, where nothing of ours can see it, and the button would be dead with
    nothing on the settings page able to explain why.

    So: the names the key grid uses, then the ones panels.json ships for this
    appliance - which is what the generated configuration writes when the grid
    is empty - then the four defaults behind both. Reserving a name that never
    arrives costs nothing, and a shared reservation takes nothing away from
    anybody else even then.
    """
    names = []

    def keep(name):
        name = (name or '').strip()
        if name and name not in names and _KEY_NAME.match(name):
            names.append(name)

    for row in options.get('keys') or []:
        keep(row.get('key'))

    try:
        _, panel = config.match_panel()
        for name in (panel.get('keymap') or {}).values():
            keep(name)
    except Exception:
        # A table that cannot be read is not a reason to go without keys; the
        # four below are what this appliance reports anyway.
        pass

    for name in DEFAULT_KEYS:
        keep(name)
    return names


def code_stamp():
    """What tells one installed copy of CODE from the next, or None while a file of it is not there."""
    stamp = []
    for name in CODE:
        try:
            found = os.stat(os.path.join(HERE, name))
        except OSError:
            return None
        stamp.append((found.st_size, found.st_mtime_ns, found.st_ino))
    return stamp


def ask_new_code(drawn):
    """Whether the code in place now can go on with a panel drawn as `drawn` says.

    '' where it can, None where this is not the moment - an update is still going
    on, or the settings say off, as they also read while OPNsense saves them - and
    else why not. It is started once, as `takeover`, and answers itself: what does
    not start there would not start in this client's place.
    """
    try:
        done = subprocess.run([PYTHON, os.path.join(HERE, 'frontpanel.py'), 'takeover'],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=CODE_WAIT)
    except (OSError, subprocess.SubprocessError) as failure:
        return 'it could not be started: %s' % failure
    try:
        answer = json.loads(done.stdout)
        if answer['status'] != 'ok':
            return str(answer.get('message'))
        if not answer['quiet'] or not answer['enabled']:
            return None
        if answer['drawn'] != drawn:
            return 'it would draw this panel another way, which takes a restart'
    except (ValueError, KeyError, TypeError):
        said = (done.stderr or '').strip().splitlines()
        return 'it does not start: %s' % (said[-1] if said else 'exit %d' % done.returncode)
    return ''


def handed_over():
    """The connection the client before this one left open for it, or None."""
    number = os.environ.pop(HANDOVER, '')
    try:
        os.set_inheritable(int(number), False)
        return int(number)
    except (ValueError, OSError):
        return None


class Client(object):
    """Keeps LCDd supplied with screens for as long as it is asked to."""

    def __init__(self, options, kept=None):
        self.options = options
        self.kept = kept       # the connection of the client this one takes over from
        # On a panel LCDd draws wrongly the client draws it itself, through an
        # object that answers the same commands - see bridge.Direct.
        self.direct = config.draws_direct(options, appliance_entry())
        self.panel = bridge.Direct(options, appliance_entry()) if self.direct else Panel()
        self.width, self.height = config.geometry(options['size']) or (16, 2)
        self.actions = keypad.actions_for(options)
        self.added = []        # screen keys currently known to LCDd
        self.shown = {}        # what is on each screen, so we can not rewrite it
        self.visible = ''      # what LCDd last said it was showing
        self.pinned = ''       # a screen a key press stuck us on, or ''
        self.pinned_at = 0.0
        self.held = False      # the rotation paused by a key, until a key resumes it
        self.lit = True        # the backlight, as the key that switches it left it
        self.menu = None       # a menu.Menu while the menu is open, else None
        self.menu_at = 0.0
        self.port = None       # the panel's port, where the plugin reads the keys itself
        self.codes = {}        # {byte: key name} for such a panel
        self.aligning = False  # moving a ring panel's picture with the keys
        self.aligning_at = 0.0
        self.content_at = 0.0
        self.availability_at = 0.0
        self.reload_at = 0.0
        self.code = code_stamp()     # the files this runs
        self.code_seen = self.code   # the files the last look found
        self.code_due = time.monotonic() + CODE_SECONDS
        self.code_refused = ''       # why new ones were not taken, once said
        try:
            self.config_at = os.path.getmtime(config.CONFIG_XML)
        except OSError:
            self.config_at = 0.0

    # -- setup ------------------------------------------------------------

    def connect(self):
        self.panel.open(CLIENT_NAME)
        if self.panel.width and self.panel.height:
            # What the driver reports beats what the settings asked for.
            self.width, self.height = self.panel.width, self.panel.height

        if self.options['keypad']:
            # -shared, not -exclusively: we want the keys while our screens are
            # up, not to take them away from anything else that might be here.
            names = wanted_keys(self.options)
            if names:
                self.panel.send('client_add_key -shared %s' % ' '.join(names))

        self.added = []
        self.shown = {}
        self.visible = ''
        self.pinned = ''
        self.held = False
        self.lit = True
        self.menu = None
        self.open_port()
        self.refresh_screens()

    def open_port(self):
        """Read the keys from the port, on a panel whose bridge sends them unasked.

        Opened after LCDd has the port and has set the line up, read only, and
        left as LCDd set it. A port that will not open costs the keys and
        nothing else: the screens keep rotating, and the log says why.
        """
        self.close_port()
        if self.direct:
            return   # the panel object reads the keys itself
        panel = appliance_entry()
        self.codes = config.key_codes(self.options, panel) if self.options['keypad'] else {}
        if not self.codes or not self.options.get('device'):
            return
        try:
            self.port = bridge.Port(self.options['device'])
        except OSError as failure:
            print('cannot read the keys from %s: %s' % (self.options['device'], failure),
                  file=sys.stderr)
            self.port = None

    def close_port(self):
        if self.port is not None:
            self.port.close()
            self.port = None

    def read_port(self):
        """Every key the port has delivered since the last look, by name."""
        if self.port is None:
            return []
        try:
            arrived = self.port.read()
        except OSError as failure:
            print('lost the keys on %s: %s' % (self.options.get('device'), failure), file=sys.stderr)
            self.close_port()
            return []
        names = []
        for byte in arrived:
            name = self.codes.get(byte)
            if name:
                names.append(name)
            else:
                print('a byte no key is known to send: %02X' % byte, file=sys.stderr)
        return names

    def add_screen(self, key, lines):
        self.panel.send('screen_add %s' % key)
        self.panel.send('screen_set %s -name %s -priority foreground'
                        % (key, quoted(key)))
        self.panel.send('widget_add %s l1 string' % key)
        self.panel.send('widget_add %s l2 string' % key)
        self.added.append(key)
        self.write(key, lines)

    def remove_screen(self, key):
        self.panel.send('screen_del %s' % key)
        if key in self.added:
            self.added.remove(key)
        self.shown.pop(key, None)
        if self.pinned == key:
            self.pinned = ''

    def write(self, key, lines):
        """Put two finished lines on a screen, if they are not there already.

        The "if" is the important half. On this appliance the display and the
        keypad share one 2400 baud line, and every byte written to the panel is
        a byte the driver is not spending polling the keys: with the screen
        being redrawn on a timer, two thirds of key presses were lost, and with
        it quiet every one arrived. So a line whose text has not changed is not
        sent, and a screen showing a steady value costs nothing at all.

        Rows beyond the second are left alone. A screen generator returns two
        lines by contract, and on a four-row panel writing blanks into rows
        three and four would be a guess about what belongs there.
        """
        first = lines[0] if lines else ''
        second = lines[1] if len(lines) > 1 else ''
        before = self.shown.get(key, (None, None))

        if first != before[0]:
            self.panel.send('widget_set %s l1 1 1 %s' % (key, quoted(first)))
        if self.height >= 2 and second != before[1]:
            self.panel.send('widget_set %s l2 1 2 %s' % (key, quoted(second)))

        self.shown[key] = (first, second)

    # -- content ----------------------------------------------------------

    def refresh_screens(self):
        """Add the screens that have something to say, drop the ones that do not.

        Finding out whether a screen still has anything to say means asking it,
        so every screen is generated here - which is why this runs once a
        minute rather than in the refresh loop. Between two of these, only the
        screen on the glass is recomputed.
        """
        self.availability_at = time.monotonic()
        wanted = []
        for key in screens.chosen(self.options):
            lines = screens.render(key, self.width, self.height, self.options)
            if lines is not None:
                wanted.append((key, lines))

        if not wanted:
            # Everything the owner asked for is silent - only the ports screen
            # enabled on a machine without os-linkhealth, say. Say so on the
            # glass rather than leaving a dark panel that looks broken.
            wanted = [(EMPTY_SCREEN, [screens.cut('Front Panel', self.width),
                                      screens.cut('no screens', self.width)])]

        present = set(self.added)
        names = [key for key, _ in wanted]

        for key, lines in wanted:
            if key not in present:
                self.add_screen(key, lines)
            else:
                # The lines had to be generated to answer the question above,
                # so writing them costs nothing more and leaves every screen
                # current rather than only the visible one.
                self.write(key, lines)

        for key in list(self.added):
            if key not in names and key not in HELD_SCREENS:
                self.remove_screen(key)

    def refresh_visible(self):
        """Recompute whatever is on the glass right now, and nothing else."""
        self.content_at = time.monotonic()
        if self.menu is not None:
            # The menu is what is on the glass, and a key is expected. Writing
            # anything now is writing over it and starving the poll that is
            # waiting for the next press.
            return
        key = self.visible or (self.added[0] if self.added else '')
        if not key or key in INTERNAL_SCREENS:
            return
        lines = screens.render(key, self.width, self.height, self.options)
        if lines is None:
            # It had something to say when it was added and has nothing now.
            self.refresh_screens()
            return
        self.write(key, lines)

    # -- keys -------------------------------------------------------------

    def pin(self, key):
        """Hold one screen on the glass, by outranking the rotation.

        LCDd shows the highest priority screen and rotates only among equals,
        so raising one screen to `alert` is all "stop here" means.
        """
        if not key or key not in self.added:
            return
        self.pinned = key
        self.pinned_at = time.monotonic()
        for name in self.added:
            self.panel.send('screen_set %s -priority %s'
                            % (name, 'alert' if name == key else 'foreground'))
        lines = screens.render(key, self.width, self.height, self.options)
        if lines is not None:
            self.write(key, lines)

    def unpin(self):
        self.pinned = ''
        self.held = False
        for name in self.added:
            self.panel.send('screen_set %s -priority foreground' % name)

    def reload(self):
        """Pick up a settings change that did not need LCDd restarted.

        Which button does what, which screens are shown and in what order, and
        the owner's message all live in this process rather than in LCDd.conf,
        so changing one of them should not cost the panel a restart - and does
        not. The configuration is only re-read when it has actually been
        written, which on an idle firewall is never.
        """
        try:
            stamp = os.path.getmtime(config.CONFIG_XML)
        except OSError:
            return
        if stamp == self.config_at:
            return

        self.config_at = stamp
        fresh = config.settings()

        # Anything LCDd itself had to be told - the driver, the port, the
        # speeds - is not adopted here: that is a new LCDd.conf and a restart,
        # and `start` does it by comparing the file it wrote.
        for name in ('screens', 'message', 'message2', 'throughput_if', 'throughput_dev', 'keys',
                     'keypad', 'power'):
            self.options[name] = fresh[name]
        self.actions = keypad.actions_for(self.options)
        if self.port is not None:
            # A code learned on the page since the port was opened.
            self.codes = config.key_codes(self.options, appliance_entry()) or self.codes
        if self.direct:
            # Drawn here, so these take effect without a restart.
            self.panel.codes = (config.key_codes(self.options, appliance_entry())
                                if self.options['keypad'] else {})
            self.panel.wait = max(1, int(fresh.get('screen_seconds') or 3))

    def drawn(self):
        """What a start settles for as long as the panel runs: who draws it, its port and its size."""
        return [self.direct, self.options['device'], self.options['size']]

    def busy(self):
        """Whether the panel shows something a start would lose.

        A screen somebody stopped it on, the menu, a backlight a key switched off;
        on a panel the plugin draws itself, which has no backlight to switch, the
        ruler or a test line.
        """
        if self.pinned or self.held or self.aligning or self.menu is not None:
            return True
        return bool(set(self.panel.screens) - set(self.added)) if self.direct else not self.lit

    def renew(self, now):
        """Go over to the code an update has put in place of this client's.

        A restart would do it too, and is what this is instead of: it blanks the
        glass, and it lets go of the port, after which the text of an XGS 3100's
        panel was found sixteen cells along (os-xgs-npu issue 901). Nor is it the
        installers' to give: somebody may be standing in front of the panel.

        New files are taken once two looks in a row find the same ones, so not
        while they are being put in place, at a moment when nobody is using the
        panel, and only if the new code starts here and would draw this panel as
        it is drawn now. Anything else waits: for the next look, or for a restart.
        """
        self.code_due = now + CODE_SECONDS
        found = code_stamp()
        settled = found == self.code_seen
        self.code_seen = found
        if found is None or found == self.code or not settled or self.busy():
            return

        refused = ask_new_code(self.drawn())
        if refused is None:
            return
        if not refused:
            refused = self.go_over()
        self.code_due = now + CODE_RETRY_SECONDS
        if refused != self.code_refused and not _stopping:
            self.code_refused = refused
            log('the plugin was updated and the panel stays on the code it started with: %s' % refused,
                syslog.LOG_WARNING)

    def go_over(self):
        """Run the new code in place of this one; does not return, or says why it could not.

        In the same process, so its supervisor, the pidfiles and the log go on as
        they are. The connection this client has - the port of a panel it draws
        itself, or the one to LCDd - is left open across that and closed by the new
        client once it has drawn over one of its own (serve()). The port is then
        never let go, so nothing on its line changes, and what is on the glass
        stays there until the first whole screen of the new client; and LCDd is
        never without a client's screens, so it does not show its own.
        """
        if _stopping:
            return 'it was being stopped'
        log('the plugin was updated: the panel goes on with its new code')
        print('going over to the new code', file=sys.stderr, flush=True)
        kept = self.panel.sock.fileno()
        os.environ[HANDOVER] = str(kept)
        try:
            os.set_inheritable(kept, True)
            os.execv(PYTHON, [PYTHON, os.path.join(HERE, 'frontpanel.py'), 'client'])
        except OSError as failure:
            del os.environ[HANDOVER]
            os.set_inheritable(kept, False)
            return 'it could not be started: %s' % failure

    def order(self):
        """The screens in the order the settings asked for them.

        Not the order they happened to be added in: a screen that appeared
        later - the ports screen, after somebody installed os-linkhealth -
        belongs in its place rather than at the end.
        """
        wanted = [key for key in screens.chosen(self.options) if key in self.added]
        wanted += [key for key in self.added
                   if key not in wanted and key not in INTERNAL_SCREENS]
        return wanted

    def hold_shown(self):
        """Stop the rotation on whatever is on the glass now."""
        current = self.pinned or self.visible
        if current not in self.added or current in INTERNAL_SCREENS:
            order = self.order()
            current = order[0] if order else ''
        self.pin(current)

    def resume(self, now):
        """Give the screens back to the rotation once nobody has pressed a key for a while.

        Not a screen held by the hold key: that one waits for the key again.
        """
        if self.pinned and not self.held and now - self.pinned_at >= PINNED_SECONDS:
            self.unpin()

    def step(self, direction):
        order = self.order()
        if not order:
            return
        current = self.pinned or self.visible
        try:
            index = order.index(current)
        except ValueError:
            index = 0
        self.pin(order[(index + direction) % len(order)])

    # -- the menu ---------------------------------------------------------

    def open_menu(self):
        """The panel's menu, on the glass, with the feeder silent.

        Laid out as the vendor's own firmware lays out its menu on this hardware
        - see menu.py. `input` is the priority above everything else LCDd knows
        about, so the menu cannot be rotated out from under a finger. Nothing
        else is written while it is open: on a panel whose keys are polled, a
        quiet bus is a bus that does not swallow key presses.
        """
        root = panelmenu.tree(self.options, self.width, self.order(), ring=self.direct)
        self.menu = panelmenu.Menu(root, self.width)

        if MENU_SCREEN not in self.added:
            self.panel.send('screen_add %s' % MENU_SCREEN)
            self.panel.send('widget_add %s l1 string' % MENU_SCREEN)
            self.panel.send('widget_add %s l2 string' % MENU_SCREEN)
            self.added.append(MENU_SCREEN)
        self.draw_menu()

    def draw_menu(self):
        if self.menu is None:
            return
        self.menu_at = time.monotonic()
        # The timeout is LCDd's, in eighths of a second, and it is set again at
        # every press so that a menu somebody is still using is never taken away.
        self.panel.send('screen_set %s -name %s -priority input -timeout %d'
                        % (MENU_SCREEN, quoted('menu'), (MENU_SECONDS + 5) * 8))
        self.write(MENU_SCREEN, self.menu.lines())

    def close_menu(self):
        if self.menu is None:
            return
        self.menu = None
        if MENU_SCREEN in self.added:
            self.remove_screen(MENU_SCREEN)

    def role(self, name, action):
        return ROLE_BY_ACTION.get(action) or ROLE_BY_NAME.get(name)

    def menu_press(self, role):
        result = self.menu.press(role)
        if result is None:
            self.draw_menu()
            return

        kind = result[0]
        if kind == 'close':
            self.close_menu()
        elif kind == 'align':
            self.close_menu()
            self.start_aligning()
        elif kind == 'pin':
            self.close_menu()
            self.pin(result[1])
        elif kind in ('reboot', 'halt'):
            if not self.options.get('power', True):
                self.close_menu()
                return
            self.menu_at = time.monotonic()
            self.write(MENU_SCREEN, [screens.cut('Rebooting...' if kind == 'reboot'
                                                 else 'Shutting down...', self.width), ''])
            panelmenu.power(kind)

    # -- aligning a ring panel ---------------------------------------------

    def start_aligning(self):
        """The ruler on the glass, and the arrows moving it, until Enter or Escape.

        For a panel drawn as a ring (bridge.Direct). The same mode follows when
        the page puts the ruler up: while it is there the keys belong to it, so
        a press moves the text instead of the screens.
        """
        if not self.direct:
            return
        self.close_menu()
        if not self.panel.ruler_on:
            self.panel.show_ruler(MENU_SECONDS * 4)
        self.aligning = True
        self.aligning_at = time.monotonic()

    def stop_aligning(self):
        self.aligning = False
        self.panel.hide_ruler()
        log('front panel text aligned, offset %d' % self.panel.offset)

    def align_key(self, name, action):
        self.aligning_at = time.monotonic()
        role = self.role(name, action)
        if role == 'up':
            self.panel.shift(-1)
        elif role == 'down':
            self.panel.shift(1)
        elif role in ('select', 'back'):
            self.stop_aligning()

    # -- what a button does -----------------------------------------------

    def act(self, action, target):
        if action in ('next', 'previous') and not self.pinned:
            # The first press while the screens are rotating stops them where
            # they are, rather than moving on from a screen somebody was in the
            # middle of reading; from then on the key steps as it always did.
            self.hold_shown()
        elif action == 'next':
            self.step(1)
        elif action == 'previous':
            self.step(-1)
        elif action == 'menu':
            self.open_menu()
        elif action == 'back':
            self.unpin()
        elif action == 'pause':
            if self.held:
                self.unpin()
            else:
                self.hold_shown()
                self.held = bool(self.pinned)
        elif action == 'screen':
            self.pin(target)
        elif action == 'backlight':
            # Whether anything happens is the driver's business; LCDd takes the
            # command from any client and the ones that cannot do it ignore it.
            # On or off, in so many words: LCDd's own "toggle" changes nothing
            # for a client that has never said either.
            self.lit = not self.lit
            self.panel.send('backlight %s' % ('on' if self.lit else 'off'))
            self.hold_shown()
        elif action == 'none' and not self.pinned:
            # A key with nothing of its own to do still stops the rotation.
            self.hold_shown()

    def key(self, name):
        """What a press does.

        None of it is required for the plugin to work: the screens rotate on a
        timer and a panel whose keys never report is still a useful panel. The
        actions themselves come from the settings, because the map measured on
        one appliance is not a fact about anybody else's.
        """
        try:
            keypad.record_press(name)
        except Exception as failure:
            print('could not record key %s: %s' % (name, failure), file=sys.stderr)

        action, target = self.actions.get(name, ('none', ''))

        if self.direct and (self.aligning or self.panel.ruler_on):
            if not self.aligning:
                self.start_aligning()   # the page put the ruler up
            self.align_key(name, action)
            return

        if self.menu is not None:
            role = self.role(name, action)
            if role:
                self.menu_press(role)
            else:
                # A key with no part to play in the menu leaves it first, so it
                # cannot act from underneath it.
                self.close_menu()
                self.act(action, target)
        else:
            self.act(action, target)

        if self.pinned:
            # The stretch with no key that gives the screens back is counted
            # from the last press, whatever that press did.
            self.pinned_at = time.monotonic()

    # -- the loop ---------------------------------------------------------

    def handle(self, line):
        if line.startswith('listen '):
            self.visible = line.split(None, 1)[1].strip()
            if self.menu is None and self.visible not in INTERNAL_SCREENS:
                self.refresh_visible()
        elif line.startswith('key '):
            self.key(line.split(None, 1)[1].strip())
        elif line.startswith('huh?'):
            # LCDd refused something. Worth a line in the log and nothing more:
            # one rejected screen must not stop the other six.
            print('LCDd: %s' % line, file=sys.stderr)

    def serve(self):
        """One connection, for as long as it lasts."""
        self.connect()
        if self.direct:
            print('drawing the panel on %s directly, %dx%d'
                  % (self.options['device'], self.width, self.height), file=sys.stderr)
        else:
            print('connected to LCDd %s, protocol %s, %dx%d'
                  % (self.panel.version or '?', self.panel.protocol or '?',
                     self.width, self.height), file=sys.stderr)

        while not _stopping:
            # Faster while a key is expected, slower while idle. This is the
            # client's own reaction time rather than the driver's polling of
            # the wire, but it is the half we own, and answering a press in a
            # tenth of a second instead of half of one is what makes stepping
            # through a menu feel like a menu.
            wait = MENU_POLL if self.menu is not None else IDLE_POLL
            if self.port is not None:
                # Wake for whichever speaks first, LCDd or a key.
                select.select([self.panel.sock, self.port], [], [], wait)
                wait = 0.0
            for line in self.panel.drain(wait):
                self.handle(line)
            for name in self.read_port():
                self.key(name)

            if self.kept is not None:
                # The new client's screens are up over a connection of its own:
                # the one of the client before it goes, and its screens with it.
                os.close(self.kept)
                self.kept = None

            now = time.monotonic()

            if self.direct and self.panel.ruler_on and self.menu is not None:
                # The page put the ruler up over an open menu.
                self.close_menu()
            if self.aligning and (not self.panel.ruler_on
                                  or now - self.aligning_at >= MENU_SECONDS * 4):
                # The ruler went (a pick on the page, or its own timeout) or
                # nobody pressed anything for a while: the offset is already kept.
                self.aligning = False
                self.panel.hide_ruler()

            if self.menu is not None:
                # Nothing is written while the menu is up. A quiet bus is the
                # whole reason the keys are reliable on this appliance.
                if now - self.menu_at >= MENU_SECONDS:
                    self.close_menu()
                continue

            if now - self.content_at >= CONTENT_SECONDS:
                self.refresh_visible()
            if now - self.reload_at >= RELOAD_SECONDS:
                self.reload_at = now
                self.reload()
            if now - self.availability_at >= AVAILABILITY_SECONDS:
                self.refresh_screens()
            self.resume(now)
            if now >= self.code_due:
                self.renew(now)

    def run(self):
        """Keep serving, and keep coming back when LCDd goes away.

        LCDd is restarted whenever a setting changes, and the client outliving
        that is the difference between a settings page that works and one that
        needs the service stopped and started by hand afterwards.
        """
        while not _stopping:
            try:
                self.serve()
            except Exception as failure:
                if _stopping:
                    break
                print('lost LCDd: %s' % failure, file=sys.stderr)
            finally:
                self.panel.close()
                self.close_port()

            for _ in range(50):
                if _stopping:
                    break
                time.sleep(0.1)


def _on_term(signum, frame):
    global _stopping
    _stopping = True


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def display_size(options):
    """The display geometry, preferring what the driver actually reported."""
    fallback = config.geometry(options['size']) or (16, 2)
    panel = Panel()
    try:
        panel.open(CLIENT_NAME + '-size', timeout=2.0)
        size = (panel.width, panel.height) if panel.width and panel.height else fallback
    except (OSError, IOError):
        size = fallback
    finally:
        panel.close()
    return size


def probe():
    """Ask LCDd what it is, without drawing anything.

    A client that adds no screen changes nothing on the glass, so this is safe
    to call while somebody is watching the panel - which is exactly when the
    status page is open.
    """
    panel = Panel()
    try:
        greeting = panel.open(CLIENT_NAME + '-probe', timeout=2.0)
    except (OSError, IOError) as failure:
        return {'answering': False, 'error': str(failure)}
    finally:
        panel.close()

    return {
        'answering': True,
        'version': panel.version,
        'protocol': panel.protocol,
        'width': panel.width,
        'height': panel.height,
        'greeting': greeting,
    }


def start():
    """Build the configuration, start LCDd, then start the screen client."""
    options = config.settings()
    if not options['enabled']:
        return {'status': 'error',
                'message': 'The front panel is switched off. Turn it on under '
                           'System > Front Panel and save before starting it.'}

    built = config.build(options)
    if built.get('status') != 'ok':
        return built

    ensure_dirs()

    if config.draws_direct(options, appliance_entry()):
        # The plugin draws this panel itself; LCDd must not hold the port.
        if running(LCDD_PID) or running(LCDD_SUPERVISOR):
            terminate(LCDD_SUPERVISOR, LCDD_PID, 'LCDd')
        # LCDd's pidfiles go whether an LCDd was stopped just now or died long
        # ago and left them behind: no live process is named in them any more,
        # and on this panel nothing writes them.
        remove(LCDD_PID, LCDD_SUPERVISOR)
        mark_direct(True)
        if not running(CLIENT_PID):
            failure = start_client()
            if failure:
                return {'status': 'error', 'message': failure}
        log('started on %s, drawn by the plugin itself' % built['device'])
        answer = status()
        answer['config'] = built
        return answer

    # A speed that changed is a speed LCDd already read and is not using. It
    # only reads the file once, at startup, so honouring the new setting means
    # letting the old process go - which is what the settings page asks for
    # when it saves, whether it calls this start or restart.
    if built['changed'] and running(LCDD_PID):
        stop()

    # LCDd draws the panel from here on, whatever drew it before.
    mark_direct(False)

    if not running(LCDD_PID):
        rotate(LCDD_LOG)
        failure = spawn([DAEMON,
                         # -f first: it is what lets this call return before the
                         # thing it started has finished. See spawn().
                         '-f',
                         '-t', 'frontpanel-LCDd',
                         '-P', LCDD_SUPERVISOR,
                         '-p', LCDD_PID,
                         '-o', LCDD_LOG,
                         # newsyslog rotates this file and signals the supervisor
                         # named in the pidfile. -H is what makes that signal mean
                         # "close this file and open it again"; without it the
                         # supervisor would take SIGHUP as the end of its day.
                         '-H',
                         '-m', '3',
                         LCDD, '-f', '-c', config.LCDD_CONF], 'LCDd')
        if failure:
            return {'status': 'error', 'message': failure}

        deadline = time.monotonic() + STARTUP_SECONDS
        answer = probe()
        while not answer['answering'] and time.monotonic() < deadline:
            time.sleep(0.4)
            answer = probe()

        if not answer['answering']:
            return {'status': 'error',
                    'message': 'LCDd did not open its socket within %d seconds. What it '
                               'said while trying is below.' % STARTUP_SECONDS,
                    'log': log_tail(LCDD_LOG, 12)}

    if not running(CLIENT_PID):
        failure = start_client()
        if failure:
            return {'status': 'error', 'message': failure}

    log('started on %s with the %s driver' % (built['device'] or 'no device', built['driver']))
    answer = status()
    answer['config'] = built
    return answer


def stop():
    """Stop the client first, then LCDd.

    In that order on purpose: the client is what has screens on the glass, and
    letting it go first means LCDd tears down an empty display rather than one
    that is still being written to.
    """
    notes = []
    for supervisor, child, name in ((CLIENT_SUPERVISOR, CLIENT_PID, 'the screen client'),
                                    (LCDD_SUPERVISOR, LCDD_PID, 'LCDd')):
        message = terminate(supervisor, child, name)
        if message:
            notes.append(message)
    mark_direct(False)

    answer = {'status': 'ok', 'stopped': True}
    if notes:
        answer['notes'] = notes
    log('stopped')
    return answer


def restart():
    stop()
    return start()


def status():
    """Everything a person or a page needs to know at a glance."""
    options = config.settings()
    device = options['device']
    taken, getty = (config.getty_on(device) if device else (False, {}))

    answer = {
        'status': 'ok',
        'enabled': options['enabled'],
        'driver': options['driver'],
        'device': {
            'path': device,
            'present': bool(device) and os.path.exists(device),
            'getty': taken,
            'ttys': getty,
        },
        'config': {
            'path': config.LCDD_CONF,
            'exists': os.path.exists(config.LCDD_CONF),
            'written': int(os.path.getmtime(config.LCDD_CONF))
                       if os.path.exists(config.LCDD_CONF) else None,
        },
        'lcdd': {
            'running': bool(running(LCDD_PID)),
            'pid': running(LCDD_PID),
            'log': LCDD_LOG,
        },
        'client': {
            'running': bool(running(CLIENT_PID)),
            'pid': running(CLIENT_PID),
            'log': CLIENT_LOG,
        },
        'panel': probe(),
        'keys': keypad.report(options),
        'direct': config.draws_direct(options, appliance_entry()),
    }
    if answer['direct']:
        width, height = config.geometry(options['size']) or (16, 2)
        answer['panel'] = {'answering': answer['client']['running'], 'version': 'direct',
                           'protocol': '', 'width': width, 'height': height}

    complaints = log_tail(LCDD_LOG, 6, only_errors=True)
    if complaints:
        answer['lcdd']['complaints'] = complaints

    if answer['direct']:
        answer['running'] = answer['client']['running']
    else:
        answer['running'] = answer['lcdd']['running'] and answer['client']['running']
    return answer


def test(text='', seconds=5):
    """Write one line to the panel, then take it back.

    The line is the caller's where they wrote one - the settings page has a box
    for it - and the plugin's own where they did not, because somebody who only
    wants to know whether the panel answers should not have to invent words
    first. The second row carries the time either way: a clock that moved is
    the proof that what is on the glass arrived just now rather than an hour
    ago.

    The screen is raised to `alert` so it outranks the rotation, and given a
    timeout of its own in eighths of a second so that even if this process is
    killed in the middle of the test the panel returns to normal by itself.
    """
    seconds = max(1, min(30, int(seconds)))

    options = config.settings()
    if config.draws_direct(options, appliance_entry()):
        # No LCDd to hand the line to: the screen client draws this panel and
        # picks the line up from a file of its own.
        if not running(CLIENT_PID):
            return {'status': 'error',
                    'message': 'The panel is not running, so there is nothing to write to. '
                               'Start it first.'}
        width = (config.geometry(options['size']) or (16, 2))[0]
        lines = [screens.cut(text if text else 'Front Panel', width),
                 screens.cut('test %s' % time.strftime('%H:%M:%S'), width)]
        config.write_atomic(bridge.TEST_FILE, json.dumps({'lines': lines, 'seconds': seconds}))
        return {'status': 'ok', 'lines': lines, 'seconds': seconds, 'width': width,
                'height': (config.geometry(options['size']) or (16, 2))[1]}

    panel = Panel()
    try:
        panel.open(CLIENT_NAME + '-test', timeout=3.0)
    except (OSError, IOError) as failure:
        panel.close()
        return {'status': 'error',
                'message': 'The panel is not running, so there is nothing to write to '
                           '(%s). Start it first.' % failure}

    width = panel.width or (config.geometry(config.settings()['size']) or (16, 2))[0]
    lines = [screens.cut(text if text else 'Front Panel', width),
             screens.cut('test %s' % time.strftime('%H:%M:%S'), width)]

    try:
        panel.send('screen_add %s' % TEST_SCREEN)
        panel.send('screen_set %s -name %s -priority alert -duration %d -timeout %d'
                   % (TEST_SCREEN, quoted('test'), seconds * 8, (seconds + 2) * 8))
        panel.send('widget_add %s l1 string' % TEST_SCREEN)
        panel.send('widget_add %s l2 string' % TEST_SCREEN)
        panel.send('widget_set %s l1 1 1 %s' % (TEST_SCREEN, quoted(lines[0])))
        panel.send('widget_set %s l2 1 2 %s' % (TEST_SCREEN, quoted(lines[1])))

        refusals = [line for line in panel.drain(1.0) if line.startswith('huh?')]
        time.sleep(seconds)
        panel.send('screen_del %s' % TEST_SCREEN)
        refusals += [line for line in panel.drain(0.5) if line.startswith('huh?')]
    except (OSError, IOError) as failure:
        panel.close()
        return {'status': 'error', 'message': 'LCDd went away during the test: %s' % failure}
    finally:
        panel.close()

    answer = {'status': 'ok', 'lines': lines, 'seconds': seconds,
              'width': panel.width, 'height': panel.height}
    if refusals:
        answer['status'] = 'error'
        answer['message'] = 'LCDd refused part of the test: %s' % '; '.join(refusals)
    return answer


def start_client():
    """Start the screen client, assuming LCDd is already up."""
    return spawn([DAEMON,
                  '-f',   # as for LCDd: without it this call waits for the client
                  '-t', 'frontpanel-client',
                  '-P', CLIENT_SUPERVISOR,
                  '-p', CLIENT_PID,
                  '-o', CLIENT_LOG,
                  '-H',   # as above: newsyslog's SIGHUP reopens the file
                  '-m', '3',
                  PYTHON, os.path.join(HERE, 'frontpanel.py'), 'client'],
                 'the screen client')


def learn(seconds=20):
    """Find out which button is which, by asking somebody to press one.

    Measuring this panel's key map by hand took four rounds of "press that one
    three times and I will read the log". This is the same procedure with the
    log file and the round trips taken out, and it obeys the rule that made the
    hand measurement work at all: the screen feeder is stopped first.

    At 2400 baud the display and the keypad share one line. With screens
    changing every three seconds two thirds of the presses were lost; with the
    screen quiet, every one arrived. So this stops the feeder, writes one line
    to the panel and then says nothing more until the time is up.

    What it reports is the matrix position, not just the name. The name is only
    whatever LCDd.conf currently calls that position - on the reference panel
    the driver's default map called the down arrow "Enter" - so the position is
    the part that is actually a fact about the hardware. keys.py finds it two
    ways and says which: the driver writes the position out itself where the
    log holds that line, and where it does not, the map that was written for
    this panel is read backwards, which names the row the press came from
    because that is the table the driver used to name it in the first place.
    """
    seconds = max(3, min(120, int(seconds)))
    options = config.settings()

    if config.draws_direct(options, appliance_entry()):
        return {'status': 'error',
                'message': 'This panel is drawn by the plugin itself and LCDd is not running, '
                           'so its log has no keys in it. Use Learn the codes from the panel '
                           'on the Buttons tab.'}

    if not options['keypad']:
        return {'status': 'error',
                'message': 'The keypad is switched off in the settings, so nothing is '
                           'polling the keys. Turn it on and save first.'}

    answer = probe()
    if not answer['answering']:
        return {'status': 'error',
                'message': 'The panel is not running, so there is nothing to listen to. '
                           'Start it first.'}

    level = keypad.log_level()
    if level is not None and level < config.REPORT_LEVEL_KEYS:
        return {'status': 'error',
                'message': 'LCDd is writing its log at report level %d, and it does not '
                           'name a key at all below level %d - so a press would arrive '
                           'and leave nothing here to read. Save the settings with the '
                           'keypad switched on and restart the panel, which is what asks '
                           'LCDd for that level.' % (level, config.REPORT_LEVEL_KEYS)}

    # Stop the feeder, and remember whether it was ours to put back.
    feeding = bool(running(CLIENT_PID))
    if feeding:
        terminate(CLIENT_SUPERVISOR, CLIENT_PID, 'the screen client')

    panel = Panel()
    seen = []
    try:
        panel.open(CLIENT_NAME + '-learn', timeout=3.0)
        width = panel.width or (config.geometry(options['size']) or (16, 2))[0]

        panel.send('screen_add %s' % LEARN_SCREEN)
        panel.send('screen_set %s -name %s -priority input -timeout %d'
                   % (LEARN_SCREEN, quoted('learn'), (seconds + 5) * 8))
        panel.send('widget_add %s l1 string' % LEARN_SCREEN)
        panel.send('widget_add %s l2 string' % LEARN_SCREEN)
        panel.send('widget_set %s l1 1 1 %s'
                   % (LEARN_SCREEN, quoted(screens.cut('Press a button', width))))
        panel.send('widget_set %s l2 1 2 %s'
                   % (LEARN_SCREEN, quoted(screens.cut('listening %ds' % seconds, width))))

        # From here on the panel is not written to again. Everything below is a
        # file being read.
        offset = keypad.size(LCDD_LOG)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            arrived, offset = keypad.events(LCDD_LOG, offset)
            for event in arrived:
                if event not in seen:
                    seen.append(event)
                try:
                    keypad.record_press(event['key'])
                except Exception:
                    pass
            if seen:
                break
            time.sleep(0.2)

        panel.send('screen_del %s' % LEARN_SCREEN)
    except (OSError, IOError) as failure:
        return {'status': 'error', 'message': 'LCDd went away while listening: %s' % failure}
    finally:
        panel.close()
        if feeding:
            start_client()

    return {
        'status': 'ok',
        'seconds': seconds,
        'seen': seen,
        'heard': bool(seen),
        'feeder_stopped': feeding,
        'note': ('' if seen else
                 'Nothing arrived. The keys are polled rather than volunteered, so a '
                 'panel whose driver cannot read them stays silent however long you '
                 'listen - which is itself an answer worth having.'),
    }


def default_buttons():
    """The rows the button grid starts from on this appliance.

    One row per key the appliance table knows of, in the order the panel has
    them, each with the label printed on it, the byte it sends where that was
    measured, and the action the plugin gives that key when the grid says
    nothing. The page adds the ones the grid does not have yet; nothing here
    writes a setting.
    """
    try:
        _, panel = config.match_panel()
    except Exception:
        panel = {}

    codes = dict((name, '%02X' % code)
                 for code, name in config.key_codes({'keys': []}, panel).items())
    labels = panel.get('keylabels') or {}

    names = []
    for name in sorted(codes, key=lambda key: codes[key]):
        names.append(name)
    for name in (panel.get('keymap') or {}).values():
        if name not in names:
            names.append(name)
    for name in LEARN_ORDER:
        if name not in names:
            names.append(name)

    rows = []
    for name in names:
        rows.append({
            'key': name,
            'label': labels.get(name, ''),
            'code': codes.get(name, ''),
            'action': keypad.DEFAULT_ACTIONS.get(name, 'none'),
            'target': '',
        })
    return {'status': 'ok', 'buttons': rows, 'direct': bool(codes),
            'ring': config.draws_direct(config.settings(), panel)}


def learn_keys(names='', seconds=LEARN_SECONDS):
    """Ask for each key in turn on the glass, and say which byte it sent.

    The procedure that found this panel's keys by hand, without the hand: the
    service is stopped so the port is ours alone, the line is set up as LCDd
    sets it, and for every key the panel says "Press <key>" and waits. A byte
    that arrives is that key's code; a key already learned pressed again is
    ignored, so a double press cannot give two keys one code. When it is done
    the service is started again as it was.

    Nothing is saved here. The page writes the codes into the button grid,
    which is where a learned code outranks the appliance table.

    A panel whose keys are polled - the XG 330's - sends nothing unasked, and
    this hears nothing from it. That is an answer too: its keys are LCDd's to
    read, through the matrix map in the appliance table.
    """
    seconds = max(5, min(60, int(seconds)))
    options = config.settings()
    try:
        _, panel = config.match_panel()
    except Exception:
        panel = {}

    device = options['device']
    if not device or not os.path.exists(device):
        return {'status': 'error',
                'message': 'No serial port to listen on. Choose the panel\'s port in the '
                           'settings and apply them first.'}

    wanted = []
    for name in re.split(r'[,\s]+', names or ''):
        if _KEY_NAME.match(name) and name not in wanted:
            wanted.append(name)
    if not wanted:
        wanted = [row['key'] for row in options['keys']] or list(LEARN_ORDER)
    labels = dict(panel.get('keylabels') or {})
    labels.update((row['key'], row['label']) for row in options['keys'] if row['label'])

    was_running = bool(running(LCDD_PID) or running(CLIENT_PID))
    stop()

    width = (config.geometry(options['size']) or (16, 2))[0]
    learned = {}
    missing = []
    prompted = False
    port = None
    try:
        port = bridge.Port(device, config.serial_speed(options, panel), options['connection'])
        ring = config.draws_direct(options, panel)
        height = (config.geometry(options['size']) or (16, 2))[1]

        def prompt(lines):
            if ring:
                port.ring(lines, width, height, bridge.load_offset())
                return True
            return port.show(lines, width)

        for index, name in enumerate(wanted):
            prompted = prompt([screens.cut('Press %s' % (labels.get(name) or name), width),
                               screens.cut('key %d of %d, %ds' % (index + 1, len(wanted), seconds),
                                           width)])
            deadline = time.monotonic() + seconds
            code = None
            while code is None:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                byte = port.wait(left)
                if byte is None:
                    break
                if byte not in learned.values():
                    code = byte
            if code is None:
                missing.append(name)
            else:
                learned[name] = code
        prompt([screens.cut('Learned %d of %d' % (len(learned), len(wanted)), width), ''])
        time.sleep(1.5)
    except OSError as failure:
        return {'status': 'error', 'message': 'Could not use %s: %s' % (device, failure)}
    finally:
        if port is not None:
            port.close()
        if was_running and options['enabled']:
            start()

    answer = {
        'status': 'ok',
        'keys': wanted,
        'learned': dict((name, '%02X' % code) for name, code in learned.items()),
        'missing': missing,
        'prompted': prompted,
        'restarted': was_running and options['enabled'],
    }
    if not learned:
        answer['note'] = ('Nothing arrived. This panel does not send its keys unasked; if they '
                          'work at all, LCDd reads them by polling, through the appliance '
                          'table\'s key map.')
    return answer


def align(what=''):
    """Line up the text on a panel drawn as a ring.

        align show     the ruler on the glass, for three minutes
        align <0-39>   which ruler character is in the top left corner; that
                       is where the cursor is, and it is kept
        align hide     the ruler away again

    The ruler is forty different characters drawn with the offset kept now,
    so the one in the corner says by how far that offset is out.
    """
    options = config.settings()
    if not config.draws_direct(options, appliance_entry()):
        return {'status': 'error',
                'message': 'This panel is drawn by LCDd, which places its own text; there is '
                           'nothing to align.'}
    if not running(CLIENT_PID):
        return {'status': 'error',
                'message': 'The panel is not running. Start it first.'}

    what = (what or '').strip()
    ring = len(bridge.RULER)
    if what == 'show':
        config.write_atomic(bridge.ALIGN_FILE, json.dumps({'show': True, 'seconds': 180}))
        return {'status': 'ok', 'ruler': bridge.RULER, 'offset': bridge.load_offset()}
    if what == 'hide':
        config.write_atomic(bridge.ALIGN_FILE, json.dumps({'show': False}))
        return {'status': 'ok'}
    if what.isdigit() and int(what) < ring:
        offset = (bridge.load_offset() - int(what)) % ring
        bridge.save_offset(offset)
        config.write_atomic(bridge.ALIGN_FILE, json.dumps({'show': False}))
        log('front panel text aligned from the page, offset %d' % offset)
        return {'status': 'ok', 'offset': offset}
    return {'status': 'error', 'message': 'align takes show, hide, or a number from 0 to %d' % (ring - 1)}


def presses():
    """The presses the screen client has recorded, newest last - for the page's drawing.

    Read from the client's own record and nothing else, so it costs one small
    file and can be asked for every second or two while somebody stands at the
    panel with the Buttons tab open.
    """
    stored = keypad.load_record()
    return {
        'status': 'ok',
        'counts': stored.get('counts') or {},
        'presses': (stored.get('presses') or [])[-10:],
        'now': int(time.time()),
    }


def screens_now():
    """What every screen would show at this moment, for the GUI preview."""
    options = config.settings()
    width, height = display_size(options)
    return {
        'status': 'ok',
        'width': width,
        'height': height,
        'screens': screens.catalogue(width, height, options),
    }


def panels():
    """The appliance table, joined to what this machine says it is.

    The match is a proposal and is labelled as one. Nothing here applies it -
    the settings page offers it and the owner presses Apply, because a wrong
    driver writing to the wrong serial port is not a mistake a plugin should
    make on its own initiative.
    """
    table = config.load_panels()
    fields = config.smbios()
    key, entry = config.match_panel(table, fields)

    ports = []
    for device in config.serial_devices():
        taken, detail = config.getty_on(device)
        # `ttys` is the line out of /etc/ttys, as a line, because that is what
        # the settings page puts under the port for somebody to check against
        # the file. The parts it was read as are handed over too, under a name
        # of their own, rather than one field trying to be both and arriving on
        # the page as the word "object".
        ports.append({
            'device': device,
            'getty': taken,
            'ttys': detail.get('line', ''),
            'ttys_detail': detail,
        })

    options = config.settings()
    return {
        'status': 'ok',
        'smbios': fields,
        'match': key,
        # A proposal is an entry with a driver to propose. One that proposes none - the general entry,
        # a desktop with no front panel - is a hint and is shown as one, with nothing to put in the
        # settings and no "nobody has confirmed this proposal" under it.
        'matched': key != 'generic' and bool(entry.get('driver')),
        'panel': entry,
        'confirmed': bool(entry.get('confirmed')),
        # Whether the plugin draws this panel itself, as the saved settings stand: the
        # settings tab hides the heartbeat there and offers Align the text.
        'ring': config.draws_direct(options, entry),
        # The saved settings this entry would change, for the settings tab's hint.
        'differs': config.differences(options, entry) if key != 'generic' else [],
        'drivers': config.installed_drivers(),
        'devices': ports,
    }


def takeover():
    """What a running client asks this code before it goes over to it (ask_new_code()).

    A start, up to the panel: this code loads, reads the settings and finds the
    appliance, and says how it would draw the panel. The panel is not touched -
    it is the running client's still. `quiet` is false in the middle of an
    update, of this plugin's packages or of OPNsense, and at boot.
    """
    import selfcheck_core
    options = config.settings()
    return {
        'status': 'ok',
        'quiet': selfcheck_core.quiet(),
        'enabled': options['enabled'],
        'drawn': Client(options).drawn(),
    }


def diagnostics():
    """The two reports the settings page reads side by side, in one answer.

    They are written separately and stay separate here - what the keys have
    done, and what this machine looks like from the outside - because the page
    shows them in two boxes and reads each from under its own name. Asking for
    them together is not only one round trip instead of two: it means the key
    counts and the list of serial ports on that page describe the same second.
    """
    return {
        'status': 'ok',
        'keys': keypad.report(),
        'panels': panels(),
    }


def main(argv):
    command = argv[1] if len(argv) > 1 else 'status'

    if command == 'mode':
        # One word for the rc script: who draws the panel.
        print('direct' if config.draws_direct(config.settings(), appliance_entry()) else 'lcdd')
        return 0

    if command == 'client':
        signal.signal(signal.SIGTERM, _on_term)
        signal.signal(signal.SIGINT, _on_term)
        ensure_dirs()
        log('frontpanel.py, from os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel)')
        try:
            config.write_atomic(RENEWS, '%d\n' % os.getpid(), 0o644)
        except OSError:
            pass
        kept = handed_over()
        options = config.settings()
        while kept is not None and not options['enabled'] and not _stopping:
            # Switched on a moment ago, for the client this one takes over from:
            # OPNsense is writing config.xml, and what was read is the defaults.
            time.sleep(0.5)
            options = config.settings()
        Client(options, kept).run()
        return 0

    handlers = {
        'build-config': lambda: config.build(),
        'start': start,
        'stop': stop,
        'restart': restart,
        'status': status,
        # One question for the installers: is the panel switched on in this machine's settings?
        'enabled': lambda: {'status': 'ok', 'enabled': config.settings()['enabled']},
        'screens': screens_now,
        'keys': lambda: keypad.report(),
        'learn': lambda: learn(argv[2] if len(argv) > 2 and argv[2] else 20),
        'learn-keys': lambda: learn_keys(argv[2] if len(argv) > 2 else ''),
        'buttons': default_buttons,
        'presses': presses,
        'align': lambda: align(argv[2] if len(argv) > 2 else ''),
        'panels': panels,
        'takeover': takeover,
        'diagnostics': diagnostics,
        # The text is whatever the settings page put in the box, and an empty
        # box is a perfectly good request: test() has a line of its own for it.
        'test': lambda: test(argv[2] if len(argv) > 2 else ''),
    }

    handler = handlers.get(command)
    if handler is None:
        print(json.dumps({'status': 'error', 'message': 'unknown command: %s' % command}))
        return 1

    try:
        answer = handler()
    except Exception as failure:
        # The answer is the point of pressing the button, so it is printed even
        # when it is bad news, and the non-zero exit is left for the shell.
        print(json.dumps({'status': 'error', 'message': str(failure)}))
        return 1

    print(json.dumps(answer))
    return 0 if answer.get('status') == 'ok' else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
