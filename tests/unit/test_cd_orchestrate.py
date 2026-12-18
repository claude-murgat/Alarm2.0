"""INV-167 : l'orchestrateur CD deploie chaque site independamment.

Incident 2026-10-29 : alarm-1/alarm-2 (Beaufort, non votants) hors ligne ~2 jours. Le preflight SSH
de `alarm-cd-orchestrate.sh` faisait `exit 1` sur alarm-1 : aucun deploiement de prod, sur
aucun site, pendant 2 jours (4 versions jamais deployees), plus 1 h de cooldown a chaque fois.

Le vrai script tourne (copie dans un dossier temporaire, a cote d'un faux `alarm-cd-canary.sh`
resolu via son SCRIPT_DIR) contre de faux `docker` / `ssh` (PATH) qui journalisent leurs appels.

Renumerotation du 2026-12-18 (INV-204) : noeud N = 10.99.0.N. Etat final du jour du demenagement (INV-090) :
5 noeuds, ordre `1 5 4 3 2` (OVH, alarm-4, alarm-3, alarm-2, alarm-1 ; onsite-1/2 = node6/node7 retires), votants
node1, node4, node5 (OVH, Izeron) lus dans ETCD_INITIAL_CLUSTER des vrais `.env.prod.nodeN` du depot (ALARM_DIR).
Beaufort = node2, node3 (non votants) ; fin de chaine = node2.
"""
import fcntl
import os
import pathlib
import subprocess
import time

import pytest

# no_mutation : lance le vrai script bash, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "alarm-cd-orchestrate.sh"
IP = {n: f"10.99.0.{n}" for n in range(1, 6)}  # INV-204 : noeud N = 10.99.0.N ; 5 noeuds (jour du demenagement)
DIGEST = "sha256:" + "b" * 64

DOCKER = '#!/usr/bin/env bash\necho "ghcr.io/claude-murgat/alarm-backend@$(cat "$H/digest")"\n'
SSH = r"""#!/usr/bin/env bash
for a in "$@"; do case "$a" in alarm@*) ip=${a#alarm@} ;; esac; done
echo "$ip" >> "$H/ssh.log"
case " $(cat "$H/down" 2>/dev/null) " in *" $ip "*) exit 255 ;; esac
"""
# Decouverte du leader Patroni (GET /health des 5 noeuds) : journalisee ; seule l'IP de `primary` repond.
CURL = r"""#!/usr/bin/env bash
echo "$*" >> "$H/curl.log"
p=$(cat "$H/primary" 2>/dev/null)
[[ -n "$p" && "$*" == *"//$p:8000/health"* ]] && echo '{"role": "primary", "cluster_writable": true}' && exit 0
exit 7
"""
CANARY = r"""#!/usr/bin/env bash
echo "$2" >> "$H/canary.log"
printf '%s\n' "$@" > "$H/args.$2"
case " $(cat "$H/fail" 2>/dev/null) " in *" $2 "*) exit 2 ;; esac
case " $(cat "$H/unready" 2>/dev/null) " in *" $2 "*) exit 3 ;; esac  # prerequis KO, rien touche
# :stable promu pendant ce canary (nouveau digest unique, cache d'OVH mis a jour) ; une ligne = une promotion
if grep -qx "$2" "$H/promote" 2>/dev/null; then
  printf 'sha256:%064d\n' "$(wc -l < "$H/canary.log")" > "$H/digest"
  sed -i "0,/^$2\$/{//d}" "$H/promote"
fi
"""


@pytest.fixture
def cd(tmp_path):
    for d in ("bin", "cd", "state"):
        (tmp_path / d).mkdir()
    for name, body, where in (("docker", DOCKER, "bin"), ("ssh", SSH, "bin"), ("curl", CURL, "bin"),
                              ("alarm-cd-canary.sh", CANARY, "cd"),
                              ("alarm-cd-orchestrate.sh", SCRIPT.read_text(), "cd")):
        f = tmp_path / where / name
        f.write_text(body)
        f.chmod(0o755)
    (tmp_path / "digest").write_text(DIGEST)
    return tmp_path


