"""INV-187 : le canary ne redemarre jamais le leader Patroni sans l'avoir d'abord fait basculer.

Prod 2026-11-05/06 : chaque etape canary relancait Patroni + backend avec `docker compose up -d`.
Sur le leader, c'etait une perte brutale : ~15-35 s sans ecriture, une nouvelle timeline (285 -> 290
en un jour), et les replicas hors ligne a ce moment revenaient sur l'ancienne timeline, WAL deja
supprimes (re-clonage, INV-168). Decision du proprietaire : bascule planifiee (POST /switchover)
vers un replica sain d'abord ; pas de bascule terminee -> le noeud n'est pas redemarre (exit 3).

Le vrai script tourne contre de faux `ssh` et `curl` (PATH) qui journalisent leurs appels dans le
meme fichier (ordre). Le faux Patroni sert `cluster.json`, puis `after.json` une fois la bascule
demandee (sans `after.json`, la bascule ne se termine jamais). Le backend du leader Patroni se dit
primary sur /health (attendu apres chaque bascule et chaque redemarrage, INV-197).

Renumerotation du 2026-12-18 (INV-204) : noeud N = 10.99.0.N ; sans --voters, le canary lit les votants
dans ETCD_INITIAL_CLUSTER des vrais `.env.prod.nodeN` du depot (ALARM_DIR) : node1, node4, node5 depuis le jour
du demenagement (INV-090 ; alarm-3/alarm-4 = node4/node5, onsite-1/2 = node6/node7 retires).
"""
import json
import os
import pathlib
import re
import subprocess

import pytest

# no_mutation : lance le vrai script bash, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "alarm-cd-canary.sh"
SSH = r"""#!/usr/bin/env bash
echo "ssh ${!#}" >> "$H/calls.log"
case "${!#}" in
  *"imagetools inspect"*) echo "sha256:remote" ;;
  *"image inspect"*) echo "ghcr.io/claude-murgat/alarm-backend@sha256:local" ;;
esac
exit 0
"""
CURL = r"""#!/usr/bin/env bash
prev=; for a in "$@"; do [[ $prev == -d ]] && body=$a; [[ $a == http* ]] && url=$a; prev=$a; done
echo "curl $url ${body//$'\n'/ }" >> "$H/calls.log"
case "$url" in
  *:8008/cluster) if [[ -f "$H/switched" ]]; then cat "$H/after.json"; else cat "$H/cluster.json"; fi ;;
  *:8008/switchover) [[ -f "$H/after.json" ]] && touch "$H/switched"; echo 'Successfully switched over' ;;
  # Backend primary (INV-197) = celui du leader Patroni du moment.
  *:8000/health) f=$H/cluster.json; [[ -f "$H/switched" ]] && f=$H/after.json
    python3 -c 'import json, sys
l = next(m["name"] for m in json.load(open(sys.argv[1]))["members"] if m["role"] == "leader")
ip = "10.99.0." + l[4:]
print(json.dumps({"role": "primary" if "//%s:" % ip in sys.argv[2] else "replica", "cluster_writable": True}))' "$f" "$url" ;;
esac
exit 0
"""


def member(name, role="replica", state="streaming", tl=290, lag=0, **extra):
    m = {"name": name, "role": role, "state": state, "timeline": tl, **extra}
    if role != "leader":
        m["lag"] = lag
    return m


def leader(name):
    return member(name, "leader", "running")


@pytest.fixture
def h(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, body in (("ssh", SSH), ("curl", CURL)):
        f = tmp_path / "bin" / name
        f.write_text(body)
        f.chmod(0o755)
    return tmp_path


def run(h, node, cluster, after=None, pending=None, extra=()):
    """Une etape canary. `cluster=None` : etat Patroni illisible. Retourne (exit, appels, stderr)."""
    (h / "cluster.json").write_text(json.dumps({"members": cluster}) if cluster else "")
    if after:
        (h / "after.json").write_text(json.dumps({"members": after}))
    env = {k: v for k, v in os.environ.items() if not k.startswith("COV_CORE_")}
    env.update(H=str(h), PATH=f"{h / 'bin'}:{os.environ['PATH']}", SWITCHOVER_TIMEOUT="2",
               PRIMARY_TIMEOUT="2", ALARM_DIR=str(REPO))
    args = ["bash", str(SCRIPT), "--node", str(node), "--soak", "0", "--api-base", "http://test",
            "--gateway-key", "k"]
    if pending is not None:
        args += ["--pending", pending]
    args += list(extra)
    p = subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)
    return p.returncode, (h / "calls.log").read_text().splitlines(), p.stderr


def idx(calls, needle):
    return [i for i, c in enumerate(calls) if needle in c]


def events(calls):
    """(kind, status) des POST /api/deployments/events, dans l'ordre."""
    return [(re.search(r'"kind": "(\w+)"', c)[1], re.search(r'"status": "(\w+)"', c)[1])
            for c in calls if "/api/deployments/events" in c]


def switchovers(calls):
    return [json.loads(c.split(" ", 2)[2]) for c in calls if ":8008/switchover" in c]


