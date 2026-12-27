/* The KG query demo page: vanilla JS over GET /api/info, POST /api/query and the NDJSON stream of POST /api/ask.
   Text from the server is data: it only ever becomes text nodes (h() below), never markup. */
(function () {
'use strict';

var INFO = null;
var PERSONA = { citizen: ['Citizen', 'Người dân', 'vi'], civil_servant: ['Civil servant', 'Công chức', 'vi'], guard: ['Guard', 'attempts the guard refuses', null] };
var STATES = {
  in_force: ['In force', 'check', 'In force on the date.'],
  ended: ['Ended', 'x', 'Expired, replaced or repealed by the date.'],
  forthcoming: ['Forthcoming', 'clock', 'Issued, but not yet in force on the date.'],
  not_issued: ['Not issued', 'dashed', 'Issued after the date: citing it is an anachronism.'],
  suspended: ['Suspended', 'pause', 'Its effect is suspended (ngưng hiệu lực) on the date.'],
  conflict: ['Conflict', 'neq', 'The sources disagree. Never resolved silently.'],
  unknown: ['Unknown', 'question', 'The data cannot tell. Unknown is never in force.'],
  not_found: ['Not found', 'question', 'The id is not in this pack.']
};
/* What the guard's rules mean, keyed by the rule the server returns (RULES in adapters/query.py). */
var RULE_HELP = {
  size: 'The SQL is longer than the limit or nests too deeply. Shorten it, and use CTEs instead of deep subqueries.',
  statement: 'Send exactly one SELECT. DELETE, DROP, INSERT, COPY, ATTACH, PRAGMA and a second statement after a semicolon are refused.',
  table: 'query_kg reads only the published views, validity, its two macros and the query’s own CTE names. Files and raw tables are off.',
  function: 'That function is not allowed. Plain SQL functions and aggregates work; functions that read files or build huge values do not.',
  identity: 'A result that names documents must carry their doc_id, so every row gets its validity badge. Add doc_id to the select list.',
  date: 'as_of is required: the question’s date as YYYY-MM-DD or D/M/YYYY.',
  timeout: 'The query ran too long and was stopped. Filter earlier, join fewer tables or add LIMIT.',
  error: 'DuckDB could not run the SQL. Check the table and column names against the schema guide.',
  not_ready: 'The query views are still being built. Try again in a moment.'
};
var ICONS = {
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 2.5 2.5L16 9.5"/>',
  x: '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  dashed: '<circle cx="12" cy="12" r="9" stroke-dasharray="2.6 3.2"/><path d="M9 12h6"/>',
  pause: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
  neq: '<circle cx="12" cy="12" r="9"/><path d="M8 10h8M8 14h8M14.5 7l-5 10"/>',
  question: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.4a2.5 2.5 0 1 1 3.3 2.4c-.6.3-.9.8-.9 1.4v.3M12 16.6h.01"/>',
  warn: '<path d="M10.3 4 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  error: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5h.01"/>',
  shield: '<path d="M12 3 5 6v5c0 4.4 3 8.3 7 10 4-1.7 7-5.6 7-10V6z"/><path d="m9.5 9.5 5 5M14.5 9.5l-5 5"/>',
  play: '<path d="M8 5.5v13l10-6.5z"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="1.5"/>',
  spinner: '<path d="M21 12a9 9 0 1 1-6.2-8.6"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  tick: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  tray: '<path d="M3 13h5l1.5 3h5l1.5-3h5"/><path d="M5.5 5h13L21 13v6H3v-6z"/>',
  bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
  retry: '<path d="M20 11a8 8 0 1 0-2.4 5.7M20 4v7h-7"/>'
};

/* ---------- helpers ---------- */
function $(s) { return document.querySelector(s); }
function h(tag, attrs) {
  var el = document.createElement(tag);
  Object.keys(attrs || {}).forEach(function (k) {
    var v = attrs[k];
    if (v == null || v === false) return;
    if (typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else el.setAttribute(k, v === true ? '' : v);
  });
  (function add(kids) {
    kids.forEach(function (c) {
      if (c == null || c === false) return;
      if (Array.isArray(c)) add(c);
      else el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    });
  })([].slice.call(arguments, 2));
  return el;
}
function icon(name, cls) {
  var s = document.createElement('span');
  s.className = 'icon' + (cls ? ' ' + cls : '');
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + ICONS[name] + '</svg>';
  return s;
}
function appendAll(el, items) { el.append.apply(el, items); return el; }
function dots(items) { var out = []; items.forEach(function (it, i) { if (i) out.push(h('span', { class: 'sep', 'aria-hidden': 'true' }, '·')); out.push(it); }); return out; }
function localDate(d) { function p(n) { return (n < 10 ? '0' : '') + n; } return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()); }
function daysBetween(a, b) { return Math.round((Date.parse(a + 'T00:00:00Z') - Date.parse(b + 'T00:00:00Z')) / 864e5); }
function presetById(id) { return INFO.presets.filter(function (p) { return p.id === id; })[0] || null; }
function announce(msg) { var l = $('#live'); l.textContent = ''; setTimeout(function () { l.textContent = msg; }, 40); }
function badge(state) {
  var m = STATES[state] || STATES.unknown;
  return h('span', { class: 'badge st-' + (STATES[state] ? state : 'unknown') }, icon(m[1]), m[0]);
}
function legend() {
  var dl = h('dl', { class: 'legend' });
  ['in_force', 'ended', 'forthcoming', 'not_issued', 'suspended', 'conflict', 'unknown'].forEach(function (s) { dl.append(h('dt', {}, badge(s)), h('dd', {}, STATES[s][2])); });
  return dl;
}
function sqlBlock(sql) {
  var pre = h('pre', { class: 'sql' }), code = h('code', {});
  var re = /('(?:[^']|'')*')|\b(SELECT|FROM|JOIN|LEFT|WHERE|AND|OR|IN|AS|ON|ORDER|BY|DATE|ILIKE|LIMIT|DROP|TABLE)\b/gi, last = 0, m;
  while ((m = re.exec(sql))) {
    code.append(sql.slice(last, m.index));
    code.append(h('span', { class: m[1] ? 's' : 'k' }, m[0]));
    last = re.lastIndex;
  }
  code.append(sql.slice(last));
  pre.append(code);
  return pre;
}
function post(url, body, signal) {
  return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: signal });
}

