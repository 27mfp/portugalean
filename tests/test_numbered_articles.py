"""Read the source first: a citation cut short by the parser cannot be checked by Lean."""

import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ptlaw import paths, schema
from ptlaw.analysis import model as M
from ptlaw.analysis.pipeline import ArticleContext, Corpus, extract_and_resolve, resolve_citation
from ptlaw.db import connect
from ptlaw.ingestion.export import import_snapshot
from ptlaw.parsers.references import build_citations, tokenize
from tests.support import AS_OF, quiet

CIRC = "pt/lei/2/2014#b1"
CT = "pt/lei/7/2009#b1"


class NumberedArticles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        db = Path(tmp.name) / "codes.sqlite"
        import_snapshot(AS_OF, db_path=db, log=quiet)
        with patch.object(paths, "DB_PATH", db):
            extract_and_resolve(log=quiet)
        cls.conn = connect(db)
        cls.addClassCleanup(cls.conn.close)
        cls.corpus = Corpus(cls.conn)

    def test_whole_article_against_the_source(self):
        # CIRC 75.º-A in the committed snapshot. Include repetitions and the open set.
        source = f"{CIRC}/art-75-A"
        actual = [tuple(row) for row in self.conn.execute(
            "SELECT source_id, quote, status, target_id FROM reference WHERE source_article_id=? ORDER BY id", (source,)
        )]
        self.assertEqual(actual, [
            (f"{source}/n-1", "artigo 74.º", M.RESOLVED, f"{CIRC}/art-74"),
            (f"{source}/n-2", "n.º 3 do artigo 67.º", M.RESOLVED, f"{CIRC}/art-67/n-3"),
            (f"{source}/n-2", "artigo 74.º", M.RESOLVED, f"{CIRC}/art-74"),
            (f"{source}/n-2", "n.os 2 e 3 do referido artigo 67.º", M.RESOLVED, f"{CIRC}/art-67/n-2"),
            (f"{source}/n-2", "n.os 2 e 3 do referido artigo 67.º", M.RESOLVED, f"{CIRC}/art-67/n-3"),
            (f"{source}/n-3", "números anteriores", M.UNSUPPORTED, source),
            (f"{source}/n-3", "artigo 74.º", M.RESOLVED, f"{CIRC}/art-74"),
        ])

    def test_same_words_in_an_approving_decree_or_another_body(self):
        # A quotation and its operative text can occur in two different numbering bodies.
        rows = self.conn.execute(
            "SELECT source_id, status, target_id FROM reference WHERE quote=? OR (quote=? AND source_scope='other_body') "
            "ORDER BY source_id", ("n.º 1 do mesmo artigo 11.º", "n.os 2 e 3 do referido artigo 67.º")
        )
        self.assertEqual([tuple(row) for row in rows], [
            ("pt/dec-lei/102/2008#b0/art-3/n-1", M.UNSUPPORTED, None),
            ("pt/dec-lei/102/2008#b2/art-26/n-6", M.AMBIGUOUS, None),
            ("pt/lei/2/2014#b0/art-3", M.UNSUPPORTED, None),
        ])

    def test_damaged_link_preserves_the_original_text_and_the_eu_act(self):
        # CIRC 95.º, n.º 3. Retain the source's CE spelling and its replacement character.
        quote = ('artigo 2.º da Diretiva n.º <a href="eurlex.asp?ano=2011&id=311L0096" '
                 'title="Link para Directiva da Comunidade Europeia!\ufffd2011/96/CE</a>')
        rows = self.conn.execute(
            "SELECT quote, target_instrument_text, status, target_id FROM reference WHERE source_id=? AND quote LIKE 'artigo 2.%'",
            (f"{CIRC}/art-95/n-3",),
        )
        self.assertEqual([tuple(r) for r in rows], [(quote, "Diretiva n.º 2011/96/CE", M.EU, None)])

    def test_cee_is_not_shortened_to_ce(self):
        # CIRC 53.º repeats this directive in two different paragraphs.
        rows = self.conn.execute(
            "SELECT source_id, quote, target_instrument_text, status FROM reference "
            "WHERE source_article_id=? AND quote LIKE '%90/435%' ORDER BY id", (f"{CIRC}/art-53",)
        )
        self.assertEqual([(source, quote.endswith("90/435/CEE</a>"), name, status) for source, quote, name, status in rows],
                         [(f"{CIRC}/art-53/n-{n}", True, "Diretiva n.º 90/435/CEE", M.EU) for n in (5, 6)])

    def test_four_letter_ranges_and_unindexed_articles(self):
        # Portarias 268/2025/1 and 86/2026/1, art. 2.º, add sections of a regulation.
        for first, last in (("ZZZ", "DDDD"), ("EEEE", "IIII")):
            text = f"que integra os artigos 230.º-{first} a 230.º-{last}."
            citation, = build_citations(text, tokenize(text, self.corpus.known_pattern))
            self.assertEqual([(i.value, i.range_role) for i in citation.artigo.items],
                             [(f"230-{first}", "start"), (f"230-{last}", "end")])
        # The snapshot stores these articles under fragment IDs. A fragment
        # with no indexed designation is insufficient evidence of absence.
        with patch.dict(self.corpus.unread, {("pt/lei/7/2009", "230-EEEE"): "Artigo 230.º-EEEE"}):
            target, = self.targets("nos termos do artigo 230.º-EEEE")
        self.assertEqual((target.status, target.target_id), (M.UNVERIFIABLE, None))
        self.assertIn("Artigo 230.º-EEEE", target.note)

    def test_long_labels_cannot_prove_absence(self):
        # As in Portaria 325/2023, four-letter labels are outside the index.
        # Neither an unindexed number nor part of a damaged one proves a defect.
        for ending in ("-EEEE", "-EEEE1", "-EEEE-a", "-EEEE.1", "-EEEE/2026", "-EEEEE",
                       "-eeee", "- EEEE", " - EEEE", " -EEEE", " – EEEE", " — EEEE"):
            with self.subTest(ending=ending):
                target, = self.targets(f"n.º 1 do artigo 5.º{ending}", source=f"{CT}/art-285")
                self.assertIn(target.status, (M.UNVERIFIABLE, M.AMBIGUOUS))
                self.assertIsNone(target.target_id)
        first, second = self.targets("artigos 5.º e 6.º-EEEE/2026")
        self.assertEqual((first.status, first.target_id), (M.RESOLVED, f"{CT}/art-5"))
        self.assertIsNone(second.target_id)
        for ending in (" - EEEE", " ‑ EEEE", " - eeee"):
            target, = self.targets(f"n.º 999 do artigo 5.º{ending}")
            self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))
        for heading in ("Objetivos", "Para efeitos legais", "A presente lei"):
            target, = self.targets(f"Artigo 5.º - {heading}")
            self.assertEqual((target.status, target.target_id), (M.RESOLVED, f"{CT}/art-5"))

    def test_printed_article_numbers_are_inside_the_citation(self):
        errors = self.conn.execute("SELECT source_article_id, note FROM reference WHERE status=?", (M.PARSER_ERROR,))
        self.assertEqual(list(errors), [])
        # Independent, deliberately narrow scan of the nine instruments, including
        # quoted text. It checks the span, irrespective of how a target was classified.
        ordinal = r"\d{1,4}\.º(?:-[A-Za-z]{1,4})?(?![\w-])"
        printed = re.compile(rf"\b(?i:artigos?)[ \t]+({ordinal})(?:[ \t]+a[ \t]+({ordinal}))?")
        for key, text in self.conn.execute("SELECT id, text FROM provision WHERE kind='artigo' AND text IS NOT NULL"):
            matches = list(printed.finditer(text))
            if not matches:
                continue
            citations = build_citations(text, tokenize(text, self.corpus.known_pattern))
            spans = {(i.start, i.end, i.value) for c in citations if c.artigo for i in c.artigo.items
                     if c.start <= i.start < i.end <= c.end}
            for match in matches:
                for group, number in enumerate(match.groups(), 1):
                    if number is not None:
                        expected = (*match.span(group), number.replace(".º", "").upper())
                        self.assertIn(expected, spans, (key, match.group()))

    def targets(self, text, index=-1, source=f"{CT}/art-372"):
        article = dict(self.corpus.prov[source], text=text)
        ctx = ArticleContext(self.corpus, article)
        return [t for t, _ in resolve_citation(ctx, len(ctx.citations) - 1 if index == -1 else index)]

    def test_owner_is_not_proved_by_a_local_hit(self):
        # Lei 12/2022, art. 13. The earlier reference belongs to the LEO.
        for text in (
            "prevista no n.º 1 do artigo 27.º da LEO, sem que para tal tenham sido dispensados nos termos do n.º 4 do mesmo artigo 27.º",
            "O subsídio é calculado nos termos do referido artigo 59.º",
            "Artigo 5.º do Código Civil e artigo 5.º do Código do Trabalho, nos termos do mesmo artigo 5.º",
            "Veja «artigo 5.º» e o referido artigo 5.º",
            "Veja “artigo 5.º” e o n.º 10 do referido artigo 5.º",
            'Veja "artigo 5.º" e o n.º 10 do referido artigo 5.º',
            "nos termos do artigo 5.º-A e do referido artigo 5.º",
            "nos termos do artigo 5.º-ter e do n.º 10 do referido artigo 5.º",
            "Aplicam-se os artigos 5.º-ter e 6.º, salvo o disposto no n.º 10 do referido artigo 5.º.",
            "Aplica-se o artigo 5.º bis, salvo o disposto no n.º 10 do referido artigo 5.º.",
            "nos termos do artigo 5.º.1 e do n.º 10 do referido artigo 5.º",
            "Aplica-se o artigo 5.º, salvo o disposto no n.º 2 do mesmo artigo 5.º (Código Civil).",
            "Aplica-se o artigo 5.º (LGT), salvo o disposto no n.º 10 do referido artigo 5.º.",
            "Aplica-se o artigo 5.º, salvo o disposto no n.º 10 do referido artigo 5.º (LGT).",
            "Aplica-se o artigo 5.º, salvo o disposto no n.º 10 do referido artigo 5.º e 6 .º da LEO.",
            "Aplica-se o artigo 5.º, salvo o disposto no n.º 10 do referido artigo 5.º e segs. da LEO.",
            "Segundo o artigo 5.º, o mesmo artigo 5.º-ter deve ser observado.",
            "Segundo o artigo 5.º, o mesmo artigo 5.º e 6.º do Código Civil.",
            "Segundo o artigo 5.º, o mesmo artigo 5.º a 7.º do Código Civil.",
            "Segundo o artigo 5.º, o mesmo artigo 5.º e seguintes do Código Civil.",
            "O artigo 5.º do Código Civil e o n.º 9 do mesmo artigo 5.º do referido regulamento.",
            "O artigo 5.º e o n.º 9 do mesmo artigo 5.º da referida Portaria.",
            "o n.º 1 deste artigo 5.º",
        ):
            with self.subTest(text=text):
                target, = self.targets(text)
                self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))

    def test_shared_number_and_competing_owner(self):
        prefix = "O artigo 5.º aplica-se nos casos previstos no "
        target, = self.targets(prefix + "n.º 10 e no n.º 2 do mesmo artigo 5.º.", 1, f"{CT}/art-285")
        self.assertEqual((target.status, target.method), (M.AMBIGUOUS, "shared_head"))
        target, = self.targets(prefix + "n.º 1 do mesmo artigo 5.º e no artigo 6.º do Código Civil.", 1)
        self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))

    def test_numbered_self_reference_is_still_local(self):
        text = "Nos termos do n.º 1 deste artigo 285.º e do n.º 2."
        for i in (0, 1):
            target, = self.targets(text, i, f"{CT}/art-285")
            self.assertEqual((target.status, target.target_id), (M.RESOLVED, f"{CT}/art-285/n-{i + 1}"))
        conflict = "n.º 10 deste artigo 5.º e seguintes do Código Civil."
        target, = self.targets(conflict, source=f"{CIRC}/art-5")
        self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))

    def test_owner_written_after_the_number(self):
        # Portaria 254/2017, art. 38.
        target, = self.targets("nos termos do disposto no n.º 5 do referido artigo 305.º do Código do Trabalho.",
                               source=f"{CIRC}/art-1")
        self.assertEqual((target.status, target.target_id), (M.RESOLVED, f"{CT}/art-305/n-5"))

    def test_earlier_explicit_external_owner(self):
        target, = self.targets("O artigo 305.º do Código do Trabalho, nos termos do n.º 5 do mesmo artigo 305.º.",
                               source=f"{CIRC}/art-1")
        self.assertEqual((target.status, target.target_id), (M.RESOLVED, f"{CT}/art-305/n-5"))

    def test_repeated_instrument_must_match_the_numbered_act(self):
        # DL 20/2019, art. 2.º, repeats the kind of act after one member of a list.
        stem = "Os artigos 1.º e 2.º do Decreto-Lei n.º 48/1995 não prejudicam o mesmo artigo 1.º do referido "
        target, = self.targets(stem + "decreto-lei.")
        self.assertEqual((target.status, target.target_id), (M.RESOLVED, "pt/dec-lei/48/1995#b0/art-1"))
        target, = self.targets(stem + "regulamento.")
        self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))
        target, = self.targets("nos termos do referido artigo 1.º do Decreto-Lei n.º 48/1995.")
        self.assertEqual(target.method, "numbered_act")
        self.assertIn(target.method, schema.load("reference")["properties"]["method"]["enum"])

    def test_relative_forms_and_paragraph_boundaries(self):
        # DL 262/1986 art. 263, DL 36/2003 art. 46 and Lei 81/2021 art. 10.
        for prefix, rest in (("n.os 5 e 6 deste artigo", "\r\n3 - Verificando-se empate"),
                             ("n.º 3 do presente artigo", "\n2 - As decisões do tribunal"),
                             ("neste artigo", " 10.2.4.1 não está sujeito"),
                             ("mesmo artigo", " 5. O pedido tem de ser decidido."),
                             ("mesmo artigo", " 5.º-A.1"),
                             ("mesmo artigo", " 5.º/2019"),
                             ("n.º 2 do mesmo artigo", ", sem prejuízo de...")):
            text = prefix + rest
            first = build_citations(text, tokenize(text))[0]
            self.assertEqual(text[first.start:first.end], prefix)
            self.assertEqual(first.artigo.kind, "rel")

    def test_number_and_selectors_are_kept_together(self):
        for text, number, paragraphs in (
            ("n.º 3 do mesmo artigo 18.º-A", "18-A", ["3"]),
            ("n.<sup>os </sup>5 e 6 do referido artigo 56.º", "56", ["5", "6"]),
            ("n.os 3, 4 e 5 do citado artigo 11 .º", "11", ["3", "4", "5"]),
            ("nº 2 do mesmo artigo 5º", "5", ["2"]),
            ("n.º 4 desse artigo 59.º", "59", ["4"]),
            ("n.º 4 do referido artigo 5.º-ter", "5-TER", ["4"]),
        ):
            with self.subTest(text=text):
                citation, = build_citations(text, tokenize(text))
                self.assertEqual(text[citation.start:citation.end], text)
                self.assertEqual([x.value for x in citation.artigo.items], [number])
                self.assertEqual([x.value for x in citation.numero.items], paragraphs)

    def test_resumed_letter_keeps_the_article(self):
        # DL 91/2009, art. 87. The last letter resumes the list before article 11.
        text = ("nas alíneas c) do artigo 7.º, nas modalidades correspondentes às alíneas a) a c) "
                "do artigo 11.º, e e) do mesmo artigo 7.º")
        last = build_citations(text, tokenize(text))[-1]
        self.assertEqual(text[last.start:last.end], "e) do mesmo artigo 7.º")
        self.assertEqual([i.value for i in last.alinea.items], ["e"])
        self.assertEqual([i.value for i in last.artigo.items], ["7"])

    def test_code_initials_in_an_article_suffix(self):
        # Portaria 268/2025/1, art. 2.º, n.º 1, b), ii). CC is part of 118.º-CC.
        text = "que integra os artigos 118.º-CC a 118.º-HH"
        citation, = build_citations(text, tokenize(text, self.corpus.known_pattern))
        self.assertEqual(text[citation.start:citation.end], "artigos 118.º-CC a 118.º-HH")
        self.assertEqual([(i.value, i.range_role) for i in citation.artigo.items], [("118-CC", "start"), ("118-HH", "end")])
        self.assertIsNone(citation.inst)
        for acronym in ("CC", "CP", "CT", "CPC", "CPP", "CRP"):
            text = f"artigo 5.º-{acronym} do {acronym}"
            citation, = build_citations(text, tokenize(text, self.corpus.known_pattern))
            self.assertEqual([i.value for i in citation.artigo.items], [f"5-{acronym}"])
            self.assertEqual(citation.inst.inst["text"], acronym)
        for text in ("artigo 118.º-CC-A", "artigo 118.º-CC/2018", "artigo 118.º-CC.1",
                     "artigo 118.º-CC /2018", "artigo 12345.º-CC"):
            self.assertFalse(build_citations(text, tokenize(text, self.corpus.known_pattern)))
        # If the suffix could instead identify the act, absence alone proves nothing.
        for text in ("artigo 5.º - CC", "artigo 5.º-CIRC"):
            target, = self.targets(text)
            self.assertEqual((target.status, target.target_id), (M.AMBIGUOUS, None))
