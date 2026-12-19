"""The QR payload's structure: tags 1 to 5, each once, in order, lengths in bytes. Made-up data throughout."""
import base64

import pytest

from invoice_desk import qr
from invoice_desk.rules import Ctx, run_rules
from test_rules import TODAY, inv

# reported by a developer: the seller name length byte says 11 (letters), the name is 21 bytes
REPORTED = "AQvZhdmC2YfZiSDYp9mE2YbYrtmE2KkCDzMwMDAwMDAwMDAwMDAwMwMUMjAyNi0xMi0wN1QxMDozMDowMFoEBjExNS4wMAUFMTUuMDA="
NAME = "مقهى النخلة"
VAT, STAMP = "300000000000003", "2026-12-07T10:30:00Z"


def build(entries) -> str:
    """base64 of (tag, value, length) entries; a length of None counts bytes."""
    out = bytearray()
    for tag, value, length in entries:
        raw = value.encode("utf-8")
        out += bytes([tag, len(raw) if length is None else length]) + raw
    return base64.b64encode(bytes(out)).decode("ascii")


def parts(name=NAME, total="115.00", vat="15.00"):
    return [(1, name), (2, VAT), (3, STAMP), (4, total), (5, vat)]


def letters_payload(name=NAME) -> str:
    """A payload as a supplier might build it: tag 1's length counts letters."""
    return build([(t, v, len(v) if t == 1 else None) for t, v in parts(name)])


def legacy_reads(payload: str) -> bool:
    """The old reader's loop: true when it finds no error, even if the structure is wrong."""
    raw, i = base64.b64decode(payload), 0
    while i + 2 <= len(raw):
        n = raw[i + 1]
        if len(raw[i + 2 : i + 2 + n]) != n:
            return False
        i += 2 + n
    return True


def run(payload, seller_name=NAME):
    fields = inv(qr_payload=payload, seller_name=seller_name, issue_date="2026-12-07", total=115.0, subtotal=100.0, vat_amount=15.0)
    rule = [dict(key="r", name="r", type="qr_match", params={}, severity="reject", enabled=True, message="")]
    r = run_rules(rule, fields, Ctx(today=TODAY))[0]
    return r["status"], r["detail"]


def test_reported_payload_is_recovered_and_explained():
    info = qr.inspect(REPORTED)
    assert info["recovered"] and info["values"]["seller_name"] == NAME
    assert info["values"]["total"] == "115.00" and info["values"]["vat_amount"] == "15.00"
    assert info["problems"] == ["QR length counts letters, not bytes: seller name: length says 11, the value is 21 bytes"]
    assert qr.decode(REPORTED)["seller_name"] == NAME
    status, detail = run(REPORTED)
    assert status == "fail" and "seller name: length says 11, the value is 21 bytes" in detail


def test_letters_not_bytes_that_the_old_reader_accepted_is_still_caught():
    payload = letters_payload("ا")  # one letter, 2 bytes, length byte 1: no parse error
    assert legacy_reads(payload)
    info = qr.inspect(payload)
    assert info["recovered"] and info["values"]["seller_name"] == "ا"
    assert info["problems"] == ["QR length counts letters, not bytes: seller name: length says 1, the value is 2 bytes"]
    assert run(payload, seller_name="ا")[0] == "fail"


def test_a_correct_arabic_payload_passes():
    payload = qr.encode(NAME, VAT, STAMP, 115.0, 15.0)
    assert qr.inspect(payload) == {"values": dict(seller_name=NAME, seller_vat=VAT, timestamp=STAMP, total="115.00", vat_amount="15.00"),
                                   "problems": [], "recovered": False, "phase2": []}
    assert run(payload) == ("pass", "QR agrees with printed values")


def test_ascii_names_cannot_be_confused():
    assert qr.inspect(qr.encode("Acme", VAT, STAMP, 115.0, 15.0))["problems"] == []


@pytest.mark.parametrize("drop,word", [(4, "total"), (5, "VAT amount"), (1, "seller name"), (2, "VAT number"), (3, "time stamp")])
def test_a_missing_tag_fails(drop, word):
    payload = build([(t, v, None) for t, v in parts() if t != drop])
    assert run(payload) == ("fail", f"QR has no {word}")


def test_a_qr_with_only_some_tags_names_each_missing_one():
    payload = build([(t, v, None) for t, v in parts() if t <= 3])
    assert qr.inspect(payload)["problems"] == ["QR has no total", "QR has no VAT amount"]
    assert run(payload) == ("fail", "QR has no total; QR has no VAT amount")


def test_wrong_total_is_still_compared_when_the_structure_is_fine():
    status, detail = run(qr.encode(NAME, VAT, STAMP, 200.0, 15.0))
    assert status == "fail" and "QR total 200.00 vs printed 115.00" in detail