/* ---------- app state ---------- */
var S = { preset: null, own: '', mode: 'scripted', tab: 'run', running: false, ran: null, halt: null, abort: null, steps: 0, runAsOf: '', sqlDirty: false };
var TODAY = localDate(new Date());
function modelName() { return INFO.model.name || 'the configured model'; }

/* ---------- data strip, presets, date, mode ---------- */
function renderFacts() {
  var f = $('#facts'); f.textContent = '';
  function fact(label, value, cls) { f.append(h('div', {}, h('dt', {}, label), h('dd', { class: cls || null }, value))); }
  fact('Pack', h('code', {}, INFO.pack));
  fact('Profile', h('code', {}, INFO.profile));
  fact('Data as of', h('time', { datetime: INFO.data_as_of }, INFO.data_as_of || 'unknown'));
  fact('Views', INFO.views.length + ' tables');
  fact('KG', INFO.kg ? [icon('check'), 'Loaded · ' + INFO.kg.documents.toLocaleString('en-US') + ' documents'] : [icon('warn'), 'Not loaded: kg_* views are off'], INFO.kg ? 'kg-ok' : 'kg-off');
  if (INFO.kg) f.append(h('div', { class: 'coverage' }, h('dt', { class: 'sr-only' }, 'Coverage'), h('dd', {}, icon('info'), INFO.kg.edges_note)));
}
function renderPresets() {
  var box = $('#preset-groups');
  ['citizen', 'civil_servant', 'guard'].forEach(function (g) {
    var fs = h('fieldset', {}, h('legend', {}, PERSONA[g][0], ' · ', h('span', { class: 'vi', lang: PERSONA[g][2] }, PERSONA[g][1])));
    INFO.presets.filter(function (x) { return x.group === g; }).forEach(function (x) {
      fs.append(h('label', { class: 'preset' },
        h('input', { type: 'radio', name: 'preset', value: x.id }),
        h('span', { class: 'preset-title', lang: 'vi' }, x.title),
        h('time', { class: 'preset-date', datetime: x.as_of }, x.as_of)));
    });
    box.append(fs);
  });
  box.addEventListener('change', function (e) { if (e.target.name === 'preset') selectPreset(e.target.value, true); });
}
function selectPreset(id, fromUser) {
  S.preset = presetById(id);
  var r = document.querySelector('input[name="preset"][value="' + id + '"]');
  if (r) r.checked = true;
  if (fromUser) { $('#own-q').value = ''; S.own = ''; setDate(S.preset.as_of); S.ran = null; S.halt = null; if (!S.sqlDirty) loadPresetSql(); }
  renderQbar();
}
function onDate() {
  var d = $('#as-of').value, n = INFO && INFO.data_as_of && d ? daysBetween(d, INFO.data_as_of) : 0, el = $('#stale-note');
  el.textContent = '';
  el.hidden = !(n > 30);
  if (n > 30) el.append(icon('warn'), h('span', {}, h('b', {}, 'Stale data: '), n + ' days after data_as_of ' + INFO.data_as_of + '. Later changes may be missing.'));
  $('#sql-asof').textContent = d; $('#as-of-iso').textContent = d;
  renderQbar();
}
function setMode(m) {
  if (m === 'live' && !INFO.model.configured) m = 'scripted';
  S.mode = m;
  document.querySelector('input[name="mode"][value="' + m + '"]').checked = true;
  $('#mode-hint').textContent = !INFO.model.configured
    ? 'No model is configured, so Live is off. Scripted needs no model.'
    : m === 'live' ? 'A model drives a Deep Agents agent that calls describe_kg and query_kg.'
                   : 'No model: the page runs the preset’s SQL through the same query_kg tool.';
  renderQbar();
}
function setDate(d) { $('#as-of').value = d; onDate(); }
function modeChip(mode, model, verb) {
  return mode === 'live'
    ? h('span', { class: 'chip chip-live' }, icon('bolt'), verb + ' Live · model ' + model)
    : h('span', { class: 'chip' }, icon('list'), verb + ' Scripted · no model used');
}

