"""INV-180 : le retour arriere CD charge .env.prod.secrets avant `docker compose up -d`.

Constat sur OVH 2026-10-30 : `alarm-cd-rollback.sh` relancait les conteneurs sans charger les
secrets ; docker-compose.yml exige SECRET_KEY (`${SECRET_KEY:?...}`) -> le rollback echouait
apres le re-tag :stable et le noeud restait sur la version cassee.

Le vrai script tourne contre de faux `ssh` / `docker` / `curl` (PATH). Le faux `ssh` execute la
commande distante en local (bash -c) : un depot factice tient lieu de /opt/alarm, le faux
`docker` journalise ses arguments et la SECRET_KEY presente dans son environnement.

Renumerotation du 2026-12-18 (INV-204) : cible nodeN = alarm@10.99.0.N ; non votant (`--no-deps patroni backend`)
= noeud absent d'ETCD_INITIAL_CLUSTER de son `.env.prod.nodeN`, lu dans ALARM_DIR (/opt/alarm sur OVH).
Etat final du jour du demenagement (INV-090) : votants node1, node4, node5 ; onsite-1/2 (node6/node7) retires, refuses.
"""
import os
import pathlib
import subprocess

import pytest

# no_mutation : lance le vrai script bash, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "alarm-cd-rollback.sh"
SECRET = "s3cret-du-fichier-env-prod-secrets"

SSH = r"""#!/usr/bin/env bash
cmd=${!#}
echo "$cmd" >> "$H/ssh.log"
for a in "$@"; do case "$a" in alarm@*) echo "${a#alarm@}" >> "$H/targets" ;; esac; done
exec bash -c "$cmd"
"""
# `image inspect` repond un digest (le tag :stable-prev existe sur la cible).
DOCKER = r"""#!/usr/bin/env bash
printf '%s\t%s\n' "$*" "${SECRET_KEY:-}" >> "$H/docker.log"
[[ "$1 $2" == "image inspect" ]] && echo "ghcr.io/claude-murgat/alarm-backend@sha256:prev"
exit 0
"""
CURL = "#!/usr/bin/env bash\nexit 0\n"


@pytest.fixture
def cd(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, body in (("ssh", SSH), ("docker", DOCKER), ("curl", CURL)):
        f = tmp_path / "bin" / name
        f.write_text(body)
        f.chmod(0o755)
    (tmp_path / "remote").mkdir()
    (tmp_path / "remote" / ".env.prod.secrets").write_text(f"SECRET_KEY={SECRET}\n")
    return tmp_path


def run(h, node, alarm_dir=REPO):
    """Rollback du noeud. Retourne (exit code, appels docker [(args, SECRET_KEY recue)], stderr)."""
    env = {**os.environ, "H": str(h), "PATH": f"{h / 'bin'}:{os.environ['PATH']}",
           "REMOTE_REPO": str(h / "remote"), "API_BASE": "http://test", "GATEWAY_KEY": "k",
           "ALARM_DIR": str(alarm_dir)}
    env.pop("SECRET_KEY", None)  # seule source possible : le .env.prod.secrets factice
    p = subprocess.run(["bash", str(SCRIPT), "--node", str(node)], env=env,
                       capture_output=True, text=True, timeout=30)
    log = h / "docker.log"
    calls = [tuple(line.split("\t")) for line in log.read_text().splitlines()] if log.exists() else []
    return p.returncode, calls, p.stderr


# INV-090/204 : votants node1 (OVH), node4, node5 (alarm-3/4, Izeron) ; non votants node2, node3 (Beaufort),
# jamais de conteneur etcd.
NO_ETCD = " --no-deps patroni backend"


@pytest.mark.parametrize("node, services", [(1, ""), (2, NO_ETCD), (3, NO_ETCD), (4, ""), (5, "")])
def test_compose_up_receives_secret_key_from_env_prod_secrets(cd, node, services):
    rc, calls, err = run(cd, node)
    assert rc == 0, err
    assert set((cd / "targets").read_text().split()) == {f"10.99.0.{node}"}  # INV-204 : noeud N = 10.99.0.N
    ups = [call for call in calls if " up -d" in call[0]]
    assert ups == [(f"compose --env-file .env.prod.node{node} -p node{node} up -d{services}", SECRET)]
    # Semantique du rollback conservee : l'image re-taguee :stable, ni pull ni build.
    assert not any(" pull" in args or "--build" in args for args, _ in calls)


def test_voter_role_read_from_etcd_initial_cluster(cd, tmp_path):
    """INV-204 : node3 ajoute a ETCD_INITIAL_CLUSTER de son .env.prod.node3 -> relance complete (etcd compris)."""
    (tmp_path / ".env.prod.node3").write_text(
        "ETCD_INITIAL_CLUSTER=node1=http://10.99.0.1:2380,node3=http://10.99.0.3:2380\n")
    rc, calls, err = run(cd, 3, alarm_dir=tmp_path)
    assert rc == 0, err
    assert [args for args, _ in calls if " up -d" in args] == ["compose --env-file .env.prod.node3 -p node3 up -d"]


@pytest.mark.parametrize("node", [6, 7])
def test_onsite_nodes_refused_after_move_day(cd, node):
    """Jour du demenagement (INV-090) : onsite-1/2 (node6/node7) retires, rien n'est touche (ni SSH, ni docker)."""
    rc, calls, err = run(cd, node)
    assert (rc, calls) == (1, []), err
    assert not (cd / "ssh.log").exists() and not (cd / "targets").exists()
