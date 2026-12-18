"""
Tier 2 integration : INV-175 — GET /api/resilience (admin) : etat reel des 7 noeuds et des
passerelles + scenarios de panne calcules ; GET /api/resilience/whatif pour un scenario libre.

Patroni et les /health des autres noeuds sont simules par `urlopen` (motif de
test_cluster_location_inv161.py) : 10.99.0.2 (node2, alarm-1) ne repond pas. 7 noeuds depuis le 2026-11-05 :
alarm-3/alarm-4 etiquetes Izeron, non votants. Renumerotation du 2026-12-18 (INV-204) : node1 = OVH (leader ici),
node2/node3 = alarm-1/2, node4/node5 = alarm-3/4, node6/node7 = onsite-1/2 (voteurs avec node1).
"""
import io
import json
import urllib.error
import urllib.request
from datetime import timedelta

import pytest

pytestmark = pytest.mark.integration

MEMBERS = [{"name": f"node{i}", "role": "leader" if i == 1 else "replica",
            "state": "running" if i == 1 else "streaming", "host": f"10.99.0.{i}"} for i in range(1, 8)]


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
    """onsite-2 vue il y a 125 s via report-state ; alarm-1 jamais vue."""
    from backend.app.clock import now as clock_now
    from backend.app.database import SessionLocal
    from backend.app.models import GatewayState
    db = SessionLocal()
    try:
        db.query(GatewayState).filter(GatewayState.gateway_id.in_(["onsite-2", "alarm-1"])).delete(
            synchronize_session=False)
        db.add(GatewayState(gateway_id="onsite-2", state="closed", site="izeron",
                            last_seen=clock_now() - timedelta(seconds=125)))
        db.commit()
        yield
        db.query(GatewayState).filter(GatewayState.gateway_id == "onsite-2").delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_live_nodes_and_gateways(client, admin_headers, fake_cluster, stale_gateway):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    nodes = {n["name"]: n for n in live["nodes"]}
    assert list(nodes) == [f"node{i}" for i in range(1, 8)]
    assert nodes["node1"] == {"name": "node1", "site": "ovh", "voter": True, "reachable": True,
                              "role": "leader", "state": "running", "version": "v-1",
                              "machine": "OVH", "retiring": False, "group": "OVH"}
    assert nodes["node2"] == {"name": "node2", "site": "beaufort", "voter": False, "reachable": False,
                              "role": "replica", "state": "streaming", "version": None,
                              "machine": "alarm-1", "retiring": False, "group": "Beaufort"}
    assert nodes["node4"] == {"name": "node4", "site": "izeron", "voter": False, "reachable": True,
                              "role": "replica", "state": "streaming", "version": "v-4",
                              "machine": "alarm-3", "retiring": False, "group": "Izeron"}
    assert (nodes["node5"]["machine"], nodes["node5"]["site"]) == ("alarm-4", "izeron")
    assert [n for n in nodes if nodes[n]["retiring"]] == ["node6", "node7"]
    assert (nodes["node6"]["machine"], nodes["node6"]["group"]) == ("onsite-1", "Legacy (Izeron)")
    assert [n for n in nodes if nodes[n]["voter"]] == ["node1", "node6", "node7"]
    assert nodes["node6"]["voter"] and nodes["node6"]["reachable"] and nodes["node6"]["version"] == "v-6"
    assert live["leader"] == "node1"
    assert live["etcd_voters_up"] == 3
    # Une sonde /health par membre Patroni
    assert sorted(u for u in fake_cluster if u.endswith("/health")) == [
        f"http://10.99.0.{i}:8000/health" for i in range(1, 8)]
    gws = {g["gateway_id"]: g for g in live["gateways"]}
    assert set(gws) == {"onsite-2", "alarm-1"}
    assert gws["onsite-2"]["site"] == "izeron" and gws["onsite-2"]["host"] == "node7"
    assert gws["onsite-2"]["registered"] is True and 120 <= gws["onsite-2"]["last_seen_s"] <= 130
    assert gws["alarm-1"] == {"gateway_id": "alarm-1", "host": "node2", "site": "beaufort",
                              "registered": False, "last_seen_s": None}


