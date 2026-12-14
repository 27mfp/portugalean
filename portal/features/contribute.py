"""Ways for readers to correct and enrich the data: each opens one of the project's GitHub
issue forms, prefilled, with a machine-readable block (schemas/contribution.schema.json) that
says what the contribution is about. The site sends nothing itself; the reader submits the
issue, and the owner merges it (subjects: `portal/subjects_seed.py apply`).

Prefilled values must match the forms, as the review page's do: field ids and dropdown
options are read from the form files at build time, and the tests check every link."""

from __future__ import annotations

import json
from urllib.parse import urlencode

import build as core
import features as F

FORMS = core.ROOT / ".github" / "ISSUE_TEMPLATE"
CITATION_FORM = "remissao.yml"
SUBJECT_FORM = "materia.yml"

# The site's words for each kind -> the kind in the data block and the form's dropdown option
# (picked by position, so a reworded option in the form still matches).
ARTICLE_KINDS = [
    ("wrong_citation", "Assinalar remissão errada"),
    ("missing_citation", "Assinalar remissão em falta"),
    ("related_act", "Sugerir diploma relacionado"),
]
SUBJECT_ACTIONS = ["subject_add_act", "subject_confirm", "subject_withdraw", "subject_new"]


def form_fields(form: str) -> dict[str, list[str]]:
    """Field id -> dropdown options ([] for other fields) of an issue form. The same reading
    as build.issue_options, for any form."""
    fields: dict[str, list[str]] = {}
    current, listing = None, False
    for line in (FORMS / form).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- type:"):
            current, listing = None, False
        elif stripped.startswith("id: ") and current is None:
            current = stripped[4:]
            fields[current] = []
        elif current and stripped == "options:":
            listing = True
        elif current and listing:
            if stripped.startswith("- ") and not stripped.startswith("- label:"):
                fields[current].append(stripped[2:])
            elif stripped:
                listing = False
    return fields


_cache: dict[str, dict[str, list[str]]] = {}


def options(form: str, field: str) -> list[str]:
    if form not in _cache:
        _cache[form] = form_fields(form)
    return _cache[form].get(field, [])


def block(c, kind: str, page: str, **about: str) -> str:
    data = {"v": 1, "kind": kind, "as_of": c.as_of, "page": page, **{k: v for k, v in about.items() if v}}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def issue_url(form: str, params: dict[str, str]) -> str:
    return f"{core.REPO}/issues/new?template={form}&" + urlencode(params)


def article_link(c, article: dict, kind: str) -> str:
    inst = c.instruments[article["instrument_id"]]
    page = f"{inst['slug']}/{core.article_key(inst, article['id'])}.html"
    label = c.label(article["id"])
    index = [k for k, _ in ARTICLE_KINDS].index(kind)
    return issue_url(CITATION_FORM, {
        "title": f"Remissão: {label}",
        "article": label,
        "kind": options(CITATION_FORM, "kind")[index],
        "data": block(c, kind, page, article=article["id"]),
    })


def subject_link(c, subject: dict, kind: str, entry: dict | None = None, name: str = "") -> str:
    """A prefilled subject form: suggest an act, confirm or withdraw `entry`, propose a subject."""
    action = options(SUBJECT_FORM, "action")[SUBJECT_ACTIONS.index(kind)]
    slug = subject.get("slug", "")
    params = {
        "title": f"Matéria: {subject.get('title', '')}{' — ' + name if name else ''}".rstrip(": "),
        "subject": subject.get("title", ""),
        "action": action,
    }
    if name:
        params["entry"] = name
    if entry and entry.get("role") in options(SUBJECT_FORM, "role"):
        params["role"] = entry["role"]
    page = f"materias/{slug}.html" if slug else "materias/index.html"
    params["data"] = block(c, kind, page, subject=slug, entry=entry["id"] if entry else "")
    return issue_url(SUBJECT_FORM, params)


F.script("contribute.js", ("article",))


@F.article("end", order=80)
def improve(c, article: dict, base: str) -> str:
    """Three links; contribute.js gives them their prefilled addresses (article_link computes
    the same in Python, and the tests compare the two)."""
    inst = c.instruments[article["instrument_id"]]
    page = f"{inst['slug']}/{core.article_key(inst, article['id'])}.html"
    plain = core.e(issue_url(CITATION_FORM, {}).rstrip("&"))
    links = " · ".join(f'<a href="{plain}" data-kind="{kind}">{words}</a>' for kind, words in ARTICLE_KINDS)
    return f"""<section class="improve" aria-labelledby="improve-h" data-article="{core.e(article['id'])}" data-page="{core.e(page)}" data-label="{core.e(c.label(article['id']))}">
  <h2 id="improve-h">Melhorar esta página</h2>
  <p>{links}</p>
  <p class="meta">Abre o formulário do projeto no GitHub, já preenchido; só é registado o que lá submeter.</p>
</section>"""


@F.page(order=90)
def write_script(c, out) -> None:
    """The form's options and the snapshot date, into the script the article pages load."""
    form = {"url": issue_url(CITATION_FORM, {}).rstrip("&"), "as_of": c.as_of,
            "kinds": {kind: options(CITATION_FORM, "kind")[i] for i, (kind, _) in enumerate(ARTICLE_KINDS)}}
    path = out / "assets" / "contribute.js"
    text = path.read_text(encoding="utf-8")
    # The data goes into a script: "<" is escaped so no "</script>" can close it.
    path.write_text(text.replace("/*FORM*/ null", json.dumps(form, ensure_ascii=False).replace("<", "\\u003c")), encoding="utf-8")