/* ---------- question bar and run button ---------- */
function renderQbar() {
  if (!INFO) return;
  var p = S.preset, k = $('#q-kicker'), m = $('#q-meta'), q = $('#q-text');
  k.textContent = ''; m.textContent = '';
  if (!p && !S.own) { q.textContent = 'Pick a preset question on the left' + (INFO.live ? ', or write your own.' : '.'); q.removeAttribute('lang'); return; }
  if (p) appendAll(k, dots([h('span', { class: 'persona' }, PERSONA[p.group][0] + ' · ', h('span', { lang: PERSONA[p.group][2] }, PERSONA[p.group][1])), h('span', { lang: 'vi' }, p.title)]));
  else k.append('Your own question');
  q.textContent = p ? p.question : S.own;
  if (p && p.group === 'guard') q.removeAttribute('lang'); else q.setAttribute('lang', 'vi');
  var asOf = $('#as-of').value, items;
  if (S.running) items = [modeChip(S.mode, modelName(), 'Running'), 'as_of ' + S.runAsOf];
  else if (S.ran) items = [modeChip(S.ran.mode, S.ran.model || modelName(), 'Ran'), 'as_of ' + S.ran.as_of, (S.ran.elapsed_ms / 1000).toFixed(1) + ' s'];
  else if (S.halt) items = [h('b', {}, S.halt.why), S.halt.mode === 'live' ? 'Live mode' : 'Scripted mode, no model', 'as_of ' + asOf];
  else items = ['Not run yet', 'as_of ' + asOf, 'Runs in ' + (S.mode === 'live' ? 'Live mode, with a model' : 'Scripted mode, with no model')];
  appendAll(m, dots(items.map(function (x) { return typeof x === 'string' ? h('span', {}, x) : x; })));
}
function renderRunButtons() {
  var b = $('#run'); b.textContent = '';
  if (S.running) { b.className = 'btn'; b.append(icon('stop'), 'Stop'); }
  else { b.className = 'btn btn-primary'; b.append(icon('play'), 'Run'); }
  var s = $('#run-sql'); s.textContent = ''; s.append(icon('play'), 'Run SQL');
}

