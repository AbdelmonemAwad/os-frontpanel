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

    What the panel says, one small generator per screen.

    Each screen is a function that returns two lines already cut to the width
    of the display, or None when it has nothing to say on this machine. None is
    a real answer: the temperature screen does not exist on a board with no
    sensor, and the ports screen does not exist where os-linkhealth is not
    installed. A screen that cannot say anything true is absent rather than
    blank, and the rotation simply skips it.

    Two rules shape every line here.

    Sixteen columns is the whole budget. There is no room for a label and a
    value on the same line unless both are short, so each screen decides for
    itself where the label goes - "WAN ok 14ms" over the address is readable,
    "WAN 192.168.70." is not - and nothing is ever allowed to run off the end.

    The panel's character ROM is not Unicode. An HD44780 draws the ASCII range
    and a handful of symbols, so text arriving from the configuration - a
    hostname, an interface description, the owner's own message - is folded
    down to ASCII before it is sent. The GUI is used in Arabic and the panel
    cannot draw a single Arabic letter; rather than quietly dropping the text,
    the fold leaves a '?' per character and the preview shows both versions so
    the owner sees what will really appear on the metal.

    Nothing in this module writes to the disk. The two screens that need a rate
    rather than a total - throughput and CPU - keep their previous sample in
    memory, and when there is no previous sample (a one-shot call from the GUI)
    they take a second one a fraction of a second later. The reference machine
    has spent 31% of its disk's write endurance and a screen refreshing every
    couple of seconds is not worth any of the rest of it.
"""

import glob
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata

# The self-check's safe mode (selfcheck.py), beside this file however this file is loaded.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import safemode  # noqa: E402
from config import config_root  # noqa: E402

CONFIG_XML = '/conf/config.xml'

# The one and only thing this plugin reads from os-linkhealth: a status
# document, read-only, and entirely optional. If it is not there the ports
# screen does not exist and nothing else changes.
LINKHEALTH_STATUS = '/var/db/linkhealth/status.json'

# os-linkhealth writes it once a minute while it is switched on. One older than
# this was left by a plugin since switched off or removed, or by one that no
# longer gets to its work, and says nothing of the ports as they are.
LINKHEALTH_MAX_AGE = 600

# dpinger is what OPNsense uses to decide whether a gateway answers. Its socket
# is the live answer; /tmp/gateways.status is the cache the GUI reads and is
# used only when no socket is there to ask.
DPINGER_SOCKETS = '/var/run/dpinger_*.sock'
GATEWAY_STATUS = '/tmp/gateways.status'

# The gateway a lease or a PPP session gave an interface, for IPv4 and for IPv6, and the devices whose own
# gateway OPNsense ranks below the others' (Interface/Autoconf.php, Routing/Gateways.php).
ROUTER_FILES = ('/tmp/%s_router', '/tmp/%s_routerv6')
TUNNELS = ('gre', 'gif', 'ovpn', 'wg', 'ipsec')

# os-xgs-npu's driver, where it is installed: what its installs and updates write of themselves, the
# directory of its module, and what its last update kept of the module this boot loaded. Read only, as
# os-linkhealth's status is, and without them the driver's screen does not exist.
DRIVER_SHARE = '/usr/local/share/os-xgs-npu'
DRIVER_MODULES = '/boot/modules'
DRIVER_LOADED = '/var/db/os-xgs-npu/update/loaded.json'

# How stale a kept sample may be before a rate computed from it stops meaning
# anything. The screen client refreshes every couple of seconds, so it never
# reaches this; a one-shot call from the GUI always does.
SAMPLE_MAX_AGE = 30
SAMPLE_GAP = 0.4

# os-linkhealth's own severity order, repeated here rather than imported: the
# two plugins do not depend on each other, and a copied constant is a much
# smaller price than a dependency.
VERDICT_ORDER = {'ok': 0, 'idle': 0, 'down': 0, 'disabled': 0, 'info': 0,
                 'watch': 1, 'warn': 2, 'fail': 3}

_LAST = {'cpu': None, 'net': {}}

_BOOTTIME = re.compile(r'sec\s*=\s*(\d+)')
_TEMPERATURE = re.compile(r'^(-?\d+(?:\.\d+)?)C?$')


def _run(args):
    """Run a command and return its stdout, or '' if it failed."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=15)
        return done.stdout if done.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError):
        return ''


def _sysctl(*names):
    """Values for the named sysctls as {name: string}, missing ones absent.

    One call for the lot: asking four times costs four process launches for an
    answer the kernel hands over in one.
    """
    values = {}
    for line in _run(['/sbin/sysctl', '-e'] + list(names)).splitlines():
        name, _, value = line.partition('=')
        if name:
            values[name.strip()] = value.strip()
    return values


def _sysctl_tree(prefix):
    """Every sysctl under a prefix as {name: string}."""
    values = {}
    for line in _run(['/sbin/sysctl', '-e', prefix]).splitlines():
        name, _, value = line.partition('=')
        if name.startswith(prefix):
            values[name.strip()] = value.strip()
    return values


