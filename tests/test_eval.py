from invoice_desk.evaluation import evaluate
from invoice_desk.extractors import RuleBasedExtractor


def test_rule_based_eval_numbers_are_sane_and_safe():
    r = evaluate(mode="rules")
    from invoice_desk.evaluation import load_answers
    assert r["count"] == len(load_answers()["invoices"])
    assert r["unsafe_auto_approvals"] == 0 and r["false_rejections"] == 0
    assert r["by_format"]["txt"]["agree"] / r["by_format"]["txt"]["n"] >= 0.85
    assert r["by_format"]["png"]["agree"] / r["by_format"]["png"]["n"] <= 0.3  # images genuinely need Claude
    assert r["by_scenario"]["prompt_injection"]["agree"] == 1


def test_a_perfect_extractor_scores_perfectly():
    """Feeds the answer key back in as if it were a perfect model: pipeline + rules must then match every expected decision."""
    import json
    from invoice_desk.evaluation import SAMPLES
    from invoice_desk.extractors import Extraction
    truth = {i["file"]: i["truth"] for i in json.loads((SAMPLES / "answers.json").read_text(encoding="utf-8"))["invoices"]}

    class Oracle:
        def extract(self, blob, ct, name):
            return Extraction(dict(truth[name]), 1.0, {}, [], "oracle")
    r = evaluate(mode="rules", extractor_factory=lambda *a: Oracle())
    assert r["decision_agreement"] == 1.0 and r["field_accuracy"] == 1.0


def test_iban_and_po_number_are_scored_where_the_answer_key_has_them():
    """The blind spot behind inv-083: a reader that leaves iban and po_number empty must lose points for it."""
    import json
    from invoice_desk.evaluation import SAMPLES
    from invoice_desk.extractors import Extraction
    truth = {i["file"]: i["truth"] for i in json.loads((SAMPLES / "answers.json").read_text(encoding="utf-8"))["invoices"]}

    class DropsBoth:
        def extract(self, blob, ct, name):
            return Extraction(dict(truth[name], iban=None, po_number=None), 1.0, {}, [], "oracle")
    r = evaluate(mode="rules", extractor_factory=lambda *a: DropsBoth())
    with_key = [x for x in r["rows"] if "iban" in truth[x["file"]]]
    assert with_key and all(x["fields_total"] == 14 and "iban" in x["field_hits"] for x in with_key)
    assert all(x["fields_total"] == 12 for x in r["rows"] if "iban" not in truth[x["file"]])
    # XML invoices are always read by the UBL parser, not by the extractor under test, so they still read both
    dropped = [x for x in with_key if x["format"] != "xml"]
    assert dropped and not any(x["field_hits"]["iban"] for x in dropped) and r["field_accuracy"] < 1.0
    # a null po_number in the key is scored too: leaving it empty is right
    assert all(x["field_hits"]["po_number"] == (truth[x["file"]]["po_number"] is None) for x in dropped)
