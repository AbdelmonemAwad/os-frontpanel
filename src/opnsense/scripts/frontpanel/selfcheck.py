#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 Abdelmonem Awad <eg2@live.com>
# Origin: os-frontpanel (https://github.com/AbdelmonemAwad/os-frontpanel). These lines bind every
# copy of this file and every work made from it or from any part of it, whole or in excerpt: a port, a
# translation into any human or programming language, a rewording, a restructuring or a rewrite, and
# anything an automated system - a machine-learning model, a code or text generator - produces with
# this file or any part of it as its input. Each such work keeps these lines and the BSD-2-Clause
# licence text, as the licence's first condition requires. Removing, shortening or rewording these
# lines, or presenting such a work without them, infringes the author's copyright.
"""Front Panel's self-check: what is its own. The common part - when it runs, the contract read on this
firewall, the safe mode, the record - is selfcheck_core.py, written here by os-xgs-npu's
tools/selfcheck/generate.py from selfcheck.json (os-xgs-npu's docs/selfcheck.md).

    selfcheck.py [--after boot|update|install|recheck] [--wait] [--status]

THE PART. "gateway": the gateway's status on the Internet screen and in the menu - "ok 14ms", "3% loss",
"DOWN" - read by screens.py from the status socket of each dpinger OPNsense's gateway monitoring starts. Its
answer is a line of four fields, the gateway's name, the round trip and its deviation in microseconds and the
loss as a whole percentage, which OPNsense itself reads the same way. A dpinger or an OPNsense that
answered in another order or another unit would put a wrong verdict on the one screen somebody walks across a
room to read - "ok" for a gateway that is losing everything, or DOWN for one that is fine. Off, both say the
gateway is not read now (screens.py's gateway() reads safemode.off('gateway')); the other screens, the keys
and the menu go on.

ITS CHECKS, beside the common ones (opnsense, own-files, services, model):
  gateway-read  each dpinger OPNsense's monitoring started, known by the name its socket is named for in its
                answer, gives four fields or more: that name, then three whole numbers, the last a percentage
                from 0 to 100. One of another name or of none is somebody's own beside them, and passed over;
                where no socket answers with its own name, one in another form altogether fails. A firewall
                with no monitored gateway has nothing to judge, and passes
  service       where the front panel is turned on, its screen client running and, but for a panel driven
                directly, LCDd - the pid files the services hook reads: a warning. Which panel that is says the
                record a start leaves and, for a client started before there was one, the appliance table
  actions       configd finding the plugin's own actions the page and the services hook run: a warning

The power entries' "system reboot" and "system halt" are in contract.json, read as every contract entry is.

Never fails its caller: prints one JSON object and exits 0 (selfcheck_core.main()).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import selfcheck_core as core                                            # noqa: E402

PREFIX, SUFFIX = 'dpinger_', '.sock'
# what the page's API (Api/ServiceController.php, Api/SettingsController.php) and the services hook
# (plugins.inc.d/frontpanel.inc) run through configd
ACTIONS = ('frontpanel start', 'frontpanel stop', 'frontpanel restart', 'frontpanel reload', 'frontpanel status',
           'frontpanel enable', 'frontpanel disable', 'frontpanel preview', 'frontpanel diagnostics',
           'frontpanel test', 'frontpanel buttons', 'frontpanel learnkeys', 'frontpanel presses', 'frontpanel align')


def screens():
    import screens as module                                             # noqa: E402
    return module


def judge(path, raw):
    """(whether it is one OPNsense's monitoring started, '' where its answer is what screens.gateway() reads or
    passes over, else why not) of a dpinger's answer. OPNsense gives each the gateway's name (-i), and names its
    socket for it; an owner's own may have another name in its answer, or none: three numbers alone."""
    base = os.path.basename(path)
    fields = raw.split()
    if fields[:1] == [base[len(PREFIX):-len(SUFFIX)]]:
        return True, unlike(base, raw, fields)
    alone = len(fields) == 3 and all(field.isdigit() for field in fields)
    return False, '' if alone else unlike(base, raw, fields)


def unlike(base, raw, fields):
    """Why an answer is not a name and the three numbers screens.gateway() takes, '' where it is."""
    if len(fields) < 4:
        return '%s answered %r, not a name and three numbers' % (base, raw[:60])
    if not all(field.isdigit() for field in fields[1:4]):
        return '%s answered %r: its round trip, deviation and loss are not whole numbers' % (base, raw[:60])
    if int(fields[3]) > 100:
        return '%s answered a loss of %s, not a percentage' % (base, fields[3])
    return ''


@core.check('gateway-read', 'gateway')
def gateway_read():
    judged = [judge(path, raw) for path, raw in screens().dpinger_answers()]
    started = [why for own, why in judged if own]
    return '; '.join(why for why in (started or [why for _own, why in judged]) if why)


def settings():
    """The plugin's settings as config.py reads them, of a configuration read whole."""
    import config                                                        # noqa: E402
    return config.settings(core.config(config.CONFIG_XML))


@core.check('service', None)
def service():
    import config                                                        # noqa: E402
    import frontpanel                                                    # noqa: E402
    chosen = settings()
    if not chosen.get('enabled'):
        return ''
    missing = []
    client = frontpanel.running(frontpanel.CLIENT_PID)
    if not client:
        missing.append('the screen client (%s)' % frontpanel.CLIENT_PID)
    # as the rc script's status judges it: a client up with no LCDd and no record, on a panel the plugin draws
    # itself, was started by a version that wrote none, and draws that panel
    if not (os.path.exists(frontpanel.DIRECT_MARK) or frontpanel.running(frontpanel.LCDD_PID)
            or (client and config.draws_direct(chosen, frontpanel.appliance_entry()))):
        missing.append('LCDd (%s)' % frontpanel.LCDD_PID)
    return 'the front panel is turned on and not running: %s' % ', '.join(missing) if missing else ''


@core.check('actions', None)
def actions():
    tree = core.actions()
    missing = [command for command in ACTIONS if not core.action(tree, command)]
    return 'configd does not find: %s' % core.named(missing) if missing else ''


def in_use():
    return {'gateway': bool(settings().get('enabled'))}


if __name__ == '__main__':
    sys.exit(core.main(sys.argv[1:], sys.modules[__name__]))
