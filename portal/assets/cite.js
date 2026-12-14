// Citation and link of the article and of each número / alínea, in Portuguese legal style:
// "artigo 1083.º, n.º 2, alínea a), do Código Civil". The parts are computed at build time
// (portal/features/tools.py, cite_data); this file only joins them, the way citation() does.
(() => {
  const bar = document.querySelector('[data-cite]');
  if (!bar) return;
  let data;
  try { data = JSON.parse(bar.dataset.cite); } catch (_) { return; }
  const pasta = () => window.portalPasta;
  const RED_KEY = 'portugalean.cite.red';

  // 'n-2-al-a' -> 'n.º 2, alínea a)': the labels of the anchor's prefixes that are units.
  const words = (anchor) => {
    if (!anchor || !data.units[anchor]) return '';
    const parts = anchor.split(/-(?=(?:n|al|sub|item)-)/);
    return parts.map((_, i) => data.units[parts.slice(0, i + 1).join('-')]).filter(Boolean).join(', ');
  };
  // Same rule as tools.citation(): units between commas, then where the article is.
  const cite = (anchor, withWording) => {
    const unit = words(anchor);
    let text = unit ? `${data.art}, ${unit}, ${data.of}` : `${data.art} ${data.of}`;
    // The wording is the article's: for a unit, say so (tools.unit_wording).
    if (withWording && data.red) text += `, ${unit ? data.red.replace('na redação dada ', 'na redação dada ao artigo ') : data.red}`;
    return text;
  };
  window.portalCite = { cite };

  const page = () => location.href.split('#')[0];
  const link = (anchor) => (anchor ? `${page()}#${anchor}` : page());
  const law = document.querySelector('.law');

  // The text of a unit as shown, one line per paragraph: from its anchor to the next anchor
  // that is not inside it. Read from the page, so it is the source text unchanged.
  function unitText(anchor) {
    if (!law) return '';
    const marks = [...law.querySelectorAll('[id]')];
    const start = anchor ? document.getElementById(anchor) : null;
    const range = document.createRange();
    if (start && law.contains(start)) {
      const after = marks.slice(marks.indexOf(start) + 1).find((el) => el.id !== anchor && !el.id.startsWith(anchor + '-'));
      range.setStartBefore(start);
      if (after) range.setEndBefore(after); else range.setEndAfter(law.lastChild);
    } else {
      range.selectNodeContents(law);
    }
    const box = document.createElement('div');
    box.appendChild(range.cloneContents());
    box.querySelectorAll('.ubtn').forEach((b) => b.remove());
    const blocks = box.querySelectorAll('p, .tbl');
    const lines = blocks.length ? [...blocks].map((b) => b.textContent) : [box.textContent];
    return lines.map((l) => l.replace(/\s+/g, ' ').trim()).filter(Boolean).join('\n');
  }

  function item(anchor) {
    return {
      id: anchor ? `${data.id}/${anchor.replace(/-(?=(?:al|sub|item|n)-)/g, '/')}` : data.id,
      code: data.code,
      key: data.key,
      anchor: anchor || '',
      cite: cite(anchor, wordingOn()),
      epi: data.epi,
      href: `${data.code}/${encodeURIComponent(data.key)}.html${anchor ? '#' + anchor : ''}`,
      text: unitText(anchor),
      asOf: data.asOf,
    };
  }

  // A short confirmation in the button itself, read out by screen readers too.
  const live = document.createElement('p');
  live.className = 'sr';
  live.setAttribute('role', 'status');
  live.setAttribute('aria-live', 'polite');
  document.body.appendChild(live);
  function flash(btn, text) {
    const old = btn.dataset.label || btn.textContent;
    btn.dataset.label = old;
    btn.textContent = text;
    live.textContent = text;
    clearTimeout(btn._t);
    btn._t = setTimeout(() => { btn.textContent = btn.dataset.label; delete btn.dataset.label; }, 1600);
  }
  async function copyTo(btn, text) {
    const ok = await pasta().copy(text);
    flash(btn, ok ? 'Copiado' : 'Não foi possível copiar');
  }

  // ---- the article's own row ---------------------------------------------------------------
  const red = bar.querySelector('[data-red]');
  const citeText = bar.querySelector('.cite-text');
  const wordingOn = () => !!(red && red.checked);
  const setWording = (on) => {
    if (!red) return;
    red.checked = on;
    try { localStorage.setItem(RED_KEY, on ? '1' : '0'); } catch (_) { /* fine */ }
    citeText.textContent = cite('', on);
  };
  if (red) {
    try { red.checked = localStorage.getItem(RED_KEY) === '1'; } catch (_) { /* default off */ }
    const show = () => { citeText.textContent = cite('', wordingOn()); };
    red.addEventListener('change', () => setWording(red.checked));
    show();
  }
  bar.querySelector('[data-copy="cite"]').addEventListener('click', (ev) => copyTo(ev.currentTarget, cite('', wordingOn())));
  bar.querySelector('[data-copy="link"]').addEventListener('click', (ev) => copyTo(ev.currentTarget, link('')));
  const save = bar.querySelector('[data-save]');
  const syncSave = () => {
    const on = pasta().has(data.id);
    save.setAttribute('aria-pressed', on ? 'true' : 'false');
    save.textContent = on ? 'Na pasta · retirar' : 'Guardar na pasta';
  };
  save.addEventListener('click', () => {
    if (pasta().has(data.id)) { pasta().remove(data.id); live.textContent = 'Retirado da pasta'; } else { pasta().add(item('')); live.textContent = 'Guardado na pasta'; }
    syncSave();
  });
  window.addEventListener('pasta-change', syncSave);
  window.addEventListener('storage', syncSave);
  syncSave();

  // ---- a § button at each número and alínea ------------------------------------------------
  if (!law) return;
  let menu = null;
  let owner = null;
  function closeMenu(back) {
    if (!menu) return;
    menu.remove();
    menu = null;
    if (owner) { owner.setAttribute('aria-expanded', 'false'); if (back) owner.focus(); }
    owner = null;
  }
  function openMenu(btn) {
    closeMenu(false);
    const anchor = btn.dataset.anchor;
    const id = item(anchor).id;
    owner = btn;
    btn.setAttribute('aria-expanded', 'true');
    menu = document.createElement('div');
    menu.className = 'umenu';
    menu.id = 'umenu';
    menu.setAttribute('role', 'group');
    menu.setAttribute('aria-label', cite(anchor));
    const saved = pasta().has(id);
    // The same choice as the article's row: the article's present wording, said of the unit.
    const redRow = data.red ? `<label class="umenu-red"><input type="checkbox" data-red-unit> na redação dada ao artigo ${data.red.replace('na redação dada ', '')}</label>` : '';
    menu.innerHTML = `<p class="umenu-cite"></p>${redRow}
<button type="button" class="tbtn" data-act="cite">Copiar citação</button>
<button type="button" class="tbtn" data-act="link">Copiar ligação</button>
<button type="button" class="tbtn" data-act="save">${saved ? 'Retirar da pasta' : 'Guardar na pasta'}</button>`;
    const citeLine = menu.querySelector('.umenu-cite');
    citeLine.textContent = cite(anchor, wordingOn());
    const box = menu.querySelector('[data-red-unit]');
    if (box) {
      box.checked = wordingOn();
      box.addEventListener('change', () => { setWording(box.checked); citeLine.textContent = cite(anchor, box.checked); });
    }
    document.body.appendChild(menu);
    const r = btn.getBoundingClientRect();
    const w = Math.min(340, document.documentElement.clientWidth - 24);
    menu.style.width = w + 'px';
    menu.style.left = Math.max(12, Math.min(r.left + window.scrollX, window.scrollX + document.documentElement.clientWidth - w - 12)) + 'px';
    menu.style.top = r.bottom + window.scrollY + 6 + 'px';
    menu.addEventListener('click', async (ev) => {
      const b = ev.target.closest('button');
      if (!b) return;
      if (b.dataset.act === 'cite') await copyTo(b, cite(anchor, wordingOn()));
      if (b.dataset.act === 'link') await copyTo(b, link(anchor));
      if (b.dataset.act === 'save') {
        if (pasta().has(id)) { pasta().remove(id); flash(b, 'Retirado'); } else { pasta().add(item(anchor)); flash(b, 'Guardado'); }
        setTimeout(() => { if (menu && menu.contains(b)) b.dataset.label = pasta().has(id) ? 'Retirar da pasta' : 'Guardar na pasta'; }, 0);
      }
    });
    menu.addEventListener('keydown', (ev) => {
      const items = [...menu.querySelectorAll('button, input')];
      const at = items.indexOf(document.activeElement);
      if (ev.key === 'Escape') { ev.preventDefault(); closeMenu(true); }
      if (ev.key === 'ArrowDown') { ev.preventDefault(); items[(at + 1) % items.length].focus(); }
      if (ev.key === 'ArrowUp') { ev.preventDefault(); items[(at - 1 + items.length) % items.length].focus(); }
    });
    // Safari does not focus buttons on click (relatedTarget is null): the document click closes it then.
    menu.addEventListener('focusout', (ev) => { if (menu && ev.relatedTarget && !menu.contains(ev.relatedTarget) && ev.relatedTarget !== btn) closeMenu(false); });
    menu.querySelector('button').focus();
  }
  document.addEventListener('click', (ev) => { if (menu && !menu.contains(ev.target) && !ev.target.closest('.ubtn')) closeMenu(false); });
  window.addEventListener('resize', () => closeMenu(false));

  for (const p of law.querySelectorAll('p[id]')) {
    const anchor = p.id;
    if (!data.units[anchor]) continue;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ubtn';
    b.dataset.anchor = anchor;
    // The § is drawn by CSS, so it is never part of the text a reader selects or copies.
    b.setAttribute('aria-label', `Citar ${words(anchor)}`);
    b.setAttribute('aria-haspopup', 'true');
    b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', (ev) => { ev.preventDefault(); if (owner === b) closeMenu(true); else openMenu(b); });
    p.prepend(b);
  }
})();
