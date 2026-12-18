"""Unit tests (tier 1) — backend/app/logic/resilience.py (INV-175).

Table de verite du plan « pannes de noeuds » (30/10) : ce que le systeme fait encore quand un
ou plusieurs noeuds tombent. Topologie de prod (renumerotation du 2026-12-18, INV-204) : node6/node7 Izeron
(onsite-1/2, voteurs), node1 OVH (voteur, relais entre sites, facade publique de l'app), node2/node3 Beaufort ;
passerelles onsite-2 (sur node7) et alarm-1 (sur node2). Ordre des noeuds de NODES = ordre physique d'avant la
renumerotation (memes phrases, memes scenarios).

Aujourd'hui (2026-11-05) : 7 noeuds, voteurs node6, node7, node1, onsite-1/2 (node6/node7) « Legacy » ; alarm-3/4
= node4/node5 (Izeron) : TODAY ci-dessous, avec le scenario « Legacy debranche » (sans leader : ce que corrige le jour du demenagement).

Rien n'appelle la logique a l'import du module : un mutant qui plante ferait echouer la
collecte (pytest sort en 2) et mutmut le compterait comme survivant.
"""
import dataclasses

import pytest

from backend.app.logic.resilience import (
    Gateway, Node, Scenario, Topology, connected, default_scenarios, evaluate, group_of)

pytestmark = pytest.mark.unit

NODES = (Node("node6", "izeron"), Node("node7", "izeron"), Node("node1", "ovh"),
         Node("node2", "beaufort"), Node("node3", "beaufort"))
GATEWAYS = (Gateway("onsite-2", "izeron", "node7"), Gateway("alarm-1", "beaufort", "node2"))
PROD = Topology(nodes=NODES, voters=frozenset({"node6", "node7", "node1"}),
                relay=frozenset({"node1"}), gateways=GATEWAYS)

# INV-175 « Prévenu » (2026-11-10) : chaque email qui part, qui l'envoie et après combien de temps.
def inv170(nodes):
    return f"email INV-170 « aucun leader » par {nodes} après 3 min"


def inv172(gateways):
    return f"email INV-172 « passerelle muette » {gateways} par le leader après 10 min"


def inv185(sites):
    return f"email INV-185 « site sans modem » {sites} par le leader après 10 min"


def inv189(nodes):
    return f"email INV-189 « nœud injoignable » {nodes} par le leader après 10 min"


INV053 = "email INV-053 « personne en ligne » par le leader après 15 min"
INV144 = "email INV-144 « escalade sans appel » par le leader pendant une alarme"
NO_LEADER = " Pas d'email du leader (INV-053, INV-144, INV-172, INV-185, INV-189) : aucun leader."


def scen(key=None, topo=PROD):
    d = {s.key: s for s in default_scenarios(topo)}
    return d[key] if key else d


def _down(*nodes, gateways=()):
    return Scenario("adhoc", "ad hoc", frozenset(nodes), frozenset(gateways))


def test_default_scenarios_of_prod():
    scenarios = scen()
    assert list(scenarios) == ["izeron_one_node", "beaufort_one_node", "izeron_both", "ovh_down",
                               "beaufort_both", "gateway_izeron", "gateway_beaufort"]
    assert scenarios["izeron_one_node"].down_nodes == {"node6"}
    assert scenarios["beaufort_one_node"].down_nodes == {"node3"}  # node2 porte la passerelle
    assert scenarios["ovh_down"].down_nodes == {"node1"}
    assert scenarios["izeron_both"].down_nodes == {"node6", "node7"}
    assert scenarios["beaufort_both"].down_nodes == {"node2", "node3"}
    assert scenarios["gateway_izeron"].down_gateways == {"onsite-2"}
    assert scenarios["gateway_beaufort"].down_gateways == {"alarm-1"}
    assert all(not s.down_nodes for k, s in scenarios.items() if k.startswith("gateway_"))
    assert all(not s.down_gateways for k, s in scenarios.items() if not k.startswith("gateway_"))
    assert [k for k, s in scenarios.items() if s.untestable] == ["izeron_both"]
    assert [s.label for s in scenarios.values()] == [
        "Un nœud à Izeron (node6)", "Un nœud à Beaufort (node3)", "Izeron entier (node6 + node7)",
        "OVH (node1)", "Beaufort entier (node2 + node3)", "Passerelle Izeron (onsite-2)",
        "Passerelle Beaufort (alarm-1)"]
    assert _down("node6").untestable is False and _down("node6").down_gateways == frozenset()


