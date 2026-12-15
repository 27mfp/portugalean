"""The amendment check: unit pairing, the redline, spelling, version qualifiers and what becomes of a
citation. The texts are the real ones (Código Civil, art. 1425.º before and after the Lei n.º 29/2026,
art. 2192.º before and after the Lei n.º 49/2018). No network and no database from the pipeline."""

import json
import sqlite3
import unittest

from ptlaw import paths, schema
from ptlaw.analysis import amendments as A
from ptlaw.db import SCHEMA

CC_1425_BEFORE = """1 - Sem prejuízo do disposto nos números seguintes, as obras que constituam inovações dependem da aprovação da maioria dos condóminos, devendo essa maioria representar dois terços do valor total do prédio.
2 - Havendo pelo menos oito frações autónomas, dependem da aprovação por maioria dos condóminos que representem a maioria do valor total do prédio, as seguintes inovações:
a) Colocação de ascensores;
b) Instalação de gás canalizado.
3 - No caso de um dos membros do respetivo agregado familiar ser uma pessoa com mobilidade condicionada, qualquer condómino pode, mediante prévia comunicação nesse sentido ao administrador e observando as normas técnicas de acessibilidade previstas em legislação específica, efetuar as seguintes inovações:
a) Colocação de rampas de acesso;
b) Colocação de plataformas elevatórias, quando não exista ascensor com porta e cabina de dimensões que permitam a sua utilização por uma pessoa em cadeira de rodas."""

CC_1425_AFTER = """1 - Sem prejuízo do disposto nos números seguintes, as obras que constituam inovações dependem da aprovação da maioria dos condóminos, devendo essa maioria representar dois terços do valor total do prédio.
2 - Havendo pelo menos oito frações autónomas, dependem da aprovação por maioria dos condóminos que representem a maioria do valor total do prédio, as seguintes inovações:
a) Colocação de ascensores;
b) Instalação de gás canalizado.
3 - Havendo pelo menos duas frações autónomas, dependem da aprovação por maioria simples dos condóminos a instalação de equipamento e exploração de unidades de produção para autoconsumo (UPAC) a partir de fontes renováveis.
4 - No caso de um dos membros do respetivo agregado familiar ser uma pessoa com mobilidade condicionada, qualquer condómino pode, mediante prévia comunicação nesse sentido ao administrador e observando as normas técnicas de acessibilidade previstas em legislação específica, efetuar as seguintes inovações:
a) Colocação de rampas de acesso;
b) Colocação de plataformas elevatórias, quando não exista ascensor com porta e cabina de dimensões que permitam a sua utilização por uma pessoa em cadeira de rodas."""

CC_2192_BEFORE = """1 - É nula a disposição feita por interdito ou inabilitado a favor do seu tutor, curador ou administrador legal de bens, ainda que estejam aprovadas as respectivas contas.
2 - É igualmente nula a disposição a favor do protutor, se este, na data em que o testamento foi feito, substituía qualquer das pessoas designadas no número anterior.
3 - É, porém, válida a disposição a favor das mesmas pessoas, quando se trate de descendentes, ascendentes, colaterais até ao terceiro grau ou cônjuge do testador."""

CC_2192_AFTER = """1 - É nula a disposição feita por maior acompanhado a favor de acompanhante ou administrador legal de bens do disponente, ainda que estejam aprovadas as respetivas contas.
2 - É, porém, válida a disposição a favor das mesmas pessoas, quando se trate de descendentes, ascendentes, colaterais até ao terceiro grau, cônjuge do testador ou pessoa com quem este viva em união de facto.
3 - (Revogado.)"""


def article(designation, text):
    return A.Article(designation, 1, f"Artigo {designation}.º", "", False, None, None, A.units_of(text), [], id=f"pt/dec-lei/47344/1966#b1/art-{designation}", text=text)


def fate(before, after, key):
    a_old, a_new = article("x", before), article("x", after)
    return A.target_fate(A.diff_article(a_old, a_new), a_old, a_new, key)