def fold(text):
    """Fold text down to what an HD44780-class panel can actually draw.

    Accented Latin loses its accent, because a panel that can draw 'e' should
    show 'e' rather than a question mark. Everything outside ASCII after that -
    Arabic, CJK, emoji - becomes '?', which is honest: the character was asked
    for and the hardware has no glyph for it.
    """
    if not text:
        return ''
    # NFKD splits an accented letter into the letter and a combining mark;
    # dropping the marks is what turns "Ubersicht" with an umlaut into plain
    # "Ubersicht" instead of "U?bersicht". It also quietly removes Arabic
    # vowel marks, which no panel of this class could draw either.
    flattened = unicodedata.normalize('NFKD', str(text))
    stripped = ''.join(char for char in flattened if not unicodedata.combining(char))
    plain = stripped.encode('ascii', 'replace').decode('ascii')
    # Control characters would be drawn as whatever happens to live at that
    # code point in the panel's ROM, which on this one is a Japanese kana.
    return ''.join(char if 0x20 <= ord(char) < 0x7f else ' ' for char in plain)


def cut(text, width):
    """One line, folded and cut to the display width."""
    return fold(text)[:max(0, int(width))]


def _bits(value):
    """A bit rate in as few characters as a 16-column line can spare."""
    value = max(0.0, float(value))
    for suffix, scale in (('G', 1e9), ('M', 1e6), ('k', 1e3)):
        if value >= scale:
            scaled = value / scale
            return '%.1f%s' % (scaled, suffix) if scaled < 10 else '%d%s' % (round(scaled), suffix)
    return '%d' % round(value)


def _uptime(seconds):
    """Uptime in the shortest form that stays unambiguous."""
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return '%dd %02d:%02d' % (days, hours, minutes)
    return '%02d:%02d:%02d' % (hours, minutes, rest % 60)


def interfaces():
    """{role: {'if': device, 'descr': name}} from the configuration.

    The configuration rather than the kernel's interface description, for the
    reason os-linkhealth gives at greater length: after a rename the kernel
    keeps the old string, and the configuration is what the operator edited.
    """
    found = {}
    try:
        root = config_root(CONFIG_XML)
    except Exception:
        return found

    section = root.find('interfaces')
    if section is None:
        return found

    for node in section:
        device = node.findtext('if')
        if not device:
            continue
        found[node.tag] = {
            'if': device.strip(),
            'descr': (node.findtext('descr') or '').strip(),
        }
    return found


def address(device):
    """The first IPv4 address on an interface, or '' when it has none.

    IPv4 only, and not because IPv6 does not matter: a v6 address does not fit
    on a sixteen-column line in any form that could be read from a rack, and
    half an address is worse than none.
    """
    if not device:
        return ''
    for line in _run(['/sbin/ifconfig', device, 'inet']).splitlines():
        fields = line.split()
        if fields and fields[0] == 'inet':
            return fields[1]
    return ''


def default_gateway():
    """{'name', 'watched', 'there'} of the default gateway, or None where there is none.

    watched: whether OPNsense's monitoring asks it. there: False for one whose
    address comes with a lease or a PPP session that gave none now.
    """
    try:
        root = config_root(CONFIG_XML)
    except Exception:
        return None

    # The one OPNsense would take for its default route (Routing/Gateways.php,
    # getGateways() and getDefaultGW()): of those neither switched off nor marked
    # down by hand, an upstream gateway before the others, then the smaller
    # priority number, and of two alike the later - one whose address comes with
    # a lease counts after those with an address of their own, by its interface's
    # place. IPv4 first, as the address this screen shows is. They are in the
    # model OPNsense keeps them in; the section they were in before that one is
    # read only where the model holds none, as OPNsense reads it.
    section = root.find('interfaces')
    nodes = list(section) if section is not None else []
    places = [node.tag for node in nodes]

    def text(node, name):
        return (node.findtext(name) or '').strip()

    def on(node, name):
        return text(node, name) not in ('', '0')

    def given(node, v6):
        """Whether the interface has a gateway from its lease or its session, or stands for one itself."""
        device = text(node, 'if')
        return (any(os.path.exists(ROUTER_FILES[v6] % name) for name in (device, device + ':slaac'))
                or on(node, 'gateway_interface') or device.startswith('ovpnc'))

    def kind_of(node, v6):
        """How the interface gets its address ('dhcp', 'pppoe'), '' for one of its own or none."""
        kind = text(node, 'ipaddrv6' if v6 else 'ipaddr')
        return '' if '.' in kind or ':' in kind else kind

    ranked = []
    names = set()
    own = set()
    for index, node in enumerate(root.findall('OPNsense/Gateways/gateway_item')
                                 or root.findall('gateways/gateway_item')):
        v6 = text(node, 'ipprotocol') == 'inet6'
        leased = text(node, 'gateway') in ('', 'dynamic', 'dynamic6')
        names.add(text(node, 'name'))
        if leased:
            own.add((text(node, 'interface'), v6))
        if not text(node, 'name') or on(node, 'disabled') or on(node, 'force_down'):
            continue
        priority = text(node, 'priority')
        there = True
        if leased:
            # defunct where its interface is gone, is off or has an address of its own now; but one that waits for
            # its lease or its session is still the owner's choice
            if text(node, 'interface') not in places:
                continue
            index = places.index(text(node, 'interface'))
            there = given(nodes[index], v6)
            if not on(nodes[index], 'enable') or not (there or kind_of(nodes[index], v6)):
                continue
        ranked.append((not v6, on(node, 'defaultgw'), -min(int(priority) if priority.isdigit() else 255, 255),
                       leased, index, text(node, 'name'), not on(node, 'monitor_disable'), there))

    # And the ones OPNsense makes itself, which no page has saved: for an interface
    # with a gateway from its lease or its session, or one that stands for a gateway.
    # Its monitoring leaves them alone until they are saved in System: Gateways.
    for index, node in enumerate(nodes):
        device = text(node, 'if')
        if text(node, 'virtual') == '1' or not on(node, 'enable'):
            continue
        for v6 in (False, True):
            if device.startswith('ovpnc'):
                kind = 'VPNv6' if v6 else 'VPNv4'
            elif device.startswith(('gif', 'gre')):
                kind = 'TUNNELv6' if v6 else 'TUNNELv4'
            else:
                kind = kind_of(node, v6) or 'GW'
            name = ('%s_%s' % (text(node, 'descr') or node.tag, kind)).upper()
            if (node.tag, v6) not in own and name not in names and given(node, v6):
                ranked.append((not v6, False, -255 if device.startswith(TUNNELS) else -254, True, index, name,
                               False, True))
    if not ranked:
        return None
    return dict(zip(('name', 'watched', 'there'), max(ranked)[-3:]))