def test_truncated():
    good = base64.b64decode(qr.encode(NAME, VAT, STAMP, 115.0, 15.0))
    payload = base64.b64encode(good[:-3]).decode()
    assert qr.inspect(payload)["problems"] == ["QR payload is cut short: an entry runs past the end"]
    assert qr.decode(payload) is None
    assert run(payload) == ("fail", "QR payload is cut short: an entry runs past the end")
    stray = base64.b64encode(good + b"\x06").decode()  # a lone byte after tag 5
    assert qr.inspect(stray)["problems"] == ["QR payload is cut short: an entry runs past the end"]


@pytest.mark.parametrize("payload", ["not base64 !!", "***", "abc"])
def test_not_base64(payload):
    assert qr.inspect(payload)["problems"] == ["QR payload is not valid base64"]
    assert qr.decode(payload) is None
    assert run(payload) == ("fail", "QR payload is not valid base64")


def test_unknown_repeated_and_unordered_tags():
    extra = build([(t, v, None) for t, v in parts()] + [(10, "x", None)])
    assert qr.inspect(extra)["problems"] == ["QR has an unknown tag (10)"]
    twice = build([(t, v, None) for t, v in parts()] + [(4, "1.00", None)])
    assert qr.inspect(twice)["problems"] == ["QR repeats the total tag"]
    swapped = build([(t, v, None) for t, v in [(2, VAT), (1, NAME), (3, STAMP), (4, "115.00"), (5, "15.00")]])
    assert qr.inspect(swapped)["problems"] == ["QR tags are out of order"]
    assert run(extra)[0] == run(twice)[0] == run(swapped)[0] == "fail"


# ---- tags 1 to 5 must be valid UTF-8 (no replacement characters) -------------------------------------------------
def raw_payload(values: dict, letters_tag1: int | None = None) -> str:
    """Tags 1 to 5 from raw bytes (so tests can put in invalid UTF-8)."""
    out = bytearray()
    for tag in range(1, 6):
        v = values[tag]
        out += bytes([tag, letters_tag1 if (tag == 1 and letters_tag1 is not None) else len(v)]) + v
    return base64.b64encode(bytes(out)).decode("ascii")


GOOD_RAW = {1: NAME.encode(), 2: VAT.encode(), 3: STAMP.encode(), 4: b"115.00", 5: b"15.00"}


@pytest.mark.parametrize("tag,word", [(1, "seller name"), (2, "VAT number"), (3, "time stamp"), (4, "total"), (5, "VAT amount")])
def test_invalid_utf8_in_tags_1_to_5_is_rejected(tag, word):
    payload = raw_payload({**GOOD_RAW, tag: b"20\xff\xfe\xc3"})
    info = qr.inspect(payload)
    assert info["problems"] == [f"QR {word} is not valid UTF-8 text"]
    assert info["values"] is None and qr.decode(payload) is None
    assert run(payload) == ("fail", f"QR {word} is not valid UTF-8 text")


def test_invalid_utf8_in_tag_3_is_not_accepted_with_replacement_characters():
    stamp = STAMP.encode()[:-3] + b"\xff\xfe\xfd"
    payload = raw_payload({**GOOD_RAW, 3: stamp})
    assert "�" not in str(qr.inspect(payload)["values"])
    assert qr.inspect(payload)["problems"] == ["QR time stamp is not valid UTF-8 text"]


def test_two_bad_tags_are_both_named():
    payload = raw_payload({**GOOD_RAW, 3: b"\xff", 4: b"\xc3"})
    assert qr.inspect(payload)["problems"] == ["QR time stamp is not valid UTF-8 text", "QR total is not valid UTF-8 text"]


def test_invalid_utf8_next_to_a_structure_problem_reports_both():
    payload = base64.b64encode(base64.b64decode(raw_payload({**GOOD_RAW, 3: b"\xff"})) + bytes([10, 1]) + b"x").decode()
    problems = qr.inspect(payload)["problems"]
    assert "QR has an unknown tag (10)" in problems and "QR time stamp is not valid UTF-8 text" in problems


def test_letters_recovery_still_works_and_stays_strict():
    assert qr.inspect(letters_payload())["recovered"] is True
    # the same letters-counted layout, but tag 3 holds invalid UTF-8: rejected, not recovered with replacement characters
    # (tag 3 is b"\xc3(" with length 1: a lead byte followed by a non-continuation byte, which counts as one "letter")
    out = bytearray()
    for tag, v, n in [(1, GOOD_RAW[1], 11), (2, GOOD_RAW[2], None), (3, b"\xc3(", 1), (4, GOOD_RAW[4], None), (5, GOOD_RAW[5], None)]:
        out += bytes([tag, len(v) if n is None else n]) + v
    info = qr.inspect(base64.b64encode(bytes(out)).decode())
    assert info["values"] is None and not info["recovered"]
    assert info["problems"] == ["QR time stamp is not valid UTF-8 text"]


def test_phase_2_bytes_are_still_never_decoded():
    # tags 6 to 9 are not UTF-8 and must not be flagged
    assert qr.inspect(build_p2((6, 7, 8, 9)))["problems"] == []


def test_the_new_sentence_has_an_arabic_translation_with_the_same_placeholders():
    import json
    from pathlib import Path
    ar = json.loads((Path(__file__).resolve().parents[1] / "web" / "src" / "locales" / "ar.json").read_text(encoding="utf-8"))
    assert "{qrtag}" in ar["QR {qrtag} is not valid UTF-8 text"]