@pytest.mark.parametrize("key, node", [("izeron_one_node", "node6"), ("beaufort_one_node", "node3")])
def test_one_node_down_everything_ok_and_inv189(key, node):
    o = evaluate(PROD, scen(key))
    assert o.leader_possible and o.escalation_running
    assert o.writable_from == {"izeron": True, "ovh": True, "beaufort": True}
    assert o.alarms_created == o.sms_calls == {"izeron": True, "beaufort": True}
    assert o.app_4g_reachable and o.app_izeron_lan
    assert o.alerted_by == (inv189(node),)  # INV-189 : le leader signale le noeud arrete


def test_one_izeron_node_sentence():
    o = evaluate(PROD, scen("izeron_one_node"))
    assert o.why == "2/3 voteurs etcd joignables"
    assert o.sentence == ("Leader : oui (2/3 voteurs etcd joignables). Izeron : alarmes et SMS/appels OK ; "
                          "OVH : écriture OK ; Beaufort : alarmes et SMS/appels OK. App 4G : OK. "
                          "App LAN Izeron : OK. Prévenu : email INV-189 « nœud injoignable » node6 par le leader après 10 min.")


def test_ovh_down_beaufort_blind_and_isolated_nodes_alert():
    """Beaufort isole du leader (Izeron) : ses noeuds envoient INV-170, le leader signale node1 + node2 + node3
    (absents de /cluster), sa passerelle muette et son site sans modem."""
    o = evaluate(PROD, scen("ovh_down"))
    assert o.leader_possible and o.escalation_running
    assert o.why == "2/3 voteurs etcd joignables"
    assert o.writable_from == {"izeron": True, "ovh": False, "beaufort": False}
    assert o.alarms_created == o.sms_calls == {"izeron": True, "beaufort": False}
    assert o.app_4g_reachable is False
    assert o.app_izeron_lan is True
    assert o.alerted_by == (inv170("node2 + node3"), inv172("alarm-1"), inv185("Beaufort"),
                            inv189("node1 + node2 + node3"), INV144)
    assert o.sentence == ("Leader : oui (2/3 voteurs etcd joignables). Izeron : alarmes et SMS/appels OK ; "
                          "OVH : aucune écriture ; Beaufort : aveugle (aucune écriture, ni alarme, ni SMS). "
                          "App 4G : aucun backend. App LAN Izeron : OK. Prévenu : "
                          "email INV-170 « aucun leader » par node2 + node3 après 3 min, "
                          "email INV-172 « passerelle muette » alarm-1 par le leader après 10 min, "
                          "email INV-185 « site sans modem » Beaufort par le leader après 10 min, "
                          "email INV-189 « nœud injoignable » node1 + node2 + node3 par le leader après 10 min, "
                          "email INV-144 « escalade sans appel » par le leader pendant une alarme.")


def test_izeron_both_total_outage():
    o = evaluate(PROD, scen("izeron_both"))
    assert o.leader_possible is False and o.escalation_running is False
    assert o.why == "1/3 voteurs etcd joignables"
    assert o.writable_from == {"izeron": False, "ovh": False, "beaufort": False}
    assert o.alarms_created == o.sms_calls == {"izeron": False, "beaufort": False}
    assert o.app_4g_reachable is False and o.app_izeron_lan is False
    # Sans leader, INV-189 ne peut pas partir : chaque noeud debout envoie INV-170, et la phrase le dit.
    assert o.alerted_by == (inv170("node1 + node2 + node3"),)
    assert o.sentence == ("Leader : non (1/3 voteurs etcd joignables). Izeron : aveugle (aucune écriture, ni alarme, "
                          "ni SMS) ; OVH : aucune écriture ; Beaufort : aveugle (aucune écriture, ni alarme, ni SMS). "
                          "App 4G : aucun backend. App LAN Izeron : KO. "
                          "Prévenu : email INV-170 « aucun leader » par node1 + node2 + node3 après 3 min."
                          " Pas d'email du leader (INV-053, INV-144, INV-172, INV-185, INV-189) : aucun leader.")


