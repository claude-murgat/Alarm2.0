"""Tier 2 integration : INV-202 — cadence de lecture du contact sec reglee depuis le web (1 a 5 s).

Le reglage (`SystemConfig dry_contact_poll_seconds`) est ecrit par `POST /api/config/system` (admin) et
transmis aux passerelles dans la reponse de `POST /internal/alarms/report-state`.
"""
import pytest

pytestmark = pytest.mark.integration

GW_KEY = "test-gateway-key-INV-202"
GW = {"X-Gateway-Key": GW_KEY}
KEY = "dry_contact_poll_seconds"


GATEWAY_ID = "test-inv202"


def _clean():
    """Ni la cle ni la passerelle de test ne restent pour les autres tests (session SQLite partagee)."""
    from backend.app.database import SessionLocal
    from backend.app.models import GatewayState, SystemConfig
    db = SessionLocal()
    try:
        db.query(SystemConfig).filter(SystemConfig.key == KEY).delete()
        db.query(GatewayState).filter(GatewayState.gateway_id == GATEWAY_ID).delete()
        db.commit()
    finally:
        db.close()


@pytest.fixture
def gw(client, monkeypatch):
    monkeypatch.setenv("GATEWAY_KEY", GW_KEY)
    _clean()
    yield client
    _clean()


def _login(client, name, password):
    r = client.post("/api/auth/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _poll_given_to_gateways(client):
    r = client.post("/internal/alarms/report-state", headers=GW,
                    json={"gateway_id": GATEWAY_ID, "state": "closed"})
    assert r.status_code == 200, r.text
    return r.json().get(KEY)


def _set(client, headers, value):
    return client.post("/api/config/system", headers=headers, json={"key": KEY, "value": value})


def test_gateways_get_5_s_when_not_set(gw):
    assert _poll_given_to_gateways(gw) == 5


@pytest.mark.parametrize("value,expected", [("1", 1), ("2.5", 2.5), ("5", 5)])
def test_admin_setting_is_given_to_gateways(gw, admin_headers, value, expected):
    r = _set(gw, admin_headers, value)
    assert r.status_code == 200, r.text
    assert _poll_given_to_gateways(gw) == expected
    assert gw.get("/api/config/system", headers=admin_headers).json()[KEY] == value  # lu par le web


@pytest.mark.parametrize("value", ["0", "0.5", "6", "abc", ""])
def test_out_of_range_or_not_a_number_is_refused_and_nothing_stored(gw, admin_headers, value):
    assert _set(gw, admin_headers, "2").status_code == 200
    r = _set(gw, admin_headers, value)
    assert r.status_code == 422, r.text
    assert gw.get("/api/config/system", headers=admin_headers).json()[KEY] == "2"
    assert _poll_given_to_gateways(gw) == 2


def test_non_admin_cannot_change_it(gw, admin_headers):
    assert _set(gw, _login(gw, "user1", "user123"), "1").status_code == 403
    assert KEY not in gw.get("/api/config/system", headers=admin_headers).json()
    assert _poll_given_to_gateways(gw) == 5


def test_unreadable_value_in_db_never_breaks_report_state(gw):
    """Valeur ecrite a la main en base (hors API) : le contact sec doit continuer de remonter."""
    from backend.app.database import SessionLocal
    from backend.app.models import SystemConfig
    db = SessionLocal()
    try:
        db.add(SystemConfig(key=KEY, value="vite"))
        db.commit()
    finally:
        db.close()
    assert _poll_given_to_gateways(gw) == 5
