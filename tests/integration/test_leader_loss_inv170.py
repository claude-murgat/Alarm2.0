"""Tier 2 integration : INV-170 / INV-171 — plus aucun leader vivant, vu d'un replica.

Patroni simule (/cluster) et backends pairs simules (replica_proxy._PEER_URLS : node2, node3) ;
`is_leader` efface : ce noeud (node5 = alarm-2, Izeron ; node1 avant le demenagement) est un replica. Le cas par defaut est celui reproduit le
2026-10-30 : quorum etcd perdu, /cluster liste encore node2 `leader` mais aucun pair ne dit `primary`.
Le controle de la boucle de fond est neutralise pendant chaque test : seuls les ticks du test
(`patroni["tick"]`, date en 2030) touchent l'etat, aucune course avec un tick reel.
"""
import asyncio
import io
import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

_ALERT_EMAIL = "direction.technique@charlesmurgat.test"
_DEFAULT_EMAIL = "direction_technique@charlesmurgat.com"
_LEADER = "http://10.99.0.2:8000"  # backend de node2, leader liste
_EXPLANATION = ("le leader listé par Patroni (10.99.0.2) ne répond pas comme primaire : son backend est arrêté "
                "ou en erreur, ou il a été rétrogradé (clé leader périmée si le quorum etcd est perdu)")
T0 = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def _members(leader):
    roles = ("replica", "leader" if leader else "replica", "replica")
    return [{"name": f"node{i}", "role": r, "state": "running" if r == "leader" else "streaming",
             "host": f"10.99.0.{i}", "port": 5432, "timeline": 256}
            for i, r in enumerate(roles, 1)]


def _set_alert_email(value):
    from backend.app.database import SessionLocal
    from backend.app.models import SystemConfig
    db = SessionLocal()
    try:
        row = db.query(SystemConfig).filter(SystemConfig.key == "alert_email").first()
        if value is None:
            if row:
                db.delete(row)
        elif row:
            row.value = value
        else:
            db.add(SystemConfig(key="alert_email", value=value))
        db.commit()
    finally:
        db.close()


@pytest.fixture
def patroni(monkeypatch, client):
    """`down` : Patroni local injoignable ; `peers` : role annonce par le /health de chaque backend
    (None = injoignable). `tick` : le vrai controle, que la boucle de fond n'appelle plus."""
    from backend.app import escalation, quorum_monitor, replica_proxy
    from backend.app.clock import now as clock_now
    from backend.app.leader_election import is_leader
    from backend.app.logic.leader_loss import LeaderLossState
    fake = {"cluster": {"members": _members(leader=True)}, "down": False,
            "peers": {_LEADER: "secondary", "http://10.99.0.3:8000": "secondary"},
            "tick": quorum_monitor._run_leader_loss_check}
    monkeypatch.setattr(replica_proxy, "_PEER_URLS", list(fake["peers"]))
    monkeypatch.setattr(quorum_monitor, "_run_leader_loss_check", lambda now: None)
    monkeypatch.setattr(quorum_monitor, "_leader_loss", LeaderLossState())
    monkeypatch.setattr(quorum_monitor, "cluster_has_leader", True)
    monkeypatch.setattr(escalation, "last_tick_at", clock_now())  # /health : boucle vue vivante
    monkeypatch.setenv("NODE_NAME", "node5")
    _set_alert_email(_ALERT_EMAIL)
    real = urllib.request.urlopen

    def urlopen(req, *a, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/cluster"):
            if fake["down"]:
                raise urllib.error.URLError("connection refused")
            return io.BytesIO(json.dumps(fake["cluster"]).encode())
        if url.endswith("/health") and url[:-len("/health")] in fake["peers"]:
            role = fake["peers"][url[:-len("/health")]]
            if role is None:
                raise urllib.error.URLError("timed out")
            return io.BytesIO(json.dumps({"status": "ok", "role": role}).encode())
        return real(req, *a, **kw)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    was_leader = is_leader.is_set()
    is_leader.clear()
    yield fake
    is_leader.set() if was_leader else is_leader.clear()


def _ticks(patroni, *minutes):
    for m in minutes:
        patroni["tick"](T0 + timedelta(minutes=m))


def _audits():
    from backend.app.database import SessionLocal
    from backend.app.models import AuditEvent
    db = SessionLocal()
    try:
        rows = db.query(AuditEvent).filter(AuditEvent.event_type == "cluster_leader_lost").all()
        return [json.loads(r.details) for r in rows]
    finally:
        db.close()


def test_stale_leader_in_patroni_emails_once_from_this_node(patroni):
    """Cas reproduit : /cluster liste node2 leader, aucun backend pair n'est plus primary."""
    before = len(_audits())
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0, 1, 2)
        assert mail.call_count == 0, "email avant 3 min sans leader"
        _ticks(patroni, 4, 5, 60, 24 * 60)
    assert mail.call_count == 1, "un email par episode, depuis ce noeud"
    assert mail.call_args.kwargs["to"] == _ALERT_EMAIL
    assert mail.call_args.kwargs["subject"] == \
        "[Alarme Murgat] Aucun leader vu de node5 (izeron) — leader listé mais hors service"
    body = mail.call_args.kwargs["body"]
    assert "Vu de node5" in body and _EXPLANATION in body and "écriture" in body and "passerelles" in body
    audits = _audits()[before:]
    assert len(audits) == 1 and audits[0]["node"] == "node5" and audits[0]["cause"] == "leader_hors_service"


