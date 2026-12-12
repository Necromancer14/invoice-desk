"""What the review screen reads from a run: each check names its rule type, as it was when the run was checked."""
from conftest import GOOD


def test_every_result_names_its_rule_type(desk, good):
    run = desk.get_run(desk.submit("a.txt", good, "text/plain", "t"))
    types = {x["key"]: x["type"] for x in desk.rules()}
    assert run["results"]
    for res in run["results"]:
        assert res["type"] == types[res["key"]]


def test_rule_type_comes_from_the_version_the_run_was_checked_with(desk, good):
    rid = desk.submit("a.txt", GOOD.replace("150.00 SAR", "100.00 SAR").encode(), "text/plain", "t")
    before = {x["key"]: x["type"] for x in desk.get_run(rid)["results"]}
    rule = next(x for x in desk.rules() if x["type"] == "vat_rate")
    desk.delete_rule(rule["key"], "admin")
    after = {x["key"]: x["type"] for x in desk.get_run(rid)["results"]}
    assert after == before and after[rule["key"]] == "vat_rate"


def test_queue_marks_high_value_only_above_an_upper_limit(desk, good):
    big = (GOOD.replace("Total (including VAT): 1,150.00", "Total (including VAT): 69,000.00")
           .replace("VAT (15%): 150.00", "VAT (15%): 9,000.00").replace("Subtotal: 1,000.00", "Subtotal: 60,000.00")
           .replace("2   500.00   1,000.00", "2   30,000.00   60,000.00"))
    small = GOOD.replace("Invoice No: ACM-2026-0001\n", "")             # waits for review, not for its amount
    negative = GOOD.replace("Invoice No: ACM-2026-0001", "Invoice No: ACM-2026-0009").replace(
        "Total (including VAT): 1,150.00", "Total (including VAT): -1,150.00")
    ids = {name: desk.submit(f"{name}.txt", text.encode(), "text/plain", "t") for name, text in
           (("big", big), ("small", small), ("negative", negative))}
    queue = {q["id"]: q for q in desk.review_queue()}
    assert queue[ids["big"]]["high_value"] is True
    assert queue[ids["small"]]["high_value"] is False
    if ids["negative"] in queue:                                         # a negative total is not a high value
        assert queue[ids["negative"]]["high_value"] is False


def test_unknown_version_falls_back_to_the_current_rules(desk, good):
    rid = desk.submit("a.txt", good, "text/plain", "t")
    desk.db.run("UPDATE runs SET rules_version=999 WHERE id=?", (rid,))
    run = desk.get_run(rid)
    types = {x["key"]: x["type"] for x in desk.rules()}
    assert all(r["type"] == types.get(r["key"]) for r in run["results"])
