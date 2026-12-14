// Full-text search of every article: words (all must appear) and "exact phrases", ranked.
// The index of each code (data/text/<code>.json, built by portal/features/tools.py) is fetched
// only when that code is searched. Accents, case and the spelling before the 1990 agreement
// are folded the same way as at build time (tools.norm), so "acção" finds "ação".
(() => {
  const g = typeof window !== 'undefined' ? window : globalThis;

  // ---- normalisation: the same rules as tools.SILENT ---------------------------------------
  const SILENT = [
    [/([aeiou])c([ct])/g, '$1$2'],
    [/([aeiou])pc/g, '$1c'],
    [/(ado|exce|susce|rece|interce|perce)pt/g, '$1t'],
  ];
  const fold = (s) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function norm(s) {
    let t = fold(s);
    for (const [re, to] of SILENT) t = t.replace(re, to);
    return t;
  }
  // The normalised text with, for each of its characters, the position in the original: the
  // snippet marks words found in the normalised text on the text as printed.
  function normMap(s) {
    let out = '';
    const pos = [];
    for (let i = 0; i < s.length; i++) {
      const f = fold(s[i]);
      for (const ch of f) { out += ch; pos.push(i); }
    }
    for (const [re, to] of SILENT) {
      const drop = new Set();
      out.replace(re, (m, ...args) => {
        const at = args[args.length - 2];
        // Each rule drops exactly one letter: the c or p that fell silent.
        const kept = m.replace(new RegExp(re.source), to);
        for (let k = 0; k < m.length; k++) if (m[k] !== kept[k]) { drop.add(at + k); break; }
        return m;
      });
      if (drop.size) {
        let o = '';
        const p = [];
        for (let k = 0; k < out.length; k++) if (!drop.has(k)) { o += out[k]; p.push(pos[k]); }
        out = o;
        pos.length = 0;
        pos.push(...p);
      }
    }
    pos.push(s.length);
    return { text: out, pos };
  }

  // Plural and singular count as one word: "rendas" -> "renda", "acções" -> "acao", "bens" -> "bem".
  function sing(t) {
    for (;;) {
      if (t.length <= 3) return t;
      let u = t;
      if (/(oes|aes|aos)$/.test(t)) u = t.slice(0, -3) + 'ao';
      else if (/ns$/.test(t)) u = t.slice(0, -2) + 'm';
      else if (/[rzs]es$/.test(t)) u = t.slice(0, -2);
      else if (/s$/.test(t)) u = t.slice(0, -1);
      if (u === t) return t;
      t = u;
    }
  }

  const STOP = new Set('de do da dos das em no na nos nas um uma uns umas por para com que se ao aos as os ou pelo pela pelos pelas'.split(' '));

  // '"falta de pagamento" renda arrend*' -> phrases, words, prefixes.
  function parse(q) {
    const phrases = [];
    let rest = q.replace(/"([^"]*)"?|«([^»]*)»?|“([^”]*)”?/g, (_, a, b, c) => {
      const p = norm(a ?? b ?? c ?? '').replace(/\s+/g, ' ').trim();
      if (p) phrases.push(p);
      return ' ';
    });
    rest = norm(rest);
    const words = [];
    const prefixes = [];
    for (const m of rest.matchAll(/([a-z0-9]+)(\*?)/g)) {
      if (m[2]) { if (m[1].length >= 2) prefixes.push(m[1]); continue; }
      if (m[1].length < 2) continue;
      words.push(m[1]);
    }
    const content = words.filter((w) => !STOP.has(w));
    return { phrases, words: content.length ? content : words, prefixes };
  }

  // ---- one code's index --------------------------------------------------------------------
  function prepare(raw) {
    const terms = Object.keys(raw.index).sort();
    const posting = new Map();
    const bySing = new Map();
    for (const t of terms) {
      const gaps = raw.index[t];
      const ids = new Array(gaps.length);
      let at = 0;
      for (let i = 0; i < gaps.length; i++) { at += gaps[i]; ids[i] = at; }
      posting.set(t, ids);
      const s = sing(t);
      if (!bySing.has(s)) bySing.set(s, []);
      bySing.get(s).push(t);
    }
    const docs = raw.docs.map((d, i) => ({ i, code: raw.code, key: d[0], label: d[1], epi: d[2], status: d[3], main: d[4] === 1, text: d[5], marks: d[6], n: null, ne: null }));
    let total = 0;
    for (const d of docs) total += d.text.length;
    return { code: raw.code, terms, posting, bySing, docs, avg: total / Math.max(1, docs.length) };
  }

  // The index words a query word stands for: its plural/singular forms, or all words that
  // start with a prefix.
  function variants(ix, w, prefix) {
    if (!prefix) return ix.bySing.get(sing(w)) || [];
    const out = [];
    let lo = 0;
    let hi = ix.terms.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (ix.terms[mid] < w) lo = mid + 1; else hi = mid; }
    for (let i = lo; i < ix.terms.length && ix.terms[i].startsWith(w); i++) out.push(ix.terms[i]);
    return out;
  }
  function union(ix, forms) {
    const set = new Set();
    for (const f of forms) for (const id of ix.posting.get(f) || []) set.add(id);
    return set;
  }
  const docNorm = (d) => (d.n ??= norm(d.text));
  const epiNorm = (d) => (d.ne ??= norm(d.epi));
  const wordRe = (forms) => new RegExp(`(?<![a-z0-9])(?:${forms.map((f) => f.replace(/[^a-z0-9]/g, '')).sort((a, b) => b.length - a.length).join('|')})(?![a-z0-9])`, 'g');
  const phraseRe = (p) => new RegExp(`(?<![a-z0-9])${p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/ /g, '\\s+')}(?![a-z0-9])`, 'g');

  // Ranks with BM25 over the articles of the codes searched; a word in the heading counts
  // more, a phrase more than its words, and a repealed article or one of the approving decree
  // comes after the code's own articles in force.
  function search(indexes, q, opts = {}) {
    const { phrases, words, prefixes } = parse(q);
    if (!phrases.length && !words.length && !prefixes.length) return { hits: [], terms: [] };
    const N = indexes.reduce((n, ix) => n + ix.docs.length, 0);
    const terms = [
      ...words.map((w) => ({ kind: 'word', w })),
      ...prefixes.map((w) => ({ kind: 'prefix', w })),
      ...phrases.map((p) => ({ kind: 'phrase', w: p })),
    ];
    // Document frequency over all codes searched, so scores compare across codes.
    for (const t of terms) {
      t.df = 0;
      t.forms = new Map();
      for (const ix of indexes) {
        if (t.kind === 'phrase') {
          // A phrase is matched in the text itself; its words, as written, narrow the articles.
          const sets = (t.w.match(/[a-z0-9]{2,}/g) || []).map((w) => new Set(ix.posting.get(w) || []));
          t.forms.set(ix.code, { sets, re: phraseRe(t.w) });
          t.df += sets.length ? Math.min(...sets.map((x) => x.size)) : ix.docs.length;
        } else {
          const forms = variants(ix, t.w, t.kind === 'prefix');
          const set = union(ix, forms);
          t.forms.set(ix.code, { forms, set, re: forms.length ? wordRe(forms) : null });
          t.df += set.size;
        }
      }
    }
    const hits = [];
    for (const ix of indexes) {
      // Candidates: articles holding every word; for a phrase, every word of it.
      let cand = null;
      const narrow = (set) => { cand = cand ? new Set([...cand].filter((i) => set.has(i))) : new Set(set); };
      for (const t of terms) {
        const f = t.forms.get(ix.code);
        if (t.kind === 'phrase') for (const s of f.sets) narrow(s);
        else narrow(f.set);
        if (cand && cand.size === 0) break;
      }
      // Only phrases without a word of two letters ('"n.º 1"'): every article is a candidate,
      // and the phrase is looked for in each text.
      if (!cand) cand = new Set(ix.docs.map((d) => d.i));
      for (const i of cand) {
        const d = ix.docs[i];
        if (opts.inForce && d.status !== 'in_force') continue;
        const text = docNorm(d);
        let score = 0;
        let ok = true;
        for (const t of terms) {
          const re = t.forms.get(ix.code).re;
          if (!re) { ok = false; break; }
          re.lastIndex = 0;
          let tf = 0;
          while (re.exec(text)) tf++;
          re.lastIndex = 0;
          const inHead = re.test(epiNorm(d));
          re.lastIndex = 0;
          if (!tf && !inHead) { ok = false; break; }
          const df = Math.max(1, t.df);
          const idf = Math.log(1 + (N - df + 0.5) / (df + 0.5));
          const k1 = 1.2;
          const b = 0.75;
          const len = d.text.length / ix.avg;
          score += (idf * tf * (k1 + 1)) / (tf + k1 * (1 - b + b * len)) * (t.kind === 'phrase' ? 2 : 1) + (inHead ? idf * 1.5 : 0);
        }
        if (!ok) continue;
        if (d.status !== 'in_force') score *= 0.5;
        if (!d.main) score *= 0.8;
        hits.push({ doc: d, score });
      }
    }
    hits.sort((a, b) => b.score - a.score || a.doc.code.localeCompare(b.doc.code) || a.doc.i - b.doc.i);
    return { hits, terms };
  }

  // The unit around a position of the text: the anchor of the número / alínea, or ''.
  function unitAt(doc, at) {
    let anchor = '';
    for (const [pos, a] of doc.marks) { if (pos > at) break; anchor = a; }
    return anchor;
  }
  function unitLabel(anchor) {
    return anchor.split(/-(?=(?:n|al|sub|item)-)/).map((part) => {
      const [kind, v] = [part.slice(0, part.indexOf('-')), part.slice(part.indexOf('-') + 1).replace(/~\d+$/, '')];
      return kind === 'n' ? `n.º ${v}` : kind === 'al' ? `alínea ${v})` : kind === 'sub' ? `subalínea ${v})` : kind === 'item' ? `n.º ${v})` : part;
    }).join(', ');
  }

  // About 260 characters around the first hit, cut at spaces, with every hit marked.
  function snippet(doc, terms, esc) {
    const { text, pos } = normMap(doc.text);
    const spans = [];
    for (const t of terms) {
      const re = t.kind === 'phrase' ? phraseRe(t.w) : (t.forms.get(doc.code) || {}).re;
      if (!re) continue;
      const r = new RegExp(re.source, 'g');
      let m;
      while ((m = r.exec(text))) { spans.push([pos[m.index], pos[m.index + m[0].length - 1] + 1]); if (r.lastIndex === m.index) r.lastIndex++; }
    }
    spans.sort((a, b) => a[0] - b[0]);
    const src = doc.text;
    const at = spans.length ? spans[0][0] : 0;
    let a = Math.max(0, at - 90);
    let b = Math.min(src.length, at + 170);
    if (a > 0) { const s = src.indexOf(' ', a); a = s !== -1 && s < at ? s + 1 : a; }
    if (b < src.length) { const s = src.lastIndexOf(' ', b); b = s > at ? s : b; }
    let out = a > 0 ? '…' : '';
    let cur = a;
    for (const [s, e] of spans) {
      if (e <= cur || s >= b) continue;
      const s2 = Math.max(s, cur);
      out += esc(src.slice(cur, s2)) + '<mark>' + esc(src.slice(s2, Math.min(e, b))) + '</mark>';
      cur = Math.min(e, b);
    }
    out += esc(src.slice(cur, b)) + (b < src.length ? '…' : '');
    return { html: out.replace(/\s+/g, ' '), at };
  }

  g.portalText = { norm, normMap, sing, parse, prepare, search, snippet, unitAt, unitLabel };

  // ---- the page ----------------------------------------------------------------------------
  if (typeof document === 'undefined') return;
  const form = document.getElementById('ft');
  if (!form) return;
  const base = (document.querySelector('meta[name="portal-base"]') || {}).content || '';
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const input = document.getElementById('ft-q');
  const codeSel = document.getElementById('ft-code');
  const vigor = document.getElementById('ft-vigor');
  const status = document.getElementById('ft-status');
  const list = document.getElementById('ft-results');
  const more = document.getElementById('ft-more');
  const slugs = [...codeSel.options].map((o) => o.value).filter(Boolean);
  const names = Object.fromEntries([...codeSel.options].map((o) => [o.value, o.textContent]));
  const loaded = new Map();
  const PAGE = 25;
  let shown = 0;
  let current = null;
  let seq = 0;

  function fetchCode(slug) {
    if (!loaded.has(slug)) {
      loaded.set(slug, fetch(`${base}data/text/${slug}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }).then(prepare).catch((err) => { loaded.delete(slug); throw err; }));
    }
    return loaded.get(slug);
  }

  function render() {
    const { hits, terms } = current;
    const slice = hits.slice(shown, shown + PAGE);
    const html = slice.map(({ doc }) => {
      const sn = snippet(doc, terms, esc);
      const anchor = unitAt(doc, sn.at);
      const href = `${base}${doc.code}/${encodeURIComponent(doc.key)}.html${anchor ? '#' + anchor : ''}`;
      const gone = doc.status === 'in_force' ? '' : ` <span class="chip bad">${doc.status === 'revoked' ? 'revogado' : 'suspenso'}</span>`;
      return `<li><a class="ft-head" href="${esc(href)}"><span class="ft-code">${esc(doc.code.toUpperCase())}</span> <b>${esc(doc.label)}</b>${anchor ? ` <span class="ft-unit">${esc(unitLabel(anchor))}</span>` : ''}${doc.epi ? ` <span class="ft-epi">${esc(doc.epi)}</span>` : ''}</a>${gone}<p class="ft-snip">${sn.html}</p></li>`;
    }).join('');
    list.insertAdjacentHTML('beforeend', html);
    shown += slice.length;
    more.hidden = shown >= hits.length;
  }

  async function run(push) {
    const q = input.value.trim();
    const only = codeSel.value;
    const mine = ++seq;
    const params = new URLSearchParams();
    if (q) params.set('q', q);
    if (only) params.set('c', only);
    if (vigor.checked) params.set('v', '1');
    const url = `${location.pathname}${params.toString() ? '?' + params : ''}`;
    if (push) history.replaceState(null, '', url);
    list.innerHTML = '';
    more.hidden = true;
    const parsed = parse(q);
    if (!parsed.words.length && !parsed.phrases.length && !parsed.prefixes.length) { status.textContent = q ? 'Escreva uma palavra com duas letras ou mais.' : ''; return; }
    const wanted = only ? [only] : slugs;
    const missing = wanted.filter((s) => !loaded.has(s));
    if (missing.length) status.textContent = 'A carregar o texto dos códigos…';
    let indexes;
    try { indexes = await Promise.all(wanted.map(fetchCode)); } catch (_) { if (mine === seq) status.textContent = 'Não foi possível ler o índice. Tente de novo.'; return; }
    if (mine !== seq) return;
    const t0 = performance.now();
    try {
      current = search(indexes, q, { inForce: vigor.checked });
      shown = 0;
      render();
    } catch (err) {
      // Never leave the page on "A carregar…": say what happened.
      status.textContent = 'Não foi possível pesquisar esta expressão.';
      return;
    }
    const ms = performance.now() - t0;
    g.portalText.lastMs = ms;
    const n = current.hits.length;
    const where = only ? ` no ${names[only]}` : '';
    status.textContent = n ? `${n} ${n === 1 ? 'artigo' : 'artigos'}${where}${vigor.checked ? ', só em vigor' : ''}.` : `Nenhum artigo${where} com ${parsed.phrases.length ? 'essa expressão' : 'todas essas palavras'}${vigor.checked ? ' em vigor' : ''}.`;
  }

  let timer = null;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => run(true), 180); });
  codeSel.addEventListener('change', () => run(true));
  vigor.addEventListener('change', () => run(true));
  form.addEventListener('submit', (ev) => { ev.preventDefault(); clearTimeout(timer); run(true); });
  more.addEventListener('click', () => {
    const first = list.children.length;
    render();
    const link = list.children[first] && list.children[first].querySelector('a');
    if (link) link.focus();
  });

  const params = new URLSearchParams(location.search);
  if (params.get('c') && slugs.includes(params.get('c'))) codeSel.value = params.get('c');
  if (params.get('v') === '1') vigor.checked = true;
  if (params.get('q')) { input.value = params.get('q'); run(false); }
  input.focus();
})();