def test_everything_down():
    o = evaluate(PROD, _down(*(n.name for n in NODES)))
    assert o.leader_possible is False and o.why == "0/3 voteurs etcd joignables"
    assert o.alerted_by == ()  # aucun noeud debout pour envoyer INV-170
    assert o.sentence.endswith("Prévenu : personne." + NO_LEADER)


def test_beaufort_both_only_beaufort_sms_and_alarms_lost():
    o = evaluate(PROD, scen("beaufort_both"))
    assert o.leader_possible
    assert o.writable_from == {"izeron": True, "ovh": True, "beaufort": False}
    assert o.alarms_created == o.sms_calls == {"izeron": True, "beaufort": False}
    assert o.app_4g_reachable and o.app_izeron_lan
    assert o.alerted_by == (inv172("alarm-1"), inv185("Beaufort"), inv189("node2 + node3"), INV144)


def test_gateway_izeron_down():
    o = evaluate(PROD, scen("gateway_izeron"))
    assert o.leader_possible
    assert o.why == "3/3 voteurs etcd joignables"
    assert o.writable_from == {"izeron": True, "ovh": True, "beaufort": True}
    assert o.alarms_created == o.sms_calls == {"izeron": False, "beaufort": True}
    assert o.app_4g_reachable and o.app_izeron_lan
    assert o.alerted_by == (inv172("onsite-2"), inv185("Izeron"), INV144)
    assert o.sentence == ("Leader : oui (3/3 voteurs etcd joignables). Izeron : SMS/appels bloqués (passerelle muette) ; "
                          "OVH : écriture OK ; Beaufort : alarmes et SMS/appels OK. App 4G : OK. "
                          "App LAN Izeron : OK. Prévenu : "
                          "email INV-172 « passerelle muette » onsite-2 par le leader après 10 min, "
                          "email INV-185 « site sans modem » Izeron par le leader après 10 min, "
                          "email INV-144 « escalade sans appel » par le leader pendant une alarme.")


def test_gateway_beaufort_down():
    o = evaluate(PROD, scen("gateway_beaufort"))
    assert o.writable_from == {"izeron": True, "ovh": True, "beaufort": True}
    assert o.alarms_created == o.sms_calls == {"izeron": True, "beaufort": False}
    assert o.alerted_by == (inv172("alarm-1"), inv185("Beaufort"), INV144)


def test_ovh_plus_one_izeron_node_no_leader():
    """Un noeud d'Izeron debout mais seul voteur visible : il ne peut pas ecrire."""
    o = evaluate(PROD, _down("node7", "node1"))
    assert o.leader_possible is False
    assert o.writable_from == {"izeron": False, "ovh": False, "beaufort": False}
    assert o.app_izeron_lan is False and o.app_4g_reachable is False
    assert o.alerted_by == (inv170("node6 + node2 + node3"),)


def test_only_izeron_up():
    """OVH et Beaufort a terre : Izeron ecrit encore (2 voteurs), l'app ne passe qu'en LAN."""
    o = evaluate(PROD, _down("node1", "node2", "node3"))
    assert o.leader_possible
    assert o.writable_from == {"izeron": True, "ovh": False, "beaufort": False}
    assert o.app_izeron_lan is True and o.app_4g_reachable is False
    assert o.alerted_by == (inv172("alarm-1"), inv185("Beaufort"), inv189("node1 + node2 + node3"), INV144)


def test_no_inv085_when_half_the_nodes_are_down():
    """INV-085 compte les membres listes par /cluster : un noeud arrete en disparait, le ratio reste sain.
    node7 + node1 debout (2 voteurs, relais) : leader oui, 2/5 noeuds debout -> INV-189 pour les 3 autres."""
    o = evaluate(PROD, _down("node6", "node2", "node3"))
    assert o.leader_possible
    assert o.alerted_by == (inv172("alarm-1"), inv185("Beaufort"), inv189("node6 + node2 + node3"), INV144)
    assert not any("INV-085" in a for a in o.alerted_by)


