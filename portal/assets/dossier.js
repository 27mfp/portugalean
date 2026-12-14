// The working folder ("Pasta"): articles and units the visitor saved, with their own notes.
// Kept in this browser's localStorage only; nothing is sent anywhere. Article pages add to it
// (cite.js); pasta.html lists, annotates, reorders and copies it as text for a parecer.
(() => {
  const KEY = 'portugalean.pasta.v1';
  const base = (document.querySelector('meta[name="portal-base"]') || {}).content || '';
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MONTHS = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'];
  const longDate = (iso) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ''); return m ? `${+m[3]} de ${MONTHS[+m[2] - 1]} de ${m[1]}` : ''; };

  // Private browsing and full disks make storage throw; the folder then lives for the page only.
  let memory = [];
  // Every origin on github.io of the same owner shares this storage, so a saved item is
  // checked before it is shown: a link must be one of this site's article pages ('cc/1083.html',
  // 'cpc/72-A.html#n-2-al-a'), never 'javascript:' or another site; a broken item is skipped.
  const HREF = /^[a-z0-9]+\/[^:/?#\\]+\.html(#[\w~-]+)?$/;
  const str = (v) => (typeof v === 'string' ? v : '');
  function valid(i) {
    if (!i || typeof i !== 'object' || typeof i.id !== 'string' || !i.id) return null;
    if (typeof i.cite !== 'string' || !i.cite.trim() || typeof i.href !== 'string' || !HREF.test(i.href)) return null;
    return { id: i.id, cite: i.cite, href: i.href, code: str(i.code), key: str(i.key), anchor: str(i.anchor), epi: str(i.epi), text: str(i.text), note: str(i.note), asOf: str(i.asOf), saved: str(i.saved) };
  }
  function read() {
    try {
      const raw = localStorage.getItem(KEY);
      const items = raw ? JSON.parse(raw) : [];
      return Array.isArray(items) ? items.map(valid).filter(Boolean) : [];
    } catch (_) { return memory; }
  }
  function write(items) {
    memory = items;
    try { localStorage.setItem(KEY, JSON.stringify(items)); } catch (_) { /* kept in memory */ }
    window.dispatchEvent(new CustomEvent('pasta-change'));
  }
  const has = (id) => read().some((i) => i.id === id);
  function add(item) {
    const items = read();
    const ok = valid({ note: '', saved: new Date().toISOString(), ...item });
    if (!ok || items.some((i) => i.id === ok.id)) return false;
    items.push(ok);
    write(items);
    return true;
  }
  function remove(id) { write(read().filter((i) => i.id !== id)); }
  function update(id, fields) { write(read().map((i) => (i.id === id ? { ...i, ...fields } : i))); }
  function move(id, delta) {
    const items = read();
    const at = items.findIndex((i) => i.id === id);
    const to = at + delta;
    if (at < 0 || to < 0 || to >= items.length) return false;
    [items[at], items[to]] = [items[to], items[at]];
    write(items);
    return true;
  }

  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const absolute = (href) => { try { return new URL(base + href, location.href).href; } catch (_) { return href; } };

  // The folder as text for a parecer: citation, the text in «», the visitor's note, the address.
  function asText(items, asOfText) {
    const head = [`Pasta — ${items.length} ${items.length === 1 ? 'disposição' : 'disposições'}`];
    if (asOfText) head.push(`Texto consolidado do Diário da República Eletrónico, versão de ${asOfText}. Sem valor legal.`);
    const body = items.map((it, n) => {
      const lines = [`${n + 1}. ${cap(it.cite)}`];
      if (it.epi) lines.push(`(${it.epi})`);
      if (it.text) lines.push(`«${it.text.trim()}»`);
      if (it.note && it.note.trim()) lines.push(`Nota: ${it.note.trim()}`);
      const when = it.asOf && longDate(it.asOf) && longDate(it.asOf) !== asOfText ? ` (texto de ${longDate(it.asOf)})` : '';
      lines.push(absolute(it.href) + when);
      return lines.join('\n');
    });
    return head.join('\n') + '\n\n' + body.join('\n\n') + '\n';
  }
  function asHtml(items, asOfText) {
    const body = items.map((it) => `<p><b>${esc(cap(it.cite))}</b>${it.epi ? ` (${esc(it.epi)})` : ''}<br>«${esc((it.text || '').trim()).replace(/\n/g, '<br>')}»${it.note && it.note.trim() ? `<br><i>Nota: ${esc(it.note.trim())}</i>` : ''}<br><a href="${esc(absolute(it.href))}">${esc(absolute(it.href))}</a></p>`);
    return `${asOfText ? `<p><i>Texto consolidado do Diário da República Eletrónico, versão de ${esc(asOfText)}. Sem valor legal.</i></p>` : ''}${body.join('')}`;
  }

  async function copy(text, htmlText) {
    try {
      if (htmlText && window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
        await navigator.clipboard.write([new ClipboardItem({ 'text/plain': new Blob([text], { type: 'text/plain' }), 'text/html': new Blob([htmlText], { type: 'text/html' }) })]);
        return true;
      }
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      // Without the clipboard API (plain http, older browsers): a hidden textarea and execCommand.
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
      ta.remove();
      return ok;
    }
  }

  window.portalPasta = { read, add, remove, has, update, move, asText, copy, longDate };

  // ---- the folder page -------------------------------------------------------------------
  const page = document.querySelector('.pasta');
  if (!page) return;
  const list = document.getElementById('pasta-list');
  const empty = document.getElementById('pasta-empty');
  const acts = document.getElementById('pasta-acts');
  const status = document.getElementById('pasta-status');
  const asOf = page.dataset.asOf;
  const asOfText = page.dataset.asOfText;
  const say = (msg) => { status.textContent = msg; };

  function render(focusId, focusSel) {
    const items = read();
    empty.hidden = items.length > 0;
    acts.hidden = items.length === 0;
    list.innerHTML = items.map((it, n) => {
      const old = it.asOf && it.asOf !== asOf ? `<p class="meta pi-old">Guardado com o texto de ${esc(longDate(it.asOf))}; abra o artigo para ver se mudou.</p>` : '';
      return `<li class="pi" data-id="${esc(it.id)}">
  <div class="pi-head"><a href="${esc(base + it.href)}">${esc(cap(it.cite))}</a>${it.epi ? `<span class="pi-epi">${esc(it.epi)}</span>` : ''}</div>
  ${it.text ? `<blockquote class="pi-text${it.text.length > 600 ? ' long' : ''}" id="pt-${n}">${esc(it.text.trim())}</blockquote>${it.text.length > 600 ? `<button type="button" class="tbtn pi-more" data-more aria-expanded="false" aria-controls="pt-${n}">Mostrar o texto todo</button>` : ''}` : ''}${old}
  <label class="sr" for="note-${n}">Nota sobre ${esc(it.cite)}</label>
  <textarea id="note-${n}" class="pi-note" rows="1" placeholder="Nota">${esc(it.note || '')}</textarea>
  <div class="pi-acts">
    <button type="button" class="tbtn" data-move="-1" ${n === 0 ? 'disabled' : ''} aria-label="Subir ${esc(it.cite)}">↑ Subir</button>
    <button type="button" class="tbtn" data-move="1" ${n === items.length - 1 ? 'disabled' : ''} aria-label="Descer ${esc(it.cite)}">↓ Descer</button>
    <button type="button" class="tbtn" data-remove aria-label="Retirar ${esc(it.cite)} da pasta">Retirar</button>
  </div>
</li>`;
    }).join('');
    for (const ta of list.querySelectorAll('textarea')) fit(ta);
    if (focusId) {
      const li = [...list.children].find((x) => x.dataset.id === focusId);
      const target = li && (li.querySelector(focusSel + ':not([disabled])') || li.querySelector('[data-remove]'));
      if (target) target.focus();
    }
  }
  const fit = (ta) => { ta.style.height = 'auto'; ta.style.height = ta.scrollHeight + 2 + 'px'; };

  list.addEventListener('click', (ev) => {
    const btn = ev.target.closest('button');
    if (!btn) return;
    const li = btn.closest('li');
    const id = li.dataset.id;
    const items = read();
    const it = items.find((i) => i.id === id);
    if (btn.hasAttribute('data-more')) {
      const open = li.querySelector('.pi-text').classList.toggle('open');
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      btn.textContent = open ? 'Mostrar menos' : 'Mostrar o texto todo';
      return;
    }
    if (btn.dataset.move) {
      const delta = +btn.dataset.move;
      if (move(id, delta)) { render(id, `[data-move="${delta}"]`); say(`${cap(it.cite)}: posição ${items.indexOf(it) + 1 + delta} de ${items.length}.`); }
    } else if (btn.hasAttribute('data-remove')) {
      const next = li.nextElementSibling || li.previousElementSibling;
      remove(id);
      render(next && next.dataset.id, '[data-remove]');
      say(`${cap(it.cite)}: retirado da pasta.`);
    }
  });
  let timer = null;
  list.addEventListener('input', (ev) => {
    const ta = ev.target.closest('textarea');
    if (!ta) return;
    fit(ta);
    clearTimeout(timer);
    const id = ta.closest('li').dataset.id;
    timer = setTimeout(() => update(id, { note: ta.value }), 250);
  });
  list.addEventListener('focusout', (ev) => {
    const ta = ev.target.closest && ev.target.closest('textarea');
    if (ta) { clearTimeout(timer); update(ta.closest('li').dataset.id, { note: ta.value }); }
  });

  document.getElementById('pasta-copy').addEventListener('click', async () => {
    const items = read();
    say((await copy(asText(items, asOfText), asHtml(items, asOfText))) ? 'Copiado: citações, texto, notas e ligações.' : 'Não foi possível copiar. Use Descarregar .txt.');
  });
  document.getElementById('pasta-download').addEventListener('click', () => {
    const blob = new Blob([asText(read(), asOfText)], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `pasta-${new Date().toISOString().slice(0, 10)}.txt`;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  });
  document.getElementById('pasta-clear').addEventListener('click', () => {
    const n = read().length;
    if (!window.confirm(`Retirar ${n === 1 ? 'a disposição' : `as ${n} disposições`} e as notas da pasta?`)) return;
    write([]);
    render();
    say('A pasta ficou vazia.');
  });
  // Another tab may have saved or removed something.
  window.addEventListener('storage', (ev) => { if (ev.key === KEY && !list.contains(document.activeElement)) render(); });
  render();
})();