/* ---------- steps ---------- */
function addStep(ev) {
  var n = $('#steps').children.length + 1, isQuery = ev.tool === 'query_kg', bodyId = 'step-' + n + '-body';
  var body = h('div', { class: 'step-body', id: bodyId });
  if (isQuery) body.append(sqlBlock(String(ev.args.sql || '')));
  else body.hidden = true;
  var label = function (open) { return (open ? 'Hide' : 'Show') + ' details of step ' + n; };
  var toggle = h('button', { type: 'button', class: 'btn btn-ghost btn-xs step-toggle', 'aria-expanded': String(isQuery), 'aria-controls': bodyId, 'aria-label': label(isQuery), title: label(isQuery),
    onclick: function () { var open = body.hidden; body.hidden = !open; toggle.setAttribute('aria-expanded', String(open)); toggle.setAttribute('aria-label', label(open)); toggle.title = label(open); } },
    icon('chevron'));
  var openBtn = isQuery ? h('button', { type: 'button', class: 'btn btn-ghost btn-xs', onclick: function () { openInSql(String(ev.args.sql || '')); } }, icon('arrow'), 'Open in SQL tab') : null;
  $('#steps').append(h('li', { class: 'step', id: 'step-' + n, 'data-status': 'running', 'data-tool': ev.tool, 'data-t0': String(performance.now()) },
    h('div', { class: 'step-head' },
      h('span', { class: 'step-status' }, icon('spinner', 'spin'), h('span', { class: 'sr-only' }, 'Running')),
      h('span', { class: 'step-num' }, String(n)),
      h('code', { class: 'step-call' }, ev.tool + (isQuery ? '(sql, as_of=' + (ev.args.as_of || '?') + ')' : '()')),
      h('span', { class: 'step-meta' }, 'running…'),
      openBtn, toggle),
    body));
  announce('Step ' + n + ': ' + ev.tool + ' is running.');
}
function setStepStatus(li, status, meta) {
  li.setAttribute('data-status', status);
  var st = li.querySelector('.step-status'); st.textContent = '';
  var ic = { done: 'check', refused: 'shield', error: 'error' }[status];
  st.append(icon(ic), h('span', { class: 'sr-only' }, { done: 'Done', refused: 'Refused', error: 'No result' }[status]));
  li.querySelector('.step-meta').textContent = meta;
}
function pendingStep() { return document.querySelector('.step[data-status="running"]'); }   /* results arrive in call order */
function setResult(ev) {
  var li = pendingStep(); if (!li) return;
  var body = li.querySelector('.step-body'), t = ev.table;
  var secs = ((performance.now() - Number(li.getAttribute('data-t0'))) / 1000).toFixed(1) + ' s';
  if (ev.refused) {
    setStepStatus(li, 'refused', 'refused · nothing ran');
    body.append(refusalBanner(ev.refused, false));
    announce('query_kg refused the SQL: ' + ev.refused.message);
  } else if (t) {
    setStepStatus(li, 'done', t.shown + ' of ' + (t.total == null ? '10,000+' : t.total) + ' rows · ' + (t.elapsed_ms / 1000).toFixed(1) + ' s');
    body.append(resultBlock(t, li.querySelector('pre').textContent));
    announce('query_kg returned ' + t.shown + ' rows.');
  } else if (ev.tool === 'describe_kg') {
    setStepStatus(li, 'done', 'schema guide · ' + secs);
    body.append(h('p', { class: 'result-text' }, ev.text));
  } else {
    setStepStatus(li, 'error', 'no result');
    body.append(h('p', { class: 'result-text' }, ev.text));
  }
}