@pytest.mark.parametrize("setup, cause, label", [
    ({"down": True}, "patroni_injoignable", "Patroni injoignable depuis ce nœud"),
    ({"cluster": {"members": _members(leader=False)}}, "aucun_leader", "Patroni ne liste aucun leader"),
    ({"peers": {_LEADER: None, "http://10.99.0.3:8000": "secondary"}}, "leader_hors_service",
     "leader listé mais hors service"),
])
def test_each_cause_is_named(patroni, client, setup, cause, label):
    patroni.update(setup)
    before = len(_audits())
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0, 4)
    assert mail.call_count == 1
    assert mail.call_args.kwargs["subject"] == f"[Alarme Murgat] Aucun leader vu de node5 (izeron) — {label}"
    assert [a["cause"] for a in _audits()[before:]] == [cause]
    assert client.get("/health").json()["cluster_writable"] is False
    assert client.get("/api/cluster").json()["cluster_writable"] is False  # 503 compris (Patroni injoignable)


@pytest.mark.parametrize("errors, full", [(["memberID:1 alarm:NOSPACE "], True), (None, False)])
def test_email_says_etcd_is_full_when_a_voter_has_the_nospace_alarm(patroni, monkeypatch, errors, full):
    """INV-196 : sous NOSPACE Patroni perd son leader, le controle leader-only ne tourne plus ; cet email le dit."""
    monkeypatch.setenv("ETCD_HOSTS", "10.99.0.5:2379,10.99.0.1:2379")  # voteurs node5, node3 (jour J)
    inner = urllib.request.urlopen

    def urlopen(req, *a, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url == "http://10.99.0.5:2379/v3/maintenance/status":
            status = {"dbSize": "2147483648", "dbSizeInUse": "2147483648"}
            return io.BytesIO(json.dumps({**status, "errors": errors} if errors else status).encode())
        if url == "http://10.99.0.1:2379/v3/maintenance/status":
            raise urllib.error.URLError("timed out")
        return inner(req, *a, **kw)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0, 4)
    assert mail.call_count == 1
    assert mail.call_args.kwargs["subject"] == \
        "[Alarme Murgat] Aucun leader vu de node5 (izeron) — leader listé mais hors service"
    body = mail.call_args.kwargs["body"]
    assert ("etcd est plein (alarme NOSPACE sur 10.99.0.5:2379)" in body) is full
    assert ("docs/CD_DESIGN.md §9sexies" in body) is full


