// PortalGraph: a small citation graph drawn as SVG, in plain JS (no library, no request but the
// data file next to the page). Used by the article pages ("Ligações"), the map page when an
// article is focused, and by any page that puts this element in its HTML:
//
//   <div class="pgraph" data-graph="PATH" data-focus="ID" data-height="420"></div>
//
// which is fetched from base + "data/" + PATH when it scrolls into view. The data:
//   {"nodes": [{"id", "label", "sub", "href", "kind": "article|act|section", "code",
//               "status": "in_force|revoked|missing|outside", "group"}],
//    "edges": [{"source", "target", "status": "ok|revoked|missing", "n"}]}
// `href` is relative to the portal's base, or an absolute https address (acts on DRE).
// Optional on nodes: "short" (label without the code, used when opts.code is the node's code),
// "cites" and "cited" (totals, shown on the card).
//
// Two layouts, both computed before anything is drawn and the same for the same data (no
// Math.random), for up to about 200 nodes:
// - with a focus: what cites it on its left, what it cites on its right, so arrows read left to
//   right; nodes of the same group (a code, two steps away) gather;
// - without: one cluster per group, its name written once; articles outside the selection on a
//   ring around them, pale; acts outside the codes in a column on the right.
// Small graphs are drawn larger and the frame is cut to what is drawn; in large ones only the
// most connected articles carry a label, the others show theirs on hover or keyboard focus.
(() => {
  const NS = 'http://www.w3.org/2000/svg';
  const doc = typeof document !== 'undefined' ? document : null;
  const meta = doc && doc.querySelector('meta[name="portal-base"]');
  const base = meta ? meta.content : '';
  const reduced = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const STATUS_PT = { in_force: 'em vigor', revoked: 'revogado', missing: 'não existe', outside: 'fora desta seleção' };
  const FONT = '12px -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, system-ui, sans-serif';
  // The Matérias pages put the articles around a subject in this group.
  const OUTSIDE_GROUP = 'Fora desta matéria';
  const isOutside = (n) => n.kind !== 'act' && (n.status === 'outside' || n.group === OUTSIDE_GROUP);

  let measurer = null;
  function textWidth(s, scale = 1) {
    if (!measurer && doc) {
      const c = doc.createElement('canvas');
      measurer = c.getContext && c.getContext('2d');
      if (measurer) measurer.font = FONT;
    }
    return (measurer ? measurer.measureText(s).width : s.length * 6.4) * scale;
  }

  const absolute = (href) => /^https?:\/\//.test(href || '');
  const resolve = (href) => (!href ? null : absolute(href) ? href : base + href);
  const byId = (a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

  // ---- layout: pure, so it can be tested without a browser --------------------------------

  // Few nodes are drawn bigger: the same picture, magnified, instead of dots lost in a frame.
  const zoomFor = (n) => (n <= 6 ? 1.5 : n <= 12 ? 1.3 : n <= 24 ? 1.12 : 1);

  function layout(data, opts = {}) {
    const nodes = data.nodes.map((n) => ({ ...n }));
    const at = new Map(nodes.map((n, i) => [n.id, i]));
    const edges = data.edges
      .filter((e) => at.has(e.source) && at.has(e.target) && e.source !== e.target)
      .map((e) => ({ ...e, s: at.get(e.source), t: at.get(e.target) }));
    const N = nodes.length;
    const z = opts.zoom === false ? 1 : zoomFor(N);
    const W = (opts.width || 640) / z;
    const H = Math.max(opts.height || 360, N > 60 ? Math.min(820, 200 + 2.2 * N) : 0) / z;
    const deg = new Array(N).fill(0);
    const adj = nodes.map(() => []);
    for (const e of edges) { deg[e.s]++; deg[e.t]++; adj[e.s].push(e.t); adj[e.t].push(e.s); }
    const f = opts.focus != null && at.has(opts.focus) ? at.get(opts.focus) : -1;
    nodes.forEach((n, i) => {
      n.deg = deg[i];
      n.side = 0;
      n.depth = Infinity;
      n.r = i === f ? 8 : n.kind === 'section' ? 9 : n.kind === 'act' ? 5.5 : Math.min(4 + 1.3 * Math.sqrt(deg[i]), 10);
      if (isOutside(n)) n.r = Math.min(n.r, 5);
    });
    const ctx = { nodes, edges, adj, N, W, H, f, opts, groupBoxes: [] };
    if (f >= 0) focusLayout(ctx); else clusterLayout(ctx);

    const boxes = ctx.groupBoxes.slice();
    const limit = N <= 30 ? Infinity : Math.max(14, Math.round((W * H) / 9000));
    const unlabeled = placeLabels(ctx, boxes, limit);

    // Cut the frame to what is drawn (never taller than asked).
    let y0 = Infinity, y1 = -Infinity;
    for (const n of nodes) {
      y0 = Math.min(y0, n.y - n.r - 2, n.box ? n.box.y : Infinity);
      y1 = Math.max(y1, n.y + n.r + 2, n.box ? n.box.y + n.box.h : -Infinity);
    }
    for (const g of ctx.groupBoxes) { y0 = Math.min(y0, g.y); y1 = Math.max(y1, g.y + g.h); }
    if (opts.fit === false || !N) { y0 = 0; y1 = H; } else {
      y0 = Math.max(0, y0 - 12);
      y1 = Math.min(H, y1 + 12);
      const least = (opts.minHeight || 180) / z;
      if (y1 - y0 < least) { const m = (y0 + y1) / 2; y0 = m - least / 2; y1 = m + least / 2; }
    }
    return { nodes, edges, focus: f, width: W, height: H, z, view: { x: 0, y: y0, w: W, h: y1 - y0 }, pixelHeight: Math.round((y1 - y0) * z), groups: ctx.groupBoxes, unlabeled };
  }

  // Fruchterman-Reingold with a cutoff, so that a large graph does not blow up to the walls;
  // `extra` adds each layout's own pulls. Nothing is clamped here: the caller fits the result.
  function simulate(nodes, edges, members, k, extra, fixed = -1, rounds = 300) {
    const M = members.length;
    const dx = new Float64Array(nodes.length), dy = new Float64Array(nodes.length);
    const cut2 = (3 * k) * (3 * k);
    for (let it = 0; it < rounds; it++) {
      const heat = 1 - it / rounds;
      dx.fill(0); dy.fill(0);
      for (let a = 0; a < M; a++) {
        const i = members[a];
        for (let b = a + 1; b < M; b++) {
          const j = members[b];
          let ex = nodes[i].x - nodes[j].x, ey = nodes[i].y - nodes[j].y;
          let d2 = ex * ex + ey * ey;
          if (d2 > cut2) continue;
          if (d2 < 0.01) { ex = (i - j) * 0.1; ey = 0.1; d2 = ex * ex + ey * ey; }
          const d = Math.sqrt(d2);
          let push = (k * k) / d2;
          const room = nodes[i].r + nodes[j].r + 10;
          if (d < room) push += (room - d) / d;
          dx[i] += ex * push; dy[i] += ey * push;
          dx[j] -= ex * push; dy[j] -= ey * push;
        }
      }
      for (const e of edges) {
        const a = nodes[e.s], b = nodes[e.t];
        const ex = b.x - a.x, ey = b.y - a.y;
        const d = Math.sqrt(ex * ex + ey * ey) || 0.01;
        const pull = d / k;
        dx[e.s] += ex * pull; dy[e.s] += ey * pull;
        dx[e.t] -= ex * pull; dy[e.t] -= ey * pull;
      }
      extra(dx, dy);
      const cap = k * 1.6 * heat + 0.4;
      for (const i of members) {
        if (i === fixed) continue;
        const m = Math.sqrt(dx[i] * dx[i] + dy[i] * dy[i]) || 1;
        const step = Math.min(m, cap);
        nodes[i].x += dx[i] / m * step;
        nodes[i].y += dy[i] / m * step;
      }
    }
  }

  // Each member pulled towards the middle of its group (recomputed every round).
  function groupPull(nodes, members, keyOf, strength) {
    const groups = new Map();
    for (const i of members) { const k = keyOf(nodes[i]); if (k) (groups.get(k) || groups.set(k, []).get(k)).push(i); }
    return (dx, dy) => {
      for (const list of groups.values()) {
        if (list.length < 2) continue;
        let gx = 0, gy = 0;
        for (const i of list) { gx += nodes[i].x; gy += nodes[i].y; }
        gx /= list.length; gy /= list.length;
        for (const i of list) { dx[i] += (gx - nodes[i].x) * strength; dy[i] += (gy - nodes[i].y) * strength; }
      }
    };
  }

  function focusLayout(ctx) {
    const { nodes, edges, adj, N, W, H, f } = ctx;
    const into = new Set(), from = new Set();
    nodes[f].depth = 0;
    for (const e of edges) {
      if (e.t === f) { into.add(e.s); nodes[e.s].depth = 1; }
      if (e.s === f) { from.add(e.t); nodes[e.t].depth = 1; }
    }
    for (const i of into) nodes[i].side = from.has(i) ? 0 : -1;
    for (const i of from) nodes[i].side = into.has(i) ? 0 : 1;
    // Two steps away: on the side of the neighbour it came through.
    const queue = nodes.map((_, i) => i).filter((i) => nodes[i].depth === 1).sort((a, b) => byId(nodes[a], nodes[b]));
    while (queue.length) {
      const i = queue.shift();
      for (const j of adj[i]) if (nodes[j].depth === Infinity) { nodes[j].depth = nodes[i].depth + 1; nodes[j].side = nodes[i].side; queue.push(j); }
    }
    // A crowded neighbourhood uses the room it has: longer edges, columns further apart, less
    // pull to the middle.
    const crowd = N > 30;
    const k = Math.max(crowd ? 24 : 42, Math.min(Math.sqrt((W * H) / Math.max(N, 1)) * (crowd ? 0.9 : 0.62), 100));
    const reach1 = Math.min(W * 0.27, Math.max(k * 2.1, crowd ? W * 0.17 : 0)), reach2 = Math.min(W * 0.42, Math.max(k * 3.6, crowd ? W * 0.36 : 0));
    const cx = W / 2, cy = H / 2;
    const order = (a, b) => (nodes[a].depth - nodes[b].depth) || ((nodes[a].group || '') < (nodes[b].group || '') ? -1 : (nodes[a].group || '') > (nodes[b].group || '') ? 1 : 0) || (nodes[b].deg - nodes[a].deg) || byId(nodes[a], nodes[b]);
    for (const s of [-1, 0, 1]) {
      const col = nodes.map((_, i) => i).filter((i) => i !== f && nodes[i].side === s).sort(order);
      col.forEach((i, j) => {
        const n = nodes[i];
        if (s === 0) {
          n.x = cx + (j % 2 ? 1 : -1) * 12 * Math.ceil(j / 2);
          n.y = cy + (j % 2 ? 1 : -1) * Math.min(H * 0.32, 90);
        } else {
          n.x = cx + s * (n.depth > 1 ? reach2 : reach1);
          n.y = cy + ((j + 1) / (col.length + 1) - 0.5) * Math.min(H * 0.8, 40 * col.length);
        }
      });
    }
    nodes[f].x = cx; nodes[f].y = cy;
    const all = nodes.map((_, i) => i);
    const groups = groupPull(nodes, all.filter((i) => i !== f), (n) => (n.group ? n.group + '|' + n.side : ''), N > 30 ? 0.2 : 0.6);
    simulate(nodes, edges, all, k, (dx, dy) => {
      for (const i of all) {
        if (i === f) continue;
        const n = nodes[i];
        const goal = n.side === 0 ? cx : cx + n.side * (n.depth > 1 ? reach2 : reach1);
        dx[i] += (goal - n.x) * (n.side === 0 ? 0.6 : 1.2);
        dy[i] += (cy - n.y) * (crowd ? 0.06 : 0.3);
      }
      groups(dx, dy);
    }, f);
    // Fit around the focus, which stays in the middle.
    let sx = 1, sy = 1;
    for (const n of nodes) {
      const ex = Math.abs(n.x - cx) + n.r + 8, ey = Math.abs(n.y - cy) + n.r + 16;
      sx = Math.min(sx, (W / 2 - 10) / ex);
      sy = Math.min(sy, (H / 2 - 4) / ey);
    }
    for (const n of nodes) { n.x = cx + (n.x - cx) * Math.min(sx, 1); n.y = cy + (n.y - cy) * Math.min(sy, 1); }
    for (const n of nodes) n.pref = n.side < 0 ? 'left' : n.side > 0 ? 'right' : n.depth === 0 ? 'below' : '';
    // A group name written once, over the largest cluster of that group, when there are several.
    const names = new Set(nodes.filter((n, i) => i !== f && n.group).map((n) => n.group));
    if (names.size >= 2) {
      const clusters = new Map();
      nodes.forEach((n, i) => { if (i !== f && n.group) { const key = n.group + '|' + n.side; (clusters.get(key) || clusters.set(key, []).get(key)).push(n); } });
      const best = new Map();
      for (const list of clusters.values()) if (list.length >= 3 && (!best.has(list[0].group) || best.get(list[0].group).length < list.length)) best.set(list[0].group, list);
      for (const [name, list] of best) groupBox(ctx, name, list);
    }
  }

  function clusterLayout(ctx) {
    const { nodes, edges, W, H } = ctx;
    const pad = 10;
    const acts = [], outs = [], inner = [];
    nodes.forEach((n, i) => (n.kind === 'act' ? acts : isOutside(n) ? outs : inner).push(i));
    const actW = acts.length ? Math.min(230, W * 0.3) : 0;
    const ring = outs.length ? Math.min(64, Math.min(W, H) * 0.12) : 0;
    const core = { x0: pad + ring, x1: W - actW - pad - ring, y0: pad + ring + 18, y1: H - pad - ring };
    const cw = Math.max(40, core.x1 - core.x0), ch = Math.max(40, core.y1 - core.y0);
    const cx = (core.x0 + core.x1) / 2, cy = (core.y0 + core.y1) / 2;

    // Groups of the selection, biggest first; their centres on an ellipse, the first on the left.
    const groups = new Map();
    for (const i of inner) { const g = nodes[i].group || ''; (groups.get(g) || groups.set(g, []).get(g)).push(i); }
    const list = [...groups.entries()].sort((a, b) => b[1].length - a[1].length || (a[0] < b[0] ? -1 : 1));
    const G = list.length;
    const k = Math.max(16, Math.min(Math.sqrt((cw * ch) / Math.max(inner.length, 1)) * 0.75, 90));
    list.forEach(([, members], gi) => {
      const a = Math.PI + (gi * 2 * Math.PI) / Math.max(G, 1);
      const gx = G > 1 ? cx + Math.cos(a) * cw * 0.28 : cx, gy = G > 1 ? cy + Math.sin(a) * ch * 0.28 : cy;
      members.sort((p, q) => nodes[q].deg - nodes[p].deg || byId(nodes[p], nodes[q]));
      members.forEach((i, j) => {
        const rr = k * 0.6 * Math.sqrt(j), ang = j * 2.399963;
        nodes[i].x = gx + Math.cos(ang) * rr;
        nodes[i].y = gy + Math.sin(ang) * rr;
      });
    });
    const inSet = new Set(inner);
    const innerEdges = edges.filter((e) => inSet.has(e.s) && inSet.has(e.t));
    const pull = groupPull(nodes, inner, (n) => n.group || '_', 0.35);
    simulate(nodes, innerEdges, inner, k, (dx, dy) => {
      pull(dx, dy);
      for (const i of inner) { dx[i] += (cx - nodes[i].x) * 0.04; dy[i] += (cy - nodes[i].y) * 0.04; }
    });
    // Fit the selection into its part of the frame (a little larger if it is small).
    if (inner.length) {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (const i of inner) { const n = nodes[i]; x0 = Math.min(x0, n.x - n.r); x1 = Math.max(x1, n.x + n.r); y0 = Math.min(y0, n.y - n.r); y1 = Math.max(y1, n.y + n.r); }
      const s = Math.min(1.6, (cw - 40) / Math.max(1, x1 - x0), (ch - 16) / Math.max(1, y1 - y0));
      const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
      for (const i of inner) { nodes[i].x = cx + (nodes[i].x - mx) * s; nodes[i].y = cy + (nodes[i].y - my) * s; }
    }
    for (const i of inner) nodes[i].pref = nodes[i].x < cx ? 'left' : 'right';

    // Outside the selection: on a ring around it, each near what it is linked to.
    if (outs.length) {
      const rx = cw / 2 + ring * 0.6, ry = ch / 2 + ring * 0.6;
      const angle = new Map();
      outs.forEach((i, j) => {
        const near = ctx.adj[i].filter((x) => inSet.has(x));
        if (!near.length) { angle.set(i, -Math.PI / 2 + (j * 2 * Math.PI) / outs.length); return; }
        const mx = near.reduce((s, x) => s + nodes[x].x, 0) / near.length, my = near.reduce((s, x) => s + nodes[x].y, 0) / near.length;
        angle.set(i, Math.atan2((my - cy) / ry, (mx - cx) / rx));
      });
      const order = [...outs].sort((a, b) => angle.get(a) - angle.get(b) || byId(nodes[a], nodes[b]));
      const A = order.map((i) => angle.get(i));
      const sep = Math.min((2 * Math.PI) / order.length, 24 / ((rx + ry) / 2));
      for (let pass = 0; pass < 60; pass++) {
        for (let j = 0; j < A.length; j++) {
          const next = j + 1 < A.length ? A[j + 1] : A[0] + 2 * Math.PI;
          const gap = next - A[j];
          if (gap < sep && A.length > 1) {
            const move = (sep - gap) / 2;
            A[j] -= move;
            if (j + 1 < A.length) A[j + 1] += move; else A[0] += move;
          }
        }
      }
      order.forEach((i, j) => {
        const n = nodes[i];
        n.x = Math.max(pad + n.r, Math.min(W - actW - pad - n.r, cx + Math.cos(A[j]) * rx));
        n.y = Math.max(pad + n.r, Math.min(H - pad - n.r, cy + Math.sin(A[j]) * ry));
        const c = Math.cos(A[j]), s = Math.sin(A[j]);
        n.pref = Math.abs(c) > 0.5 ? (c < 0 ? 'left' : 'right') : s < 0 ? 'above' : 'below';
      });
    }

    // Acts outside the codes: a column on the right, each level with what cites it.
    if (acts.length) {
      const x = W - actW + 8;
      const want = acts.map((i) => {
        const near = ctx.adj[i];
        return [i, near.length ? near.reduce((s, x2) => s + nodes[x2].y, 0) / near.length : cy];
      }).sort((a, b) => a[1] - b[1] || byId(nodes[a[0]], nodes[b[0]]));
      const top = pad + 30, bottom = H - pad;
      const gap = Math.min(26, (bottom - top) / Math.max(1, want.length - 1));
      const ys = want.map(([, y]) => Math.max(top, Math.min(bottom, y)));
      for (let pass = 0; pass < 2; pass++) {
        for (let j = 1; j < ys.length; j++) ys[j] = Math.max(ys[j], ys[j - 1] + gap);
        const over = ys.length ? ys[ys.length - 1] - bottom : 0;
        if (over > 0) for (let j = 0; j < ys.length; j++) ys[j] -= over;
        for (let j = 0; j < ys.length; j++) ys[j] = Math.max(top, ys[j]);
      }
      want.forEach(([i], j) => { const n = nodes[i]; n.x = x; n.y = ys[j]; n.pref = 'right'; n.maxW = actW - 2 * n.r - 18; });
      const name = nodes[acts[0]].group || 'Diplomas';
      ctx.groupBoxes.push({ text: name, x: x - 6, y: Math.min(...ys) - 30, w: textWidth(name.toUpperCase(), 0.98), h: 14 });
    }

    // The selection's groups, named once each, when there is more than one thing to tell apart.
    if (G >= 2 || outs.length || acts.length) for (const [name, members] of list) if (name && members.length >= 3) groupBox(ctx, name, members.map((i) => nodes[i]));
  }

  function groupBox(ctx, name, members) {
    const text = name.length > 42 ? name.slice(0, 40) + '…' : name;
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity;
    for (const n of members) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y - n.r); }
    let y1 = -Infinity;
    for (const n of members) y1 = Math.max(y1, n.y + n.r);
    const w = textWidth(text.toUpperCase(), 0.98);
    const x = Math.max(2, Math.min(ctx.W - w - 2, (x0 + x1) / 2 - w / 2));
    // Above the cluster, a little higher, or below it: wherever no node and no other name is.
    const clear = (y) => y >= 0 && y + 14 <= ctx.H
      && !ctx.nodes.some((n) => n.x + n.r > x && n.x - n.r < x + w && n.y + n.r > y && n.y - n.r < y + 14)
      && !ctx.groupBoxes.some((g) => x < g.x + g.w && x + w > g.x && y < g.y + g.h && y + 14 > g.y);
    const y = [y0 - 20, y0 - 34, y1 + 8, y0 - 48].find(clear);
    if (y != null) ctx.groupBoxes.push({ text, x, y, w, h: 14 });
  }

  // Labels that do not collide: most important first, each tries its own side, then the
  // others; past `limit`, or where it fits nowhere, a label is kept for hover and keyboard focus.
  function placeLabels(ctx, boxes, limit) {
    const { nodes, W, H, f, opts } = ctx;
    const hit = (b) => boxes.some((o) => b.x < o.x + o.w && b.x + b.w > o.x && b.y < o.y + o.h && b.y + b.h > o.y);
    const dots = nodes.map((n) => ({ x: n.x - n.r, y: n.y - n.r, w: 2 * n.r, h: 2 * n.r, n }));
    // The focus, sections, acts and repealed articles always try for a label; the rest by links.
    const rank = (n, i) => (i === f ? 0 : n.kind === 'section' ? 1 : n.kind === 'act' || n.status === 'revoked' ? 2 : isOutside(n) ? 4 : 3);
    const order = nodes.map((n, i) => i).sort((a, b) => rank(nodes[a], a) - rank(nodes[b], b) || nodes[b].deg - nodes[a].deg || byId(nodes[a], nodes[b]));
    let placed = 0, missed = 0;
    for (const i of order) {
      const n = nodes[i];
      n.text = labelOf(n, opts);
      if (n.maxW) while (n.text.length > 6 && textWidth(n.text) > n.maxW) n.text = n.text.slice(0, -3).trimEnd() + '…';
      const w = textWidth(n.text) + 2, h = 14;
      const spots = {
        right: { x: n.x + n.r + 4, y: n.y - h / 2, w, h, anchor: 'start' },
        left: { x: n.x - n.r - 4 - w, y: n.y - h / 2, w, h, anchor: 'end' },
        above: { x: n.x - w / 2, y: n.y - n.r - 3 - h, w, h, anchor: 'middle' },
        below: { x: n.x - w / 2, y: n.y + n.r + 3, w, h, anchor: 'middle' },
      };
      const first = n.pref || 'right';
      const tries = [first, ...['right', 'left', 'above', 'below'].filter((s) => s !== first)].map((s) => spots[s]);
      const inside = tries.filter((b) => b.x >= 2 && b.x + b.w <= W - 2 && b.y >= 0 && b.y + b.h <= H);
      n.box = null;
      n.alt = inside[0] || tries[0];
      const must = rank(n, i) < 3;
      if (!must && placed >= limit) { missed++; continue; }
      for (const b of inside) {
        if (hit(b) || dots.some((d) => d.n !== n && b.x < d.x + d.w && b.x + b.w > d.x && b.y < d.y + d.h && b.y + b.h > d.y)) continue;
        boxes.push(b);
        n.box = b;
        if (!must) placed++;
        break;
      }
      if (!n.box) missed++;
    }
    return missed;
  }

  function labelOf(n, opts) {
    const text = opts.code && n.code === opts.code && n.short ? n.short : n.label || n.id;
    return n.kind === 'act' ? text + ' ↗' : text;
  }

  // ---- drawing ------------------------------------------------------------------------------

  let serial = 0;
  function el(tag, attrs, parent) {
    const x = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) x.setAttribute(k, v);
    if (parent) parent.appendChild(x);
    return x;
  }

  function edgeClass(e, nodes) {
    if (e.status === 'revoked' || e.status === 'missing') return e.status;
    const a = nodes[e.s].code, b = nodes[e.t].code;
    return a && b && a !== b ? 'x' : 'ok';
  }

  // The path from the edge of one circle to just short of the other, bent when both directions exist.
  function edgePath(e, nodes, both) {
    const a = nodes[e.s], b = nodes[e.t];
    let ex = b.x - a.x, ey = b.y - a.y;
    const d = Math.sqrt(ex * ex + ey * ey) || 1;
    ex /= d; ey /= d;
    const bend = both ? Math.min(18, d * 0.18) : 0;
    const mx = (a.x + b.x) / 2 - ey * bend, my = (a.y + b.y) / 2 + ex * bend;
    const from = towards(a, mx, my, a.r + 1.5);
    const to = towards(b, mx, my, b.r + 2.5);
    return bend ? `M${from[0]},${from[1]} Q${mx.toFixed(1)},${my.toFixed(1)} ${to[0]},${to[1]}` : `M${from[0]},${from[1]} L${to[0]},${to[1]}`;
  }
  function towards(n, x, y, dist) {
    const ex = x - n.x, ey = y - n.y;
    const d = Math.sqrt(ex * ex + ey * ey) || 1;
    return [+(n.x + ex / d * dist).toFixed(1), +(n.y + ey / d * dist).toFixed(1)];
  }

  // The legend, in words, of what this drawing has beyond plain articles and citations; the
  // same words as on the map page.
  function legend(L) {
    const has = (k) => L.edges.some((e) => edgeClass(e, L.nodes) === k);
    const nodeHas = (p) => L.nodes.some(p);
    const outsideName = L.nodes.some((n) => isOutside(n) && n.group === OUTSIDE_GROUP) ? 'fora desta matéria' : 'fora desta seleção';
    const items = [
      [has('x'), '<i class="pg-k ln x"></i>entre códigos'],
      [has('revoked'), '<i class="pg-k ln revoked"></i>remissão para norma revogada'],
      [has('missing'), '<i class="pg-k ln missing"></i>para divisão que não existe'],
      [nodeHas((n) => n.kind !== 'act' && n.status === 'revoked'), '<i class="pg-k dot revoked"></i>artigo revogado'],
      [nodeHas((n) => n.kind === 'act'), '<i class="pg-k sq"></i>diploma fora dos códigos (abre no DRE)'],
      [nodeHas(isOutside), `<i class="pg-k dot outside"></i>${outsideName}`],
    ].filter(([on]) => on).map(([, html]) => `<span>${html}</span>`);
    if (items.length) items.unshift('<span><i class="pg-k ln"></i>remissão, no sentido da seta</span>');
    if (L.unlabeled) items.push(`<span class="pg-quiet">${L.unlabeled} sem rótulo: passe o cursor ou use as setas</span>`);
    if (!items.length) return null;
    const p = doc.createElement('p');
    p.className = 'pg-legend';
    p.innerHTML = items.join('');
    return p;
  }

  function mount(host, data, opts = {}) {
    if (!host || !data || !Array.isArray(data.nodes) || !data.nodes.length) return null;
    const width = Math.max(260, Math.round(host.clientWidth || opts.width || 640));
    const height = opts.height || +host.dataset.height || 360;
    const L = layout(data, { ...opts, width, height });
    const V = L.view;
    const id = 'pg' + (++serial);
    host.classList.add('pg-host');
    host.textContent = '';

    const svg = el('svg', { class: 'pg', viewBox: `${V.x} ${V.y.toFixed(1)} ${V.w.toFixed(1)} ${V.h.toFixed(1)}`, width: '100%', height: L.pixelHeight, role: 'group', 'aria-label': opts.label || 'Grafo de remissões' }, host);
    const defs = el('defs', {}, svg);
    for (const kind of ['ok', 'x', 'revoked', 'missing', 'hl']) {
      const m = el('marker', { id: `${id}-${kind}`, class: `pg-m ${kind}`, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, markerUnits: 'userSpaceOnUse', orient: 'auto' }, defs);
      el('path', { d: 'M0,1 L10,5 L0,9 z' }, m);
    }
    for (const g of L.groups) {
      const t = el('text', { class: 'pg-g', x: g.x.toFixed(1), y: (g.y + 10.5).toFixed(1), 'aria-hidden': 'true' }, svg);
      t.textContent = g.text;
    }
    const gEdges = el('g', { class: 'pg-edges' }, svg);
    const gNodes = el('g', { class: 'pg-nodes' }, svg);
    const pairs = new Set(L.edges.map((e) => e.s + '>' + e.t));

    const paths = L.edges.map((e) => {
      const cls = edgeClass(e, L.nodes);
      const p = el('path', { class: `pg-e ${cls}`, 'stroke-width': (0.9 + Math.min(Math.log2(e.n || 1), 3) * 0.45).toFixed(2), 'marker-end': `url(#${id}-${cls})` }, gEdges);
      p._cls = cls;
      p._both = pairs.has(e.t + '>' + e.s);
      return p;
    });

    const counts = L.nodes.map(() => ({ cites: 0, cited: 0 }));
    for (const e of L.edges) { counts[e.s].cites++; counts[e.t].cited++; }

    const items = L.nodes.map((n, i) => {
      const href = resolve(n.href);
      const out = isOutside(n) ? ' outside' : '';
      const a = el(href ? 'a' : 'g', { class: `pg-n ${n.kind || 'article'} ${n.status || 'in_force'}${out}${i === L.focus ? ' focus' : ''}`, tabindex: '-1' }, gNodes);
      if (href) a.setAttribute('href', href);
      const words = [n.label || n.id, n.sub, STATUS_PT[n.status] && n.status !== 'in_force' && n.kind !== 'act' ? STATUS_PT[n.status] : '', n.kind === 'act' ? 'no Diário da República' : ''].filter(Boolean);
      a.setAttribute('aria-label', words.join(', '));
      if (n.kind === 'act') el('rect', { x: -n.r, y: -n.r, width: 2 * n.r, height: 2 * n.r, rx: 1.5 }, a);
      else el('circle', { r: n.r }, a);
      if (i === L.focus) el('circle', { class: 'pg-ring', r: n.r + 4 }, a);
      const b = n.box || n.alt;
      if (b) {
        const tx = b.anchor === 'start' ? b.x - n.x : b.anchor === 'end' ? b.x + b.w - n.x : b.x + b.w / 2 - n.x;
        const t = el('text', { class: n.box ? null : 'pg-alt', x: tx.toFixed(1), y: (b.y + 10.5 - n.y).toFixed(1), 'text-anchor': b.anchor }, a);
        t.textContent = n.text;
      }
      return a;
    });

    // Draw at final positions, or move there from where the nodes were (opts.from, in pixels of
    // the host) or from the focus.
    function frame(t) {
      const ease = 1 - Math.pow(1 - t, 3);
      const P = L.nodes.map((n, i) => ({ x: start[i][0] + (n.x - start[i][0]) * ease, y: start[i][1] + (n.y - start[i][1]) * ease, r: n.r }));
      P.forEach((p, i) => items[i].setAttribute('transform', `translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`));
      L.edges.forEach((e, k) => paths[k].setAttribute('d', edgePath(e, P, paths[k]._both)));
    }
    const fx = L.focus >= 0 ? L.nodes[L.focus].x : V.w / 2, fy = L.focus >= 0 ? L.nodes[L.focus].y : V.y + V.h / 2;
    const start = L.nodes.map((n) => {
      const from = opts.from && opts.from[n.id];
      return from ? [from[0] / L.z + V.x, from[1] / L.z + V.y] : [fx + (n.x - fx) * 0.15, fy + (n.y - fy) * 0.15];
    });
    if (reduced || opts.animate === false || typeof requestAnimationFrame === 'undefined') frame(1);
    else {
      const t0 = performance.now();
      const dur = opts.from ? 650 : 520;
      const step = (now) => { const t = Math.min(1, (now - t0) / dur); frame(t); if (t < 1) requestAnimationFrame(step); };
      frame(0);
      requestAnimationFrame(step);
    }

    // Hover or keyboard focus: the node, its links and its neighbours stand out, with their
    // labels; a card says what it is.
    const card = doc.createElement('div');
    card.className = 'pg-card';
    card.hidden = true;
    host.appendChild(card);
    const key = opts.legend === false ? null : legend(L);
    if (key) host.appendChild(key);
    const neighbours = L.nodes.map(() => new Set());
    L.edges.forEach((e) => { neighbours[e.s].add(e.t); neighbours[e.t].add(e.s); });
    function highlight(i) {
      svg.classList.toggle('pg-hl', i != null);
      items.forEach((a, j) => a.classList.toggle('on', i != null && (j === i || neighbours[i].has(j))));
      paths.forEach((p, k) => {
        const on = i != null && (L.edges[k].s === i || L.edges[k].t === i);
        p.classList.toggle('on', on);
        p.setAttribute('marker-end', `url(#${id}-${on && p._cls === 'ok' ? 'hl' : p._cls})`);
      });
      if (i == null) { card.hidden = true; return; }
      const n = L.nodes[i];
      const cites = n.cites != null ? n.cites : counts[i].cites, cited = n.cited != null ? n.cited : counts[i].cited;
      const line = n.kind === 'act' ? 'Diploma fora dos códigos · abre no DRE' : n.kind === 'section' ? '' : `remete para ${cites} · citado por ${cited}`;
      const state = n.kind !== 'act' && n.status && n.status !== 'in_force' && n.status !== 'outside' ? `<span class="pg-bad">${esc(STATUS_PT[n.status] || n.status)}</span>` : '';
      card.innerHTML = `<b>${esc(n.label || n.id)}</b>${n.sub ? `<span>${esc(n.sub)}</span>` : ''}<small>${esc(line)}${state ? ' · ' + state : ''}</small>`;
      card.hidden = false;
      const box = svg.getBoundingClientRect();
      const s = box.width / V.w;
      const px = (n.x - V.x) * s, py = (n.y - V.y) * s;
      const cw = Math.min(260, box.width - 16);
      card.style.maxWidth = cw + 'px';
      let left = px + 14;
      if (left + cw > box.width - 8) left = Math.max(8, px - cw - 14);
      card.style.left = left + 'px';
      card.style.top = Math.max(4, Math.min(py - 10, L.pixelHeight - 70)) + 'px';
    }
    items.forEach((a, i) => {
      a.addEventListener('mouseenter', () => highlight(i));
      a.addEventListener('mouseleave', () => highlight(null));
      a.addEventListener('focus', () => highlight(i));
      a.addEventListener('blur', () => highlight(null));
      a.addEventListener('click', (ev) => {
        if (opts.onSelect && opts.onSelect(L.nodes[i], ev) === true) ev.preventDefault();
      });
    });

    // One tab stop for the whole graph; arrow keys move to the nearest node in that direction.
    let current = L.focus >= 0 ? L.focus : L.nodes.reduce((b, n, i) => (n.deg > L.nodes[b].deg ? i : b), 0);
    items[current].setAttribute('tabindex', '0');
    svg.addEventListener('keydown', (ev) => {
      const dir = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[ev.key];
      if (!dir) { if (ev.key === 'Escape') items[current].blur(); return; }
      ev.preventDefault();
      const c = L.nodes[current];
      let best = -1, score = Infinity;
      L.nodes.forEach((n, i) => {
        const ex = n.x - c.x, ey = n.y - c.y;
        const along = ex * dir[0] + ey * dir[1];
        if (i === current || along <= 1) return;
        const across = Math.abs(ex * dir[1] - ey * dir[0]);
        const sc = along + across * 2;
        if (sc < score) { score = sc; best = i; }
      });
      if (best >= 0) {
        items[current].setAttribute('tabindex', '-1');
        current = best;
        items[current].setAttribute('tabindex', '0');
        items[current].focus();
      }
    });

    return { svg, layout: L, height: L.pixelHeight, highlight, destroy() { host.textContent = ''; } };
  }

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // ---- an article's neighbourhood, from the per-code file --------------------------------

  const files = new Map();
  function codeFile(code) {
    if (!files.has(code)) files.set(code, fetch(`${base}data/graph/${encodeURIComponent(code)}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }));
    return files.get(code);
  }

  const MAX_NEIGHBOURS = 36;
  function neighbourhood(file, focus, code) {
    const touching = file.edges.filter((e) => e[0] === focus || e[1] === focus);
    const degree = new Map();
    for (const e of file.edges) for (const x of [e[0], e[1]]) degree.set(x, (degree.get(x) || 0) + 1);
    let near = [...new Set(touching.map((e) => (e[0] === focus ? e[1] : e[0])))];
    const total = near.length;
    near.sort((a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1));
    near = near.slice(0, MAX_NEIGHBOURS);
    const keep = new Set([focus, ...near]);
    const cites = new Map(), cited = new Map();
    for (const e of file.edges) { cites.set(e[0], (cites.get(e[0]) || 0) + 1); cited.set(e[1], (cited.get(e[1]) || 0) + 1); }
    const nodes = [...keep].map((id) => {
      const [short, sub, status] = file.nodes[id] || [id, '', 'in_force'];
      const slug = id.split('/')[0];
      const own = slug === code;
      return { id, label: `${slug.toUpperCase()} ${short}`, short, sub, status, kind: 'article', code: slug, href: `${id.split('/').map(encodeURIComponent).join('/')}.html`, cites: own ? cites.get(id) || 0 : undefined, cited: own ? cited.get(id) || 0 : undefined };
    });
    const edges = file.edges.filter((e) => keep.has(e[0]) && keep.has(e[1])).map((e) => ({ source: e[0], target: e[1], status: e[2], n: e[3] }));
    return { data: { nodes, edges }, total, shown: near.length };
  }

  function heightFor(data, focus) {
    let left = 0, right = 0;
    for (const e of data.edges) { if (e.target === focus) left++; if (e.source === focus) right++; }
    return Math.round(Math.min(440, Math.max(220, 80 + 20 * Math.max(left, right))));
  }

  // ---- mounting ---------------------------------------------------------------------------

  function whenVisible(node, fn) {
    if (typeof IntersectionObserver === 'undefined') { fn(); return; }
    const io = new IntersectionObserver((entries) => {
      if (entries.some((x) => x.isIntersecting)) { io.disconnect(); fn(); }
    }, { rootMargin: '200px 0px' });
    io.observe(node);
  }

  function failed(host) {
    host.innerHTML = '<p class="meta">Não foi possível carregar o grafo.</p>';
  }

  function auto() {
    for (const host of doc.querySelectorAll('.pgraph[data-graph]')) {
      host.style.minHeight = Math.min(+host.dataset.height || 360, 300) + 'px';
      whenVisible(host, () => fetch(base + 'data/' + host.dataset.graph)
        .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then((data) => { mount(host, data, { focus: host.dataset.focus || null, height: +host.dataset.height || 360, code: host.dataset.code || null, label: host.getAttribute('aria-label') || undefined }); host.style.minHeight = ''; })
        .catch(() => failed(host)));
    }
    for (const host of doc.querySelectorAll('.pgraph-article[data-id]')) {
      const focus = host.dataset.id, code = host.dataset.code;
      host.style.minHeight = '200px';
      whenVisible(host, () => codeFile(code).then((file) => {
        const { data, total, shown } = neighbourhood(file, focus, code);
        const label = host.getAttribute('aria-label');
        const graph = mount(host, data, { focus, code, height: heightFor(data, focus), label });
        host.style.minHeight = '';
        if (graph && shown < total) {
          const note = doc.createElement('p');
          note.className = 'meta pg-more';
          note.textContent = `Mostra os ${shown} artigos mais ligados de ${total}; a lista completa está acima.`;
          host.appendChild(note);
        }
      }).catch(() => failed(host)));
    }
  }

  const api = { mount, layout, neighbourhood };
  if (typeof window !== 'undefined') window.PortalGraph = api;
  if (doc && doc.querySelectorAll) {
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', auto);
    else auto();
  }
})();
