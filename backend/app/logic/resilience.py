"""Logique pure : panneau resilience (INV-175) — ce que le systeme fait encore quand des noeuds
ou des passerelles tombent.

Topologie de prod (noeud N = 10.99.0.N depuis le 2026-12-18, INV-204 ; jour du demenagement, INV-090) :
node1 OVH, node2/node3 Beaufort (alarm-1/2), node4/node5 Izeron (alarm-3/4) ; voteurs etcd node1, node4, node5 ;
node1 seul relais entre les sites et facade publique de l'app ; une passerelle par machine sur site (alarm-1 a
alarm-4). Tout vient de SystemConfig (sites.py), sauf `public_nodes` (OVH) ; rien d'autre n'est fige ici.
`alerted_by` (« Prevenu », 2026-11-10) : les emails que le code envoie aujourd'hui, qui les envoie et
apres combien de temps. Sans leader, seul INV-170 part (de chaque noeud debout) ; le relais SMTP (Gmail,
joint par l'acces Internet de chaque noeud) n'est coupe par aucun scenario.
"""
from dataclasses import dataclass, replace


@dataclass(frozen=True)  # pragma: no mutate (frozen=False equivalent : rien ne mute ces valeurs)
class Node:
    name: str
    site: str


@dataclass(frozen=True)  # pragma: no mutate (frozen=False equivalent : rien ne mute ces valeurs)
class Gateway:
    gateway_id: str
    site: str
    host: str


@dataclass(frozen=True)  # pragma: no mutate (frozen=False equivalent : rien ne mute ces valeurs)
class Topology:
    nodes: tuple
    voters: frozenset
    relay: frozenset
    gateways: tuple
    public_nodes: frozenset = frozenset({"node1"})  # OVH (INV-204)
    default_site: str = "izeron"
    retiring: frozenset = frozenset()  # retiring_nodes (INV-161) : scenario « Legacy debranche »


@dataclass(frozen=True)  # pragma: no mutate (frozen=False equivalent : rien ne mute ces valeurs)
class Scenario:
    key: str
    label: str
    down_nodes: frozenset
    down_gateways: frozenset = frozenset()
    untestable: bool = False


@dataclass(frozen=True)  # pragma: no mutate (frozen=False equivalent : rien ne mute ces valeurs)
class Outcome:
    leader_possible: bool
    why: str
    writable_from: dict
    escalation_running: bool
    alarms_created: dict
    sms_calls: dict
    app_4g_reachable: bool
    app_izeron_lan: bool
    alerted_by: tuple
    sentence: str


def _place(site: str) -> str:
    return {"ovh": "OVH"}.get(site, site.capitalize())


def group_of(site, retiring: bool) -> str:
    """INV-161 : groupe d'affichage (web et app Android, libelles exacts du contrat) : machine bientot
    obsolete -> « Legacy (Izeron) » quel que soit son lieu (regle du proprietaire), sinon son lieu."""
    if retiring:
        return "Legacy (Izeron)"
    return _place(site) if site else "Lieu inconnu"


def connected(topo: Topology, a: str, b: str, up: set) -> bool:
    """Deux noeuds se voient : meme site, ou un relais debout."""
    site = {n.name: n.site for n in topo.nodes}
    return site[a] == site[b] or bool(topo.relay & up)