class Pairing(unittest.TestCase):
    def test_an_inserted_numero_moves_the_old_one_down(self):
        d = A.diff_article(article("1425", CC_1425_BEFORE), article("1425", CC_1425_AFTER))
        kinds = {(e["old"].key if e["old"] else None, e["new"].key if e["new"] else None): e["kind"] for e in d["entries"]}
        self.assertEqual(kinds[(None, "/n-3")], "added")
        self.assertEqual(kinds[("/n-3", "/n-4")], "moved")
        self.assertEqual(kinds[("/n-1", "/n-1")], "same")
        self.assertEqual(kinds[("/n-3/al-b", "/n-4/al-b")], "moved")

    def test_a_short_unit_moves_with_its_parent(self):
        # "Colocação de rampas de acesso;" is below MIN_WORDS, but its número moved from 3 to 4 with the same text.
        d = A.diff_article(article("1425", CC_1425_BEFORE), article("1425", CC_1425_AFTER))
        self.assertFalse(any(e["kind"] in ("removed",) for e in d["entries"]))
        moved = {(d["old"][i].key, d["new"][j].key) for i, j, how in d["pairs"] if how == "moved"}
        self.assertIn(("/n-3/al-a", "/n-4/al-a"), moved)
        entry = next(e for e in d["entries"] if e["new"] is not None and e["new"].key == "/n-4/al-a")
        self.assertEqual((entry["kind"], entry["old"].key), ("moved", "/n-3/al-a"))

    def test_a_citation_of_a_short_unit_whose_parent_moved_has_a_suggestion(self):
        verdict, _, _, moved_to = fate(CC_1425_BEFORE, CC_1425_AFTER, "/n-3/al-a")
        self.assertEqual((verdict, moved_to.key), ("moved", "/n-4/al-a"))

    def test_an_identical_short_text_under_an_unrelated_parent_is_not_paired(self):
        # Shape of Decreto-Lei n.º 164/2026, CPC art. 558.º: "Não esteja assinada;" goes from n.º 1 g) to n.º 2 b)
        # while neither número moved, so the two are different provisions that happen to read alike.
        old = "1 - A petição é recusada quando:\na) Não tenha sido apresentada em prazo;\nb) Não esteja assinada;\n2 - O réu pode ainda:\na) Contestar a ação."
        new = "1 - A petição é recusada quando:\na) Não tenha sido apresentada em prazo.\n2 - O réu pode ainda:\na) Contestar a ação;\nb) Não esteja assinada;"
        d = A.diff_article(article("558", old), article("558", new))
        self.assertFalse(any(how == "moved" for _, _, how in d["pairs"]))
        self.assertTrue(any(e["kind"] == "removed" and e["old"].key == "/n-1/al-b" for e in d["entries"]))
        self.assertTrue(any(e["kind"] == "added" and e["new"].key == "/n-2/al-b" for e in d["entries"]))

    def test_the_old_text_of_a_number_that_was_reused_is_found_under_its_new_number(self):
        verdict, old, new, moved_to = fate(CC_2192_BEFORE, CC_2192_AFTER, "/n-3")
        self.assertEqual(verdict, "moved")
        self.assertEqual(moved_to.key, "/n-2")
        self.assertTrue(new.revoked)

    def test_a_repealed_unit_pairs_only_with_a_repealed_one(self):
        d = A.diff_article(article("2192", CC_2192_BEFORE), article("2192", CC_2192_AFTER))
        added = [e for e in d["entries"] if e["kind"] == "added"]
        self.assertEqual([e["new"].key for e in added], ["/n-3"])
        self.assertTrue(added[0]["revoked_now"])


class Fate(unittest.TestCase):
    def test_a_citation_of_the_moved_numero_has_the_new_number_as_suggestion(self):
        verdict, _, _, moved_to = fate(CC_1425_BEFORE, CC_1425_AFTER, "/n-3")
        self.assertEqual((verdict, moved_to.key), ("moved", "/n-4"))

    def test_an_unchanged_unit_is_fine(self):
        self.assertIsNone(fate(CC_1425_BEFORE, CC_1425_AFTER, "/n-1")[0])

    def test_a_unit_that_was_cut_is_missing(self):
        verdict, *_ = fate("1 - Primeiro número com palavras que bastam para o texto.\n2 - Segundo número com palavras que bastam para outro.", "1 - Primeiro número com palavras que bastam para o texto.", "/n-2")
        self.assertEqual(verdict, "missing")