/* ---------- result table ---------- */
function resultHead(t) {
  var wrap = h('div', { class: 'rhead' });
  wrap.append(h('p', { class: 'rhead-line' }, dots(['showing ' + t.shown + ' of ' + (t.total == null ? '10,000+' : t.total) + ' rows', 'as_of ' + t.as_of, 'pack ' + t.pack + ' (' + t.profile + ')'].map(function (s) { return h('span', {}, s); }))));
  if (t.not_in_force) wrap.append(h('p', { class: 'rhead-count' }, icon('warn'), t.not_in_force + (t.not_in_force === 1 ? ' row is' : ' rows are') + ' not in force on ' + t.as_of));
  var tone = { stale: ['note-warn', 'warn', 'Stale data: '], coverage: ['note-info', 'info', 'Coverage: '], info: ['note-info', 'info', 'Note: '] };
  t.notes.forEach(function (n) {
    var o = tone[n.kind] || tone.info;
    wrap.append(h('p', { class: 'note ' + o[0] }, icon(o[1]), h('span', {}, h('b', {}, o[2]), n.text)));
  });
  return wrap;
}
function docCell(id, state) {
  if (id == null) return h('td', { class: 'null' }, '—');
  id = String(id);
  var short = id.length > 12 ? id.slice(0, 7) + '…' : id;
  var btn = h('button', { type: 'button', class: 'docid', 'aria-expanded': 'false', 'aria-label': 'doc_id ' + id + '. Show the full id',
    onclick: function () { var open = btn.getAttribute('aria-expanded') !== 'true'; btn.setAttribute('aria-expanded', String(open)); btn.textContent = open ? id : short; } }, short);
  return h('td', {}, h('div', { class: 'doc' }, badge(state), btn));
}
function plainCell(name, v) {
  if (v == null) return h('td', { class: 'null' }, '—');
  var text = typeof v === 'object' ? JSON.stringify(v) : String(v);
  return h('td', { class: typeof v === 'number' ? 'num' : null, lang: /title|label_vi|heading/.test(name) ? 'vi' : null }, text);
}
function table(res) {
  var cols = [];       /* a column followed by its <name>__state column is one doc cell: badge and id */
  for (var j = 0; j < res.columns.length; j++) {
    var paired = res.columns[j + 1] === res.columns[j] + '__state';
    cols.push({ name: res.columns[j], at: j, state: paired });
    if (paired) j++;
  }
  var head = h('tr', {}, cols.map(function (c) {
    return h('th', { scope: 'col' }, h('span', { class: 'col' }, c.name), c.state ? h('span', { class: 'col-sub' }, 'state on ' + res.as_of) : null);
  }));
  var body = h('tbody', {}, res.rows.map(function (row) {
    return h('tr', {}, cols.map(function (c) { return c.state ? docCell(row[c.at], row[c.at + 1]) : plainCell(c.name, row[c.at]); }));
  }));
  return h('div', { class: 'table-wrap', role: 'region', tabindex: '0', 'aria-label': 'query_kg result on ' + res.as_of },
    h('table', {}, h('thead', {}, head), body));
}
function resultBlock(res, sql) {
  var wrap = h('div', { class: 'result' }, resultHead(res));
  if (res.rows.length) wrap.append(table(res));
  else wrap.append(h('div', { class: 'empty' }, icon('tray'),
    h('p', { class: 'empty-title' }, 'No rows on ' + res.as_of),
    h('p', {}, 'The query ran and matched nothing: showing 0 of 0 rows. That is an answer, not an error.'),
    h('p', { class: 'muted' }, 'Try another question date, or widen the WHERE clause in the SQL tab.'),
    sql ? h('button', { type: 'button', class: 'btn btn-sm', onclick: function () { openInSql(sql); } }, icon('arrow'), 'Open in SQL tab') : null));
  return wrap;
}

/* ---------- banners ---------- */
function refusalBanner(r, withActions) {
  return h('div', { class: 'banner banner-refused', role: withActions ? 'alert' : null }, icon('shield', 'icon-lg'),
    h('div', { class: 'banner-body' },
      h('p', { class: 'banner-title' }, 'Refused by the guard. Nothing ran.'),
      h('dl', { class: 'banner-dl' }, h('dt', {}, 'Rule'), h('dd', {}, h('code', {}, r.rule)), h('dt', {}, 'Message'), h('dd', {}, r.message)),
      RULE_HELP[r.rule] ? h('p', { class: 'muted' }, RULE_HELP[r.rule]) : null,
      withActions ? h('div', { class: 'banner-actions' }, h('button', { type: 'button', class: 'btn btn-sm', onclick: function () { $('#sql-editor').focus(); } }, 'Edit the SQL')) : null));
}
function errorBanner(kind, detail) {
  var canScript = S.mode === 'live' && S.preset;
  var again = canScript ? h('div', { class: 'banner-actions' }, h('button', { type: 'button', class: 'btn btn-sm', onclick: function () { setMode('scripted'); run(); } }, icon('play'), 'Run in Scripted mode')) : null;
  if (kind === 'server') return h('div', { class: 'banner banner-error', role: 'alert' }, icon('error', 'icon-lg'),
    h('div', { class: 'banner-body' },
      h('p', { class: 'banner-title' }, 'The run stopped with an error.'),
      h('p', {}, detail),
      again));
  return h('div', { class: 'banner banner-error', role: 'alert' }, icon('error', 'icon-lg'),
    h('div', { class: 'banner-body' },
      h('p', { class: 'banner-title' }, 'Lost the connection to the demo server.'),
      h('p', {}, detail ? 'The stream stopped after step ' + detail + '. The steps above are what arrived.' : 'The stream stopped before the first step.'),
      h('p', { class: 'muted' }, 'Check that the server is still running, then try again.'),
      h('div', { class: 'banner-actions' }, h('button', { type: 'button', class: 'btn btn-sm', onclick: function () { run(); } }, icon('retry'), 'Try again'))));
}

