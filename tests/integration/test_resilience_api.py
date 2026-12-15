"""
Tier 2 integration : INV-175 — GET /api/resilience (admin) : etat reel des noeuds et des
passerelles + scenarios de panne calcules ; GET /api/resilience/whatif pour un scenario libre.

Patroni et les /health des autres noeuds sont simules par `urlopen` (motif de
test_cluster_location_inv161.py) : 10.99.0.4 (node4) ne repond pas. Etat final du jour du demenagement
(disposition du 2026-12-15) : node1/node2 retires, 5 noeuds, voteurs node3 (OVH), node5 et node7 (alarm-2 et
alarm-4, Izeron) ; node4 et node6 (alarm-1 et alarm-3, Beaufort) non votants ; une passerelle par machine
sur site, deux par site, chacune avec modem et Arduino (INV-193).
"""
import io
import json
import urllib.error
import urllib.request
from datetime import timedelta

import pytest

pytestmark = pytest.mark.integration

MEMBERS = [{"name": f"node{i}", "role": "leader" if i == 3 else "replica",
            "state": "running" if i == 3 else "streaming", "host": f"10.99.0.{i}"} for i in range(3, 8)]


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
            if host == "10.99.0.4":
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
    """alarm-2 (passerelle d'Izeron) vue il y a 125 s via report-state ; alarm-4 et alarm-1 jamais vues."""
    from backend.app.clock import now as clock_now
    from backend.app.database import SessionLocal
    from backend.app.models import GatewayState
    db = SessionLocal()
    try:
        db.query(GatewayState).filter(GatewayState.gateway_id.in_(["alarm-1", "alarm-2", "alarm-3", "alarm-4"])).delete(
            synchronize_session=False)
        db.add(GatewayState(gateway_id="alarm-2", state="closed", site="izeron",
                            last_seen=clock_now() - timedelta(seconds=125)))
        db.commit()
        yield
        db.query(GatewayState).filter(GatewayState.gateway_id == "alarm-2").delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_live_nodes_and_gateways(client, admin_headers, fake_cluster, stale_gateway):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    nodes = {n["name"]: n for n in live["nodes"]}
    assert list(nodes) == [f"node{i}" for i in range(3, 8)]
    assert nodes["node3"] == {"name": "node3", "site": "ovh", "voter": True, "reachable": True,
                              "role": "leader", "state": "running", "version": "v-3",
                              "machine": "OVH", "retiring": False, "group": "OVH"}
    assert nodes["node4"] == {"name": "node4", "site": "beaufort", "voter": False, "reachable": False,
                              "role": "replica", "state": "streaming", "version": None,
                              "machine": "alarm-1", "retiring": False, "group": "Beaufort"}
    assert nodes["node5"] == {"name": "node5", "site": "izeron", "voter": True, "reachable": True,
                              "role": "replica", "state": "streaming", "version": "v-5",
                              "machine": "alarm-2", "retiring": False, "group": "Izeron"}
    assert (nodes["node6"]["machine"], nodes["node6"]["site"], nodes["node6"]["group"]) == ("alarm-3", "beaufort", "Beaufort")
    assert (nodes["node7"]["machine"], nodes["node7"]["site"]) == ("alarm-4", "izeron")
    assert [n for n in nodes if nodes[n]["retiring"]] == []  # plus de groupe « Legacy (Izeron) »
    assert [n for n in nodes if nodes[n]["voter"]] == ["node3", "node5", "node7"]
    assert live["leader"] == "node3"
    assert live["etcd_voters_up"] == 3
    # Une sonde /health par membre Patroni
    assert sorted(u for u in fake_cluster if u.endswith("/health")) == [
        f"http://10.99.0.{i}:8000/health" for i in range(3, 8)]
    gws = {g["gateway_id"]: g for g in live["gateways"]}
    assert list(gws) == ["alarm-1", "alarm-2", "alarm-3", "alarm-4"]
    assert gws["alarm-2"]["site"] == "izeron" and gws["alarm-2"]["host"] == "node5"
    assert gws["alarm-2"]["registered"] is True and 120 <= gws["alarm-2"]["last_seen_s"] <= 130
    assert (gws["alarm-3"]["host"], gws["alarm-3"]["site"]) == ("node6", "beaufort")
    assert gws["alarm-4"] == {"gateway_id": "alarm-4", "host": "node7", "site": "izeron",
                              "registered": False, "last_seen_s": None}
    assert gws["alarm-1"] == {"gateway_id": "alarm-1", "host": "node4", "site": "beaufort",
                              "registered": False, "last_seen_s": None}