class Redline(unittest.TestCase):
    PAIRS = [
        (CC_2192_BEFORE.split("\n")[0][4:], CC_2192_AFTER.split("\n")[0][4:]),
        ("A nulidade não abrange: os legados.", "A nulidade não abrange: os legados."),
        ("", "texto novo"),
        ("texto velho", ""),
        ("um texto com   espaços  e acção", "um texto com espaços e ação"),
    ]

    def test_both_sides_of_the_redline_are_the_source_texts(self):
        for old, new in self.PAIRS:
            segs = A.word_diff(old, new)
            self.assertEqual(A.side(segs, "old"), old)
            self.assertEqual(A.side(segs, "new"), new)

    def test_a_rewrite_is_shown_as_a_replacement(self):
        segs = A.word_diff("alfa beta gama delta", "um outro texto qualquer")
        self.assertEqual([k for k, _, _ in segs], ["del", "ins"])


class Spelling(unittest.TestCase):
    def only_spelling(self, old, new):
        return A.spelling_only(A.word_diff(old, new))

    def test_the_agreement_changes_are_spelling_only(self):
        self.assertTrue(self.only_spelling("a acção do réu", "a ação do réu"))
        self.assertTrue(self.only_spelling("respectivas contas", "respetivas contas"))
        self.assertTrue(self.only_spelling("o óptimo prazo", "o ótimo prazo"))

    def test_other_changes_are_not(self):
        self.assertFalse(self.only_spelling("a lei e o prazo", "a lei é o prazo"))
        self.assertFalse(self.only_spelling("ele tem o prazo", "eles têm o prazo"))
        self.assertFalse(self.only_spelling("o prazo", "o prazo novo"))

    def test_unchanged_text_is_not_spelling(self):
        self.assertFalse(self.only_spelling("o prazo", "o prazo"))

    def test_the_key_keeps_the_real_differences(self):
        self.assertEqual(A.spell_key("acção"), A.spell_key("ação"))
        self.assertNotEqual(A.spell_key("e"), A.spell_key("é"))
        self.assertNotEqual(A.spell_key("tem"), A.spell_key("têm"))


class Qualifier(unittest.TestCase):
    def test_wording_about_a_version_is_flagged(self):
        self.assertTrue(A.QUALIFIER.findall("na redação introduzida pela presente lei"))
        self.assertTrue(A.QUALIFIER.findall("na versão anterior à entrada em vigor"))

    def test_an_ordinary_citation_is_not(self):
        self.assertFalse(A.QUALIFIER.findall("nos termos do n.º 3 do artigo 2192.º"))

    def test_a_relative_citation_is_recognised_but_not_an_adjacent_article(self):
        self.assertTrue(A.RELATIVE.search("alíneas a) e b) do número anterior"))
        self.assertTrue(A.RELATIVE_ARTICLE.search("n.º 3 do artigo anterior"))
        self.assertFalse(A.RELATIVE_ARTICLE.search("alíneas a) e b) do número anterior"))