def run(h, down=(), fail=(), default_lock=False, unready=(), promote=(), api_base="http://test", primary=None,
        alarm_dir=REPO):
    """Un tick du timer. Retourne (exit code, noeuds passes au canary, stderr)."""
    (h / "primary").write_text(IP[primary] if primary else "")
    (h / "down").write_text(" ".join(IP[n] for n in down))
    (h / "fail").write_text(" ".join(map(str, fail)))
    (h / "unready").write_text(" ".join(map(str, unready)))
    (h / "promote").write_text("".join(f"{n}\n" for n in promote))
    (h / "canary.log").write_text("")
    env = {**os.environ, "H": str(h), "PATH": f"{h / 'bin'}:{os.environ['PATH']}",
           "STATE_DIR": str(h / "state"), "LOCK_FILE": str(h / "lock"),
           "API_BASE": api_base, "GATEWAY_KEY": "k", "SOAK": "0", "ALARM_DIR": str(alarm_dir)}
    if api_base is None:  # cas de prod sans API_BASE dans /etc/alarm/cd.env : decouverte du leader
        del env["API_BASE"]
    if default_lock:  # chemin par defaut du script, celui que prend aussi alarm-chaos.sh
        del env["LOCK_FILE"]
    p = subprocess.run(["bash", str(h / "cd" / "alarm-cd-orchestrate.sh")], env=env,
                       capture_output=True, text=True, timeout=30)
    return p.returncode, [int(n) for n in (h / "canary.log").read_text().split()], p.stderr


def outcome(h):
    return (h / "state" / "orchestrate.state").read_text().split("\t")[1]


def at_digest(h):
    return sorted(n for n in IP if (h / "state" / f"node{n}.digest").exists()
                  and (h / "state" / f"node{n}.digest").read_text().strip() == DIGEST)


def test_beaufort_down_does_not_block_other_sites_then_catches_up(cd):
    rc, deployed, err = run(cd, down=(2, 3))
    assert rc == 0, err
    assert deployed == [1, 5, 4]
    assert outcome(cd) == "partial"
    assert at_digest(cd) == [1, 4, 5]
    assert "node2 injoignable : reporte au prochain passage" in err

    # Tick suivant, Beaufort revenu : seuls 3 et 2, tout de suite (pas de cooldown).
    rc, deployed, err = run(cd)
    assert rc == 0, err
    assert deployed == [3, 2]
    assert outcome(cd) == "success"
    assert at_digest(cd) == [1, 2, 3, 4, 5]


def test_first_pass_deploys_the_5_nodes_and_never_onsite_1_2(cd):
    """Jour du demenagement (INV-090) : onsite-1/2 (node6/node7) retires, jamais sondes ni deployes
    (aucun node6.digest / node7.digest)."""
    rc, deployed, err = run(cd)
    assert (rc, deployed) == (0, [1, 5, 4, 3, 2]), err
    assert outcome(cd) == "success"
    assert not {"10.99.0.6", "10.99.0.7"} & set((cd / "ssh.log").read_text().split())


@pytest.mark.parametrize("voter", [1, 4, 5])
def test_voter_down_no_voter_restarted_non_voters_deployed(cd, voter):
    rc, deployed, err = run(cd, down=(voter,))
    assert rc == 0, err
    assert deployed == [3, 2]
    assert outcome(cd) == "partial"
    assert "quorum" in err


def test_voter_at_digest_but_unreachable_blocks_the_other_voters(cd):
    """Le preflight couvre TOUS les votants des qu'un votant est a deployer, meme ceux deja a jour : alarm-4
    (node5) injoignable, alarm-3 (node4) n'est pas redemarre (2 etcd sur 3 seulement)."""
    for n in IP:
        (cd / "state" / f"node{n}.digest").write_text(DIGEST if n != 4 else "sha256:old")
    rc, deployed, err = run(cd, down=(5,))
    assert (rc, deployed) == (0, []), err
    assert outcome(cd) == "partial"
    assert "quorum" in err


def test_canary_failure_halts_chain_and_cooldown_holds(cd):
    rc, deployed, _ = run(cd, fail=(1,))
    assert rc == 2
    assert deployed == [1]
    assert outcome(cd) == "failure"
    assert at_digest(cd) == []

    rc, deployed, err = run(cd)
    assert (rc, deployed) == (0, [])
    assert "cooldown" in err

    # Cooldown (1 h) expire : la chaine est retentee.
    (cd / "state" / "orchestrate.state").write_text(f"{DIGEST}\tfailure\t{int(time.time()) - 3601}\n")
    rc, deployed, err = run(cd)
    assert (rc, deployed) == (0, ORDER), err
    assert outcome(cd) == "success"


def test_all_nodes_at_digest_nothing_done(cd):
    for n in IP:
        (cd / "state" / f"node{n}.digest").write_text(DIGEST + "\n")
    rc, deployed, err = run(cd)
    assert (rc, deployed, err) == (0, [], "")
    assert not (cd / "ssh.log").exists()


def at_current_digest(h):
    for n in IP:
        (h / "state" / f"node{n}.digest").write_text(DIGEST + "\n")