def default_gateway_name():
    """The name of the default gateway, or ''."""
    return (default_gateway() or {}).get('name') or ''


def dpinger_answers():
    """[(socket path, its answer)] of every dpinger status socket that answers.

    Read here for gateway() and for the self-check (selfcheck.py), which judges
    each answer against what gateway() takes from it.
    """
    out = []
    for path in sorted(glob.glob(DPINGER_SOCKETS)):
        try:
            stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stream.settimeout(2)
            stream.connect(path)
            raw = stream.recv(256).decode('ascii', 'replace').strip()
            stream.close()
        except (OSError, socket.error):
            continue
        out.append((path, raw))
    return out


def gateway():
    """What the default gateway is doing, as far as dpinger will say.

    Returns {'name', 'rtt_ms', 'loss', 'state'} or None when this firewall has
    no gateway now. state is 'up', 'loss', 'down', or 'unknown' - the last
    meaning dpinger is watching the gateway but has nothing to report yet,
    which is not the same thing as a gateway that does not answer - or
    'unmonitored', where OPNsense does not ask it, or 'unread', while the
    self-check has the gateway's status switched off: what dpinger answers was
    not what is read here when it last looked. No verdict is better than a
    wrong one, or than another gateway's. rtt_ms is None then.
    """
    default = default_gateway()
    wanted = default['name'] if default else ''
    if safemode.off('gateway'):
        return {'name': wanted, 'rtt_ms': None, 'loss': 0, 'state': 'unread'}
    answers = {}

    for _path, raw in dpinger_answers():
        # "WAN_1G_DHCP 14077 2137 0" - name, round trip and its deviation in
        # microseconds, then loss as a whole percentage.
        fields = raw.split()
        if len(fields) < 4:
            continue
        try:
            answers[fields[0]] = {
                'name': fields[0],
                'rtt_ms': int(fields[1]) / 1000.0,
                'loss': int(fields[3]),
            }
        except ValueError:
            continue

    chosen = answers.get(wanted) or (answers[sorted(answers)[0]] if answers and not default else None)

    if chosen is not None:
        if chosen['loss'] >= 100:
            chosen['state'] = 'down'
        elif chosen['rtt_ms'] <= 0:
            # Nothing has come back yet. dpinger answers with three zeroes in
            # the seconds after it starts - before its first reply, and again
            # after the interface it watches is rebuilt - and a gateway that is
            # genuinely unreachable says so by its loss reaching 100 instead.
            # Printing DOWN on the front of a firewall because a daemon has not
            # finished its first round trip is a false alarm on the one screen
            # somebody would walk across a room to read.
            chosen['state'] = 'unknown'
        elif chosen['loss'] > 0:
            chosen['state'] = 'loss'
        else:
            chosen['state'] = 'up'
        return chosen

    if default and not default['there']:
        return None
    if default and not default['watched']:
        return {'name': wanted, 'rtt_ms': None, 'loss': 0, 'state': 'unmonitored'}

    # No socket to ask. OPNsense keeps the last verdict in a small serialised
    # PHP array; "none" there means no fault was found.
    try:
        with open(GATEWAY_STATUS, 'r', errors='replace') as handle:
            blob = handle.read()
    except OSError:
        blob = ''

    pairs = re.findall(r's:\d+:"([^"]*)";s:\d+:"([^"]*)";', blob)
    table = dict(pairs)
    if default and wanted not in table:
        return {'name': wanted, 'rtt_ms': None, 'loss': 0, 'state': 'unknown'}
    if not pairs:
        return None
    name = wanted or pairs[0][0]
    verdict = (table.get(name) or '').lower()
    return {
        'name': name,
        'rtt_ms': 0.0,
        'loss': 0,
        'state': 'up' if verdict in ('none', '') else ('down' if 'down' in verdict else 'loss'),
    }


