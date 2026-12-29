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
"""An update of the plugin while the panel runs: the screen client goes over to the new code by itself.

The client is run as the service runs it, from a copy of its files whose paths are in a temporary folder,
and that copy is updated under it: file by file with a rename, as pkg does, and written over in place, as cp
does. Every release here writes its own name on the panel, so the glass says which code draws it.

A panel the plugin draws itself has a pseudo-terminal for its port: every write is one whole screen, none of
them blank, and the port is never let go - the far end of a pseudo-terminal says so when it is. A panel LCDd
draws has a stand-in for LCDd, which works in the order LCDd's own loop does - what clients sent is read and
the ones that left are dropped, then what was read is carried out, then the glass is drawn - and never has to
draw without a client's screen.

And what keeps the client on the code it has: new code that does not start, or that would draw the panel
another way, an update still going on, a file that is not there, and somebody at the panel.

Needs termios and a pseudo-terminal, as the runner and FreeBSD have; without them it says so and skips.

    python3 tools/test-renew.py"""
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel')
failures = 0


def check(name, got, want):
    global failures
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


if importlib.util.find_spec('termios') is None or not hasattr(os, 'openpty'):
    print('skip: no termios or pseudo-terminal here')
    sys.exit(0)


def until(condition, seconds=12.0):
    """Whether it came true within that long."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


class Glass(object):
    """The far end of the port of a panel the plugin draws: whole screens of forty cells round a ring."""

    WIDTH, CELLS = 20, 40

    def __init__(self):
        self.master, self.slave = os.openpty()
        self.path = os.ttyname(self.slave)
        self.cells = [' '] * self.CELLS
        self.cursor = 0
        self.screens = []       # the glass after each whole screen
        self.let_go = 0         # looks that found nobody holding the port
        self.done = False
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        while not self.done:
            ready, _, _ = select.select([self.master], [], [], 0.05)
            if not ready:
                continue
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                chunk = b''
            if not chunk:
                self.let_go += 1        # an error on Linux, the end of a file on FreeBSD
                time.sleep(0.02)
                continue
            for byte in chunk:
                self.cells[self.cursor] = chr(byte)
                self.cursor = (self.cursor + 1) % self.CELLS
                if self.cursor == 0:
                    self.screens.append(''.join(self.cells))

    def alone(self):
        """This side lets the port go: from here on only the client holds it."""
        os.close(self.slave)

    def shows(self):
        return ''.join(self.cells[:self.WIDTH]).rstrip()

    def press(self, letter):
        os.write(self.master, letter)

    def close(self):
        self.done = True
        self.thread.join(1.0)
        os.close(self.master)


class Server(object):
    """LCDd, as far as the screen client speaks to it."""

    def __init__(self):
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        self.clients = {}
        self.current = None     # (client, screen) on the glass
        self.came = 0           # clients that put up a screen
        self.without = 0        # drawings with no client's screen, once there had been one
        self.done = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while not self.done:
            arrived = []
            ready, _, _ = select.select([self.listener] + list(self.clients), [], [], 0.05)
            for sock in ready:
                if sock is self.listener:
                    self.clients[sock.accept()[0]] = {'buffer': b'', 'screens': {}}
                    continue
                try:
                    chunk = sock.recv(65536)
                except OSError:
                    chunk = b''
                if not chunk:
                    del self.clients[sock]
                    sock.close()
                    continue
                client = self.clients[sock]
                client['buffer'] += chunk
                *lines, client['buffer'] = client['buffer'].split(b'\n')
                arrived += [(sock, line.decode()) for line in lines]
            for sock, line in arrived:
                self._command(sock, line)
            self._draw()

    def _command(self, sock, line):
        screens, words = self.clients[sock]['screens'], shlex.split(line)
        if words[0] == 'hello':
            sock.sendall(b'connect LCDproc 0.5.9 protocol 0.3 lcd wid 16 hgt 2 cellwid 5 cellhgt 8\n')
            return
        if words[0] == 'screen_add':
            self.came += 0 if screens else 1
            screens[words[1]] = {}
        elif words[0] == 'screen_del':
            screens.pop(words[1], None)
        elif words[0] == 'widget_set':
            screens[words[1]][words[2]] = words[5]
        sock.sendall(b'success\n')

    def _draw(self):
        up = [(sock, key) for sock, client in self.clients.items() for key in client['screens']]
        if not up:
            self.without += 1 if self.came else 0
            self.current = None
        elif self.current not in up:
            self.current = up[0]
            up[0][0].sendall(b'listen %s\n' % up[0][1].encode())

    def shows(self):
        current = self.current
        try:
            return self.clients[current[0]]['screens'][current[1]].get('l1', '').rstrip()
        except (KeyError, TypeError):
            return ''

    def close(self):
        self.done = True
        self.thread.join(1.0)
        for sock in [self.listener] + list(self.clients):
            sock.close()


class Box(object):
    """A firewall's part of it: the settings, and the client's files with their paths in here."""

    MACHINE = {'planar.maker': 'Sophos', 'planar.product': 'XGS', 'planar.version': '17',
               'system.version': '3300r1'}

    def __init__(self, folder, machine=None, device='', size='20x2', port=0):
        self.folder = folder
        self.scripts = os.path.join(folder, 'scripts')
        self.port = port
        self.settings = {'enabled': '1', 'driver': 'hd44780', 'connection': 'ezio', 'device': device,
                         'size': size, 'keypad': '1', 'screens': 'message', 'message': 'on RELEASE',
                         'message2': 'second row', 'screen_seconds': '60'}
        os.makedirs(self.scripts)
        self.save()
        self.program('kenv', ''.join('echo \'smbios.%s="%s"\'\n' % item for item in (machine or self.MACHINE).items()))
        self.program('pgrep', 'exit 1\n')        # no pkg and no opnsense-update runs
        self.files = {}
        for name in os.listdir(SCRIPTS):
            if name.endswith(('.py', '.json')):
                with open(os.path.join(SCRIPTS, name), encoding='utf-8') as handle:
                    self.files[name] = self.placed(handle.read())
        self.client = None

    def placed(self, text):
        """A file with its paths in this folder, seconds where it has minutes, and its log in the client's."""
        text = text.replace("PYTHON = '/usr/local/bin/python3'", 'PYTHON = %r' % sys.executable)
        text = text.replace('    syslog.syslog(level, message)\n',
                            "    print('system log: %s' % message, file=sys.stderr, flush=True)\n")
        text = re.sub(r"'(/var/|/tmp/|/conf/|/usr/local/etc/|/bin/kenv|/bin/pgrep)",
                      lambda found: "'%s%s" % (self.folder, found.group(1)), text)
        for name, wanted, quick in (('PORT', '13666', self.port), ('CODE_SECONDS', '60', 0.4),
                                    ('CODE_RETRY_SECONDS', '600', 0.8), ('PINNED_SECONDS', '120', 4),
                                    ('RELOAD_SECONDS', '5', 0.2), ('IDLE_POLL', '0.5', 0.1)):
            text = re.sub(r'(?m)^%s = %s$' % (name, wanted), '%s = %s' % (name, quick), text)
        return text

    def program(self, name, body):
        os.makedirs(os.path.join(self.folder, 'bin'), exist_ok=True)
        path = os.path.join(self.folder, 'bin', name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('#!/bin/sh\n' + body)
        os.chmod(path, 0o755)

    def save(self, **fields):
        self.settings.update(fields)
        path = os.path.join(self.folder, 'conf', 'config.xml')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'w', encoding='utf-8') as handle:
            handle.write('<opnsense><OPNsense><FrontPanel><general>%s</general></FrontPanel></OPNsense></opnsense>'
                         % ''.join('<%s>%s</%s>' % (name, value, name) for name, value in self.settings.items()))
        os.replace(path + '.new', path)

    def release(self, name, rename=True, without=(), **changed):
        """The plugin's files as a release of that name has them, put in place over the ones there."""
        for file, text in self.files.items():
            path = os.path.join(self.scripts, file)
            if file in without:
                os.unlink(path)
                continue
            if file == 'screens.py':
                text += ("\n\n_render = render\n\n\ndef render(key, width, height, options):\n"
                         "    lines = _render(key, width, height, options)\n"
                         "    return lines and [lines[0].replace('RELEASE', %r), lines[1]]\n" % name)
            text = changed.get(os.path.splitext(file)[0], lambda same: same)(text)
            with open(path + '.new' if rename else path, 'w', encoding='utf-8') as handle:
                handle.write(text)
            if rename:
                os.replace(path + '.new', path)

    def start(self):
        # Without bytecode kept beside the files: Python tells an old copy of it by the source's second and
        # size, and two releases here can share both.
        self.log = open(os.path.join(self.folder, 'client.log'), 'ab')
        self.client = subprocess.Popen([sys.executable, os.path.join(self.scripts, 'frontpanel.py'), 'client'],
                                       env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'),
                                       stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log)

    def up(self):
        """Whether the process that was started still runs: the same one, whatever code it runs."""
        return self.client.poll() is None

    def said(self):
        with open(os.path.join(self.folder, 'client.log'), encoding='utf-8') as handle:
            return handle.read()

    def went(self):
        """How often it went over to new code."""
        return self.said().count('going over to the new code')

    def holds(self, path):
        """How many of the client's files are open on this one, where the system says so."""
        folder = '/proc/%d/fd' % self.client.pid
        if not os.path.isdir(folder):
            return 1
        return [os.readlink(os.path.join(folder, name)) for name in os.listdir(folder)].count(path)

    def stop(self):
        if self.client is not None and self.up():
            self.client.send_signal(signal.SIGTERM)
            try:
                self.client.wait(8)
            except subprocess.TimeoutExpired:
                self.client.kill()
                self.client.wait()
        self.log.close()


