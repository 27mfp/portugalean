"""A repeal notice and a possible redirect are evidence for the reader."""

import unittest
from unittest.mock import patch

from ptlaw.analysis.crosscheck import _regime_redirects, crosscheck, plain
from ptlaw.analysis.findings import analyze
from ptlaw.analysis.pipeline import extract_and_resolve
from ptlaw.ingestion.dre import DreError
from ptlaw.reports.build import collect, markdown
from ptlaw.verification.leangen import generate
from tests.support import Workspace, quiet


# Decreto Legislativo Regional n.º 15/2021/M, annex, artigo 61.º.
SERAM = (
    "Quaisquer remissões para o regime jurídico do SERAM, aprovado pelo Decreto Legislativo Regional n.º 13/2010/M, "
    "de 5 de agosto, e alterado pelo Decreto Legislativo Regional n.º 2/2011/M, de 10 de janeiro, constantes de lei, "
    "regulamento ou qualquer outro ato, consideram-se feitas para as disposições equivalentes do presente diploma."
)
MADEIRA = {"acronimo": "declegreg", "numero": "13/2010/M", "ano": 2010}
REPEALER = "https://diariodarepublica.pt/dr/detalhe/decreto-legislativo-regional/15-2021-166099800"
PUBLISHED = f"<p>ANEXO</p><p>Artigo 61.º</p><p>Remissões</p><p>{SERAM}</p><p>Artigo 62.º</p><p>Adaptação</p>"
REDIRECT = {"annex": "ANEXO", "article": "Artigo 61.º", "text": SERAM}


class RegimeRedirects(unittest.TestCase):
    def test_only_the_act_that_approved_the_regime(self):
        text = plain(PUBLISHED.replace("13/2010/M", "<a>13/2010/M</a>").replace("n.º ", "n.º&nbsp;"))
        self.assertEqual(_regime_redirects(text, MADEIRA), [REDIRECT])
        for change in (
            {"numero": "2/2011/M", "ano": 2011},  # only amended it
            {"numero": "13/2010/A"}, {"numero": "13/2010"}, {"numero": "14/2010/M"},
            {"numero": "13/2011/M", "ano": 2011}, {"acronimo": "decregulreg"}, {"numero": None},
        ):
            with self.subTest(change=change):
                self.assertEqual(_regime_redirects(text, MADEIRA | change), [])

    def test_incomplete_identifiers_on_both_sides(self):
        for number, year, kind, name in (
            ("13/2010", 2010, "declegreg", "Decreto Legislativo Regional"),
            ("13", None, "dec-lei", "Decreto-Lei"),
        ):
            text = plain(PUBLISHED).replace("13/2010/M", number).replace("Decreto Legislativo Regional", name, 1)
            self.assertEqual(_regime_redirects(text, {"acronimo": kind, "numero": number, "ano": year}), [])

    def test_payment_services(self):
        # Decreto-Lei n.º 91/2018, artigo 2.º, n.º 1. The next número is about an EU directive.
        line = (
            "1 - As referências feitas, em qualquer diploma em vigor, ao regime jurídico que regula o acesso à atividade das instituições "
            "de pagamento e a prestação de serviços de pagamento, aprovado pelo Decreto-Lei n.º 317/2009, de 30 de outubro, "
            "e ao regime jurídico dos serviços de pagamento e da moeda eletrónica, publicado em anexo ao Decreto-Lei n.º 242/2012, "
            "de 7 de novembro, consideram-se feitas às normas correspondentes do Regime Jurídico dos Serviços de Pagamento e da "
            "Moeda Eletrónica aprovado em anexo ao presente decreto-lei."
        )
        text = f"Artigo 2.º\nAtualização de referências\n{line}\n2 - As referências feitas em qualquer diploma em vigor à Diretiva 2007/64/CE"
        inst = {"acronimo": "dec-lei", "numero": "317/2009", "ano": 2009}
        self.assertEqual(_regime_redirects(text, inst), [{"article": "Artigo 2.º", "text": line}])

    def test_a_regime_without_an_amendment_or_a_second_act(self):
        # Decreto-Lei n.º 133/2013, art. 71.º.
        line = (
            "Quaisquer remissões para o regime jurídico do sector empresarial do Estado aprovado pelo Decreto-Lei n.º 558/99, "
            "de 17 de dezembro, constantes de lei, regulamento ou qualquer outro ato, consideram-se feitas para as disposições "
            "equivalentes do presente decreto-lei."
        )
        text = f"Artigo 71.º\nRemissões\n{line}"
        inst = {"acronimo": "dec-lei", "numero": "558/99", "ano": 1999}
        self.assertEqual(_regime_redirects(text, inst), [{"article": "Artigo 71.º", "text": line}])

    def test_a_restricted_or_incomplete_clause_is_no_match(self):
        for clause in (
            "Para efeitos fiscais, " + SERAM, SERAM[:-1] + ", salvo disposição em contrário.",
            SERAM.replace("do SERAM", "do SERAM apenas para efeitos fiscais"),
            SERAM.replace("do SERAM", "do SERAM exclusivamente no domínio fiscal"),
            SERAM.replace("do SERAM", "do SERAM só em matéria tributária"),
            SERAM.replace("do SERAM", "do SERAM para fins de cobrança"),
            SERAM.replace("para o regime", "para o artigo 3.º do regime"),
            SERAM.replace("para o regime", "no regime"), SERAM.replace("aprovado", "alterado"),
            SERAM.replace("constantes de lei, regulamento ou qualquer outro ato", "constantes desta lei"),
            SERAM.replace("consideram-se", "não se consideram"), SERAM[:260],
        ):
            with self.subTest(clause=clause):
                self.assertEqual(_regime_redirects(plain(PUBLISHED.replace(SERAM, clause)), MADEIRA), [])


