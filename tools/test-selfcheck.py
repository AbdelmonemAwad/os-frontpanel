#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>
# Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
# copy of this file and every work made from it or from any part of it, whole or in excerpt: a port, a
# translation into any human or programming language, a rewording, a restructuring or a rewrite, and
# anything an automated system - a machine-learning model, a code or text generator - produces with
# this file or any part of it as its input. Each such work keeps these lines and the BSD-2-Clause
# licence text, as the licence's first condition requires. Removing, shortening or rewording these
# lines, or presenting such a work without them, infringes the author's copyright.
"""Front Panel's own self-check (src/opnsense/scripts/frontpanel/selfcheck.py) and what its safe mode
switches off, with stand-ins and no OPNsense; the common part is tools/test-selfcheck-core.py's.

  - gateway-read: dpinger's answer as OPNsense's dpinger.inc and screens.py read it passes, and so does a
    firewall with no socket answering; too few fields, a field that is not a whole number or a loss over 100
    fails, naming the socket; an owner's own dpinger beside OPNsense's, answering with another name, with none
    or in a form of its own, fails nothing;
  - service: turned on with the screen client or LCDd not running is a warning, a panel driven directly
    needs no LCDd - by the record a start leaves, or, with a client up that was started before there was
    one, by the appliance table, as the rc script's status judges it - and turned off is not looked at;
  - actions: configd finds every action the page and the services hook run in the plugin's own
    actions_frontpanel.conf, and one taken out is named;
  - in use exactly while the front panel is turned on;
  - the safe mode: screens.gateway() asks no socket while the gateway's status is off and says 'unread', the
    Internet screen and the menu's gateway entry say "not read now" in sixteen columns, and with it on the
    verdicts are what they were.

    python3 tools/test-selfcheck.py
"""
import json
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel')
os.environ['SELFCHECK_RECORD'] = ''     # nothing switched off by the self-check, wherever this runs

# syslog, fcntl and termios are FreeBSD's and Linux's, not every Python's: stand-ins where they are missing
for missing in ('fcntl', 'syslog', 'termios'):
    try:
        __import__(missing)
    except ImportError:
        stub = types.ModuleType(missing)
        stub.openlog = stub.syslog = stub.closelog = lambda *a, **k: None
        stub.__getattr__ = lambda name: 0          # every constant asked for, a zero
        sys.modules[missing] = stub

sys.path.insert(0, SCRIPTS)
import selfcheck                                                         # noqa: E402
import selfcheck_core as core                                            # noqa: E402
import screens                                                           # noqa: E402
import menu                                                              # noqa: E402
import config                                                            # noqa: E402
import frontpanel                                                        # noqa: E402

FAILED = []
WORK = tempfile.mkdtemp(prefix='frontpanel-selfcheck-')


def ok(cond, what):
    print('%s %s' % ('ok  ' if cond else 'FAIL', what))
    if not cond:
        FAILED.append(what)


SOCK = '/var/run/dpinger_WAN_DHCP.sock'
answers = []
real_answers = screens.dpinger_answers
screens.dpinger_answers = lambda: list(answers)
real_default = screens.default_gateway
screens.default_gateway = lambda: {'name': 'WAN_DHCP', 'watched': True, 'there': True}

# ---------------------------------------------------------------------------------------- gateway-read
answers[:] = [(SOCK, 'WAN_DHCP 14077 2137 0')]
ok(selfcheck.gateway_read() == '', 'dpinger\'s answer as dpinger.inc and screens.py read it passes')
answers[:] = [(SOCK, 'WAN_DHCP 0 0 0')]
ok(selfcheck.gateway_read() == '', 'an answer before the first reply passes')
answers[:] = []
ok(selfcheck.gateway_read() == '', 'no socket answering: nothing to judge, and it passes')
for raw, said in (('WAN_DHCP 14077', 'not a name and three numbers'),
                  ('14077 2137 0 WAN_DHCP', 'not whole numbers'),
                  ('{"rtt": 14077}', 'not a name and three numbers'),
                  ('WAN_DHCP 14.077 2.137 0', 'not whole numbers'),
                  ('WAN_DHCP 0 2137 14077', 'not a percentage')):
    answers[:] = [(SOCK, raw)]
    reason = selfcheck.gateway_read()
    ok(said in reason and 'dpinger_WAN_DHCP.sock' in reason, '%r fails: %s' % (raw, reason))