def test_second_cloud_voter_keeps_a_leader_when_izeron_is_down():
    """Le modele suit la topologie : un 2e voteur cloud (node8, hypothetique) rend « Izeron entier » testable."""
    cloud = dataclasses.replace(PROD, nodes=NODES + (Node("node8", "cloud"),),
                                voters=frozenset({"node6", "node1", "node8"}))
    assert scen("izeron_both", cloud).untestable is False
    o = evaluate(cloud, scen("izeron_both", cloud))
    assert o.leader_possible and o.escalation_running
    assert o.why == "2/3 voteurs etcd joignables"
    assert o.writable_from == {"izeron": False, "ovh": True, "beaufort": True, "cloud": True}
    assert o.alarms_created == {"izeron": False, "beaufort": True}
    assert o.app_4g_reachable is True and o.app_izeron_lan is False
    assert o.alerted_by == (inv172("onsite-2"), inv185("Izeron"), inv189("node6 + node7"), INV144)
    assert evaluate(cloud, _down("node6", "node2", "node3")).alerted_by == (
        inv172("alarm-1"), inv185("Beaufort"), inv189("node6 + node2 + node3"), INV144)
    # 4 voteurs (node8 en plus, node7 garde) : la majorite passe a 3, Izeron entier tue le quorum.
    four = dataclasses.replace(cloud, voters=frozenset({"node6", "node7", "node1", "node8"}))
    assert evaluate(four, scen("izeron_both", four)).leader_possible is False
    assert scen("izeron_both", four).untestable is True


def test_inv053_when_leader_but_no_path_for_the_app():
    two_clouds = dataclasses.replace(
        PROD, nodes=NODES + (Node("node8", "cloud"), Node("node9", "cloud")),
        voters=frozenset({"node6", "node8", "node9"}), relay=frozenset({"node1", "node8"}))
    o = evaluate(two_clouds, _down("node6", "node7", "node1"))
    assert o.leader_possible
    assert o.app_4g_reachable is False and o.app_izeron_lan is False
    assert o.alerted_by == (inv172("onsite-2"), inv185("Izeron"), inv189("node6 + node7 + node1"), INV053, INV144)
    assert o.sentence.endswith(
        "Prévenu : email INV-172 « passerelle muette » onsite-2 par le leader après 10 min, "
        "email INV-185 « site sans modem » Izeron par le leader après 10 min, "
        "email INV-189 « nœud injoignable » node6 + node7 + node1 par le leader après 10 min, "
        "email INV-053 « personne en ligne » par le leader après 15 min, "
        "email INV-144 « escalade sans appel » par le leader pendant une alarme.")


def test_connected():
    assert connected(PROD, "node6", "node7", set()) is True          # meme site
    assert connected(PROD, "node6", "node2", {"node1"}) is True      # relais debout
    assert connected(PROD, "node6", "node2", {"node6", "node2"}) is False
    assert connected(PROD, "node1", "node2", {"node1"}) is True


def test_outcome_is_plain_data():
    o = evaluate(PROD, scen("ovh_down"))
    d = dataclasses.asdict(o)
    assert d["writable_from"]["beaufort"] is False and d["alerted_by"][0] == inv170("node2 + node3")


# Aujourd'hui : node4/node5 (alarm-3/4) etiquetes Izeron, non votants ; onsite-1/2 « Legacy ».
TODAY = dataclasses.replace(PROD, nodes=NODES + (Node("node4", "izeron"), Node("node5", "izeron")),
                            retiring=frozenset({"node7", "node6"}))
LEGACY = "Legacy débranché (node6 + node7) : ce que corrige le jour du déménagement"


def test_default_scenarios_add_legacy_unplugged_when_nodes_are_retiring():
    scenarios = scen(topo=TODAY)
    assert list(scenarios) == ["izeron_one_node", "beaufort_one_node", "izeron_both", "ovh_down",
                               "beaufort_both", "legacy_unplugged", "gateway_izeron", "gateway_beaufort"]
    assert scenarios["legacy_unplugged"].down_nodes == {"node6", "node7"}
    assert scenarios["legacy_unplugged"].label == LEGACY  # noeuds dans l'ordre de la topologie
    assert scenarios["legacy_unplugged"].down_gateways == frozenset()
    assert [k for k, s in scenarios.items() if s.untestable] == ["izeron_both", "legacy_unplugged"]


def test_legacy_unplugged_today_no_leader():
    """onsite-1/2 debranches avec les 3 voteurs d'aujourd'hui : node1 seul voteur -> aucun leader. C'est ce
    que corrige le jour du demenagement (node4/node5 voteurs, node6/node7 retires d'etcd)."""
    o = evaluate(TODAY, scen("legacy_unplugged", TODAY))
    assert o.leader_possible is False and o.escalation_running is False
    assert o.why == "1/3 voteurs etcd joignables"
    assert o.writable_from == {"izeron": False, "ovh": False, "beaufort": False}
    assert o.alerted_by == (inv170("node1 + node2 + node3 + node4 + node5"),)
    assert o.sentence.endswith(NO_LEADER)