def database(entry, inst, articles, refs):
    """An in-memory database of one code: `articles` by designation as the database holds them, and `refs`, each
    (the citing article, or "article/n-15" for a número of it, quote, designation of the cited article, número cited)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    columns = [r[1] for r in conn.execute("PRAGMA table_info(instrument)")]
    row = {c: None for c in columns} | {"id": inst, "slug": entry.slug, "name": entry.name, "dre_key": entry.key, "principal_body": 1,
                                         "as_of": "2026-12-10", "publication_date": "1966-11-25", "bodies": "[]", "ano": 1966,
                                         "tipo_diploma": "x", "retrieved_at": "x", "raw_sha256": "x", "content_hash": "x", "source_url": "x", "dre_tipo": "decreto-lei"}
    conn.execute(f"INSERT INTO instrument ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    pcols = [r[1] for r in conn.execute("PRAGMA table_info(provision)")]
    for n, (designation, text) in enumerate(articles.items()):
        pid = f"{inst}#b1/art-{designation}"
        r = {c: None for c in pcols} | {"id": pid, "instrument_id": inst, "kind": "artigo", "body": 1, "label": f"Artigo {designation}.º", "designation": designation,
                                       "text": text, "path": designation, "ord": n, "level": 1, "status": "in_force", "dre_fragment_id": n + 1,
                                       "article_id": pid, "provenance": "dre:fragment", "structure_ok": 1, "content_hash": "x"}
        conn.execute(f"INSERT INTO provision ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
    rcols = [r[1] for r in conn.execute("PRAGMA table_info(reference)")]
    for n, (citing, quote, cited, numero) in enumerate(refs):
        article_, _, unit = citing.partition("/")
        text = articles[article_]
        start = text.index(quote, text.index(unit[2:] + " - ") if unit else 0)
        if unit:  # the citing número, as the pipeline stores it
            r = {c: None for c in pcols} | {"id": f"{inst}#b1/art-{citing}", "instrument_id": inst, "kind": "numero", "body": 1, "label": f"n.º {unit[2:]}", "text": text,
                                           "path": citing, "ord": 100 + n, "level": 2, "status": "in_force", "parent_id": f"{inst}#b1/art-{article_}",
                                           "article_id": f"{inst}#b1/art-{article_}", "provenance": "derived", "structure_ok": 1, "content_hash": "x"}
            conn.execute(f"INSERT OR IGNORE INTO provision ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
        ref = {c: None for c in rcols} | {
            "uid": f"u{n}", "source_id": f"{inst}#b1/art-{citing}", "source_article_id": f"{inst}#b1/art-{article_}", "quote": quote,
            "start": start, "end": start + len(quote), "target_instrument": inst, "target_body": 1, "target_article": cited,
            "target_numero": numero, "status": "resolved", "method": "t", "source_scope": "principal", "ref_type": "relative", "confidence": "high"}
        ref = {k: v for k, v in ref.items() if v is not None}
        conn.execute(f"INSERT INTO reference ({','.join(ref)}) VALUES ({','.join('?' * len(ref))})", list(ref.values()))
    return conn


def results(entry, changes, same=None):
    """compare_code's result for `entry`: `changes` {designation: (text before, text after)}, `same` {designation: text} unchanged."""
    old, new, changed = {}, {}, {}
    for designation, (before, after) in changes.items():
        old[designation], new[designation] = article(designation, before), article(designation, after)
        changed[(1, designation)] = {"old": old[designation], "new": new[designation], "diff": A.diff_article(old[designation], new[designation]), "other_acts": []}
    for designation, text in (same or {}).items():
        old[designation] = new[designation] = article(designation, text)
    return {"entry": entry, "instrument": {"principal_body": 1}, "act": "Lei n.º 29/2026", "old": old, "new": new, "changed": changed}


class Classification(unittest.TestCase):
    """The citation the act did not rewrite is left behind, the one it wrote is not."""

    def test_the_citation_the_act_did_not_rewrite_is_left_behind(self):
        entry, inst = A.BY_SLUG["cc"], "pt/dec-lei/47344/1966"
        citing = "5 - O disposto no n.º 3 do artigo anterior aplica-se com as necessárias adaptações."
        conn = database(entry, inst, {"1425": CC_1425_AFTER, "1426": citing}, [("1426", "n.º 3 do artigo anterior", "1425", "3")])
        self.addCleanup(conn.close)
        # the citing article is in both versions, unchanged: the act did not write the sentence
        records = A.classify_citations(conn, "2026-06-23", {"cc": results(entry, {"1425": (CC_1425_BEFORE, CC_1425_AFTER)}, {"1426": citing})})["cc"]
        self.assertEqual([r["class"] for r in records], ["left_behind"])
        self.assertEqual(records[0]["what_happened"], "moved")
        self.assertEqual(records[0]["suggestion"]["unit"], "n.º 4")
        self.assertEqual(records[0]["citing"]["quote"], "n.º 3 do artigo anterior")