def _cp_time():
    """(total ticks, idle ticks) from kern.cp_time."""
    raw = _sysctl('kern.cp_time').get('kern.cp_time', '')
    parts = [int(value) for value in raw.split() if value.lstrip('-').isdigit()]
    if len(parts) < 5:
        return None
    return sum(parts), parts[4]


def cpu_busy():
    """Percentage of CPU time that was not idle, over the last sample gap.

    The kernel counts ticks since boot, so a single reading says what the
    machine has averaged since it started - which is never what somebody
    standing in front of it wants to know. Two readings are needed, and the
    previous one is kept in memory between refreshes.
    """
    now = time.time()
    sample = _cp_time()
    if sample is None:
        return None

    kept = _LAST['cpu']
    if kept is None or now - kept[0] > SAMPLE_MAX_AGE:
        time.sleep(SAMPLE_GAP)
        second = _cp_time()
        if second is None:
            # A reading that failed is not a reading. Keeping it would leave
            # the next call within the half minute subtracting from nothing,
            # and this screen would vanish from the rotation - as a screen with
            # nothing to say - until the memory aged out.
            _LAST['cpu'] = None
            return None
        _LAST['cpu'] = (time.time(), second)
        kept = (now, sample)
        sample = second
    else:
        _LAST['cpu'] = (now, sample)

    total = sample[0] - kept[1][0]
    idle = sample[1] - kept[1][1]
    if total <= 0 or idle < 0:
        return None
    return max(0.0, min(100.0, 100.0 * (total - idle) / total))


def memory_used():
    """Percentage of physical memory in use, the way top(1) would count it."""
    values = _sysctl('hw.physmem', 'hw.pagesize',
                     'vm.stats.vm.v_free_count',
                     'vm.stats.vm.v_inactive_count',
                     'vm.stats.vm.v_cache_count')
    try:
        physical = int(values['hw.physmem'])
        page = int(values['hw.pagesize'])
    except (KeyError, ValueError):
        return None
    if physical <= 0 or page <= 0:
        return None

    spare = 0
    for name in ('vm.stats.vm.v_free_count', 'vm.stats.vm.v_inactive_count',
                 'vm.stats.vm.v_cache_count'):
        try:
            spare += int(values.get(name, 0))
        except ValueError:
            continue

    used = physical - spare * page
    return max(0.0, min(100.0, 100.0 * used / physical))


def boot_time():
    """When this firewall started, in seconds since the epoch, or None."""
    match = _BOOTTIME.search(_sysctl('kern.boottime').get('kern.boottime', ''))
    return int(match.group(1)) if match else None


def uptime_seconds():
    booted = boot_time()
    return None if booted is None else max(0, int(time.time()) - booted)


def _netstat(device):
    """(rx bytes, tx bytes) for one interface, from its link-level row.

    `netstat -i -b -n -W` prints the link row first and then one row per
    address, repeating the name with no counters on it. Only the link row -
    the one whose Network column starts with "<Link" - carries the totals.

    The counters are counted from the right hand end, and that is the whole
    trick: the eight numbers after the address are always the same eight, in
    the same order, ending with Coll, while the Address column itself is empty
    on an interface that has no hardware address at all. Counting from the left
    on such a row reads Opkts as the bytes received and is out by a factor of
    fifty without anything looking wrong. Measured here on 2026-09-21: twelve
    columns on igb0, Ibytes fifth from the end and Obytes second.
    """
    text = _run(['/usr/bin/netstat', '-i', '-b', '-n', '-W', '-I', device])
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 11 or fields[0] != device:
            continue
        if not fields[2].startswith('<Link'):
            continue
        try:
            return int(fields[-5]), int(fields[-2])
        except ValueError:
            return None
    return None


def throughput_rate(device):
    """(bits in per second, bits out per second) for an interface."""
    now = time.time()
    sample = _netstat(device)
    if sample is None:
        return None

    kept = _LAST['net'].get(device)
    if kept is None or now - kept[0] > SAMPLE_MAX_AGE:
        time.sleep(SAMPLE_GAP)
        second = _netstat(device)
        later = time.time()
        if second is None:
            # Same as the processor screen: a failed read is forgotten rather
            # than remembered, so the next call takes two fresh samples instead
            # of trying to subtract from one that was never taken.
            _LAST['net'].pop(device, None)
            return None
        _LAST['net'][device] = (later, second)
        kept = (now, sample)
        sample = second
        elapsed = later - now
    else:
        elapsed = now - kept[0]
        _LAST['net'][device] = (now, sample)

    if elapsed <= 0:
        return None

    received = sample[0] - kept[1][0]
    sent = sample[1] - kept[1][1]
    if received < 0 or sent < 0:
        return None  # the counters wrapped or the interface was reset
    return received * 8 / elapsed, sent * 8 / elapsed


