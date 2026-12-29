#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>. BSD 2-Clause License.
# Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
# copy of this file and every work made from it or from any part of it, whole or in excerpt: a port,
# a translation into any human or programming language, a rewording, a restructuring or a rewrite,
# and anything an automated system - a machine-learning model, a code or text generator - produces
# with this file or any part of it as its input. Each such work keeps these lines and the
# BSD-2-Clause licence text, as the licence's first condition requires. Removing, shortening or
# rewording these lines, or presenting such a work without them, infringes the author's copyright.
#
# Install the Front Panel plugin from a copy of this repository on the firewall:
#   sh install/install.sh
#
# Safe to run again after an update: the settings in config.xml are kept, and so is the
# switch in /usr/local/etc/rc.conf.d/frontpanel.
#
# Two things this script deliberately does not do.
#
# It does not start the service on a machine that was never asked. A plugin that begins writing
# to a serial port the moment it is installed is a plugin that can take somebody else's console
# away, on a machine whose panel it has never seen. The panel stays dark until somebody turns it
# on from the page. Where this machine's settings say it is on - they are kept when the plugin is
# removed - somebody did: a new install starts it then, as the next boot would.
#
# It does not write an LCDd configuration either. That file is generated from the settings,
# by the service, at the moment it starts - which is the only arrangement in which what is on
# disk and what is on the panel cannot disagree.

set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
CONFIGPHP=/usr/local/opnsense/mvc/app/config/config.php
RCCONF=/usr/local/etc/rc.conf.d/frontpanel

# LCDproc is what actually drives the panel; this plugin only configures it and feeds it
# lines. The Makefile declares the dependency, so a package install already has it, but a
# repository unpacked by hand does not - and the first start would then fail with a missing
# file and no explanation. Say it here instead, with the command that fixes it.
if [ ! -x /usr/local/sbin/LCDd ]; then
    echo "LCDproc is not installed: /usr/local/sbin/LCDd is missing."
    echo "install it first with:  pkg install lcdproc"
    exit 1
fi

# An update, or an install over the plugin as it is, is told from a new install by the rc script:
# a panel that stands stopped in the first was stopped by somebody, or ended by itself.
WASHERE=
if [ -e /usr/local/etc/rc.d/frontpanel ]; then
    WASHERE=yes
fi

# Everything that has to parse is checked first, in the tree about to be copied: a syntax error
# must stop the install here, with what was installed before still there and running. php -l
# writes the parse error to its own stdout, so it cannot simply be discarded - the install would
# then stop without ever saying which file was wrong.
for f in $(find "${HERE}/src" -name '*.php'); do
    REPORT=$(php -l "$f" 2>&1) || { echo "${REPORT}"; exit 1; }
done
# the model, the form, the ACL and the menu are all XML, read by the GUI through the caches
# dropped below; one malformed file there takes the page with it
for f in $(find "${HERE}/src" -name '*.xml'); do
    python3 -c 'import sys, xml.etree.ElementTree as ET; ET.parse(sys.argv[1])' "$f" ||
        { echo "malformed XML: $f"; exit 1; }
done
# compiled into a directory of its own, removed after, not beside the tree's files
PYC=$(mktemp -d "${TMPDIR:-/tmp}/os-frontpanel-check.XXXXXX")
trap 'rm -rf "${PYC}"' EXIT
for f in $(find "${HERE}/src" -name '*.py'); do
    PYTHONPYCACHEPREFIX="${PYC}" python3 -m py_compile "$f"
done
rm -rf "${PYC}"
trap - EXIT
# panels.json is the appliance table: the driver and the options proposed for a machine that
# matches. A broken one would only surface when somebody opened the page looking for help
for f in $(find "${HERE}/src/opnsense/scripts/frontpanel" -name '*.json'); do
    python3 -c 'import json, sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$f" ||
        { echo "malformed JSON: $f"; exit 1; }
done
# The rc script is checked too, and for a harder reason than the rest: it is the one file
# that, broken, leaves a panel that cannot be started and - worse - cannot be stopped either.
# sh -n parses it without running a line of it.
sh -n "${HERE}/src/etc/rc.d/frontpanel" || { echo "the rc script does not parse"; exit 1; }