# Código do IRS, art. 10.º, before and after Decreto-Lei n.º 97/2026 (shortened): two números come in at 10 and 11, so the
# old n.os 10, 11 and 12 become 13, 14 and 15 with the same words. The old n.º 12 cites the old n.os 10 and 11.
CIRS_10_BEFORE = """10 - No caso de se verificar uma permuta de partes sociais nas condições mencionadas no n.º 5 do artigo 73.º e n.º 2 do artigo 77.º do Código do IRC, a atribuição, em resultado dessa permuta, dos títulos representativos do capital social não é considerada rendimento.
11 - Nos casos de fusão ou cisão de sociedades a que seja aplicável o artigo 74.º do Código do IRC, não há lugar à tributação dos sócios das sociedades fundidas ou cindidas.
12 - O disposto nos n.os 10 e 11 não prejudica a tributação dos sócios relativamente às importâncias em dinheiro que lhes sejam eventualmente atribuídas."""
CIRS_10_NEW_NUMEROS = """10 - Os ganhos previstos no n.º 5 são igualmente excluídos de tributação, desde que verificadas, cumulativamente, as seguintes condições:
11 - Não há lugar ao benefício referido no número anterior se o reinvestimento não for efetuado no prazo referido na alínea c)."""
CIRS_10_AFTER = (CIRS_10_NEW_NUMEROS + "\n" + "\n".join(f"{int(l[:2]) + 3} - {l[5:]}" for l in CIRS_10_BEFORE.split("\n")))
CITING = "O disposto nos n.os 10 e 11 não prejudica a tributação dos sócios relativamente às importâncias em dinheiro que lhes sejam eventualmente atribuídas."


class Renumbered(unittest.TestCase):
    """Citations inside a número the act only renumbered (12 -> 15): the marker is not part of the citing words."""

    entry, inst = A.BY_SLUG["cirs"], "pt/dec-lei/442-a/1988"

    def classify(self, after, refs):
        conn = database(self.entry, self.inst, {"10": after}, refs)
        self.addCleanup(conn.close)
        return A.classify_citations(conn, "2026-05-20", {"cirs": results(self.entry, {"10": (CIRS_10_BEFORE, after)})})["cirs"]

    def test_the_new_text_has_the_numbers_this_test_assumes(self):
        self.assertIn(f"15 - {CITING}", CIRS_10_AFTER)

    def test_a_citation_in_a_renumbered_unit_is_left_behind_with_the_new_numbers_suggested(self):
        records = self.classify(CIRS_10_AFTER, [("10/n-15", "n.os 10 e 11", "10", "10"), ("10/n-15", "n.os 10 e 11", "10", "11")])
        self.assertEqual([(r["class"], r["target"]["key"], r["suggestion"]["key"]) for r in records], [("left_behind", "/n-10", "/n-13"), ("left_behind", "/n-11", "/n-14")])

    def test_a_citation_the_act_rewrote_in_a_renumbered_unit_is_still_updated(self):
        # The old n.º 12 said "n.os 10 e 11"; the act wrote "n.os 13 e 14" in the unit that is now n.º 15.
        after = CIRS_10_AFTER.replace(CITING, CITING.replace("n.os 10 e 11", "n.os 13 e 14"))
        records = self.classify(after, [("10/n-15", "n.os 13 e 14", "10", "10")])
        self.assertEqual([r["class"] for r in records], ["updated_by_act"])

    def test_a_unit_the_act_added_is_updated_and_says_nothing_of_what_became_of_the_old_text(self):
        # The same words in a número with no partner in the old version: the act wrote them, even if they name a moved número.
        after = CIRS_10_AFTER + "\n18 - " + CITING
        records = self.classify(after, [("10/n-18", "n.os 10 e 11", "10", "10")])
        self.assertEqual([(r["class"], r["what_happened"], r["suggestion"]) for r in records], [("updated_by_act", None, None)])

    def test_an_edit_elsewhere_in_the_unit_does_not_make_the_citation_the_acts(self):
        # A sentence added at the end of the unit, further than the citing window from the citation.
        after = CIRS_10_AFTER.replace(CITING, CITING + " Para efeitos deste número, a opção é feita na declaração anual.")
        records = self.classify(after, [("10/n-15", "n.os 10 e 11", "10", "10")])
        self.assertEqual([r["class"] for r in records], ["left_behind"])


