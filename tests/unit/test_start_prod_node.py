"""INV-167 / INV-204 : `start-prod-node.sh` accepte les 7 noeuds de prod ; les non votants ne lancent que
Patroni + backend, jamais de conteneur etcd.

Renumerotation du 2026-12-18 (INV-204) : noeud N = WireGuard 10.99.0.N ; votants etcd node1 (OVH), node6,
node7 (onsite-1/2), lus dans `ETCD_INITIAL_CLUSTER` du `.env.prod.nodeN` (seule source), plus dans le numero.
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


VOTERS = (1, 6, 7)
ETCD_HOSTS = "10.99.0.1:2379,10.99.0.6:2379,10.99.0.7:2379"
ETCD_CLUSTER = "node1=http://10.99.0.1:2380,node6=http://10.99.0.6:2380,node7=http://10.99.0.7:2380"
# INV-204 (amende le 2026-12-18, « meme site d'abord ») : le pair du site d'abord, puis OVH (node1), les autres
# voteurs, le reste. alarm-3/alarm-4 (node4/node5) : leur pair d'Izeron, puis OVH ; onsite-1/2 (Izeron Legacy,
# retires le jour du demenagement) apres OVH, comme pour alarm-1/alarm-2.
PEERS = {1: (6, 7, 2, 3, 4, 5), 2: (3, 1, 6, 7, 4, 5), 3: (2, 1, 6, 7, 4, 5), 4: (5, 1, 6, 7, 2, 3),
         5: (4, 1, 6, 7, 2, 3), 6: (7, 1, 2, 3, 4, 5), 7: (6, 1, 2, 3, 4, 5)}


def env_of(node):
    return dict(l.split("=", 1) for l in (REPO / f".env.prod.node{node}").read_text().splitlines()
                if "=" in l and not l.startswith("#"))


@pytest.mark.parametrize("node", [1, 2, 3, 4, 5, 6, 7])
def test_each_prod_node_starts_non_voters_without_etcd(h, node):
    rc, calls, out = run(h, node)
    assert rc == 0, out
    services = "" if node in VOTERS else " --no-deps patroni backend"
    assert calls == [f"compose --env-file .env.prod.node{node} -p node{node} pull{services.replace(' --no-deps', '')}",
                     f"compose --env-file .env.prod.node{node} -p node{node} up -d{services}"], calls


@pytest.mark.parametrize("node, cluster, services", [
    (2, ETCD_CLUSTER + ",node2=http://10.99.0.2:2380", ""),  # node2 ajoute a ETCD_INITIAL_CLUSTER : etcd lance
    (6, "node1=http://10.99.0.1:2380,node7=http://10.99.0.7:2380", " --no-deps patroni backend"),  # node6 retire
])
def test_voter_role_read_from_etcd_initial_cluster_not_from_the_number(h, node, cluster, services):
    """INV-204 : seule source, ETCD_INITIAL_CLUSTER du .env.prod.nodeN (plus de `^[4-7]$`)."""
    f = h / "opt" / f".env.prod.node{node}"
    f.write_text("".join(f"ETCD_INITIAL_CLUSTER={cluster}\n" if l.startswith("ETCD_INITIAL_CLUSTER=") else l + "\n"
                         for l in f.read_text().splitlines()))
    rc, calls, out = run(h, node)
    assert rc == 0, out
    assert calls[-1] == f"compose --env-file .env.prod.node{node} -p node{node} up -d{services}", calls


@pytest.mark.parametrize("node", [1, 2, 3, 4, 5, 6, 7])
def test_prod_env_file_node_n_is_wireguard_10_99_0_n(node):
    """INV-204 : nom = nodeN, adresse = 10.99.0.N, memes ETCD_HOSTS / ETCD_INITIAL_CLUSTER dans les 7 fichiers."""
    env = env_of(node)
    assert (env["NODE_NAME"], env["ADVERTISE_HOST"]) == (f"node{node}", f"10.99.0.{node}")
    assert (env["ETCD_HOSTS"], env["ETCD_INITIAL_CLUSTER"]) == (ETCD_HOSTS, ETCD_CLUSTER)
    assert env["PEER_TEST_URLS"].split(",") == [f"http://10.99.0.{i}:8000" for i in PEERS[node]]
    assert sorted(PEERS[node]) == [i for i in range(1, 8) if i != node]  # les 6 autres backends, une fois chacun