# ---- ZATCA Phase 2: tags 6 to 9 are raw bytes, accepted after tag 5, never decoded or verified ----------------------
NOTE = "Phase 2 fields present (not verified)"
BAD_UTF8 = {6: b"\xff\xfe\xfd", 7: b"\x30\x45\x02\x21\x00\x80", 8: b"\xc3", 9: b"\xff" * 70}  # none of it is valid UTF-8


def build_p2(tags, name=NAME, letters=False, order=None):
    """Tags 1 to 5 (tag 1's length counts letters when asked), then the given Phase 2 tags as raw bytes."""
    out = bytearray()
    for t, v in parts(name):
        raw = v.encode("utf-8")
        out += bytes([t, len(v) if letters and t == 1 else len(raw)]) + raw
    for t in (order or tags):
        out += bytes([t, len(BAD_UTF8[t])]) + BAD_UTF8[t]
    return base64.b64encode(bytes(out)).decode("ascii")


@pytest.mark.parametrize("tags", [(6, 7, 8), (6, 7, 8, 9), (8, 9), (7,), (9,)])
def test_phase_2_tags_pass_and_are_noted(tags):
    payload = build_p2(tags)
    info = qr.inspect(payload)
    assert info["problems"] == [] and not info["recovered"] and info["phase2"] == list(tags)
    assert set(info["values"]) == {"seller_name", "seller_vat", "timestamp", "total", "vat_amount"}  # raw tags are not exposed
    assert info["values"]["seller_name"] == NAME
    assert run(payload) == ("pass", f"QR agrees with printed values; {NOTE}")


def test_a_qr_without_phase_2_tags_has_no_note():
    assert qr.inspect(qr.encode(NAME, VAT, STAMP, 115.0, 15.0))["phase2"] == []


def test_phase_2_note_follows_a_real_mismatch_too():
    bad =base64.b64encode(base64.b64decode(build_p2((6, 7, 8))).replace(b"115.00", b"200.00")).decode()
    status, detail = run(bad)
    assert status == "fail" and detail == f"QR total 200.00 vs printed 115.00; {NOTE}"


def test_tags_above_9_are_still_unknown():
    extra = base64.b64encode(base64.b64decode(build_p2((6, 7, 8, 9))) + bytes([10, 1]) + b"x").decode()
    assert qr.inspect(extra)["problems"] == ["QR has an unknown tag (10)"]
    assert run(extra)[0] == "fail"


def test_phase_2_tags_out_of_order_or_repeated_fail():
    swapped = build_p2((6, 7, 8), order=(7, 6, 8))
    assert qr.inspect(swapped)["problems"] == ["QR tags are out of order"]
    assert run(swapped)[0] == "fail"
    twice = build_p2((6, 7), order=(6, 7, 7))
    assert qr.inspect(twice)["problems"] == ["QR repeats Phase 2 tag 7"]
    # a Phase 2 tag before tag 5 is out of order for tag 5, not accepted
    before = [(1, NAME), (2, VAT), (3, STAMP), (4, "115.00"), (6, "x"), (5, "15.00")]
    assert qr.inspect(build([(t, v, None) for t, v in before]))["problems"] == ["QR tags are out of order"]


def test_arabic_letter_count_still_recovers_with_tags_8_and_9_present():
    payload = build_p2((6, 7, 8, 9), letters=True)  # tag 1's length says 11 letters, the name is 21 bytes
    info = qr.inspect(payload)
    assert info["recovered"] and info["values"]["seller_name"] == NAME and info["phase2"] == [6, 7, 8, 9]
    assert info["problems"] == ["QR length counts letters, not bytes: seller name: length says 11, the value is 21 bytes"]
    status, detail = run(payload)
    assert status == "fail" and "seller name: length says 11, the value is 21 bytes" in detail


def test_raw_tag_bytes_that_look_like_a_utf8_lead_byte_do_not_break_the_recovery():
    # tag 9 starts with 0xE2 (a 3-byte lead) and is only 2 bytes long: counted as letters it would run past the end
    raw = base64.b64decode(build_p2((), letters=True)) + bytes([9, 2, 0xE2, 0x82])
    info = qr.inspect(base64.b64encode(raw).decode())
    assert info["recovered"] and info["phase2"] == [9] and info["values"]["seller_name"] == NAME


def test_a_cut_short_phase_2_entry_is_cut_short():
    raw = base64.b64decode(build_p2((6,))) + bytes([8, 40]) + b"\x01\x02"
    assert qr.inspect(base64.b64encode(raw).decode())["problems"] == ["QR payload is cut short: an entry runs past the end"]


def test_a_cut_short_payload_that_is_not_a_letters_case_keeps_its_own_diagnosis():
    # length 200 for the name, nothing like it follows
    assert qr.inspect(build([(1, NAME, 200)]))["problems"] == ["QR payload is cut short: an entry runs past the end"]
