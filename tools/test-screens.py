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
"""What two screens say of things they read elsewhere, with stand-ins and no firewall.

  - the gateway: of several that OPNsense watches, the one its default route takes - found where OPNsense
    keeps them, an upstream one first, then the smaller priority number, then the later of two alike, one
    switched off or marked down passed over, IPv4 before IPv6 - on the Internet screen and in the menu alike;
    the section they were in before is read only where the present one holds none;
  - the ports: a rate of broken frames is never printed as none, and is whole on sixteen columns; the second
    line is what the verdict was given for, not a few broken frames beside it; a status document
    os-linkhealth no longer writes is not taken for the ports as they are, and the page is told why;
  - the temperature: the cores and threads under it are the kernel's count, not the number of readings;
  - the versions: OPNsense's and the running kernel's, whole on sixteen columns;
  - the driver: the release that runs and not the one installed, between an update and its restart; the
    same release for a module built anew for a new kernel; absent where os-xgs-npu is not installed.

    python3 tools/test-screens.py"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src', 'opnsense', 'scripts', 'frontpanel'))
import menu                                                              # noqa: E402
import screens                                                           # noqa: E402

failures = 0


def check(name, got, want):
    global failures
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


WORK = tempfile.mkdtemp(prefix='frontpanel-screens-')
os.environ['SELFCHECK_RECORD'] = ''
screens.CONFIG_XML = os.path.join(WORK, 'config.xml')
screens.LINKHEALTH_STATUS = os.path.join(WORK, 'status.json')
screens.GATEWAY_STATUS = os.path.join(WORK, 'gateways.status')
screens.ROUTER_FILES = (os.path.join(WORK, '%s_router'), os.path.join(WORK, '%s_routerv6'))
screens.address = lambda device: '192.0.2.10'


def item(name, **fields):
    """A gateway as OPNsense's model of them saves it."""
    row = dict({'disabled': '0', 'name': name, 'interface': 'wan', 'ipprotocol': 'inet', 'gateway': '192.0.2.1',
                'defaultgw': '0', 'monitor_disable': '0', 'force_down': '0', 'priority': '255'}, **fields)
    return '<gateway_item>%s</gateway_item>' % ''.join('<%s>%s</%s>' % (key, value, key)
                                                       for key, value in row.items())


LEASES = ('<wan><if>igc0</if><descr>WAN</descr><enable>1</enable><ipaddr>dhcp</ipaddr></wan>'
          '<lan><if>igc1</if><enable>1</enable><ipaddr>192.168.1.1</ipaddr></lan>'
          '<opt1><if>igc2</if><enable>1</enable><ipaddr>pppoe</ipaddr></opt1>')


def configured(*items, before=(), places=LEASES, routers=()):
    """The configuration, and the gateways its interfaces were given by a lease or a session."""
    with open(screens.CONFIG_XML, 'w', encoding='utf-8') as handle:
        handle.write('<opnsense><interfaces>%s</interfaces><gateways>%s</gateways>'
                     '<OPNsense><Gateways version="1.0.0">%s</Gateways></OPNsense></opnsense>'
                     % (places, ''.join(before), ''.join(items)))
    for name in os.listdir(WORK):
        if name.endswith(('_router', '_routerv6')):
            os.unlink(os.path.join(WORK, name))
    for name in routers:
        with open(os.path.join(WORK, name), 'w', encoding='utf-8') as handle:
            handle.write('192.0.2.1\n')


# --- the default gateway --------------------------------------------------------------------------

LTE = item('LTE', interface='opt1', gateway='198.51.100.1')
screens.dpinger_answers = lambda: [('/var/run/dpinger_LTE.sock', 'LTE 45000 2137 0'),
                                   ('/var/run/dpinger_WAN_FIBRE.sock', 'WAN_FIBRE 0 0 100')]

