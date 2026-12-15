"""Write datasets/reviews/<as_of>.json from the verdicts below and build/crosscheck.json.

The verdicts were reached by reading, for each candidate, the citing article and the
target article in the acts as published in the Diário da República (the evidence that
`ptlaw crosscheck` collects). They are the judgement of the reviewer named in REVIEWER;
the URLs of the acts read are copied from the cross-check so that anyone can redo it.

Verdicts:
  confirmed  the citation is printed in an official act, no later act printing the
             citing número changes it, and the target is missing or repealed in the
             official text, with no transitional rule that keeps it alive
  uncertain  the structural fact holds, but the repealing act keeps the repealed rule
             applicable to some cases, or does not name the provision it is taken to
             repeal, so the reference may still be doing its job
  rejected   the finding is wrong
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AS_OF = "2026-12-10"
REVIEWER = "AI agent (Claude), reading the acts as published in the Diário da República; not reviewed by a lawyer"
DATE = "2026-12-10"

# Verdicts reached after the first review round, with the day they were read.
READ_ON = {"4b178a6e73": "2026-12-11", "fb2d6bf121": "2026-12-15", "f7d695ec87": "2026-12-15", "8904c51fbd": "2026-12-15"}

C, U = "confirmed", "uncertain"
VERDICTS = {
    # ---- targets that do not exist -------------------------------------------------
    "1052728494": (C, "CIRS art. 10.º-A n.º 6 cites 'alínea b) do n.º 1 do artigo 60.º'. Printed so in the Código do IRS as republished by Lei n.º 82-E/2014; Decreto-Lei n.º 41/2016 prints the número as unchanged. Art. 60.º n.º 1 lost its alíneas when Lei n.º 42/2016 (art. 190.º) set a single filing period."),
    "c9def3d678": (C, "CIRS art. 17.º-A n.º 6 cites 'alínea a) do n.º 1 do artigo 60.º'. Same cause as art. 10.º-A n.º 6: art. 60.º n.º 1 has had no alíneas since Lei n.º 42/2016."),
    "4dac235a80": (C, "CIRS art. 73.º n.º 7 cites 'alínea f) do n.º 1 do artigo 42.º do Código do IRC'. Printed so in the republication by Lei n.º 82-E/2014; Lei n.º 42/2016 and Lei n.º 45-A/2024 print the número as unchanged. Art. 42.º of the Código do IRC as republished by Lei n.º 2/2014 ('Reconstituição de jazidas') has only alíneas a) and b) in its n.º 1, on another subject. The rule on non-deductible expenses that the sentence describes moved elsewhere in the IRC code when it was renumbered; which provision is now meant is a legal question."),
    "77c758b3d2": (C, "Código do Trabalho art. 285.º n.º 14 cites 'alínea m) do n.º 1 do artigo 3.º'. Printed so in Lei n.º 18/2021; Lei n.º 13/2023 prints the número as unchanged. Art. 3.º n.º 1 has no alíneas; the list with an alínea m) is in n.º 3."),
    "8bd43ffcb1": (C, "CIRS art. 72.º n.º 18 a) cites 'alínea b) do n.º 12 do artigo anterior'. The sentence was n.º 12 a) in the republication by Lei n.º 82-E/2014 and has only been renumbered since (Lei n.º 2/2020: '18 - (Anterior n.º 17.)'; Lei n.º 12/2022: 'a) [Anterior alínea a) do n.º 17.]'). In 2014, art. 71.º n.º 12 was the 35 % withholding rule with alíneas a) to c); Lei n.º 71/2018 moved it to n.º 16 and Lei n.º 24-D/2022 to n.º 17. Today's art. 71.º n.º 12 has no alíneas."),
    "9ed284142f": (C, "Código do Trabalho art. 463.º n.º 3 cites 'alínea e) do número anterior'. Printed so in Lei n.º 7/2009 and never amended. N.º 2 has no alíneas; alínea e) is in n.º 1 (n.º 2 itself says 'alínea e) do número anterior' correctly)."),
    "e8237bdedc": (C, "Código do IRC art. 51.º n.º 1 b) says 'a participação referida no número anterior'. Printed so in Lei n.º 7-A/2016 (art. 133.º); Lei n.º 82-A/2023 prints n.º 1 as unchanged. N.º 1 is the first número; the participation is described in alínea a) of the same número."),
    "51a6997ab0": (C, "Código de Processo Civil art. 1102.º n.º 1 c) cites 'alínea e) do n.º 2 e do n.º 3 do artigo 1097.º'. Printed so in Lei n.º 117/2019 and not amended since. Art. 1097.º n.º 2 has alíneas a) to c); the compromisso de honra is alínea e) of n.º 3. Art. 1102.º n.º 2, the only other reading, has no alíneas either."),
    # ---- targets that are repealed -------------------------------------------------
    "179b0e8a3d": (C, "Código Civil art. 1937.º d) cites 'n.º 3 do artigo 2192.º'. Printed so in the Código Civil of 1966; Decreto-Lei n.º 227/94 prints alínea d) as unchanged. Lei n.º 49/2018 repealed art. 2192.º n.º 3 and moved its content to n.º 2; the same law changed the parallel citation in art. 2195.º b) to 'n.º 2 do artigo 2192.º' but left this one."),
    "2ac533e518": (C, "Código de Processo Penal art. 412.º n.º 4 cites 'n.º 3 do artigo 364.º'. Printed so in Lei n.º 27/2015. Lei n.º 94/2021 repealed art. 364.º n.º 3 (repeal clause and 'art. 364.º ... 3 - (Revogado.)') without touching art. 412.º."),
    "43b8a3639f": (C, "Código de Processo Civil art. 249.º n.º 7 says 'a parte final do número anterior'. The sentence was n.º 2 (Decreto-Lei n.º 97/2019) and pointed at n.º 1. Decreto-Lei n.º 87/2024 renumbered it ('7 - (Anterior n.º 2.)') and repealed n.º 6 in the same breath, so the número before it is now '6 - (Revogado.)'. The rule on the day of notification is in n.º 5."),
    "9ce9dc86b4": (C, "Código do IRC art. 86.º-B n.º 5 cites 'o limite previsto no n.º 2'. Printed so in the republication by Lei n.º 2/2014; four later acts print n.º 5 as unchanged. Lei n.º 71/2018 art. 265.º: 'É revogado o n.º 2 do artigo 86.º-B do Código do IRC.'"),
    "a0d9c3bac2": (C, "CIRS art. 7.º n.º 3 d) cites 'n.º 7 do artigo 5.º'. Lei n.º 82-E/2014 repealed art. 5.º n.º 7 and, in the same republication, prints both '7 - (Revogado.)' in art. 5.º and this citation in art. 7.º."),
    "dd16fc25a1": (C, "Código de Processo Penal art. 479.º n.º 1 c) cites 'artigo 481.º'. Printed so in Decreto-Lei n.º 317/95. Lei n.º 115/2009 art. 8.º n.º 2 a) repealed 'os artigos 476.º, 480.º a 486.º, ...' of the code."),
    "debfa12fc4": (C, "Código do IRC art. 137.º n.º 7 cites 'pagamento especial por conta previsto no artigo 106.º'. Lei n.º 12/2022 art. 329.º repealed art. 106.º and expressly leaves it out of the rule that keeps the other repealed provisions in force ('com exceção do artigo 106.º'). Whether n.º 7 still matters for payments made before 2022 is a legal question."),
    "ff76cf04cd": (C, "CIRS art. 102.º-A n.º 1 cites 'deduções à coleta previstas no artigo 79.º'. The republication by Lei n.º 82-E/2014 prints this citation and, in the same text, 'Artigo 79.º ... (Revogado.)'."),
    "234249c1d0": (C, "Código de Processo Civil art. 145.º n.º 4 b) cites 'alíneas a) a c) do n.º 7 do artigo anterior'. Printed so in Decreto-Lei n.º 97/2019. Decreto-Lei n.º 87/2024 repealed alínea c) of art. 144.º n.º 7 and did not amend art. 145.º. Alíneas a) and b) remain."),
    "bf3e00b0f3": (C, "CIRS art. 92.º n.º 3 a) cites 'alíneas a), b) e c) do n.º 6 do artigo 10.º'. The republication by Lei n.º 82-E/2014 prints this citation and, in art. 10.º n.º 6, 'c) (Revogada).' Alíneas a) and b) remain."),
    "e27f3b59f9": (C, "Código do IRC art. 90.º n.º 10 cites 'alíneas b) e c) do n.º 1'. Lei n.º 114/2017: 'É revogada a alínea c) do n.º 1 do artigo 90.º do Código do IRC'; that law and Lei n.º 12/2022 print n.º 10 as unchanged. Alínea b) remains."),
    "0532df0083": (C, "Código do IVA art. 45.º n.º 1 cites 'artigos 41.º ou 43.º'. Printed so in the republication by Decreto-Lei n.º 102/2008; Decreto-Lei n.º 197/2012 prints n.º 1 as unchanged. Lei n.º 66-B/2012 art. 199.º: 'São revogados o n.º 33 do artigo 9.º e o artigo 43.º do Código do IVA.' DRE's state field still marks art. 43.º as in force and shows its old wording; its amendment note records the repeal. Art. 41.º remains."),
    "0a62535224": (C, "Código do IVA art. 48.º n.º 1 cites 'artigos 41.º ou 43.º'. Printed so in Decreto-Lei n.º 197/2012 of August 2012. Lei n.º 66-B/2012 art. 199.º repealed art. 43.º of the code that December and did not amend art. 48.º. Art. 41.º remains."),
    "4b178a6e73": (C, "Código do Trabalho art. 5.º n.º 7 says 'a violação do disposto nos n.os 1, 3, 4 ou 5'. Printed so in Lei n.º 7/2009 and not amended since. Lei n.º 13/2023 art. 33.º: 'São revogados: a) O n.º 5 do artigo 5.º, os n.os 5 e 6 do artigo 127.º e o n.º 5 do artigo 433.º do Código do Trabalho'; its art. 2.º does not list art. 5.º among the articles it rewrites. Its art. 35.º n.º 1 ('Aplicação no tempo') keeps the earlier wording only for 'efeitos de factos ou situações anteriores'. N.os 1, 3 and 4 remain."),
    # ---- repealed, but kept applicable to some cases by the repealing act ------------
    "0062c1fd4d": (U, "CIRS art. 72.º-A n.º 1 cites n.º 10 of art. 72.º, repealed by Lei n.º 82/2023. That law's transitional rule keeps 'os n.os 10 e 12 do artigo 72.º ... na redação anterior' applicable to taxpayers already registered as non-habitual residents. The other números in the same list (3, 4, 6) exist but art. 72.º has been renumbered several times since this sentence was written."),
    "1da97549cd": (U, "CIRS art. 72.º n.º 13 cites n.º 10 of the same article (Lei n.º 21/2023), repealed by Lei n.º 82/2023, which prints '13 - [...]'. The same law keeps n.os 10 and 12 applicable to taxpayers already registered as non-habitual residents."),
    "5694c3d251": (U, "CIRS art. 72.º n.º 13 cites n.º 12 of the same article. Same situation as n.º 10: repealed by Lei n.º 82/2023 and kept applicable by its transitional rule."),
    "494664459c": (U, "CIRS art. 81.º n.º 10 cites n.º 8 of the same article (Lei n.º 2/2020), repealed by Lei n.º 82/2023, which prints '10 - [...]' and keeps 'os n.os 4 a 8 do artigo 81.º ... na redação anterior' applicable to taxpayers already registered as non-habitual residents."),
    "d1009dbe49": (U, "CIRS art. 101.º-B n.º 4 cites 'n.os 4 a 6 do artigo 81.º'. Lei n.º 2/2020 repealed n.º 6 and keeps arts. 22.º, 72.º and 81.º 'na redação anterior' applicable to existing non-habitual residents."),
    "30559bec94": (U, "Código de Processo Civil art. 999.º cites 'artigos 1776.º e 1777.º do Código Civil'. Printed so in Lei n.º 41/2013 and not amended since. Decreto-Lei n.º 272/2001 art. 21.º: 'São revogados: a) O artigo 1777.º do Código Civil', in force from 1 January 2002, twelve years before the code that cites it. Its art. 22.º keeps the earlier rules for cases pending on that date; whether any such case can still exist is not a question of text. DRE's state field still marks art. 1777.º as in force; its amendment note records the repeal. Art. 1776.º remains."),
    "f7d695ec87": (U, "Código do IVA art. 87.º n.º 4 cites 'alíneas a) do n.º 2 do artigo 65.º'. Printed so in the republication by Decreto-Lei n.º 102/2008 and not amended since. Decreto-Lei n.º 49/2025 repealed art. 65.º n.º 2 (art. 17.º b), and '2 - (Revogado.)'). Its art. 18.º n.º 2 makes arts. 65.º and 67.º 'na redação conferida pelo presente decreto-lei' applicable to operations 'realizadas a partir de 1 de julho de 2025', so the earlier wording still governs the operations before that day, the ones art. 87.º n.º 4 serves to assess. Recorded as confirmed until 2026-12-15, when the transitional rule was read with F-fb2d6bf121, the other citation of the same sentence."),
    "8904c51fbd": (U, "Código do IVA art. 78.º n.º 6 cites 'alíneas b) e c) do n.º 1 do artigo 67.º'. Printed so in the republication by Decreto-Lei n.º 102/2008; five later acts print n.º 6 as unchanged. Decreto-Lei n.º 49/2025 repealed alínea c) (art. 17.º b), and 'c) (Revogada.)'). Alínea b) remains. Its art. 18.º n.º 2 makes arts. 65.º and 67.º 'na redação conferida pelo presente decreto-lei' applicable to operations 'realizadas a partir de 1 de julho de 2025', so the earlier wording still governs the operations before that day, and art. 78.º n.º 6 lets errors in their declarations be corrected for two years. Recorded as confirmed until 2026-12-15, when the transitional rule was read."),
    "fb2d6bf121": (U, "Código do IVA art. 87.º n.º 4 cites 'c) do n.º 1 do artigo 67.º', after 'alíneas a) do n.º 2 do artigo 65.º'. Printed so in the republication by Decreto-Lei n.º 102/2008 and not amended since. Decreto-Lei n.º 49/2025 repealed alínea c), the yearly declaration of purchases by retailers of the special scheme (art. 17.º b), and 'c) (Revogada.)'). Its art. 18.º n.º 2 makes arts. 65.º and 67.º 'na redação conferida pelo presente decreto-lei' applicable to operations 'realizadas a partir de 1 de julho de 2025', so the earlier wording still governs the operations before that day, the ones art. 87.º n.º 4 serves to assess."),

    # ---- recorded by DRE as repealed by acts that do not name the provision -----------
    "3a286b1821": (U, "Código Civil art. 1531.º n.º 1 (direito de superfície) cites 'artigos 1505.º e 1506.º'. Printed so in the Código Civil of 1966 and never amended. Art. 1505.º belongs to the chapter on enfiteuse. Decreto-Lei n.º 195-A/76 (art. 1.º: 'É abolida a enfiteuse a que se acham sujeitos os prédios rústicos') and Decreto-Lei n.º 233/76 (art. 1.º: 'É extinta a enfiteuse relativa a prédios urbanos'; 'Deixa de ser admissível a enfiteuse') abolished it without naming the articles and without a repeal clause. DRE's amendment notes record the article as repealed by those acts; its state field says in force. Whether the rule on the time and place of payment still applies to the direito de superfície through this citation is a legal question."),
    "ecf88700db": (U, "Código Civil art. 1531.º n.º 1 cites 'artigos 1505.º e 1506.º'. Same situation as art. 1505.º: art. 1506.º (solidarity of several senhorios or enfiteutas) is recorded by DRE as repealed by Decreto-Lei n.º 195-A/76 and Decreto-Lei n.º 233/76, which abolish enfiteuse without naming the article."),
    "848a2a8a6b": (U, "Código do IRC art. 90.º n.º 9 cites 'alíneas a) a d) do n.º 2'. Lei n.º 12/2022 repealed alínea d) but art. 329.º n.º 2 b) keeps the repealed provisions (other than art. 106.º) 'em vigor até à cessação da produção dos respetivos efeitos'."),
}

# The 40 resolved references with the smallest sha256("sample-1|" + uid): source sentence
# and target text were read side by side for each. All 40 point at the provision the
# sentence means; one is coarser than what is written.
RESOLVED_SAMPLE = [
    "8509232078", "035a0a5d75", "234a48fdb9", "5e27d57aa2", "639a1cb284", "56a1689d6b",
    "8040766315", "3b0bb4a7d1", "dad6273e51", "5efd1fb22c", "17c962cae8", "a69b31c520",
    "78f7f63338", "8fa9159af5", "5b3f10631e", "c535b27210", "d6ee23cdc0", "f4591975cd",
    "3b62351567", "c5fd64f31b", "cc48314b6b", "4464456848", "69799281ae", "d8965e06a5",
    "1091eee829", "f97783d7f7", "847f7c9b69", "9ce91797d6", "a3703ad475", "e2e69725fd",
    "9df113315c", "fcf68129ec", "7100231d89", "e0fcfede23", "dee7fe0aa1", "642c2b30ef",
    "c41a6236f8", "2823ba4dd7", "e6a9b4aa30", "39f119adc0",
]
# The same reading on the whole consolidated corpus (`make full`), which this repository does
# not hold: the 60 resolved references with the smallest sha256("sample-2|" + uid), read on
# 2026-12-11. One is wrong.
WIDER_SAMPLE = [
    "70bb2b3f0a", "e29f70c279", "aaad862b2b", "60301d206c", "c3c081caf2", "c6503258fe",
    "247dbe7304", "a446afcd53", "7b1ea1a81c", "57b994240d", "77feb7e962", "f45f55be44",
    "053b5d4aad", "213e19cdf5", "276d92df07", "ecfe01b270", "3289f1dd86", "7be1b7e079",
    "2f228b95fd", "1b76336cd1", "87fe16a87a", "0e91397ae3", "94d5d54760", "c0f6c69e9e",
    "9989767b69", "77362b2da1", "1c83dc0a38", "c1703c47ac", "017835b562", "b4ae401258",
    "d9e4a2b037", "13e437b628", "b96f4e4eb3", "3d8e946fe6", "979959783e", "00f114e710",
    "cc95f676e3", "18efa820e0", "4515117796", "3d39e8b447", "116b946de8", "c9b1103cc0",
    "4ddb9df57b", "2695e5fcf9", "7ea7c4ac53", "be8bea42ef", "7b4cf200dd", "5ee301a6ae",
    "b1b12173c9", "13e4220d8f", "95c7ec674d", "ab84d638e4", "d86fde9264", "f3bb3bb557",
    "1282da4329", "b30cf727d8", "dd00e7011a", "e97bc027ee", "e2d2048814", "44ac61bb50",
]
WIDER_SAMPLE_WRONG = {
    "e2d2048814": "Portaria n.º 142/2025 art. 21.º-A: 'os objetivos específicos estabelecidos no n.º 2 do artigo 6.º e para os objetivos definidos para as Redes Nacionais da PAC no n.º 4 do artigo 126.º do Regulamento (UE) 2021/2115'. Read as n.º 2 of artigo 6.º of the portaria, which is about eligible activities; the specific objectives are those of artigo 6.º of the regulation named at the end of the sentence. The words between the two citations hide the coordination from the resolver.",
}

RESOLVED_SAMPLE_NOTES = {
    "8040766315": "correct but coarser than written: 'artigos 814.º, 829.º, 830.º, 831.º e 832.º, alínea g)' resolves to artigo 832.º, not to its alínea g)",
}


def main() -> int:
    cross_path = ROOT / "build" / "crosscheck.json"
    cross = json.loads(cross_path.read_text(encoding="utf-8"))
    # The evidence the verdicts rest on is kept next to them, so that the report can be
    # rebuilt from the repository alone.
    evidence = ROOT / "datasets" / "crosscheck" / f"{AS_OF}.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_bytes(cross_path.read_bytes())
    unknown = sorted(set(VERDICTS) - set(cross))
    pending = sorted(set(cross) - set(VERDICTS))
    if unknown:
        print(f"make_reviews: verdicts for findings that no longer exist: {unknown}", file=sys.stderr)
    reviews = {}
    for uid, (verdict, note) in VERDICTS.items():
        if uid not in cross:
            continue
        record = cross[uid]
        urls = [entry["url"] for entry in record["citing_text"] if entry["found"] or entry["citing_numero_as_printed"]]
        urls += [entry["url"] for entry in record.get("target_text", []) if entry["blocks"] or entry["repeal_clauses"]]
        reviews[uid] = {
            "finding": record["finding"], "verdict": verdict, "note": note, "reviewer": REVIEWER, "date": READ_ON.get(uid, DATE),
            "checked_against": list(dict.fromkeys(url for url in urls if url)),
            "citing_words_found_in_an_act": any(entry["found"] for entry in record["citing_text"]),
        }  # fmt: skip
    path = ROOT / "datasets" / "reviews" / f"{AS_OF}.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    existing.update({
        "snapshot": AS_OF,
        "reviews": dict(sorted(reviews.items())),
        "resolved_sample": {
            "selection": 'the 40 references with status "resolved" and the smallest sha256("sample-1|" + uid)',
            "reviewer": REVIEWER, "date": DATE, "checked": len(RESOLVED_SAMPLE),
            "correct": len(RESOLVED_SAMPLE), "incorrect": 0, "notes": RESOLVED_SAMPLE_NOTES, "uids": RESOLVED_SAMPLE,
        },
        "resolved_sample_whole_corpus": {
            "selection": 'of every consolidated diploma, the 60 references with status "resolved" and the smallest sha256("sample-2|" + uid)',
            "reviewer": REVIEWER, "date": "2026-12-11", "checked": len(WIDER_SAMPLE),
            "correct": len(WIDER_SAMPLE) - len(WIDER_SAMPLE_WRONG), "incorrect": len(WIDER_SAMPLE_WRONG), "notes": WIDER_SAMPLE_WRONG, "uids": WIDER_SAMPLE,
        },
    })  # fmt: skip
    path.write_text(json.dumps(existing, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"make_reviews: {len(reviews)} review(s) -> {path.relative_to(ROOT)}; {len(pending)} candidate(s) without a verdict {pending or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
