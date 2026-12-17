"""Unit tests (tier 1) — backend/app/logic/chaos.py (INV-176, INV-177).

Garde-fous de la panne controlee, dans l'ordre du catalogue : minutes 1..10 ; cible connue ;
jamais >= 2 voteurs etcd (Izeron entier) ; netcut sur node1 ; aucune alarme en cours ; un seul
test a la fois ; 5 membres Patroni sains (leader running, replicas streaming). Voteurs = `etcd_voters`
(topologie, INV-175), passes en argument. Expiration `is_stale` (INV-176).
Renumerotation du 2026-12-18 (INV-204) : OVH = node1, Beaufort = node2/node3, Izeron (onsite) = node6/node7.
"""
from datetime import datetime, timedelta

import pytest

from backend.app.logic.chaos import check_request, expand_target, is_stale

pytestmark = pytest.mark.unit

LOCATIONS = {"node6": "izeron", "node7": "izeron", "node1": "ovh", "node2": "beaufort", "node3": "beaufort"}


def _m(name, role="replica", state="streaming"):
    return {"name": name, "role": role, "state": state, "host": f"10.99.0.{name[-1]}"}


def _cluster(*members):
    return {"members": list(members)}


HEALTHY = _cluster(_m("node6"), _m("node7"), _m("node1", "leader", "running"), _m("node2"), _m("node3"))
IZERON = "node6, node7 : quorum etcd perdu — refusé"
VOTERS = ("node6", "node7", "node1")  # defaut d'etcd_voters


def check(nodes=("node2",), mode="stop", minutes=2, cluster=HEALTHY, locations=LOCATIONS, voters=VOTERS,
          active_alarms=0, pending=0):
    return check_request(list(nodes), mode, minutes, cluster, locations, voters, active_alarms, pending)


def test_voters_come_from_the_topology_not_a_constant():
    loc8 = {**LOCATIONS, "node8": "ovh2"}  # node8 : 2e noeud cloud hypothetique
    six_ = _cluster(*HEALTHY["members"], _m("node8"))
    four_voters = ("node6", "node7", "node1", "node8")  # INV-175 : 4 voteurs, majorite 3
    assert check(nodes=("node7", "node8"), locations=loc8, cluster=six_, voters=four_voters) == \
        "node7, node8 : quorum etcd perdu — refusé"
    assert check(nodes=("node8",), locations=loc8, cluster=six_, voters=four_voters) is None
    # 2e voteur cloud a la place de node7 : Izeron entier ne contient plus qu'un voteur
    assert check(nodes=("node6", "node7"), locations=loc8, cluster=six_, voters=("node6", "node1", "node8")) is None


def test_healthy_cluster_single_node_accepted():
    assert check() is None
    assert check(nodes=("node2", "node3")) is None
    assert check(nodes=("node1",)) is None  # OVH arrete : un seul voteur
    assert check(nodes=("node6",)) is None
    assert check(minutes=1) is None
    assert check(minutes=10) is None


@pytest.mark.parametrize("minutes", [0, 11, -3])
def test_minutes_out_of_1_10_refused(minutes):
    assert check(minutes=minutes) == "durée : entre 1 et 10 minutes"


def test_empty_target_refused():
    assert check(nodes=()) == "aucune cible"


def test_unknown_node_refused_with_its_name():
    assert check(nodes=("node2", "node9")) == "nœud inconnu : node9"
    assert check(nodes=("site:mars",)) == "nœud inconnu : site:mars"


def test_two_voters_refused_whole_izeron():
    assert check(nodes=("node6", "node7")) == IZERON
    assert check(nodes=("node7", "node6")) == "node7, node6 : quorum etcd perdu — refusé"
    assert check(nodes=("node6", "node1")) == "node6, node1 : quorum etcd perdu — refusé"
    assert check(nodes=("node2", "node7", "node1")) == "node7, node1 : quorum etcd perdu — refusé"
    assert check(nodes=("node6", "node7", "node1")) == "node6, node7, node1 : quorum etcd perdu — refusé"


def test_netcut_on_node1_ovh_refused_but_netcut_elsewhere_and_stop_node1_accepted():
    assert check(nodes=("node1",), mode="netcut") == "coupure réseau de node1 refusée : le runner et l'interface web y vivent"
    assert check(nodes=("node2", "node1"), mode="netcut").startswith("coupure réseau de node1 refusée")
    assert check(nodes=("node2",), mode="netcut") is None
    assert check(nodes=("node1",), mode="stop") is None


def test_active_alarm_refused():
    assert check(active_alarms=1) == "une alarme est en cours (active, escaladée ou acquittée)"
    assert check(active_alarms=3) == "une alarme est en cours (active, escaladée ou acquittée)"


def test_pending_test_refused():
    assert check(pending=1) == "un test est déjà en cours"


def test_cluster_unreachable_refused():
    assert check(cluster=None) == "Patroni injoignable"


