#!/bin/bash
# alarm-cd-orchestrate.sh — chaine canary 1 -> 5 -> 4 -> 3 -> 2 -> 7 -> 6 automatique (V1.5).
#
# Cf docs/CD_DESIGN.md §4 (ordre canary) et §8 (plan PR 9 — "promotion canary
# auto apres soak vert"). Wraps alarm-cd-canary.sh pour les 7 noeuds en sequence,
# halt immediat sur le premier echec (l'auto-rollback du noeud cible est gere
# par alarm-cd-canary.sh -> alarm-cd-rollback.sh).
#
# Tourne via timer systemd `alarm-cd-orchestrate.timer` sur OVH (node1)
# (le seul noeud qui voit les 7 cibles via le mesh WG). Le timer est livre
# **disable** par defaut — l'operateur l'active explicitement apres avoir
# valide 5 cycles canary manuels (cf §4 doc "V1.5 a activer apres 5
# deploiements clean").
#
# Idempotence + deploiement independant par site (INV-167, incident 2026-10-29) :
#   - Etat par noeud : /var/lib/alarm/cd/node<N>.digest = digest deploye avec
#     succes sur node<N> (ecrit apres son canary OK). Un noeud deja au digest
#     courant de :stable (cache local d'OVH) est saute.
#   - Les 7 noeuds au digest courant -> no-op silencieux (95 % des ticks) : ni verrou,
#     ni SSH, ni sonde /health, aucun log (tick 2 min depuis le 2026-11-09).
#   - Noeud injoignable (SSH) -> WARN, reporte au prochain passage, la chaine
#     CONTINUE avec les suivants. Un votant etcd (VOTERS, lus dans les .env.prod.nodeN) n'est redemarre que
#     si TOUS les votants repondent (quorum) ; sinon seuls les non votants sont deployes.
#   - Canary exit 3 (prerequis KO : SSH, registre/DNS injoignable depuis la cible,
#     rien n'est touche ; ou cible leader Patroni sans bascule terminee, INV-187)
#     -> reporte comme un injoignable ; un votant reporte
#     reporte aussi les votants suivants du passage.
#   - Etat global /var/lib/alarm/cd/orchestrate.state : <digest>\t<outcome>\t<ts>,
#     outcome = success (7 noeuds a jour) | partial (noeuds en attente, repris
#     au tick suivant, SANS cooldown) | failure (un canary a fail).
#   - Meme digest + outcome=failure + cooldown < 1 h -> skip (anti-boucle si
#     :stable est casse).
#   - :stable promu pendant le passage (digest du cache d'OVH change) -> nouveau
#     passage tout de suite, au plus MAX_PASSES par tick (2026-11-09).
#
# Pre-requis (cf docs/CD_DESIGN.md §3 + §4) :
#   - alarm-cd-pull.timer actif sur les 7 noeuds (pour que les images soient
#     en cache local AVANT l'orchestration).
#   - Cle SSH alarm@10.99.0.{1..7} fonctionnelle depuis OVH (un noeud
#     injoignable est reporte, il ne bloque plus les autres).
#   - GATEWAY_KEY definie via /etc/alarm/cd.env (lu par le unit systemd).
#
# Sortie :
#   exit 0  -> rien a faire, cooldown en cours, chaine complete (success) OU
#              partielle (partial : noeuds injoignables reportes au tick suivant)
#   exit 1  -> erreur de config (GATEWAY_KEY manquante, canary introuvable, aucun votant etcd lu)
#   exit 2  -> chaine canary halt (un noeud a fail/rollback) — l'event est deja
#              loggue par alarm-cd-canary.sh / alarm-cd-rollback.sh

set -euo pipefail