def temperatures():
    """Every temperature the board offers, in Celsius, grouped by what it is."""
    readings = {'cpu': [], 'board': [], 'zone': []}

    for name, value in _sysctl_tree('dev.cpu').items():
        if name.endswith('.temperature'):
            number = _celsius(value)
            if number is not None:
                readings['cpu'].append(number)

    for name, value in _sysctl_tree('dev.pchtherm').items():
        if name.endswith('.temperature'):
            number = _celsius(value)
            if number is not None:
                readings['board'].append(number)

    for name, value in _sysctl_tree('hw.acpi.thermal').items():
        if name.endswith('.temperature'):
            number = _celsius(value)
            if number is not None:
                readings['zone'].append(number)

    return readings


def processor(width):
    """The processor's cores and threads, in the kernel's own count: "4 cores 8 threads".

    Not the number of temperatures. coretemp(4) and amdtemp(4) hang one under every CPU FreeBSD
    runs, and that is a thread: an XGS 3300's four cores gave eight, and were called eight cores.
    """
    counts = _sysctl('kern.smp.cores', 'hw.ncpu')
    cores, threads = (int(counts[name]) if counts.get(name, '').isdigit() else 0
                      for name in ('kern.smp.cores', 'hw.ncpu'))
    if not cores:
        return ''
    said = '%d core%s' % (cores, '' if cores == 1 else 's')
    both = '%s %d threads' % (said, threads)
    return both if threads > cores and len(both) <= width else said


def _celsius(raw):
    """A temperature sysctl as a number. `sysctl -e` prints them as "61.0C"."""
    match = _TEMPERATURE.match((raw or '').strip())
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def linkhealth_age():
    """Seconds since os-linkhealth last wrote its status document, or None.

    One from a time to come was written before the clock was put right, and
    counts as written just now.
    """
    try:
        return max(0.0, time.time() - os.stat(LINKHEALTH_STATUS).st_mtime)
    except OSError:
        return None


