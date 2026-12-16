// One call site's detail: site.html?repo=owner/name&sha=<commit>&id=<site id>, read from GET /api/site.
// Every value from the scanned repository is written with textContent; nothing from it becomes HTML.
(function () {
  'use strict';

  var TASKS = {
    label: ['Label', 'picks one answer from a fixed set'],
    yes_no: ['Yes / no check', 'answers a yes or no question about a text'],
    extract: ['Extract fields', 'copies named fields out of a text'],
    rank: ['Rank', 'orders candidates by relevance to a query'],
    embed: ['Embedding', 'turns text into vectors'],
    generate: ['Open-ended text', 'writes free text; left on the general model']
  };
  var VIA = {
    sdk: 'Direct SDK call', langchain: 'LangChain chain', http: 'Raw HTTP request', wrapper: 'Through a wrapper function'
  };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
  }
  function svg(d, cls) {
    var ns = 'http://www.w3.org/2000/svg';
    var s = document.createElementNS(ns, 'svg');
    s.setAttribute('viewBox', '0 0 20 20'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('focusable', 'false');
    if (cls) s.setAttribute('class', cls);
    var p = document.createElementNS(ns, 'path');
    p.setAttribute('d', d); p.setAttribute('fill', 'none'); p.setAttribute('stroke', 'currentColor');
    p.setAttribute('stroke-width', '1.5'); p.setAttribute('stroke-linecap', 'round'); p.setAttribute('stroke-linejoin', 'round');
    s.append(p);
    return s;
  }
  function link(href, text, cls) {
    var a = el('a', cls, text);
    a.href = href;
    if (/^https:/.test(href)) a.rel = 'noopener';
    return a;
  }
  function section(id, title, intro) {
    var s = el('section', 'part');
    s.setAttribute('aria-labelledby', id);
    var h = el('h2', null, title); h.id = id;
    s.append(h);
    if (intro) s.append(el('p', 'intro', intro));
    return s;
  }
  // A text with {placeholders} dimmed, built from text nodes only.
  function promptBlock(text) {
    var pre = el('pre', 'prompt');
    String(text).split(/(\{[^{}\n]*\})/).forEach(function (part, i) {
      if (!part) return;
      pre.append(i % 2 ? el('span', 'ph', part) : document.createTextNode(part));
    });
    return pre;
  }
  function codeFigure(caption, lines, opts) {
    opts = opts || {};
    var fig = el('figure', 'diff' + (opts.change ? ' change' : ''));
    fig.style.margin = '0';
    var cap = el('figcaption', 'diff-head mono');
    cap.append(el('span', null, caption));
    if (opts.right) cap.append(opts.right);
    var body = el('div', 'diff-body');
    body.setAttribute('role', 'region'); body.setAttribute('aria-label', opts.label || 'Code, scrollable'); body.tabIndex = 0;
    var code = el('code');
    lines.forEach(function (ln) {
      var row = el('span', 'ln' + (ln.cls ? ' ' + ln.cls : ''));
      var g = el('span', 'g', ln.g == null ? ' ' : ln.g);
      if (ln.gLabel) { g.setAttribute('aria-label', ln.gLabel); }
      row.append(g, document.createTextNode(ln.text === '' ? ' ' : ln.text));
      code.append(row);
    });
    body.append(code);
    fig.append(cap, body);
    return fig;
  }

  function params() {
    var q = new URLSearchParams(location.search);
    return { repo: (q.get('repo') || '').replace(/^https:\/\/github\.com\//, '').replace(/\/+$/, ''), sha: q.get('sha') || '', id: q.get('id') || '' };
  }
  function backHref(repo) { return 'index.html?' + new URLSearchParams({ repo: repo }).toString() + '#scan-results'; }

  var view = document.getElementById('view');
  function show(nodes) {
    view.replaceChildren.apply(view, nodes);
    view.setAttribute('aria-busy', 'false');
  }
  function loading(text) { view.setAttribute('aria-busy', 'true'); view.replaceChildren(el('p', 'loading', text)); }
  function stateView(main, sub, actions) {
    var box = el('div', 'state');
    box.append(el('p', null, main));
    if (sub) box.append(el('p', 'sub', sub));
    if (actions && actions.length) {
      var row = el('div', 'cta-row');
      actions.forEach(function (a) { row.append(a); });
      box.append(row);
    }
    show([box]);
  }

  function render(data, p) {
    var s = data.site;
    var repo = String(data.repo).replace(/^https:\/\/github\.com\//, '');
    var fn = s.function || '<module>';
    document.title = fn + (s.function ? '()' : '') + ' · ' + repo + ' — Tailorcut';
    var task = TASKS[s.task] || [s.task, ''];
    var nodes = [];

    // Where
    var crumbs = el('nav', 'crumbs');
    crumbs.setAttribute('aria-label', 'Scan');
    var back = link(backHref(repo), '', 'back');
    back.append(svg('M16 10H5M9 5.5 4.5 10 9 14.5'), document.createTextNode('All calls in ' + repo));
    crumbs.append(back, el('span', 'sep', '/'), el('span', null, 'commit ' + String(data.commit).slice(0, 7)));
    nodes.push(crumbs);

    var h1 = el('h1');
    h1.append(document.createTextNode(fn));
    if (s.function) h1.append(el('span', 'paren', '()'));
    nodes.push(h1);

    var where = el('p', 'where');
    where.append(el('span', 'file', s.path + ':' + s.line + (s.end_line > s.line ? '–' + s.end_line : '')));
    var blob = 'https://github.com/' + repo + '/blob/' + data.commit + '/' + s.path.split('/').map(encodeURIComponent).join('/') +
      '#L' + s.line + (s.end_line > s.line ? '-L' + s.end_line : '');
    where.append(link(blob, 'View on GitHub'));
    nodes.push(where);

    // Verdict
    var verdict = el('p', 'verdict');
    var lead = el('span', 'lead');
    var pill = el('span', 'scan-status verdict-pill', s.status);
    pill.setAttribute('data-status', s.status);
    lead.append(pill);
    lead.append(document.createTextNode(
      s.status === 'convertible' ? 'This call can move to ' + s.target_model + '.' :
      s.status === 'skipped' ? 'This call is in a test file, so it is skipped.' :
      'This call stays on the LLM.'));
    verdict.append(lead);
    if (s.status === 'held') verdict.append(el('span', 'why', ' ' + capital(s.reason) + '.'));
    nodes.push(verdict);

    // Facts
    var facts = el('dl', 'facts');
    function fact(term, value, sub, code) {
      var d = el('div', 'fact');
      var dd = el('dd', code ? 'code' : null, value);
      if (sub) dd.append(sub);
      d.append(el('dt', null, term), dd);
      facts.append(d);
      return dd;
    }
    fact('task', task[0], task[1] ? el('span', 'sub', task[1]) : null);
    var conf = Number(s.confidence) || 0, bar = Number(data.min_confidence) || 0.6;
    var meter = el('span', 'meter');
    meter.setAttribute('aria-hidden', 'true');
    var fill = el('i'); fill.style.width = Math.round(conf * 100) + '%';
    var mark = el('b'); mark.style.left = Math.round(bar * 100) + '%';
    meter.append(fill);
    var confSub;
    if (s.task === 'generate' && !s.needs_check) confSub = 'that it writes open-ended text';
    else { meter.append(mark); confSub = (conf >= bar ? 'above' : 'under') + ' the ' + bar.toFixed(2) + ' needed to move'; }
    var cdd = fact('confidence', conf.toFixed(2), el('span', 'sub', confSub));
    cdd.classList.add('num'); cdd.append(meter);
    fact('specialist model', s.target_model || 'none', el('span', 'sub', s.target_model ? 'on Superlinked SIE' : 'stays on the general model'), !!s.target_model);
    fact('called through', VIA[s.via] || s.via, el('span', 'sub', s.model ? 'model ' + unquote(s.model) : (s.sdk_call || '')));
    nodes.push(facts);

    // Why: the classifier's evidence, in order, last line is the decision
    var reasons = (s.reasons || []).slice();
    if (s.status !== 'convertible' && s.reason && reasons.indexOf(s.reason) < 0) reasons.push(s.reason);
    if (reasons.length) {
      var why = section('why-h', 'Why the classifier says ' + task[0].toLowerCase(),
        'Tailorcut decides from what the code does with the reply, not from the prompt alone. This is what it found.');
      var ul = el('ul', 'reasons');
      reasons.forEach(function (r, i) {
        var li = el('li', s.status !== 'convertible' && i === reasons.length - 1 ? 'last' : null, capital(r));
        ul.append(li);
      });
      why.append(ul);
      if (s.needs_check) why.append(el('p', 'note', 'Only prompt wording points to a task here, so it is left alone until a GLiNER2.5-Decide pass on SIE confirms it.'));
      nodes.push(why);
    }

    // What it asks
    var hasAsk = s.prompt || s.system || (s.labels && s.labels.length) || (s.fields && s.fields.length);
    if (hasAsk) {
      var ask = section('ask-h', 'What it asks', 'Read from the source. Parts in braces are filled in at run time.');
      var asks = el('div', 'asks');
      if (s.system) { var b0 = el('div'); b0.append(el('p', 'block-h', 'system'), promptBlock(s.system)); asks.append(b0); }
      if (s.prompt) { var b1 = el('div'); b1.append(el('p', 'block-h', 'prompt'), promptBlock(s.prompt)); asks.append(b1); }
      [['labels', s.labels, 'answers the code accepts'], ['fields', s.fields, 'fields the code reads']].forEach(function (pair) {
        if (!pair[1] || !pair[1].length) return;
        var b = el('div');
        var ch = el('ul', 'chips');
        ch.setAttribute('aria-label', pair[2]);
        pair[1].forEach(function (v) { ch.append(el('li', null, v)); });
        b.append(el('p', 'block-h', pair[2]), ch);
        asks.append(b);
      });
      ask.append(asks);
      nodes.push(ask);
    }

    // The code
    if (s.snippet && s.snippet.lines) {
      var code = section('code-h', 'The code', null);
      var sn = s.snippet, lo = sn.call[0], hi = sn.call[1];
      var lines = sn.lines.map(function (t, i) {
        var n = sn.start + i;
        return { g: n, text: t, cls: n >= lo && n <= hi ? 'hit' : 'ctx' };
      });
      if (sn.truncated) lines.push({ g: '', text: '… (call continues)', cls: 'gap' });
      code.append(codeFigure(s.path, lines, { label: 'Source around the call, scrollable', right: el('span', 'stat-ln', 'lines ' + sn.start + '–' + (sn.start + sn.lines.length - 1)) }));
      nodes.push(code);
    }

    // The change, or what would make it movable
    if (s.status === 'convertible' && s.rewrite) {
      var rw = s.rewrite;
      var ch2 = section('change-h', 'The change the gate would test',
        'Produced by Tailorcut’s own rewrite code. Only the call expression changes; the code around it keeps reading the reply as before.');
      var dl = [{ g: '+', gLabel: 'added', text: rw.import, cls: 'add' }, { g: '', text: '…', cls: 'gap' }];
      rw.before.forEach(function (t) { dl.push({ g: '−', gLabel: 'removed', text: t, cls: 'del' }); });
      rw.after.forEach(function (t) { dl.push({ g: '+', gLabel: 'added', text: t, cls: 'add' }); });
      if (rw.truncated) dl.push({ g: '', text: '… (shortened)', cls: 'gap' });
      var stat = el('span', 'stat-ln', '+' + (rw.after.length + 1) + ' −' + rw.before.length);
      stat.setAttribute('aria-label', (rw.after.length + 1) + ' lines added, ' + rw.before.length + ' removed');
      ch2.append(codeFigure(s.path + ':' + rw.start, dl, { change: true, label: 'Proposed change, scrollable', right: stat }));
      var notes = el('div', 'notes');
      function note(k, text) { var p2 = el('p', 'note'); p2.append(el('span', 'k', k), document.createTextNode(text)); notes.append(p2); }
      if (rw.cascade) note('CUTOFF is picked by the gate', 'The specialist answers when it is at least this sure; below it, the original call runs as the fallback. The gate picks the number on your own inputs.');
      else note('Same reply shape', 'The helper returns an object shaped like the SDK reply, so parsing and checks after the call stay as they are.');
      note('Preview, not the final spec', 'Options and text are copied from the code here. In CI a model writes clearer option names and descriptions first, then the gate tests them.');
      note('Nothing ships on a guess', 'The pull request opens only if the specialist matches the original on held-out inputs.');
      ch2.append(notes);
      nodes.push(ch2);
    } else if (s.status === 'convertible') {
      nodes.push(section('change-h', 'The change', 'A preview could not be built from the source alone. The CI run writes the rewrite from a full spec and checks that it parses.'));
    } else if (s.movable_if) {
      var mv = section('move-h', 'What would make it movable', null);
      mv.append(el('p', 'movable', s.movable_if));
      nodes.push(mv);
    }

    show(nodes);
    document.getElementById('ci').hidden = false;
  }

  function capital(t) { t = String(t || ''); return t.charAt(0).toUpperCase() + t.slice(1); }
  function unquote(t) { return String(t).replace(/^(['"])(.*)\1$/, '$2'); }

  function getJSON(url, opts) {
    return fetch(url, opts).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { ok: res.ok, status: res.status, data: data }; });
    });
  }

  function load(p, rescanned) {
    var url = '/api/site?' + new URLSearchParams({ repo: p.repo, sha: p.sha, id: p.id }).toString();
    return getJSON(url).then(function (r) {
      if (r.ok) return render(r.data, p);
      if (r.data && r.data.not_cached && !rescanned) return rescan(p);
      var back = link(backHref(p.repo), 'See all calls in ' + p.repo, 'btn btn-primary');
      stateView(r.data.error ? capital(r.data.error) + '.' : 'Could not load this call (HTTP ' + r.status + ').',
        r.status === 404 ? 'The link may point to a call that no longer exists at this commit.' : null, [back]);
    });
  }

  // The server keeps scans in memory only. An old link re-scans the repo, and works if it is still at that commit.
  function rescan(p) {
    loading('This scan is no longer in memory. Scanning ' + p.repo + ' again');
    return getJSON('/api/scan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repo: 'https://github.com/' + p.repo })
    }).then(function (r) {
      if (!r.ok) {
        stateView(capital(r.data.error || 'The scan failed') + '.', null, [link('index.html#scan-form', 'Scan a repo', 'btn btn-primary')]);
        return;
      }
      if (r.data.commit !== p.sha) {
        stateView('The repository has moved on since this link was made.',
          'This link points to commit ' + p.sha.slice(0, 7) + '; the default branch is now at ' + String(r.data.commit).slice(0, 7) + '.',
          [link(backHref(p.repo), 'See calls at the new commit', 'btn btn-primary')]);
        return;
      }
      return load(p, true);
    });
  }

  function initCopy() {
    var btn = document.getElementById('copy-yml');
    var status = document.getElementById('copy-status');
    if (!btn) return;
    btn.addEventListener('click', function () {
      var text = Array.prototype.map.call(document.querySelectorAll('#yml .ln'), function (n) { return n.textContent.replace(/\s+$/, ''); }).join('\n') + '\n';
      var done = function (ok) {
        btn.textContent = ok ? 'Copied' : 'Select and copy';
        status.textContent = ok ? 'Workflow copied to the clipboard' : 'Copy failed; select the text instead';
        setTimeout(function () { btn.textContent = 'Copy'; }, 2000);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
      else done(false);
    });
  }

  function init() {
    initCopy();
    var p = params();
    if (location.protocol === 'file:') {
      stateView('This page needs the Tailorcut server.', 'Run `uv run tailorcut serve` and open http://127.0.0.1:8000/.');
      return;
    }
    if (!/^[\w.-]+\/[\w.-]+$/.test(p.repo) || !/^[0-9a-f]{40}$/.test(p.sha) || !p.id) {
      stateView('This link is missing which call to show.', 'Open a call from a scan to see its details.', [link('index.html#scan-form', 'Scan a repo', 'btn btn-primary')]);
      return;
    }
    load(p, false).catch(function () {
      stateView('Could not reach the Tailorcut server.', 'Is `uv run tailorcut serve` running?', [link(backHref(p.repo), 'Back to the scan', 'btn btn-ghost')]);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
