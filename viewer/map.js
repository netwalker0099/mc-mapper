// Minecraft topographic map viewer: pan/zoom over region tiles, x/y/z under the mouse.
// Data layout (from mcmap): DATA/index.json; DATA/<world>/<dim>/meta.json and per region
// r.X.Z.png (1 px/block), r.X.Z.q.png (1/4), r.X.Z.d.png (data), r.X.Z.json (block names).
// No libraries, no network beyond DATA (works under a strict Content-Security-Policy).
(function () {
  'use strict';
  var DATA = (document.body.getAttribute('data-base') || 'data/').replace(/\/?$/, '/');
  var $ = function (id) { return document.getElementById(id); };
  var canvas = $('map'), ctx = canvas.getContext('2d');
  var state = { world: null, dim: null, meta: null, cx: 0, cz: 0, scale: 1, grid: false, style: 'terrain' };
  try { state.style = localStorage.getItem('mcmap-style') || 'terrain'; } catch (e) { /* private mode */ }
  var tiles = {};      // key -> {img, quarter, data:Uint8ClampedArray|null, names:[]|null}
  var index = null, mouse = null, dpr = 1, raf = 0;

  // ---------------------------------------------------------------- loading
  function getJSON(url) {
    return fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ': ' + r.status);
      return r.json();
    });
  }

  function base() { return DATA + encodeURIComponent(state.world) + '/' + state.dim + '/'; }

  function tile(rx, rz, quarter) {
    var key = state.world + '/' + state.dim + '/' + state.style + '/' + rx + '.' + rz;
    var t = tiles[key];
    if (!t) { t = tiles[key] = { full: null, quarter: null }; }
    var want = quarter ? 'quarter' : 'full';
    if (!t[want]) {
      var img = new Image();
      img.onload = draw;
      img.src = base() + 'r.' + rx + '.' + rz + (state.style === 'elevation' ? '.e' : '') + (quarter ? '.q' : '') + '.png';
      t[want] = img;
    }
    return t;
  }

  function dataTile(rx, rz) {
    var key = state.world + '/' + state.dim + '/data/' + rx + '.' + rz;
    var t = tiles[key] || (tiles[key] = { full: null, quarter: null });
    if (t.data === undefined) {
      t.data = null;
      var img = new Image();
      img.onload = function () {
        var c = document.createElement('canvas'); c.width = 512; c.height = 512;
        var g = c.getContext('2d', { willReadFrequently: true });
        g.drawImage(img, 0, 0);
        t.data = g.getImageData(0, 0, 512, 512).data;
        if (mouse) readout(mouse.x, mouse.y);
      };
      img.src = base() + 'r.' + rx + '.' + rz + '.d.png';
      getJSON(base() + 'r.' + rx + '.' + rz + '.json').then(function (j) {
        if (Array.isArray(j)) { t.names = j; t.biomes = null; }            // older renders: block names only
        else {
          t.names = j.blocks || []; t.biomes = j.biomes || null;
          if (j.biome_grid) {
            var raw = atob(j.biome_grid), g = new Uint8Array(raw.length);
            for (var i = 0; i < raw.length; i++) g[i] = raw.charCodeAt(i);
            t.grid = g;                                                    // 128 x 128, one byte per 4 x 4 blocks
          }
        }
        if (mouse) readout(mouse.x, mouse.y);
      }).catch(function () { t.names = []; });
    }
    return t;
  }

  // ---------------------------------------------------------------- drawing
  function resize() {
    dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(canvas.clientWidth * dpr);
    canvas.height = Math.round(canvas.clientHeight * dpr);
    draw();
  }

  function toWorld(px, py) {      // CSS pixels -> block coordinates
    return { x: state.cx + (px - canvas.clientWidth / 2) / state.scale, z: state.cz + (py - canvas.clientHeight / 2) / state.scale };
  }

  function draw() {
    if (raf) return;
    raf = requestAnimationFrame(function () { raf = 0; paint(); });
  }

  function paint() {
    var w = canvas.clientWidth, h = canvas.clientHeight, s = state.scale;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);          // ungenerated land shows the stage behind (themed in map.css)
    if (!state.meta) return;
    ctx.imageSmoothingEnabled = s < 1;
    var tl = toWorld(0, 0), br = toWorld(w, h);
    var quarter = s < 0.6;
    var have = {};
    state.meta.regions.forEach(function (r) { have[r[0] + '.' + r[1]] = true; });
    for (var rz = Math.floor(tl.z / 512); rz <= Math.floor(br.z / 512); rz++) {
      for (var rx = Math.floor(tl.x / 512); rx <= Math.floor(br.x / 512); rx++) {
        if (!have[rx + '.' + rz]) continue;
        var t = tile(rx, rz, quarter), img = quarter ? t.quarter : t.full;
        if (!img.complete || !img.naturalWidth) {
          img = (quarter ? t.full : t.quarter);          // the other size, if already loaded
          if (!img || !img.complete || !img.naturalWidth) continue;
        }
        var sx = (rx * 512 - state.cx) * s + w / 2, sy = (rz * 512 - state.cz) * s + h / 2;
        ctx.drawImage(img, sx, sy, 512 * s, 512 * s);
      }
    }
    if (state.grid) drawGrid(w, h, tl, br, s);
    var sp = state.meta.spawn;
    if (sp) marker(sp[0] + 0.5, sp[2] + 0.5, '#ff5a5f', 'spawn');
    if (mouse && s >= 4) {        // outline the block under the mouse when zoomed in
      var b = toWorld(mouse.x, mouse.y), bx = Math.floor(b.x), bz = Math.floor(b.z);
      ctx.strokeStyle = '#ffffffcc'; ctx.lineWidth = 1.5;
      ctx.strokeRect((bx - state.cx) * s + w / 2, (bz - state.cz) * s + h / 2, s, s);
    }
  }

  function drawGrid(w, h, tl, br, s) {
    var step = s >= 2 ? 16 : 512;                       // chunks when zoomed in, regions otherwise
    ctx.lineWidth = 1;
    for (var pass = 0; pass < 2; pass++) {
      var st = pass === 0 ? step : 512;
      if (pass === 1 && step === 512) break;
      ctx.strokeStyle = pass === 0 && step === 16 ? '#ffffff22' : '#ffffff55';
      ctx.beginPath();
      for (var x = Math.floor(tl.x / st) * st; x <= br.x; x += st) {
        var px = Math.round((x - state.cx) * s + w / 2) + 0.5; ctx.moveTo(px, 0); ctx.lineTo(px, h);
      }
      for (var z = Math.floor(tl.z / st) * st; z <= br.z; z += st) {
        var py = Math.round((z - state.cz) * s + h / 2) + 0.5; ctx.moveTo(0, py); ctx.lineTo(w, py);
      }
      ctx.stroke();
    }
  }

  function marker(x, z, color, label) {
    var w = canvas.clientWidth, h = canvas.clientHeight;
    var px = (x - state.cx) * state.scale + w / 2, py = (z - state.cz) * state.scale + h / 2;
    if (px < -20 || py < -20 || px > w + 20 || py > h + 20) return;
    ctx.beginPath(); ctx.arc(px, py, 6, 0, Math.PI * 2);
    ctx.fillStyle = color; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = '#fff'; ctx.stroke();
    ctx.font = '600 12px system-ui, sans-serif'; ctx.fillStyle = '#fff';
    ctx.strokeStyle = '#000a'; ctx.lineWidth = 3; ctx.strokeText(label, px + 9, py + 4); ctx.fillText(label, px + 9, py + 4);
  }

  // ---------------------------------------------------------------- mouse-over
  function lookup(x, z) {
    var rx = Math.floor(x / 512), rz = Math.floor(z / 512);
    var have = state.meta.regions.some(function (r) { return r[0] === rx && r[1] === rz; });
    if (!have) return null;
    var t = dataTile(rx, rz);
    if (!t.data) return { loading: true };
    var lx = x - rx * 512, lz = z - rz * 512, i = (lz * 512 + lx) * 4;
    var r = t.data[i], g = t.data[i + 1], b = t.data[i + 2];
    var v = ((r & 1) << 8) | g;
    if (v === 0) return b === 255 && r === 0 ? { empty: true } : { none: true };
    var biome = t.grid && t.biomes ? t.biomes[t.grid[(lz >> 2) * 128 + (lx >> 2)]] : null;
    return { y: v + state.meta.min_y - 1, depth: r >> 1, block: (t.names && t.names[b]) || '…', biome: biome };
  }

  function readout(px, py) {
    if (!state.meta) return;
    var p = toWorld(px, py), x = Math.floor(p.x), z = Math.floor(p.z);
    var d = lookup(x, z), el = $('readout');
    var line1 = '<span class="k">X</span> <b>' + x + '</b>  <span class="k">Z</span> <b>' + z + '</b>';
    if (d && d.empty) {
      el.innerHTML = line1 + '<br><span class="k">' + (state.dim === 'the_nether' ? 'no floor (open to the lava below)' : 'void') + '</span>';
    } else if (!d || d.none) {
      el.innerHTML = line1 + '<br><span class="k">not generated yet</span>';
    } else if (d.loading) {
      el.innerHTML = line1 + '<br><span class="k">loading…</span>';
    } else {
      var water = d.depth > 0 ? (/water|seagrass|kelp|bubble/.test(d.block) ? ' · ' : ' · under water, ') + d.depth + ' deep' : '';
      el.innerHTML = '<span class="k">X</span> <b>' + x + '</b>  <span class="k">Y</span> <b>' + d.y + '</b>  <span class="k">Z</span> <b>' + z + '</b>' +
        '<br><span class="blk">' + d.block.replace(/_/g, ' ') + '</span><span class="k">' + water + '</span>' +
        (d.biome && d.biome !== 'unknown' ? '<br><span class="k">biome</span> ' + nice(d.biome) : '');
      el.dataset.tp = '/tp @s ' + x + ' ' + (d.y + 1) + ' ' + z;
      return;
    }
    el.dataset.tp = '';
  }

  function nice(id) { return id.replace(/_/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); }); }

  // ---------------------------------------------------------------- interaction
  var drag = null, moved = false;
  canvas.addEventListener('pointerdown', function (e) {
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, cx: state.cx, cz: state.cz }; moved = false;
  });
  canvas.addEventListener('pointermove', function (e) {
    var r = canvas.getBoundingClientRect();
    mouse = { x: e.clientX - r.left, y: e.clientY - r.top };
    if (drag) {
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
      state.cx = drag.cx - dx / state.scale; state.cz = drag.cz - dy / state.scale;
      saveHash();
    }
    readout(mouse.x, mouse.y); draw();
  });
  canvas.addEventListener('pointerup', function () {
    if (drag && !moved) {          // a click (not a drag) copies a /tp command
      var tp = $('readout').dataset.tp;
      if (tp && navigator.clipboard) navigator.clipboard.writeText(tp).then(function () { toast('Copied: ' + tp); });
    }
    drag = null;
  });
  canvas.addEventListener('pointerleave', function () { mouse = null; draw(); });
  canvas.addEventListener('wheel', function (e) {
    e.preventDefault();
    var r = canvas.getBoundingClientRect();
    zoomAt(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1.25 : 0.8);
  }, { passive: false });

  function zoomAt(px, py, f) {
    var before = toWorld(px, py);
    state.scale = Math.min(32, Math.max(1 / 16, state.scale * f));
    var after = toWorld(px, py);
    state.cx += before.x - after.x; state.cz += before.z - after.z;
    saveHash(); draw();
  }
  $('zin').onclick = function () { zoomAt(canvas.clientWidth / 2, canvas.clientHeight / 2, 1.5); };
  $('zout').onclick = function () { zoomAt(canvas.clientWidth / 2, canvas.clientHeight / 2, 1 / 1.5); };
  $('home').onclick = function () { goSpawn(); };
  $('grid').onchange = function () { state.grid = this.checked; draw(); };

  // segmented pickers (dimension, style): buttons with data-v, the chosen one .on
  function segSet(el, v) {
    Array.prototype.forEach.call(el.children, function (b) {
      var on = b.getAttribute('data-v') === v;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function segOn(el, fn) {
    el.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-v]');
      if (b && el.contains(b)) fn(b.getAttribute('data-v'));
    });
  }
  segSet($('style'), state.style);
  segOn($('style'), function (v) {
    if (v === state.style) return;
    state.style = v; segSet($('style'), v);
    try { localStorage.setItem('mcmap-style', state.style); } catch (e) { /* private mode */ }
    if (state.meta) legend();
    draw();
  });

  function toast(msg, err) {
    var t = $('toast'); t.textContent = msg; t.className = 'show' + (err ? ' err' : '');
    clearTimeout(toast.h); toast.h = setTimeout(function () { t.className = ''; }, 1600);
  }

  // ---------------------------------------------------------------- worlds, URL state
  function saveHash() {
    clearTimeout(saveHash.h);
    saveHash.h = setTimeout(function () {
      history.replaceState(null, '', '#' + [state.world, state.dim, Math.round(state.cx), Math.round(state.cz), +state.scale.toFixed(3)].join('/'));
    }, 200);
  }

  function pct(a, p) { return a[Math.min(a.length - 1, Math.max(0, Math.round((a.length - 1) * p)))]; }

  function fit() {               // show the main explored area around spawn (far-flung trips don't count)
    var r = state.meta.regions;
    if (!r.length) return goSpawn();
    // the connected explored area around spawn: regions reached from spawn's region through
    // neighbours at most GAP regions apart; isolated trips elsewhere are left out of the fit
    var sp = state.meta.spawn, GAP = 2;
    var xs = r.map(function (q) { return q[0]; }).sort(function (a, b) { return a - b; });
    var zs = r.map(function (q) { return q[1]; }).sort(function (a, b) { return a - b; });
    var cx = sp ? Math.floor(sp[0] / 512) : pct(xs, 0.5), cz = sp ? Math.floor(sp[2] / 512) : pct(zs, 0.5);
    var left = r.slice(), near = [], queue = [];
    left.sort(function (a, b) { return Math.max(Math.abs(a[0] - cx), Math.abs(a[1] - cz)) - Math.max(Math.abs(b[0] - cx), Math.abs(b[1] - cz)); });
    queue.push(left.shift());                      // start from the region nearest spawn
    while (queue.length) {
      var q = queue.pop(); near.push(q);
      for (var i = left.length - 1; i >= 0; i--) {
        if (Math.abs(left[i][0] - q[0]) <= GAP && Math.abs(left[i][1] - q[1]) <= GAP) queue.push(left.splice(i, 1)[0]);
      }
    }
    var x0 = cx, x1 = cx + 1, z0 = cz, z1 = cz + 1;
    near.forEach(function (q) { x0 = Math.min(x0, q[0]); x1 = Math.max(x1, q[0] + 1); z0 = Math.min(z0, q[1]); z1 = Math.max(z1, q[1] + 1); });
    state.cx = (x0 + x1) * 256; state.cz = (z0 + z1) * 256;
    var s = Math.min(canvas.clientWidth / ((x1 - x0) * 512), canvas.clientHeight / ((z1 - z0) * 512)) * 0.95;
    state.scale = Math.min(2, Math.max(1 / 16, s));
    saveHash(); draw();
  }

  function goSpawn() {
    var sp = state.meta && state.meta.spawn;
    if (sp) { state.cx = sp[0]; state.cz = sp[2]; }
    else if (state.meta && state.meta.regions.length) {
      var r = state.meta.regions[0]; state.cx = r[0] * 512 + 256; state.cz = r[1] * 512 + 256;
    }
    saveHash(); draw();
  }

  function legend() {
    var m = state.meta;
    var terrainStyle = state.style !== 'elevation' && (m.styles || []).indexOf('terrain') >= 0;
    $('legend').innerHTML = (terrainStyle
      ? '<div class="lh">Terrain</div><p>Block colours from the game\'s textures; grass, leaves and water tinted by biome. ' +
        'Lighter edge = higher than the block to the north. Faint contours every 16 blocks.</p>'
      : '<div class="lh">Elevation <span>sea level ' + m.sea + '</span></div>' +
        '<div class="bar" style="background:linear-gradient(90deg,#3c5a3c,#588c52 22%,#78a55a 32%,#afb96e 45%,#c4aa6e 55%,#a5825f 66%,#8c827d 78%,#cdcdd2 90%,#fafafc)"></div>' +
        '<div class="ends"><span>low</span><span>' + m.sea + '</span><span>high</span></div>' +
        '<p>Contours every ' + m.contours[0] + ' blocks (darker every ' + m.contours[1] + '). Blue = water, darker = deeper.</p>') +
      '<p class="foot">Click a spot to copy a /tp command. Rendered ' + m.rendered + '.</p>';
    var w = (index.worlds.filter(function (x) { return x.name === state.world; })[0] || {});
    info((w.version ? 'Minecraft ' + w.version + ' · ' : '') + m.regions.length + ' regions');
  }

  function info(text, bad) { var el = $('info'); el.textContent = text; el.className = 'pill' + (bad ? ' bad' : ''); }

  function loadDim(keepView) {
    getJSON(base() + 'meta.json').then(function (m) {
      state.meta = m; legend();
      if (!keepView) fit(); else draw();
      if (mouse) readout(mouse.x, mouse.y);
    }).catch(function (e) { info('No map data: ' + e.message, true); state.meta = null; draw(); });
  }

  function fillDims(sel) {
    var w = index.worlds.filter(function (x) { return x.name === state.world; })[0], dims = w ? w.dims : [];
    $('dim').innerHTML = '';
    dims.forEach(function (d) {
      var b = document.createElement('button'); b.type = 'button';
      b.setAttribute('data-v', d.key); b.textContent = d.label; $('dim').appendChild(b);
    });
    state.dim = sel && dims.some(function (d) { return d.key === sel; }) ? sel : ((dims[0] || {}).key || 'overworld');
    showDim();
  }

  function showDim() {           // the chosen dimension in the picker and the breadcrumb
    var w = index.worlds.filter(function (x) { return x.name === state.world; })[0];
    var d = (w ? w.dims : []).filter(function (x) { return x.key === state.dim; })[0];
    segSet($('dim'), state.dim);
    $('crumb').textContent = d ? d.label : state.dim;
    document.title = state.world + ' · ' + (d ? d.label : state.dim) + ' · Minecraft maps';
  }

  $('world').onchange = function () { state.world = this.value; fillDims(); loadDim(false); };
  segOn($('dim'), function (v) {
    if (v === state.dim) return;
    state.dim = v; showDim(); loadDim(false);
  });

  getJSON(DATA + 'index.json').then(function (ix) {
    index = ix;
    ix.worlds.forEach(function (w) {
      var o = document.createElement('option'); o.value = w.name; o.textContent = w.name; $('world').appendChild(o);
    });
    var h = decodeURIComponent(location.hash.slice(1)).split('/');
    var known = ix.worlds.some(function (w) { return w.name === h[0]; });
    state.world = known ? h[0] : (ix.worlds[0] || {}).name;
    $('world').value = state.world;
    fillDims(known ? h[1] : null);
    if (known && h.length >= 5) {
      state.cx = +h[2] || 0; state.cz = +h[3] || 0; state.scale = Math.min(32, Math.max(1 / 16, +h[4] || 1));
      loadDim(true);
    } else loadDim(false);
  }).catch(function (e) { info('No maps rendered yet (' + e.message + ')', true); });

  // after a refresh: drop cached tiles and reload the current dimension, keeping the view
  window.mcmap = { reload: function () { tiles = {}; if (state.world && state.dim) loadDim(true); } };

  window.addEventListener('resize', resize);
  resize();
})();
