// Readings of the candidates. For now they reach the project through its GitHub issue form,
// prefilled; the owner merges them. The dropdown texts come from the form itself (build time).
// The link is a plain link kept up to date, so it works wherever pop-up windows are refused.
//
// The page is a queue: one candidate at a time, Saltar to put it at the end, and the next
// three below. What the visitor skipped or sent is kept in this browser only (localStorage).
// Without this script every card is on the page.
(() => {
  const url = document.querySelector('meta[name="issue-url"]').content;
  const verdicts = JSON.parse(document.querySelector('meta[name="issue-verdicts"]').content);
  const names = JSON.parse(document.querySelector('meta[name="code-names"]')?.content || '{}');
  const $ = (id) => document.getElementById(id);
  const cards = [...document.querySelectorAll('section.card')];
  const byId = new Map(cards.map((c) => [c.dataset.id, c]));

  // ---- the visitor's own state, in this browser -------------------------------------------
  const KEY = 'portugalean.review';
  const load = () => {
    try {
      const s = JSON.parse(localStorage.getItem(KEY) || '{}');
      return { skipped: Array.isArray(s.skipped) ? s.skipped : [], sent: Array.isArray(s.sent) ? s.sent : [] };
    } catch { return { skipped: [], sent: [] }; }
  };
  const state = load();
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* private mode: the queue still works for this visit */ } };

  // ---- the form link -------------------------------------------------------------------
  for (const card of cards) {
    const id = card.dataset.id;
    const link = card.querySelector('a.send');
    const update = () => {
      const picked = card.querySelector('input[type="radio"]:checked');
      const params = new URLSearchParams({ title: `${id}: `, finding: id });
      if (picked) params.set('verdict', verdicts[+picked.value] || '');
      const why = card.querySelector('textarea').value.trim();
      if (why) params.set('explanation', why);
      link.href = `${url}&${params}`;
    };
    card.addEventListener('change', update);
    card.addEventListener('input', update);
    link.addEventListener('click', () => {
      if (!state.sent.includes(id)) state.sent.push(id);
      state.skipped = state.skipped.filter((x) => x !== id);
      save();
      mark();
    });
  }

  // ---- the queue -------------------------------------------------------------------------
  // Only a code the page knows filters the queue; anything else in the address is ignored.
  const asked = new URLSearchParams(location.search).get('codigo');
  const code = asked && Object.hasOwn(names, asked) ? asked : null;
  const inCode = (c) => !code || c.dataset.code === code;
  // The server's order (no lawyer reading first, then the program's rank), with what this
  // visitor skipped after the rest, in the order skipped, and what they sent at the end.
  function order() {
    const pool = cards.filter(inCode);
    const rank = (c) => {
      const id = c.dataset.id;
      if (state.sent.includes(id)) return 2e6 + state.sent.indexOf(id);
      if (state.skipped.includes(id)) return 1e6 + state.skipped.indexOf(id);
      return cards.indexOf(c);
    };
    return pool.sort((a, b) => rank(a) - rank(b));
  }

  let current = null;
  let showAll = false;
  const queue = $('queue');
  const next = $('next');

  function mark() {
    for (const c of cards) {
      const sent = state.sent.includes(c.dataset.id);
      c.classList.toggle('sent', sent);
      c.querySelector('.sent-note').hidden = !sent;
    }
    const mine = state.sent.length;
    $('mine').textContent = mine ? `· enviou ${mine} deste navegador` : '';
    $('skip').textContent = current && state.sent.includes(current.dataset.id) ? 'Seguinte' : 'Saltar';
  }

  function show(card, focus) {
    const list = order();
    if (!card || !list.includes(card)) card = list[0];
    current = card || null;
    for (const c of cards) c.hidden = showAll ? !inCode(c) : c !== current;
    const pos = current ? list.indexOf(current) : -1;
    $('qpos').textContent = current ? `${pos + 1} de ${list.length} na fila` : 'Nada na fila';
    // The next three, after the current one, wrapping round.
    const after = list.length > 1 ? [...list.slice(pos + 1), ...list.slice(0, pos)].slice(0, 3) : [];
    next.querySelector('ol').innerHTML = '';
    for (const c of after) {
      const li = document.createElement('li');
      const a = document.createElement('a');
      a.href = '#' + c.dataset.id;
      a.textContent = c.querySelector('h2 a').textContent;
      const tag = document.createElement('span');
      tag.className = 'code';
      tag.textContent = ' ' + c.dataset.code.toUpperCase() + (+c.dataset.read ? '' : ' · sem jurista');
      li.append(a, tag);
      next.querySelector('ol').append(li);
    }
    next.hidden = showAll || !after.length;
    $('skip').hidden = showAll || list.length < 2;
    mark();
    if (focus && current) current.querySelector('h2').focus();
  }

  function go(card, focus) {
    show(card, focus);
    if (current && !showAll) history.replaceState(null, '', location.pathname + location.search + '#' + current.dataset.id);
  }

  $('skip').addEventListener('click', () => {
    if (!current) return;
    const id = current.dataset.id;
    const list = order();
    const following = list[(list.indexOf(current) + 1) % list.length];
    if (!state.sent.includes(id)) {
      state.skipped = state.skipped.filter((x) => x !== id);
      state.skipped.push(id);
      save();
    }
    go(following, true);
  });
  $('all').addEventListener('click', () => {
    showAll = !showAll;
    $('all').setAttribute('aria-pressed', String(showAll));
    $('all').textContent = showAll ? 'Uma de cada vez' : 'Ver todas';
    show(current, false);
  });
  window.addEventListener('hashchange', () => {
    const card = byId.get(location.hash.slice(1));
    if (card) { showAll = false; $('all').setAttribute('aria-pressed', 'false'); $('all').textContent = 'Ver todas'; show(card, true); }
  });

  if (code && Object.hasOwn(names, code)) {
    const a = document.createElement('a');
    a.href = location.pathname;
    a.textContent = 'todos os códigos';
    $('qcode').append(`Só ${names[code]} · `, a);
  }
  queue.hidden = false;
  go(byId.get(location.hash.slice(1)), false);
})();
