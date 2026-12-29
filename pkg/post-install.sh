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
# Run by pkg(8) after the files of os-frontpanel are in place, on install and on upgrade
# alike. tools/make-package.sh inlines it into the package manifest.
#
# Two things this script deliberately does not do, and they are the same two that
# install/install.sh refuses:
#
#   It does not start the service on a machine that was never asked. A plugin that begins
#   writing to a serial port the moment it is installed is a plugin that can take somebody
#   else's console away, on a machine whose panel it has never seen. The panel stays dark
#   until somebody turns it on from the page. Where this machine's settings say it is on -
#   they are kept when the plugin is removed - somebody did: a new install starts it then,
#   as the next boot would.
#
#   It does not write an LCDd configuration. That file is generated from the settings, by
#   the service, at the moment it starts - the only arrangement in which what is on disk
#   and what is on the panel cannot disagree.
#
# install/install.sh also checks for /usr/local/sbin/LCDd and refuses without it. That
# check is not here because it cannot fail here: PLUGIN_DEPENDS names lcdproc, the
# manifest carries it as a dependency, and pkg will not put this package on a machine
# without it. The hand installation needed the check precisely because it had no manifest.
#
# Not here either: the chmod lines (pkg set every mode from the plist and recorded it, and
# setting them again would make pkg check -s report this package as altered), the php -l /
# XML / JSON / py_compile checks (they belong to the source tree, and the checks workflow
# runs them on every change - by the time this runs the files are installed and a failure
# can undo nothing), and the two rm lines for the menu and ACL caches (rc.configure_plugins
# POST_INSTALL below calls system_cache_flush(), which drops those two and also the model
# caches and the compiled Volt templates).

# configd reads actions_frontpanel.conf once, at start.
if [ -f /usr/local/etc/rc.d/configd ]; then
	/usr/local/etc/rc.d/configd restart
fi

# Where the generated LCDd configuration will land. Made now, empty, so that the first
# start has somewhere to write and does not have to decide what mode the directory should
# have while it is already half way through starting a daemon.
install -d -o root -g wheel -m 0750 /usr/local/etc/frontpanel

# LCDd and the screen client write here. 0750 because the LCDd log carries the driver's
# own report of what it found on the serial port, which is diagnostic detail about the
# hardware and not something every account on the machine needs.
install -d -o root -g wheel -m 0750 /var/log/frontpanel

# The screen client's own record of which keys have reached it - the half of the key
# report that outlives a restart. install -d repairs the mode on an upgrade rather than
# leaving whatever an earlier version chose.
install -d -o root -g wheel -m 0750 /var/db/frontpanel

# The switch /etc/rc consults at boot. Written once, off, and never written again: whether
# this machine brings the panel up by itself is a decision somebody made, and an update
# must not undo it. rc.subr's own enable and disable edit this same file in place
# afterwards, which is what configctl frontpanel enable does.
RCCONF=/usr/local/etc/rc.conf.d/frontpanel
if [ ! -f "${RCCONF}" ]; then
	install -d -o root -g wheel -m 0755 /usr/local/etc/rc.conf.d
	{
		echo '# Whether this machine brings the front panel up at boot.'
		echo '# Written once by the package; changed with: configctl frontpanel enable'
		echo 'frontpanel_enable="NO"'
	} > "${RCCONF}"
	chmod 644 "${RCCONF}"
fi

if [ -f /usr/local/opnsense/mvc/script/run_migrations.php ]; then
	/usr/local/opnsense/mvc/script/run_migrations.php OPNsense/FrontPanel
fi

# Put the plugin in config.xml's system/firmware/plugins list, which is where OPNsense
# keeps the plugins it considers managed; without it System > Firmware > Plugins shows
# this as an installed package that nothing configured. register.php reads the version
# marker the package ships at /usr/local/opnsense/version/frontpanel and refuses anything
# whose name does not start with os-. It is idempotent.
if [ -x /usr/local/opnsense/scripts/firmware/register.php ]; then
	/usr/local/opnsense/scripts/firmware/register.php install os-frontpanel > /dev/null 2>&1 || true
fi

# Where the page goes in the menu: XGS when os-xgs-npu is installed, System when it is not.
# OPNsense's menu file takes no condition, so it is not one of the package's files: place-menu.sh
# writes it, before the reload below drops the menu cache.
MENUPLACE=
if [ -x /usr/local/opnsense/scripts/frontpanel/place-menu.sh ]; then
	MENUPLACE=$(/usr/local/opnsense/scripts/frontpanel/place-menu.sh) ||
	    echo "the menu entry could not be written: run /usr/local/opnsense/scripts/frontpanel/place-menu.sh"
fi

if [ -f /usr/local/etc/rc.configure_plugins ]; then
	echo "Reloading plugin configuration"
	/usr/local/etc/rc.configure_plugins POST_INSTALL
fi

# The page's Arabic is in opnsense-arabic's catalogue since 2026-10-22: nothing is merged
# from here, and the merge's record from an earlier version goes.
rm -f /var/db/frontpanel/i18n-owned.json

if [ "${MENUPLACE}" = xgs ]; then
	echo "Front Panel installed: the page is at XGS > Front Panel"
else
	echo "Front Panel installed: the page is at System > Front Panel"
fi

# An upgrade leaves the running service running the code it started with - python has
# already read the old files into memory - and this script will not restart it uninvited,
# because a restart blanks the panel for a second or two and the owner may well be
# standing in front of it. Say so and let them choose the moment.
if [ -x /usr/local/etc/rc.d/frontpanel ] && /usr/local/etc/rc.d/frontpanel status > /dev/null 2>&1; then
	echo "the panel is still running the code that was installed before this one: until it is restarted it"
	echo "may go on showing a status the self-check has switched off. Restart it from the page, or with:"
	echo "  configctl frontpanel restart"
elif /usr/local/opnsense/scripts/frontpanel/frontpanel.py enabled 2> /dev/null | grep -q '"enabled": true'; then
	# Switched on in this machine's settings. In an upgrade - PKG_UPGRADE is set then and at no
	# other time - a panel that stands stopped was stopped by somebody, or ended by itself.
	# Started through configd and not from here, so that the daemons hold nothing of pkg's.
	if [ -n "${PKG_UPGRADE}" ]; then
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

# selfcheck: begin - written by os-xgs-npu's tools/selfcheck/generate.py from selfcheck.json
# pkg keeps a file it finds in the place of one of its own as <name>.pkgsave, and cron and OPNsense's hooks run
# whatever lies in their folders: such a copy of a file of the plugin's is taken away.
rm -f /usr/local/etc/cron.d/frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/start/50-frontpanel-selfcheck.pkgsave \
    /usr/local/etc/rc.syshook.d/update/50-frontpanel-selfcheck.pkgsave
# The self-check (selfcheck.py), as after every install or update of the plugin. pkg is still in its
# transaction here, so it is started detached and waits (--wait) until pkg and OPNsense's firmware run have
# ended. install/install.sh runs the same.
if [ -x /usr/local/opnsense/scripts/frontpanel/selfcheck.py ]; then
	/usr/sbin/daemon -f /usr/local/opnsense/scripts/frontpanel/selfcheck.py --after install --wait > /dev/null 2>&1 || true
fi
# selfcheck: end