def test_whatif_default_scenarios(client, admin_headers, fake_cluster):
    whatif = {w["scenario"]: w for w in client.get("/api/resilience", headers=admin_headers).json()["whatif"]}
    assert {"izeron_one_node", "ovh_down", "izeron_both", "beaufort_both", "legacy_unplugged",
            "gateway_izeron"} <= set(whatif)
    both = whatif["izeron_both"]
    assert both["untestable"] is True and both["leader_possible"] is False
    assert both["why"] == "1/3 voteurs etcd joignables"  # node1 seul voteur restant
    # INV-175 « Prévenu » (2026-11-10) : sans leader, chaque noeud debout envoie INV-170
    assert both["alerted_by"] == ["email INV-170 « aucun leader » par node1 + node2 + node3 après 3 min"]
    assert whatif["izeron_one_node"]["alerted_by"] == [
        "email INV-189 « nœud injoignable » node4 par le leader après 10 min"]
    # Renumerotation du 2026-12-18 : ordre de node_locations (node4 a node7 pour Izeron) ; « un noeud a Izeron »
    # = le premier sans passerelle, node4 (alarm-3) au lieu d'onsite-1.
    assert both["label"] == "Izeron entier (node4 + node5 + node6 + node7)"
    assert whatif["izeron_one_node"]["label"] == "Un nœud à Izeron (node4)"
    beaufort = whatif["beaufort_both"]  # inchange avec 7 noeuds
    assert beaufort["label"] == "Beaufort entier (node2 + node3)" and beaufort["untestable"] is False
    assert beaufort["alarms_created"] == {"izeron": True, "beaufort": False}
    assert beaufort["alerted_by"] == [
        "email INV-172 « passerelle muette » alarm-1 par le leader après 10 min",
        "email INV-185 « site sans modem » Beaufort par le leader après 10 min",
        "email INV-189 « nœud injoignable » node2 + node3 par le leader après 10 min",
        "email INV-144 « escalade sans appel » par le leader pendant une alarme"]
    ovh = whatif["ovh_down"]
    assert ovh["untestable"] is False and ovh["leader_possible"] is True
    assert ovh["why"] == "2/3 voteurs etcd joignables"
    assert ovh["writable_from"] == {"izeron": True, "ovh": False, "beaufort": False}
    assert ovh["sms_calls"] == {"izeron": True, "beaufort": False}
    assert ovh["app_4g_reachable"] is False
    assert "Leader : oui" in ovh["sentence"]


def test_whatif_adhoc(client, admin_headers):
    r = client.get("/api/resilience/whatif?nodes=node2,node3,nodeX", headers=admin_headers)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["leader_possible"] is True
    assert o["writable_from"]["beaufort"] is False and o["alarms_created"]["beaufort"] is False
    assert o["alarms_created"]["izeron"] is True
    g = client.get("/api/resilience/whatif?gateways=onsite-2", headers=admin_headers).json()
    assert g["alarms_created"] == {"izeron": False, "beaufort": True}
    assert g["alerted_by"] == ["email INV-172 « passerelle muette » onsite-2 par le leader après 10 min",
                               "email INV-185 « site sans modem » Izeron par le leader après 10 min",
                               "email INV-144 « escalade sans appel » par le leader pendant une alarme"]


def test_non_admin_forbidden(client, user1_headers, fake_cluster):
    assert client.get("/api/resilience", headers=user1_headers).status_code == 403
    assert client.get("/api/resilience/whatif?nodes=node6", headers=user1_headers).status_code == 403


def test_patroni_unreachable_503(client, admin_headers, patroni_down):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 503
    assert "Patroni" in r.text


def test_legacy_unplugged_today_has_no_leader(client, admin_headers, fake_cluster):
    """INV-175 (2026-11-05) : onsite-1/2 (retiring_nodes) debranches avec les 3 voteurs d'aujourd'hui ->
    node1 seul voteur, aucun leader, non testable : ce que corrige le jour du demenagement."""
    whatif = {w["scenario"]: w for w in client.get("/api/resilience", headers=admin_headers).json()["whatif"]}
    legacy = whatif["legacy_unplugged"]
    assert legacy["label"] == "Legacy débranché (node6 + node7) : ce que corrige le jour du déménagement"
    assert legacy["untestable"] is True and legacy["leader_possible"] is False
    assert legacy["why"] == "1/3 voteurs etcd joignables"
