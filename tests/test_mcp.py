import asyncio
import json

import pytest

pytest.importorskip("mcp")
from invoice_desk import mcp_server as m  # noqa: E402
from conftest import GOOD  # noqa: E402


def test_mcp_read_then_check():
    fields = m.read_invoice_text(GOOD)["fields"]
    out = m.check_invoice(json.dumps(fields), "2026-11-05")
    assert out["decision"] == "approved"
    fields["vat_amount"] = 10.0
    assert m.check_invoice(json.dumps(fields), "2026-11-05")["decision"] == "rejected"


def test_mcp_lists_rules():
    assert len(m.explain_rules()) == len(m._RULES) == 20 and "total" in m.list_fields()


@pytest.fixture
def no_index(monkeypatch, tmp_path):
    """No PDF index, no embeddings, and a fresh service: the rules corpus alone, as on a machine with no setup."""
    monkeypatch.setenv("INVOICE_DESK_GUIDANCE_INDEX", str(tmp_path / "none.sqlite"))
    monkeypatch.delenv("INVOICE_DESK_EMBED", raising=False)
    monkeypatch.setattr(m, "_GUIDANCE", None)


def test_mcp_search_guidance_finds_the_rule_card_in_the_rules_group(no_index):
    out = m.search_guidance("What does the VAT rate check do?")
    assert out["found"] and [g["corpus"] for g in out["groups"]] == ["Invoice Desk rules", "ZATCA guidance"]
    assert out["groups"][0]["passages"][0]["section"] == "vat_rate" and out["groups"][1]["passages"] == []
    assert out["disclaimer"] == "Guidance, not legal advice."


def test_mcp_search_guidance_with_an_index_ranks_the_guidelines_in_their_own_group(monkeypatch, tmp_path, no_index):
    from test_guidance_service import make_index
    monkeypatch.setenv("INVOICE_DESK_GUIDANCE_INDEX", str(make_index(tmp_path / "idx.sqlite")))
    out = m.search_guidance("Where is the UUID stored?", k=2)
    assert out["groups"][1]["passages"][0]["page"] == 10 and len(out["groups"][1]["passages"]) <= 2


def test_mcp_search_guidance_says_nothing_found_and_reports_a_bad_question(no_index):
    assert m.search_guidance("How do I cook rice?")["found"] is False
    assert m.search_guidance("  ") == {"found": False, "error": "Type a question."}
    assert "search_guidance" in {t.name for t in asyncio.run(m.mcp.list_tools())}
