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
                                   "problems": [], "recovered": False}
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
    extra = build([(t, v, None) for t, v in parts()] + [(6, "x", None)])
    assert qr.inspect(extra)["problems"] == ["QR has an unknown tag (6)"]
    twice = build([(t, v, None) for t, v in parts()] + [(4, "1.00", None)])
    assert qr.inspect(twice)["problems"] == ["QR repeats the total tag"]
    swapped = build([(t, v, None) for t, v in [(2, VAT), (1, NAME), (3, STAMP), (4, "115.00"), (5, "15.00")]])
    assert qr.inspect(swapped)["problems"] == ["QR tags are out of order"]
    assert run(extra)[0] == run(twice)[0] == run(swapped)[0] == "fail"


def test_a_cut_short_payload_that_is_not_a_letters_case_keeps_its_own_diagnosis():
    # length 200 for the name, nothing like it follows
    assert qr.inspect(build([(1, NAME, 200)]))["problems"] == ["QR payload is cut short: an entry runs past the end"]