@pytest.mark.parametrize("site, retiring, group", [
    ("izeron", True, "Legacy (Izeron)"), ("izeron", False, "Izeron"), ("beaufort", False, "Beaufort"),
    ("ovh", False, "OVH"), ("beaufort", True, "Legacy (Izeron)"), (None, True, "Legacy (Izeron)"),
    (None, False, "Lieu inconnu"), ("", False, "Lieu inconnu")])
def test_group_of(site, retiring, group):
    """INV-161 (2026-11-05) : libelles EXACTS partages avec l'app Android (PR #297) : « Legacy (Izeron) »
    pour tout noeud retiring (regle du proprietaire, sans tenir compte du lieu), sinon le lieu."""
    assert group_of(site, retiring) == group


# INV-175 « Prévenu » (2026-11-10, demande du proprietaire) : chaque scenario par defaut de la topologie
# d'aujourd'hui (7 noeuds) -> les emails qui partent vraiment, qui les envoie, apres combien de temps.
PREVENU_TODAY = {
    "izeron_one_node": (inv189("node6"),),
    "beaufort_one_node": (inv189("node3"),),
    "izeron_both": (inv170("node1 + node2 + node3"),),
    "ovh_down": (inv170("node2 + node3"), inv172("alarm-1"), inv185("Beaufort"),
                 inv189("node1 + node2 + node3"), INV144),
    "beaufort_both": (inv172("alarm-1"), inv185("Beaufort"), inv189("node2 + node3"), INV144),
    "legacy_unplugged": (inv170("node1 + node2 + node3 + node4 + node5"),),
    "gateway_izeron": (inv172("onsite-2"), inv185("Izeron"), INV144),
    "gateway_beaufort": (inv172("alarm-1"), inv185("Beaufort"), INV144),
}


@pytest.mark.parametrize("key", list(PREVENU_TODAY))
def test_prevenu_of_each_default_scenario_today(key):
    o = evaluate(TODAY, scen(key, TODAY))
    alerted = PREVENU_TODAY[key]
    assert o.alerted_by == alerted
    assert o.sentence.endswith("Prévenu : " + ", ".join(alerted) + "." + ("" if o.leader_possible else NO_LEADER))


def test_prevenu_covers_every_default_scenario_today():
    assert list(scen(topo=TODAY)) == list(PREVENU_TODAY)


def test_one_of_two_gateways_of_a_site_down():
    """INV-172 pour la passerelle coupee ; le site garde son autre passerelle : ni INV-185, ni INV-144."""
    two = dataclasses.replace(PROD, gateways=GATEWAYS + (Gateway("alarm-2", "beaufort", "node3"),))
    o = evaluate(two, _down(gateways=["alarm-1"]))
    assert o.alarms_created == {"izeron": True, "beaufort": True}
    assert o.alerted_by == (inv172("alarm-1"),)
    both = evaluate(two, _down(gateways=["alarm-1", "alarm-2"]))
    assert both.alerted_by == (inv172("alarm-1 + alarm-2"), inv185("Beaufort"), INV144)


def test_nothing_down_nobody_alerted():
    o = evaluate(PROD, _down())
    assert o.alerted_by == ()
    assert o.sentence.endswith("Prévenu : personne.")


def test_two_gateways_on_a_site_each_have_their_own_scenario():
    """Jour du demenagement : alarm-1 a alarm-4 ont chacun modem et Arduino (INV-193), deux passerelles par site
    -> une cle de scenario par passerelle (`gateway_<id>`), plus deux `gateway_beaufort` ; seule sur son site,
    `gateway_<site>`."""
    two = dataclasses.replace(PROD, gateways=GATEWAYS + (Gateway("alarm-2", "beaufort", "node3"),))
    keys = [s.key for s in default_scenarios(two) if s.key.startswith("gateway_")]
    assert keys == ["gateway_izeron", "gateway_alarm-1", "gateway_alarm-2"]
    gw = scen(topo=two)
    assert [gw[k].down_gateways for k in keys] == [{"onsite-2"}, {"alarm-1"}, {"alarm-2"}]
    assert gw["gateway_alarm-2"].label == "Passerelle Beaufort (alarm-2)"
