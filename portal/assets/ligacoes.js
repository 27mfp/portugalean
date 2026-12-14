// The map of the codes (ligacoes.html): every linked article at the place the build computed
// (portal/features/graph.py), drawn on a canvas so that ~3,000 points and ~4,000 lines pan and
// zoom smoothly. Hover shows an article's links; a click, or an address like #cc/1083, opens
// its neighbourhood drawn by PortalGraph (assets/graph.js). Nothing leaves the browser.
(() => {
  const $ = (id) => document.getElementById(id);
  const canvas = $('gmap');
  if (!canvas || !canvas.getContext) return;
  const base = document.querySelector('meta[name="portal-base"]').content;
  const stage = $('gstage'), card = $('gcard'), focusBox = $('gfocus'), side = $('gside'), wait = $('gwait'), msg = $('gmsg');
  const ctx = canvas.getContext('2d');
  const fold = (s) => String(s).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const SANS = '-apple-system, BlinkMacSystemFont, "Segoe UI", Inter, system-ui, sans-serif';
  const INK = '55,53,47', LINK = '31,111,191', BAD = '161,49,44';
  const fmt = (n) => n.toLocaleString('pt-PT').replace(/\s|\./g, ' ');
  // "1083" -> "1083.º", "144-B" -> "144.º-B"
  const ordinal = (key) => key.replace(/^(\d+)(?:-(.+))?$/, (_, n, s) => `${n}.º${s ? '-' + s : ''}`);

  let M = null;            // the map data, unpacked
  let W = 0, H = 0, dpr = 1;
  const cam = { x: 0, y: 0, k: 1 };
  let fitK = 1;
  let hover = -1, pinned = -1;
  const filter = { code: '', cross: false, bad: false };
  let nodeOn = null, edgeOn = null;
  let focus = null;         // { i, depth, graph }

  // ---- data -------------------------------------------------------------------------------

  Promise.all([
    fetch(base + 'data/graph/map.json').then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }),
    fetch(base + 'data/codes.json').then((r) => r.json()).catch(() => ({})),
  ]).then(([data, codes]) => init(data, codes)).catch(() => { wait.textContent = 'Não foi possível carregar o mapa.'; });

  function init(data, codes) {
    const codeList = data.codes.map(([slug, name, x, y, r, n]) => ({ slug, name, x, y, r, n }));
    const nodes = data.nodes.map(([c, key, x, y, r, st, epi], i) => ({ i, c, slug: codeList[c].slug, key, id: codeList[c].slug + '/' + key, x, y, r, st, epi, out: [], inc: [] }));
    const edges = data.edges.map(([s, t, st, n], i) => ({ i, s, t, st, n, cross: nodes[s].c !== nodes[t].c }));
    for (const e of edges) { nodes[e.s].out.push(e.i); nodes[e.t].inc.push(e.i); }
    const regions = data.regions.map(([c, name, x, y, n]) => ({ c, name, x, y, n }));
    const byId = new Map(nodes.map((n) => [n.id, n.i]));
    const aliases = [];
    for (const [slug, c] of Object.entries(codes)) for (const a of c.aliases || []) aliases.push([fold(a), slug]);
    for (const c of codeList) aliases.push([c.slug, c.slug]);
    aliases.sort((a, b) => b[0].length - a[0].length);
    for (const o of [...codeList, ...nodes, ...regions]) { o.ox = o.x; o.oy = o.y; }
    M = { codes: codeList, nodes, edges, regions, byId, aliases, grid: null, tall: null };
    applyFilter();
    size();
    orient();
    fit(false);
    wait.hidden = true;
    route();
    new ResizeObserver(() => {
      const wasFit = Math.abs(cam.k - fitK) < 1e-6;
      size();
      if (orient() || wasFit) fit(false); else draw();
    }).observe(stage);
  }

  // The layout is wider than tall; on a phone held upright it is turned a quarter, so that it
  // fills the screen instead of a strip of it. Only positions turn; text stays upright.
  function orient() {
    const tall = H > W * 1.15;
    if (tall === M.tall) return false;
    M.tall = tall;
    for (const o of [...M.codes, ...M.nodes, ...M.regions]) {
      o.x = tall ? -o.oy : o.ox;
      o.y = tall ? o.ox : o.oy;
    }
    // A coarse grid of world cells, so hover finds the nearest article without looking at all.
    M.grid = new Map();
    for (const n of M.nodes) {
      const key = Math.floor(n.x / 24) + ',' + Math.floor(n.y / 24);
      (M.grid.get(key) || M.grid.set(key, []).get(key)).push(n.i);
    }
    return true;
  }

  // ---- camera -----------------------------------------------------------------------------

  function size() {
    dpr = window.devicePixelRatio || 1;
    W = stage.clientWidth;
    H = stage.clientHeight;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.width = W + 'px';
    canvas.style.height = H + 'px';
  }

  function bounds(codes) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const c of codes) { x0 = Math.min(x0, c.x - c.r); x1 = Math.max(x1, c.x + c.r); y0 = Math.min(y0, c.y - c.r); y1 = Math.max(y1, c.y + c.r); }
    return { x0, y0, x1, y1 };
  }

  function target(b) {
    const pad = W < 500 ? 10 : 28;
    const k = Math.min((W - 2 * pad) / (b.x1 - b.x0), (H - 2 * pad) / (b.y1 - b.y0));
    return { x: (b.x0 + b.x1) / 2, y: (b.y0 + b.y1) / 2, k };
  }

  // The codes' names are wider than the small disks: fit them too (their size is in pixels,
  // the disks' in world units, so two passes settle it).
  function fitCodes(codes) {
    let t = target(bounds(codes));
    for (let pass = 0; pass < 2; pass++) {
      ctx.font = `600 13px ${SANS}`;
      const b = bounds(codes);
      for (const c of codes) {
        const half = (ctx.measureText(codeName(c)).width / 2 + 6) / t.k;
        b.x0 = Math.min(b.x0, c.x - half);
        b.x1 = Math.max(b.x1, c.x + half);
        b.y0 = Math.min(b.y0, c.y - c.r - 40 / t.k);
      }
      t = target(b);
    }
    return t;
  }
  // On a phone the acronyms that lawyers use; the full names do not fit.
  const codeName = (c) => (W < 700 ? c.slug.toUpperCase() : c.name);

  function fit(animate) {
    const t = fitCodes(M.codes);
    fitK = t.k;
    fly(t, animate);
  }

  let flight = null;
  function fly(t, animate = true) {
    if (flight) cancelAnimationFrame(flight);
    if (!animate || reduced) { Object.assign(cam, t); draw(); return; }
    const from = { ...cam }, t0 = performance.now(), dur = 420;
    const step = (now) => {
      const u = Math.min(1, (now - t0) / dur), e = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
      // Zoom in log space so that it feels even.
      cam.k = Math.exp(Math.log(from.k) + (Math.log(t.k) - Math.log(from.k)) * e);
      cam.x = from.x + (t.x - from.x) * e;
      cam.y = from.y + (t.y - from.y) * e;
      draw();
      flight = u < 1 ? requestAnimationFrame(step) : null;
    };
    flight = requestAnimationFrame(step);
  }

  const sx = (x) => (x - cam.x) * cam.k + W / 2;
  const sy = (y) => (y - cam.y) * cam.k + H / 2;
  const wx = (px) => (px - W / 2) / cam.k + cam.x;
  const wy = (py) => (py - H / 2) / cam.k + cam.y;
  const radius = (n) => Math.max(1, n.r * Math.sqrt(cam.k));
  const kMin = () => fitK * 0.7, kMax = () => fitK * 14;

  function zoomAt(px, py, factor) {
    const k = Math.max(kMin(), Math.min(kMax(), cam.k * factor));
    const x = wx(px), y = wy(py);
    cam.k = k;
    cam.x = x - (px - W / 2) / k;
    cam.y = y - (py - H / 2) / k;
  }

  // ---- filters ----------------------------------------------------------------------------

  function applyFilter() {
    const { nodes, edges } = M;
    edgeOn = new Uint8Array(edges.length);
    nodeOn = new Uint8Array(nodes.length);
    const any = filter.code || filter.cross || filter.bad;
    for (const e of edges) {
      let on = true;
      if (filter.code && nodes[e.s].slug !== filter.code && nodes[e.t].slug !== filter.code) on = false;
      if (filter.cross && !e.cross) on = false;
      if (filter.bad && !e.st) on = false;
      edgeOn[e.i] = on ? 1 : 0;
      if (on) { nodeOn[e.s] = 1; nodeOn[e.t] = 1; }
    }
    for (const n of nodes) {
      if (!any) nodeOn[n.i] = 1;
      else if (filter.bad && n.st && (!filter.code || n.slug === filter.code)) nodeOn[n.i] = 1;
    }
  }

  // ---- drawing ----------------------------------------------------------------------------

  let queued = false;
  function draw() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; paint(); });
  }

  function curve(a, b) {
    // Lines between codes bend, always to the left of their direction, so both ways show.
    const x1 = sx(a.x), y1 = sy(a.y), x2 = sx(b.x), y2 = sy(b.y);
    const mx = (x1 + x2) / 2 + (y1 - y2) * 0.18, my = (y1 + y2) / 2 + (x2 - x1) * 0.18;
    return [x1, y1, mx, my, x2, y2];
  }

  function paint() {
    if (!M) return;
    const { nodes, edges, codes, regions } = M;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const lit = hover >= 0 ? hover : pinned;
    const near = new Set();
    const litEdges = new Set();
    if (lit >= 0) {
      near.add(lit);
      for (const k of [...nodes[lit].out, ...nodes[lit].inc]) { litEdges.add(k); near.add(edges[k].s); near.add(edges[k].t); }
    }
    const dim = lit >= 0 ? 0.25 : 1;
    const zoom = cam.k / fitK;

    // The codes' disks: barely there, enough to group.
    ctx.fillStyle = 'rgba(55,53,47,0.028)';
    for (const c of codes) {
      ctx.globalAlpha = filter.code && filter.code !== c.slug ? 0.4 : 1;
      ctx.beginPath(); ctx.arc(sx(c.x), sy(c.y), c.r * cam.k, 0, 7); ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Lines: inside a code, between codes, to repealed or missing norms; each kind in one stroke.
    const inner = new Path2D(), crossP = new Path2D(), bad = new Path2D(), missing = new Path2D();
    for (const e of edges) {
      if (!edgeOn[e.i] || litEdges.has(e.i)) continue;
      const a = nodes[e.s], b = nodes[e.t];
      const p = e.st === 2 ? missing : e.st ? bad : e.cross ? crossP : inner;
      if (e.cross) { const [x1, y1, mx, my, x2, y2] = curve(a, b); p.moveTo(x1, y1); p.quadraticCurveTo(mx, my, x2, y2); }
      else { p.moveTo(sx(a.x), sy(a.y)); p.lineTo(sx(b.x), sy(b.y)); }
    }
    ctx.lineWidth = Math.min(1.2, 0.55 + zoom * 0.08);
    ctx.strokeStyle = `rgba(${INK},${0.26 * dim})`; ctx.stroke(inner);
    ctx.lineWidth = 0.9; ctx.strokeStyle = `rgba(${LINK},${0.4 * dim})`; ctx.stroke(crossP);
    ctx.lineWidth = 1.5; ctx.strokeStyle = `rgba(${BAD},${0.9 * dim})`; ctx.stroke(bad);
    // A citation of a division that does not exist: dashed, as in the legend and the focus view.
    ctx.setLineDash([4, 3]); ctx.stroke(missing); ctx.setLineDash([]);

    // Points.
    const grey = new Path2D(), faint = new Path2D(), red = new Path2D(), redFaint = new Path2D();
    for (const n of nodes) {
      const x = sx(n.x), y = sy(n.y), r = radius(n);
      if (x < -r || y < -r || x > W + r || y > H + r) continue;
      const on = nodeOn[n.i] && (lit < 0 || near.has(n.i));
      const p = n.st ? (on ? red : redFaint) : (on ? grey : faint);
      p.moveTo(x + r, y); p.arc(x, y, r, 0, 7);
    }
    ctx.fillStyle = `rgba(${INK},0.13)`; ctx.fill(faint);
    ctx.fillStyle = `rgba(${BAD},0.25)`; ctx.fill(redFaint);
    if (zoom > 2.2) { ctx.lineWidth = 1; ctx.strokeStyle = '#fff'; ctx.stroke(grey); ctx.stroke(red); }
    ctx.fillStyle = `rgba(${INK},0.6)`; ctx.fill(grey);
    ctx.fillStyle = `rgb(${BAD})`; ctx.fill(red);

    // The lit article: its lines on top, with arrowheads in the direction of the citation.
    if (lit >= 0) {
      for (const k of litEdges) {
        const e = edges[k], a = nodes[e.s], b = nodes[e.t];
        const colour = e.st ? `rgb(${BAD})` : e.cross ? `rgb(${LINK})` : `rgba(${INK},0.8)`;
        ctx.strokeStyle = colour; ctx.fillStyle = colour; ctx.lineWidth = 1.3;
        let tx, ty, fx, fy;
        ctx.setLineDash(e.st === 2 ? [4, 3] : []);
        ctx.beginPath();
        if (e.cross) {
          const [x1, y1, mx, my, x2, y2] = curve(a, b);
          ctx.moveTo(x1, y1); ctx.quadraticCurveTo(mx, my, x2, y2);
          fx = mx; fy = my; tx = x2; ty = y2;
        } else {
          fx = sx(a.x); fy = sy(a.y); tx = sx(b.x); ty = sy(b.y);
          ctx.moveTo(fx, fy); ctx.lineTo(tx, ty);
        }
        ctx.stroke();
        ctx.setLineDash([]);
        arrow(fx, fy, tx, ty, radius(b) + 1.5);
      }
      const n = nodes[lit], r = radius(n);
      ctx.beginPath(); ctx.arc(sx(n.x), sy(n.y), r + 3.5, 0, 7);
      ctx.lineWidth = 1.5; ctx.strokeStyle = `rgb(${INK})`; ctx.stroke();
    }

    labels(lit, near, zoom);
  }

  function arrow(fx, fy, tx, ty, back) {
    const a = Math.atan2(ty - fy, tx - fx);
    const x = tx - Math.cos(a) * back, y = ty - Math.sin(a) * back;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x - Math.cos(a - 0.42) * 7, y - Math.sin(a - 0.42) * 7);
    ctx.lineTo(x - Math.cos(a + 0.42) * 7, y - Math.sin(a + 0.42) * 7);
    ctx.closePath();
    ctx.fill();
  }

  function text(s, x, y, font, colour, align = 'left') {
    ctx.font = font;
    ctx.textAlign = align;
    ctx.lineJoin = 'round';
    ctx.lineWidth = 3.5;
    ctx.strokeStyle = 'rgba(255,255,255,0.92)';
    ctx.strokeText(s, x, y);
    ctx.fillStyle = colour;
    ctx.fillText(s, x, y);
  }

  function labels(lit, near, zoom) {
    const { nodes, codes, regions } = M;
    const boxes = [];
    const free = (b) => !boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
    ctx.textBaseline = 'alphabetic';

    // Code names above their disks, always.
    for (const c of codes) {
      const x = sx(c.x), y = sy(c.y - c.r) - 22;
      if (x < -200 || x > W + 200 || y < -40 || y > H + 40) continue;
      const faded = filter.code && filter.code !== c.slug;
      ctx.globalAlpha = faded ? 0.45 : 1;
      const small = W < 500;
      text(codeName(c), x, y, `600 ${small ? 12 : 13}px ${SANS}`, `rgb(${INK})`, 'center');
      text(small ? `${fmt(c.n)} artigos` : `${fmt(c.n)} artigos ligados`, x, y + (small ? 13 : 16), `${small ? 10 : 12}px ${SANS}`, 'rgb(111,110,105)', 'center');
      ctx.font = `600 13px ${SANS}`;
      const w = ctx.measureText(codeName(c)).width;
      boxes.push([x - w / 2 - 4, y - 14, x + w / 2 + 4, y + 20]);
    }
    ctx.globalAlpha = 1;

    // Books and chapters, while the zoom is between seeing the codes and seeing the articles.
    const regionAlpha = Math.max(0, Math.min(1, (zoom - 1.25) * 2, (4.2 - zoom) * 1.2));
    if (regionAlpha > 0 && lit < 0) {
      ctx.globalAlpha = regionAlpha;
      for (const r of regions) {
        if (r.n < 20 || (filter.code && M.codes[r.c].slug !== filter.code)) continue;
        const x = sx(r.x), y = sy(r.y);
        if (x < 0 || x > W || y < 0 || y > H) continue;
        const name = r.name.length > 34 ? r.name.slice(0, 32) + '…' : r.name;
        ctx.font = `500 11px ${SANS}`;
        const w = ctx.measureText(name).width;
        const b = [x - w / 2 - 3, y - 11, x + w / 2 + 3, y + 4];
        if (!free(b)) continue;
        boxes.push(b);
        text(name, x, y, `500 11px ${SANS}`, 'rgb(111,110,105)', 'center');
      }
      ctx.globalAlpha = 1;
    }

    // Article numbers: the lit one and its neighbours; else, close up, the biggest in view.
    let want;
    if (lit >= 0) want = [lit, ...[...near].filter((i) => i !== lit).sort((a, b) => nodes[b].r - nodes[a].r)];
    else if (zoom > 2.4) want = nodes.filter((n) => nodeOn[n.i]).map((n) => n.i).filter((i) => { const x = sx(nodes[i].x), y = sy(nodes[i].y); return x > 0 && x < W && y > 0 && y < H; }).sort((a, b) => nodes[b].r - nodes[a].r).slice(0, 120);
    else want = [];
    ctx.font = `11px ${SANS}`;
    for (const i of want) {
      const n = nodes[i];
      const r = radius(n);
      const name = (lit >= 0 && n.c !== nodes[lit].c) || zoom < 3 ? `${n.slug.toUpperCase()} ${ordinal(n.key)}` : ordinal(n.key);
      const w = ctx.measureText(name).width;
      const x = sx(n.x), y = sy(n.y);
      for (const [bx, align] of [[x + r + 3, 'left'], [x - r - 3, 'right']]) {
        const b = align === 'left' ? [bx, y - 9, bx + w, y + 4] : [bx - w, y - 9, bx, y + 4];
        if (!free(b)) continue;
        boxes.push(b);
        text(name, bx, y + 3.5, `${i === lit ? '600 ' : ''}11px ${SANS}`, n.st ? `rgb(${BAD})` : `rgb(${INK})`, align);
        break;
      }
    }
  }

  // ---- pointer, wheel, keys ---------------------------------------------------------------

  function nodeAt(px, py) {
    const x = wx(px), y = wy(py);
    const cx = Math.floor(x / 24), cy = Math.floor(y / 24);
    let best = -1, bestD = Infinity;
    for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) {
      for (const k of M.grid.get(cx + i + ',' + (cy + j)) || []) {
        const n = M.nodes[k];
        const d = Math.hypot(sx(n.x) - px, sy(n.y) - py);
        if (d < Math.max(radius(n) + 4, 7) && d < bestD && nodeOn[k]) { best = k; bestD = d; }
      }
    }
    return best;
  }

  function showCard(i, px, py) {
    if (i < 0) { card.hidden = true; return; }
    const n = M.nodes[i];
    const bad = n.st ? ' · <span class="pg-bad">revogado</span>' : '';
    card.innerHTML = `<b>${esc(n.slug.toUpperCase())} ${esc(ordinal(n.key))}</b>${n.epi ? `<span>${esc(n.epi)}</span>` : ''}<small>remete para ${n.out.length} · citado por ${n.inc.length}${bad}</small><small class="hint">Clique para ver as ligações</small>`;
    card.hidden = false;
    const w = card.offsetWidth, h = card.offsetHeight;
    card.style.left = Math.max(8, Math.min(px + 16, W - w - 8)) + 'px';
    card.style.top = (py + 18 + h > H ? Math.max(8, py - h - 12) : py + 18) + 'px';
  }

  const pointers = new Map();
  let drag = null, pinch = null;
  canvas.addEventListener('pointerdown', (ev) => {
    canvas.setPointerCapture(ev.pointerId);
    pointers.set(ev.pointerId, [ev.offsetX, ev.offsetY]);
    if (pointers.size === 1) drag = { x: ev.offsetX, y: ev.offsetY, cx: cam.x, cy: cam.y, moved: false, type: ev.pointerType };
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), k: cam.k };
      drag = null;
    }
  });
  canvas.addEventListener('pointermove', (ev) => {
    if (!M) return;
    if (pointers.has(ev.pointerId)) pointers.set(ev.pointerId, [ev.offsetX, ev.offsetY]);
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      zoomAt((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (pinch.k * d / pinch.d) / cam.k);
      draw();
      return;
    }
    if (drag) {
      const dx = ev.offsetX - drag.x, dy = ev.offsetY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) {
        cam.x = drag.cx - dx / cam.k;
        cam.y = drag.cy - dy / cam.k;
        hover = -1; card.hidden = true;
        canvas.classList.add('grabbing');
        draw();
      }
      return;
    }
    if (ev.pointerType !== 'mouse') return;
    const i = nodeAt(ev.offsetX, ev.offsetY);
    canvas.style.cursor = i >= 0 ? 'pointer' : '';
    if (i !== hover) { hover = i; if (i >= 0) pinned = -1; draw(); }
    showCard(i, ev.offsetX, ev.offsetY);
  });
  const release = (ev) => {
    pointers.delete(ev.pointerId);
    canvas.classList.remove('grabbing');
    if (pointers.size < 2) pinch = null;
    if (drag && !drag.moved && ev.type === 'pointerup') {
      const i = nodeAt(ev.offsetX, ev.offsetY);
      if (i >= 0) open(i);
      else if (pinned >= 0) { pinned = -1; draw(); }
    }
    drag = null;
  };
  canvas.addEventListener('pointerup', release);
  canvas.addEventListener('pointercancel', release);
  canvas.addEventListener('pointerleave', (ev) => { if (ev.pointerType === 'mouse' && !drag) { hover = -1; card.hidden = true; draw(); } });
  canvas.addEventListener('wheel', (ev) => {
    if (!M) return;
    ev.preventDefault();
    if (flight) { cancelAnimationFrame(flight); flight = null; }
    const unit = ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? H : 1;
    zoomAt(ev.offsetX, ev.offsetY, Math.exp(-ev.deltaY * unit * 0.0016));
    draw();
  }, { passive: false });
  canvas.addEventListener('dblclick', (ev) => {
    const k = Math.min(kMax(), cam.k * 2);
    fly({ x: wx(ev.offsetX) + (cam.x - wx(ev.offsetX)) * cam.k / k, y: wy(ev.offsetY) + (cam.y - wy(ev.offsetY)) * cam.k / k, k });
  });
  canvas.addEventListener('keydown', (ev) => {
    const pan = 80 / cam.k;
    const moves = { ArrowLeft: [-pan, 0], ArrowRight: [pan, 0], ArrowUp: [0, -pan], ArrowDown: [0, pan] };
    if (moves[ev.key]) { cam.x += moves[ev.key][0]; cam.y += moves[ev.key][1]; draw(); ev.preventDefault(); }
    else if (ev.key === '+' || ev.key === '=') { zoomBy(1.6); ev.preventDefault(); }
    else if (ev.key === '-' || ev.key === '_') { zoomBy(1 / 1.6); ev.preventDefault(); }
    else if (ev.key === '0') { fit(true); ev.preventDefault(); }
  });
  function zoomBy(f) { fly({ x: cam.x, y: cam.y, k: Math.max(kMin(), Math.min(kMax(), cam.k * f)) }); }
  for (const b of stage.querySelectorAll('.gzoom button')) {
    b.addEventListener('click', () => (b.dataset.z === 'in' ? zoomBy(1.8) : b.dataset.z === 'out' ? zoomBy(1 / 1.8) : (filter.code ? toCode(filter.code) : fit(true))));
  }

  // ---- filters, search --------------------------------------------------------------------

  function toCode(slug) {
    const c = M.codes.find((x) => x.slug === slug);
    if (c) fly(fitCodes([c]));
  }
  $('gcode').addEventListener('change', (ev) => {
    filter.code = ev.target.value;
    if (!M) return;
    applyFilter();
    if (focus) close(false);
    if (filter.code) toCode(filter.code); else fit(true);
  });
  for (const [id, key] of [['gcross', 'cross'], ['gbad', 'bad']]) {
    $(id).addEventListener('change', (ev) => { filter[key] = ev.target.checked; if (!M) return; applyFilter(); if (focus) close(false); draw(); });
  }

  // "1083 cc", "art. 144.º-B do CIRS", "resolução cc"
  function find(q) {
    let s = ' ' + fold(q).replace(/(\d)\.(\d{3})(?!\d)/g, '$1$2') + ' ';
    let code = null;
    for (const [alias, slug] of M.aliases) {
      const re = new RegExp('(^|[^a-z0-9])' + reEsc(alias) + '(?=$|[^a-z0-9])');
      if (re.test(s)) { code = slug; s = s.replace(re, ' '); break; }
    }
    const m = s.match(/(?:^|[^a-z0-9])(\d{1,4})\s*\.?\s*[ºo°]?\s*(?:-\s*([a-z]{1,2}))?(?![a-z0-9])/);
    let hits;
    if (m) {
      const key = m[1] + (m[2] ? '-' + m[2].toUpperCase() : '');
      hits = M.nodes.filter((n) => n.key === key && (!code || n.slug === code));
    } else {
      const words = s.replace(/\b(do|da|de|dos|das|o|a|e|artigo|art)\b/g, ' ').split(/\s+/).filter((w) => w.length > 2);
      if (!words.length) return { code, hits: [], key: null };
      hits = M.nodes.filter((n) => (!code || n.slug === code) && words.every((w) => fold(n.epi).includes(w))).sort((a, b) => b.r - a.r);
    }
    return { code, hits: hits.slice(0, 10), key: m ? m[1] : null };
  }

  const input = $('gq'), list = $('gq-hits');
  let sel = -1;
  function results() {
    const q = input.value.trim();
    if (!q || !M) { list.hidden = true; input.setAttribute('aria-expanded', 'false'); return; }
    const { code, hits, key } = find(q);
    sel = hits.length ? 0 : -1;
    if (hits.length) {
      list.innerHTML = hits.map((n, k) => `<li><a role="option" id="gq-${k}" href="#${esc(n.id)}" aria-selected="${k === sel}"><b>${esc(n.slug.toUpperCase())}</b> ${esc(ordinal(n.key))} <span>${esc(n.epi)}</span></a></li>`).join('');
      input.setAttribute('aria-activedescendant', 'gq-0');
    } else {
      list.innerHTML = `<li class="empty">${key ? `Sem ligações no mapa para ${code ? esc(code.toUpperCase()) + ' ' : 'o artigo '}${esc(key)}.º.` : 'Nada encontrado.'}</li>`;
    }
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }
  input.addEventListener('input', results);
  input.addEventListener('keydown', (ev) => {
    const links = [...list.querySelectorAll('a')];
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      if (!links.length) return;
      sel = (sel + (ev.key === 'ArrowDown' ? 1 : -1) + links.length) % links.length;
      links.forEach((a, k) => a.setAttribute('aria-selected', k === sel ? 'true' : 'false'));
      input.setAttribute('aria-activedescendant', links[sel].id);
      ev.preventDefault();
    } else if (ev.key === 'Escape') { list.hidden = true; input.setAttribute('aria-expanded', 'false'); }
  });
  $('gbar').addEventListener('submit', (ev) => {
    ev.preventDefault();
    results();
    const a = list.querySelectorAll('a')[Math.max(sel, 0)];
    if (a) { list.hidden = true; location.hash = a.getAttribute('href').slice(1); }
  });
  list.addEventListener('click', () => { list.hidden = true; });
  document.addEventListener('click', (ev) => { if (!$('gbar').contains(ev.target)) list.hidden = true; });

  // ---- one article's neighbourhood --------------------------------------------------------

  function open(i) {
    const id = M.nodes[i].id;
    if (location.hash.slice(1) === id) route();
    else location.hash = id;
  }

  function route() {
    if (!M) return;
    // A hand-typed or truncated address ('#%E0%A4') must not stop the page.
    let id = '';
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { id = location.hash.slice(1); }
    if (msg) msg.textContent = '';
    if (!id) { if (focus) close(true); return; }
    const i = M.byId.get(id);
    if (i == null) {
      if (focus) close(false);
      if (msg) {
        const [slug, key] = id.split('/');
        const c = M.codes.find((x) => x.slug === slug);
        msg.innerHTML = c && key ? `<a href="${esc(base + slug + '/' + encodeURIComponent(key) + '.html')}">${esc(slug.toUpperCase())} ${esc(ordinal(key))}</a> não cita nenhum outro artigo dos códigos, nem é citado por nenhum.` : 'Esse artigo não está no mapa.';
      }
      return;
    }
    // Two steps when that is still readable; one when the second step would crowd it.
    show(i, focus && focus.i === i ? focus.depth : neighbourhood(i, 2).total <= TWO_STEPS ? 2 : 1);
  }
  window.addEventListener('hashchange', route);

  const CAP1 = 60, CAP2 = 90, TWO_STEPS = 60;
  function neighbourhood(i, depth) {
    const { nodes, edges } = M;
    const deg = (k) => nodes[k].out.length + nodes[k].inc.length;
    const around = (k) => [...nodes[k].out.map((e) => edges[e].t), ...nodes[k].inc.map((e) => edges[e].s)];
    const first = [...new Set(around(i))].filter((k) => k !== i).sort((a, b) => deg(b) - deg(a));
    const keep = new Set([i, ...first.slice(0, CAP1)]);
    let total = first.length;
    if (depth > 1) {
      const second = new Set();
      for (const k of first) for (const j of around(k)) if (j !== i && !first.includes(j)) second.add(j);
      total += second.size;
      for (const j of [...second].sort((a, b) => deg(b) - deg(a))) { if (keep.size >= CAP2) break; keep.add(j); }
    }
    return { keep, total };
  }

  function show(i, depth) {
    const { nodes, edges, codes } = M;
    const n = nodes[i];
    const { keep, total } = neighbourhood(i, depth);
    const data = {
      nodes: [...keep].map((k) => {
        const m = nodes[k];
        return { id: m.id, label: `${m.slug.toUpperCase()} ${ordinal(m.key)}`, short: ordinal(m.key), sub: m.epi, href: `${m.slug}/${encodeURIComponent(m.key)}.html`, kind: 'article', code: m.slug, group: codes[m.c].name, status: m.st ? 'revoked' : 'in_force', cites: m.out.length, cited: m.inc.length };
      }),
      edges: edges.filter((e) => keep.has(e.s) && keep.has(e.t)).map((e) => ({ source: nodes[e.s].id, target: nodes[e.t].id, status: ['ok', 'revoked', 'missing'][e.st], n: e.n })),
    };
    const shown = keep.size - 1;
    const title = `${n.slug.toUpperCase()} ${ordinal(n.key)}`;
    focusBox.innerHTML = `<div class="gf-head">
      <button type="button" class="btn gf-back">← Mapa</button>
      <p class="gf-title"><b>${esc(title)}</b>${n.epi ? ` <span>${esc(n.epi)}</span>` : ''}</p>
      <div class="gf-depth" role="group" aria-label="Alcance">
        <button type="button" data-d="1" aria-pressed="${depth === 1}">1 passo</button><button type="button" data-d="2" aria-pressed="${depth === 2}">2 passos</button>
      </div>
      <a class="btn" href="${esc(base + n.slug + '/' + encodeURIComponent(n.key) + '.html')}">Abrir o artigo</a>
    </div>
    <div class="gf-graph"></div>`;
    // The frame takes the height of what it shows, up to the map's own.
    stage.style.height = '';
    const full = stage.clientHeight;
    focusBox.hidden = false;
    canvas.classList.add('away');
    card.hidden = true;
    hover = -1;
    const graphBox = focusBox.querySelector('.gf-graph');
    const headH = focusBox.querySelector('.gf-head').offsetHeight;
    // Where each article is on the map now: the neighbourhood unfolds from there.
    const from = {};
    for (const k of keep) from[nodes[k].id] = [sx(nodes[k].x) - 8, sy(nodes[k].y) - headH - 4];
    const graph = window.PortalGraph.mount(graphBox, data, {
      focus: n.id, code: n.slug, height: Math.max(240, full - headH - 70), from: focus ? null : from, minHeight: 220,
      label: `Ligações de ${title}: à esquerda o que o cita, à direita aquilo para que remete`,
      onSelect: (node) => { location.hash = node.id; return true; },
    });
    if (shown < total) {
      const more = document.createElement('p');
      more.className = 'meta gf-more';
      more.textContent = `Mostra ${shown} de ${total} artigos, os mais ligados${depth > 1 ? '; com um passo vê-se só as ligações diretas' : ''}.`;
      graphBox.appendChild(more);
    }
    // The legend and notes below the drawing stay inside the frame, even on a phone.
    stage.style.height = Math.max(300, headH + graphBox.scrollHeight + 12) + 'px';
    focus = { i, depth, graph };
    focusBox.querySelector('.gf-back').addEventListener('click', () => { history.pushState(null, '', location.pathname + location.search); close(true); });
    for (const b of focusBox.querySelectorAll('.gf-depth button')) b.addEventListener('click', () => show(i, +b.dataset.d));
    sideLists(i);
    document.title = `${title} — Ligações`;
  }

  function sideLists(i) {
    const { nodes, edges } = M;
    const n = nodes[i];
    const item = (k, e) => {
      const m = nodes[k];
      const flag = e.st ? ` <span class="chip bad">${e.st === 1 ? 'revogado' : 'não existe'}</span>` : '';
      return `<li><a href="${esc(base + m.slug + '/' + encodeURIComponent(m.key) + '.html')}"><b>${esc(m.slug.toUpperCase())} ${esc(ordinal(m.key))}</b> ${esc(m.epi)}</a>${flag}</li>`;
    };
    const cites = n.out.map((e) => item(edges[e].t, edges[e])).join('');
    const cited = n.inc.map((e) => item(edges[e].s, edges[e])).join('');
    side.innerHTML = `${cited ? `<section><h2>Citado por <span class="n">${n.inc.length}</span></h2><ul class="plain">${cited}</ul></section>` : ''}${cites ? `<section><h2>Remete para <span class="n">${n.out.length}</span></h2><ul class="plain">${cites}</ul></section>` : ''}`;
    side.hidden = false;
  }

  function close(toArticle) {
    const was = focus ? focus.i : -1;
    focus = null;
    focusBox.hidden = true;
    focusBox.innerHTML = '';
    stage.style.height = '';
    side.hidden = true;
    canvas.classList.remove('away');
    document.title = 'Ligações';
    if (toArticle && was >= 0) {
      // Back on the map, where the article lives, still lit.
      pinned = was;
      const n = M.nodes[was];
      fly({ x: n.x, y: n.y, k: Math.max(cam.k, fitK * 2.6) });
      canvas.focus({ preventScroll: true });
    } else draw();
  }
  // For the tests and for anyone scripting the page: where an article is drawn, and opening it.
  window.PortalMap = {
    locate: (id) => { const i = M && M.byId.get(id); return i == null ? null : [sx(M.nodes[i].x), sy(M.nodes[i].y)]; },
    open: (id) => { location.hash = id; },
  };
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && focus && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      history.pushState(null, '', location.pathname + location.search);
      close(true);
    }
  });
})();