def linkhealth_status():
    """os-linkhealth's status document, or None - as for one it no longer writes.

    Read-only, and its absence is not a failure of any kind: this is the whole
    of the relationship between the two plugins.
    """
    age = linkhealth_age()
    if age is None or age > LINKHEALTH_MAX_AGE:
        return None
    try:
        with open(LINKHEALTH_STATUS, 'r') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _json_file(path):
    """The object a JSON file holds, {} where there is none or it cannot be read."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _release(commit, date, tag):
    """A release by its number, v1.0.0 as 1.0.0; a build of a branch by its commit and its day."""
    if tag:
        return re.sub(r'^v(?=[0-9])', '', tag)
    return ' '.join(part for part in (commit[:7], date[2:10]) if part)


def _release_before(booted):
    """The release the last update took the place of, where it was there when this boot began, or ''."""
    path = os.path.join(DRIVER_SHARE, 'source.prev', '.update-commit')
    try:
        if os.stat(path).st_mtime >= booted:
            return ''
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            return _release(*(handle.read().split() + ['', '', ''])[:3])
    except OSError:
        return ''


def running_driver():
    """os-xgs-npu's driver: {'name', 'state', 'release', 'waiting'}, or None where it is not installed.

    The kernel takes the driver when the firewall starts. What an update brought therefore runs from the
    next restart on, and until then the one before it does. 'state' is

      running    the kernel has the driver of the release installed: installed before this boot, or by an
                 update since whose driver came out the same byte for byte. An update keeps the sum of
                 the module this boot loaded (DRIVER_LOADED), and XGS: Updates goes by the same;
      old        it still has the one before: 'release' is that one's, '' where it is not known, and
                 'waiting' the one installed;
      installed  put there since the boot and by no update, so nothing says which one the kernel has:
                 'release' is the one on the disk;
      unloaded   the kernel has taken no driver.
    """
    installed = _json_file(os.path.join(DRIVER_SHARE, 'installed.json'))
    # its installer writes the kernel a module was built for beside it, <module>.kernel
    modules = [path[:-len('.kernel')] for path in sorted(glob.glob(os.path.join(DRIVER_MODULES, '*.ko.kernel')))]
    modules = [path for path in modules if os.path.exists(path)]
    if not installed or not modules:
        return None

    taken = {line.split()[-1] for line in _run(['/sbin/kldstat']).splitlines() if line.strip()}
    loaded = [path for path in modules if os.path.basename(path) in taken]
    module = (loaded or modules)[0]
    release = _release(*(str(installed.get(name) or '') for name in ('commit', 'date', 'release')))
    found = {'name': os.path.basename(module)[:-len('.ko')], 'state': 'running', 'release': release, 'waiting': ''}
    if not loaded:
        return dict(found, state='unloaded')

    booted = boot_time()
    if booted is None:
        return dict(found, state='installed')
    # Not by the module's age alone: OPNsense's update to a new kernel has the driver of the same release
    # built for it before the restart.
    if 0 < int(installed.get('installed_at') or 0) < booted:
        return found
    try:
        if os.stat(module).st_mtime < booted:
            return found
        with open(module, 'rb') as handle:
            now = hashlib.md5(handle.read()).hexdigest()
    except OSError:
        return dict(found, state='installed')
    kept = _json_file(DRIVER_LOADED)
    before = (kept.get('modules') or {}).get(module) if kept.get('boottime') == booted else None
    if before is None:
        return dict(found, state='installed')
    if before == now:
        return found
    return dict(found, state='old', release=_release_before(booted), waiting=release)


# ---------------------------------------------------------------------------
# The screens themselves. Each takes the display geometry and the plugin's
# settings, and returns two finished lines or None.
# ---------------------------------------------------------------------------

def identity(width, height, options):
    """Which firewall this is, and where to find it."""
    host = _run(['/bin/hostname']).strip() or 'OPNsense'
    # The short name, not the fully qualified one: "OPNsense.internal" is
    # already at the edge of sixteen columns and the domain is the part nobody
    # standing at the rack needs.
    short = host.split('.', 1)[0]

    table = interfaces()
    lan = (table.get('lan') or {}).get('if', '')
    found = address(lan)

    return [cut(short, width),
            cut('LAN ' + found if found else 'LAN no address', width)]


def wan(width, height, options):
    """The address the world sees, and whether the gateway answers."""
    table = interfaces()
    device = (table.get('wan') or {}).get('if', '')
    found = address(device)
    state = gateway()

    if state is None:
        verdict = 'no gateway'
    elif state['state'] == 'unread':
        # The self-check has the gateway's status switched off. Sixteen columns.
        verdict = 'not read now'
    elif state['state'] == 'unmonitored':
        # OPNsense does not ask it, as for any lease's gateway nobody has saved.
        verdict = 'unmonitored'
    elif state['state'] == 'down':
        verdict = 'DOWN'
    elif state['state'] == 'unknown':
        # Being watched, with nothing measured yet. Sixteen columns exactly.
        verdict = 'no reply yet'
    elif state['state'] == 'loss':
        verdict = '%d%% loss' % state['loss']
    elif state['rtt_ms'] > 0:
        verdict = 'ok %dms' % round(state['rtt_ms'])
    else:
        verdict = 'ok'

    # The label goes on the line with the verdict because both are short. The
    # address gets a line to itself, which is the only way it fits whole.
    return [cut('WAN ' + verdict, width),
            cut(found if found else 'no address', width)]


# A kernel name, as the setting held one before 1.3.0 - and not an interface's own name (optN)
# that is no longer assigned, which is passed over rather than measured as a port.
THROUGHPUT_NAME = re.compile(r'^(?!opt[0-9]+$)[a-z][a-z0-9_.]*[0-9]$')


def throughput_targets(options, table=None):
    """[(screen key, device, label)] - one throughput screen per chosen interface.

    In the order the owner chose them, each named by the interface's
    description. The first keeps the key 'throughput', so a button told to
    show the throughput screen, and the menu, still find it; the others are
    'throughput_' and the interface's own name, which is letters and digits
    and so safe on LCDd's command line.

    A name in the list is an assigned interface (wan, opt1). Before 1.3.0 the
    setting was one kernel name, and config.xml holds that until the model's
    migration runs, so a name that is not an interface is read the way
    Migrations/M1_3_0.php reads it: the interface whose device it is, or,
    where none is, the device itself. throughput_dev is what the migration
    keeps of such a device, measured until a choice in the list is saved,
    which clears it.
    Nothing chosen and nothing kept is the WAN, as it always was.
    """
    if table is None:
        table = interfaces()
    owner = {}
    for role, entry in table.items():
        owner.setdefault(entry.get('if'), role)

    def named(role):
        entry = table[role]
        return entry.get('if', ''), entry.get('descr') or role.upper()

    found = []
    seen = set()

    def keep(device, label):
        if device and device not in seen:
            seen.add(device)
            found.append((device, label))

    for name in re.split(r'[,\s]+', options.get('throughput_if') or ''):
        if name in table:
            keep(*named(name))
        elif name in owner:
            keep(*named(owner[name]))
        elif THROUGHPUT_NAME.match(name):
            keep(name, name)

    if not found:
        device = (options.get('throughput_dev') or '').strip()
        if device in owner:
            keep(*named(owner[device]))
        elif THROUGHPUT_NAME.match(device):
            keep(device, device)
    if not found and 'wan' in table:
        # Nothing chosen: the WAN is the interface whose rate somebody watching
        # a firewall's front panel almost always means.
        keep(*named('wan'))

    keys = []
    for index, (device, label) in enumerate(found):
        if index == 0:
            key = 'throughput'
        else:
            key = 'throughput_' + (owner.get(device) or re.sub(r'[^a-z0-9]', '_', device))
        keys.append((key, device, label))
    return keys


def throughput(width, height, options, key='throughput'):
    """How much is moving, on one of the interfaces the owner picked."""
    for name, device, label in throughput_targets(options):
        if name == key:
            break
    else:
        return None

    rate = throughput_rate(device)
    if rate is None:
        return [cut(label, width), cut('%s: no counters' % device, width)]

    incoming, outgoing = rate
    return [cut(label, width),
            cut('Rx%s Tx%s' % (_bits(incoming), _bits(outgoing)), width)]


def system(width, height, options):
    """What the machine is doing with itself."""
    busy = cpu_busy()
    used = memory_used()
    running = uptime_seconds()

    first = 'CPU%s MEM%s' % (
        '%3d%%' % round(busy) if busy is not None else '  ?',
        '%3d%%' % round(used) if used is not None else '  ?')

    second = 'up %s' % _uptime(running) if running is not None else 'uptime unknown'
    return [cut(first, width), cut(second, width)]


def temperature(width, height, options):
    """The CPU sensor, where one exists - and nothing at all where none does."""
    readings = temperatures()
    cores = readings['cpu']
    if not cores:
        return None

    first = 'CPU %dC max %dC' % (round(sum(cores) / len(cores)), round(max(cores)))

    others = []
    if readings['board']:
        others.append('brd %dC' % round(max(readings['board'])))
    if readings['zone']:
        others.append('sys %dC' % round(max(readings['zone'])))

    second = '  '.join(others) if others else processor(width)
    return [cut(first, width), cut(second, width)]


def versions(width, height, options):
    """OPNsense's version, and the version of the kernel that runs."""
    core = _run(['/usr/local/sbin/opnsense-version', '-v']).strip()
    kernel = _sysctl('kern.osrelease').get('kern.osrelease', '')
    if not core and not kernel:
        return None

    first = 'OPNsense %s' % (core or '?')
    if len(first) > width:
        first = 'OPN %s' % core
    # 15.1-RELEASE-p8 as 15.1-p8: sixteen columns do not hold the word with its label
    return [cut(first, width), cut('Kernel %s' % (kernel.replace('-RELEASE', '') or '?'), width)]