def test_member_missing_or_extra_refused():
    four = _cluster(_m("node6"), _m("node7"), _m("node1", "leader", "running"), _m("node2"))
    assert check(cluster=four) == "membre absent du cluster Patroni : node3"
    six = _cluster(*HEALTHY["members"], _m("node9"))
    assert check(cluster=six) == "6 membres Patroni au lieu de 5"
    swapped = _cluster(_m("node6"), _m("node7"), _m("node1", "leader", "running"), _m("node2"), _m("node9"))
    assert check(cluster=swapped) == "membre absent du cluster Patroni : node3"


def test_leader_missing_or_not_running_refused():
    no_leader = _cluster(_m("node6"), _m("node7"), _m("node1"), _m("node2"), _m("node3"))
    assert check(cluster=no_leader) == "aucun leader Patroni"
    starting = _cluster(_m("node6"), _m("node7"), _m("node1", "leader", "starting"), _m("node2"), _m("node3"))
    assert check(cluster=starting) == "leader node1 pas running (starting)"


def test_replica_not_streaming_refused_sync_standby_streaming_accepted():
    stuck = _cluster(_m("node6"), _m("node7"), _m("node1", "leader", "running"), _m("node2", state="running"), _m("node3"))
    assert check(cluster=stuck) == "node2 pas streaming (running)"
    sync = _cluster(_m("node6", "sync_standby"), _m("node7"), _m("node1", "leader", "running"), _m("node2"), _m("node3"))
    assert check(cluster=sync) is None


def test_refusals_follow_the_catalogue_order():
    # minutes avant la cible, la cible avant le quorum, le quorum avant l'alarme, l'alarme avant le test
    # en cours, le test en cours avant le cluster.
    assert check(nodes=("node6", "node7"), minutes=0) == "durée : entre 1 et 10 minutes"
    assert check(nodes=("node6", "node7", "node9"), active_alarms=1) == "nœud inconnu : node9"
    assert check(nodes=("node6", "node7"), active_alarms=1) == IZERON
    assert check(nodes=("node1",), mode="netcut", active_alarms=1).startswith("coupure réseau")
    assert check(active_alarms=1, pending=1) == "une alarme est en cours (active, escaladée ou acquittée)"
    assert check(pending=1, cluster=None) == "un test est déjà en cours"


def test_expand_target_nodes_sites_and_unknown():
    assert expand_target("node2", LOCATIONS) == ["node2"]
    assert expand_target("site:beaufort", LOCATIONS) == ["node2", "node3"]
    assert expand_target("site:izeron", LOCATIONS) == ["node6", "node7"]
    assert expand_target("node3, site:beaufort ,node2", LOCATIONS) == ["node3", "node2"]  # sans doublon, ordre garde
    assert expand_target("site:mars", LOCATIONS) == ["site:mars"]  # garde le nom : refuse comme noeud inconnu
    assert expand_target("", LOCATIONS) == []
    assert expand_target(",node2", LOCATIONS) == ["node2"]  # virgule en tete
    assert expand_target(" , ", LOCATIONS) == []


NOW = datetime(2026, 10, 30, 12, 0, 0)


def stale(status, minutes=5, created=NOW - timedelta(hours=2), claimed=None, started=None, nodes=1):
    return is_stale(status, minutes, nodes, created, claimed, started, NOW)


def test_pending_expires_30_minutes_after_creation():
    assert not stale("pending", created=NOW - timedelta(minutes=30))
    assert stale("pending", created=NOW - timedelta(minutes=30, seconds=1))
    assert not stale("pending", minutes=10, created=NOW - timedelta(minutes=29), nodes=2)


def test_claimed_or_running_expires_minutes_plus_5_per_node_plus_2_after_start_not_creation():
    # demande creee il y a 2 h, reclamee tard (verrou CD) : son age ne compte plus ; 5 + 5x1 + 2 = 12 min
    assert not stale("claimed", claimed=NOW - timedelta(minutes=12))
    assert stale("claimed", claimed=NOW - timedelta(minutes=12, seconds=1))
    assert not stale("claimed", minutes=10, claimed=NOW - timedelta(minutes=17))
    assert stale("claimed", minutes=1, claimed=NOW - timedelta(minutes=8, seconds=1))
    # started_at prime sur claimed_at
    assert not stale("running", claimed=NOW - timedelta(hours=1), started=NOW - timedelta(minutes=12))
    assert stale("running", claimed=NOW, started=NOW - timedelta(minutes=12, seconds=1))
    # ni claimed_at ni started_at (ne devrait pas arriver) : created_at
    assert stale("running", created=NOW - timedelta(minutes=12, seconds=1))
    assert not stale("running", created=NOW - timedelta(minutes=12))


def test_site_gets_5_more_minutes_per_node_runner_waits_for_each_in_turn():
    # site:beaufort (2 noeuds) en 5 min : 5 + 5x2 + 2 = 17 min (HEALTHY_TIMEOUT 300 s par noeud, l'un apres l'autre)
    assert not stale("running", started=NOW - timedelta(minutes=17), nodes=2)
    assert stale("running", started=NOW - timedelta(minutes=17, seconds=1), nodes=2)
    assert not stale("running", minutes=2, started=NOW - timedelta(minutes=19), nodes=3)
    assert stale("running", minutes=2, started=NOW - timedelta(minutes=19, seconds=1), nodes=3)
