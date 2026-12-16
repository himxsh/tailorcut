// Scan a public GitHub repo by URL: posts to /api/scan (tailorcut serve) and renders the call sites.
// Contract with index.html: form#scan-form, input#repo-input, container#scan-results (hidden until used).
// Each result links to site.html?repo=owner/name&sha=<commit>&id=<site id> (served by GET /api/site).
(function () {
  'use strict';

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function arrow() {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'scan-go');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    var path = document.createElementNS(ns, 'path');
    path.setAttribute('d', 'M4 10h11M11 5.5 15.5 10 11 14.5');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '1.5');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    svg.append(path);
    return svg;
  }

  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }

  function showError(results, message) {
    results.replaceChildren(el('p', 'scan-error', message));
  }

  function render(results, data) {
    var sites = Array.isArray(data.sites) ? data.sites : [];
    var s = data.summary || {};
    var text = plural(sites.length, 'LLM call', 'LLM calls') + ' in ' +
      plural(data.files_scanned || 0, 'file', 'files') + ' · ' + (s.convertible || 0) + ' convertible';
    if (s.skipped) text += ' · ' + s.skipped + ' in tests';
    var nodes = [el('p', 'scan-summary', text)];
    if (sites.length) {
      var list = el('ul', 'scan-list');
      var repo = String(data.repo || '').replace(/^https:\/\/github\.com\//, '');
      sites.forEach(function (site) {
        var li = el('li', 'scan-item');
        li.setAttribute('data-status', site.status || '');
        var link = el('a', 'scan-link');
        link.href = 'site.html?' + new URLSearchParams({ repo: repo, sha: data.commit || '', id: site.id || '' }).toString();
        var where = site.path + ':' + site.line + (site.function ? ' · ' + site.function + '()' : '');
        link.setAttribute('aria-label', where + ', ' + site.task + ', ' + site.status + '. Open details');
        var status = el('span', 'scan-status', site.status);
        status.setAttribute('data-status', site.status || '');
        link.append(
          el('span', 'scan-path', site.path + ':' + site.line),
          el('span', 'scan-task', site.task),
          status,
          arrow(),
          el('span', 'scan-reason', site.reason)
        );
        li.append(link);
        list.append(li);
      });
      nodes.push(list);
    }
    results.replaceChildren.apply(results, nodes);
  }

  function init() {
    var form = document.getElementById('scan-form');
    var input = document.getElementById('repo-input');
    var results = document.getElementById('scan-results');
    if (!form || !input || !results) return;
    var busy = false;

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (busy) return;
      results.hidden = false;
      results.classList.remove('hidden');

      if (location.protocol === 'file:') {
        showError(results, 'The scanner needs the Tailorcut server. Run `uv run tailorcut serve` and open http://127.0.0.1:8000/.');
        return;
      }
      var repo = (input.value || '').trim();
      if (!repo) {
        showError(results, 'Enter a public GitHub repository, e.g. https://github.com/owner/name');
        return;
      }

      busy = true;
      results.replaceChildren(el('div', 'scan-loading', 'Cloning and scanning…'));
      fetch('/api/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repo: repo })
      })
        .then(function (res) {
          return res.json().catch(function () { return {}; }).then(function (data) {
            if (!res.ok) throw new Error(data.error || ('Scan failed (HTTP ' + res.status + ')'));
            return data;
          });
        })
        .then(function (data) { render(results, data); })
        .catch(function (err) {
          var msg = err && err.message ? err.message : 'Scan failed';
          if (err instanceof TypeError) msg = 'Could not reach the Tailorcut server. Is `uv run tailorcut serve` running?';
          showError(results, msg);
        })
        .finally(function () { busy = false; });
    });

    // Coming back from a call's detail page: index.html?repo=owner/name re-runs that scan (served from the cache).
    var again = new URLSearchParams(location.search).get('repo');
    if (again && !input.value) {
      input.value = /^(https:\/\/)?github\.com\//.test(again) ? again : 'github.com/' + again;
      if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event('submit', { cancelable: true }));
      results.scrollIntoView({ block: 'start' });
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
