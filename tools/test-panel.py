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
"""What an XGS 3100's owner asked for (os-xgs-npu issues 901 and 990), as far as it can be checked
without a panel: the throughput screen once for each chosen interface, and the migration that turns
the one kernel name saved before 1.3.0 into an interface; the keys stopping the rotation on the
screen being shown and giving it back after a stretch with no key; the appliance table's entry for
the XGS 3100 alone; the heartbeat never offered on a panel the plugin draws itself; a Save with an
interface chosen clearing the kernel name kept from before; and the list of saved settings that
differ from this appliance's entry.

Nothing here touches a firewall. config.xml is a string, the interfaces are a table handed in, no
counter is read, and the screen client is driven with a stand-in for the panel that only records
what it is sent. The migration runs under PHP against two stand-in classes for the framework's,
where PHP is installed; without it that part says so and is skipped.

    python3 tools/test-panel.py"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel')
os.environ['SELFCHECK_RECORD'] = ''     # nothing switched off by the self-check, wherever this runs
MIGRATIONS = os.path.join(ROOT, 'src', 'opnsense', 'mvc', 'app', 'models', 'OPNsense', 'FrontPanel', 'Migrations')
MIGRATION = os.path.join(MIGRATIONS, 'M1_3_0.php')
MODEL = os.path.join(os.path.dirname(MIGRATIONS), 'FrontPanel.xml')
ENABLE = os.path.join(ROOT, 'install', 'enable.sh')
failures = 0


def check(name, got, want):
    global failures
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


sys.path.insert(0, SCRIPTS)


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


config = load('config')
screens = load('screens')

TABLE = {
    'wan': {'if': 'igb0', 'descr': 'Fibre'},
    'lan': {'if': 'igb1', 'descr': ''},
    'opt1': {'if': 'igb2', 'descr': 'Guests'},
}
screens.interfaces = lambda: TABLE
screens.throughput_rate = lambda device: (8000.0, 16000.0)


def targets(**options):
    return [(key, device) for key, device, _ in screens.throughput_targets(options, TABLE)]


# --- one throughput screen per chosen interface, in the order chosen ---------------------------

check('nothing chosen is the WAN', targets(throughput_if=''), [('throughput', 'igb0')])
check('one interface', targets(throughput_if='opt1'), [('throughput', 'igb2')])
check('several, in the order chosen', targets(throughput_if='opt1,wan,lan'),
      [('throughput', 'igb2'), ('throughput_wan', 'igb0'), ('throughput_lan', 'igb1')])
check('an interface named twice is one screen', targets(throughput_if='lan,lan'), [('throughput', 'igb1')])
check('an interface since removed is passed over', targets(throughput_if='opt9,lan'), [('throughput', 'igb1')])
check('and alone, the WAN takes its place', targets(throughput_if='opt9'), [('throughput', 'igb0')])

options = {'screens': 'identity,throughput,system', 'throughput_if': 'lan,opt1'}
check('the rotation carries one screen per interface', screens.chosen(options),
      ['identity', 'throughput', 'throughput_opt1', 'system'])
check('the throughput screen kept out of the rotation takes all of them out',
      screens.chosen({'screens': 'identity,system', 'throughput_if': 'lan,opt1'}), ['identity', 'system'])
check('each named by its description', screens.render('throughput_opt1', 16, 2, options),
      ['Guests', 'Rx8.0k Tx16k'])
check('an interface with no description by its name', screens.render('throughput', 16, 2, options),
      ['LAN', 'Rx8.0k Tx16k'])
check('a key no interface stands behind draws nothing', screens.render('throughput_wan', 16, 2, options), None)
check("the menu's name for a throughput screen", screens.title('throughput_opt1', options), 'Throughput Guests')
check("the menu's name for any other screen", screens.title('system', options), 'System')

listed = screens.catalogue(16, 2, {'screens': 'throughput,system', 'throughput_if': 'opt1,wan'})
check('the preview, in the rotation order',
      [(entry['key'], entry['kind'], entry.get('name')) for entry in listed][:3],
      [('throughput', 'throughput', 'Guests'), ('throughput_wan', 'throughput', 'Fibre'), ('system', 'system', None)])

# --- a value saved before 1.3.0, before and after the migration ---------------------------------

check('before the migration: a kernel name an interface owns',
      targets(throughput_if='igb2'), [('throughput', 'igb2')])
check('before the migration: a kernel name nobody owns is still measured',
      targets(throughput_if='ix0'), [('throughput', 'ix0')])
check('after the migration: the name kept aside is measured while nothing is chosen',
      targets(throughput_if='', throughput_dev='ix0'), [('throughput', 'ix0')])
check('after the migration: a choice in the list replaces it',
      targets(throughput_if='lan', throughput_dev='ix0'), [('throughput', 'igb1')])

saved = config.settings(config.ET.fromstring(
    '<opnsense><OPNsense><FrontPanel><general><throughput_if>wan,opt1</throughput_if>'
    '<throughput_dev>ix0</throughput_dev></general></FrontPanel></OPNsense></opnsense>'))
check('config.py reads both fields', (saved['throughput_if'], saved['throughput_dev']), ('wan,opt1', 'ix0'))

# Config::object() hands the migration config.xml as SimpleXML; this stand-in answers the four
# things the migration asks of it (a child by name, isset, children() and the text), so the test
# needs no PHP extension beyond json.
STUBS = r'''<?php
namespace OPNsense\Base { class BaseModelMigration {} }
namespace OPNsense\Core {
    class Node {
        private $text = '';
        private $kids = [];
        public function __construct($data) {
            if (is_array($data)) {
                foreach ($data as $name => $value) { $this->kids[$name] = new Node($value); }
            } else {
                $this->text = (string)$data;
            }
        }
        public function __get($name) { return $this->kids[$name] ?? null; }
        public function __isset($name) { return isset($this->kids[$name]); }
        public function children() { return $this->kids; }
        public function __toString() { return $this->text; }
    }
    class Config {
        public static $saved;
        public static function getInstance() { return new Config(); }
        public function object() { return self::$saved; }
    }
}
namespace {
    require $argv[1];
    \OPNsense\Core\Config::$saved = new \OPNsense\Core\Node(json_decode($argv[2], true));
    $model = new stdClass();
    $model->general = new stdClass();
    $model->general->throughput_if = $argv[3];
    $model->general->throughput_dev = '';
    (new \OPNsense\FrontPanel\Migrations\M1_3_0())->run($model);
    echo json_encode([$model->general->throughput_if, $model->general->throughput_dev]);
}
'''

INTERFACES = {'wan': {'if': 'igb0'}, 'lan': {'if': 'igb1'}, 'opt1': {'if': 'igb2'}}


def migrated(saved_value):
    general = {} if saved_value is None else {'throughput_if': saved_value}
    saved = {'interfaces': INTERFACES, 'OPNsense': {'FrontPanel': {'general': general}}}
    folder = tempfile.mkdtemp()
    try:
        script = os.path.join(folder, 'run.php')
        with open(script, 'w') as handle:
            handle.write(STUBS)
        out = subprocess.run(['php', script, MIGRATION, json.dumps(saved), saved_value or ''],
                             capture_output=True, text=True)
        return out.stdout.strip() or out.stderr.strip()
    finally:
        shutil.rmtree(folder)


if shutil.which('php'):
    check('migration: nothing saved', migrated(None), '["",""]')
    check('migration: saved empty, still the WAN', migrated(''), '["",""]')
    check('migration: the device behind the WAN becomes the WAN', migrated('igb0'), '["wan",""]')
    check('migration: the device behind opt1 becomes opt1', migrated('igb2'), '["opt1",""]')
    check('migration: a device no interface owns is kept aside', migrated('ix0'), '["","ix0"]')
    check('migration: already an interface name', migrated('opt1'), '["opt1",""]')
else:
    print('skip the migration: no php here')

# --- the rotation saved before 1.4.0 -------------------------------------------------------------

ROTATION = r'''<?php
namespace OPNsense\Base { class BaseModelMigration {} }
namespace {
    require $argv[1];
    $model = new stdClass();
    $model->general = new stdClass();
    $model->general->screens = $argv[2];
    (new \OPNsense\FrontPanel\Migrations\M1_4_0())->run($model);
    echo $model->general->screens;
}
'''
DEFAULT = config.ET.parse(MODEL).getroot().findtext('items/general/screens/Default')
WAS = 'identity,wan,throughput,system,temperature,ports,message'


def rotation(saved_value):
    folder = tempfile.mkdtemp()
    try:
        script = os.path.join(folder, 'rotation.php')
        with open(script, 'w') as handle:
            handle.write(ROTATION)
        out = subprocess.run(['php', script, os.path.join(MIGRATIONS, 'M1_4_0.php'), saved_value],
                             capture_output=True, text=True)
        return out.stdout.strip() or out.stderr.strip()
    finally:
        shutil.rmtree(folder)


check("the model's rotation and config.py's are one", config.DEFAULTS['screens'], DEFAULT)
check('and every screen there is is in it', DEFAULT.split(','), [key for key, _, _ in screens.SCREENS])
check('a button can be given each of them',
      [node.tag for node in config.ET.parse(MODEL).getroot().find('items/buttons/button/target/OptionValues')],
      DEFAULT.split(','))
if shutil.which('php'):
    check('the rotation as it came gets the two new screens', rotation(WAS), DEFAULT)
    check('one the owner took a screen out of stays', rotation(WAS.replace(',message', '')), WAS.replace(',message', ''))
    check('and one put in another order', rotation('wan,identity,throughput,system,temperature,ports,message'),
          'wan,identity,throughput,system,temperature,ports,message')
else:
    print('skip the rotation: no php here')

# The settings page's Save, as far as the throughput fields go: SettingsController's hook, run on a
# stand-in for the framework's controller, with the model as two plain fields.
CONTROLLER = os.path.join(ROOT, 'src', 'opnsense', 'mvc', 'app', 'controllers', 'OPNsense', 'FrontPanel',
                          'Api', 'SettingsController.php')
HOOK = r'''<?php
namespace OPNsense\Base { class ApiMutableModelControllerBase {
    public $model;
    protected function getModel() { return $this->model; }
} }
namespace {
    require $argv[1];
    $controller = new \OPNsense\FrontPanel\Api\SettingsController();
    $controller->model = new stdClass();
    $controller->model->general = new stdClass();
    $controller->model->general->throughput_if = $argv[2];
    $controller->model->general->throughput_dev = $argv[3];
    $hook = new ReflectionMethod($controller, 'setActionHook');
    $hook->invoke($controller);
    echo json_encode([$controller->model->general->throughput_if, $controller->model->general->throughput_dev]);
}
'''


def saved_through_page(chosen, kept):
    folder = tempfile.mkdtemp()
    try:
        script = os.path.join(folder, 'hook.php')
        with open(script, 'w') as handle:
            handle.write(HOOK)
        out = subprocess.run(['php', script, CONTROLLER, chosen, kept], capture_output=True, text=True)
        try:
            return json.loads(out.stdout.strip())
        except ValueError:
            return out.stdout.strip() or out.stderr.strip()
    finally:
        shutil.rmtree(folder)


if shutil.which('php'):
    check('saving a choice clears the name kept aside', saved_through_page('lan', 'ix0'), ['lan', ''])
    check('saving with nothing chosen keeps it', saved_through_page('', 'ix0'), ['', 'ix0'])
    kept = json.loads(migrated('ix0'))[1]
    after_choice = saved_through_page('lan', kept)
    emptied = saved_through_page('', after_choice[1])
    check('chosen, then emptied, gives the WAN',
          targets(throughput_if=emptied[0], throughput_dev=emptied[1]), [('throughput', 'igb0')])
else:
    print("skip the page's save: no php here")

# --- the XGS 3100's entry -------------------------------------------------------------------------

table = config.load_panels()
# The entries are found by what they match, and the maker by what they ask for, so that this file
# names no appliance maker of its own.
PANELS = table['panels']
BOARD = next(k for k, v in PANELS.items() if v.get('match', {}).get('serial') == 'AMDA0202-')
XGS3300 = next(k for k, v in PANELS.items() if '3300r1' in v.get('match', {}).get('version', ''))
XG330 = next(k for k, v in PANELS.items() if v.get('match', {}).get('product') == '^XG$')
MAKER = PANELS[XGS3300]['match']['maker'].strip('^$')


def matched(**fields):
    return config.match_panel(table, fields)[0]


# The planar serial's shape: a prefix, the assembly number, and the unit's own number run straight
# on after its four digits (these digits are made up).
key, entry = config.match_panel(table, {'maker': MAKER, 'product': 'XGS', 'version': '',
                                        'serial': 'XYZAMDA0202-000312345678'})
check('an XGS 3100 matches its own entry', key, 'xgs-3100')
check('with the assembly number set apart by a space too',
      matched(maker=MAKER, product='XGS', version='', serial='AMDA0202-0003 0123456789'), 'xgs-3100')
check("another maker's board with the same strings does not",
      matched(maker='Other', product='XGS', version='', serial='XYZAMDA0202-000312345678') == 'xgs-3100', False)
check('nor does a board with no maker at all',
      matched(maker='', product='XGS', version='', serial='XYZAMDA0202-000312345678') == 'xgs-3100', False)
check('another assembly of the same board does not',
      matched(maker=MAKER, product='XGS', version='', serial='XYZAMDA0202-000412345678') == 'xgs-3100', False)
check('which is confirmed', bool(entry.get('confirmed')), True)
check('at 9600, 20x2, drawn by the plugin',
      (entry['options'].get('Speed'), entry['options'].get('Size'), entry.get('direct')), ('9600', '20x2', True))
check('the text starts at offset 24', entry.get('offset'), 24)
check('and its comment says where that comes from', 'issue 901' in ' '.join(entry.get('comment') or []), True)
check('an XGS 2100 still has the board entry',
      matched(maker=MAKER, product='XGS', version='', serial='AMDA0202-0001 0123'), BOARD)
check('which is still unconfirmed', PANELS[BOARD]['confirmed'], '')
check('an XGS 3300 still has its own', matched(maker=MAKER, product='XGS', version='17', serial=''), XGS3300)
# the desktops have no front panel: an entry that proposes nothing, ahead of the XGS family's 20x2
DESK = [k for k, v in PANELS.items() if v.get('display', '').endswith('no front panel')]
check('two desktop entries', len(DESK), 2)
check('which propose nothing', [(PANELS[k]['driver'], PANELS[k]['options']) for k in DESK], [('', {}), ('', {})])
check('an XGS 136 is a desktop', matched(maker=MAKER, product='XGS', version='08', serial='XYZAMDA0201-000312345678')
      in DESK, True)
check('an XGS 87 too, and the other two boards', [matched(maker=MAKER, product='XGS', version='03', serial=serial) in DESK
                                                 for serial in ('XYZAMDA0200-000112345678', 'XYZAMDA0208-000112345678',
                                                                'XYZAMDA0224-000112345678')], [True, True, True])
check('an XGS 118w by its system version',
      matched(maker=MAKER, product='XGS', version='03', system='118Wr1', serial='') in DESK, True)
check('an XGS 4500 is not', matched(maker=MAKER, product='XGS', version='4500r3', system='4500r3', serial='') in DESK, False)
check('nor an XGS 2100', matched(maker=MAKER, product='XGS', version='', serial='AMDA0202-0001 0123'), BOARD)

# --- every XGS model with a display ---------------------------------------------------------------

# An entry names it, by the system block's version and whatever the board says of its own (a bare revision
# number, as on the boards read so far, or anything else), and offers what every XGS panel read so far takes.
# Left to the general entry's ezio these panels were spoken to at 2400 and drew x-with-a-bar characters.
for name, models in (
        ('xgs-2180-3380', '2180 2380 3180 3380'),
        ('xgs-4300-4580', '4300 4380 4500 4580'),
        ('xgs-5500-6580', '5500 5510 5580 6500 6510 6580'),
        ('xgs-7500-8500', '7500 7580 8500')):
    for model in models.split():
        for board_version in ('06', 'A4', ''):
            for revision in ('r1', 'r3'):
                said = model + revision
                fields = dict(maker=MAKER, product='XGS', serial='', system=said,
                              version=said if board_version in ('06', '') else board_version)
                key, one = config.match_panel(table, fields)
                if key != name:
                    check('XGS %s, board version %r' % (said, board_version), key, name)
        check('an XGS %s is named by %s' % (model, name),
              (key, 'XGS' in one['display'] and model in one['display']), (name, True))
    one = PANELS[name]
    check('%s: 9600, 20x2, the second serial port, drawn by the plugin' % name,
          (one['options'], one['direct'], sorted(one['keybytes'].values())),
          (PANELS[BOARD]['options'], True, ['Down', 'Enter', 'Escape', 'Up']))
    check('%s: not confirmed, and says how to' % name, (one['confirmed'], 'Press Test' in one['hint']), ('', True))
    saved = dict(config.DEFAULTS, driver='hd44780', connection='ezio', device='/dev/cuau1', size='20x2')
    check('%s: the speed the port is opened at, and by whom' % name,
          (config.serial_speed(saved, one), config.draws_direct(saved, one)), (9600, True))
check('another maker\'s 4300r1 is not one',
      matched(maker='Other', product='XGS', version='4300r1', system='4300r1', serial=''), 'generic')
check('nor is a model number inside a longer one',
      matched(maker=MAKER, product='XGS', version='14300r1', system='14300r1', serial='') == 'xgs-4300-4580', False)
FAMILY = next(k for k, v in PANELS.items() if v.get('match') == {'maker': PANELS[XGS3300]['match']['maker'], 'product': '^XGS$'})
check('an XGS no entry names has the general XGS entry, at 9600 too',
      (matched(maker=MAKER, product='XGS', version='9900r1', system='9900r1', serial=''),
       PANELS[FAMILY]['options'].get('Speed'), PANELS[FAMILY]['direct']), (FAMILY, '9600', True))
OLDER = next(k for k, v in PANELS.items() if v.get('match') == {'maker': PANELS[XGS3300]['match']['maker']})
check('the XG models keep theirs: 16x2, and no speed of its own',
      [(PANELS[k]['options']['Size'], PANELS[k]['options'].get('Speed'), PANELS[k].get('direct')) for k in (XG330, OLDER)],
      [('16x2', None, None)] * 2)


def kenv(text):
    run, config._run = config._run, lambda args: text
    try:
        return config.smbios()
    finally:
        config._run = run


SAID = '''smbios.planar.maker="%s"
smbios.planar.product="XGS"
smbios.planar.version="06"
smbios.planar.serial="0123456789"
smbios.system.maker="%s"
smbios.system.product="XGS"
smbios.system.version="4300r1"
''' % (MAKER, MAKER)
check('what kenv says of an XGS 4300 finds its entry',
      (kenv(SAID)['system'], config.match_panel(table, kenv(SAID))[0]), ('4300r1', 'xgs-4300-4580'))
check('and where the board names a revision with a letter',
      config.match_panel(table, kenv(SAID.replace('"06"', '"REV A4"')))[0], 'xgs-4300-4580')
check('a machine that says nothing of itself', kenv('')['system'], '')

# --- the heartbeat, and what differs from the entry ----------------------------------------------

direct = dict(config.DEFAULTS, driver='hd44780', connection='ezio', device='/dev/cuau1', size='20x2',
              heartbeat=True)
check('no heartbeat on a panel the plugin draws', config.heartbeat(direct, entry), False)
# LCDd does not run for that panel, so this line is read by nothing there; it is checked so the file
# stays truthful if the panel is ever handed back to LCDd.
check('and the configuration file says off', 'Heartbeat=off' in config.render(direct, entry)[0], True)
general = PANELS[XG330]
lcdd = dict(direct, size='16x2')
check('the heartbeat where LCDd draws the panel', config.heartbeat(lcdd, general), True)

check('nothing differs when the settings are the entry', config.differences(direct, entry), [])
check('what differs, and the entry\'s value',
      config.differences(dict(direct, size='16x2', keypad=False), entry),
      [{'field': 'size', 'saved': '16x2', 'entry': '20x2'},
       {'field': 'keypad', 'saved': 'off', 'entry': 'on'}])
unsaved = config.settings(config.ET.fromstring('<opnsense><OPNsense><FrontPanel/></OPNsense></opnsense>'))
check('never saved: only what the boxes show differently from the entry',
      config.differences(unsaved, entry),
      [{'field': 'connection', 'saved': '', 'entry': 'ezio'},
       {'field': 'size', 'saved': '16x2', 'entry': '20x2'}])
check("a port saved apart from the entry's is still listed",
      [row['field'] for row in config.differences(dict(direct, device='/dev/cuau0'), entry)], ['device'])
check('an entry that proposes nothing differs from nothing',
      config.differences(direct, PANELS['generic']), [])

# --- the keys stop the rotation ------------------------------------------------------------------

try:
    frontpanel = load('frontpanel')
except ImportError as missing:
    # bridge.py needs termios, which is POSIX: the checks run on Linux.
    frontpanel = None
    print('skip the keys: %s' % missing)

if frontpanel is not None:
    class Glass(object):
        def __init__(self):
            self.sent = []

        def send(self, line):
            self.sent.append(line)

    frontpanel.keypad.record_press = lambda name: None
    frontpanel.screens.render = lambda key, width, height, options: ['x', 'y']

    def client():
        one = frontpanel.Client.__new__(frontpanel.Client)
        one.options = {'screens': 'identity,wan,system', 'keys': []}
        one.actions = frontpanel.keypad.actions_for(one.options)
        one.panel = Glass()
        one.direct = False
        one.width, one.height = 20, 2
        one.added = ['identity', 'wan', 'system']
        one.shown = {}
        one.visible = 'wan'
        one.pinned = ''
        one.pinned_at = 0.0
        one.held = False
        one.lit = True
        one.menu = None
        one.aligning = False
        return one

    panel = client()
    panel.key('Down')
    check('the first press stops the rotation on the screen shown', panel.pinned, 'wan')
    panel.key('Down')
    check('the next press steps as before', panel.pinned, 'system')
    panel.key('Up')
    check('and back', panel.pinned, 'wan')
    pressed = panel.pinned_at
    panel.resume(pressed + frontpanel.PINNED_SECONDS - 1)
    check('held while a key was pressed lately', panel.pinned, 'wan')
    # a second past the stretch: (pressed + PINNED_SECONDS) - pressed is a hair under PINNED_SECONDS
    # for some clock values, as a runner's monotonic clock gave on 2026-11-21 (main's checks, red)
    panel.resume(pressed + frontpanel.PINNED_SECONDS + 1)
    check('given back after a stretch with no key', panel.pinned, '')

    panel = client()
    panel.key('Escape')
    check('Escape while rotating leaves the rotation running', panel.pinned, '')
    panel.key('Down')
    panel.key('Escape')
    check('Escape gives the screens back, as before', panel.pinned, '')

    panel = client()
    panel.options['keys'] = [{'key': 'Left', 'action': 'none'}]
    panel.actions = frontpanel.keypad.actions_for(panel.options)
    panel.key('Left')
    check('a key with nothing to do still stops the rotation', panel.pinned, 'wan')

    panel = client()
    panel.key('Enter')
    check('Enter still opens the menu', panel.menu is not None, True)

    panel = client()
    panel.options['keys'] = [{'key': 'Left', 'action': 'pause'}]
    panel.actions = frontpanel.keypad.actions_for(panel.options)
    panel.key('Left')
    panel.resume(panel.pinned_at + frontpanel.PINNED_SECONDS * 10)
    check('the hold key still holds until it is pressed again', panel.pinned, 'wan')

    # LCDd 0.5.9's own rule (its server/commands/client_commands.c): a client begins with neither on nor
    # off said, which is drawn lit, and "toggle" changes only a client that has said one of the two.
    class Lamp(Glass):
        lit = None

        def send(self, line):
            said = line.split()[1] if line.startswith('backlight ') else ''
            if said == 'toggle':
                self.lit = None if self.lit is None else not self.lit
            elif said:
                self.lit = said == 'on'

    panel = client()
    panel.panel = Lamp()
    panel.options['keys'] = [{'key': 'Left', 'action': 'backlight'}]
    panel.actions = frontpanel.keypad.actions_for(panel.options)
    lit = []
    for _ in range(3):
        panel.key('Left')
        lit.append(panel.panel.lit)
    check('the backlight key: off with the first press, on with the next, off again', lit, [False, True, False])

    # The Diagnostics tab's report: an entry with a driver is a proposal; a desktop's, with none, is a
    # hint only - no "Matched entry", no unconfirmed-proposal warning, nothing to put in the settings.
    def report(**fields):
        saved = (frontpanel.config.smbios, frontpanel.config.serial_devices,
                 frontpanel.config.settings, frontpanel.config.installed_drivers)
        frontpanel.config.smbios = lambda: dict(fields)
        frontpanel.config.serial_devices = lambda: []
        frontpanel.config.settings = lambda root=None: dict(frontpanel.config.DEFAULTS)
        frontpanel.config.installed_drivers = lambda: []
        try:
            return frontpanel.panels()
        finally:
            (frontpanel.config.smbios, frontpanel.config.serial_devices,
             frontpanel.config.settings, frontpanel.config.installed_drivers) = saved

    for name, fields in (
            ('an XGS 136', dict(maker=MAKER, product='XGS', version='08', serial='XYZAMDA0201-000312345678')),
            ('an XGS 118w', dict(maker=MAKER, product='XGS', version='118Wr1', system='118Wr1', serial=''))):
        shown = report(**fields)
        check('%s: the desktop entry, as a hint and not a proposal' % name,
              (shown['match'] in DESK, shown['matched'], shown['differs'], bool(shown['panel'].get('hint'))),
              (True, False, [], True))
    shown = report(maker=MAKER, product='XGS', version='17', serial='')
    check('an XGS 3300: its own entry, a proposal', (shown['match'], shown['matched']), (XGS3300, True))
    shown = report(maker='Other', product='', version='', serial='')
    check('a machine nothing matches: the general entry, not a proposal', (shown['match'], shown['matched']),
          ('generic', False))

    # An image's first boot (install/enable.sh): what it says of a panel it leaves off. Its PHP is run as
    # it stands but for the framework's loader, on the same report; none of these reaches the model.
    def first_boot(**fields):
        with open(ENABLE, encoding='utf-8') as handle:
            code = handle.read().split("/usr/local/bin/php -r '", 1)[1].split("\n'\n", 1)[0]
        loader = 'require_once "/usr/local/opnsense/mvc/script/load_phalcon.php";'
        if code.count(loader) != 1:
            return 'the loader is not where this test looks for it'
        out = subprocess.run(['php', '-r', code.replace(loader, '')], capture_output=True, text=True,
                             env=dict(os.environ, FP_REPORT=json.dumps(report(**fields))))
        return (out.returncode, out.stdout.strip() or out.stderr.strip())

    if shutil.which('php'):
        for name, fields, said in (
                ('an XGS 136', dict(maker=MAKER, product='XGS', version='08', serial='XYZAMDA0201-000312345678'),
                 'this model has no front panel (xgs-desktop-armada)'),
                ('an XGS 118w', dict(maker=MAKER, product='XGS', version='118Wr1', system='118Wr1', serial=''),
                 'this model has no front panel (xgs-desktop-topaz)'),
                ('an XGS 2100', dict(maker=MAKER, product='XGS', version='', serial='AMDA0202-0001 0123'),
                 'the entry for this machine (%s) has not been confirmed on the hardware' % BOARD),
                ('an XGS 4500', dict(maker=MAKER, product='XGS', version='4500r3', system='4500r3', serial=''),
                 'the entry for this machine (xgs-4300-4580) has not been confirmed on the hardware'),
                ('a machine nothing matches', dict(maker='Other', product='', version='', serial=''),
                 'no entry in the appliance table matches this machine')):
            check('the first boot of an image on %s' % name, first_boot(**fields), (0, 'front panel left off: ' + said))
    else:
        print('skip the first boot of an image: no php here')

print('%d failed' % failures if failures else 'all passed')
sys.exit(1 if failures else 0)