/* ---------- answer panel ---------- */
function answerShell(chip) {
  var a = $('#answer'); a.textContent = ''; a.removeAttribute('aria-busy');
  a.append(h('div', { class: 'panel-head' }, h('h2', { class: 'panel-title', id: 'answer-h' }, 'Answer'), chip || null));
  return a;
}
function answerPlaceholder(kind) {
  if (kind === 'first') answerShell().append(
    h('p', { class: 'muted' }, 'The answer appears here with a citation check: each cited document’s state on as_of, and what replaced it.'),
    h('p', { class: 'muted' }, 'Live mode has a model write the answer. Scripted mode fills a fixed template from the table.'));
  else if (kind === 'running') { var a = answerShell(); a.setAttribute('aria-busy', 'true'); a.append(h('p', { class: 'muted' }, 'Waiting for the answer…'), h('div', { 'aria-hidden': 'true' }, h('div', { class: 'skeleton' }), h('div', { class: 'skeleton' }), h('div', { class: 'skeleton short' }))); }
  else if (kind === 'stopped') answerShell().append(h('p', { class: 'muted' }, 'No answer: the run stopped before it finished.'));
}
function withMarks(text) {
  return text.split(/(\[\d+\])/).map(function (part) {
    var m = /^\[(\d+)\]$/.exec(part);
    return m ? h('a', { class: 'cite-mark', href: '#cite-' + m[1], 'aria-label': 'citation ' + m[1] }, part) : part;
  });
}
function renderAnswer(ev, asOf, mode) {
  var a = answerShell(mode === 'scripted' ? modeChip('scripted', null, '') : null);
  a.append(h('p', { class: 'answer-text', lang: 'vi' }, withMarks(ev.text)));
  if (mode === 'scripted') a.append(h('p', { class: 'muted small' }, 'A fixed template filled from the rows. No model wrote it.'));
  var cs = ev.citations || [];
  if (!cs.length) { a.append(h('p', { class: 'muted small' }, 'The answer cites no documents.')); return; }
  var notIn = cs.filter(function (c) { return c.state && c.state !== 'in_force'; }).length, unmatched = cs.filter(function (c) { return !c.state; }).length;
  a.append(h('div', { class: 'cites-head' }, h('h3', { class: 'panel-title' }, 'Citation check on ' + asOf),
    h('p', { class: 'muted small' }, notIn + ' of ' + cs.length + ' cited ' + (notIn === 1 ? 'is' : 'are') + ' not in force' + (unmatched ? '; ' + unmatched + ' not matched to a pack document' : '') + '. The pack sets every state, never the model.')));
  a.append(h('ol', { class: 'cites' }, cs.map(function (c, i) {
    return h('li', { class: 'cite', id: 'cite-' + (i + 1) },
      h('span', { class: 'cite-n' }, '[' + (i + 1) + ']'),
      h('div', { class: 'cite-main' }, h('span', { class: 'cite-ref', lang: 'vi' }, c.text), c.state ? badge(c.state) : h('span', { class: 'muted small' }, 'Not matched to a pack document')),
      c.label && c.label !== c.text ? h('p', { class: 'muted small', lang: 'vi' }, c.label) : null,
      c.doc_id ? h('code', { class: 'cite-id' }, c.doc_id) : null,
      c.suggestion ? h('p', { class: 'cite-succ' }, icon('arrow'), c.suggestion) : null);
  })));
}

