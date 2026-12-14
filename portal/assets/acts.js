// Diplomas: DRE's catalog of consolidated acts, searched in the browser. The list is one
// gzip file that only this page reads; the browser unpacks it (DecompressionStream), so the
// page makes no request but to this site. The markup of a row matches row_html in
// portal/features/acts.py, which draws the first view without script.
(() => {
  const input = document.getElementById('acts-q');
  if (!input) return;
  const base = document.querySelector('meta[name="portal-base"]').content;
  const path = document.querySelector('meta[name="acts-data"]').content;
  const kindSel = document.getElementById('acts-kind');
  const only = document.getElementById('acts-cited');
  const list = document.getElementById('acts-rows');
  const status = document.getElementById('acts-count');
  const moreWrap = document.getElementById('acts-more-wrap');
  const moreBtn = document.getElementById('acts-more');
  const first = { html: list.innerHTML, line: status.textContent };

  const fold = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MONTHS = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  const day = (d) => (d && d.length === 8 ? `${+d.slice(6)} ${MONTHS[+d.slice(4, 6) - 1]} ${d.slice(0, 4)}` : '');
  const count = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  // Bits of the flags field, as written by write_data in acts.py.
  const REPEALED_CITED = 1, NONE_IN_FORCE = 2, PENDING = 4, IN_PORTAL = 8, FULL_TITLE = 16, HAS_PAGE = 32;
  const STOP = new Set(['o', 'a', 'os', 'as', 'de', 'do', 'da', 'dos', 'das', 'e', 'em', 'no', 'na', 'nos', 'nas', 'ao', 'aos', 'n', 'nº']);

  // '262/86' -> '262/1986', as features/common.py full_year does: the catalog mixes both.
  function fullNumber(num) {
    const m = String(num).toLowerCase().match(/^(\d{1,5}(?:-[a-z]{1,2})?)(?:\/(\d{2,4}))?(?:\/([a-z]))?$/);
    if (!m) return String(num).toLowerCase();
    let year = m[2] || '';
    if (year.length === 2) year = (+year > 30 ? '19' : '20') + year;
    return m[1] + (year ? '/' + year : '') + (m[3] ? '/' + m[3] : '');
  }

  let data = null, loading = null;
  function load() {
    if (data) return Promise.resolve(data);
    loading = loading || (async () => {
      const res = await fetch(base + path);
      if (!res.ok) throw new Error('http ' + res.status);
      const bytes = new Uint8Array(await res.arrayBuffer());
      let text;
      if (bytes[0] === 0x1f && bytes[1] === 0x8b) {
        if (typeof DecompressionStream === 'undefined') throw new Error('nogzip');
        const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
        text = await new Response(stream).text();
      } else {
        text = new TextDecoder().decode(bytes); // a server that already unpacked it
      }
      const raw = JSON.parse(text);
      const kinds = raw.kinds;
      const rows = raw.rows.map((r) => {
        const [t, key, num, d, date, n, f, slug] = r;
        const title = f & FULL_TITLE ? num : `${kinds[t][1]} n.º ${num}`;
        return { tipo: kinds[t][0], key, num: f & FULL_TITLE ? '' : fullNumber(num), title, d, date, n, f, slug, hay: fold(title + ' ' + d) };
      });
      data = { rows, dre: raw.dre };
      return data;
    })();
    // A failed load is forgotten, so that the next keystroke tries again.
    loading.catch(() => { loading = null; });
    return loading;
  }

  function href(r) {
    if (r.slug) return `${base}${r.slug}/index.html`;
    if (r.f & HAS_PAGE) return `${base}diplomas/${encodeURIComponent(r.tipo + '-' + r.key + '.html')}`;
    return data.dre + r.tipo + '/' + r.key;
  }

  function rowHtml(r) {
    const marks = [];
    if (r.f & IN_PORTAL) marks.push('<span class="chip ok">no portal</span>');
    else if (r.n) marks.push(`<span class="chip plain">citado nos códigos (${r.n})</span>`);
    if (r.f & REPEALED_CITED) marks.push('<span class="chip bad">revogado, ainda citado</span>');
    else if (r.f & NONE_IN_FORCE) marks.push('<span class="chip warn">nenhum artigo lido como em vigor · confirme</span>');
    if (r.f & PENDING) marks.push('<span class="chip warn">revogação publicada</span>');
    const date = day(r.date);
    return `<li><div class="act-h"><a class="act-name" href="${esc(href(r))}">${esc(r.title)}</a></div>`
      + `<p class="act-d">${esc(r.d)}</p>`
      + `<p class="meta">${esc(date)}${date ? ' · ' : ''}<a class="dre" href="${esc(data.dre + r.tipo + '/' + r.key)}" rel="noopener">texto no DRE</a> ${marks.join(' ')}</p></li>`;
  }

  // Words of the query, and the act number in it if any ("dl 262/86", "lei 7/2009").
  function parse(q) {
    // "art. 9 NRAU", "artigo 1083.º, n.º 2, do DL 160/2006": the article is not part of the
    // act's name or number, so it is set aside (the top bar and the palette send such queries).
    const s = fold(q)
      .replace(/\bart(?:igo)?s?\.?\s*\d+(?:\s*\.?\s*[º°o])?(?:\s*-\s*[a-z](?![a-z]))?/g, ' ')
      .replace(/\bn\.?\s*[º°]\s*(?:\d+(?![\d/-]))?/g, ' ')
      .replace(/\balinea\s+[a-z]\)/g, ' ');
    const m = s.match(/(\d{1,5}(?:-[a-z]{1,2})?)\s*\/\s*(\d{2,4})(?:\s*\/\s*([am]))?(?![\d])/);
    let num = null, kind = null, rest = s;
    if (m) {
      num = fullNumber(m[1] + '/' + m[2] + (m[3] ? '/' + m[3] : ''));
      rest = s.replace(m[0], ' ');
      // A kind named next to a number narrows it: "lei 7/2009" is not "decreto-lei 7/2009".
      const k = rest.match(/\b(decreto[\s-]*lei|d\.?\s?l\.?|lei\s+organica|decreto\s+regulamentar|decreto\s+legislativo\s+regional|portaria|lei|decreto|despacho|resolucao)\b/);
      if (k) {
        const w = k[1].replace(/\s+/g, ' ');
        kind = /^(decreto[\s-]*lei|d\.?\s?l\.?)$/.test(w) ? 'decreto-lei' : w.replace(/ /g, '-');
        if (kind === 'resolucao') kind = null; // several kinds of resolução
        rest = rest.replace(k[0], ' ');
      }
    }
    const words = rest.split(/[^a-z0-9-]+/).filter((w) => w.length > 1 && !STOP.has(w));
    return { num, kind, words };
  }

  let hits = [], shown = 0;
  const PAGE = 50;

  function render(reset) {
    if (reset) shown = 0;
    const next = hits.slice(shown, shown + PAGE);
    const html = next.map(rowHtml).join('');
    if (reset) list.innerHTML = html; else list.insertAdjacentHTML('beforeend', html);
    shown += next.length;
    moreWrap.hidden = shown >= hits.length;
  }

  async function run() {
    const q = input.value.trim();
    const kind = kindSel.value;
    if (!q && !kind && !only.checked) {
      list.innerHTML = first.html;
      status.textContent = first.line;
      moreWrap.hidden = true;
      return;
    }
    try {
      await load();
    } catch (err) {
      status.textContent = err.message === 'nogzip'
        ? 'Este navegador não consegue abrir a lista. Use uma versão recente do Chrome, Edge, Firefox ou Safari.'
        : 'Não foi possível carregar a lista de diplomas.';
      return;
    }
    if (input.value.trim() !== q) return; // a newer keystroke will run
    const p = parse(q);
    const scored = [];
    for (const r of data.rows) {
      if (kind && r.tipo !== kind) continue;
      if (p.kind && !kind && r.tipo !== p.kind) continue;
      if (only.checked && !r.n && !r.slug) continue;
      let score = 0;
      if (p.num) {
        if (r.num !== p.num) continue;
        score += 100;
      }
      if (p.words.length) {
        if (!p.words.every((w) => r.hay.includes(w))) continue;
        if (fold(r.d).startsWith(p.words[0])) score += 10;
      }
      if (r.n || r.slug) score += 5;
      scored.push([score, r]);
    }
    // Rows are stored newest first; a stable sort keeps that order among equals.
    scored.sort((a, b) => b[0] - a[0]);
    hits = scored.map((x) => x[1]);
    status.textContent = hits.length
      ? `${count(hits.length)} ${hits.length === 1 ? 'diploma' : 'diplomas'}${hits.length > PAGE ? `; os primeiros ${PAGE}` : ''}`
      : 'Nenhum diploma do catálogo corresponde. O DRE não consolida todos os diplomas: procure também no Diário da República.';
    render(true);
  }

  let timer = null;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 120); });
  input.addEventListener('focus', () => { load().catch(() => {}); }, { once: true });
  kindSel.addEventListener('change', run);
  only.addEventListener('change', run);
  moreBtn.addEventListener('click', () => {
    render(false);
    status.textContent = `${count(hits.length)} diplomas; ${count(shown)} mostrados`;
    const items = list.querySelectorAll('li');
    const firstNew = items[Math.max(0, shown - PAGE)];
    if (firstNew) { const a = firstNew.querySelector('a'); if (a) a.focus(); }
  });
  // diplomas.html?q=DL 160/2006&tipo=decreto-lei: the top bar and the palette link here.
  const params = new URLSearchParams(location.search);
  const q = params.get('q');
  const tipo = params.get('tipo');
  if (tipo && [...kindSel.options].some((o) => o.value === tipo)) kindSel.value = tipo;
  if (q) input.value = q;
  if (q || kindSel.value) run();

  window.portalActs = { parse, fullNumber };
})();
