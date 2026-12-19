import os
from datetime import date

import pytest

os.environ["INVOICE_DESK_AUTOCREATE"] = "0"
# The tests never read the machine's date or hour: every Desk starts at this moment (then runs at real speed). Set
# INVOICE_DESK_NOW=2027-03-01T12:00:00Z to run the whole suite as if it were another day, or =real for the real clock.
os.environ.setdefault("INVOICE_DESK_NOW", "2026-11-06T12:00:00Z")


# "Ask the rules" in the tests: no embeddings, and never the developer's own PDF index (it is not in the repository).
os.environ["INVOICE_DESK_EMBED"] = "off"
os.environ["INVOICE_DESK_GUIDANCE_INDEX"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-guidance-index.sqlite")

# The tests never send a trace anywhere, whatever the machine has set: tracing is forced off and the key is removed.
_TRACING_OFF = {"LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false", "LANGSMITH_TRACING_V2": "false"}
_TRACING_KEYS = ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")


def _force_tracing_off() -> None:
    os.environ.update(_TRACING_OFF)
    for name in _TRACING_KEYS:
        os.environ.pop(name, None)


_force_tracing_off()

from invoice_desk.auth import Auth  # noqa: E402
from invoice_desk.desk import Desk  # noqa: E402

TODAY = date(2026, 11, 5)

GOOD = """TAX INVOICE
Invoice No: ACM-2026-0001
Issue Date: 2026-10-01
Due Date: 2026-11-01
Seller: Acme Trading
Seller VAT No: 300000000000003
Buyer: Beta Foods
Currency: SAR

Description   Qty   Unit price   Total
1. Consulting   2   500.00   1,000.00

Subtotal: 1,000.00 SAR
VAT (15%): 150.00 SAR
Total (including VAT): 1,150.00 SAR
"""


@pytest.fixture(autouse=True)
def tracing_stays_off():
    """Off before each test, and off again after it, so a test that switched tracing on (or left it on in os.environ)
    cannot leak that into the next one. This fixture is set up first and torn down last."""
    _force_tracing_off()
    yield
    _force_tracing_off()


@pytest.fixture
def desk():
    return Desk(":memory:", today=TODAY, sync=True)


@pytest.fixture
def auth():
    return Auth(secret="test-secret", demo=True, users="boss:pw:admin")


@pytest.fixture
def good():
    return GOOD.encode()
