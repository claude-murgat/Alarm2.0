"""
Tier 2 integration : INV-175 — GET /api/resilience (admin) : etat reel des 5 noeuds et des
passerelles + scenarios de panne calcules ; GET /api/resilience/whatif pour un scenario libre.

Patroni et les /health des autres noeuds sont simules par `urlopen` (motif de
test_cluster_location_inv161.py) : 10.99.0.2 (node2, alarm-1) ne repond pas. Renumerotation du 2026-12-18
(INV-204) : node1 = OVH (leader ici), node2/node3 = alarm-1/2 (Beaufort), node4/node5 = alarm-3/4 (Izeron).
Etat final du jour du demenagement (INV-090) : votants node1, node4, node5 ; onsite-1/2 (node6/node7) retires ;
une passerelle par machine sur site (alarm-1 a alarm-4).
"""
import io
import json
import urllib.error
import urllib.request
from datetime import timedelta

import pytest

pytestmark = pytest.mark.integration

MEMBERS = [{"name": f"node{i}", "role": "leader" if i == 1 else "replica",
            "state": "running" if i == 1 else "streaming", "host": f"10.99.0.{i}"} for i in range(1, 6)]


@pytest.fixture
def fake_cluster(monkeypatch):
    real = urllib.request.urlopen
    seen = []

    def fake(req, *a, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen.append(url)
        if url.endswith("/cluster"):
            return io.BytesIO(json.dumps({"members": MEMBERS}).encode())
        if url.endswith(":8000/health"):
            host = url.split("//")[1].split(":")[0]
            if host == "10.99.0.2":
                raise urllib.error.URLError("connection refused")
            return io.BytesIO(json.dumps({"status": "ok", "version": f"v-{host[-1]}"}).encode())
        return real(req, *a, **kw)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return seen


@pytest.fixture
def patroni_down(monkeypatch):
    def fake(req, *a, **kw):
        raise urllib.error.URLError("patroni down")
    monkeypatch.setattr(urllib.request, "urlopen", fake)


@pytest.fixture
def user1_headers(client):
    r = client.post("/api/auth/login", json={"name": "user1", "password": "user123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def stale_gateway():
    """alarm-3 vue il y a 125 s via report-state ; alarm-1 jamais vue."""
    from backend.app.clock import now as clock_now
    from backend.app.database import SessionLocal
    from backend.app.models import GatewayState
    db = SessionLocal()
    try:
        db.query(GatewayState).filter(GatewayState.gateway_id.in_(["alarm-3", "alarm-1"])).delete(
            synchronize_session=False)
        db.add(GatewayState(gateway_id="alarm-3", state="closed", site="izeron",
                            last_seen=clock_now() - timedelta(seconds=125)))
        db.commit()
        yield
        db.query(GatewayState).filter(GatewayState.gateway_id == "alarm-3").delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_live_nodes_and_gateways(client, admin_headers, fake_cluster, stale_gateway):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    nodes = {n["name"]: n for n in live["nodes"]}
    assert list(nodes) == [f"node{i}" for i in range(1, 6)]
    assert nodes["node1"] == {"name": "node1", "site": "ovh", "voter": True, "reachable": True,
                              "role": "leader", "state": "running", "version": "v-1",
                              "machine": "OVH", "retiring": False, "group": "OVH"}
    assert nodes["node2"] == {"name": "node2", "site": "beaufort", "voter": False, "reachable": False,
                              "role": "replica", "state": "streaming", "version": None,
                              "machine": "alarm-1", "retiring": False, "group": "Beaufort"}
    assert nodes["node4"] == {"name": "node4", "site": "izeron", "voter": True, "reachable": True,
                              "role": "replica", "state": "streaming", "version": "v-4",
                              "machine": "alarm-3", "retiring": False, "group": "Izeron"}
    assert (nodes["node5"]["machine"], nodes["node5"]["site"]) == ("alarm-4", "izeron")
    assert [n for n in nodes if nodes[n]["retiring"]] == []
    assert [n for n in nodes if nodes[n]["voter"]] == ["node1", "node4", "node5"]
    assert live["leader"] == "node1"
    assert live["etcd_voters_up"] == 3
    # Une sonde /health par membre Patroni
    assert sorted(u for u in fake_cluster if u.endswith("/health")) == [
        f"http://10.99.0.{i}:8000/health" for i in range(1, 6)]
    gws = {g["gateway_id"]: g for g in live["gateways"]}
    assert list(gws) == ["alarm-1", "alarm-2", "alarm-3", "alarm-4"]
    assert [(g["host"], g["site"]) for g in gws.values()] == [
        ("node2", "beaufort"), ("node3", "beaufort"), ("node4", "izeron"), ("node5", "izeron")]
    assert gws["alarm-3"]["registered"] is True and 120 <= gws["alarm-3"]["last_seen_s"] <= 130
    assert gws["alarm-1"] == {"gateway_id": "alarm-1", "host": "node2", "site": "beaufort",
                              "registered": False, "last_seen_s": None}


def inv(n, what, items, after="après 10 min"):
    return f"email INV-{n} « {what} » {items} par le leader {after}"


INV144 = "email INV-144 « escalade sans appel » par le leader pendant une alarme"


def test_whatif_default_scenarios(client, admin_headers, fake_cluster):
    whatif = {w["scenario"]: w for w in client.get("/api/resilience", headers=admin_headers).json()["whatif"]}
    # Plus de « Legacy debranche » ; deux passerelles par site -> une cle par passerelle (INV-193).
    assert list(whatif) == ["beaufort_one_node", "izeron_one_node", "ovh_down", "beaufort_both", "izeron_both",
                            "gateway_alarm-1", "gateway_alarm-2", "gateway_alarm-3", "gateway_alarm-4"]
    both = whatif["izeron_both"]
    assert both["label"] == "Izeron entier (node4 + node5)"
    assert both["untestable"] is True and both["leader_possible"] is False
    assert both["why"] == "1/3 voteurs etcd joignables"  # node1 seul voteur restant
    # INV-175 « Prévenu » (2026-11-10) : sans leader, chaque noeud debout envoie INV-170
    assert both["alerted_by"] == ["email INV-170 « aucun leader » par node1 + node2 + node3 après 3 min"]
    # Toutes les machines sur site portent une passerelle : « un noeud » = le premier du site ; l'autre
    # passerelle du site garde alarmes et SMS.
    one = whatif["izeron_one_node"]
    assert one["label"] == "Un nœud à Izeron (node4)" and one["leader_possible"] is True
    assert one["alarms_created"] == {"beaufort": True, "izeron": True}
    assert one["alerted_by"] == [inv(172, "passerelle muette", "alarm-3"), inv(189, "nœud injoignable", "node4")]
    assert whatif["beaufort_one_node"]["label"] == "Un nœud à Beaufort (node2)"
    assert whatif["beaufort_one_node"]["alerted_by"] == [inv(172, "passerelle muette", "alarm-1"),
                                                         inv(189, "nœud injoignable", "node2")]
    beaufort = whatif["beaufort_both"]
    assert beaufort["label"] == "Beaufort entier (node2 + node3)" and beaufort["untestable"] is False
    assert beaufort["alarms_created"] == {"izeron": True, "beaufort": False}
    assert beaufort["alerted_by"] == [inv(172, "passerelle muette", "alarm-1 + alarm-2"),
                                      inv(185, "site sans modem", "Beaufort"),
                                      inv(189, "nœud injoignable", "node2 + node3"), INV144]
    ovh = whatif["ovh_down"]
    assert ovh["untestable"] is False and ovh["leader_possible"] is True
    assert ovh["why"] == "2/3 voteurs etcd joignables"  # node4 + node5, pair LAN d'Izeron (INV-090)
    assert ovh["writable_from"] == {"izeron": True, "ovh": False, "beaufort": False}
    assert ovh["sms_calls"] == {"izeron": True, "beaufort": False}
    assert ovh["app_4g_reachable"] is False and ovh["app_izeron_lan"] is True
    assert "Leader : oui" in ovh["sentence"]
    assert ovh["alerted_by"] == ["email INV-170 « aucun leader » par node2 + node3 après 3 min",
                                 inv(172, "passerelle muette", "alarm-1 + alarm-2"),
                                 inv(185, "site sans modem", "Beaufort"),
                                 inv(189, "nœud injoignable", "node1 + node2 + node3"), INV144]
    for gw, site in (("alarm-1", "Beaufort"), ("alarm-2", "Beaufort"), ("alarm-3", "Izeron"), ("alarm-4", "Izeron")):
        g = whatif[f"gateway_{gw}"]
        assert g["label"] == f"Passerelle {site} ({gw})"
        assert g["alarms_created"] == {"beaufort": True, "izeron": True}  # l'autre passerelle du site
        assert g["alerted_by"] == [inv(172, "passerelle muette", gw)]


def test_whatif_adhoc(client, admin_headers):
    r = client.get("/api/resilience/whatif?nodes=node2,node3,nodeX", headers=admin_headers)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["leader_possible"] is True
    assert o["writable_from"]["beaufort"] is False and o["alarms_created"]["beaufort"] is False
    assert o["alarms_created"]["izeron"] is True
    g = client.get("/api/resilience/whatif?gateways=alarm-3,alarm-4", headers=admin_headers).json()
    assert g["alarms_created"] == {"izeron": False, "beaufort": True}
    assert g["alerted_by"] == [inv(172, "passerelle muette", "alarm-3 + alarm-4"),
                               inv(185, "site sans modem", "Izeron"), INV144]


def test_non_admin_forbidden(client, user1_headers, fake_cluster):
    assert client.get("/api/resilience", headers=user1_headers).status_code == 403
    assert client.get("/api/resilience/whatif?nodes=node6", headers=user1_headers).status_code == 403


def test_patroni_unreachable_503(client, admin_headers, patroni_down):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 503
    assert "Patroni" in r.text


def test_no_legacy_scenario_after_move_day(client, admin_headers, fake_cluster):
    """INV-175 : « Legacy debranche » n'existait que tant que retiring_nodes n'etait pas vide ; le jour du
    demenagement (INV-090), onsite-1/2 sont retires et le scenario disparait."""
    whatif = {w["scenario"]: w for w in client.get("/api/resilience", headers=admin_headers).json()["whatif"]}
    assert "legacy_unplugged" not in whatif