def test_leader_target_switches_over_then_restarts(h):
    rc, calls, err = run(h, 4, [leader("node4"), member("node5"), member("node1", lag=10), member("node2")],
                         after=[member("node4"), leader("node5"), member("node1"), member("node2")])
    assert rc == 0, err
    assert switchovers(calls) == [{"leader": "node4", "candidate": "node5"}]
    assert idx(calls, "http://10.99.0.4:8008/switchover")  # l'API Patroni du leader (node4)
    restart = idx(calls, "start-prod-node.sh --pull 4")
    assert restart and idx(calls, ":8008/switchover")[0] < restart[0]
    assert events(calls) == [("switchover", "success"), ("canary_start", "in_progress"),
                             ("canary_promoted", "success")]


def test_replica_target_restarts_without_switchover(h):
    rc, calls, err = run(h, 2, [leader("node4"), member("node5"), member("node2")])
    assert rc == 0, err
    assert switchovers(calls) == []
    assert idx(calls, "start-prod-node.sh --pull 2")
    assert [k for k, _ in events(calls)] == ["canary_start", "canary_promoted"]


@pytest.mark.parametrize("case, cluster, posted, msg", [
    # Aucun replica sain : pas streaming, ancienne timeline, `nofailover`.
    ("no_candidate", [leader("node4"), member("node5", state="running"), member("node1", tl=289),
                      member("node2", tags={"nofailover": True})], 0, "aucun replica sain"),
    # Bascule demandee, mais node4 reste leader (pas d'after.json).
    ("timeout", [leader("node4"), member("node5")], 1, "non terminee"),
    ("unreadable", None, 0, "illisible"),
])
def test_leader_without_completed_switchover_is_not_restarted(h, case, cluster, posted, msg):
    rc, calls, err = run(h, 4, cluster)
    assert rc == 3, err  # pas pret : reporte au prochain passage (INV-167)
    assert msg in err
    assert len(switchovers(calls)) == posted
    assert not idx(calls, "start-prod-node") and not idx(calls, "compose"), calls
    assert ("canary_start", "in_progress") not in events(calls)
    if case != "unreadable":
        assert events(calls) == [("switchover", "failure")]


@pytest.mark.parametrize("replicas, pending, chosen", [
    # Un votant etcd (1, 4, 5, lus dans les .env.prod.nodeN) avant un non votant, meme mieux synchronise.
    ([member("node5", lag=5_000_000), member("node2", lag=0)], None, "node5"),
    # Entre votants : le plus petit lag.
    ([member("node5", lag=900), member("node1", lag=10)], None, "node1"),
    # Jamais un replica en retard d'une timeline.
    ([member("node5", tl=289), member("node1", lag=50)], None, "node1"),
    # Pas un noeud encore a redemarrer dans ce passage, s'il y a mieux (meme un non votant).
    ([member("node5"), member("node2")], "5", "node2"),
    # Tous a redemarrer : on en prend un quand meme (le plus petit lag).
    ([member("node5", lag=10), member("node1", lag=0)], "5 1", "node1"),
], ids=["voter-first", "lag", "timeline", "not-pending", "all-pending"])
def test_candidate_choice(h, replicas, pending, chosen):
    rc, calls, err = run(h, 4, [leader("node4"), *replicas], pending=pending,
                         after=[member("node4"), leader(chosen)])
    assert rc == 0, err
    assert switchovers(calls) == [{"leader": "node4", "candidate": chosen}]


# INV-205 : node1 (OVH) publie le tag Patroni failover_priority 2 dans /cluster ; les autres, rien (= 1).
OVH = {"tags": {"failover_priority": 2}}


@pytest.mark.parametrize("replicas, pending, chosen", [
    # OVH deja redemarre et sain : avant un votant mieux synchronise.
    ([member("node5", lag=0), member("node1", lag=900, **OVH)], None, "node1"),
    # OVH encore a redemarrer : un noeud deja a jour passe avant (pas de seconde bascule).
    ([member("node5", lag=900), member("node1", lag=0, **OVH)], "1", "node5"),
    # OVH pas sain (ancienne timeline) : jamais choisi.
    ([member("node5", lag=900), member("node1", tl=289, **OVH)], None, "node5"),
    # Tous a redemarrer : le plus prioritaire.
    ([member("node5", lag=0), member("node1", lag=900, **OVH)], "5 1", "node1"),
    # Tag illisible : priorite 1, regles d'avant (votant, puis plus petit lag).
    ([member("node5", lag=0), member("node1", lag=900, tags={"failover_priority": "x"})], None, "node5"),
], ids=["ovh-first", "ovh-pending", "ovh-unhealthy", "all-pending", "bad-tag"])
def test_candidate_prefers_the_highest_failover_priority(h, replicas, pending, chosen):
    rc, calls, err = run(h, 4, [leader("node4"), *replicas], pending=pending,
                         after=[member("node4"), leader(chosen)])
    assert rc == 0, err
    assert switchovers(calls) == [{"leader": "node4", "candidate": chosen}]


@pytest.mark.parametrize("extra, chain_end", [(("--chain-end",), True), ((), False)])
def test_chain_end_flag_marks_the_canary_promoted_event(h, extra, chain_end):
    """INV-204 : fin de chaine (email « Deploiement complet ») = `--chain-end`, passe par l'orchestrateur au
    dernier noeud de NODES_ORDER ; le canary le pose dans les details de son canary_promoted, seulement la."""
    rc, calls, err = run(h, 4, [leader("node1"), member("node4")], extra=extra)
    assert rc == 0, err
    posts = {re.search(r'"kind": "(\w+)"', c)[1]: c for c in calls if "/api/deployments/events" in c}
    assert ('"chain_end": true' in posts["canary_promoted"]) is chain_end
    assert '"chain_end"' not in posts["canary_start"]
