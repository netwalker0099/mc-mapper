// Map refresh controls: Refresh / Redraw all buttons, a progress bar while a render runs, and the
// history of past renders with how long they took. Shown only when the page is served by a host
// that accepts refresh requests (gameadmin sets data-url on #refreshctl); progress and history
// come from data/status.json and data/history.json, written by the renderer.
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var ctl = $('refreshctl'), url = ctl && ctl.getAttribute('data-url');
  var DATA = 'data/', wasRunning = null, pollTimer = 0, history = [];
  var pending = 0, lastFinished;   // time of our last request; finished time of the last run seen

  function fmt(sec) {
    if (sec == null) return '…';
    sec = Math.round(sec);
    if (sec < 60) return sec + ' s';
    var m = Math.floor(sec / 60), s = sec % 60;
    if (m < 60) return m + ' min' + (s ? ' ' + s + ' s' : '');
    return Math.floor(m / 60) + ' h ' + (m % 60) + ' min';
  }
  function when(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  function toast(msg, err) {
    var t = $('toast'); t.textContent = msg; t.className = 'show' + (err ? ' err' : '');
    clearTimeout(toast.h); toast.h = setTimeout(function () { t.className = ''; }, err ? 6000 : 2600);
  }
  function getJSON(name) {
    return fetch(DATA + name, { cache: 'no-cache' }).then(function (r) { return r.ok ? r.json() : null; });
  }

  // ---------------------------------------------------------------- progress
  function show(s) {
    var running = !!s && s.state === 'running', p = $('progress');
    if (running) {
      p.hidden = false; p.classList.remove('failed');
      $('ptitle').textContent = 'Refreshing map (' + (s.trigger || 'manual') + (s.force ? ', redrawing everything' : '') + ')';
      $('pcount').textContent = s.total ? s.done + ' / ' + s.total + ' regions · ' + Math.round(s.percent) + '%' : 'checking regions…';
      $('pfill').style.width = (s.total ? s.percent : 2) + '%';
      $('pcur').textContent = s.current ? 'now: ' + s.current : '';
      $('peta').textContent = (s.elapsed_seconds != null ? fmt(s.elapsed_seconds) + ' so far' : '') +
        (s.eta_seconds != null && s.total ? ' · about ' + fmt(s.eta_seconds) + ' left' : '');
    } else if (s && s.state === 'failed') {
      p.hidden = false; p.classList.add('failed');
      $('ptitle').textContent = 'Last refresh failed';
      $('pcount').textContent = when(s.finished);
      $('pfill').style.width = '100%';
      $('pcur').textContent = s.error || '';
      $('peta').textContent = '';
    } else {
      p.hidden = true;
    }
    if (url) { $('refresh').disabled = running; $('redraw').disabled = running; }
    // a render just finished (seen running, or a short one that started and ended between polls)
    var newFinish = !running && s && s.finished && lastFinished !== undefined && s.finished !== lastFinished;
    if ((wasRunning && !running && s) || newFinish) {
      if (s.state !== 'failed') toast('Map refreshed in ' + fmt(s.elapsed_seconds));
      if (window.mcmap && window.mcmap.reload) window.mcmap.reload();
      loadHistory();
      pending = 0;
    }
    if (running) pending = 0;
    if (pending && Date.now() - pending > 90000) pending = 0;     // request never picked up: stop hurrying
    wasRunning = running;
    lastFinished = s ? s.finished || null : null;
    clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, running || pending ? 2500 : 30000);
  }
  function poll() { getJSON('status.json').then(show).catch(function () { show(null); }); }

  // ---------------------------------------------------------------- history
  function avg(runs) {
    var xs = runs.map(function (r) { return r.seconds; }).filter(function (x) { return x != null; });
    return xs.length ? xs.reduce(function (a, b) { return a + b; }, 0) / xs.length : null;
  }
  function loadHistory() {
    return getJSON('history.json').then(function (h) { history = h || []; renderHistory(); }).catch(function () {});
  }
  function renderHistory() {
    var el = $('histbody');
    if (!history.length) { el.innerHTML = '<p class="sum">No refreshes recorded yet.</p>'; return; }
    var recent = history.slice().reverse();
    var normal = recent.filter(function (r) { return !r.force && r.ok !== false; }).slice(0, 10);
    var full = recent.filter(function (r) { return r.force && r.ok !== false; });
    var rows = recent.slice(0, 20).map(function (r) {
      var parts = (r.parts || []).map(function (p) { return p.world + ' ' + p.dim.replace('the_', '') + ': ' + p.rendered + ' in ' + fmt(p.seconds); }).join('\n');
      return '<tr title="' + parts.replace(/"/g, '&quot;') + '"><td>' + when(r.started) + '</td><td>' + (r.trigger || '') +
        (r.force ? ' · all' : '') + '</td><td class="n">' + fmt(r.seconds) + '</td><td class="n">' + (r.rendered != null ? r.rendered : '') +
        (r.total != null ? ' / ' + r.total : '') + '</td>' + (r.ok === false ? '<td class="st bad"><span class="dot bad"></span>failed' :
        '<td class="st"><span class="dot ok"></span>ok') + '</td></tr>';
    }).join('');
    el.innerHTML = '<p class="sum">Typical refresh (last ' + normal.length + '): <b>' + fmt(avg(normal)) + '</b>' +
      (full.length ? ' · full redraw: <b>' + fmt(full[0].seconds) + '</b> (' + when(full[0].started) + ')' : '') +
      '. Nightly at 03:15. Hover a row for the per-world times.</p>' +
      '<table class="list"><tr><th>Started</th><th>By</th><th class="n">Took</th><th class="n">Regions</th><th></th></tr>' + rows + '</table>';
  }

  // ---------------------------------------------------------------- buttons
  function request(mode) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Gameadmin': '1' },
                        body: JSON.stringify({ mode: mode }) })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; }); })
      .then(function () {
        toast(mode === 'all' ? 'Full redraw requested: starts within 10 s' : 'Refresh requested: starts within 10 s');
        pending = Date.now(); clearTimeout(pollTimer); pollTimer = setTimeout(poll, 1500);
      })
      .catch(function (e) { toast('Refresh failed: ' + e.message, true); });
  }
  if (url) {
    ctl.hidden = false;
    $('refresh').onclick = function () { request('changed'); };
    $('redraw').onclick = function () {
      var full = history.filter(function (r) { return r.force && r.ok !== false; }).pop();
      if (confirm('Redraw every region of every world?' + (full ? ' The last full redraw took ' + fmt(full.seconds) + '.' : '') +
                  ' The map stays usable meanwhile.')) request('all');
    };
    var showHistory = function (on) {
      $('history').hidden = !on; $('histbtn').classList.toggle('on', on);
      $('histbtn').setAttribute('aria-expanded', on ? 'true' : 'false');
      if (on) loadHistory();
    };
    $('histbtn').onclick = function () { showHistory($('history').hidden); };
    $('histclose').onclick = function () { showHistory(false); };
  }
  loadHistory();
  poll();
})();