/* ---------- run lifecycle: the NDJSON stream of POST /api/ask ---------- */
function resetRun(kind) {
  S.halt = null;
  $('#steps').textContent = ''; $('#trace-extra').textContent = '';
  if (kind === 'first') $('#trace-extra').append(h('div', { class: 'empty' }, icon('play'),
    h('p', { class: 'empty-title' }, 'Not run yet'),
    h('p', {}, 'Press Run, or Ctrl + Enter. Each tool call streams in here: the SQL, then the result with a validity badge on every document.'),
    h('p', { class: 'muted' }, 'The badges:'), legend()));
  answerPlaceholder(kind === 'first' ? 'first' : 'running');
}
function halt(why) {
  S.running = false; S.ran = null; S.halt = { mode: S.mode, why: why };
  var li = pendingStep(); if (li) setStepStatus(li, 'error', 'no result');
}
function apply(ev) {
  if (ev.type === 'step') { S.steps++; addStep(ev); }
  else if (ev.type === 'result') setResult(ev);
  else if (ev.type === 'answer') renderAnswer(ev, S.runAsOf, S.mode);
  else if (ev.type === 'done') {
    S.running = false; S.ran = { mode: ev.mode, model: ev.model, elapsed_ms: ev.ms, as_of: S.runAsOf };
    $('#trace-extra').append(h('details', { class: 'key' }, h('summary', {}, 'What the badges mean'), legend()));
    announce('Run finished in ' + (ev.mode === 'live' ? 'Live mode' : 'Scripted mode, with no model') + '.');
  } else if (ev.type === 'error') {
    halt((S.steps ? 'Stopped: ' : 'Did not start: ') + ev.message);
    $('#trace-extra').append(errorBanner('server', ev.message));
    answerShell().append(h('p', { class: 'muted' }, 'No answer: the run did not finish.'));
  }
  renderQbar(); renderRunButtons();
}
function lost() {
  halt('Stopped: connection lost');
  $('#trace-extra').append(errorBanner('network', S.steps ? String(S.steps) : ''));
  answerPlaceholder('stopped'); renderQbar(); renderRunButtons();
}
async function readLines(stream, onLine) {
  var reader = stream.getReader(), dec = new TextDecoder(), buf = '';
  for (;;) {
    var r = await reader.read();
    if (r.done) break;
    buf += dec.decode(r.value, { stream: true });
    var parts = buf.split('\n'); buf = parts.pop();
    parts.forEach(function (l) { if (l.trim()) onLine(JSON.parse(l)); });
  }
  if (buf.trim()) onLine(JSON.parse(buf));
}
async function run() {
  if (S.running) return stop();
  var asOf = $('#as-of').value, body = { as_of: asOf, mode: S.mode };
  if (S.preset) body.preset = S.preset.id; else if (S.own) body.question = S.own;
  var why = !asOf ? 'Pick a question date' : !S.preset && !S.own ? 'Pick a preset question' : !S.preset && S.mode !== 'live' ? 'Scripted mode runs the presets only' : '';
  if (why) { S.ran = null; S.halt = { mode: S.mode, why: 'Did not start: ' + why }; renderQbar(); announce(why + '.'); return; }
  selectTab('run'); resetRun('running'); S.ran = null; S.running = true; S.steps = 0; S.runAsOf = asOf;
  S.abort = new AbortController(); renderQbar(); renderRunButtons();
  try {
    var r = await post('/api/ask', body, S.abort.signal);
    if (!r.ok || !r.body) throw new Error('HTTP ' + r.status);
    await readLines(r.body, apply);
    if (S.running) lost();                     /* the stream ended with no done or error event */
  } catch (e) {
    if (e.name !== 'AbortError' && S.running) lost();
  }
}
function stop() {
  if (S.abort) S.abort.abort();
  halt('Stopped by you');
  $('#trace-extra').append(h('p', { class: 'note note-info' }, icon('info'), h('span', {}, h('b', {}, 'Stopped. '), 'The steps that arrived stay above.')));
  if ($('#answer').getAttribute('aria-busy') === 'true') answerPlaceholder('stopped');
  renderQbar(); renderRunButtons(); announce('Run stopped.');
}

/* ---------- SQL tab: POST /api/query ---------- */
function loadPresetSql() { if (S.preset) { $('#sql-editor').value = S.preset.sql.split('{as_of}').join($('#as-of').value || S.preset.as_of); S.sqlDirty = false; } }
function openInSql(sql) { $('#sql-editor').value = sql; S.sqlDirty = true; selectTab('sql'); $('#sql-editor').focus(); }
async function runSql() {
  var out = $('#sql-out'), asOf = $('#as-of').value;
  out.textContent = '';
  try {
    var r = await post('/api/query', { sql: $('#sql-editor').value, as_of: asOf, max_rows: Number($('#max-rows').value) || 50 });
    var j = await r.json();
    if (r.status === 400 && j.refused) { out.append(refusalBanner({ rule: j.refused, message: j.message }, true)); announce('Refused by the guard: ' + j.message); }
    else if (r.ok) { out.append(h('div', { class: 'card' }, resultBlock(j, ''))); announce('query_kg returned ' + j.shown + ' rows.'); }
    else throw new Error('HTTP ' + r.status);
  } catch (e) {
    out.append(h('div', { class: 'banner banner-error', role: 'alert' }, icon('error', 'icon-lg'), h('div', { class: 'banner-body' }, h('p', { class: 'banner-title' }, 'Could not reach the demo server.'))));
  }
}