configured(LTE, item('WAN_FIBRE', defaultgw='1'))
check('two watched gateways: the upstream one is the default', screens.gateway()['name'], 'WAN_FIBRE')
check('and the Internet screen says what that one does', screens.render('wan', 16, 2, {}), ['WAN DOWN', '192.0.2.10'])
check("as does the menu's entry", menu._gateway(), ['GW WAN_FIBRE', 'down 0ms'])
configured(item('WAN_FIBRE', defaultgw='1'), LTE)
check('in either order', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE', priority='10'), LTE)
check('none upstream: the smaller priority number', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE', priority='9'), item('LTE', interface='opt1', priority='10'))
check('compared as numbers', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE', priority='254'), item('LTE', interface='opt1', priority=''))
check('none given counts as the last, 255', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('LTE', priority='1'), item('WAN_FIBRE', defaultgw='1', priority='200'))
check('an upstream one before a smaller number', screens.default_gateway_name(), 'WAN_FIBRE')
configured(LTE, item('WAN_FIBRE'))
check('two alike: the later', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE', gateway=''), LTE)
check('two alike: one whose address comes with a lease counts after the others', screens.default_gateway_name(),
      'WAN_FIBRE')
configured(item('WAN_FIBRE', gateway='', interface='opt1'), item('LTE', gateway='', interface='wan'))
check("two with leases: by their interfaces' places", screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE'), item('LTE', defaultgw='1', disabled='1'))
check('one switched off is passed over', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE'), item('LTE', defaultgw='1', force_down='1'))
check('and so is one marked down', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE'), item('', defaultgw='1'))
check('and one without a name', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE'), item('LTE', ipprotocol='inet6', gateway='2001:db8::1', defaultgw='1'))
check('an IPv4 one before one of IPv6', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE', ipprotocol='inet6', gateway='2001:db8::1'))
check('which is taken where there is no other', screens.default_gateway_name(), 'WAN_FIBRE')

# --- the ones OPNsense makes itself, which are in no part of the configuration ---------------------

configured(LTE, routers=['igc0_router'])
check("a lease's gateway nobody has saved counts before one of priority 255", screens.default_gateway_name(),
      'WAN_DHCP')
check("it is not monitored, and the other one's verdict is not its own", screens.render('wan', 16, 2, {}),
      ['WAN unmonitored', '192.0.2.10'])
check("as the menu's entry says", menu._gateway(), ['GW WAN_DHCP', 'unmonitored'])
configured(LTE, places=LEASES.replace('>WAN<', '>WAN Port1<'), routers=['igc0:slaac_router'])
check("named by the interface's description", screens.default_gateway_name(), 'WAN PORT1_DHCP')
configured(LTE, places=LEASES.replace('<descr>WAN</descr>', ''), routers=['igc2_router'])
check('or by its place, where it has none, and by how it gets its address', screens.default_gateway_name(),
      'OPT1_PPPOE')
configured(LTE, places=LEASES.replace('dhcp', '192.0.2.10'), routers=['igc0_router'])
check('a gateway given to an interface with an address of its own', screens.default_gateway_name(), 'WAN_GW')
configured(LTE)
check('none without a lease', screens.default_gateway_name(), 'LTE')
configured(LTE, places=LEASES.replace('<descr>WAN</descr><enable>1</enable>', '<descr>WAN</descr>'),
           routers=['igc0_router'])
check('none for an interface that is off', screens.default_gateway_name(), 'LTE')
configured(LTE, places=LEASES.replace('<descr>WAN</descr>', '<descr>WAN</descr><virtual>1</virtual>'),
           routers=['igc0_router'])
check('none for one that no owner made', screens.default_gateway_name(), 'LTE')
configured(item('LTE', interface='opt1', gateway='198.51.100.1', priority='253'), routers=['igc0_router'])
check('it counts after a priority number below 254', screens.default_gateway_name(), 'LTE')
configured(LTE, routers=['igc0_routerv6'], places=LEASES.replace('</ipaddr></wan>', '</ipaddr><ipaddrv6>dhcp6</ipaddrv6></wan>'))
check("one for IPv6 counts after any of IPv4's", screens.default_gateway_name(), 'LTE')
configured(routers=['igc0_routerv6'], places='<wan><if>igc0</if><enable>1</enable><ipaddrv6>dhcp6</ipaddrv6></wan>')
check('and is taken where there is no other', screens.default_gateway_name(), 'WAN_DHCP6')
TUNNEL = '<opt2><if>%s</if><enable>1</enable><descr>office</descr><gateway_interface>1</gateway_interface></opt2>'
configured(places=LEASES + TUNNEL % 'wg0', routers=['igc0_router'])
check("a tunnel's own counts after a lease's", screens.default_gateway_name(), 'WAN_DHCP')
configured(places=LEASES + TUNNEL % 'wg0')
check('and is taken where there is no other, by its interface alone', screens.default_gateway_name(), 'OFFICE_GW')
configured(places=(TUNNEL % 'ovpnc1').replace('<gateway_interface>1</gateway_interface>', ''))
check("an OpenVPN client's needs no more than its device", screens.default_gateway_name(), 'OFFICE_VPNV4')
configured(places=TUNNEL % 'gre0')
check("a GRE tunnel's name", screens.default_gateway_name(), 'OFFICE_TUNNELV4')

SAVED = item('WAN_DHCP', gateway='')
screens.dpinger_answers = lambda: [('/var/run/dpinger_LTE.sock', 'LTE 45000 2137 0'),
                                   ('/var/run/dpinger_WAN_DHCP.sock', 'WAN_DHCP 9000 100 0')]
configured(LTE, SAVED, routers=['igc0_router'])
check('saved, it is in the list once', screens.default_gateway_name(), 'WAN_DHCP')
check('and it is watched: its own verdict', screens.render('wan', 16, 2, {})[0], 'WAN ok 9ms')
configured(LTE, item('OTHER', interface='wan', gateway='', disabled='1'), routers=['igc0_router'])
check('saved and switched off, OPNsense makes none beside it', screens.default_gateway_name(), 'LTE')
configured(LTE, item('WAN_DHCP', interface='opt1', gateway='198.51.100.9', disabled='1'), routers=['igc0_router'])
check('and none of a name that is taken', screens.default_gateway_name(), 'LTE')
screens.dpinger_answers = lambda: [('/var/run/dpinger_LTE.sock', 'LTE 45000 2137 0')]
configured(LTE, SAVED, routers=['igc0_router'])
check("watched, and no answer yet: no other gateway's", screens.render('wan', 16, 2, {})[0], 'WAN no reply yet')
configured(LTE, SAVED)
check("no lease now: no gateway, and no other's verdict", screens.render('wan', 16, 2, {})[0], 'WAN no gateway')
check("as the menu's entry says it", menu._gateway(), ['Gateway', 'none monitored'])
configured(LTE, SAVED, places=LEASES.replace('dhcp', '192.0.2.10'))
check('one left over from a lease, on an interface with an address of its own, is passed over',
      screens.default_gateway_name(), 'LTE')
configured(LTE, SAVED, places=LEASES.replace('<descr>WAN</descr><enable>1</enable>', ''))
check('and one of an interface that is off', screens.default_gateway_name(), 'LTE')
configured(LTE, item('WAN_DHCP', interface='opt7', gateway=''))
check('and one of an interface that is gone', screens.default_gateway_name(), 'LTE')
screens.dpinger_answers = lambda: []
configured(item('LTE', interface='opt1', gateway='198.51.100.1', monitor_disable='1'))
check('one whose monitoring is switched off', screens.render('wan', 16, 2, {})[0], 'WAN unmonitored')
screens.dpinger_answers = lambda: [('/var/run/dpinger_LTE.sock', 'LTE 45000 2137 0'),
                                   ('/var/run/dpinger_WAN_FIBRE.sock', 'WAN_FIBRE 0 0 100')]

OLD = '<gateway_item><interface>opt1</interface><gateway>dynamic</gateway><name>%s</name><defaultgw>1</defaultgw></gateway_item>'
configured(before=[OLD % 'WAN_FIBRE'])
check('the section of before, where the present one holds none', screens.default_gateway_name(), 'WAN_FIBRE')
configured(item('WAN_FIBRE'), before=[OLD % 'LTE'])
check('and not beside it', screens.default_gateway_name(), 'WAN_FIBRE')

configured()
check('no gateway in the configuration: the first that answers', screens.gateway()['name'], 'LTE')
os.unlink(screens.CONFIG_XML)
check('a configuration that cannot be read names none', screens.default_gateway_name(), '')
screens.dpinger_answers = lambda: []
with open(screens.GATEWAY_STATUS, 'w', encoding='utf-8') as out:
    out.write('a:2:{s:3:"LTE";s:4:"none";s:9:"WAN_FIBRE";s:4:"down";}')
configured(LTE, item('WAN_FIBRE', defaultgw='1'))
found = screens.gateway()
check("no socket to ask: OPNsense's last word on the default one", (found['name'], found['state']), ('WAN_FIBRE', 'down'))

# --- the ports ------------------------------------------------------------------------------------


def reason(code, severity, text, advisory=False):
    return {'code': code, 'severity': severity, 'text': text, 'advisory': advisory, 'params': {}}


def written(state, ppm, *reasons, age=0):
    """os-linkhealth's status document with one good port and one in `state`, written `age` seconds ago."""
    ports = [{'if': 'igc1', 'label': 'PortA1', 'link': {'state': 'active'}, 'window': {'error_ppm': 0},
              'verdict': {'state': 'ok', 'reasons': [reason('clean', 'info', 'clean')]}},
             {'if': 'igc2', 'label': 'PortA2', 'link': {'state': 'active'}, 'window': {'error_ppm': ppm},
              'verdict': {'state': state, 'reasons': list(reasons)}}]
    with open(screens.LINKHEALTH_STATUS, 'w', encoding='utf-8') as handle:
        json.dump({'ports': ports}, handle)
    when = time.time() - age
    os.utime(screens.LINKHEALTH_STATUS, (when, when))


def second(width=16):
    return screens.render('ports', width, 2, {})[1]


for ppm, narrow, wide in ((38000, '3.8% bad frames', '3.8% bad frames'), (1000, '0.1% bad frames', '0.1% bad frames'),
                          (300, '0.03% bad frames', '0.03% bad frames'), (100, '0.01% bad frames', '0.01% bad frames'),
                          (42, '0.004% bad', '0.004% bad frames'), (10, '0.001% bad', '0.001% bad frames'),
                          (3, '0.0003% bad', '0.0003% bad frames'), (1000000, '100.0% bad', '100.0% bad frames')):
    written('warn', ppm, reason('errors_warn', 'warn', 'corrupted frames'))
    check('%d broken frames in a million, on sixteen columns and on twenty' % ppm, (second(), second(20)), (narrow, wide))
check('the first line is the port and its verdict', screens.render('ports', 16, 2, {})[0], 'PortA2 WARN')

lost = reason('flapping_warn', 'warn', 'link lost 4 times')
written('warn', 3, lost)
check('a link that comes and goes, and a few broken frames beside it: the link', second(), 'link lost 4 time')
written('warn', 20, reason('errors_watch', 'watch', 'a few frames'), lost)
check('and so where the frames are named first, for a lesser verdict', second(), 'link lost 4 time')
written('warn', 0, reason('optics_hot_fail', 'warn', 'transceiver is at 90 C', advisory=True), lost)
check("a transceiver's reading does not stand in for the reason", second(), 'link lost 4 time')
written('fail', 38000)
check('a document that gives no reason: the rate', second(), '3.8% bad frames')
written('fail', 0)
check('and with no rate, the verdict', second(), 'fail')
written('ok', 0)
check('all well', screens.render('ports', 16, 2, {}), ['Ports OK', '2 of 2 linked'])


def told():
    entry = [entry for entry in screens.catalogue(16, 2, {}) if entry['key'] == 'ports'][0]
    return entry['available'], entry.get('reason', '')


written('ok', 0, age=-3600)
check('a document written before the clock was put back is shown', told()[0], True)
written('ok', 0, age=540)
check('one of some minutes ago is shown', told()[0], True)
written('ok', 0, age=3 * 86400)
check('one of days ago is not', screens.render('ports', 16, 2, {}), None)
shown, why = told()
check('and the page is told that it is no longer written', (shown, 'no longer runs' in why), (False, True))
os.unlink(screens.LINKHEALTH_STATUS)
shown, why = told()
check('with none at all, that os-linkhealth is not installed', (shown, 'is not installed' in why), (False, True))


# --- the temperature ------------------------------------------------------------------------------

def processor(cores, threads, readings=None, **more):
    """sysctl(8) of a processor as FreeBSD gives it: a temperature under every thread, not every core."""
    values = {'dev.cpu.%d.temperature' % n: '46.1C' for n in range(threads if readings is None else readings)}
    values.update({name: count for name, count in (('kern.smp.cores', cores), ('hw.ncpu', threads)) if count})
    values.update({name.replace('__', '.'): value for name, value in more.items()})
    screens._run = lambda command: ''.join('%s=%s\n' % (name, value) for name, value in values.items()
                                           if any((name + '.').startswith(asked + '.') for asked in command[2:]))


processor(4, 8)
check('four cores of two threads each are four', screens.render('temperature', 20, 2, {}),
      ['CPU 46C max 46C', '4 cores 8 threads'])
processor(6, 12, readings=11)
check('and one thread without a reading changes nothing', screens.render('temperature', 20, 2, {})[1], '6 cores 12 threads')
check('sixteen columns hold the cores', screens.render('temperature', 16, 2, {})[1], '6 cores')
processor(4, 4)
check('a core of one thread needs no second number', screens.render('temperature', 20, 2, {})[1], '4 cores')
processor(1, 1)
check('one is not "1 cores"', screens.render('temperature', 20, 2, {})[1], '1 core')
processor(4, 8, dev__pchtherm__0__temperature='51.0C')
check("the board's own sensor stands there instead", screens.render('temperature', 20, 2, {})[1], 'brd 51C')
processor(0, 0, readings=4)
check('a kernel that gives no count: none is made up', screens.render('temperature', 20, 2, {}), ['CPU 46C max 46C', ''])
processor(2, 4, readings=0)
check('no sensor, no screen', screens.render('temperature', 20, 2, {}), None)


# --- the versions ---------------------------------------------------------------------------------

def firewall(core='26.7.11p3', kernel='15.1-RELEASE-p8', booted=None, modules=('octep.ko',)):
    """What the firewall answers of itself: its versions, when it started and the modules in its kernel."""
    def answer(command):
        if command[0].endswith('opnsense-version'):
            return core + '\n' if core else ''
        if command[0].endswith('kldstat'):
            return 'Id Refs Address                Size Name\n' + ''.join(
                '%2d    1 0xffffffff82a00000   10000 %s\n' % (n, name) for n, name in enumerate(('kernel',) + modules, 1))
        values = {'kern.osrelease': kernel, 'kern.boottime': booted and '{ sec = %d, usec = 1 } Thu Dec 31' % booted}
        return ''.join('%s=%s\n' % (name, values[name]) for name in command[2:] if values.get(name))
    screens._run = answer


def shown(name, width=16):
    return screens.render(name, width, 2, {})


firewall()
check('the versions on twenty columns', shown('versions', 20), ['OPNsense 26.7.11p3', 'Kernel 15.1-p8'])
check('and on sixteen, where the name gives way to the number', shown('versions'), ['OPN 26.7.11p3', 'Kernel 15.1-p8'])
firewall(core='26.7.9', kernel='15.1-RELEASE')
check('a shorter one keeps the name there', shown('versions'), ['OPNsense 26.7.9', 'Kernel 15.1'])
firewall(core='')
check('no answer for one of them is said', shown('versions'), ['OPNsense ?', 'Kernel 15.1-p8'])
firewall(core='', kernel='')
check('with none there is no screen', shown('versions'), None)

# --- the driver -----------------------------------------------------------------------------------

screens.DRIVER_SHARE = os.path.join(WORK, 'share')
screens.DRIVER_MODULES = os.path.join(WORK, 'modules')
screens.DRIVER_LOADED = os.path.join(WORK, 'loaded.json')
for name in (os.path.join(screens.DRIVER_SHARE, 'source.prev'), screens.DRIVER_MODULES):
    os.makedirs(name)
NOW = int(time.time())
BOOT = NOW - 3600
OCTEP = os.path.join(screens.DRIVER_MODULES, 'octep.ko')


def laid(path, text, age):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)
    os.utime(path, (NOW - age, NOW - age))


def installed(release, age, commit='0123456789abcdef', module='driver', module_age=None):
    """A release installed `age` seconds ago, and its module."""
    laid(os.path.join(screens.DRIVER_SHARE, 'installed.json'),
         json.dumps(dict({'commit': commit, 'date': '2026-12-29T23:08:14+04:00', 'installed_at': NOW - age},
                         **({'release': release} if release else {}))), age)
    laid(OCTEP, module, age if module_age is None else module_age)
    laid(OCTEP + '.kernel', 'FreeBSD 15.1-RELEASE-p8', age)


def before(release, age):
    """The tree of the release an update took the place of."""
    laid(os.path.join(screens.DRIVER_SHARE, 'source.prev', '.update-commit'),
         'fedcba9876543210 2026-12-01T10:00:00+04:00 %s\n' % release, age)


def kept(module, booted=BOOT):
    """What an update kept of the module this boot loaded."""
    laid(screens.DRIVER_LOADED, json.dumps(
        {'boottime': booted, 'modules': {OCTEP: hashlib.md5(module.encode()).hexdigest()} if module else {}}), 60)


def page():
    return [entry for entry in screens.catalogue(16, 2, {}) if entry['key'] == 'driver'][0]


firewall(booted=BOOT)
check('os-xgs-npu not installed: no screen', shown('driver'), None)
check('and the page is told why', 'is not installed' in page()['reason'], True)
check("nor an entry in the panel's menu", [item.title for item in menu.tree({}, 16, []).children[0].children
                                           if item.title in ('Driver', 'Versions')], ['Versions'])
installed('v1.0.0-beta.1', 7200)
check('the release installed before this boot runs', shown('driver'), ['Driver octep', '1.0.0-beta.1'])
check("and is in the menu", [item.title for item in menu.tree({}, 16, []).children[0].children
                             if item.title in ('Driver', 'Versions')], ['Versions', 'Driver'])
check('nothing waits for a restart', 'waiting' in page(), False)
installed('v0.2.0-alpha.3.1', 7200)
check('sixteen columns hold a longer number', shown('driver')[1], '0.2.0-alpha.3.1')
installed('', 7200)
check('a build of a branch: its commit and its day', shown('driver')[1], '0123456 26-12-29')

installed('v1.0.0-beta.1', 7200, module='for the new kernel', module_age=60)
check('the same release built for a new kernel before the restart is no other one', shown('driver'),
      ['Driver octep', '1.0.0-beta.1'])

before('v0.2.0-alpha.6', 7200)
installed('v1.0.0-beta.1', 60, module='new driver')
kept('old driver')
check('an update in this boot: the release before it runs', shown('driver'), ['Old driver runs', '0.2.0-alpha.6'])
check('and the page is told which one waits', page().get('waiting'), '1.0.0-beta.1')
kept('new driver')
check('an update whose driver is the same leaves nothing waiting', (shown('driver'), 'waiting' in page()),
      (['Driver octep', '1.0.0-beta.1'], False))
kept('old driver')
before('v0.2.0-alpha.6', 120)
check('two updates in one boot: the first of them never ran', shown('driver'), ['Old driver runs', 'restart for new'])
kept('old driver', booted=BOOT - 86400)
check('what was kept in another boot says nothing of this one', shown('driver'), ['Driver on disk', '1.0.0-beta.1'])
kept('')
check('put there by hand since the boot: the one on the disk', shown('driver'), ['Driver on disk', '1.0.0-beta.1'])

installed('v1.0.0-beta.1', 7200)
firewall(booted=BOOT, modules=('npuep.ko',))
check('a driver the kernel has not taken', shown('driver'), ['Driver octep', 'not loaded'])
os.unlink(OCTEP + '.kernel')
check("a module of another's is not taken for it", shown('driver'), None)

shutil.rmtree(WORK, ignore_errors=True)
print('%d failed' % failures if failures else 'all passed')
sys.exit(1 if failures else 0)
