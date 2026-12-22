<?php

/*
 * SPDX-License-Identifier: BSD-2-Clause
 * Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>
 * Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
 * copy of this file and every work made from it or from any part of it, whole or in excerpt: a
 * port, a translation into any human or programming language, a rewording, a restructuring or a
 * rewrite, and anything an automated system - a machine-learning model, a code or text generator -
 * produces with this file or any part of it as its input. Each such work keeps these lines and the
 * BSD-2-Clause licence text, as the licence's first condition requires. Removing, shortening or
 * rewording these lines, or presenting such a work without them, infringes the author's copyright.
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * 1. Redistributions of source code must retain the above copyright notice,
 *    this list of conditions and the following disclaimer.
 *
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS "AS IS" AND ANY
 * EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
 * WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE FOR ANY
 * DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
 * (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
 * LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
 * ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
 * THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

/*
 * How the front panel comes up at boot, and why this file exists.
 *
 * The daemon is started by an rc.d script, and the first version of this plugin left its switch
 * in /usr/local/etc/rc.conf.d/frontpanel for /etc/rc to read. Measured on two appliances: nothing
 * reads it. OPNsense starts a plugin's daemons from rc.bootup through plugins_configure('bootup'),
 * which calls the 'bootup' tasks a plugin returns from its _configure() - and a plugin without one
 * is a plugin whose panel is dark after every reboot until somebody opens the page and presses
 * Start. So the start is here, where OPNsense looks for it, guarded by the one setting that
 * decides it; the rc.conf.d switch stays for whoever runs the script by hand.
 */

function frontpanel_enabled()
{
    $model = new \OPNsense\FrontPanel\FrontPanel();
    return (string)$model->general->enabled == '1';
}

/*
 * The pidfile Services and the dashboard judge the panel by: the process that holds the panel's
 * serial port. Where LCDd runs, that is LCDd, as before. On a panel the plugin draws itself - an
 * entry of the appliance table marked direct, the XGS 3300's board - no LCDd is started at all, and
 * the screen client is the whole service; its pidfile is the one the rc script's own status reads
 * there (os-frontpanel issue 63: LCDd's alone showed that panel stopped while it was drawn).
 *
 * Told apart by the files in the run directory rather than by asking frontpanel.py who draws the
 * panel: OPNsense builds this list each time a page or the dashboard asks, and a Python start for
 * every look would cost more than the answer. One case reads differently from the rc script: a
 * client left talking to nobody after LCDd died on its own shows running here, while the plugin's
 * page, which asks the rc script, says that LCDd is gone; the next start takes that client away.
 */
function frontpanel_service_pidfile($rundir = '/var/run/frontpanel')
{
    $lcdd = $rundir . '/LCDd.pid';

    return file_exists($lcdd) ? $lcdd : $rundir . '/client.pid';
}

function frontpanel_services()
{
    $services = [];

    if (!frontpanel_enabled()) {
        return $services;
    }

    $services[] = [
        'description' => gettext('Front panel (LCDd and the screen client)'),
        'configd' => [
            'restart' => ['frontpanel restart'],
            'start' => ['frontpanel start'],
            'stop' => ['frontpanel stop'],
        ],
        'name' => 'frontpanel',
        'pidfile' => frontpanel_service_pidfile(),
    ];

    return $services;
}

function frontpanel_configure()
{
    return [
        'bootup' => ['frontpanel_configure_do'],
    ];
}

function frontpanel_configure_do($verbose = false)
{
    if (!frontpanel_enabled()) {
        return;
    }

    if ($verbose) {
        echo 'Starting the front panel...';
        flush();
    }

    configd_run('frontpanel start');

    if ($verbose) {
        echo "done.\n";
    }
}