folder = tempfile.mkdtemp()
glass = server = box = None
try:
    # ---- the files looked at are the ones the client runs --------------------------------------------
    listed = subprocess.run([sys.executable, '-B', '-c',
                             'import json, os, sys\nsys.path.insert(0, %r)\nimport frontpanel\n'
                             'here = {os.path.basename(m.__file__) for m in list(sys.modules.values())\n'
                             '        if os.path.dirname(getattr(m, "__file__", None) or "") == %r}\n'
                             'print(json.dumps([sorted(here | {"panels.json"}), sorted(frontpanel.CODE)]))'
                             % (SCRIPTS, SCRIPTS)], capture_output=True, text=True)
    ran, looked_at = json.loads(listed.stdout)
    check('the files an update is noticed by are the ones the client loads', looked_at, ran)

    # ---- what a start would take away from the panel -------------------------------------------------
    sys.path.insert(0, SCRIPTS)
    import frontpanel

    class Screens(object):
        def __init__(self, names):
            self.screens = dict.fromkeys(names)

    def busy(direct, names=('identity',), **fields):
        one = frontpanel.Client.__new__(frontpanel.Client)
        one.direct, one.panel, one.added = direct, Screens(names), ['identity']
        one.pinned, one.held, one.aligning, one.menu, one.lit = '', False, False, None, True
        for name, value in fields.items():
            setattr(one, name, value)
        return one.busy()

    for name, got, want in (
            ('the screens going round', [busy(True), busy(False)], [False, False]),
            ('a screen a key stopped them on', [busy(True, pinned='identity'), busy(False, pinned='identity')],
             [True, True]),
            ('a screen the hold key holds', [busy(True, held=True), busy(False, held=True)], [True, True]),
            ('the menu', [busy(True, menu=0), busy(False, menu=0)], [True, True]),
            ('the picture being moved with the keys', busy(True, aligning=True), True),
            ("the page's test line or ruler", busy(True, names=('identity', '_test')), True),
            ('a backlight a key switched off, which only LCDd can', [busy(True, lit=False), busy(False, lit=False)],
             [False, True])):
        check('somebody is at the panel: %s' % name, got, want)

    # ---- when new files are asked, look by look --------------------------------------------------------
    said, answers = [], {'d': None, 'e': 'it does not start', 'f': 'it does not start'}
    frontpanel.log = lambda message, level=None: said.append(message)
    one = frontpanel.Client.__new__(frontpanel.Client)
    one.direct, one.panel, one.added, one.options = True, Screens(()), [], {'device': 'x', 'size': '20x2'}
    one.pinned, one.held, one.aligning, one.menu = '', False, False, None
    one.code = one.code_seen = 'a'
    one.code_refused = ''
    looks = []
    for now, found in enumerate('aabcddeeff'):
        asked = []
        frontpanel.code_stamp = lambda found=found: found
        frontpanel.ask_new_code = lambda drawn, found=found: (asked.append(drawn), answers.get(found))[1]
        one.renew(now)
        looks.append((found, asked, one.code_due - now))
    check('new files are asked once two looks in a row find the same, and after a refusal later than else', looks,
          [(found, [[True, 'x', '20x2']] if asked else [], wait) for found, asked, wait in (
              ('a', False, 60), ('a', False, 60), ('b', False, 60), ('c', False, 60), ('d', False, 60), ('d', True, 60),
              ('e', False, 60), ('e', True, 600), ('f', False, 60), ('f', True, 600))])
    check('and the same reason is said once', len(said), 1)

    # ---- new code that cannot be run after all, and what it finds when it is ---------------------------
    def refuse(*asked):
        raise OSError('no such interpreter')

    with open(os.devnull, encoding='ascii') as kept, contextlib.redirect_stderr(io.StringIO()):
        one.panel.sock = kept
        frontpanel.os.execv, execv = refuse, os.execv
        refused = one.go_over()
        left = (os.environ.get(frontpanel.HANDOVER), os.get_inheritable(kept.fileno()))
        frontpanel._stopping = True
        stopped = one.go_over()
        frontpanel._stopping = False
        frontpanel.os.execv = execv
        os.environ[frontpanel.HANDOVER] = str(kept.fileno())
        os.set_inheritable(kept.fileno(), True)
        number = frontpanel.handed_over()
        found = (number == kept.fileno(), os.get_inheritable(kept.fileno()), os.environ.get(frontpanel.HANDOVER))
    os.environ[frontpanel.HANDOVER] = '99999'
    check('it is not run after all: why, and nothing left open for it', (refused, left),
          ('it could not be started: no such interpreter', (None, False)))
    check('nor while the client is being stopped', stopped, 'it was being stopped')
    check('the connection it is left is its own and no further program\'s', found, (True, False, None))
    check('one that is not there is none', frontpanel.handed_over(), None)

    # ---- a panel the plugin draws itself -------------------------------------------------------------
    glass = Glass()
    box = Box(os.path.join(folder, 'direct'), device=glass.path)
    box.release('one')
    box.start()
    check('the client draws the panel', until(lambda: glass.shows() == 'on one'), True)
    glass.alone()
    with open(os.path.join(box.folder, 'var/run/frontpanel/client.renews'), encoding='utf-8') as handle:
        check('and says under its pid that it goes over by itself', handle.read().strip(), str(box.client.pid))
    time.sleep(1.2)
    check('with no update it stays as it is', box.went(), 0)

    box.release('two')
    check('an update by pkg: the new code draws the panel', until(lambda: glass.shows() == 'on two'), True)
    check('in the same process', box.up(), True)
    box.release('three', rename=False)
    check('one written over in place, as cp does it: the same', until(lambda: glass.shows() == 'on three'), True)
    time.sleep(0.8)
    check('no blank screen was written', [screen for screen in glass.screens if not screen.strip()], [])
    check('every screen was a whole one, the text where it was',
          [screen for screen in glass.screens if not re.match(r'^on (one|two|three) {12,14}second row {10}$', screen)], [])
    check('the port was never let go', glass.let_go, 0)
    check('and is held once: the client before this one left nothing open', box.holds(glass.path), 1)
    went = box.went()
    time.sleep(1.2)
    check('it went over for each, and not again', (went >= 2, box.went()), (True, went))

    # what keeps it on the code it has
    box.release('broken', bridge=lambda text: text + '\ndef (\n')
    time.sleep(2.8)             # time for a second try
    box.save(message2='still here')
    check('new code that does not start: the client goes on, on its own',
          until(lambda: ''.join(glass.cells) == 'on three'.ljust(20) + 'still here'.ljust(20)), True)
    box.release('mended')
    check('and goes over when that is mended', until(lambda: glass.shows() == 'on mended'), True)

    box.release('other', panels=lambda text: text.replace('"direct": true', '"direct": false'))
    time.sleep(1.8)
    check('new code that would leave this panel to LCDd: not without a restart',
          (glass.shows(), box.up()), ('on mended', True))
    box.release('own')
    check('and one that draws it as before is taken', until(lambda: glass.shows() == 'on own'), True)

    os.makedirs(os.path.join(box.folder, 'tmp'), exist_ok=True)
    with open(os.path.join(box.folder, 'tmp/pkg_upgrade.progress'), 'w', encoding='utf-8') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        went = box.went()
        box.release('later')
        time.sleep(1.8)
        check('while OPNsense is being updated: not yet', (glass.shows(), box.went() - went), ('on own', 0))
    check('and after it, by itself', until(lambda: glass.shows() == 'on later'), True)

    went = box.went()
    box.save(enabled='0')
    box.release('saved')
    time.sleep(1.8)
    check('while the settings say off, as they also read while OPNsense saves them: not yet',
          (glass.shows(), box.went() - went), ('on later', 0))
    box.save(enabled='1')
    check('and once they say on', until(lambda: glass.shows() == 'on saved'), True)

    # the settings met while they are saved, by the new client itself
    box.release('slow', config=lambda text: text + (
        "\n\n_settings, _asked = settings, []\n\n\ndef settings(root=None):\n    _asked.append(root)\n"
        "    first = len(_asked) == 1 and __import__('sys').argv[1:] == ['client']\n"
        "    return dict(DEFAULTS) if first else _settings(root)\n"))
    check('the settings read as off once more by the new client: it asks again, and draws',
          until(lambda: glass.shows() == 'on slow'), True)

    went = box.went()
    box.release('half', without=('menu.py',))
    time.sleep(1.8)
    check('a file not there yet: not yet', (glass.shows(), box.went() - went), ('on slow', 0))
    box.release('whole')
    check('and when it is', until(lambda: glass.shows() == 'on whole'), True)

    glass.press(b'D')           # the panel's own Down key: it stops the rotation where it is
    time.sleep(0.3)
    went = box.went()
    box.release('after')
    time.sleep(1.8)
    check('somebody at the panel: not while the rotation is stopped', (glass.shows(), box.went() - went), ('on whole', 0))
    check('and once it goes on again', until(lambda: glass.shows() == 'on after'), True)
    check('still nothing blank, and the port still held',
          ([screen for screen in glass.screens if not screen.strip()], glass.let_go), ([], 0))
    check('the system log says why it stayed, once, and only where a restart or another release is needed',
          [why.split(':')[0] for why in re.findall('stays on the code it started with: (.*)', box.said())],
          ['it does not start', 'it would draw this panel another way, which takes a restart'])
    box.stop()
    check('a stop clears the glass, as ever', until(lambda: not ''.join(glass.cells).strip(), 3), True)

    # ---- a panel LCDd draws ---------------------------------------------------------------------------
    server = Server()
    box = Box(os.path.join(folder, 'lcdd'), device='/dev/null', size='16x2', port=server.port,
              machine={'planar.maker': 'Sophos', 'planar.product': 'XG', 'planar.version': '330r2'})
    box.release('one')
    box.start()
    check('through LCDd: the client has its screen up', until(lambda: server.shows() == 'on one'), True)
    box.release('two')
    check('an update: the new code has', until(lambda: server.shows() == 'on two'), True)
    time.sleep(0.8)
    check('in the same process', box.up(), True)
    check('LCDd never had to draw without a screen of a client', server.without, 0)
    check('and has one client, the second it had', (len(server.clients), server.came), (1, 2))
finally:
    for what in (box, glass, server):
        if what is box and box is not None:
            box.stop()
        elif what is not None:
            what.close()
    shutil.rmtree(folder)

print('%d failed' % failures if failures else 'all passed')
sys.exit(1 if failures else 0)