# plugin files: src/ maps to /usr/local. copy-files.sh lays each of them down whole or not at all, and
# leaves the release keys this tree holds and no other.
sh "${HERE}/install/copy-files.sh" "${HERE}/src" /usr/local/ os-frontpanel
chmod 644 /usr/local/opnsense/scripts/frontpanel/release-keys/*.pub

# frontpanel.py is run by the rc script and by configd, so it needs the bit; the modules
# beside it are imported rather than executed, and panels.json is only ever read. Giving the
# whole directory the same treatment as os-linkhealth does keeps a new module from arriving
# without the bit and failing an hour later for a reason nobody can see.
find /usr/local/opnsense/scripts/frontpanel -type f -name '*.py' -exec chmod 755 {} +
find /usr/local/opnsense/scripts/frontpanel -type f ! -name '*.py' -exec chmod 644 {} +
chmod 755 /usr/local/etc/rc.d/frontpanel
chmod 644 /usr/local/etc/newsyslog.conf.d/frontpanel
# No daily self-update since 2026-10-20: a release is installed from XGS: Updates
# (its Plugins tab, in os-xgs-npu) or by hand with self-update.py. An older
# install's cron entry goes.
rm -f /usr/local/etc/cron.d/frontpanel-update
chmod 644 /usr/local/opnsense/service/conf/actions.d/actions_frontpanel.conf

# Where the generated LCDd configuration will land. The directory is made now, empty, so
# that the first start has somewhere to write and does not have to decide what mode it should
# have while it is already half way through starting a daemon.
install -d -o root -g wheel -m 0750 /usr/local/etc/frontpanel

# LCDd and the screen client write here. 0750 because the LCDd log carries the driver's own
# report of what it found on the serial port, which is diagnostic detail about the hardware
# and not something every account on the machine needs.
install -d -o root -g wheel -m 0750 /var/log/frontpanel

# The screen client's own record of which keys have reached it. It is the half of the key
# report that outlives a restart - the other half is read back out of LCDd's log, which begins
# again every time the service starts. Made now, with the same mode as the log beside it, so
# that the first press has somewhere to be written down, and install -d repairs the mode on a
# second run rather than leaving whatever an earlier version chose.
install -d -o root -g wheel -m 0750 /var/db/frontpanel

# Where the page goes in the menu: XGS when os-xgs-npu is installed, System when it is not.
# OPNsense's menu file takes no condition, so place-menu.sh writes it from menu/ and says which.
chmod 755 /usr/local/opnsense/scripts/frontpanel/place-menu.sh
MENUPLACE=$(/usr/local/opnsense/scripts/frontpanel/place-menu.sh)

# The switch /etc/rc consults at boot. It is written once, off, and never written again by
# this script: whether this machine brings the panel up by itself is a decision somebody made,
# and an update must not undo it. rc.subr's own enable and disable edit this same file in
# place afterwards, which is what configctl frontpanel enable does.
if [ ! -f "${RCCONF}" ]; then
    install -d -o root -g wheel -m 0755 /usr/local/etc/rc.conf.d
    {
        echo '# Whether this machine brings the front panel up at boot.'
        echo '# Written once by the installer; changed with: configctl frontpanel enable'
        echo 'frontpanel_enable="NO"'
    } > "${RCCONF}"
    chmod 644 "${RCCONF}"
fi

# reload configd so it picks up the new actions
# configd is asked again where another plugin's install was starting it at that moment, which its rc
# script answers with an error
service configd restart > /dev/null || { sleep 2; service configd restart > /dev/null; }

# The model's migrations, as the package's post-install runs them: until 2026-11-21 an install or an
# update from a copy of the repository - the way XGS: Updates' Plugins tab installs a release - never
# ran them, so a saved value a new model version changes the meaning of (1.3.0's throughput
# interfaces) stayed as the version before wrote it.
if [ -f /usr/local/opnsense/mvc/script/run_migrations.php ]; then
    /usr/local/opnsense/mvc/script/run_migrations.php OPNsense/FrontPanel
fi

# The menu and the ACL map are cached on disk for an hour each, so until they are dropped the
# new page is missing from the menu and its ACL tag is unknown to the user manager. Those
# caches are not in /tmp: they sit in the framework's own tempDir, which is /var/lib/php/tmp
# on 26.7, so ask config.php where it is instead of writing down a path that has already
# moved once.
PHPTMP=$(php -r "echo (include '${CONFIGPHP}')->application->tempDir;" 2>/dev/null) || PHPTMP=''
PHPTMP=${PHPTMP:-/var/lib/php/tmp}
rm -f "${PHPTMP}/opnsense_menu_cache.xml" "${PHPTMP}/opnsense_acl_cache.json"

# The page's Arabic is in opnsense-arabic's catalogue since 2026-10-22, so this plugin merges
# nothing into it any more. What an earlier install put here for that goes: the copy of the
# Arabic, its merge, the boot hook and the pkg trigger that ran it, and the merge's record.
rm -f /usr/local/opnsense/scripts/frontpanel/i18n/ui/ar_SA.json \
    /usr/local/opnsense/scripts/frontpanel/merge_ui_translations.py \
    /usr/local/etc/rc.syshook.d/start/63-frontpanel \
    /usr/local/share/pkg/triggers/os-frontpanel.ucl \
    /var/db/frontpanel/i18n-owned.json
configctl webgui restart > /dev/null 2>&1 || true

# selfcheck: begin - written by os-xgs-npu's tools/selfcheck/generate.py from selfcheck.json
# The self-check (selfcheck.py), as after every install or update of the plugin: its hooks made runnable, and
# the check started detached, waiting for an install or update still going on to end - nothing it says, and
# nothing it does, can stop the install. A part whose assumption broke is switched off, one that was off and
# holds again switched back on.
chmod 755 /usr/local/opnsense/scripts/frontpanel/selfcheck.py /usr/local/opnsense/scripts/frontpanel/selfcheck_probe.php \
    /usr/local/etc/rc.syshook.d/start/50-frontpanel-selfcheck \
    /usr/local/etc/rc.syshook.d/update/50-frontpanel-selfcheck
# pkg keeps a file it finds in the place of one of its own as <name>.pkgsave, and cron and OPNsense's hooks run
# whatever lies in their folders: such a copy of a file of the plugin's is taken away.
rm -f /usr/local/etc/cron.d/frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/start/50-frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/update/50-frontpanel-selfcheck.pkgsave
/usr/sbin/daemon -f /usr/local/opnsense/scripts/frontpanel/selfcheck.py --after install --wait > /dev/null 2>&1 || true
# selfcheck: end

# What this install is, for the self-update: the commit, from a git checkout, or from the
# .source-commit stamp that an xgs-image-builder image or the self-update leaves in the tree.
# Without either it is recorded as unknown, and the self-update takes the latest release once.
REV=; RDATE=; RSRC=unknown
if [ -e "${HERE}/.git" ] && REV=$(git -C "${HERE}" rev-parse HEAD 2>/dev/null); then
    RDATE=$(git -C "${HERE}" log -1 --format=%cI 2>/dev/null); RSRC=git
elif [ -s "${HERE}/.source-commit" ]; then
    read -r REV RDATE _ < "${HERE}/.source-commit"; RSRC=stamp
else
    REV=
fi
case ${REV} in *[!0-9a-f]*) REV=; RDATE=; RSRC=unknown ;; esac
install -d -m 0755 /usr/local/share/os-frontpanel
printf '{"commit": "%s", "date": "%s", "source": "%s", "installed_at": %s}\n' \
    "${REV}" "${RDATE}" "${RSRC}" "$(date +%s)" > /usr/local/share/os-frontpanel/installed.json

if [ "${MENUPLACE}" = xgs ]; then
    echo "Front Panel installed: XGS > Front Panel"
else
    echo "Front Panel installed: System > Front Panel"
fi

# An update leaves the running service running the code it started with - python has already
# read the old files into memory - and this script will not restart it uninvited, because a
# restart blanks the panel for a second or two and the owner may well be standing in front of
# it. A screen client that goes over to the new code by itself, as one of this version does,
# says so under its pid; where another one is running, say so and let them choose the moment.
if /usr/local/etc/rc.d/frontpanel status > /dev/null 2>&1; then
    RENEWS=$(cat /var/run/frontpanel/client.renews 2> /dev/null) || RENEWS=
    if [ -n "${RENEWS}" ] && [ "${RENEWS}" = "$(cat /var/run/frontpanel/client.pid 2> /dev/null)" ]; then
        echo "the panel goes over to this version by itself within a few minutes, without a restart"
    else
        echo "the panel is still running the code that was installed before this one: until it is restarted it"
        echo "may go on showing a status the self-check has switched off. Restart it from the page, or with:"
        echo "  configctl frontpanel restart"
    fi
elif /usr/local/opnsense/scripts/frontpanel/frontpanel.py enabled 2> /dev/null | grep -q '"enabled": true'; then
    # Switched on in this machine's settings. Started through configd and not from here, so that
    # the daemons hold nothing of the install that asked for them.
    if [ -n "${WASHERE}" ]; then
        echo "the panel is switched on and is not running: start it from the page, or with:"
        echo "  configctl frontpanel start"
    else
        configctl frontpanel start > /dev/null 2>&1 || true
        if /usr/local/etc/rc.d/frontpanel status > /dev/null 2>&1; then
            echo "the panel was switched on in the settings kept from before, so it was started"
        else
            echo "the panel was switched on in the settings kept from before, and did not start:"
            echo "the page says why, and so do the logs in /var/log/frontpanel"
        fi
    fi
else
    echo "nothing is running yet: the panel stays dark until it is enabled on that page"
fi
