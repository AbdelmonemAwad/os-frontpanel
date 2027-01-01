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
"""What the settings page says when a call to the firewall fails.

OPNsense's ajaxGet() hands a page an empty object, and ajaxCall() the request itself, when a call failed; the
plugin's own controller answers with a status of "failed" where its script gave nothing. None of them is an
answer: the page says that none came, and does not read it as no screens, no serial port, keys not polled or a
panel without keys. What it had from the last answer stays - the ports offered, the text to be lined up, the
keys drawn and the rows behind them, so that the next click changes a key's row and does not add a second.

The page's script (index.volt) is run whole, in node, on a stand-in for jQuery that keeps what is put on the
page, with the firewall's answers handed to it one by one. Without node it says so and is skipped.

    python3 tools/test-page.py"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'src', 'opnsense', 'mvc', 'app', 'views', 'OPNsense', 'FrontPanel', 'index.volt')

HARNESS = r'''
'use strict';
const page = require('fs').readFileSync(process.argv[1], 'utf8');
/* what Volt makes of the script: each string translated - here left as it is - and escaped */
const code = page.split('<script>')[1].split('</script>')[0]
    .replace(/\{\{ lang\._\('((?:[^'\\]|\\.)*)'\) \}\}/g, function (all, text) {
        return text.replace(/\\(.)/g, '$1').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
    })
    .replace(/\{\{ formGridButton\['table_id'\] \}\}/g, 'grid');
if (code.indexOf('{{') >= 0) {
    console.log('FAIL something of Volt is left in the script: ' + code.substr(code.indexOf('{{'), 80));
    process.exit(1);
}

let failures = 0;
function check(name, got, want) {
    const ok = JSON.stringify(got) === JSON.stringify(want);
    failures += ok ? 0 : 1;
    console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : ' - got ' + JSON.stringify(got) + ', want ' + JSON.stringify(want)));
}

function decoded(text) {
    return String(text).replace(/&#0?39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
        .replace(/&amp;/g, '&');
}

/* An element, or the ones a selector stands for: what was put in it, whether it is shown, its handlers. */
const known = {};
function element() {
    const own = {'kids': [], 'words': '', 'shown': true, 'attr': {}, 'data': {}, 'handlers': [], 'value': ''};
    const does = {
        'empty': function () { own.kids = []; own.words = ''; },
        'append': function () { own.kids.push.apply(own.kids, Array.from(arguments).filter(Boolean)); },
        'text': function (value) {
            if (value === undefined) {
                return read(self);
            }
            own.kids = [];
            own.words = String(value);
        },
        'html': function (value) {
            if (value === undefined) {
                return read(self);
            }
            own.kids = [];
            own.words = decoded(value);
        },
        'val': function (value) {
            if (value === undefined) {
                return own.value;
            }
            own.value = value;
        },
        'attr': function (name, value) {
            if (value === undefined) {
                return own.attr[name];
            }
            own.attr[name] = value;
        },
        'data': function (name, value) {
            if (value === undefined) {
                return own.data[name];
            }
            own.data[name] = value;
        },
        'toggle': function (shown) { own.shown = shown === undefined ? !own.shown : !!shown; },
        'show': function () { own.shown = true; },
        'hide': function () { own.shown = false; },
        'is': function () { return false; },
        'hasClass': function () { return false; },
        'filter': function () { return Object.assign(element(), {'length': 0}); },
        'find': function () { return element(); },
        'each': function () {},
        'ready': function (run) { run(); },
        'click': function (run) { own.handlers.push(['click', '', run]); },
        'on': function (events, selector, run) {
            events.split(' ').forEach(function (event) {
                own.handlers.push([event, run ? selector : '', run || selector]);
            });
        }
    };
    const self = new Proxy({'own': own, 'length': 1}, {
        'get': function (target, name) {
            if (name in target) {
                return target[name];
            }
            if (typeof name === 'symbol' || name === 'toJSON' || name === 'then') {
                return undefined;
            }
            return function () {
                const back = does[name] ? does[name].apply(null, arguments) : undefined;
                return back === undefined && !(name === 'attr' && arguments.length === 1) ? self : back;
            };
        }
    });
    return self;
}
function read(node) {
    return [node.own.words].concat(node.own.kids.map(function (kid) {
        return kid && kid.own ? read(kid) : String(kid);
    })).filter(function (text) { return text.trim() !== ''; }).join(' ');
}
function $(what) {
    if (typeof what !== 'string') {
        return what && what.own ? what : element();
    }
    if (what.charAt(0) === '<') {
        const made = element();
        made.own.tag = what.slice(1).split(/[\s\/>]/)[0].toLowerCase();
        return made;
    }
    if (!known[what]) {
        known[what] = element();
    }
    return known[what];
}
$.isArray = Array.isArray;
$.inArray = function (value, list) { return list.indexOf(value); };

/* The firewall: what the page asked and nobody has answered yet. */
const asked = [];
function ask(url, data, done) { asked.push({'url': url, 'data': data, 'done': done}); }
function answer(url, value) {
    const at = asked.findIndex(function (call) { return call.url.indexOf(url) === 0; });
    if (at < 0) {
        console.log('FAIL the page did not ask for ' + url);
        process.exit(1);
    }
    const call = asked.splice(at, 1)[0];
    call.done(value);
    return call;
}
function fire(where, event, selector, on) {
    $(where).own.handlers.filter(function (h) { return h[0] === event && h[1] === selector; }).forEach(function (h) {
        h[2].call(on || $(where), {'type': event, 'preventDefault': function () {}});
    });
}

const dialogs = [], loaded = [], confirms = [];
const never = function () { return 0; };
const parts = {
    '$': $, 'ajaxGet': ask, 'ajaxCall': ask, 'document': {}, 'history': {'pushState': never},
    'window': {'setInterval': never, 'setTimeout': never, 'location': {'hash': ''}, 'addEventListener': never,
               'onpopstate': null},
    'BootstrapDialog': {'show': function (what) { dialogs.push(what.message); },
                        'confirm': function (what) { confirms.push(what.callback); }},
    'mapDataToFormUI': function () { return {'done': function (run) { loaded.push(run); }}; },
    'formatTokenizersUI': never, 'updateServiceControlUI': never, 'saveFormToEndpoint': never
};
Function.apply(null, Object.keys(parts).concat(code)).apply(null, Object.values(parts));
loaded.forEach(function (run) { run({}); });        /* the settings form, filled in */

const PREVIEW = '/api/frontpanel/service/preview', DIAGNOSTICS = '/api/frontpanel/service/diagnostics';
const BUTTONS = '/api/frontpanel/service/buttons', SETTINGS = '/api/frontpanel/settings/get';
const NONE = 'No response from the front panel script.';
const keys = function () { return read($('#keys-body')); };
const ports = function () { return read($('#devices-body')); };

/* ---- the keys and the serial ports ---- */
check('before any answer: asking', [keys(), ports()], ['Asking the firewall...', 'Asking the firewall...']);
$('#fp-align').show();      /* the answer for the Buttons tab came first, and says that the text can be lined up */
answer(DIAGNOSTICS, {});
check('a call that failed: no answer came, in both', [keys(), ports()], [NONE, NONE]);
check('and what another answer said of the panel stays', $('#fp-align').own.shown, true);
const good = {'status': 'ok', 'keys': {'keypad': true, 'keys': []},
              'panels': {'ring': true, 'match': 'x', 'matched': true, 'panel': {'driver': 'hd44780', 'display': 'A panel'},
                         'differs': [{'field': 'size', 'saved': '16x2', 'entry': '20x2'}],
                         'devices': [{'device': '/dev/cuau1', 'getty': false}]}};
const again = function (value) {
    fire('#diagnosticsRefreshAct', 'click', '');
    answer(DIAGNOSTICS, value);
};
again(good);
check('an answer: the keys and the ports as it has them',
    [keys().indexOf('No key has been reported yet.') === 0, ports().indexOf('/dev/cuau1') === 0], [true, true]);
check('and the text can be lined up', $('#fp-align').own.shown, true);
const hint = read($('#settings-panel-note'));
check('and the settings say what differs', hint.indexOf('saved 16x2, the entry 20x2') >= 0, true);
const offered = read($('#frontpanel\\.general\\.device').parent());
again({'status': 'failed', 'detail': 'The script is away.'});
check('then one the script did not give: its reason, in both', [keys(), ports()], ['The script is away.', 'The script is away.']);
check('while the rest stays as it was', [$('#fp-align').own.shown, read($('#settings-panel-note')) === hint,
    read($('#frontpanel\\.general\\.device').parent()) === offered], [true, true, true]);
again({});
check('and so for a call that failed', [keys(), $('#fp-align').own.shown], [NONE, true]);
again(good);
check('the next answer is shown again', ports().indexOf('/dev/cuau1') === 0, true);

/* ---- a line's own direction, and the side it begins at ---- */
check('a line of its own direction begins at the side the page begins at, and a form\'s row keeps the page\'s direction (#94)',
    [/unicode-bidi: plaintext;\s+text-align: start;\s+(\/\*[^*]*\*\/\s+)?text-align: -webkit-match-parent;\s+text-align: match-parent;/.test(page),
        /\.tab-pane tr\[id\^="row_"\] > td \{\s+unicode-bidi: isolate;/.test(page)], [true, true]);

/* ---- the preview ---- */
const preview = function (value) {
    fire('#previewRefreshAct', 'click', '');
    answer(PREVIEW, value);
    return read($('#preview-summary')) + ' | ' + read($('#preview-body'));
};
answer(PREVIEW, {});
check('a preview that did not come', read($('#preview-summary')) + ' | ' + read($('#preview-body')),
    'The firewall did not answer with a preview. | ');
check('one the script did not give', preview({'status': 'failed', 'detail': NONE}), 'The preview could not be drawn. | ' + NONE);
check('one that came', preview({'status': 'ok', 'width': 16, 'height': 2, 'screens': [
    {'key': 'wan', 'kind': 'wan', 'enabled': true, 'available': true, 'lines': ['WAN ok 14ms', '192.0.2.10']}]})
    .indexOf('Screens in the rotation: 1.') === 0, true);

/* ---- the buttons ---- */
const drawn = function () { return $('#fp-bt-cards').own.kids.length; };
const said = function () { return read($('#buttons-note')); };
const open = function () { fire('a[href="#buttons"]', 'shown.bs.tab', ''); };
const four = {'status': 'ok', 'direct': true, 'ring': true, 'buttons': ['Enter', 'Escape', 'Up', 'Down'].map(function (key) {
    return {'key': key, 'label': key, 'code': '4D', 'action': 'menu', 'target': ''};
})};
const saved = {'frontpanel': {'buttons': {'button': {'row-1': {'enabled': '1', 'key': 'Enter', 'label': 'ENTER', 'code': '4D',
    'action': {'pause': {'value': 'Pause', 'selected': 1}}, 'target': ''}}}}};
open();
answer(BUTTONS, {});
check('the first look at the keys fails: no answer came, not a panel without keys', [drawn(), said()], [0, NONE]);
open();
answer(BUTTONS, four);
answer(SETTINGS, saved);
check('then they come: drawn, and the note gone', [drawn(), said()], [4, '']);
open();
answer(BUTTONS, {'status': 'failed', 'detail': NONE});
check('a later look fails: they stay', [drawn(), said(), $('#fp-align').own.shown], [4, NONE, true]);
open();
answer(BUTTONS, four);
answer(SETTINGS, {});
check('and where the saved rows did not come', [drawn(), said()], [4, NONE]);
const key = element();
key.attr('data-key', 'Enter');
fire('#fp-face-keys', 'click', '.fp-key', key);
const tile = element();
tile.attr('data-action', 'next');
fire('#fp-bt-actions', 'click', '.fp-tile', tile);
check("a key's row is changed then, not added a second time",
    asked[asked.length - 1].url, '/api/frontpanel/settings/set_button/row-1');
answer('/api/frontpanel/settings/set_button/', {'result': 'saved'});
answer(BUTTONS, {});
check('a change that was saved is said to be, whatever the look after it finds', read($('#fp-bt-saved')),
    'Saved. The panel follows within a few seconds.');

$('#fp-bt-saved').text('');
const reset = function (value) {
    dialogs.length = 0;
    fire('#fp-bt-reset', 'click', '');
    answer('/api/frontpanel/settings/del_button/', value);
};
reset({'status': 500, 'statusText': 'error'});
check('a key put back that was not: said so', [dialogs, read($('#fp-bt-saved'))], [['The key could not be saved.'], '']);
reset({'result': 'failed'});
check('and so where the firewall refused it', dialogs, ['The key could not be saved.']);
['deleted', 'not found'].forEach(function (result) {
    $('#fp-bt-saved').text('');
    reset({'result': result});
    answer(BUTTONS, four);
    answer(SETTINGS, saved);
    check('a row ' + result + ': saved', [dialogs, read($('#fp-bt-saved'))],
        [[], 'Saved. The panel follows within a few seconds.']);
});

/* the tab opened again while the panel names its keys */
fire('#buttonsLearnAct', 'click', '');
confirms.pop()(true);
const learning = said();
open();
answer(BUTTONS, {});
check('a look that fails while the codes are learned: what is to be done stays', [learning, said()],
    ['Watch the panel: it names each key in turn.', 'Watch the panel: it names each key in turn.']);

/* ---- the summary cards, in a right-to-left page ---- */
$('#frontpanel\\.general\\.driver').val('hd44780');
$('#frontpanel\\.general\\.size').val('16x2');
$('#frontpanel\\.general\\.device').val('/dev/cuau1');
fire('#previewRefreshAct', 'click', '');
answer(PREVIEW, {'status': 'ok', 'width': 16, 'height': 2, 'screens': []});
const cardNodes = $('#fp-cards').own.kids;
const panelCard = cardNodes.find(function (card) { return read(card.own.kids[1]) === 'Panel'; });
const subNode = panelCard ? panelCard.own.kids[3] : null;
check('a card\'s second line holds the device path in a bdi element',
    [read(subNode), subNode && subNode.own.kids.length === 1 ? subNode.own.kids[0].own.tag : null],
    ['/dev/cuau1', 'bdi']);

console.log(failures ? failures + ' failed' : 'all passed');
process.exit(failures ? 1 : 0);
'''

if not shutil.which('node'):
    print('skip the settings page: no node here')
    sys.exit(0)
sys.exit(subprocess.run(['node', '-e', HARNESS, PAGE]).returncode)