def test_no_op_tick_is_silent_and_cheap_without_api_base(cd):
    """Tick toutes les 2 min (2026-11-09) : rien a faire -> aucun log, ni SSH, ni sonde /health."""
    at_current_digest(cd)
    rc, deployed, err = run(cd, api_base=None)
    assert (rc, deployed, err) == (0, [], "")
    assert not (cd / "ssh.log").exists()
    assert not (cd / "curl.log").exists()


def test_no_op_tick_leaves_the_lock_to_the_chaos_runner(cd):
    """INV-178 : rien a deployer -> le tick ne touche pas au verrou partage, donc rien a dire si
    alarm-chaos.sh le tient (avant : « Lock ... deja pris » toutes les 2 min pendant une panne)."""
    at_current_digest(cd)
    with open(cd / "state" / "orchestrate.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, deployed, err = run(cd, default_lock=True)
    assert (rc, deployed, err) == (0, [], "")


def test_deploy_tick_discovers_the_leader_only_when_there_is_work(cd):
    rc, deployed, err = run(cd, api_base=None)
    assert (rc, deployed) == (0, ORDER), err
    assert "aucun leader Patroni joignable" in err  # faux curl : aucun /health ne repond


def test_orchestrator_timer_ticks_every_2_min():
    """INV-167 : tick 2 min (15 min jusqu'au 2026-11-09), gigue 30 s au plus."""
    timer = (SCRIPT.parents[1] / "infra" / "onsite" / "systemd" / "alarm-cd-orchestrate.timer").read_text()
    lines = {line.strip() for line in timer.splitlines()}
    assert {"OnUnitActiveSec=2min", "RandomizedDelaySec=30s"} <= lines


def test_node_behind_caught_up_even_if_digest_unchanged_since_success(cd):
    for n in IP:
        (cd / "state" / f"node{n}.digest").write_text(DIGEST if n != 2 else "sha256:old")
    (cd / "state" / "orchestrate.state").write_text(f"{DIGEST}\tsuccess\t{int(time.time())}\n")
    rc, deployed, err = run(cd)
    assert (rc, deployed) == (0, [2]), err
    assert outcome(cd) == "success"


def test_skips_while_chaos_runner_holds_the_default_lock(cd):
    """INV-178 : alarm-chaos.sh tient ${STATE_DIR}/orchestrate.lock pendant une panne controlee
    (test_alarm_chaos.py prouve qu'il prend ce chemin par defaut) : aucun deploiement."""
    with open(cd / "state" / "orchestrate.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, deployed, err = run(cd, default_lock=True)
    assert (rc, deployed) == (0, []), err
    assert "deja pris" in err and "skip ce cycle" in err
    assert not (cd / "ssh.log").exists()


def test_unready_beaufort_node_is_deferred_without_halting_izeron(cd):
    """2026-11-02 : alarm-1 sur sa 4G de secours, DNS mort, registre illisible -> canary exit 3. Ici alarm-2
    (node3), avant-dernier : alarm-1 (node2) deploye quand meme."""
    rc, deployed, err = run(cd, unready=(3,))
    assert rc == 0, err
    assert deployed == ORDER  # 3 tente, reporte ; 2 deploye quand meme
    assert outcome(cd) == "partial"
    assert at_digest(cd) == [1, 2, 4, 5]
    assert "node3 pas pret : reporte au prochain passage" in err

    rc, deployed, err = run(cd)  # pas de cooldown : node3 repris au tick suivant
    assert (rc, deployed) == (0, [3]), err
    assert outcome(cd) == "success"


def test_unready_voter_defers_the_following_voters(cd):
    """Un votant pas pret est peut-etre tombe : redemarrer un autre votant perdrait le quorum."""
    rc, deployed, err = run(cd, unready=(1,))
    assert rc == 0, err
    assert deployed == [1, 3, 2]  # 5 et 4 (votants) reportes sans etre touches
    assert outcome(cd) == "partial"
    assert at_digest(cd) == [2, 3]
    assert "node5 (votant) reporte" in err

    rc, deployed, err = run(cd)
    assert (rc, deployed) == (0, [1, 5, 4]), err
    assert outcome(cd) == "success"


def test_canary_told_the_nodes_still_to_restart_and_the_voters(cd):
    """INV-187 : cible leader Patroni -> le canary bascule d'abord vers un replica sain, de preference
    pas un noeud encore a redemarrer dans ce passage, puis un votant etcd."""
    rc, deployed, err = run(cd)
    assert rc == 0, err
    args = {n: (cd / f"args.{n}").read_text().split("\n") for n in deployed}

    def opt(n, name):
        return args[n][args[n].index(name) + 1]

    assert [opt(n, "--pending") for n in deployed] == ["5 4 3 2", "4 3 2", "3 2", "2", ""]
    assert {opt(n, "--voters") for n in deployed} == {"1 4 5"}  # INV-204 : lus dans les .env.prod.nodeN
    # INV-204 : fin de chaine = dernier noeud de NODES_ORDER (node2 depuis le jour du demenagement), seul a
    # recevoir --chain-end.
    assert [n for n in deployed if "--chain-end" in args[n]] == [2]


ORDER = [1, 5, 4, 3, 2]


def test_voters_read_from_etcd_initial_cluster_of_the_env_files(cd, tmp_path):
    """INV-204 : seule source des votants, ETCD_INITIAL_CLUSTER du .env.prod.nodeN de chaque noeud."""
    d = tmp_path / "alarm"
    d.mkdir()
    for n in IP:
        (d / f".env.prod.node{n}").write_text((REPO / f".env.prod.node{n}").read_text())
    f = d / ".env.prod.node2"
    f.write_text(f.read_text().replace("ETCD_INITIAL_CLUSTER=", "ETCD_INITIAL_CLUSTER=node2=http://10.99.0.2:2380,"))
    rc, deployed, err = run(cd, alarm_dir=d)
    assert (rc, deployed) == (0, ORDER), err
    args = (cd / "args.5").read_text().split("\n")
    assert args[args.index("--voters") + 1] == "1 2 4 5"


def test_no_voter_readable_nothing_deployed(cd, tmp_path):
    """INV-204 : ETCD_INITIAL_CLUSTER illisible -> exit 1, aucun canary (sans votants, plus de garde de quorum)."""
    rc, deployed, err = run(cd, alarm_dir=tmp_path / "absent")
    assert (rc, deployed) == (1, [])
    assert "aucun votant etcd" in err
    assert outcome(cd) == "failure"


def test_image_promoted_during_a_pass_triggers_a_new_pass_right_away(cd):
    """2026-11-09 : 1.9.3 promue a 08:25Z pendant un passage commence a 08:20Z ; OVH, alarm-4 et
    alarm-3 sont restes un passage de plus sur l'ancienne version. Promotion au canary node4 (3e appel)."""
    rc, deployed, err = run(cd, promote=(4,))
    assert rc == 0, err
    assert deployed == ORDER + ORDER  # 2e passage : le vrai canary sort aussitot sur un noeud deja a jour
    new = (cd / "digest").read_text().strip()
    assert new != DIGEST
    assert all((cd / "state" / f"node{n}.digest").read_text().strip() == new for n in IP)
    assert (cd / "state" / "orchestrate.state").read_text().split("\t")[:2] == [new, "success"]
    assert f"nouvelle image promue pendant le passage ({new}) : nouveau passage tout de suite" in err.lower()


def test_new_pass_bounded_to_three_per_tick(cd):
    """Garde-fou : une image promue a chaque passage (node2 = dernier canary) -> 3 passages, puis le tick suivant."""
    rc, deployed, err = run(cd, promote=(2, 2, 2, 2))
    assert rc == 0, err
    assert deployed == ORDER * 3
    assert "3 passages faits, repris au prochain tick" in err


def pending_of(h, node):
    args = (h / f"args.{node}").read_text().split("\n")
    return args[args.index("--pending") + 1]


@pytest.mark.parametrize("primary, order", [(1, [5, 4, 3, 1, 2]), (4, [1, 5, 3, 4, 2]), (3, ORDER), (2, ORDER),
                                            (None, ORDER)])
def test_patroni_leader_deployed_next_to_last(cd, primary, order):
    """INV-197 : 2026-11-13, OVH leader et premier du passage -> sa bascule (INV-187) ne pouvait aller que
    vers un noeud encore sur l'ancienne image (onsite-1), dont le backend n'est jamais devenu primary. Le leader
    passe avant-dernier : node2 (alarm-1, dernier depuis le jour du demenagement) reste la fin de chaine, sa
    bascule va vers un noeud deja a jour."""
    rc, deployed, err = run(cd, primary=primary)
    assert (rc, deployed) == (0, order), err
    if primary == 1:
        assert pending_of(cd, 1) == "2"
        assert "--chain-end" in (cd / "args.2").read_text().split("\n")
        assert "--chain-end" not in (cd / "args.1").read_text().split("\n")


def test_deferred_node_still_counts_as_old_image_for_the_next_canaries(cd):
    """INV-197 : un noeud reporte (pas pret, injoignable) tourne encore l'ancienne image : pas un candidat prefere."""
    # node3 (non votant) : un votant reporte reporterait aussi les votants suivants (INV-167).
    rc, deployed, err = run(cd, unready=(3,))
    assert rc == 0, err
    assert pending_of(cd, 2) == "3"