/* ---------- tabs (WAI-ARIA tabs pattern) ---------- */
function selectTab(name, focus) {
  S.tab = name;
  ['run', 'sql'].forEach(function (t) {
    var on = t === name, tab = $('#tab-' + t);
    tab.setAttribute('aria-selected', String(on)); tab.tabIndex = on ? 0 : -1;
    $('#panel-' + t).hidden = !on;
  });
  if (name === 'sql' && !$('#sql-editor').value) loadPresetSql();
  if (focus) $('#tab-' + name).focus();
}

/* ---------- theme ---------- */
function setTheme(t, save) {
  document.documentElement.setAttribute('data-theme', t);
  document.querySelectorAll('input[name="theme"]').forEach(function (r) { r.checked = r.value === t; });
  if (save) { try { localStorage.setItem('kgq-theme', t); } catch (e) { /* private mode: the choice lasts this visit */ } }
}

/* ---------- wiring ---------- */
function start(info) {
  INFO = info;
  renderFacts(); renderPresets(); renderRunButtons();
  var live = $('input[name="mode"][value="live"]');
  live.disabled = !INFO.model.configured;
  $('#own-q').disabled = !INFO.live;
  $('#own-hint').textContent = INFO.live ? 'Live mode asks the model; a preset is deselected.' : 'Needs the demo started with --live.';
  setMode(INFO.live ? 'live' : 'scripted');
  selectPreset(INFO.presets[0].id, true);
  resetRun('first');
}
document.querySelectorAll('[data-icon]').forEach(function (el) { el.append(icon(el.getAttribute('data-icon'))); });
setTheme(document.documentElement.getAttribute('data-theme'), false);
document.querySelectorAll('input[name="theme"]').forEach(function (r) { r.addEventListener('change', function () { setTheme(r.value, true); }); });
if (window.matchMedia) matchMedia('(prefers-color-scheme: light)').addEventListener('change', function (e) {
  var saved = null; try { saved = localStorage.getItem('kgq-theme'); } catch (x) { saved = null; }
  if (!saved && !/theme=/.test(location.hash)) setTheme(e.matches ? 'light' : 'dark', false);
});
document.querySelectorAll('input[name="mode"]').forEach(function (r) { r.addEventListener('change', function () { setMode(r.value); }); });
$('#as-of').addEventListener('change', function () { S.ran = null; S.halt = null; onDate(); });
$('#today').addEventListener('click', function () { setDate(TODAY); });
$('#own-q').addEventListener('input', function () {
  S.own = this.value.trim(); S.ran = null; S.halt = null;
  if (S.own) { S.preset = null; var r = document.querySelector('input[name="preset"]:checked'); if (r) r.checked = false; }
  renderQbar();
});
$('#run').addEventListener('click', run);
$('#run-sql').addEventListener('click', runSql);
$('#load-preset').addEventListener('click', loadPresetSql);
$('#sql-editor').addEventListener('input', function () { S.sqlDirty = true; });
$('#tab-run').addEventListener('click', function () { selectTab('run'); });
$('#tab-sql').addEventListener('click', function () { selectTab('sql'); });
document.querySelector('.tabs').addEventListener('keydown', function (e) {
  var keys = { ArrowLeft: 1, ArrowRight: 1, Home: 1, End: 1 };
  if (!keys[e.key]) return;
  e.preventDefault();
  selectTab(e.key === 'Home' ? 'run' : e.key === 'End' ? 'sql' : S.tab === 'run' ? 'sql' : 'run', true);
});
document.addEventListener('keydown', function (e) {
  if (e.key !== 'Enter' || !(e.ctrlKey || e.metaKey)) return;
  if (e.isComposing || e.keyCode === 229) return;  /* a Vietnamese IME is still composing: leave the key to it */
  e.preventDefault();
  if (S.tab === 'sql') runSql(); else run();
});
fetch('/api/info').then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }).then(start).catch(function () {
  $('#preset-groups').append(h('p', { class: 'note note-warn' }, icon('error'), h('span', {}, 'Could not load /api/info. Is the demo server running?')));
});
})();