class CitedChangedLater(unittest.TestCase):
    """The verdict is about the day of the act; the database is later."""

    entry, inst = A.BY_SLUG["cc"], "pt/dec-lei/47344/1966"
    citing = "5 - O disposto no n.º 3 do artigo anterior aplica-se com as necessárias adaptações."
    ref = [("1426", "n.º 3 do artigo anterior", "1425", "3")]

    def classify(self, cited_in_db):
        articles = {"1426": self.citing} | ({} if cited_in_db is None else {"1425": cited_in_db})
        conn = database(self.entry, self.inst, articles, self.ref)
        self.addCleanup(conn.close)
        return A.classify_citations(conn, "2026-06-23", {"cc": results(self.entry, {"1425": (CC_1425_BEFORE, CC_1425_AFTER)}, {"1426": self.citing})})["cc"]

    def test_a_cited_article_that_changed_after_the_act_is_not_checked_but_keeps_what_happened(self):
        (record,) = self.classify(CC_1425_AFTER + "\n5 - Um número escrito mais tarde.")
        self.assertEqual((record["class"], record["reason"], record["what_happened"]), ("not_checked", "cited_changed_later", "moved"))

    def test_whitespace_alone_is_not_a_change(self):
        (record,) = self.classify(CC_1425_AFTER.replace("\n", "\n  ").replace("2 - Havendo", "2  -  Havendo"))
        self.assertEqual(record["class"], "left_behind")

    def test_a_cited_article_repealed_after_the_act_is_not_checked(self):
        (record,) = self.classify("(Revogado.)")
        self.assertEqual((record["class"], record["reason"]), ("not_checked", "cited_changed_later"))

    def test_a_cited_article_gone_from_the_database_is_not_checked(self):
        (record,) = self.classify(None)
        self.assertEqual((record["class"], record["reason"]), ("not_checked", "cited_changed_later"))

    def test_a_citation_already_not_checked_keeps_its_reason(self):
        conn = database(self.entry, self.inst, {"1426": self.citing, "1425": "outro texto"}, [("1426", "n.º 3 do artigo anterior", "1425", "3")])
        self.addCleanup(conn.close)
        conn.execute("UPDATE instrument SET publication_date = '2026-06-23'")
        (record,) = A.classify_citations(conn, "2026-06-23", {"cc": results(self.entry, {"1425": (CC_1425_BEFORE, CC_1425_AFTER)}, {"1426": self.citing})})["cc"]
        self.assertEqual(record["reason"], "citing_written_after_act")


class Committed(unittest.TestCase):
    def test_the_committed_results_follow_the_schema_and_flag_the_known_cases(self):
        folder = paths.DATASETS_DIR / "amendments"
        flagged = {}
        for path in sorted(folder.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            schema.check(data, "amendment_check")
            for code in data["codes"]:
                for c in code["citations"]:
                    if c["class"] == "left_behind":
                        flagged[c["citing"]["provision"]] = (c["suggestion"] or {}).get("unit")
        self.assertEqual(flagged.get("pt/dec-lei/47344/1966#b1/art-1426/n-5"), "n.º 4")
        self.assertEqual(flagged.get("pt/dec-lei/47344/1966#b1/art-1937/al-d"), "n.º 2")

    def test_the_file_name_follows_the_act(self):
        self.assertEqual(A.file_name({"act": "Lei n.º 29/2026", "codes": []}), "lei-29-2026")
        self.assertEqual(A.file_name({"act": "Decreto-Lei n.º 97/2026", "codes": []}), "decreto-lei-97-2026")


if __name__ == "__main__":
    unittest.main()