def test_whatif_default_scenarios(client, admin_headers, fake_cluster):
    whatif = {w["scenario"]: w for w in client.get("/api/resilience", headers=admin_headers).json()["whatif"]}
    # plus de « Legacy debranche » ; deux passerelles par site : une cle par passerelle
    assert set(whatif) == {"izeron_one_node", "beaufort_one_node", "ovh_down", "izeron_both", "beaufort_both",
                           "gateway_alarm-1", "gateway_alarm-2", "gateway_alarm-3", "gateway_alarm-4"}
    both = whatif["izeron_both"]
    assert both["untestable"] is True and both["leader_possible"] is False
    assert both["why"] == "1/3 voteurs etcd joignables"  # node3 seul voteur restant
    # INV-175 « Prévenu » (2026-11-10) : sans leader, chaque noeud debout envoie INV-170
    assert both["alerted_by"] == ["email INV-170 « aucun leader » par node3 + node4 + node6 après 3 min"]
    one = whatif["izeron_one_node"]  # node5 et node7 portent chacun une passerelle : le premier
    assert one["label"] == "Un nœud à Izeron (node5)"
    assert one["leader_possible"] is True and one["alarms_created"] == {"izeron": True, "beaufort": True}
    assert one["alerted_by"] == ["email INV-172 « passerelle muette » alarm-2 par le leader après 10 min",
                                 "email INV-189 « nœud injoignable » node5 par le leader après 10 min"]
    assert both["label"] == "Izeron entier (node5 + node7)"
    gw2 = whatif["gateway_alarm-2"]  # alarm-4 prend le relais : alarmes et SMS d'Izeron gardes
    assert gw2["label"] == "Passerelle Izeron (alarm-2)" and gw2["alarms_created"] == {"izeron": True, "beaufort": True}
    assert gw2["alerted_by"] == ["email INV-172 « passerelle muette » alarm-2 par le leader après 10 min"]
    gw1 = whatif["gateway_alarm-1"]  # alarm-3 prend le relais a Beaufort
    assert gw1["label"] == "Passerelle Beaufort (alarm-1)" and gw1["alarms_created"] == {"izeron": True, "beaufort": True}
    assert gw1["alerted_by"] == ["email INV-172 « passerelle muette » alarm-1 par le leader après 10 min"]
    one_b = whatif["beaufort_one_node"]
    assert one_b["label"] == "Un nœud à Beaufort (node4)" and one_b["alarms_created"] == {"izeron": True, "beaufort": True}
    beaufort = whatif["beaufort_both"]
    assert beaufort["label"] == "Beaufort entier (node4 + node6)" and beaufort["untestable"] is False
    assert beaufort["why"] == "3/3 voteurs etcd joignables"
    assert beaufort["alarms_created"] == {"izeron": True, "beaufort": False}
    assert beaufort["alerted_by"] == [
        "email INV-172 « passerelle muette » alarm-1 + alarm-3 par le leader après 10 min",
        "email INV-185 « site sans modem » Beaufort par le leader après 10 min",
        "email INV-189 « nœud injoignable » node4 + node6 par le leader après 10 min",
        "email INV-144 « escalade sans appel » par le leader pendant une alarme"]
    ovh = whatif["ovh_down"]  # Izeron garde le leader (node5 + node7, meme site : pair LAN alarm-2 <-> alarm-4)
    assert ovh["untestable"] is False and ovh["leader_possible"] is True
    assert ovh["why"] == "2/3 voteurs etcd joignables"
    assert ovh["writable_from"] == {"izeron": True, "ovh": False, "beaufort": False}
    assert ovh["sms_calls"] == {"izeron": True, "beaufort": False}
    assert ovh["app_4g_reachable"] is False
    assert ovh["alerted_by"] == [
        "email INV-170 « aucun leader » par node4 + node6 après 3 min",
        "email INV-172 « passerelle muette » alarm-1 + alarm-3 par le leader après 10 min",
        "email INV-185 « site sans modem » Beaufort par le leader après 10 min",
        "email INV-189 « nœud injoignable » node3 + node4 + node6 par le leader après 10 min",
        "email INV-144 « escalade sans appel » par le leader pendant une alarme"]
    assert "Leader : oui" in ovh["sentence"]


def test_whatif_adhoc(client, admin_headers):
    r = client.get("/api/resilience/whatif?nodes=node4,node6,nodeX", headers=admin_headers)  # Beaufort entier
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["leader_possible"] is True
    assert o["writable_from"]["beaufort"] is False and o["alarms_created"]["beaufort"] is False
    assert o["alarms_created"]["izeron"] is True
    g = client.get("/api/resilience/whatif?gateways=alarm-2,alarm-4", headers=admin_headers).json()
    assert g["alarms_created"] == {"izeron": False, "beaufort": True}
    assert g["alerted_by"] == ["email INV-172 « passerelle muette » alarm-2 + alarm-4 par le leader après 10 min",
                               "email INV-185 « site sans modem » Izeron par le leader après 10 min",
                               "email INV-144 « escalade sans appel » par le leader pendant une alarme"]


def test_non_admin_forbidden(client, user1_headers, fake_cluster):
    assert client.get("/api/resilience", headers=user1_headers).status_code == 403
    assert client.get("/api/resilience/whatif?nodes=node1", headers=user1_headers).status_code == 403


def test_patroni_unreachable_503(client, admin_headers, patroni_down):
    r = client.get("/api/resilience", headers=admin_headers)
    assert r.status_code == 503
    assert "Patroni" in r.text


def test_gateway_host_is_configurable(client, admin_headers, fake_cluster):
    """La passerelle d'Izeron peut etre sur alarm-4 (node7) : `gateway_hosts` la deplace sans redeploiement."""
    from backend.app.database import SessionLocal
    from backend.app.models import SystemConfig
    db = SessionLocal()
    try:
        db.add(SystemConfig(key="gateway_hosts", value="alarm-4:node7,alarm-1:node4"))
        db.commit()
        live = client.get("/api/resilience", headers=admin_headers).json()["live"]
        assert {g["gateway_id"]: g["host"] for g in live["gateways"]} == {"alarm-4": "node7", "alarm-1": "node4"}
    finally:
        db.query(SystemConfig).filter(SystemConfig.key == "gateway_hosts").delete()
        db.commit()
        db.close()