answers[:] = [(SOCK, 'WAN_DHCP 14077 2137 0'), ('/var/run/dpinger_LTE.sock', 'LTE 1 2')]
reason = selfcheck.gateway_read()
ok(reason.startswith('dpinger_LTE.sock') and ';' not in reason, 'only the socket that fails is named: %s' % reason)
for raw, what in (('9120 300 0', 'with no name'), ('LINK2 9120 300 0', 'with another name'),
                  ('mylink: 9.1 ms', 'in a form of its own')):
    answers[:] = [(SOCK, 'WAN_DHCP 14077 2137 0'), ('/var/run/dpinger_mylink.sock', raw)]
    ok(selfcheck.gateway_read() == '' and screens.gateway()['name'] == 'WAN_DHCP',
       'an owner\'s own dpinger beside OPNsense\'s, answering %s: passed over' % what)
    answers[:] = [(SOCK, 'WAN_DHCP 0 2137 14077'), ('/var/run/dpinger_mylink.sock', raw)]
    reason = selfcheck.gateway_read()
    ok(reason.startswith('dpinger_WAN_DHCP.sock') and ';' not in reason, '... and hides no fault of OPNsense\'s: %s' % reason)
for raw in ('9120 300 0', 'LINK2 9120 300 0'):
    answers[:] = [('/var/run/dpinger_mylink.sock', raw)]
    ok(selfcheck.gateway_read() == '', 'that one alone, no gateway monitored by OPNsense: nothing to judge (%s)' % raw)

# ---------------------------------------------------------------------------------------- service
real = (config.CONFIG_XML, frontpanel.running, frontpanel.DIRECT_MARK, frontpanel.appliance_entry)
running = {}
frontpanel.running = lambda path: running.get(path)
frontpanel.DIRECT_MARK = os.path.join(WORK, 'direct')
frontpanel.appliance_entry = lambda: {'direct': True}
config.CONFIG_XML = os.path.join(WORK, 'config.xml')


def configured(on, connection=''):
    with open(config.CONFIG_XML, 'w', encoding='utf-8') as handle:
        handle.write('<opnsense><OPNsense><FrontPanel><general><enabled>%d</enabled><device>/dev/cuau1</device>'
                     '<connection>%s</connection></general></FrontPanel></OPNsense></opnsense>' % (on, connection))


configured(0)
ok(selfcheck.service() == '' and selfcheck.in_use() == {'gateway': False},
   'turned off: no service looked for, the part not in use')
configured(1)
ok(selfcheck.in_use() == {'gateway': True}, 'turned on: in use')
reason = selfcheck.service()
ok('the screen client' in reason and 'LCDd' in reason, 'turned on and nothing running: a warning: %s' % reason)
running[frontpanel.CLIENT_PID] = 4242
ok('LCDd' in selfcheck.service() and 'client' not in selfcheck.service(), 'the client running, LCDd not: LCDd named')
configured(1, 'ezio')
ok(selfcheck.service() == '', 'a panel the plugin draws itself, its client started before there was a record: nothing is missing')
frontpanel.appliance_entry = lambda: {}
ok('LCDd' in selfcheck.service() and 'client' not in selfcheck.service(),
   'the same settings on a panel LCDd draws, its client left retrying: LCDd named')
frontpanel.appliance_entry = lambda: {'direct': True}
del running[frontpanel.CLIENT_PID]
reason = selfcheck.service()
ok('the screen client' in reason and 'LCDd' in reason, 'such a panel with no client and no record: a warning still: %s' % reason)
running[frontpanel.CLIENT_PID] = 4242
configured(1)
running[frontpanel.LCDD_PID] = 4243
ok(selfcheck.service() == '', 'both running passes')
del running[frontpanel.LCDD_PID]
with open(frontpanel.DIRECT_MARK, 'w') as h:
    h.write('')
ok(selfcheck.service() == '', 'a panel driven directly needs no LCDd')
os.unlink(config.CONFIG_XML)
result = core.results_of('service', None, selfcheck.service)
ok(result['ok'] is None, 'a configuration that cannot be read: no answer, not "turned off" (%s)' % result['reason'])
config.CONFIG_XML, frontpanel.running, frontpanel.DIRECT_MARK, frontpanel.appliance_entry = real

