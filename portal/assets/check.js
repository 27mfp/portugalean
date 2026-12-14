// Document check. Finds citations of the ingested codes in a document and compares each with
// the text in force. Runs entirely in the browser: the document is never uploaded.
(() => {
  const base = document.querySelector('meta[name="portal-base"]').content;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fold = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const MONTHS = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  const day = (iso) => (iso ? `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}` : '');

  let codes = null;
  const units = {};
  async function codesData() {
    if (!codes) codes = await fetch(base + 'data/codes.json').then((r) => r.json());
    return codes;
  }
  async function unitsOf(slug) {
    if (!units[slug]) units[slug] = await fetch(base + `data/units/${slug}.json`).then((r) => r.json());
    return units[slug];
  }
  // The date of the data: a wording that takes effect after it is a scheduled change.
  const asOf = (document.querySelector('meta[name="data-as-of"]') || {}).content || '';

  // DRE's catalog of consolidated acts (written by the acts feature, gzip). Loaded only when
  // the document cites an act outside the codes, to name it and say what DRE knows of it.
  // Flags as in portal/features/acts.py.
  const REPEALED_CITED = 1, NONE_IN_FORCE = 2, PENDING = 4, FULL_TITLE = 16;
  let catalog = null;
  async function catalogData() {
    if (catalog) return catalog;
    catalog = (async () => {
      try {
        const res = await fetch(base + 'data/diplomas.json.gz');
        if (!res.ok) return null;
        const bytes = new Uint8Array(await res.arrayBuffer());
        let text;
        if (bytes[0] === 0x1f && bytes[1] === 0x8b) {
          if (typeof DecompressionStream === 'undefined') return null;
          text = await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).text();
        } else {
          text = new TextDecoder().decode(bytes); // a server that already unpacked it
        }
        return catalogIndex(JSON.parse(text));
      } catch { return null; }
    })();
    return catalog;
  }
  // "437/91" -> "437/1991": the catalog writes four-digit years.
  function fullNumber(num) {
    const m = String(num).toLowerCase().match(/^(\d{1,4}(?:-[a-z])?)\/(\d{2,4})(?:\/([am]))?$/);
    if (!m) return String(num).toLowerCase();
    let year = m[2];
    if (year.length === 2) year = (+year > 30 ? '19' : '20') + year;
    return m[1] + '/' + year + (m[3] ? '/' + m[3] : '');
  }
  function catalogIndex(raw) {
    const byNumber = new Map();
    const rows = raw.rows.map((r) => {
      const [t, key, num, d, , n, f] = r;
      const [tipo, kind] = raw.kinds[t];
      const row = { tipo, key, title: f & FULL_TITLE ? num : `${kind} n.º ${num}`, d: d || '', f, n, url: raw.dre + tipo + '/' + key };
      if (!(f & FULL_TITLE)) byNumber.set(tipo + '|' + fullNumber(num), row);
      return row;
    });
    return { rows, byNumber };
  }

  // ---- reading files --------------------------------------------------------------------
  // A .docx is a zip; word/document.xml holds the text, docProps/core.xml the dates.
  const MAX_FILE = 25 * 1024 * 1024;
  const MAX_PART = 30 * 1024 * 1024;
  async function unzip(buffer, wanted) {
    const view = new DataView(buffer);
    let eocd = buffer.byteLength - 22;
    while (eocd >= 0 && view.getUint32(eocd, true) !== 0x06054b50) eocd--;
    if (eocd < 0) throw new Error('not a zip');
    let p = view.getUint32(eocd + 16, true);
    const total = view.getUint16(eocd + 10, true);
    const out = {};
    for (let i = 0; i < total; i++) {
      if (p + 46 > buffer.byteLength || view.getUint32(p, true) !== 0x02014b50) throw new Error('broken zip');
      const method = view.getUint16(p + 10, true);
      const size = view.getUint32(p + 20, true);
      const full = view.getUint32(p + 24, true);
      const nameLen = view.getUint16(p + 28, true);
      const extraLen = view.getUint16(p + 30, true);
      const commentLen = view.getUint16(p + 32, true);
      const local = view.getUint32(p + 42, true);
      const name = new TextDecoder().decode(new Uint8Array(buffer, p + 46, nameLen));
      p += 46 + nameLen + extraLen + commentLen;
      if (!wanted.includes(name)) continue;
      if (full > MAX_PART) throw new Error('too big');
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      if (start + size > buffer.byteLength) throw new Error('broken zip');
      const raw = new Uint8Array(buffer, start, size);
      if (method === 0) out[name] = new TextDecoder().decode(raw);
      else if (method === 8) {
        // Read the inflated stream with a ceiling, whatever the header claims.
        const reader = new Blob([raw]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
        const chunks = [];
        let length = 0;
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          length += value.length;
          if (length > MAX_PART) { reader.cancel(); throw new Error('too big'); }
          chunks.push(value);
        }
        out[name] = new TextDecoder().decode(await new Blob(chunks).arrayBuffer());
      }
    }
    return out;
  }

  // Paragraph by paragraph, in reading order. Text boxes are read once (Word also keeps a
  // fallback copy of each) and line breaks and tabs keep their place.
  function xmlText(xml) {
    const doc = new DOMParser().parseFromString(xml, 'application/xml');
    if (doc.getElementsByTagName('parsererror').length) throw new Error('bad xml');
    const lines = [];
    for (const p of doc.getElementsByTagNameNS('*', 'p')) {
      if (p.localName !== 'p' || p.closest('Fallback')) continue;
      let line = '';
      const walk = (node) => {
        for (const child of node.children) {
          const n = child.localName;
          if (n === 'p' || n === 'Fallback' || n === 'txbxContent') continue; // read as their own paragraphs
          if (n === 't') line += child.textContent;
          else if (n === 'tab') line += '\t';
          else if (n === 'br' || n === 'cr') line += '\n';
          else walk(child);
        }
      };
      walk(p);
      lines.push(line);
    }
    return lines.join('\n');
  }

  function fileError(message) {
    $('ferr').textContent = message;
    $('ferr').hidden = !message;
    if (message) { $('summary').innerHTML = ''; $('result').innerHTML = ''; }
  }

  async function readFile(file) {
    $('fname').textContent = file.name;
    fileError('');
    $('paste').value = '';
    $('defcode').dataset.touched = '';
    if (!$('docdate').dataset.touched) $('docdate').value = '';
    try {
      if (file.size > MAX_FILE) throw new Error('O ficheiro tem mais de 25 MB. Cole o texto em vez disso.');
      if (/\.docx$/i.test(file.name)) {
        let parts;
        try { parts = await unzip(await file.arrayBuffer(), ['word/document.xml', 'docProps/core.xml']); } catch (err) {
          throw new Error(err.message === 'too big' ? 'O conteúdo do ficheiro é grande demais para ler aqui.' : 'Não foi possível ler este .docx. Abra-o e guarde-o de novo, ou cole o texto.');
        }
        if (!parts['word/document.xml']) throw new Error('Este .docx não tem texto que se consiga ler. Cole o texto em vez disso.');
        $('paste').value = xmlText(parts['word/document.xml']);
        const created = (parts['docProps/core.xml'] || '').match(/<dcterms:created[^>]*>(\d{4}-\d{2}-\d{2})/);
        if (created && !$('docdate').dataset.touched) $('docdate').value = created[1];
      } else if (/\.(txt|md|text)$/i.test(file.name) || file.type.startsWith('text/')) {
        const text = await file.text();
        if (/\u0000/.test(text.slice(0, 4096))) throw new Error('Este ficheiro não é texto. Use .docx ou .txt, ou cole o texto.');
        $('paste').value = text;
      } else if (/\.(doc|rtf|odt|pdf|pages)$/i.test(file.name)) {
        throw new Error(`Ficheiros .${file.name.split('.').pop().toLowerCase()} não são lidos aqui. Guarde-o como .docx, ou copie e cole o texto.`);
      } else {
        throw new Error('Formato não reconhecido. Use .docx ou .txt, ou cole o texto.');
      }
    } catch (err) {
      fileError(err.message || 'Não foi possível ler o ficheiro.');
      return;
    }
    run();
  }

  // ---- finding citations ----------------------------------------------------------------
  // An article number, its ordinal sign, a footnote mark stuck to it, and a letter suffix.
  const NUM = String.raw`(\d{1,4})\s*\.?\s*([º°]|o(?![\wÀ-ÿ]))?(?:[¹²³⁰⁴-⁹]+|(?<=[º°])\d{1,2}(?![\d.,º°]))?(?:\s*-\s*([A-Z])(?![\wÀ-ÿ]))?`;
  const ARTICLE = new RegExp(String.raw`\b(?:artigos?|arts?\.?º?|art\.)\s*` + NUM, 'gi');
  const NEXT = new RegExp(String.raw`^\s*(,|e|a|até)\s*(?:(?:o|ao)\s+)?` + NUM, 'i');
  const NOT_ARTICLE = /^\s*(?:%|€|eur\b|euros?\b|dias\b|anos\b|meses\b|horas\b|por\s+cento|mil\b)/i;
  const NUMS = String.raw`(?:n\.?\s*[º°o]s?|n[º°]s?|n[úu]meros?)\s*(\d{1,3}(?:\s*(?:,|e)\s*\d{1,3}(?![\d]))*)`;
  const ALS = String.raw`(?:al[íi]neas?|als?\.)\s*([a-z]{1,2}\)(?:\s*(?:,|e)\s*[a-z]{1,2}\))*)`;
  const BEFORE = new RegExp(String.raw`(?:${ALS}\s*,?\s*(?:do|da|dos|das)\s+)?(?:${NUMS}\s*,?\s*(?:do|da)\s+)?$`, 'i');
  const AFTER = new RegExp(String.raw`^(?:\s*,?\s*(?:${NUMS}|\/\s*(\d{1,3})(?!\d)))?(?:\s*,?\s*${ALS})?`, 'i');
  // What follows the citation: "do Código Civil", "da Lei n.º 6/2006", "do presente contrato", "do CSC".
  const LEAD = /^\s*,?\s*\(?\s*(?:(d[oa]s?|n[oa]s?|dest[ea]s?|daquel[ea]s?)\s+)?((?:(?:referid|mencionad|citad|aludid|mesm)[oa]s?|present(?:e|es))\s+)?/i;
  const OTHER_ACT = /^(?:lei|leis|decreto|decretos|d\.?\s?l\.?|portaria|regulamento|diretiva|directiva|despacho|resolucao|estatuto|estatutos|regime|contrato|acordo|convencao|tratado|carta|anexo|diploma|codigo|codigos|cod\.|clausula|tabela|lista|norma|normas|constituicao\s+(?!da\s+republica\s+portuguesa|portuguesa))(?![a-z])/;
  const ACRONYM = /^[A-Z][A-Z0-9]{1,7}(?:[a-z]{0,3})?(?![\wÀ-ÿ])/;
  const list = (s, re) => (s ? s.match(re) : null) || [null];

  // How a document names an act that is not one of the codes.
  const KINDS = [
    [/^(?:decreto[\s-]+lei|d\.?\s?-?l\.?)$/, 'decreto-lei'], [/^decreto\s+legislativo\s+regional$/, 'decreto-legislativo-regional'],
    [/^decreto\s+regulamentar$/, 'decreto-regulamentar'], [/^lei\s+organica$/, 'lei-organica'], [/^lei$/, 'lei'],
    [/^portaria$/, 'portaria'], [/^decreto$/, 'decreto'],
  ];
  const NUMBERED = /^(decreto[\s-]+lei|d\.?\s?-?l\.?|decreto\s+legislativo\s+regional|decreto\s+regulamentar|lei\s+org[aâ]nica|lei|portaria|decreto)\s*(?:n\.?\s*[º°o]\s*)?(\d{1,4}(?:-[A-Z])?\/\d{2,4}(?:\/[AM])?)(?:\s*,\s*de\s+\d{1,2}(?:\.º)?\s+de\s+[a-zç]+(?:\s+de\s+\d{4})?)?/i;
  // A document's own parts are not acts: "do presente contrato", "da cláusula 3.ª", "do anexo".
  const OWN_PART = /^(?:presente|contrato|acordo|clausula|anexo|tabela|lista)(?![a-z])/;

  const BARE_ACT = /(^|[^\p{L}\d-])(?=(?:decreto[\s-]+lei|d\.?\s?-?l\.?|decreto\s+regulamentar|lei\s+org[aâ]nica|lei|portaria)\s*(?:n\.?\s*[º°o]\s*)?\d{1,4}(?:-[A-Z])?\/\d{2,4})/giu;

  function actName(text, at) {
    const head = text.slice(at, at + 140);
    const num = head.match(NUMBERED);
    if (num) {
      const kind = fold(num[1]).replace(/\s+/g, ' ');
      const tipo = (KINDS.find(([re]) => re.test(kind)) || [null, null])[1];
      return { name: num[0].trim(), end: at + num[0].length, tipo, num: fullNumber(num[2]) };
    }
    const acr = head.match(ACRONYM);
    if (acr) return { name: acr[0], end: at + acr[0].length, acronym: acr[0].replace(/[a-z]+$/, '') };
    // A name: up to the first punctuation, at most eight words ("Código das Sociedades Comerciais").
    const words = head.match(/^[^,;:.()\n]{3,90}/);
    const name = words ? words[0].split(/\s+/).slice(0, 8).join(' ').replace(/\s+(?:e|ou|que|onde|nos|na|no)$/i, '').trim() : head.slice(0, 30).trim();
    return { name, end: at + name.length, named: name };
  }

  function aliasAt(text, at, aliases) {
    const folded = fold(text.slice(at, at + 120));
    for (const [alias, slug, re] of aliases) {
      const m = folded.match(re);
      if (m) return { slug, end: at + m[0].length };
    }
    return null;
  }

  // The act a citation belongs to: { slug } for one of the codes, { other } for anything
  // else that is named, or null when nothing is named.
  // { slug, end } for one of the codes; { other, end } for another act (other is its name,
  // { own: true } for the document's own parts); { historical } for an earlier code of the
  // same name ("Código Civil de 1867", "o Código de Processo Civil anterior"); null when
  // nothing is named. `last` is the act named before, for "do mesmo diploma".
  function actAfter(text, from, aliases, last) {
    const lead = text.slice(from, from + 60).match(LEAD);
    const at = from + lead[0].length;
    const named = aliasAt(text, at, aliases);
    const folded = fold(text.slice(at, at + 40));
    const qualifier = (lead[2] || '').toLowerCase();
    if (/^(?:mesm|referid|citad|aludid|mencionad)/.test(qualifier) && /^(?:codigo|cod\.|diploma|lei|decreto)/.test(folded)) {
      const end = at + folded.match(/^\S+/)[0].length;
      return last ? { ...last, end } : { other: { name: text.slice(at, end) }, end };
    }
    if (qualifier.startsWith('present')) return { own: true };
    if (named) {
      // An earlier code under the same name is not the code in force.
      const tail = fold(text.slice(named.end, named.end + 40));
      const year = tail.match(/^\s*,?\s*de\s+(1[89]\d\d|20\d\d)(?!\d)/);
      const since = (aliases.years || {})[named.slug];
      if ((year && (+year[1] < 1900 || (since && +year[1] < since))) || /^\s*,?\s*(?:anterior|revogad[oa])(?![a-z])/.test(tail)) {
        const extra = tail.match(/^\s*,?\s*(?:de\s+\d{4}|anterior|revogad[oa])/)[0].length;
        return { historical: true, slug: named.slug, end: named.end + extra };
      }
      return named;
    }
    if (!lead[1]) return null; // "o artigo 1083.º regula…": nothing named
    if (OWN_PART.test(folded)) return { own: true };
    if (OTHER_ACT.test(folded) || ACRONYM.test(text.slice(at, at + 12))) {
      const act = actName(text, at);
      return { other: act, end: act.end };
    }
    return null;
  }

  // A contract's own headings ("Artigo 5.º (Renda)", "ARTIGO 5.º – Renda") are not citations.
  function isHeading(text, start, end) {
    const lineStart = text.lastIndexOf('\n', start - 1) + 1;
    if (!/^[\s>*#\-–—]*$/.test(text.slice(lineStart, start))) return false;
    return /^[ \t]*(?:\([^\n)]*\)|[-–—:.][^\n]*|[A-ZÀ-Ý][^\n.]{0,80})?[ \t]*(?:\n|$)/.test(text.slice(end, end + 120));
  }

  // `all`: also the citations of other acts and of earlier codes, as rows that are not checked.
  function find(raw, aliases, fallback, all = false) {
    const text = raw.replace(/­/g, '').replace(/[   ]/g, ' ');
    const found = [];
    const spans = []; // where each article citation, with its act, sits in the text
    let lastNamed = null;
    for (const m of text.matchAll(ARTICLE)) {
      if (NOT_ARTICLE.test(text.slice(m.index + m[0].length))) continue;
      const ordinal = !!m[2];
      const arts = [[m[1], m[3], null]];
      let end = m.index + m[0].length;
      for (;;) {
        const n = text.slice(end).match(NEXT);
        if (!n || (ordinal && !n[3] && !n[4]) || NOT_ARTICLE.test(text.slice(end + n[0].length))) break;
        arts.push([n[2], n[4], n[1].toLowerCase()]);
        end += n[0].length;
      }
      // "1095.º a 1098.º e 1100.º": every range opened by "a" or "até" is filled in.
      const keys = [];
      arts.forEach(([num, sfx, sep], i) => {
        const prev = arts[i - 1];
        if ((sep === 'a' || sep === 'até') && prev && !prev[1] && !sfx && +num > +prev[0] && +num - +prev[0] <= 40) {
          for (let k = +prev[0] + 1; k < +num; k++) keys.push(String(k));
        }
        keys.push(num + (sfx ? '-' + sfx.toUpperCase() : ''));
      });
      const before = arts.length === 1 ? text.slice(Math.max(0, m.index - 80), m.index).match(BEFORE) : null;
      let numeros = before && before[2], alineas = before && before[1];
      const start = m.index - (before ? before[0].length : 0);
      if (arts.length === 1) {
        const after = text.slice(end).match(AFTER);
        if (after && after[0]) {
          numeros = numeros || after[1] || after[2];
          alineas = alineas || after[3];
          end += after[0].length;
        }
        if (!before?.[0] && !(after && after[0]) && isHeading(text, m.index, end)) continue;
      }
      const act = actAfter(text, end, aliases, lastNamed);
      if (act && act.own) continue; // the document's own clauses and annexes
      if (act && (act.slug || act.other)) lastNamed = act.historical ? null : act.other ? { other: act.other } : { slug: act.slug };
      // An article of another act, or of an earlier code: kept as a row, not checked here.
      const other = act && act.other ? act.other : null;
      const historical = !!(act && act.historical);
      if ((other || historical) && !all) continue;
      const slug = other || historical ? null : act ? act.slug : fallback;
      const quote = text.slice(start, act ? act.end : end).replace(/\s+/g, ' ').trim();
      const many = keys.length > 1;
      for (const key of keys) {
        for (const numero of many ? [null] : list(numeros, /\d{1,3}/g)) {
          for (const alinea of many ? [null] : list(alineas, /[a-z]{1,2}(?=\))/gi)) {
            const c = { quote, slug, named: !!act, key, numero, alinea: alinea && alinea.toLowerCase() };
            if (other) c.other = other;
            if (historical) c.historical = act.slug;
            found.push(c);
          }
        }
      }
      spans.push([start, act ? act.end : end]);
    }
    // An act named without an article ("e do Decreto-Lei n.º 160/2006", "o Decreto-Lei n.º
    // 321-B/90"): a row too, so a revoked act a contract relies on is not left out of the report.
    if (all) {
      const own = new Set(Object.values(codes || {}).map((c) => String(c.id || '').replace(/^pt\/[^/]+\//, '')));
      for (const m of text.matchAll(BARE_ACT)) {
        const at = m.index + m[1].length;
        // Inside a citation, or restating its act right after it: "artigo 9.º do NRAU (Lei n.º 6/2006)".
        if (spans.some(([a, b]) => (at >= a && at < b) || (at >= b && /^[\s(]*$/.test(text.slice(b, at))))) continue;
        const named = actName(text, at);
        if (!named.tipo || own.has(named.num.toLowerCase())) continue; // a code's own act is the code
        found.push({ quote: named.name, slug: null, named: true, key: '', numero: null, alinea: null, other: named, bare: true });
      }
    }
    return found;
  }

  // Abbreviations lawyers write that the codes' own aliases lack.
  const EXTRA = { cc: ['cciv.', 'c.civ.', 'cciv', 'c. civ.'], cpc: ['ncpc', 'n.c.p.c.', 'novo cpc', 'novo código de processo civil'] };
  function aliasTable(all) {
    const out = [];
    out.years = {};
    for (const [slug, c] of Object.entries(all)) {
      // The year of the act that approved the code in force: an older year names an older code.
      const year = String(c.id || '').match(/\/(\d{4})(?:-|$)/);
      if (year) out.years[slug] = +year[1];
      for (const a of [...c.aliases, ...(EXTRA[slug] || [])]) {
        const alias = fold(a);
        out.push([alias, slug, new RegExp('^' + reEsc(alias).replace(/\\\.\s*|\s+/g, (x) => (x.startsWith('\\') ? '\\.\\s*' : '\\s+')) + '(?=$|[^a-z0-9])')]);
      }
    }
    out.sort((x, y) => y[0].length - x[0].length);
    return out;
  }

  // ---- judging them ---------------------------------------------------------------------
  // An act outside the codes: named, with what DRE's catalog says of it, never judged.
  function otherAct(c, cat, nCodes) {
    const o = c.other;
    let row = null;
    if (cat) {
      if (o.tipo && o.num) row = cat.byNumber.get(o.tipo + '|' + o.num) || null;
      else if (o.acronym) {
        const re = new RegExp('-\\s*' + reEsc(o.acronym) + '\\s*$');
        const hits = cat.rows.filter((r) => re.test(r.d));
        row = hits.length === 1 ? hits[0] : null;
      } else if (o.named && o.named.split(/\s+/).length >= 3) {
        const name = fold(o.named);
        const hits = cat.rows.filter((r) => { const d = fold(r.d); return d === name || d.startsWith(name + ' -') || d.startsWith(name + ' ('); });
        row = hits.length === 1 ? hits[0] : null;
      }
    }
    let note;
    if (row) {
      if (row.f & REPEALED_CITED) note = 'revogado e ainda citado';
      else if (row.f & NONE_IN_FORCE) note = 'nenhum artigo lido como em vigor no DRE: confirme';
      else if (row.f & PENDING) note = 'revogação já publicada';
      else note = 'consolidado no DRE';
    } else if (o.tipo && cat) note = 'não consolidado no DRE: confirme se está em vigor';
    else note = cat ? 'não identificado no catálogo do DRE' : 'catálogo do DRE indisponível';
    return {
      act: row ? row.title : o.name, actHref: row ? row.url : null, actNote: note, actDesc: row ? row.d : '',
      state: 'other', status: `fora dos ${nCodes} códigos`, since: `Não verificado aqui · ${note}`,
    };
  }

  const labelOf = (c) => !c.key ? 'Diploma' : `Art. ${c.key.replace('-', '.º-')}${c.key.includes('-') ? '' : '.º'}` + (c.numero ? `, n.º ${c.numero}` : '') + (c.alinea ? `, alínea ${c.alinea})` : '');

  function judge(c, data, docDate, dataDate = asOf) {
    const label = labelOf(c);
    if (c.historical) return { label, href: null, state: 'historical', status: 'versão histórica', since: 'Cita uma versão anterior do código: não verificada' };
    if (!c.slug) return { label, href: null, state: 'unknown', status: 'código?', since: 'O documento não diz de que código é. Escolha-o acima.' };
    const art = Object.hasOwn(data, c.key) ? data[c.key] : null;
    const href = `${base}${c.slug}/${encodeURIComponent(c.key)}.html`;
    if (!art) return { label, href: null, state: 'missing', status: 'não existe', since: '' };
    const [status, version, epi, lastAct, unitMap, effective] = art;
    let anchor = '';
    if (c.numero && c.alinea) anchor = `n-${c.numero}-al-${c.alinea.toLowerCase()}`;
    else if (c.numero) anchor = `n-${c.numero}`;
    else if (c.alinea) anchor = `al-${c.alinea.toLowerCase()}`;
    const row = { label, epi, href: href + (anchor ? '#' + anchor : '') };
    if (status !== 'in_force') return { ...row, state: 'gone', status: 'revogado', since: lastAct ? `Revogado · ${lastAct}` : 'Revogado' };
    if (anchor && !Object.hasOwn(unitMap, anchor)) return { ...row, state: 'missing', status: 'não existe', since: 'O artigo não tem esta divisão' };
    // DRE dates a repealed número or alínea only through its article's wording.
    if (anchor && unitMap[anchor] !== 'in_force') return { ...row, state: 'gone', status: 'revogado', since: `Revogado · redação do artigo de ${day(version)}` };
    // DRE already shows a wording that takes effect after the data's date (CPC 549.º, from 10
    // Jun 2027): until then the earlier one applies, and it is not "alterado".
    if (effective && (!dataDate || effective > dataDate)) return { ...row, state: 'scheduled', status: 'em vigor', since: `Alteração agendada · efeitos a ${day(effective)}${lastAct ? ' · ' + lastAct : ''}` };
    if (docDate && version && version > docDate) return { ...row, state: 'changed', status: 'em vigor', since: `Alterado · ${lastAct || 'redação de ' + day(version)}` };
    // Without the document's date nothing can be said about changes since: only the wording's date.
    if (!docDate) return { ...row, state: 'inforce', status: 'em vigor', since: `Redação de ${day(version)}` };
    return { ...row, state: 'same', status: 'em vigor', since: 'Sem alterações' };
  }

  const ORDER = ['missing', 'gone', 'changed', 'scheduled', 'unknown', 'other', 'historical', 'same', 'inforce'];
  let runs = 0;
  async function run() {
    const ticket = ++runs;
    fileError('');
    const text = $('paste').value;
    if (!text.trim()) { $('summary').innerHTML = ''; $('result').innerHTML = ''; return; }
    try {
      const aliases = aliasTable(await codesData());
      // The default code is the one the document's own citations name most.
      if (!$('defcode').dataset.touched) {
        const tally = {};
        for (const c of find(text, aliases, null)) if (c.named) tally[c.slug] = (tally[c.slug] || 0) + 1;
        const top = Object.entries(tally).sort((a, b) => b[1] - a[1])[0];
        $('defcode').value = top ? top[0] : '';
      }
      const found = find(text, aliases, $('defcode').value || null, true);
      const docDate = $('docdate').value;
      const nCodes = Object.keys(codes).length;
      const cat = found.some((c) => c.other) ? await catalogData() : null;
      const rows = new Map();
      for (const c of found) {
        const act = c.other ? otherAct(c, cat, nCodes) : null;
        const data = c.slug ? await unitsOf(c.slug) : {};
        const id = `${c.slug}|${c.historical || ''}|${act ? fold(act.act) : ''}|${c.key}|${c.numero || ''}|${c.alinea || ''}`;
        if (rows.has(id)) { rows.get(id).times++; continue; }
        rows.set(id, act ? { ...c, label: labelOf(c), ...act, href: null, epi: '', times: 1 } : { ...c, ...judge(c, data, docDate), times: 1 });
      }
      if (ticket !== runs) return; // a newer check has started
      show([...rows.values()].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state)), docDate);
    } catch {
      if (ticket !== runs) return;
      $('summary').innerHTML = '<span class="bad">Não foi possível carregar os dados dos códigos. Tente de novo.</span>';
      $('result').innerHTML = '';
    }
  }

  // The summary as [tone, words]: the chips on the page and the first lines of the report.
  function summarize(list) {
    const n = (s) => list.filter((r) => r.state === s).length;
    const out = [['', `${list.length} ${list.length === 1 ? 'citação encontrada' : 'citações encontradas'}`]];
    if (n('gone')) out.push(['bad', `${n('gone')} revogada${n('gone') > 1 ? 's' : ''}`]);
    if (n('missing')) out.push(['bad', `${n('missing')} não existe${n('missing') > 1 ? 'm' : ''}`]);
    if (n('changed')) out.push(['warn', `${n('changed')} alterada${n('changed') > 1 ? 's' : ''} desde o documento`]);
    if (n('scheduled')) out.push(['warn', `${n('scheduled')} com alteração agendada`]);
    if (n('unknown')) out.push(['warn', `${n('unknown')} sem código indicado`]);
    if (n('other')) out.push(['warn', `${n('other')} não verificada${n('other') > 1 ? 's' : ''} (outros diplomas)`]);
    if (n('historical')) out.push(['warn', n('historical') > 1 ? `${n('historical')} de versões históricas, não verificadas` : '1 de versão histórica, não verificada']);
    if (n('same')) out.push(['ok', `${n('same')} sem alterações`]);
    if (n('inforce')) out.push(['', `${n('inforce')} em vigor`]);
    return out;
  }

  let last = null;
  function show(list, docDate) {
    last = list.length ? { list, docDate } : null;
    $('export').hidden = !last;
    $('export-msg').textContent = '';
    printHead();
    $('summary').innerHTML = list.length ? summarize(list).map(([tone, words]) => `<span${tone ? ` class="${tone}"` : ''}>${esc(words)}</span>`).join('') : '<span>Nenhuma citação encontrada</span>';
    if (!list.length) { $('result').innerHTML = ''; return; }
    const tone = { missing: 'bad-t', gone: 'bad-t', changed: 'warn-t', scheduled: 'warn-t', unknown: 'warn-t', other: 'warn-t', historical: 'warn-t', same: '', inforce: '' };
    const cell = (r) => {
      if (r.state === 'other') {
        const act = r.actHref ? `<a href="${esc(r.actHref)}" rel="noopener">${esc(r.act)}</a>` : esc(r.act);
        return `${esc(r.label)} · ${act}${r.actDesc ? `<span class="sub">${esc(r.actDesc.length > 120 ? r.actDesc.slice(0, 117) + '…' : r.actDesc)}</span>` : ''}`;
      }
      const label = `${esc(r.label)} · ${esc(codeOf(r))}`;
      return (r.href ? `<a href="${r.href}">${label}</a>` : label) + (r.epi ? `<span class="sub">${esc(r.epi)}</span>` : '');
    };
    const body = list.map((r) => `<tr>
      <th scope="row" class="q">${esc(r.quote)}${r.times > 1 ? ` <span class="sub">${r.times} vezes</span>` : ''}${r.named || !r.slug ? '' : ' <span class="sub">código por omissão</span>'}</th>
      <td>${cell(r)}</td>
      <td><span class="${tone[r.state]}">${esc(r.status)}</span></td>
      <td>${esc(r.since)}</td></tr>`).join('');
    const head = docDate ? `Desde ${day(docDate)}` : 'Redação';
    $('result').innerHTML = `<div class="tbl"><table><thead><tr><th scope="col" style="width:30%">No documento</th><th scope="col" style="width:30%">Disposição</th><th scope="col" style="width:14%">Estado</th><th scope="col" style="width:26%">${head}</th></tr></thead><tbody>${body}</tbody></table></div>`;
  }

  // ---- the report, out of the page ---------------------------------------------------------
  // Plain text, CSV and print. Made here from what is on the screen; nothing is sent anywhere.
  const absolute = (href) => {
    if (!href) return '';
    try { return new URL(href, location.href).href; } catch { return href; }
  };
  const codeOf = (r) => (r.state === 'other' ? r.act : r.historical ? r.historical.toUpperCase() + ' (versão histórica)' : r.slug ? r.slug.toUpperCase() : '?');

  function reportText(list, docDate, dataDate, today) {
    const lines = [
      'Verificação de citações — portugalean',
      `Relatório de ${day(today)}. As citações dos códigos foram comparadas com o texto consolidado do DRE em vigor a ${day(dataDate)}; as de outros diplomas e de versões históricas foram listadas, não verificadas. Sem valor legal: a versão oficial é a do Diário da República.`,
      docDate ? `Data do documento: ${day(docDate)}.` : 'Documento sem data indicada.',
      summarize(list).map(([, words]) => words).join(' · '),
      '',
    ];
    list.forEach((r, i) => {
      lines.push(`${i + 1}. «${r.quote}»${r.times > 1 ? ` (${r.times} vezes)` : ''}`);
      lines.push(`   ${r.label} · ${codeOf(r)}${r.epi ? ` (${r.epi})` : ''} — ${r.status}${r.since ? ` — ${r.since}` : ''}`);
      if (r.href || r.actHref) lines.push(`   ${absolute(r.href || r.actHref)}`);
    });
    return lines.join('\n') + '\n';
  }

  // Semicolons, as a spreadsheet set to Portuguese expects; a cell that would start a formula
  // is prefixed with an apostrophe, so a quote from the document cannot run as one.
  function csv(list, docDate) {
    const cell = (v) => {
      let s = String(v ?? '');
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const head = ['No documento', 'Vezes', 'Disposição', 'Código ou diploma', 'Epígrafe ou sumário', 'Estado', docDate ? `Desde ${day(docDate)}` : 'Redação', 'Ligação'];
    const rows = list.map((r) => [r.quote, r.times, r.label, codeOf(r), r.epi || r.actDesc || '', r.status, r.since, absolute(r.href || r.actHref)]);
    return '﻿' + [head, ...rows].map((row) => row.map(cell).join(';')).join('\r\n') + '\r\n';
  }

  const todayIso = () => new Date().toISOString().slice(0, 10);
  const say = (msg) => { $('export-msg').textContent = msg; };

  async function copyReport() {
    if (!last) return;
    const text = reportText(last.list, last.docDate, asOf, todayIso());
    try {
      await navigator.clipboard.writeText(text);
      say('Relatório copiado.');
    } catch {
      // Older browsers, or a page without clipboard permission: a hidden textarea.
      const area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.className = 'sr';
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand && document.execCommand('copy');
      area.remove();
      say(ok ? 'Relatório copiado.' : 'Não foi possível copiar. Use Imprimir ou o CSV.');
    }
  }

  function downloadCsv() {
    if (!last) return;
    const blob = new Blob([csv(last.list, last.docDate)], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `verificacao-citacoes-${todayIso()}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    say('CSV descarregado.');
  }

  // The printed page says what it was checked against, whichever way it is printed.
  function printHead() {
    $('print-head').textContent = last ? `portugalean · relatório de ${day(todayIso())}; citações dos códigos comparadas com o texto consolidado do DRE em vigor a ${day(asOf)}, sem valor legal. Outros diplomas: listados, não verificados.` + (last.docDate ? ` Documento de ${day(last.docDate)}.` : ' Documento sem data indicada.') : '';
  }

  function printReport() {
    if (!last) return;
    printHead();
    window.print();
  }

  $('file').addEventListener('change', (ev) => ev.target.files[0] && readFile(ev.target.files[0]));
  const drop = $('drop');
  drop.addEventListener('dragover', (ev) => { ev.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (ev) => { ev.preventDefault(); drop.classList.remove('over'); if (ev.dataTransfer.files[0]) readFile(ev.dataTransfer.files[0]); });
  $('run').addEventListener('click', run);
  $('copy').addEventListener('click', copyReport);
  $('csv').addEventListener('click', downloadCsv);
  $('print').addEventListener('click', printReport);
  if (window.addEventListener) window.addEventListener('beforeprint', printHead);
  $('docdate').addEventListener('change', () => { $('docdate').dataset.touched = $('docdate').value ? '1' : ''; run(); });
  $('defcode').addEventListener('change', () => { $('defcode').dataset.touched = '1'; run(); });

  // Exposed for the tests.
  window.portalCheck = { find, judge, unzip, fold, xmlText, aliasTable, reportText, csv, summarize, otherAct, catalogIndex, fullNumber };
})();
