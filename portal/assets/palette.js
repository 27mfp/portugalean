// Command palette: Ctrl-K / ⌘K (or "/" when not typing) on every page. Jump to an article
// ("1083 cc"), a code, a page, or run a full-text search. The data is the static JSON the site
// already has (search.json, codes.json) plus palette.json; it is fetched on first use.
(() => {
  const base = (document.querySelector('meta[name="portal-base"]') || {}).content || '';
  const fold = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

  // The query is read by the top bar's own parser (app.js, window.portalQuery), so the box
  // and the palette agree on what "1083 cc", "art. 9 NRAU" or "Lei n.º 6/2006" mean.
  const Q = () => window.portalQuery;
  let data = null;
  let loading = null;
  function load() {
    loading ||= Promise.all([Q().load(), fetch(base + 'data/palette.json').then((r) => r.json())])
      .then(([shared, extra]) => {
        data = { ...shared, pages: extra.pages.map(([href, title, line]) => ({ href, title, line, f: fold(title + ' ' + line) })) };
      })
      .catch(() => { loading = null; });
    return loading;
  }

  function results(q) {
    const out = [];
    const page = (p) => ({ kind: 'Página', title: p.title, sub: p.line, href: base + p.href });
    const codeItem = (slug) => ({ kind: 'Código', title: data.codes[slug].name, sub: 'índice', href: `${base}${slug}/index.html` });
    if (!q.trim()) {
      return [...data.pages.map(page), ...Object.keys(data.codes).map(codeItem)];
    }
    const p = Q().parse(q);
    const hits = Q().articles(p);
    const extras = Q().extras(p, hits);
    const item = (r) => ({ kind: r.slug.toUpperCase(), title: r.label, sub: r.epi + (r.status === 'in_force' ? '' : ' · revogado'), href: Q().articleHref(r) });
    const KIND = { outside: 'Diplomas', code: 'Código', text: 'Texto' };
    const extra = (x) => ({ kind: KIND[x.kind], title: x.title, sub: x.sub || '', href: x.href });
    // An act outside the codes first: a code article with the same number is not what was asked.
    for (const x of extras) if (x.kind === 'outside') out.push(extra(x));
    for (const x of extras) if (x.kind === 'code') out.push(extra(x));
    if (p.key) for (const r of hits.slice(0, 9)) out.push(item(r));
    if (!p.key && p.words.length) {
      for (const pg of data.pages) if (p.words.every((w) => new RegExp('(^|[^a-z0-9])' + reEsc(w)).test(pg.f))) out.push(page(pg));
      if (!p.code) for (const slug of Object.keys(data.codes)) if (p.words.every((w) => fold(data.codes[slug].name).includes(w))) out.push(codeItem(slug));
      for (const r of hits.slice(0, 6)) out.push(item(r));
    }
    // Always offered last: the words in the text of every article.
    for (const x of extras) if (x.kind === 'text') out.push(extra(x));
    return out;
  }

  // ---- the dialog --------------------------------------------------------------------------
  let back = null;
  let box = null;
  let input = null;
  let list = null;
  let sel = 0;
  let items = [];
  let lastFocus = null;

  function build() {
    back = document.createElement('div');
    back.className = 'pal-back';
    back.hidden = true;
    back.innerHTML = `<div class="pal" role="dialog" aria-modal="true" aria-label="Ir para">
  <label class="sr" for="pal-q">Ir para um artigo, código ou página, ou pesquisar no texto</label>
  <input id="pal-q" type="text" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list" placeholder="Artigo (1083 cc), código, página ou palavras">
  <ul id="pal-list" class="pal-list" role="listbox" aria-label="Resultados"></ul>
  <p class="pal-help" aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> mover · <kbd>Enter</kbd> abrir · <kbd>Esc</kbd> fechar</p>
</div>`;
    document.body.appendChild(back);
    box = back.firstElementChild;
    input = back.querySelector('input');
    list = back.querySelector('ul');
    back.addEventListener('mousedown', (ev) => { if (ev.target === back) close(); });
    input.addEventListener('input', show);
    input.addEventListener('keydown', (ev) => {
      const n = items.length;
      if (ev.key === 'ArrowDown' && n) { sel = (sel + 1) % n; mark(); ev.preventDefault(); }
      else if (ev.key === 'ArrowUp' && n) { sel = (sel - 1 + n) % n; mark(); ev.preventDefault(); }
      else if (ev.key === 'Enter') { ev.preventDefault(); go(ev.metaKey || ev.ctrlKey); }
      else if (ev.key === 'Escape') { ev.preventDefault(); close(); }
      else if (ev.key === 'Tab') ev.preventDefault(); // the dialog holds one control: keep focus in it
    });
    list.addEventListener('mousemove', (ev) => {
      const a = ev.target.closest('a');
      if (a && +a.dataset.i !== sel) { sel = +a.dataset.i; mark(); }
    });
  }

  function mark() {
    const links = [...list.querySelectorAll('a')];
    links.forEach((a, i) => a.setAttribute('aria-selected', i === sel ? 'true' : 'false'));
    if (links[sel]) { input.setAttribute('aria-activedescendant', links[sel].id); links[sel].scrollIntoView({ block: 'nearest' }); } else input.removeAttribute('aria-activedescendant');
  }

  async function show() {
    if (!data) {
      list.innerHTML = '<li class="pal-empty">A carregar…</li>';
      await load();
      if (!data) { list.innerHTML = '<li class="pal-empty">Não foi possível ler os dados do site.</li>'; return; }
    }
    items = results(input.value);
    sel = 0;
    list.innerHTML = items.length
      ? items.map((it, i) => `<li role="presentation"><a id="pal-${i}" data-i="${i}" role="option" href="${esc(it.href)}"><span class="pal-kind">${esc(it.kind)}</span><span class="pal-title">${esc(it.title)}</span>${it.sub ? `<span class="pal-sub">${esc(it.sub)}</span>` : ''}</a></li>`).join('')
      : '<li class="pal-empty">Nada encontrado</li>';
    mark();
  }

  function go(newTab) {
    const it = items[sel];
    if (!it) return;
    if (newTab) window.open(it.href, '_blank', 'noopener');
    else location.href = it.href;
  }

  function open() {
    if (!back) build();
    if (!back.hidden) { input.select(); return; }
    lastFocus = document.activeElement;
    back.hidden = false;
    document.documentElement.classList.add('pal-on');
    input.value = '';
    input.focus();
    show();
  }
  function close() {
    if (!back || back.hidden) return;
    back.hidden = true;
    document.documentElement.classList.remove('pal-on');
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  }

  const typing = (el) => !!el && (/^(input|textarea|select)$/i.test(el.tagName) || el.isContentEditable);
  // Registered on window in the capture phase, so that "/" opens the palette before the top
  // bar's own "/" handler (app.js) runs; that handler only focused the search box, and the
  // palette finds the same articles and more.
  window.addEventListener('keydown', (ev) => {
    if ((ev.key === 'k' || ev.key === 'K') && (mac ? ev.metaKey : ev.ctrlKey) && !ev.altKey && !ev.shiftKey) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      if (back && !back.hidden) close(); else open();
    } else if (ev.key === '/' && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !typing(document.activeElement) && !(back && !back.hidden)) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      open();
    }
  }, true);

  // A visible way in, for those who do not know the shortcut (wide screens: on a phone the
  // search box in the top bar does the same).
  const top = document.querySelector('header.top');
  if (top) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'pal-open';
    b.setAttribute('aria-label', `Ir para… (${mac ? '⌘K' : 'Ctrl+K'})`);
    b.innerHTML = `<kbd>${mac ? '⌘' : 'Ctrl'}</kbd><kbd>K</kbd>`;
    b.addEventListener('click', open);
    top.appendChild(b);
  }

  window.portalPalette = { open, close, results: (q) => (data ? results(q) : []), load };
})();