class RepealEvidence(unittest.TestCase):
    def setUp(self):
        ws = self.enterContext(Workspace())
        extract_and_resolve(log=quiet)
        generate(log=quiet)
        analyze(log=quiet)
        self.db = ws.db()
        self.addCleanup(self.db.close)
        # Reuse a revoked fixture article, whose two real repeal notes must otherwise stay distinct.
        self.article = "pt/dec-lei/47344/1966#b1/art-1505"
        self.uid = self.db.execute("SELECT uid FROM reference WHERE target_id = ?", (self.article,)).fetchone()["uid"]
        with self.db:
            self.db.execute("UPDATE finding SET rank = NULL WHERE id != ?", ("F-" + self.uid,))
            self.db.execute("UPDATE instrument SET acronimo = 'declegreg', numero = '13/2010/M', ano = 2010 WHERE slug = 'cc'")
            self.db.execute("DELETE FROM amendment WHERE provision_id = ?", (self.article,))
            self.db.execute(
                "INSERT INTO amendment (provision_id, seq, action, amending_url, amending_title, amending_article, effective_date, raw)"
                " VALUES (?, 0, 'revogado', ?, 'Decreto Legislativo Regional n.º 15/2021/M', 'Artigo 3.º', '2021-07-01', '')",
                (self.article, REPEALER),
            )
        publication = {"Id": "166099800", "url": REPEALER, "TextoFormatado": PUBLISHED}
        self.fetch = self.enterContext(patch("ptlaw.analysis.crosscheck.fetch_act", return_value=publication))

    def test_note_and_publication_are_different_evidence(self):
        before, findings = collect()
        defect, = before["defects"]
        self.assertIsNone(defect["as_published"])
        self.assertEqual(defect["repeal_note"]["url"], REPEALER)
        self.assertEqual(defect["repeal_note"]["cited_article"], "Artigo 1505.º")
        self.assertEqual(defect["repeal_note"]["article"], "Artigo 3.º")
        self.assertEqual(defect["repeal_note"]["effective_date"], "2021-07-01")
        crosscheck(log=quiet)
        after, checked = collect()
        self.assertEqual(findings, checked)
        self.assertEqual(before["counts"], after["counts"])
        current, = after["defects"]
        self.assertEqual(defect, current | {"as_published": None})
        target, = current["as_published"]["target"]
        self.assertEqual(target["url"], REPEALER)
        self.assertEqual(target["possible_redirects"], [REDIRECT])
        self.assertIn(SERAM, markdown(after))
        self.assertIn("ANEXO, Artigo 61.º", markdown(after))
        self.assertIn(REPEALER, markdown(before))

    def test_unavailable_publication_keeps_only_the_note(self):
        self.fetch.side_effect = DreError("unavailable")
        crosscheck(log=quiet)
        defect, = collect()[0]["defects"]
        self.assertEqual(defect["repeal_note"]["url"], REPEALER)
        self.assertEqual(defect["as_published"]["target"], [])

    def test_mismatched_publication(self):
        publication = self.fetch.return_value
        for change in ({"Id": "999"}, {"url": REPEALER.replace("15-2021", "14-2021")}):
            self.fetch.return_value = publication | change
            crosscheck(log=quiet)
            self.assertEqual(collect()[0]["defects"][0]["as_published"]["target"], [])

    def test_cached_redirect_needs_the_same_repeal_and_numbering_body(self):
        crosscheck(log=quiet)
        self.assertTrue(collect()[0]["defects"][0]["as_published"]["target"])
        for sql, args in (
            ("UPDATE amendment SET amending_article = 'Artigo 9.º' WHERE provision_id = ?", (self.article,)),
            ("UPDATE amendment SET amending_url = amending_url || '9' WHERE provision_id = ?", (self.article,)),
            ("UPDATE instrument SET principal_body = 0 WHERE slug = 'cc'", ()),
        ):
            with self.subTest(sql=sql):
                with self.db:
                    self.db.execute(sql, args)
                defect, = collect()[0]["defects"]
                self.assertIn("repeal_note", defect)
                self.assertEqual(defect["as_published"]["target"], [])
                with self.db:
                    self.db.execute("UPDATE instrument SET principal_body = 1 WHERE slug = 'cc'")
                    self.db.execute("UPDATE amendment SET amending_url = ?, amending_article = 'Artigo 3.º' WHERE provision_id = ?", (REPEALER, self.article))

    def test_nonprincipal_numbering_body_gets_the_note_only(self):
        with self.db:
            self.db.execute("UPDATE instrument SET principal_body = 0 WHERE slug = 'cc'")
        crosscheck(log=quiet)
        defect, = collect()[0]["defects"]
        self.assertIn("repeal_note", defect)
        self.assertEqual(defect["as_published"]["target"], [])

    def test_missing_metadata_and_unusable_repeal_urls(self):
        with self.db:
            self.db.execute("UPDATE amendment SET effective_date = NULL, amending_article = NULL, amending_title = NULL WHERE provision_id = ?", (self.article,))
        report, _ = collect()
        self.assertIsNone(report["defects"][0]["repeal_note"]["effective_date"])
        self.assertIn(REPEALER, markdown(report))
        self.assertNotIn("effective None", markdown(report))
        for url in (None, "https://example.org/dr/detalhe/lei/1-2020-123", REPEALER + "/other"):
            with self.db:
                self.db.execute("UPDATE amendment SET amending_url = ? WHERE provision_id = ?", (url, self.article))
            self.assertNotIn("repeal_note", collect()[0]["defects"][0])

    def test_another_repealer_or_an_amendment_cannot_supply_a_redirect(self):
        with self.db:
            self.db.execute("INSERT INTO amendment (provision_id, seq, action, amending_url, raw) VALUES (?, 1, 'revogado', ?, '')",
                            (self.article, REPEALER.replace('15-2021', '14-2021')))
        for action in ("revogado", "alterado"):
            with self.db:
                self.db.execute("UPDATE amendment SET action = ? WHERE provision_id = ?", (action, self.article))
            crosscheck(log=quiet)
            defect, = collect()[0]["defects"]
            self.assertNotIn("repeal_note", defect)
            self.assertEqual(defect["as_published"]["target"], [])
