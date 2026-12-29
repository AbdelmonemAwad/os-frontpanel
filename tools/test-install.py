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
"""What the installer, the package's post-install and the removal do with the service, run in a temporary root.

The scripts are run with sh from a copy of the repository in which their absolute paths are moved into the
temporary root, and stand-ins answer for what only a firewall has: configctl, service, OPNsense's
rc.configure_plugins and run_migrations.php, LCDd. The rc script is a stand-in too, of three commands: status
says whether the file "up" is there, onestart makes it, onestop takes it away. A stand-in for install leaves
out -o root -g wheel, which a test run by anyone cannot take.

What is checked: a new install with nothing in the settings, or with the panel off in them, starts nothing and
says that the panel stays dark; one with the panel on in them starts it, through configd, and says so, or says
that it did not start; an install over the plugin, and an upgrade of the package, start nothing that stands
stopped and say how to; one that runs is left running and is said to; and a removal followed by a new install
has the panel lit again.

    python3 tools/test-install.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = ['install/install.sh', 'install/uninstall.sh', 'pkg/post-install.sh', 'src/opnsense/scripts/frontpanel/place-menu.sh',
           'src/opnsense/scripts/frontpanel/config.py']
RC = '/usr/local/etc/rc.d/frontpanel'
SCRIPT = '/usr/local/opnsense/scripts/frontpanel/frontpanel.py'
SETTINGS = '<opnsense><OPNsense><FrontPanel><general><enabled>%s</enabled></general></FrontPanel></OPNsense></opnsense>'
NOTHING = '<opnsense><OPNsense/></opnsense>'
DARK = 'nothing is running yet: the panel stays dark until it is enabled on that page'
STARTED = 'the panel was switched on in the settings kept from before, so it was started'
NOT_STARTED = 'the panel was switched on in the settings kept from before, and did not start:'
STANDS = 'the panel is switched on and is not running: start it from the page, or with:'
OLD_CODE = 'the panel is still running the code that was installed before this one: until it is restarted it'
RENEWS = 'the panel goes over to this version by itself within a few minutes, without a restart'

failures = 0
checks = 0


def check(name, got, want):
    global failures, checks
    checks += 1
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


class Box:
    """A temporary root, a copy of the repository whose scripts work in it, and the stand-ins."""

    def __init__(self, tmp):
        self.fake = os.path.join(tmp, 'root')
        self.repo = os.path.join(tmp, 'repo')
        self.bin = os.path.join(tmp, 'bin')
        self.calls = os.path.join(tmp, 'calls')
        self.up = os.path.join(tmp, 'up')
        self.refuses = os.path.join(tmp, 'refuses')
        os.makedirs(self.fake)
        os.makedirs(self.bin)
        shutil.copytree(ROOT, self.repo, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc'))
        for script in SCRIPTS:
            path = os.path.join(self.repo, script)
            text = open(path, encoding='utf-8').read()
            # a path where one starts, not one inside another
            text = re.sub(r'(?<![\w/.-])(/usr/local/|/var/lib/php/tmp|/var/log/frontpanel|/var/db/|/var/run/|/conf/config\.xml)',
                          lambda m: self.fake + m.group(1), text)
            text = text.replace('/usr/sbin/daemon -f ', 'echo daemon ').replace('/bin/pkill ', 'echo pkill ')
            self.write(path, text)
        # frontpanel.py is run by its first line, which names the firewall's python3: the test's own here
        path = os.path.join(self.repo, 'src/opnsense/scripts/frontpanel/frontpanel.py')
        first, rest = open(path, encoding='utf-8').read().split('\n', 1)
        assert first == '#!/usr/local/bin/python3', first
        self.write(path, '#!%s\n%s' % (sys.executable, rest))
        # the rc script: whether the panel is up is one file
        self.write(os.path.join(self.repo, 'src/etc/rc.d/frontpanel'),
                   '#!/bin/sh\necho "rc.d/frontpanel $1" >> {calls}\ncase "$1" in\n*status) [ -f {up} ] ;;\n'
                   'onestart) [ -f {refuses} ] && exit 1; touch {up} ;;\nonestop) rm -f {up} ;;\nesac\n'
                   .format(calls=self.calls, up=self.up, refuses=self.refuses))
        # configd: the action it is asked for, as actions_frontpanel.conf writes it
        self.stub('configctl', 'echo "configctl $*" >> {calls}\ncase "$*" in "frontpanel start") {rc} onestart || echo "Error (1)" ;; esac'
                  .format(calls=self.calls, rc=self.fake + RC))
        self.stub('service', 'echo "service $*" >> %s' % self.calls)
        self.stub('php', 'exit 0')
        real = shutil.which('install', path=os.defpath) or '/usr/bin/install'
        self.stub('install', 'a=""\nwhile [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2 ;; *) a="$a \'$1\'"; shift ;; '
                             'esac; done\neval exec %s $a' % real)
        self.write(self.fake + '/usr/local/sbin/LCDd', '#!/bin/sh\n', 0o755)
        self.settings(NOTHING)

    @staticmethod
    def write(path, text, mode=0o644):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(text)
        os.chmod(path, mode)

    def stub(self, name, body):
        self.write(os.path.join(self.bin, name), '#!/bin/sh\n' + body + '\n', 0o755)

    def settings(self, text):
        self.write(self.fake + '/conf/config.xml', text)

    def running(self, wanted=None):
        if wanted is True:
            self.write(self.up, '')
        elif wanted is False and os.path.exists(self.up):
            os.remove(self.up)
        return os.path.exists(self.up)

    def run(self, script, env=None):
        """The script's exit, its last lines about the service, and what it asked of configd for it."""
        if os.path.exists(self.calls):
            os.remove(self.calls)
        environ = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        environ.pop('PKG_UPGRADE', None)
        environ.update(env or {})
        done = subprocess.run(['sh', os.path.join(self.repo, script)], env=environ, capture_output=True, text=True, timeout=300)
        lines = (done.stdout + done.stderr).splitlines()
        self.said = lines
        asked = [c for c in self.called() if c.startswith('configctl frontpanel') or c.endswith(('onestart', 'onestop'))]
        return done.returncode, asked

    def called(self):
        try:
            return open(self.calls, encoding='utf-8').read().splitlines()
        except OSError:
            return []

    def package(self):
        """What the package's files are before its post-install runs: src/ laid down, runnable where it must be."""
        shutil.copytree(os.path.join(self.repo, 'src'), self.fake + '/usr/local', dirs_exist_ok=True)
        for name in (RC, SCRIPT, '/usr/local/opnsense/scripts/frontpanel/place-menu.sh'):
            os.chmod(self.fake + name, 0o755)


