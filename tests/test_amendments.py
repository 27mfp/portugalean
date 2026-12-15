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
    return A.Article(designation, 1, f"Artigo {designation}.º", "", False, None, None, A.units_of(text), [])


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


class Classification(unittest.TestCase):
    """A database of one code and two citing articles, in memory: the citation of the moved número is
    left behind, the one the act rewrote is not."""

    def test_the_citation_the_act_did_not_rewrite_is_left_behind(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        inst = "pt/dec-lei/47344/1966"
        columns = [r[1] for r in conn.execute("PRAGMA table_info(instrument)")]
        row = {c: None for c in columns} | {"id": inst, "slug": "cc", "name": "Código Civil", "dre_key": "1966-34509075", "principal_body": 1,
                                             "as_of": "2026-12-10", "publication_date": "1966-11-25", "bodies": "[]", "ano": 1966,
                                             "tipo_diploma": "x", "retrieved_at": "x", "raw_sha256": "x", "content_hash": "x", "source_url": "x", "dre_tipo": "decreto-lei"}
        conn.execute(f"INSERT INTO instrument ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        pcols = [r[1] for r in conn.execute("PRAGMA table_info(provision)")]

        def provision(pid, label, text, designation, frag):
            r = {c: None for c in pcols} | {"id": pid, "instrument_id": inst, "kind": "artigo", "body": 1, "label": label, "designation": designation,
                                           "text": text, "path": label, "ord": len(conn.execute("SELECT id FROM provision").fetchall()), "level": 1,
                                           "status": "in_force", "dre_fragment_id": frag, "article_id": pid, "provenance": "dre:fragment", "structure_ok": 1,
                                           "content_hash": "x"}
            conn.execute(f"INSERT INTO provision ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))

        citing = "5 - O disposto no n.º 3 do artigo anterior aplica-se com as necessárias adaptações."
        provision(f"{inst}#b1/art-1425", "Artigo 1425.º", CC_1425_AFTER, "1425", 1)
        provision(f"{inst}#b1/art-1426", "Artigo 1426.º", citing, "1426", 2)
        start = citing.index("n.º 3 do artigo anterior")
        rcols = [r[1] for r in conn.execute("PRAGMA table_info(reference)")]
        ref = {c: None for c in rcols} | {
            "uid": "u1", "source_id": f"{inst}#b1/art-1426", "source_article_id": f"{inst}#b1/art-1426", "quote": "n.º 3 do artigo anterior",
            "start": start, "end": start + len("n.º 3 do artigo anterior"), "target_instrument": inst, "target_body": 1, "target_article": "1425",
            "target_numero": "3", "status": "resolved", "method": "t", "source_scope": "principal", "ref_type": "relative", "confidence": "high"}
        ref = {k: v for k, v in ref.items() if v is not None}
        conn.execute(f"INSERT INTO reference ({','.join(ref)}) VALUES ({','.join('?' * len(ref))})", list(ref.values()))

        a_old, a_new = article("1425", CC_1425_BEFORE), article("1425", CC_1425_AFTER)
        a_new.id = f"{inst}#b1/art-1425"
        a_citing = article("1426", citing)  # in both versions, unchanged: the act did not write the sentence
        a_citing.text = citing
        a_old.text, a_new.text = CC_1425_BEFORE, CC_1425_AFTER
        entry = A.BY_SLUG["cc"]
        results = {"cc": {"entry": entry, "instrument": {"principal_body": 1}, "act": "Lei n.º 29/2026", "old": {"a": a_old, "b": a_citing}, "new": {"a": a_new, "b": a_citing},
                          "changed": {(1, "1425"): {"old": a_old, "new": a_new, "diff": A.diff_article(a_old, a_new), "other_acts": []}}}}
        records = A.classify_citations(conn, "2026-06-23", results)["cc"]
        self.assertEqual([r["class"] for r in records], ["left_behind"])
        self.assertEqual(records[0]["what_happened"], "moved")
        self.assertEqual(records[0]["suggestion"]["unit"], "n.º 4")
        self.assertEqual(records[0]["citing"]["quote"], "n.º 3 do artigo anterior")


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
