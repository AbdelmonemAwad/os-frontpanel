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
"""The readers of config.xml while OPNsense saves it.

OPNsense saves the file in place: Config::save() empties it, builds the new text and then writes it, so a
read in between finds nothing, or a text without its end. Each reader here is asked with a save under way -
the file emptied, a part of the text a moment later, all of it at last - and says what the whole file says.
One that stays without its end, and one that is not there, are answered as files that cannot be read:
by the defaults, and with no interface and no gateway named.

    python3 tools/test-config-read.py"""
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel')
sys.path.insert(0, SCRIPTS)
import config                                                            # noqa: E402
import screens                                                           # noqa: E402

failures = 0
checks = 0


def check(name, got, want):
    global failures, checks
    checks += 1
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


def write(path, text):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)


def saving(path, text):
    """A save as OPNsense makes it: the file emptied now, a part of the text later, then all of it."""
    def rest():
        for part in (text[:len(text) // 2], text):
            time.sleep(0.25)
            write(path, part)
    write(path, '')
    thread = threading.Thread(target=rest)
    thread.start()
    return thread


CONFIG = ('<opnsense><interfaces><wan><if>igb0</if><descr>Fibre</descr></wan><lan><if>igb1</if></lan></interfaces>'
          '<gateways><gateway_item><name>GW_A</name><gateway>192.0.2.1</gateway></gateway_item><gateway_item><name>GW_B</name>'
          '<gateway>192.0.2.2</gateway><defaultgw>1</defaultgw></gateway_item></gateways><OPNsense><FrontPanel><general><enabled>1</enabled>'
          '<keypad>0</keypad><screens>name,uptime</screens><message>Rack 7</message></general></FrontPanel>'
          '</OPNsense></opnsense>')

# (what reads it, how it is asked, what it answers for a file that cannot be read)
READERS = (
    ('config.py settings(), what the panel\'s process goes by',
     lambda: tuple(config.settings()[name] for name in ('enabled', 'keypad', 'screens', 'message')),
     tuple(config.DEFAULTS[name] for name in ('enabled', 'keypad', 'screens', 'message'))),
    ('screens.py interfaces()', screens.interfaces, {}),
    ('screens.py default_gateway_name()', screens.default_gateway_name, ''),
)


with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'config.xml')
    config.CONFIG_XML = screens.CONFIG_XML = path
    for name, ask, unread in READERS:
        write(path, CONFIG)
        whole = ask()
        check('%s: the file read' % name, whole != unread, True)
        save = saving(path, CONFIG)
        got = ask()
        save.join()
        check('%s: a save under way waited for' % name, got, whole)
        write(path, CONFIG[:-len('</opnsense>')])
        config.SAVE_WAIT, wait = 0.4, config.SAVE_WAIT
        began = time.monotonic()
        got = ask()
        check('%s: one that stays without its end cannot be read, and is waited for no longer' % name,
              (got, 0.4 <= time.monotonic() - began < 2), (unread, True))
        config.SAVE_WAIT = wait
        os.remove(path)
        began = time.monotonic()
        got = ask()
        check('%s: one that is not there cannot be read, and is not waited for' % name,
              (got, time.monotonic() - began < 2), (unread, True))

print('%d of %d checks failed' % (failures, checks) if failures else '%d checks passed' % checks)
sys.exit(1 if failures else 0)