ASKED = ['configctl frontpanel start', 'rc.d/frontpanel onestart']


def said(box, *lines):
    return [line in box.said for line in lines]


with tempfile.TemporaryDirectory() as tmp:
    box = Box(tmp)

    # what the installers ask of the plugin
    done = subprocess.run([sys.executable, '-B', os.path.join(box.repo, 'src/opnsense/scripts/frontpanel/frontpanel.py'), 'enabled'],
                          capture_output=True, text=True)
    check('frontpanel.py enabled, nothing in the settings: off', (done.returncode, json.loads(done.stdout)),
          (0, {'status': 'ok', 'enabled': False}))
    box.settings(SETTINGS % '1')
    done = subprocess.run([sys.executable, '-B', os.path.join(box.repo, 'src/opnsense/scripts/frontpanel/frontpanel.py'), 'enabled'],
                          capture_output=True, text=True)
    check('frontpanel.py enabled, switched on: on', (done.returncode, json.loads(done.stdout)), (0, {'status': 'ok', 'enabled': True}))

    # install.sh on a machine that was never asked, and on one where the panel is off
    for name, settings in (('nothing in the settings', NOTHING), ('off in the settings', SETTINGS % '0')):
        box.settings(settings)
        rc, asked = box.run('install/install.sh')
        check('install.sh, new, %s: nothing started, and said so' % name, (rc, asked, box.running(), said(box, DARK, STARTED)),
              (0, [], False, [True, False]))
        box.run('install/uninstall.sh')
        check('uninstall.sh: the rc script gone', os.path.exists(box.fake + RC), False)

    # with the panel on in the settings kept from before
    box.settings(SETTINGS % '1')
    rc, asked = box.run('install/install.sh')
    check('install.sh, new, on in the settings: started through configd, and said so',
          (rc, asked, box.running(), said(box, STARTED, DARK)), (0, ASKED, True, [True, False]))

    # over the plugin as it is
    rc, asked = box.run('install/install.sh')
    check('install.sh over a running panel: left running, the old code said',
          (rc, asked, box.running(), said(box, OLD_CODE, STARTED, DARK)), (0, [], True, [True, False, False]))
    # what daemon(8) writes, and what a screen client that goes over to new code by itself writes
    for name, client, renews, wanted in (('goes over to new code by itself', '4711', '4711\n', [False, True]),
                                         ('does not, after one that did', '4712', '4711\n', [True, False])):
        box.write(box.fake + '/var/run/frontpanel/client.pid', client)
        box.write(box.fake + '/var/run/frontpanel/client.renews', renews)
        rc, asked = box.run('install/install.sh')
        check('install.sh over a panel whose client %s' % name,
              (rc, asked, box.running(), said(box, OLD_CODE, RENEWS)), (0, [], True, wanted))
    box.running(False)
    rc, asked = box.run('install/install.sh')
    check('install.sh over one that stands stopped: not started, how to said',
          (rc, asked, box.running(), said(box, STANDS, '  configctl frontpanel start', DARK)), (0, [], False, [True, True, False]))

    # removed and installed again
    box.running(True)
    rc, asked = box.run('install/uninstall.sh')
    check('uninstall.sh: the panel stopped', (rc, asked, box.running()), (0, ['rc.d/frontpanel onestop'], False))
    rc, asked = box.run('install/install.sh')
    check('install.sh after a removal: the panel lit again', (rc, asked, box.running()), (0, ASKED, True))

    # one that does not start
    box.run('install/uninstall.sh')
    box.write(box.refuses, '')
    rc, asked = box.run('install/install.sh')
    check('install.sh, on in the settings and refused: said, and the install stands',
          (rc, asked, box.running(), said(box, NOT_STARTED, STARTED)), (0, ASKED, False, [True, False]))
    os.remove(box.refuses)

    # the package's post-install, the same
    for name, settings, env, before, want in (
            ('new, nothing in the settings', NOTHING, {}, False, ([], False, [True, False, False])),
            ('new, off in the settings', SETTINGS % '0', {}, False, ([], False, [True, False, False])),
            ('new, on in the settings', SETTINGS % '1', {}, False, (ASKED, True, [False, True, False])),
            ('an upgrade over a running panel', SETTINGS % '1', {'PKG_UPGRADE': 'true'}, True, ([], True, [False, False, False])),
            ('an upgrade over one that stands stopped', SETTINGS % '1', {'PKG_UPGRADE': 'true'}, False, ([], False, [False, False, True]))):
        shutil.rmtree(box.fake + '/usr/local/opnsense', ignore_errors=True)
        box.package()
        box.settings(settings)
        box.running(before)
        rc, asked = box.run('pkg/post-install.sh', env)
        check('post-install.sh, %s' % name, (rc, asked, box.running(), said(box, DARK, STARTED, STANDS)), (0,) + want)
    box.running(False)
    box.write(box.refuses, '')
    rc, asked = box.run('pkg/post-install.sh')
    check('post-install.sh, on in the settings and refused: said', (rc, asked, said(box, NOT_STARTED, STARTED)), (0, ASKED, [True, False]))

print('%d checks, %d failed' % (checks, failures))
sys.exit(1 if failures else 0)
