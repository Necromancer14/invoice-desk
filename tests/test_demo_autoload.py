"""Demo mode loads the welcome sample set on the first visit when the database is empty; nothing else does."""
from fastapi.testclient import TestClient

from invoice_desk.api import create_app
from invoice_desk.auth import Auth
from invoice_desk.desk import Desk
from conftest import GOOD, TODAY


def _client(demo: bool, desk: Desk, autoload: bool = True) -> TestClient:
    auth = Auth(secret="s", demo=demo, users="boss:pw:admin")
    return TestClient(create_app(desk, auth, rate_limit=1000, demo_autoload=autoload))


def _runs(c: TestClient, token: str) -> int:
    return c.get("/api/runs?source=upload", headers={"Authorization": "Bearer " + token}).json()["total"]


def test_first_demo_visit_loads_the_welcome_set_once():
    c = _client(True, Desk(":memory:", today=TODAY, sync=True, seed_vendors=True))
    tok = c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]
    first = _runs(c, tok)
    assert first >= 20
    assert c.get("/api/stats", headers={"Authorization": "Bearer " + tok}).json()["total"] == first
    again = c.post("/api/auth/demo", json={"role": "admin"}).json()["token"]
    assert _runs(c, again) == first                                   # a second visit does not load it again
    admin = {"Authorization": "Bearer " + again}
    assert c.post("/api/admin/reset", json={}, headers=admin).status_code == 200
    c.post("/api/auth/demo", json={"role": "viewer"})
    assert _runs(c, again) == 0                                       # Reset demo data still empties it, and stays empty


def test_load_sample_invoices_still_works_after_the_automatic_load():
    c = _client(True, Desk(":memory:", today=TODAY, sync=True, seed_vendors=True))
    tok = c.post("/api/auth/demo", json={"role": "reviewer"}).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    before = _runs(c, tok)
    assert c.post("/api/samples/demo", json={"history": False}, headers=h).status_code == 200
    assert _runs(c, tok) > before


def test_nothing_is_loaded_when_demo_mode_is_off():
    c = _client(False, Desk(":memory:", today=TODAY, sync=True))
    tok = c.post("/api/auth/login", json={"name": "boss", "password": "pw"}).json()["token"]
    assert c.post("/api/auth/demo", json={"role": "viewer"}).status_code == 403
    assert _runs(c, tok) == 0


def test_existing_data_is_left_alone():
    d = Desk(":memory:", today=TODAY, sync=True)
    d.submit("a.txt", GOOD.encode(), "text/plain", "r")
    c = _client(True, d)
    tok = c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]
    assert _runs(c, tok) == 1


def test_apps_made_without_the_option_do_not_load_anything():
    c = _client(True, Desk(":memory:", today=TODAY, sync=True), autoload=False)
    tok = c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]
    assert _runs(c, tok) == 0
