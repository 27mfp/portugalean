// "Melhorar esta página": fills each link with the project's issue form, prefilled, and a
// machine-readable block (schemas/contribution.schema.json). Built here rather than in every
// article page, to keep 6,000 pages small; without scripts the links open the empty form.
// The form's options are written into this file at build time (features/contribute.py), so
// they always match the form. Nothing is sent: the reader submits the issue on GitHub.
(() => {
  const FORM = /*FORM*/ null;
  if (!FORM) return;
  for (const box of document.querySelectorAll('.improve[data-article]')) {
    const { article, page, label } = box.dataset;
    for (const a of box.querySelectorAll('a[data-kind]')) {
      const kind = a.dataset.kind;
      const data = { v: 1, kind, as_of: FORM.as_of, page, article };
      const params = new URLSearchParams({ title: `Remissão: ${label}`, article: label, kind: FORM.kinds[kind] || '', data: JSON.stringify(data) });
      a.href = `${FORM.url}&${params}`;
    }
  }
})();
