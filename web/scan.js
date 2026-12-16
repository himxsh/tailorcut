// Scan a public GitHub repo by URL: posts to /api/scan (tailorcut serve) and renders the call sites.
// Contract with index.html: form#scan-form, input#repo-input, container#scan-results (hidden until used).
(function () {
  'use strict';

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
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
      sites.forEach(function (site) {
        var li = el('li', 'scan-item');
        li.setAttribute('data-status', site.status || '');
        li.append(
          el('span', 'scan-path', site.path + ':' + site.line),
          el('span', 'scan-task', site.task),
          el('span', 'scan-status', site.status),
          el('span', 'scan-reason', site.reason)
        );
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
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
