"""INV-155/156 : sites connus (SystemConfig `sites`, `default_site`).

Les defauts s'appliquent aussi a une base deja en service (le seed ne tourne que sur
une base vide)."""
from sqlalchemy.orm import Session

from .models import SystemConfig

DEFAULT_SITES = "izeron,beaufort"
DEFAULT_SITE = "izeron"


def _split(value: str) -> list[str]:
    return [s.strip() for s in value.split(",") if s.strip()]


def _config(db: Session, key: str, default: str) -> str:
    row = db.query(SystemConfig).filter(SystemConfig.key == key).first()
    return row.value if row and row.value else default


def known_sites(db: Session) -> list[str]:
    return _split(_config(db, "sites", DEFAULT_SITES))


def default_site(db: Session) -> str:
    return _config(db, "default_site", DEFAULT_SITE)


def requested_sites(db: Session, site: str | None) -> list[str]:
    """Parametre `site` de /internal/{sms,calls}/pending : absent -> default_site
    (passerelle d'avant INV-155), liste separee par des virgules admise."""
    return _split(site or "") or [default_site(db)]


# INV-161 : lieu, machine et noeuds « bientot obsoletes » du cluster (onglet Cluster). nom:valeur separes
# par des virgules. Noeud N = WireGuard 10.99.0.N (INV-204, 2026-12-18). node4/node5 (alarm-3/4) : futurs noeuds
# d'Izeron, physiquement a Beaufort jusqu'au demenagement ; node6/node7 (onsite-1/2) : « Legacy ».
DEFAULT_NODE_LOCATIONS = "node1:ovh,node2:beaufort,node3:beaufort,node4:izeron,node5:izeron,node6:izeron,node7:izeron"
DEFAULT_NODE_MACHINES = "node1:OVH,node2:alarm-1,node3:alarm-2,node4:alarm-3,node5:alarm-4,node6:onsite-1,node7:onsite-2"
DEFAULT_RETIRING_NODES = "node6,node7"


def _pairs(db: Session, key: str, default: str) -> dict[str, str]:
    pairs = (p.split(":", 1) for p in _split(_config(db, key, default)))
    return {a.strip(): b.strip() for a, b in (p for p in pairs if len(p) == 2)}


def node_locations(db: Session) -> dict[str, str]:
    return _pairs(db, "node_locations", DEFAULT_NODE_LOCATIONS)


def node_machines(db: Session) -> dict[str, str]:
    return _pairs(db, "node_machines", DEFAULT_NODE_MACHINES)


def retiring_nodes(db: Session) -> list[str]:
    return _split(_config(db, "retiring_nodes", DEFAULT_RETIRING_NODES))


# INV-175 : topologie du panneau resilience. Memes defauts sur une base deja en service.
DEFAULT_ETCD_VOTERS = "node1,node6,node7"  # = ETCD_INITIAL_CLUSTER des .env.prod.nodeN (INV-204, test)
DEFAULT_RELAY_NODES = "node1"  # OVH, seul noeud qui relie les sites entre eux
DEFAULT_GATEWAY_HOSTS = "onsite-2:node7,alarm-1:node2"  # passerelle:noeud qui l'heberge


def etcd_voters(db: Session) -> list[str]:
    return _split(_config(db, "etcd_voters", DEFAULT_ETCD_VOTERS))


def relay_nodes(db: Session) -> list[str]:
    return _split(_config(db, "relay_nodes", DEFAULT_RELAY_NODES))


def gateway_hosts(db: Session) -> dict[str, str]:
    return _pairs(db, "gateway_hosts", DEFAULT_GATEWAY_HOSTS)