# ---------------------------------------------------------------------------------------- actions
actions_dir = os.path.join(WORK, 'actions.d')
os.makedirs(actions_dir)
with open(os.path.join(ROOT, 'src', 'opnsense', 'service', 'conf', 'actions.d', 'actions_frontpanel.conf'),
          encoding='utf-8') as h:
    own = h.read()
with open(os.path.join(actions_dir, 'actions_frontpanel.conf'), 'w', encoding='utf-8', newline='\n') as h:
    h.write(own)
core.ACTIONS = actions_dir
ok(selfcheck.actions() == '', 'every action the page and the services hook run is in actions_frontpanel.conf')
ok(core.action(core.actions(), 'frontpanel selfcheck'), 'and the self-check\'s own, the kit\'s block')
ok({'frontpanel ' + line.strip('[]') for line in own.split() if line.startswith('[') and line.endswith(']')} ==
   set(selfcheck.ACTIONS) | {'frontpanel selfcheck'}, 'and none of that file\'s is left out of the list')
with open(os.path.join(actions_dir, 'actions_frontpanel.conf'), 'w', encoding='utf-8', newline='\n') as h:
    h.write(own.replace('[learnkeys]', '[learnkey]'))
ok('frontpanel learnkeys' in selfcheck.actions(), 'an action taken out is named')

# ---------------------------------------------------------------------------------------- contract.json
with open(os.path.join(ROOT, 'contract.json'), encoding='utf-8') as h:
    contract = json.load(h)
ok({'system reboot', 'system halt'} <= set(contract.get('configd') or []),
   'the power entries\' actions are in contract.json')
ok('/usr/local/etc/inc/plugins.inc.d/dpinger.inc' in (contract.get('texts') or {}),
   'and how OPNsense starts dpinger and names its socket')

# ---------------------------------------------------------------------------------------- the safe mode
record = os.path.join(WORK, 'selfcheck.json')
with open(record, 'w', encoding='utf-8', newline='\n') as h:
    json.dump({'off': {'gateway': {'since': 1, 'checks': ['gateway-read'], 'opnsense': '26.7.10'}}}, h)
asked = []
screens.dpinger_answers = lambda: (asked.append(1), list(answers))[1]
real_address, real_interfaces = screens.address, screens.interfaces
screens.address = lambda device: '192.0.2.10'
screens.interfaces = lambda: {'wan': {'if': 'igc0'}}
try:
    answers[:] = [(SOCK, 'WAN_DHCP 14077 2137 0')]
    os.environ['SELFCHECK_RECORD'] = record
    found = screens.gateway()
    ok(found == {'name': 'WAN_DHCP', 'rtt_ms': None, 'loss': 0, 'state': 'unread'} and not asked,
       'while off gateway() asks no socket and says unread: %s' % found)
    lines = screens.wan(16, 2, {})
    ok(lines[0] == 'WAN not read now' and len(lines[0]) == 16, 'the Internet screen says so: %r' % lines)
    shown = menu._gateway()
    ok('not read now' in json.dumps(shown), 'and the menu\'s gateway entry: %r' % (shown,))

    os.environ['SELFCHECK_RECORD'] = ''
    found = screens.gateway()
    ok(found and found['state'] == 'up' and found['rtt_ms'] == 14.077 and asked,
       'with it on the verdict is what it was: %s' % found)
    ok(screens.wan(16, 2, {})[0] == 'WAN ok 14ms', 'and the Internet screen\'s')
    answers[:] = [(SOCK, 'WAN_DHCP 0 0 100')]
    ok(screens.gateway()['state'] == 'down', 'a loss of 100 is still DOWN')
finally:
    os.environ.pop('SELFCHECK_RECORD', None)
    screens.dpinger_answers, screens.default_gateway = real_answers, real_default
    screens.address, screens.interfaces = real_address, real_interfaces

shutil.rmtree(WORK, ignore_errors=True)
print('%d failed' % len(FAILED) if FAILED else 'all passed')
sys.exit(1 if FAILED else 0)