def evaluate(topo: Topology, scenario: Scenario) -> Outcome:
    site = {n.name: n.site for n in topo.nodes}
    up = set(site) - scenario.down_nodes
    sites = list(dict.fromkeys(list(site.values()) + [topo.default_site]))
    # Leader possible : un noeud debout voit plus de la moitie des voteurs
    seen = {n: sum(1 for v in topo.voters & up if connected(topo, n, v, up)) for n in up}
    candidates = {n for n, k in seen.items() if 2 * k > len(topo.voters)}
    leader = bool(candidates)
    why = f"{max(seen.values(), default=0)}/{len(topo.voters)} voteurs etcd joignables"
    writable = {s: any(connected(topo, n, c, up) for n in up if site[n] == s for c in candidates) for s in sites}
    gw_up = {g: g.host in up and g.gateway_id not in scenario.down_gateways for g in topo.gateways}
    alarms = {g.site: any(gw_up[h] for h in topo.gateways if h.site == g.site) and writable[g.site]
              for g in topo.gateways}
    app_4g = any(p in up and writable[site[p]] for p in topo.public_nodes)
    lan = any(site[n] == topo.default_site for n in up) and writable[topo.default_site]
    # « Prevenu » (2026-11-10) : les emails qui partent vraiment. Debout et relie au leader = sain dans /cluster ;
    # debout mais isole (ou sans leader) = aucun leader vu d'ici (INV-170) ; arrete ou isole = absent (INV-189).
    blind = [n for n in site if n in up and not writable[site[n]]]
    alerted = [f"email INV-170 « aucun leader » par {' + '.join(blind)} après 3 min"] if blind else []
    if leader:  # INV-172/185/189/053/144 : controles du leader seul
        silent = [g.gateway_id for g in topo.gateways if not (gw_up[g] and writable[g.site])]
        mute = [_place(s) for s, ok in alarms.items() if not ok]
        lost = [n for n in site if n not in up or n in blind]
        for what, items in (("INV-172 « passerelle muette »", silent), ("INV-185 « site sans modem »", mute),
                            ("INV-189 « nœud injoignable »", lost)):
            if items:
                alerted.append(f"email {what} {' + '.join(items)} par le leader après 10 min")
        if not app_4g and not lan:
            alerted.append("email INV-053 « personne en ligne » par le leader après 15 min")
        if mute:
            alerted.append("email INV-144 « escalade sans appel » par le leader pendant une alarme")

    def status(s):
        if s not in alarms:
            return "écriture OK" if writable[s] else "aucune écriture"
        if alarms[s]:
            return "alarmes et SMS/appels OK"
        return "SMS/appels bloqués (passerelle muette)" if writable[s] else "aveugle (aucune écriture, ni alarme, ni SMS)"

    sentence = (f"Leader : {'oui' if leader else 'non'} ({why}). "
                + " ; ".join(f"{_place(s)} : {status(s)}" for s in sites) + ". "
                + f"App 4G : {'OK' if app_4g else 'aucun backend'}. "
                + f"App LAN {_place(topo.default_site)} : {'OK' if lan else 'KO'}. "
                + f"Prévenu : {', '.join(alerted) or 'personne'}."
                + ("" if leader else " Pas d'email du leader (INV-053, INV-144, INV-172, INV-185, INV-189) : aucun leader."))
    return Outcome(leader_possible=leader, why=why, writable_from=writable, escalation_running=leader,
                   alarms_created=alarms, sms_calls=dict(alarms), app_4g_reachable=app_4g,
                   app_izeron_lan=lan, alerted_by=tuple(alerted), sentence=sentence)


def default_scenarios(topo: Topology) -> list:
    """Un noeud par site multi-noeuds (celui sans passerelle), chaque site entier, les noeuds
    « Legacy » debranches (controle du demenagement), chaque passerelle. `untestable` = aucun
    leader possible (arret total, refuse par le proprietaire)."""
    by_site: dict = {}
    for n in topo.nodes:
        by_site.setdefault(n.site, []).append(n.name)
    hosts = {g.host for g in topo.gateways}
    out = []
    for s, names in by_site.items():
        if len(names) > 1:
            spare = [n for n in names if n not in hosts] or names
            out.append(Scenario(f"{s}_one_node", f"Un nœud à {_place(s)} ({spare[0]})", frozenset({spare[0]})))
    for s, names in by_site.items():
        if len(names) > 1:
            out.append(Scenario(f"{s}_both", f"{_place(s)} entier ({' + '.join(names)})", frozenset(names)))
        else:
            out.append(Scenario(f"{s}_down", f"{_place(s)} ({names[0]})", frozenset(names)))
    legacy = [n.name for n in topo.nodes if n.name in topo.retiring]
    if legacy:
        out.append(Scenario("legacy_unplugged", f"Legacy débranché ({' + '.join(legacy)}) : ce que corrige le jour du déménagement",
                            frozenset(legacy)))
    for g in topo.gateways:
        alone = sum(h.site == g.site for h in topo.gateways) == 1  # sinon une cle par passerelle (INV-193)
        out.append(Scenario(f"gateway_{g.site if alone else g.gateway_id}", f"Passerelle {_place(g.site)} ({g.gateway_id})",
                            frozenset(), frozenset({g.gateway_id})))
    return [replace(s, untestable=not evaluate(topo, s).leader_possible) for s in out]
