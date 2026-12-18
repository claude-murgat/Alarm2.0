"""INV-167 / INV-204 : `start-prod-node.sh` accepte les 5 noeuds de prod ; les non votants ne lancent que
Patroni + backend, jamais de conteneur etcd.

Renumerotation du 2026-12-18 (INV-204) : noeud N = WireGuard 10.99.0.N ; votants etcd lus dans
`ETCD_INITIAL_CLUSTER` du `.env.prod.nodeN` (seule source), plus dans le numero. Etat final du jour du
demenagement (INV-090) : votants node1 (OVH), node4, node5 (alarm-3/4, Izeron) ; onsite-1/2 (node6/node7) retires.
Un etcd lance par erreur sur un non votant tenterait de demarrer un membre inconnu du cluster etcd. Le vrai
script tourne depuis un dossier qui tient lieu de /opt/alarm (vrais `.env.prod.nodeN` du depot), contre de
faux `ip` / `docker` (PATH).
"""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

# no_mutation : lance le vrai script bash, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "start-prod-node.sh"
IP = r"""#!/usr/bin/env bash
case "$*" in
  "-br a show wg0") echo "wg0 UNKNOWN 10.99.0.9/24" ;;
  *) echo "1: lo    inet 127.0.0.1/8 scope host lo"; echo "3: wg0    inet 10.99.0.9/24 scope global wg0" ;;
esac
"""
DOCKER = '#!/usr/bin/env bash\necho "$*" >> "$H/docker.log"\n'


@pytest.fixture
def h(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, body in (("ip", IP), ("docker", DOCKER),
                       ("python3", f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n')):
        f = tmp_path / "bin" / name
        f.write_text(body)
        f.chmod(0o755)
    (tmp_path / "opt").mkdir()
    for env in REPO.glob(".env.prod.node*"):
        shutil.copy(env, tmp_path / "opt" / env.name)
    (tmp_path / "opt" / ".env.prod.secrets").write_text("SECRET_KEY=une-cle-de-test-assez-longue\n")
    return tmp_path


def run(h, node):
    # Sans les COV_CORE_* de pytest-cov : le python3 lance par le script mesurerait sa couverture sans les
    # branches, et la fusion des mesures (-n auto en CI) echouerait (« Can't combine statement ... with branch »).
    env = {k: v for k, v in os.environ.items() if not k.startswith("COV_CORE_")}
    env.update(H=str(h), PATH=f"{h / 'bin'}:{os.environ['PATH']}")
    env.pop("ADVERTISE_HOST", None)
    p = subprocess.run(["bash", str(SCRIPT), "--pull", str(node)], cwd=h / "opt", env=env,
                       capture_output=True, text=True, timeout=30)
    calls = (h / "docker.log").read_text().splitlines() if (h / "docker.log").exists() else []
    return p.returncode, calls, p.stdout + p.stderr


VOTERS = (1, 4, 5)
ETCD_HOSTS = "10.99.0.1:2379,10.99.0.4:2379,10.99.0.5:2379"
ETCD_CLUSTER = "node1=http://10.99.0.1:2380,node4=http://10.99.0.4:2380,node5=http://10.99.0.5:2380"
# INV-174 : le pair du meme site d'abord, puis OVH (node1), puis l'autre site ; OVH : Beaufort puis Izeron.
PEERS = {1: (2, 3, 4, 5), 2: (3, 1, 4, 5), 3: (2, 1, 4, 5), 4: (5, 1, 2, 3), 5: (4, 1, 2, 3)}


def env_of(node):
    return dict(l.split("=", 1) for l in (REPO / f".env.prod.node{node}").read_text().splitlines()
                if "=" in l and not l.startswith("#"))


@pytest.mark.parametrize("node", [1, 2, 3, 4, 5])
def test_each_prod_node_starts_non_voters_without_etcd(h, node):
    rc, calls, out = run(h, node)
    assert rc == 0, out
    services = "" if node in VOTERS else " --no-deps patroni backend"
    assert calls == [f"compose --env-file .env.prod.node{node} -p node{node} pull{services.replace(' --no-deps', '')}",
                     f"compose --env-file .env.prod.node{node} -p node{node} up -d{services}"], calls


@pytest.mark.parametrize("node, cluster, services", [
    (2, ETCD_CLUSTER + ",node2=http://10.99.0.2:2380", ""),  # node2 ajoute a ETCD_INITIAL_CLUSTER : etcd lance
    (4, "node1=http://10.99.0.1:2380,node5=http://10.99.0.5:2380", " --no-deps patroni backend"),  # node4 retire
])
def test_voter_role_read_from_etcd_initial_cluster_not_from_the_number(h, node, cluster, services):
    """INV-204 : seule source, ETCD_INITIAL_CLUSTER du .env.prod.nodeN (plus de `^[4-7]$`)."""
    f = h / "opt" / f".env.prod.node{node}"
    f.write_text("".join(f"ETCD_INITIAL_CLUSTER={cluster}\n" if l.startswith("ETCD_INITIAL_CLUSTER=") else l + "\n"
                         for l in f.read_text().splitlines()))
    rc, calls, out = run(h, node)
    assert rc == 0, out
    assert calls[-1] == f"compose --env-file .env.prod.node{node} -p node{node} up -d{services}", calls


@pytest.mark.parametrize("node", [1, 2, 3, 4, 5])
def test_prod_env_file_node_n_is_wireguard_10_99_0_n(node):
    """INV-204 : nom = nodeN, adresse = 10.99.0.N, memes ETCD_HOSTS / ETCD_INITIAL_CLUSTER dans les 5 fichiers."""
    env = env_of(node)
    assert (env["NODE_NAME"], env["ADVERTISE_HOST"]) == (f"node{node}", f"10.99.0.{node}")
    assert (env["ETCD_HOSTS"], env["ETCD_INITIAL_CLUSTER"]) == (ETCD_HOSTS, ETCD_CLUSTER)
    assert env["PEER_TEST_URLS"].split(",") == [f"http://10.99.0.{i}:8000" for i in PEERS[node]]
    assert sorted(PEERS[node]) == [i for i in range(1, 6) if i != node]  # les 4 autres backends, une fois chacun


@pytest.mark.parametrize("node", [6, 7])
def test_onsite_nodes_are_no_longer_deployed(h, node):
    """Jour du demenagement (INV-090) : onsite-1/2 retires, plus de .env.prod.node6/7 ; `start-prod-node.sh 6`
    refuse sans rien lancer."""
    assert not (REPO / f".env.prod.node{node}").exists()
    rc, calls, out = run(h, node)
    assert (rc, calls) == (1, []), out
