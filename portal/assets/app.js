// Search box and citation previews. No dependencies; the data is static JSON next to the pages.
(() => {
  const base = document.querySelector('meta[name="portal-base"]').content;
  const fold = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  // ---- what a query names: shared by this box and the command palette (palette.js) --------
  // An article ("art. 1937 CC", "1937.º do Código Civil", "10-A cirs"), a code, words, or an act
  // outside the nine codes ("art. 9 NRAU", "Lei n.º 6/2006"): that one is never sent to a code
  // article with the same number, it goes to Diplomas.
  let data = null;
  let loading = null;
  function load() {
    loading ||= Promise.all([
      fetch(base + 'data/search.json').then((r) => r.json()),
      fetch(base + 'data/codes.json').then((r) => r.json()),
      // Acronyms and names of acts outside the codes (features/tools.py); optional.
      fetch(base + 'data/outside.json').then((r) => (r.ok ? r.json() : { acts: [] })).catch(() => ({ acts: [] })),
    ]).then(([index, codes, outside]) => {
      const aliases = [];
      for (const [slug, c] of Object.entries(codes)) for (const a of [...c.aliases, c.name]) aliases.push([fold(a), slug]);
      aliases.sort((x, y) => y[0].length - x[0].length);
      const acts = [];
      for (const [label, q, ...names] of outside.acts || []) for (const n of names) acts.push([fold(n), label, q]);
      acts.sort((x, y) => y[0].length - x[0].length);
      // The instrument of each code, as an act number reads it: 'lei 7/2009' is the Código do Trabalho.
      const own = {};
      for (const [slug, c] of Object.entries(codes)) {
        const m = /^pt\/(lei|dec-lei)\/([^/]+)\/(\d{4})$/.exec(c.id || '');
        if (m) own[`${m[1] === 'dec-lei' ? 'decreto-lei' : 'lei'} ${m[2]}/${m[3]}`] = slug;
      }
      data = {
        index: index.map((r) => ({ slug: r[0], key: r[1], label: r[2], epi: r[3], status: r[4], main: r[5] !== 0, text: fold(r[2] + ' ' + r[3]), head: fold(r[3]) })),
        codes, aliases, acts, own,
      };
      return data;
    }).catch((err) => { loading = null; throw err; });
    return loading;
  }

  const fullYear = (y) => (y.length === 2 ? (+y > 30 ? '19' : '20') + y : y);
  const ACT = /(^|[^a-z0-9])(decreto[\s-]+lei|d\.?\s?-?l\.?|lei\s+organica|lei|portaria|decreto\s+regulamentar|decreto)\s*(?:n\.?\s*[ºo°]?\s*)?(\d{1,5}(?:-[a-z])?)\s*\/\s*(\d{2,4})(?![0-9])/;

  function parse(q) {
    const folded = fold(q);
    // fold() keeps the length for Portuguese text, so a span found in it can be cut from q.
    const same = folded.length === q.length;
    let s = ' ' + folded + ' ';
    let raw = ' ' + (same ? q : folded) + ' ';
    const cut = (i, j) => { s = s.slice(0, i) + ' '.repeat(j - i) + s.slice(j); raw = raw.slice(0, i) + ' '.repeat(j - i) + raw.slice(j); };
    let code = null;
    let outside = null;
    // An act by number: one of the codes' own instruments, or an act outside them.
    const a = ACT.exec(s);
    if (a) {
      const kind = /^d|^decreto[\s-]+lei/.test(a[2]) && !/^decreto\s+regulamentar|^decreto$/.test(a[2]) ? 'decreto-lei' : a[2].replace(/\s+/g, ' ');
      const at = a.index + a[1].length;
      const slug = data.own[`${kind} ${a[3]}/${fullYear(a[4])}`] || data.own[`${kind} ${a[3]}/${a[4]}`];
      const text = raw.slice(at, a.index + a[0].length).trim();
      if (slug) code = slug; else outside = { label: text, q: text };
      cut(at, a.index + a[0].length);
    }
    // An act outside the codes by acronym or name (NRAU, Código das Sociedades Comerciais),
    // looked for before the codes' own aliases: "Código do Registo Civil" is not "civil".
    if (!outside) {
      for (const [name, label, aq] of data.acts) {
        const m = new RegExp('(^|[^a-z0-9])' + reEsc(name) + '(?=$|[^a-z0-9])').exec(s);
        if (m) { outside = { label, q: aq }; cut(m.index + m[1].length, m.index + m[0].length); break; }
      }
    }
    if (!code) {
      for (const [alias, slug] of data.aliases) {
        const m = new RegExp('(^|[^a-z0-9])' + reEsc(alias) + '(?=$|[^a-z0-9])').exec(s);
        if (m) { code = slug; cut(m.index + m[1].length, m.index + m[0].length); break; }
      }
    }
    const t = s.replace(/(\d)\.(\d{3})(?!\d)/g, '$1$2'); // 1.069 -> 1069
    // "n.º 2 do artigo 1074.º": the number after "artigo" is the article; else the first number.
    const m = t.match(/art(?:igo)?s?\.?\s*º?\s*(\d{1,4})\s*\.?\s*[ºo°]?\s*(?:-\s*([a-z])(?![a-z]))?(?![0-9])/) || t.match(/(?:^|[^a-z0-9])(\d{1,4})\s*\.?\s*[ºo°]?\s*(?:-\s*([a-z])(?![a-z]))?(?![0-9])/);
    const key = m ? m[1] + (m[2] ? '-' + m[2].toUpperCase() : '') : null;
    const words = m ? [] : t.replace(/\b(do|da|de|dos|das|o|a|e|artigo|art)\b/g, ' ').split(/\s+/).filter((w) => w.length > 2);
    // What is left of the query as typed, for the full-text search.
    const rest = raw.replace(/\s+/g, ' ').replace(/^[\s,.;:–-]+|[\s,.;:–-]+$/g, '').replace(/^(?:(?:d[oa]s?|n[oa]s?|em|o|a)\s+)+|(?:\s+(?:d[oa]s?|n[oa]s?|em|o|a))+$/i, '').trim();
    return { code, key, words, outside, rest };
  }

  // Articles the query names; the code's own articles before the approving decree's, in force
  // before repealed, and a heading that starts with the word before one that only contains it.
  function articles(p) {
    if (p.outside && !p.code) return [];
    let hits = [];
    if (p.key) hits = data.index.filter((r) => r.key === p.key && (!p.code || r.slug === p.code));
    else if (p.words.length) hits = data.index.filter((r) => (!p.code || r.slug === p.code) && p.words.every((w) => r.text.includes(w)));
    const first = p.key ? '' : p.words[0] || '';
    const order = Object.keys(data.codes);
    const rank = (r) => (r.main ? 0 : 4) + (r.status === 'in_force' ? 0 : 2) + (first && !r.head.startsWith(first) ? 1 : 0);
    return hits.sort((x, y) => rank(x) - rank(y) || order.indexOf(x.slug) - order.indexOf(y.slug));
  }

  // The other ways out of a query: the code's contents, Diplomas, the full-text search.
  function extras(p, hits) {
    const out = [];
    if (p.outside) out.push({ kind: 'outside', title: `Fora dos códigos: procurar «${p.outside.label}» em Diplomas`, href: `${base}diplomas.html?${new URLSearchParams({ q: p.outside.q })}` });
    if (p.code && !p.key && !p.words.length) out.push({ kind: 'code', title: data.codes[p.code].name, sub: 'índice', href: `${base}${p.code}/index.html` });
    // An article number with hits needs no text search; words always get one.
    if (p.rest && !(p.key && (hits.length || p.outside))) {
      const params = new URLSearchParams({ q: p.rest });
      if (p.code) params.set('c', p.code);
      out.push({ kind: 'text', title: `Pesquisar «${p.rest}» no texto`, sub: p.code ? data.codes[p.code].name : 'todos os códigos', href: `${base}pesquisa.html?${params}` });
    }
    return out;
  }

  const articleHref = (r) => `${base}${r.slug}/${encodeURIComponent(r.key)}.html`;
  window.portalQuery = { load, parse, articles, extras, articleHref, fold };

  function wire(form) {
    const input = form.querySelector('input');
    const list = form.querySelector('.hits');
    let sel = -1;
    const links = () => [...list.querySelectorAll('a')];
    const mark = () => links().forEach((a, i) => { a.setAttribute('role', 'option'); a.id = `${list.id}-${i}`; a.setAttribute('aria-selected', i === sel ? 'true' : 'false'); if (i === sel) input.setAttribute('aria-activedescendant', a.id); });
    async function show() {
      const q = input.value.trim();
      if (!q) { list.hidden = true; return; }
      try { await load(); } catch (_) { return; }
      if (input.value.trim() !== q) return; // a newer keystroke will show
      const p = parse(q);
      const hits = articles(p).slice(0, 12);
      // The outside act first: a code article with the same number is not what was asked.
      const more = extras(p, hits);
      const out = more.filter((x) => x.kind === 'outside');
      const rest = more.filter((x) => x.kind !== 'outside');
      const row = (x) => `<li><a href="${esc(x.href)}" class="hit-${x.kind}">${esc(x.title)}${x.sub ? ` <span>${esc(x.sub)}</span>` : ''}</a></li>`;
      const html = out.map(row).join('')
        + hits.map((r) => `<li><a href="${articleHref(r)}"><b>${r.slug.toUpperCase()}</b> ${esc(r.label)} <span>${esc(r.epi)}${r.status === 'in_force' ? '' : ' · revogado'}</span></a></li>`).join('')
        + rest.map(row).join('');
      sel = html ? 0 : -1;
      list.innerHTML = html || '<li class="empty">Nada encontrado</li>';
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      mark();
    }
    input.addEventListener('input', show);
    input.addEventListener('focus', () => { load().catch(() => {}); if (input.value) show(); });
    input.addEventListener('keydown', (ev) => {
      const n = links().length;
      if (ev.key === 'ArrowDown' && n) { sel = (sel + 1) % n; mark(); ev.preventDefault(); }
      if (ev.key === 'ArrowUp' && n) { sel = (sel - 1 + n) % n; mark(); ev.preventDefault(); }
      if (ev.key === 'Escape') { list.hidden = true; input.setAttribute('aria-expanded', 'false'); }
    });
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      await show();
      const target = links()[Math.max(sel, 0)];
      if (target) location.href = target.href;
    });
    document.addEventListener('click', (ev) => { if (!form.contains(ev.target)) list.hidden = true; });
    return { input, show };
  }

  const forms = [...document.querySelectorAll('form.find')].map(wire);
  // ?q= belongs to the home page's big box (where the top bar's form lands without script);
  // other pages (diplomas.html, pesquisa.html) read their own ?q=.
  const q = new URLSearchParams(location.search).get('q');
  const big = document.querySelector('form.find.big');
  if (q && big) {
    const main = forms[[...document.querySelectorAll('form.find')].indexOf(big)];
    main.input.value = q;
    main.show();
  }
  document.addEventListener('keydown', (ev) => {
    if (ev.key === '/' && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      ev.preventDefault();
      forms[forms.length - 1].input.focus();
    }
  });

  // Preview of the cited unit on hover or keyboard focus.
  let pop = null;
  function open(ev) {
    const a = ev.currentTarget;
    const [head, ...rest] = a.dataset.p.split('\n');
    pop = document.createElement('div');
    pop.className = 'pop';
    pop.setAttribute('role', 'tooltip');
    pop.innerHTML = `<b>${esc(head)}</b>${esc(rest.join('\n'))}`;
    document.body.appendChild(pop);
    const r = a.getBoundingClientRect();
    const w = Math.min(380, document.documentElement.clientWidth - 24);
    pop.style.maxWidth = w + 'px';
    const left = Math.min(Math.max(12, r.left + window.scrollX), window.scrollX + document.documentElement.clientWidth - w - 12);
    pop.style.left = left + 'px';
    pop.style.top = r.bottom + window.scrollY + 8 + 'px';
  }
  function close() { if (pop) { pop.remove(); pop = null; } }
  for (const a of document.querySelectorAll(".ref[data-p]")) {
    a.addEventListener('mouseenter', open);
    a.addEventListener('focus', open);
    a.addEventListener('mouseleave', close);
    a.addEventListener('blur', close);
  }
})();