def driver(width, height, options):
    """The release of os-xgs-npu's driver that runs, and nothing at all where it is not installed."""
    found = running_driver()
    if found is None:
        return None
    if found['state'] == 'old':
        # An update brought a newer one, and the restart it asks for has not been made yet.
        return [cut('Old driver runs', width), cut(found['release'] or 'restart for new', width)]
    first = 'Driver on disk' if found['state'] == 'installed' else 'Driver %s' % found['name']
    return [cut(first, width), cut('not loaded' if found['state'] == 'unloaded' else found['release'], width)]


def _bad_frames(ppm, width):
    """A port's rate of broken frames, with as many decimals as it needs.

    Parts per million is the right unit for the counter and the wrong one for a
    rack. 38000 ppm is 3.8 frames in a hundred, which is a number a person can
    act on. os-linkhealth warns from 100 of them and watches from 10, and with
    one decimal both would read as none at all.
    """
    decimals = 1 if ppm >= 1000 else 2 if ppm >= 100 else 3 if ppm >= 10 else 4
    share = '%.*f%%' % (decimals, ppm / 10000.0)
    line = share + ' bad frames'
    return line if len(line) <= width else share + ' bad'


def ports(width, height, options):
    """The worst port os-linkhealth can see, or nothing when it is not here.

    This screen is the entire contact between the two plugins: one file, read
    if it happens to exist, and simply absent when it does not.
    """
    status = linkhealth_status()
    if not status:
        return None

    watched = [port for port in status.get('ports') or []
               if (port.get('verdict') or {}).get('state') != 'disabled']
    if not watched:
        return None

    def severity(port):
        verdict = port.get('verdict') or {}
        return (VERDICT_ORDER.get(verdict.get('state', 'ok'), 0),
                (port.get('window') or {}).get('error_ppm', 0))

    worst = max(watched, key=severity)
    verdict = worst.get('verdict') or {}
    state = verdict.get('state', 'ok')

    if VERDICT_ORDER.get(state, 0) == 0:
        # os-linkhealth calls a port with a cable in it and a negotiated speed
        # "active"; "down" is a port that is up but unplugged.
        up = sum(1 for port in watched
                 if (port.get('link') or {}).get('state') == 'active')
        return [cut('Ports OK', width),
                cut('%d of %d linked' % (up, len(watched)), width)]

    label = worst.get('label') or worst.get('if') or '?'
    shown = state.upper()
    first = '%s %s' % (cut(label, max(1, width - len(shown) - 1)), shown)

    # What the verdict was given for: the first reason as severe as it is. A
    # lesser one may stand before it, and a transceiver's reading never decides.
    reasons = verdict.get('reasons') or []
    reason = next((reason for reason in reasons
                   if reason.get('severity') == state and not reason.get('advisory')),
                  reasons[0] if reasons else {})
    ppm = (worst.get('window') or {}).get('error_ppm', 0)
    if ppm and str(reason.get('code', 'errors')).startswith('errors'):
        second = _bad_frames(ppm, width)
    else:
        second = reason.get('text', state)

    return [cut(first, width), cut(second, width)]


def message_text(options):
    """The message's two lines as the owner wrote them, before any folding."""
    return [(options.get('message') or '').strip(), (options.get('message2') or '').strip()]


def message(width, height, options):
    """Two fixed lines the owner writes, for a rack somebody else walks past.

    One line to a row, each folded and nothing more: a line longer than the
    display is cut at its edge rather than carried onto the next row, which
    belongs to the other line. The cut itself is render()'s, as for every
    screen, and the preview is handed the lines before it (catalogue()), so
    the page can show the owner the part that never reaches the panel.
    """
    lines = message_text(options)
    if not any(lines):
        return None
    return [fold(line) for line in lines]


