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
# Remove the Front Panel plugin files. The settings stay in config.xml and the switch stays
# in /usr/local/etc/rc.conf.d/frontpanel, so a machine that had the panel running comes back
# with it running after a reinstall, set up the way it was left.

# Stopped first, while there is still an rc script to stop it with, and stopped properly: the
# client is given its few seconds to finish the line it is on and clear the display, so the
# appliance is not left standing in the rack showing the last frame of a plugin that is no
# longer installed. onestop rather than stop because the switch may already have been turned
# off, and a stop has to stop.
if [ -x /usr/local/etc/rc.d/frontpanel ]; then
    /usr/local/etc/rc.d/frontpanel onestop || true
fi

# selfcheck: begin - written by os-xgs-npu's tools/selfcheck/generate.py from selfcheck.json
# The self-check (selfcheck.py): a run still going stopped, and its hooks, its hourly look and its line in
# OPNsense's status removed by their own names. The bracket keeps the pattern from matching a shell that
# carries this text.
/bin/pkill -f '/usr/local/opnsense/scripts/[f]rontpanel/selfcheck' 2> /dev/null || true
rm -f /usr/local/etc/rc.syshook.d/start/50-frontpanel-selfcheck \
    /usr/local/etc/rc.syshook.d/update/50-frontpanel-selfcheck \
    /usr/local/etc/cron.d/frontpanel-selfcheck \
    /usr/local/opnsense/mvc/app/library/OPNsense/System/Status/FrontPanelSelfCheckStatus.php
# pkg keeps a file it finds in the place of one of its own as <name>.pkgsave, and cron and OPNsense's hooks run
# whatever lies in their folders: such a copy of a file of the plugin's is taken away.
rm -f /usr/local/etc/cron.d/frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/start/50-frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/update/50-frontpanel-selfcheck.pkgsave
# selfcheck: end
# its record too, so that a later install looks for itself and holds nothing off from before
rm -rf /var/db/os-frontpanel

# The plugin hook goes first, before anything it calls. OPNsense loads every file in
# plugins.inc.d and calls its hooks at boot, and frontpanel_services() builds the plugin's
# model: left behind without the classes below, it is a fatal error that stops rc.bootup before
# the network - which is what it did on an XGS 136 (issue 11).
# the cron entry of the daily self-update an install before 2026-10-20 had, so that it cannot
# reinstall half way through this
rm -f /usr/local/etc/cron.d/frontpanel-update
rm -rf /usr/local/share/os-frontpanel
rm -f /usr/local/etc/inc/plugins.inc.d/frontpanel.inc
rm -f /usr/local/etc/rc.d/frontpanel
# A version before 2026-10-22 merged its own Arabic from a boot hook and a pkg trigger.
rm -f /usr/local/share/pkg/triggers/os-frontpanel.ucl
rm -f /usr/local/etc/rc.syshook.d/start/63-frontpanel
rm -f /usr/local/etc/newsyslog.conf.d/frontpanel
rm -f /usr/local/opnsense/service/conf/actions.d/actions_frontpanel.conf
rm -rf /usr/local/opnsense/scripts/frontpanel
# the menu file place-menu.sh wrote, which no list of the package's files names
rm -f /usr/local/opnsense/mvc/app/models/OPNsense/FrontPanel/Menu/Menu.xml
rmdir /usr/local/opnsense/mvc/app/models/OPNsense/FrontPanel/Menu 2> /dev/null || true
rm -rf /usr/local/opnsense/mvc/app/models/OPNsense/FrontPanel
rm -rf /usr/local/opnsense/mvc/app/controllers/OPNsense/FrontPanel
rm -rf /usr/local/opnsense/mvc/app/views/OPNsense/FrontPanel

# The generated LCDd configuration is not a setting. It is written from config.xml every time
# the service starts, so nothing is lost by removing it - and left behind it would be a file
# naming a serial port that nothing on this machine opens any more.
rm -rf /usr/local/etc/frontpanel

# The pidfiles of a service that has just been stopped, in case it had to be killed and
# daemon(8) never got round to removing them itself.
rm -rf /var/run/frontpanel

# /var/log/frontpanel and /var/db/frontpanel are kept on purpose. Whether the panel ever lit,
# what the driver said about the serial port, and which keys ever reported are between those
# two, and that is precisely what somebody who is about to reinstall - or about to write a bug
# report - wants to read. Nothing writes either once the service is gone, so neither can grow.

service configd restart > /dev/null

# the menu and the ACL map are cached on disk for an hour each, so the menu would keep a dead
# entry until then. They live in the framework's own tempDir, which is /var/lib/php/tmp on
# 26.7 and not /tmp, so ask config.php where it is.
CONFIGPHP=/usr/local/opnsense/mvc/app/config/config.php
PHPTMP=$(php -r "echo (include '${CONFIGPHP}')->application->tempDir;" 2>/dev/null)
PHPTMP=${PHPTMP:-/var/lib/php/tmp}
rm -f "${PHPTMP}/opnsense_menu_cache.xml" "${PHPTMP}/opnsense_acl_cache.json"

configctl webgui restart > /dev/null 2>&1 || true

# the GUI strings merged into the gettext catalogs are left where they are: they are only
# ever read by msgid, and the next core update replaces those catalogs anyway
echo "Front Panel removed; settings in config.xml and the log in /var/log/frontpanel kept"