REGISTRY="${REGISTRY:-ghcr.io/claude-murgat}"
TAG="${TAG:-stable}"
IMAGE="${IMAGE:-alarm-backend}"
# STATE_DIR / LOCK_FILE surchargeables pour les tests (tests/unit/test_cd_orchestrate.py).
STATE_DIR="${STATE_DIR:-/var/lib/alarm/cd}"
STATE_FILE="${STATE_DIR}/orchestrate.state"
# Verrou dans STATE_DIR (cree par systemd StateDirectory=, owner alarm) et non
# dans /run/ : RuntimeDirectory= disparait a la fin du oneshot, or alarm-chaos.sh
# (INV-178) prend le meme verrou pour ne jamais tester pendant un deploiement.
LOCK_FILE="${LOCK_FILE:-${STATE_DIR}/orchestrate.lock}"
API_BASE_DEFAULT="http://10.99.0.1:8000"
API_BASE="${API_BASE:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Cooldown apres echec (rollback) : 1 h, anti-boucle si :stable cassé en boucle.
# Cf §5 doc — "hystérésis : pas de nouvelle tentative de pull :stable sur ce
# noeud pendant 1 h". Ici on porte ça au niveau orchestration (chaine entiere).
COOLDOWN_AFTER_FAIL=3600
# Image promue pendant un passage -> nouveau passage aussitot (INV-167, 2026-11-09), au plus 3 par tick.
MAX_PASSES=3
# Soak entre etapes (override possible via env). 120 s depuis le 2026-10-20 (choix proprietaire :
# ~10 min de deploiement au lieu de ~35) ; toujours un noeud a la fois, rollback auto conserve.
SOAK="${SOAK:-120}"
# Ordre canary fige (INV-167, noeud N = WireGuard 10.99.0.N depuis le 2026-12-18, INV-204) : OVH (node1,
# cloud, le moins critique) -> les non votants etcd du plus recent au plus ancien, node5 alarm-4, node4 alarm-3,
# node3 alarm-2, node2 alarm-1 (un echec n'entame pas le quorum) -> onsite-2 (node7, Celeron, maillon faible)
# -> onsite-1 (node6, i5, le plus puissant et souvent primary). Le dernier recoit --chain-end : son
# canary_promoted = fin de chaine (email « Deploiement complet », backend/app/api/deployments.py).
# Cf §4 doc — justification de l'ordre. Le leader Patroni passe avant-dernier (INV-197, plus bas).
NODES_ORDER=(1 5 4 3 2 7 6)
# Votants etcd (INV-090/204) : nodeN est votant si son .env.prod.nodeN liste nodeN= dans ETCD_INITIAL_CLUSTER
# (seule source, lue dans le depot local d'OVH). Le jour du demenagement, seuls les .env.prod.nodeN et
# NODES_ORDER changent (docs/REPLACE_ONSITE_NODE.md). Aucun votant lu -> exit 1 plus bas (sans eux, plus de garde
# de quorum).
ALARM_DIR="${ALARM_DIR:-/opt/alarm}"
VOTERS=()
for f in "$ALARM_DIR"/.env.prod.node[0-9]*; do
  n=${f##*node}
  if grep -qE "^ETCD_INITIAL_CLUSTER=(.*,)?node${n}=" "$f" 2>/dev/null; then VOTERS+=("$n"); fi
done
is_voter() { [[ " ${VOTERS[*]} " == *" $1 "* ]]; }

log() {
  # stderr seul -> systemd capture via StandardError=journal (cf unit file).
  echo "[alarm-cd-orchestrate] $*" >&2
}

# Decouvre le leader Patroni via GET /health role=primary sur les 7 IPs WG.
# POST /api/deployments/events (par canary) requiert le leader (replicas -> 503).
# Sans ce bloc, --api-base default = 10.99.0.1 = OVH souvent replica.
discover_leader() {
  local ip role
  for ip in 10.99.0.1 10.99.0.2 10.99.0.3 10.99.0.4 10.99.0.5 10.99.0.6 10.99.0.7; do
    role=$(curl -fsS --max-time 3 "http://${ip}:8000/health" 2>/dev/null \
      | python3 -c "import sys,json;print(json.load(sys.stdin).get('role',''))" 2>/dev/null \
      || echo "")
    if [[ "$role" == "primary" ]]; then
      echo "$ip"
      return 0
    fi
  done
  return 1
}

# Lit l'image actuellement en cache local sur CE noeud (OVH) — c'est le
# noeud qui pilote, donc son cache reflete ce qui a ete pulle par le timer.
get_local_digest() {
  docker image inspect "${REGISTRY}/${IMAGE}:${TAG}" \
    -f '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' 2>/dev/null \
    | sed 's/.*@//' \
    || echo ""
}

LOCAL_DIGEST=$(get_local_digest)
if [[ -z "$LOCAL_DIGEST" ]]; then
  log "Pas d'image ${IMAGE}:${TAG} en cache local — le timer pull n'a pas encore tourne (ou registry KO). Skip."
  exit 0
fi

# Noeuds a deployer = ceux dont node<N>.digest != digest courant. Un noeud
# revenu apres une absence est donc rattrape au tick suivant, meme si le
# digest n'a pas change depuis.
TODO=()
for NODE in "${NODES_ORDER[@]}"; do
  if [[ "$(cat "${STATE_DIR}/node${NODE}.digest" 2>/dev/null || true)" != "$LOCAL_DIGEST" ]]; then
    TODO+=("$NODE")
  fi
done
is_todo() { [[ " ${TODO[*]} " == *" $1 "* ]]; }

# No-op : les 7 noeuds sont deja au digest courant.
if (( ${#TODO[@]} == 0 )); then
  # Pas de log par tour (idem Q6.1 doc — 95 % des tours sont des no-op).
  exit 0
fi

# Lock exclusif : empeche deux orchestrate concurrents (systemd ne relance pas une unit encore
# active ; le verrou couvre un lancement a la main) et tout test d'alarm-chaos.sh pendant un
# deploiement (INV-178). Pris APRES le test no-op (tick 2 min depuis le 2026-11-09) : un tick
# sans travail ne lit que le cache docker et les node<N>.digest, il ne gene jamais le runner.
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "Lock $LOCK_FILE deja pris (orchestrate en cours), skip ce cycle"
  exit 0
fi

mkdir -p "$STATE_DIR"

# Lit l'historique : <digest>\t<outcome>\t<unix_ts>
LAST_DIGEST=""
LAST_OUTCOME=""
LAST_TS=0
if [[ -f "$STATE_FILE" ]]; then
  IFS=$'\t' read -r LAST_DIGEST LAST_OUTCOME LAST_TS < "$STATE_FILE" || true
fi
NOW=$(date +%s)

# Cooldown : meme digest deja tente, un canary a fail recemment. Un passage
# partial (noeuds injoignables) ne declenche PAS de cooldown.
if [[ "$LOCAL_DIGEST" == "$LAST_DIGEST" && "$LAST_OUTCOME" == "failure" ]]; then
  AGE=$((NOW - LAST_TS))
  if (( AGE < COOLDOWN_AFTER_FAIL )); then
    REMAINING=$((COOLDOWN_AFTER_FAIL - AGE))
    log "Digest $LOCAL_DIGEST a fail il y a ${AGE}s, cooldown ${REMAINING}s restant. Skip."
    exit 0
  fi
  log "Cooldown ($COOLDOWN_AFTER_FAIL s) expire, retente $LOCAL_DIGEST"
fi

log "Digest $LOCAL_DIGEST (precedent: ${LAST_DIGEST:-none}${LAST_OUTCOME:+ $LAST_OUTCOME}) — noeuds a deployer : ${TODO[*]}"

# GATEWAY_KEY obligatoire (alarm-cd-canary.sh refuse de tourner sans).
# Sourcable depuis /etc/alarm/cd.env via EnvironmentFile dans le unit.
if [[ -z "${GATEWAY_KEY:-}" ]]; then
  log "ERREUR : GATEWAY_KEY non definie. Creer /etc/alarm/cd.env avec GATEWAY_KEY=..."
  printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "failure" "$NOW" > "$STATE_FILE"
  exit 1
fi
export GATEWAY_KEY
if (( ${#VOTERS[@]} == 0 )); then
  log "ERREUR : aucun votant etcd lu dans ETCD_INITIAL_CLUSTER de ${ALARM_DIR}/.env.prod.node* : rien n'est deploye"
  printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "failure" "$NOW" > "$STATE_FILE"
  exit 1
fi

# Cherche le leader meme si API_BASE est fixe : il fixe aussi l'ordre du passage (INV-197, ci-dessous).
LEADER_IP=$(discover_leader || true)
if [[ -z "$API_BASE" ]]; then
  if [[ -n "$LEADER_IP" ]]; then
    API_BASE="http://${LEADER_IP}:8000"
    log "Leader Patroni detecte : $API_BASE"
  else
    API_BASE="$API_BASE_DEFAULT"
    log "WARN : aucun leader Patroni joignable, fallback $API_BASE (POST events risque 503)"
  fi
fi

# Leader Patroni deploye en avant-dernier (INV-197) : a son tour, les autres noeuds tournent deja la nouvelle
# image et sa bascule (INV-187) va vers l'un d'eux. Le dernier (node6) reste la fin de chaine (canary_promoted
# = deploiement complet). 2026-11-13 : OVH leader, premier, avait bascule vers onsite-1 encore sur l'ancienne image.
for i in "${!TODO[@]}"; do
  if [[ "10.99.0.${TODO[i]}" == "$LEADER_IP" ]] && (( i < ${#TODO[@]} - 2 )); then
    log "node${TODO[i]} est le leader Patroni : deploye en avant-dernier"
    TODO=("${TODO[@]:0:i}" "${TODO[@]:i+1:${#TODO[@]}-i-2}" "${TODO[i]}" "${TODO[-1]}")
    break
  fi
done

# Preflight SSH : les noeuds a deployer, plus TOUS les votants des que l'un d'eux
# est a deployer. Un noeud injoignable n'arrete plus la chaine : jusqu'au
# 2026-10-29, alarm-1/2 (alors node4/5) hors ligne 2 jours -> exit 1 a chaque tour, aucune des 4
# versions promues n'a ete deployee, sur aucun site.
DOWN=" "
VOTER_TODO=0
for NODE in "${VOTERS[@]}"; do
  if is_todo "$NODE"; then VOTER_TODO=1; fi
done
for NODE in "${NODES_ORDER[@]}"; do
  if ! is_todo "$NODE" && ! { (( VOTER_TODO )) && is_voter "$NODE"; }; then
    continue
  fi
  if ! ssh -o BatchMode=yes -o ConnectTimeout=10 \
       -o StrictHostKeyChecking=accept-new \
       "alarm@10.99.0.${NODE}" "true" 2>/dev/null; then
    DOWN+="$NODE "
  fi
done
# Quorum etcd (INV-090) : redemarrer un votant pendant qu'un autre est absent
# ne laisserait qu'un etcd sur 3 -> quorum perdu. Tous les votants ou aucun.
VOTERS_OK=1
for NODE in "${VOTERS[@]}"; do
  if [[ "$DOWN" == *" $NODE "* ]]; then VOTERS_OK=0; fi
done
if [[ "$DOWN" == " " ]]; then
  log "Preflight SSH OK"
else
  log "Preflight SSH : injoignables :${DOWN% }"
fi
if (( VOTER_TODO && ! VOTERS_OK )); then
  log "WARN : votant etcd injoignable : aucun votant (${VOTERS[*]}) redemarre ce passage (quorum etcd), seuls les non votants sont deployes"
fi

# Resolution du chemin de alarm-cd-canary.sh : meme dossier que ce script.
CANARY="${SCRIPT_DIR}/alarm-cd-canary.sh"
if [[ ! -x "$CANARY" ]]; then
  log "ERREUR : $CANARY introuvable ou non executable"
  printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "failure" "$NOW" > "$STATE_FILE"
  exit 1
fi

log "Lance la chaine canary ${TODO[*]} (soak ${SOAK}s par etape)"

# Chaine sequentielle. Noeud injoignable -> reporte (PENDING), on continue.
# Canary en echec -> halt (une image cassee ne doit pas se propager).
PENDING=()
for i in "${!TODO[@]}"; do
  NODE=${TODO[$i]}
  if [[ "$DOWN" == *" $NODE "* ]]; then
    log "WARN : node${NODE} injoignable : reporte au prochain passage"
    PENDING+=("$NODE")
    continue
  fi
  if is_voter "$NODE" && (( ! VOTERS_OK )); then
    log "WARN : node${NODE} (votant) reporte au prochain passage : un votant etcd est injoignable ou pas pret"
    PENDING+=("$NODE")
    continue
  fi
  log "--- Etape canary node${NODE} ---"
  # `--api-base` et `--gateway-key` heritage explicite pour eviter qu'un
  # changement d'env entre les etapes ne casse les POST events. GATEWAY_KEY
  # vient de /etc/alarm/cd.env via le unit systemd.
  #
  # On capture l'exit code via `cmd || rc=$?` (et non `if ! cmd; then $?`)
  # parce que `$?` apres `if !` est le code apres negation (toujours 0 sur la
  # branche fail), pas l'exit code reel du canary. set -e desactive ici par
  # `|| true` indirect via `rc=$?` — on traite l'erreur explicitement.
  #
  # --pending / --voters (INV-187) : si node<N> est le leader Patroni, le canary le fait
  # basculer vers un replica sain, de preference pas un noeud encore a redemarrer dans ce
  # passage (sinon seconde bascule), puis OVH node1 (failover_priority, INV-205), puis un votant etcd.
  # Les noeuds deja reportes tournent encore l'ancienne image : comptes aussi (INV-197).
  OLD_IMAGE=("${PENDING[@]}" "${TODO[@]:i+1}")
  CHAIN_END=()  # INV-204 : fin de chaine = dernier noeud de NODES_ORDER (email « Deploiement complet »)
  if [[ "$NODE" == "${NODES_ORDER[-1]}" ]]; then CHAIN_END=(--chain-end); fi
  rc=0
  "$CANARY" \
    --node "$NODE" \
    --soak "$SOAK" \
    --api-base "$API_BASE" \
    --gateway-key "$GATEWAY_KEY" \
    --pending "${OLD_IMAGE[*]}" \
    --voters "${VOTERS[*]}" "${CHAIN_END[@]}" || rc=$?
  if (( rc == 3 )); then
    # Prerequis du canary KO (SSH, registre/DNS injoignable depuis la cible), rien n'est touche :
    # pas une image cassee, on reporte (2026-11-02 : alarm-1 en 4G sans DNS bloquait Izeron 1 h).
    log "WARN : node${NODE} pas pret : reporte au prochain passage"
    PENDING+=("$NODE")
    # Un votant pas pret est peut-etre tombe depuis le preflight : aucun autre votant (INV-090).
    if is_voter "$NODE"; then VOTERS_OK=0; fi
    continue
  fi
  if (( rc != 0 )); then
    log "ERREUR : canary node${NODE} a fail (exit $rc). Halt chaine."
    log "  -> les noeuds restants de ${TODO[*]} (apres node${NODE}) NE sont PAS updates."
    log "  -> consulter deployment_events pour le detail (rollback ou abort deja loggue)."
    printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "failure" "$NOW" > "$STATE_FILE"
    exit 2
  fi
  printf '%s\n' "$LOCAL_DIGEST" > "${STATE_DIR}/node${NODE}.digest"
  log "Etape canary node${NODE} OK"
done

if (( ${#PENDING[@]} > 0 )); then
  log "Chaine canary partielle : $LOCAL_DIGEST deploye, en attente : ${PENDING[*]} (repris au prochain passage, sans cooldown)"
  printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "partial" "$NOW" > "$STATE_FILE"
else
  log "Chaine canary complete : $LOCAL_DIGEST deploye sur les 7 noeuds"
  printf '%s\t%s\t%s\n' "$LOCAL_DIGEST" "success" "$NOW" > "$STATE_FILE"
fi

# Le digest est fige au debut du passage, mais chaque canary deploie le :stable le plus recent de sa
# cible : les noeuds deja passes gardent l'ancienne image. Nouveau passage tout de suite (le canary d'un
# noeud deja a jour sort aussitot, sans bascule ni soak). Le verrou est repris par le passage suivant.
NEW_DIGEST=$(get_local_digest)
if [[ -n "$NEW_DIGEST" && "$NEW_DIGEST" != "$LOCAL_DIGEST" ]]; then
  PASS=${CD_PASS:-1}
  if (( PASS < MAX_PASSES )); then
    log "Nouvelle image promue pendant le passage ($NEW_DIGEST) : nouveau passage tout de suite"
    export CD_PASS=$((PASS + 1))
    exec "$BASH" "${BASH_SOURCE[0]}" "$@"
  fi
  log "Nouvelle image promue pendant le passage ($NEW_DIGEST) : ${MAX_PASSES} passages faits, repris au prochain tick"
fi
exit 0