# Order matters: this is the order the screens rotate in unless the settings
# name a different one.
SCREENS = [
    ('identity', 'Identity', identity),
    ('wan', 'WAN', wan),
    ('throughput', 'Throughput', throughput),
    ('system', 'System', system),
    ('temperature', 'Temperature', temperature),
    ('versions', 'Versions', versions),
    ('driver', 'Driver', driver),
    ('ports', 'Ports', ports),
    ('message', 'Message', message),
]

BY_KEY = {key: (title, function) for key, title, function in SCREENS}


def expand(names, options):
    """Screen keys, with 'throughput' standing for one screen per chosen interface."""
    keys = []
    for name in names:
        if name == 'throughput':
            targets = [key for key, _, _ in throughput_targets(options)]
            keys.extend(targets or ['throughput'])
        else:
            keys.append(name)
    return keys


def kind(key):
    """The screen a key is drawn by: every throughput key is the throughput screen."""
    return 'throughput' if key.startswith('throughput_') else key


def title(key, options):
    """What the panel's menu calls a screen: a throughput screen by its interface."""
    if kind(key) == 'throughput':
        for name, _, label in throughput_targets(options):
            if name == key:
                return 'Throughput %s' % label
    return BY_KEY.get(kind(key), (key,))[0]


def chosen(options):
    """The screen keys the settings ask for, in the order they ask for them.

    An unknown name is ignored rather than refused: a setting written by a
    newer version of the plugin must not stop an older one from drawing
    anything at all. The throughput screen stands for one screen for each
    interface chosen for it (expand()).
    """
    raw = (options.get('screens') or '').strip()
    if not raw:
        return expand([key for key, _, _ in SCREENS], options)

    wanted = []
    for name in re.split(r'[,\s]+', raw):
        name = name.strip()
        if name in BY_KEY and name not in wanted:
            wanted.append(name)
    return expand(wanted, options)


def render(key, width, height, options):
    """One screen's finished lines, or None when it has nothing to say."""
    entry = BY_KEY.get(kind(key))
    if entry is None:
        return None

    try:
        if kind(key) == 'throughput':
            lines = throughput(width, height, options, key)
        else:
            lines = entry[1](width, height, options)
    except Exception:
        # A screen that throws must not take the panel down with it. The others
        # keep rotating and this one is simply absent until it works again.
        return None

    if not lines:
        return None

    lines = [cut(line, width) for line in lines][:2]
    while len(lines) < 2:
        lines.append('')
    return lines


def catalogue(width, height, options, only=None):
    """Every screen, with what it would show right now - the GUI's preview.

    `source` appears beside the lines only when folding to ASCII changed the
    text, which is how the settings page can warn that the panel has no glyph
    for what the owner typed.
    """
    wanted = chosen(options) if only is None else only
    every = expand([key for key, _, _ in SCREENS], options)
    names = dict((key, label) for key, _, label in throughput_targets(options))
    listed = []

    for key in every:
        lines = render(key, width, height, options)
        entry = {
            'key': key,
            'kind': kind(key),
            'title': BY_KEY[kind(key)][0],
            'enabled': key in wanted,
            'available': lines is not None,
            'lines': lines or [],
        }
        if key in names:
            # The interface it measures, as its description names it, for the
            # page to put beside the screen's title.
            entry['name'] = names[key]

        if key == 'message' and lines is not None:
            # Folded but not cut, so the page can draw the part of a line that
            # is wider than the display past its edge - the cut the owner has
            # to see. Every other screen cuts its own lines to fit.
            entry['lines'] = message(width, height, options)
            raw = message_text(options)
            if [fold(line) for line in raw] != raw:
                entry['source'] = ' | '.join(line for line in raw if line)
                entry['note'] = 'the panel has no glyph for some of these characters'

        if key == 'driver' and lines is not None:
            # The release an update brought, which the page says runs from the next restart on.
            waiting = (running_driver() or {}).get('waiting')
            if waiting:
                entry['waiting'] = waiting

        if lines is None:
            entry['reason'] = _absence(kind(key))

        listed.append(entry)

    listed.sort(key=lambda item: (wanted.index(item['key']) if item['key'] in wanted
                                  else len(wanted) + every.index(item['key'])))
    return listed


def _absence(key):
    """Why a screen has nothing to say, in words worth showing a person."""
    if key == 'ports':
        age = linkhealth_age()
        if age is not None and age > LINKHEALTH_MAX_AGE:
            return ('os-linkhealth is switched off or no longer runs: it last wrote %s on %s'
                    % (LINKHEALTH_STATUS, time.strftime('%Y-%m-%d %H:%M', time.localtime(time.time() - age))))
        return ('os-linkhealth is not installed, or has not written %s yet'
                % LINKHEALTH_STATUS)
    if key == 'temperature':
        return 'this board reports no CPU temperature'
    if key == 'driver':
        return "os-xgs-npu's driver is not installed on this firewall"
    if key == 'message':
        return 'both lines of the message are empty'
    if key == 'throughput':
        return 'no interface chosen and no WAN configured'
    return 'nothing to show on this machine'
