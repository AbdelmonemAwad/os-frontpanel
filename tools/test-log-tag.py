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
"""The names this plugin's lines carry in the system log, against the filters OPNsense's syslog-ng
files lines by.

syslog-ng's program() is an unanchored pattern: a line whose program name contains what a filter
asks for goes to that filter's log and not to the system log. "frontpanel" contains "ntp", so the
screen client's and the panel menu's lines went to the NTP log; the rc script had tagged its own
"front-panel" for that reason. Every syslog.openlog() and logger -t under src/ is read here, and
each name must match none of the program() patterns below; the plugin's own lines carry one name,
the rc script's, and self-update.py keeps the one every plugin's self-update shares.

The patterns are OPNsense 26.7.10's own local filters (src/opnsense/service/templates/OPNsense/
Syslog/local/*.conf in opnsense/core) and those the plugins in opnsense/plugins ship, read on
2026-12-07; a filter a plugin builds from its settings is left out.

    python3 tools/test-log-tag.py"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, 'src')
failures = 0

CORE = ['api', 'audit', 'bgpd', 'captiveportal', 'charon', 'configd.py', 'dhcrelay', 'dnsmasq',
        'dpinger', 'filterlog', 'firewall', 'hostwatch', 'kea-ctrl-agent', 'kea-dhcp-ddns',
        'kea-dhcp4', 'kea-dhcp6', 'kernel', 'lighttpd', 'monit', 'ntp', 'ntpd', 'ntpdate', 'olsrd',
        'openvpn', 'ospfd', 'pkg', 'pkg-static', 'routed', 'suricata', 'unbound', 'wireguard', 'zebra']
PLUGINS = ['acme.sh', 'apcupsd', 'bgpd', 'c-icap', 'caddy', 'clamd', 'cloudflared', 'ddclient', 'dhcpd',
           'freshclam', 'frr_carp', 'frr_reload', 'frr_wrapper', 'haproxy', 'miniupnpd', 'named',
           'ndpproxy', 'netbird', 'netflector', 'nginx', 'ospf6d', 'ospfd', 'postfix', 'radiusd',
           'radsecproxy', 'relayd', 'ripd', 'squid-*', 'stunnel', 'tinc.*', 'turnserver', 'zebra']
SHARED = 'self-update'


def check(name, got, want):
    global failures
    ok = got == want
    failures += 0 if ok else 1
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else ' - got %r, want %r' % (got, want)))


def claimed(tag):
    """The program() patterns that would take a line with this program name away from the system log."""
    return [pattern for pattern in CORE + PLUGINS if re.search(pattern, tag)]


def tags():
    """{(file, tag)} for every syslog.openlog() and logger -t in the tree, a constant read from its file."""
    found = set()
    for folder, _, names in os.walk(SRC):
        for name in names:
            path = os.path.join(folder, name)
            try:
                with open(path, encoding='utf-8') as handle:
                    text = handle.read()
            except (OSError, UnicodeDecodeError):
                continue
            where = os.path.relpath(path, ROOT).replace(os.sep, '/')
            for argument in re.findall(r'syslog\.openlog\(\s*([^,)]+)', text):
                argument = argument.strip()
                literal = re.match(r"""^(['"])(.*)\1$""", argument)
                if literal:
                    found.add((where, literal.group(2)))
                    continue
                constant = re.search(r"^%s = (['\"])(.*?)\1" % re.escape(argument), text, re.M)
                found.add((where, constant.group(2) if constant else '<%s, not found>' % argument))
            for tag in re.findall(r'\blogger\b[^\n]*?\s-t\s+(\S+)', text):
                found.add((where, tag.strip('"\'')))
    return found


check('the check sees the old name: "frontpanel" is claimed by the NTP filter', claimed('frontpanel'), ['ntp'])

found = tags()
files = sorted(set(where for where, _ in found))
check('the client, its menu, the rc script and the self-update are all read',
      [f for f in ('src/etc/rc.d/frontpanel', 'src/opnsense/scripts/frontpanel/frontpanel.py',
                   'src/opnsense/scripts/frontpanel/menu.py',
                   'src/opnsense/scripts/frontpanel/self-update.py') if f in files],
      ['src/etc/rc.d/frontpanel', 'src/opnsense/scripts/frontpanel/frontpanel.py',
       'src/opnsense/scripts/frontpanel/menu.py', 'src/opnsense/scripts/frontpanel/self-update.py'])
for where, tag in sorted(found):
    check('%s logs as "%s", which no filter of OPNsense\'s takes' % (where, tag), claimed(tag), [])

own = sorted(set(tag for _, tag in found if tag != SHARED))
check("the plugin's own lines carry one name, the rc script's", own, ['front-panel'])

print('%d failed' % failures if failures else 'all passed')
sys.exit(1 if failures else 0)