def test_single_host_dev_cluster_sees_a_leader_on_another_port(patroni, client, monkeypatch):
    """Cluster dev 3 noeuds sur un seul hote : tous les membres ont l'hote host.docker.internal, dont le
    port 8000 est ce replica (node1) ; le leader est derriere le port 8002. Ce n'est pas une perte de leader."""
    from backend.app import replica_proxy
    host = "http://host.docker.internal"
    patroni["peers"] = {f"{host}:8000": "secondary", f"{host}:8001": "secondary", f"{host}:8002": "primary"}
    monkeypatch.setattr(replica_proxy, "_PEER_URLS", [f"{host}:8001", f"{host}:8002"])  # .env.node1
    for m in patroni["cluster"]["members"]:
        m["host"] = "host.docker.internal"
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0, 4, 60)
    assert mail.call_count == 0
    assert client.get("/health").json()["cluster_writable"] is True


def test_health_stays_200_and_says_read_only_until_a_live_leader_is_back(patroni, client):
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0)
        h = client.get("/health")
        assert h.status_code == 200, "un 503 ferait reculer le canary et peer-health a tort"
        assert h.json()["cluster_writable"] is False
        assert client.get("/api/cluster").json()["cluster_writable"] is False

        patroni["peers"][_LEADER] = "primary"
        _ticks(patroni, 1)
        assert client.get("/health").json()["cluster_writable"] is True
        assert client.get("/api/cluster").json()["cluster_writable"] is True
        _ticks(patroni, 2, 10, 60)  # leader vivant : l'episode est oublie
    assert mail.call_count == 0


def test_primary_with_silent_patroni_never_emails(patroni, client):
    """Ce noeud est primary : il y a un leader, meme si son Patroni local ne repond plus."""
    from backend.app.leader_election import is_leader
    patroni["down"] = True
    is_leader.set()
    with patch("backend.app.quorum_monitor.send_alert_email") as mail:
        _ticks(patroni, 0, 4, 60)
    assert mail.call_count == 0
    assert client.get("/health").json()["cluster_writable"] is True


def test_default_recipient_without_alert_email(patroni):
    _set_alert_email(None)
    try:
        with patch("backend.app.quorum_monitor.send_alert_email") as mail:
            _ticks(patroni, 0, 4)
        assert mail.call_count == 1
        assert mail.call_args.kwargs["to"] == _DEFAULT_EMAIL
    finally:
        _set_alert_email(_ALERT_EMAIL)


def test_loop_runs_the_check_on_a_replica(patroni, monkeypatch):
    """Cablage : le controle tourne avant le gate leader de quorum_monitor_loop, donc sur un replica,
    a l'heure reelle : `advance-clock` (horloge injectable avancee d'un jour) ne doit rien declencher."""
    from backend.app import clock, quorum_monitor
    called, seen = threading.Event(), []
    monkeypatch.setattr(clock, "_offset", clock._offset + timedelta(days=1))
    monkeypatch.setattr(quorum_monitor, "_QUORUM_TICK_SECONDS", 0)
    monkeypatch.setattr(quorum_monitor, "_run_leader_loss_check", lambda now: (seen.append(now), called.set()))

    async def first_tick_ran():
        task = asyncio.create_task(quorum_monitor.quorum_monitor_loop())
        try:
            for _ in range(200):
                if called.is_set():
                    return True
                await asyncio.sleep(0.01)
            return False
        finally:
            task.cancel()
    assert asyncio.run(first_tick_ran()), "le controle INV-170 n'a pas tourne sur un replica"
    assert seen[0].tzinfo is not None and abs(seen[0] - datetime.now(timezone.utc)) < timedelta(seconds=5), \
        f"horloge reelle attendue, pas clock_now() : {seen[0]}"
