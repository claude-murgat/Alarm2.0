# Design — Continuous Deployment V1 (Phase 3)

> **Statut** : design proposal, pas implémenté. Sortie d'une session du 2026-05-09.
> **Sources lues** : `docs/PROVISIONING_ONSITE.md`, `docs/AI_STRATEGY.md`, `infra/onsite/peers.md`,
> `docker-compose.yml` + `.env.prod.node{1,2,3}` + `scripts/start-prod-node.sh` (PR #51 mergée 2026-05-09),
> `.github/ai-bot/README.md`, `.github/workflows/{pr,ai-bot,tier4-failback}.yml`,
> `tests/INVARIANTS.md`, `android/INVARIANTS.md`.
>
> **Successeur** : Phase 4 CD V2 (auto-fix prod par bot IA après ≥10 PRs propres). Hors scope ici.
>
> **Renumérotation du 2026-12-18** : nœud N = WireGuard `10.99.0.N` (nom Patroni/etcd, projet compose
> `-p nodeN`, `.env.prod.nodeN`). Les machines, leurs IP LAN, leurs adresses façade `wg1` et leurs clés
> WireGuard ne changent pas.
>
> | Nœud | WireGuard | Machine | Lieu | etcd | Avant le 2026-12-18 |
> |---|---|---|---|---|---|
> | node1 | `10.99.0.1` | OVH (`51.210.105.102`) | OVH | voteur | node3 (« NODE3 »), `.1` |
> | node2 | `10.99.0.2` | alarm-1 | Beaufort | non votant | node4, `.4` |
> | node3 | `10.99.0.3` | alarm-2 | Beaufort | non votant | node5, `.5` |
> | node4 | `10.99.0.4` | alarm-3 | Izeron (à Beaufort jusqu'au déménagement) | non votant | node6, `.6` |
> | node5 | `10.99.0.5` | alarm-4 | Izeron (idem) | non votant | node7, `.7` |
> | node6 | `10.99.0.6` | onsite-1 | Izeron, « Legacy » | voteur | node1, `.2` |
> | node7 | `10.99.0.7` | onsite-2 | Izeron, « Legacy » | voteur | node2, `.3` |
>
> Le rôle de voteur ne se déduit plus du numéro : nœud N est voteur si et seulement si son
> `.env.prod.nodeN` cite `nodeN=` dans `ETCD_INITIAL_CLUSTER` (seule source, lue par `start-prod-node.sh`,
> `alarm-cd-orchestrate.sh`, `alarm-cd-canary.sh` et `alarm-cd-rollback.sh`). La machine OVH n'est plus
> appelée « NODE3 » : « OVH (node1) ». Les passages datés d'avant le 2026-12-18 (incidents, historique)
> gardent l'ancienne numérotation.
> Le design V1 (§0 à §3, §7, §11, mai 2026, 3 nœuds) garde aussi la numérotation de l'époque.

---

## 0. Contexte, contraintes, TL;DR

### Topologie cible (cf §22bis du provisioning)

```
                  Internet
                     │
           ┌─────────┼──────────┐
           │         │          │
       OVH cloud     NAT site (31.204.85.180)
       OVH OPNsense   │          │
       (10.99.0.1)    │          │
                  ┌───┴────┐ ┌───┴────┐
                  │onsite-1│ │onsite-2│
                  │10.99.0.2│ │10.99.0.3│
                  │i5 8 Go  │ │Cel 4 Go │
                  └─────────┘ └─────────┘
                  Mesh Wireguard 10.99.0.0/24 (3-way OK)
                  RTT LAN < 1 ms, vers OVH 16.6 ms
```

Chaque nœud lance la **même stack** : etcd + patroni + backend FastAPI (+ mailhog désactivé en prod).
Le cluster Patroni (3 etcd, 3 Patroni, 3 backends) **n'a jamais encore été démarré en prod**.
Le `start-prod-node.sh <1|2|3>` fait `docker compose up --build -d` — donc rebuild local sur chaque nœud
à chaque déploiement. Pas de CD aujourd'hui.

### Invariants critiques à ne pas casser

Sélection en lecture de `tests/INVARIANTS.md` + `android/INVARIANTS.md` qui contraignent **directement** le design CD :

| ID | Catalogue | Contrainte sur le déploiement |
|---|---|---|
| INV-090 [C] | backend | Toujours **exactement 1 primary** Patroni → ne jamais perdre 2 etcd simultanément (perte quorum) |
| INV-091 [C] | backend | Failover < 60 s — un primary stoppé est tolérable si la bascule est rapide |
| INV-085 [C] 🐛 | backend | Perte quorum cluster → email direction technique. Un déploiement maladroit qui perd le quorum déclenche un email opérationnel ; à éviter |
| INV-076 [C] ❌ | backend | `ENABLE_TEST_ENDPOINTS=false` en prod : la promotion `:stable` doit garantir que cette variable est bien `false` dans l'image qu'on promeut (ou plutôt dans le `.env.prod.nodeX`, qui est OK aujourd'hui — mais à valider à chaque promo) |
| INV-094 [M] | backend | Persistance après restart : volumes `pg_data` et `etcd_data` doivent être préservés (le `docker compose down -v` est interdit pendant un déploiement — uniquement `up -d` sur l'image qui a changé) |
| INV-ANDROID-308 [C] | android | Perte heartbeat HTTP **+ absence de SMS `[ALARME-MURGAT-PING]` pendant 5 min** → sonnerie locale chez le pos 1 d'astreinte. **Conséquence directe** : à tout moment du déploiement, **au moins 1 backend doit pouvoir émettre un heartbeat OK ou un SMS PING** (cf INV-067 côté back). Une fenêtre courte (≤ quelques secondes) où les 3 backends sont down est tolérable ; un déploiement qui couperait les 3 simultanément > 5 min déclencherait la sonnerie. Cf aussi INV-ANDROID-302-LEGACY (ancienne règle 2 min basée sur callbacks réseau natifs, abandonnée — non fiable sur Crosscall Core-M6). |
| INV-ANDROID-400 [C] | android | 3 échecs polling consécutifs (~9 s à 3 s polling) → `switchToNextUrl()`. Ce design **fonctionne avec un déploiement séquentiel** un nœud à la fois |
| INV-ANDROID-402 [C] | android | Rotation circulaire sur 3 URLs (primary + 2 fallbacks). Le client tolère parfaitement qu'1/3 backends soit down |

**Conclusion stratégique** : déploiement séquentiel obligatoire, **un nœud à la fois**. Jamais 2 nœuds en cours d'update simultanément (quorum etcd ET disponibilité backend pour les apps).

### Hors scope V1

- Reboot OS coordonné (déjà documenté §19 du provisioning, à instrumenter en parallèle).
- Migration de schéma DB (Alembic ou autre) — sera traitée séparément ; le CD V1 suppose des images backwards-compatibles sur le schéma.
  - **Conséquence pratique (2026-10-22, INV-151)** : une colonne ajoutée à une table existante **et lue par le code** se livre en **deux déploiements** : d'abord la migration seule (l'ancien code ignore la colonne), puis le code qui la lit. En un seul déploiement, le premier nœud du canary (OVH, alors node3, replica) lirait une colonne que le leader n'a pas encore créée (migration jouée au boot du leader, base en lecture seule sur replica) → 500 sur toutes les requêtes de la table jusqu'à la mise à jour du leader.
  - **Les migrations se jouent au boot ET à chaque promotion leader (INV-152, 2026-10-22)**. Avant, seulement au boot : le canary relançant aussi Patroni, le leader change pendant le déploiement et chaque backend démarre en replica → la migration de #253 n'a été jouée par **aucun** nœud. Vérifier la présence d'une nouvelle colonne en prod avant de livrer le code qui la lit.
- Déploiement de l'app Android (release Play Store reste manuel, hors topologie cluster).
- Auto-fix prod par bot IA (Phase 4).
- Multi-arch arm64 (Raspberry Pi pas dans la roadmap V1).

### TL;DR

| Sujet | Recommandation |
|---|---|
| **Build** | GHCR (`ghcr.io/claude-murgat/alarm-{backend,patroni}`), images x86_64, tag `:sha-<short>` à chaque push master |
| **Promotion** | Manuelle V1, `workflow_dispatch` avec input `sha`, prérequis : tier 1+2+3 verts + tier 1.5 mutation 100% + ≥ 24 h depuis le merge |
| **Pull** | Systemd timer **5 min** par nœud, comparaison digest distant `:stable`. Pull-only (le restart est une étape séparée et coordonnée) |
| **Canary** | OVH (node1) → alarm-4 → alarm-3 → alarm-2 → alarm-1 (§4, 5 nœuds depuis le jour du déménagement ; 7 avant, onsite-2 → onsite-1 en dernier ; 3 en V1), soak **2 min** entre chaque (10 min jusqu'au 2026-10-20, réduit à la demande du propriétaire : ~10 min de déploiement au lieu de ~35) + healthcheck `/health` + replication lag `< 100 ms` + pas de churn leader Patroni |
| **Rollback** | Auto si `/health` 503 × 3 / 60 s OU restart-loop OU lag > 30 s. Garde **K=5** digests précédents par nœud, revert via `docker tag <prev-digest> alarm-backend:stable` puis `up -d` |
| **Observabilité** | Table Postgres `deployment_events` (réplication native), email à `direction_technique@charlesmurgat.com` sur rollback ou promo `:stable`. Pas de Grafana V1 |
| **Bot IA — mode normal** | Bot ne promeut pas `:stable`. Frontière de blast-radius pour les fix non-urgents |
| **Bot IA — mode urgence** | **Auto-promo activée si le service est mesurablement cassé** (cf §7). Filet de sécurité = suite de tests (tier 1.5 mutation 100 % bloquant). Fallback ultime = opérateur de garde appelle l'admin hors-bande |

---

## 1. Build des images

### Recommandation

**Registry** : **GHCR** (`ghcr.io/claude-murgat/alarm-backend`, `…/alarm-patroni`).
**Tags publiés** :
- `:sha-<short>` (7 caractères) sur **chaque push master**, traçabilité 1:1 avec le commit
- `:stable` (mutable, pointé par promotion manuelle, cf §2)
- `:rollback-<short>` (mutable, mis en place par l'auto-rollback, cf §5)

**Trigger** : workflow `.github/workflows/build.yml` déclenché sur :
- `push: branches: [master]` → build + push `:sha-<short>`
- `workflow_dispatch` avec `sha` → idempotent (re-build d'un sha existant si re-tag souhaité)

Pas de build sur PR (les images preview ne servent pas à grand-chose tant qu'on n'a pas de staging).

**Architecture** : x86_64 only, mais utiliser `docker buildx` dès le départ pour pouvoir ajouter `linux/arm64` plus tard sans changer le workflow.

**Services à builder** : `backend` (`./backend/Dockerfile`) + `patroni` (`./Dockerfile.patroni`). `etcd` et `mailhog` restent des images upstream pinnées dans `docker-compose.yml` (`quay.io/coreos/etcd:v3.5.17`, `mailhog/mailhog:latest` — à pinner sur un digest avant le passage en prod).

### Alternatives considérées

- **Docker Hub** : limites de pull anonymous (100/6h par IP) gênent les nœuds derrière le NAT site. Compte authentifié possible mais ajoute un secret. **Rejeté**.
- **Self-hosted registry sur OVH (75 Go libres)** : control total, latence faible pour onsite via WG, mais SPOF (OVH down = pas de pull → CD bloqué jusqu'à remise en route). À reconsidérer en V2 si on veut une indépendance vis-à-vis de GitHub. **Différé**.
- **Build local sur chaque nœud (statu quo)** : marche, mais (a) build sur Celeron 2c onsite-2 est lent, (b) 3 builds en série multiplient le risque qu'un échoue à mi-chemin et laisse le cluster désynchronisé. **Rejeté**.
- **Tag `:latest`** : ambigu (pointe sur quoi ? `:stable` ? le dernier sha ?). **Rejeté** — ne pas le publier du tout pour forcer l'explicit.
- **Tag `:semver`** : pas de release process formel pour l'instant, on push 5-10 commits par jour. **Différé** ; on pourra ajouter plus tard sans casser le `:sha-<short>`.

### Questions ouvertes

- **Q1.1** Visibility GHCR : public ou privé ? Le repo source est public, donc public est cohérent et évite les `imagePullSecrets`. À confirmer avec l'utilisateur — y a-t-il un secret/token dans l'image backend qui ne devrait pas être lisible par le monde ? (Vérification rapide : `firebase-service-account.json` est mounted depuis le host, **pas dans l'image** ; OK pour public.)
- **Q1.2** Retention GHCR : combien de `:sha-<short>` garder ? GHCR ne purge pas auto. Proposition : garder les 50 derniers + tous ceux qui ont jamais été `:stable`. À automatiser via un workflow nightly de cleanup.
- **Q1.3** Dockerfile.patroni utilise-t-il `apt`-pinning ou non ? À auditer pour garantir des builds reproductibles (sinon un même `:sha-<short>` rebuild peut produire un binaire différent).
- **Q1.4** Doit-on signer les images (`cosign` + GitHub OIDC) dès V1, ou différer en V2 ? Coût marginal en CI, gain : impossible pour un attaquant de pousser une fausse image avec le bon tag.

---

## 2. Modèle de promotion `:stable`

### Recommandation (V1.6, depuis 2026-05-28)

**Automatique** via trigger `workflow_run` du workflow `.github/workflows/cd-promote-stable.yml` :

- Se déclenche dès que le workflow **CI** termine en succès sur `master`
- Vérifie aussi **CD Build** et **CD Install Smoke** verts sur le même sha (wait 5 min max)
- Re-tag atomique sur GHCR : `docker buildx imagetools create -t .../alarm-backend:stable .../alarm-backend:sha-<short>` (idem patroni)
- `concurrency: cd-promote-stable, cancel-in-progress: false` : promos sérialisées, aucun sha qui passe CI n'est sauté

**Prérequis vérifiés par le workflow avant la promo** :

1. ✅ CI verte sur master @ sha (garanti par le trigger `workflow_run`), **ou** PR déjà testée sur le même arbre (job `decide`, ci-dessous)
2. ✅ CD Build + CD Install Smoke verts sur le même sha (poll 5 min max)
3. ✅ Le sha existe sur master (paranoia)
4. ✅ Pas de revert de ce sha dans `git log master`
5. ✅ Images `:sha-<short>` existent sur GHCR (cd-build a publié)

**Promotion immédiate d'un commit déjà testé (2026-11-09, INV-190)** : le workflow se déclenche aussi à la fin de **CD Build** (push master). Un job `decide` (`.github/scripts/promote_decision.py`, testé par `tests/unit/test_promote_decision.py`) promeut **tout de suite**, sans attendre la CI master (~35 min), si :

- le commit est le `merge_commit_sha` d'**exactement une** PR mergée (`GET /repos/{owner}/{repo}/commits/{sha}/pulls`) ;
- il a **le même arbre** que la tête de cette PR (`<sha>^{tree}`, lu par l'API) — vrai pour nos squash/merge faits après `gh pr update-branch` ;
- sur cette tête, les checks requis sont **tous** `completed/success` : `Tier 1 — Unit (logique pure)`, `Tier 1.5 — Mutation testing (logic pure, blocking)`, `Tier 2 — Integration (FastAPI TestClient + SQLite)`, `Tier 3 — E2E cluster (worker 1/2)` et `(worker 2/2)`, `Prod config check (INV-076 — /api/test/* disabled)` (noms des jobs de `pr.yml`, épinglés par le test).

Le moindre doute (pas de PR, arbre différent, check absent, en échec ou en cours, API en erreur, révision de `:stable` illisible) → rien, la CI master promeut comme avant. **Jamais de retour arrière** (les deux déclencheurs) : un sha égal à la révision de `:stable` (label `org.opencontainers.image.revision`) ou ancêtre de celle-ci n'est pas (re)promu — sans cette garde, la CI master d'un commit précédent, finie après la promotion rapide du suivant, remettrait l'ancien code en `:stable`. Les autres vérifications du job `promote` (provenance, sha sur master, pas de revert, CD Build + CD Install Smoke verts, images présentes) restent identiques. Pourquoi : release 1.9.5, PR #321 (VERSION seul, CI verte sur sa tête, à jour de master) mergée à 14:37:03Z, CD Build fini à 14:37:32Z, puis ~35 min de CI master avant `:stable`, puis pull (5 min) et tick orchestrateur (15 min) : ~1 h avant qu'OVH annonce la version aux téléphones (INV-ANDROID-705).

Si tous OK : re-tag :stable, POST `kind=manual_override` `actor=github-actions:auto-promote` dans `deployment_events` (si `vars.CD_API_BASE` configuré — V1 limitation : runner GH-hosted hors mesh WG, donc step skip aujourd'hui ; les events sont posés par les scripts canary depuis OVH ensuite).

**Philosophie "tout ce qui a passé CI est safe"** : le canary auto + soak 10 min + rollback auto (cf §4-5) absorbent le résidual risk. Le gate manuel V1.0 avait du sens quand canary était lui-même manuel — depuis V1.5 (PR #126, orchestrateur auto 3→2→1), il devient friction inutile.

**Qui peut promouvoir** : implicitement, **tout merger sur master**. Le bot IA `alarm-murgat-bot[bot]` ne peut pas merger sans label `ai:approved` humain (cf `.github/workflows/ai-merge.yml`).

> **Correctif 2026-06-16 (garde provenance)** — l'ancien check `actor != bot` (exit 1 si l'actor du run CI était le bot) partait d'une prémisse fausse : depuis que l'auto-merge est la norme, c'est le bot qui **effectue** le merge de *toutes* les PR (humaines incluses), donc il est l'`actor` de toutes. Le check bloquait donc **100 % des promos** (aucune promo `:stable` n'a abouti entre le 2026-06-12 et le 2026-06-16 — f4bcd55 #162, 770b023 #165, 3735beb #166 tous en échec sur ce seul step alors que CI/CD Build/Smoke étaient verts). La garde vérifie désormais la **provenance** plutôt que l'identité du merger : actor humain → promo ; actor bot **avec** `ai:approved` sur la PR du sha (preuve de sanction humaine, label persistant post-merge) → promo ; actor bot **sans** `ai:approved` → bloqué. La défense en profondeur de §7 est conservée (du code bot non revu n'atteint pas `:stable`), sans le faux positif.

**Notification post-promo** : event SQL `manual_override` actor `github-actions:auto-promote` dans `deployment_events` (visible dans dashboard `/admin/deployments`) + step summary GH lisible. (V2 envisagé : email automatique, cf §7.)

### Alternatives considérées

- **Promo manuelle V1.0 (workflow_dispatch + input `confirm: PROMOTE`)** : abandonnée 2026-05-28. Le gate manuel était utile quand canary V1.0 était lui-même manuel — l'opérateur avait une décision "go/no-go" cohérente. Depuis V1.5 (canary auto, PR #126), il devient redondant. En pratique 3 PRs (#129, #130, #131) ont attendu 24h sans que personne ne surveille la fenêtre → friction sans bénéfice.
- **Cooldown 24h** : supprimé en V1.6. La fenêtre était censée laisser passer tier 4 nightly + observer une éventuelle régression — mais aucun observateur dédié n'existait, et le canary soak 10 min couvre déjà la régression rapide.
- **Promo auto après tier 1-4 verts + N heures d'observation** : tier 4 nightly couvre le failback E2E spécifiquement, pas le runtime applicatif. Pas nécessaire en gate.
- **Label PR `promote-stable`** : élégant mais couple la décision au moment du merge. Auto sur CI green = décision déléguée à la CI, plus simple.
- **Staging env dédié** : OVH seul avant onsite. Hors scope V1, repris en Q2.2.

### Questions ouvertes

- **Q2.1** ~~Cooldown 24 h~~ — supprimé 2026-05-28 (cf alternatives).
- **Q2.2** Staging env dédié (OVH seul pendant N heures avant onsite-1/2) — toujours valide. Discussion à rouvrir si une régression non détectée par CI atteint prod après V1.6.
- **Q2.3** Smoke tests post-promo (créer une alarme test, l'acquitter, vérifier logs) — toujours valide, V2.

---

## 3. Mécanisme de pull côté nœuds prod

### Recommandation

**Systemd timer** `alarm-cd-pull.timer` toutes les **5 min** par nœud, qui exécute `alarm-cd-pull.service` :

```bash
#!/bin/bash
# /usr/local/bin/alarm-cd-pull.sh
set -euo pipefail
LOCK="/run/alarm-cd-pull.lock"
exec 9>"$LOCK"
flock -n 9 || { echo "pull already running"; exit 0; }

REGISTRY="ghcr.io/claude-murgat"
for IMG in alarm-backend alarm-patroni; do
  REMOTE_DIGEST=$(docker buildx imagetools inspect "$REGISTRY/$IMG:stable" --format '{{.Manifest.Digest}}')
  LOCAL_DIGEST=$(docker image inspect "$REGISTRY/$IMG:stable" -f '{{index .RepoDigests 0}}' 2>/dev/null | cut -d'@' -f2 || echo "none")
  if [[ "$REMOTE_DIGEST" != "$LOCAL_DIGEST" ]]; then
    docker pull "$REGISTRY/$IMG:stable"
    # Journaliser dans deployment_events (cf §6) via psql sur le primary local
    /usr/local/bin/alarm-cd-event pull "$IMG" "$LOCAL_DIGEST" "$REMOTE_DIGEST"
  fi
done
```

**Important — pull et restart sont DEUX opérations distinctes** :
- Le timer ne fait **que pull**, jamais `docker compose up`. Pull est innocuous (juste télécharger).
- Le restart (canary) est piloté par un orchestrateur séparé (cf §4) qui appelle `start-prod-node.sh` au bon moment, dans le bon ordre.

**Lock file** `/run/alarm-cd-pull.lock` (`flock`) pour éviter (a) deux pulls concurrents, (b) un pull en plein milieu d'un `start-prod-node.sh` manuel.

**Code gateway (issue #183, 2026-10-13)** : la gateway modem tourne hors Docker (`/opt/alarm-gateway`, unit `alarm-sms-gateway`). Son code suit pourtant le même circuit : image porteuse `alarm-gateway` (`gateway/Dockerfile`, jamais exécutée) construite par `cd-build`, promue en `:stable` avec les deux autres et tirée par `alarm-cd-pull`. Le timer root `alarm-gateway-sync` (5 min, décalé de 2 min) détecte un nouvel `Id` d'image, extrait `/gateway/*.py`, fait `pip install` si `requirements.txt` a changé, sauvegarde l'ancien code dans `/var/lib/alarm/cd/gateway-prev/`, installe et redémarre la gateway. Sans « Gateway operationnelle » dans le journal sous 180 s, il restaure l'ancien code. Pas de canary pour la gateway : un seul nœud en a une (onsite-2). Le timer ne fait rien sur un nœud sans unit `alarm-sms-gateway`.

Installation initiale, une fois par nœud (sudo interactif) :
```bash
sudo install -m 755 /opt/alarm/scripts/alarm-gateway-sync.sh /usr/local/bin/alarm-gateway-sync
sudo install -m 644 /opt/alarm/infra/onsite/systemd/alarm-gateway-sync.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now alarm-gateway-sync.timer
```

**Pourquoi 5 min et pas 1 min** : 1 min augmente la charge GHCR API et n'apporte rien (la promo `:stable` est manuelle, pas une course de seconde). 5 min est une fenêtre acceptable entre promo et propagation. Si plus rapide est demandé, le workflow de promo peut **trigger** le pull via webhook (à instrumenter en V2).

**Gardé à 5 min le 2026-11-09** (accélération promo + tick orchestrateur 2 min) : seul le pull d'OVH est sur le chemin critique (les canaries font leur propre `--pull` sur la cible) ; il coûte en moyenne 2,5 min, au pire 5,5 min, et l'objectif ~10-15 min est tenu sans y toucher. Passer à 2 min ferait 7 nœuds × 3 `imagetools inspect` × 30/h = 630 requêtes/h vers GHCR au lieu de 252, pour 1,5 min de gain moyen, et le timer est posé à la main sur chacun des 7 nœuds (pas par `install.sh`).

### Alternatives considérées

- **Watchtower** : 3rd party qui pull + restart auto. Pas de canary order (tous les conteneurs du host updatent ensemble), pas de respect du quorum etcd, pas de logique d'auto-rollback compatible avec INV-091. **Rejeté** — incompatible avec un cluster Patroni.
- **Polling toutes les 1 min** : voir au-dessus, charge sans bénéfice.
- **Webhook GitHub → endpoint sur chaque nœud** : nécessite d'exposer un port internet sur chaque onsite (ou via WG depuis OVH relais). Complexité réseau + secret à partager. **Différé V2**.
- **Pull bloquant (interactive)** : pas pertinent ici puisque ce n'est qu'un download, pas un restart.

### Questions ouvertes

- **Q3.1** Faut-il pull `:sha-<short>` aussi (pour chauffer le cache local au cas où on doive rollback rapidement) ou uniquement `:stable` + le précédent ? Proposition : `:stable` toujours + les 5 derniers `:sha-<short>` qui ont déjà été `:stable` (= les rollbacks possibles).
- **Q3.2** Si GHCR est temporairement injoignable (panne GitHub), le timer doit logger un warning sans casser. Délai max d'intolérance avant alerte ? Proposition : 6 h sans pull réussi → email.
- **Q3.3** Faut-il authentifier le pull (`docker login ghcr.io` avec un PAT lecteur) même si l'image est publique, pour éviter le rate-limit anonymous ? Probablement oui — coût ~0.

---

## 4. Ordre de canary

### Recommandation

**Ordre** : **OVH (node1)** → **alarm-4 (node5)** → **alarm-3 (node4)** → **alarm-2 (node3)** → **alarm-1 (node2)** (`NODES_ORDER=(1 5 4 3 2)` depuis le jour du déménagement, onsite-1/2 retirés, INV-090 ; fin de chaîne = alarm-1 ; avant : `(1 5 4 3 2 7 6)` depuis la renumérotation du 2026-12-18, onsite-2 puis onsite-1 en dernier ; même ordre de machines que `(3 7 6 5 4 2 1)` avant, 7 nœuds depuis le 2026-11-05 ; 5 depuis le 2026-10-27).

Justification :
- **OVH (node1) d'abord** : seul nœud hors-site, le moins critique pour les apps Android (qui ont 2 backends LAN restants en cas de souci). Si la nouvelle image plante, l'impact métier est minimal.
- **node5, node4, node3 puis node2 ensuite** (alarm-4, alarm-3, alarm-2, alarm-1) : nœuds **non votants** etcd (Patroni + backend, pas d'etcd local, cf `docs/REPLACE_ONSITE_NODE.md`). Un échec n'entame pas le quorum etcd. node3 passe avant node2 parce que node2 (alarm-1) porte la passerelle beaufort. Pour un non votant (`nodeN=` absent d'`ETCD_INITIAL_CLUSTER` de son `.env.prod.nodeN`), `start-prod-node.sh` et `alarm-cd-rollback.sh` ne relancent que `patroni` et `backend` (`--no-deps`).
- **onsite-2 (node7) ensuite** : Celeron 2c / 4 Go RAM — le maillon faible. Si la nouvelle image consomme trop de mémoire ou de CPU, on le voit ici en premier (plus tôt qu'en dernier).
- **onsite-1 (node6) en dernier** : i5 4c / 8 Go, machine la plus puissante. Probablement le primary Patroni le plus souvent (Patroni élit en fonction des LSN). Le mettre à jour en dernier minimise le nombre de bascules de leader pendant le déploiement.

**Soak time** entre chaque étape : **10 min minimum**, prolongé tant que l'un des critères ci-dessous n'est pas vert :

| Critère | Source | Seuil |
|---|---|---|
| `/health` 200 OK | backend `:8000/health` | 100 % sur 10 min consécutives, sample toutes les 30 s |
| etcd peer health | `etcdctl --endpoints=10.99.0.{1,6,7}:2379 endpoint health` | les 3 endpoints `is healthy: true` |
| Patroni replication lag | `GET :8008/cluster` champ `lag` | < **100 ms** sur tous les replicas |
| Pas de churn leader | `GET :8008/cluster` champ `Leader` | Leader inchangé pendant les 5 dernières min |
| 5xx rate backend | comptage simple sur `nginx`/access log ou métrique custom | < 1 % sur 5 min |
| Pas de redémarrage de container | `docker inspect <id> | jq .RestartCount` | Stable depuis le début du soak |

**Promotion d'une étape à la suivante** :

- **V1 conservatif** : la 1re promotion (OVH → onsite-2) est **manuelle** — l'opérateur regarde le rapport de soak puis lance la commande qui bascule le 2e nœud. Idem onsite-2 → onsite-1.
- **V1.5 (à activer après 5 déploiements clean)** : promotion **auto** après soak vert. Bouton « pause » disponible.

L'orchestration tourne **depuis OVH** (`alarm-cd-orchestrator.service` qui SSH par WG vers chaque nœud onsite pour déclencher `start-prod-node.sh` ; alternative : `systemctl --remote` via une socket Unix exposée — moins éprouvé).

### Alternatives considérées

- **Ordre inverse (onsite-1 → onsite-2 → OVH)** : la machine la plus puissante en premier semble logique, mais expose le maillon métier (LAN site, primary probable) en premier. Si la nouvelle image plante, panne immédiate côté apps Android. **Rejeté**.
- **Soak fixe 1 h** : trop long pour V1, ralentit chaque déploiement à 3 h. À reconsidérer si on découvre des bugs latents qui n'apparaissent qu'après 30 min de charge.
- **Soak 5 min** : insuffisant pour observer la replication Patroni stabilisée et la consommation mémoire backend en régime établi.
- **Promotion auto dès V1** : risqué — pas de baseline metrics, pas d'alerting hors email. Préférable de garder l'humain dans la 1re boucle pendant les 5 premiers déploiements.

### Questions ouvertes

- **Q4.1** Si OVH est **actuellement primary Patroni** quand on commence le canary, faut-il forcer un `failover` Patroni vers onsite-1 ou onsite-2 **avant** de redémarrer OVH, pour éviter une bascule pendant le restart ? `patronictl switchover --master node3 --candidate node1` (numérotation de mai 2026) est explicite et < 5 s. **Forte recommandation**. **Tranché le 2026-11-06 (Q4.1 et Q4.3, tout nœud leader) : oui, cf « Bascule planifiée du leader » ci-dessous (INV-187).**
- **Q4.2** Le replication lag < 100 ms est-il atteignable de façon fiable depuis OVH (RTT 16.6 ms vers onsite) ? À mesurer une fois le cluster up. Si non, relâcher à 1 s pour OVH spécifiquement.
- **Q4.3** Si onsite-2 est **simultanément** le primary Patroni au moment où on veut l'updater (étape 2/3), même question — switchover préventif ? Ou bien on fait confiance à INV-091 (failover < 60 s tolérable) ?
- **Q4.4** Comment gérer un déploiement qui touche **uniquement le backend** vs un qui touche **patroni** (Postgres) ? Le restart patroni nécessite un pg_basebackup au boot du replica (cf compose `start_period: 60s`). Le canary doit tolérer cette fenêtre. Proposition : critère soak `replication lag` reporté de 90 s pour les déploiements qui touchent l'image patroni.

### Déploiement indépendant par site (2026-10-29, INV-167)

**Incident** : node4/node5 (site Beaufort, non votants) hors ligne ~2 jours. Le préflight SSH de l'orchestrateur faisait `exit 1` sur 10.99.0.4 : **aucun** nœud de prod mis à jour pendant 2 jours (4 versions promues jamais déployées), plus 1 h de cooldown à chaque tour. Exigence du propriétaire : « On doit pouvoir déployer sur les deux sites indépendamment sans être bloqué ».

Sites (depuis la renumérotation du 2026-12-18) : node1 = OVH, node2 + node3 = Beaufort (alarm-1/2), node4 + node5 = Izeron (alarm-3/4, physiquement à Beaufort jusqu'au déménagement), node6 + node7 = Izeron (onsite-1/2, « Legacy », retirés le jour du déménagement). Votants etcd : node1, node4, node5 depuis le jour du déménagement (node1, node6, node7 avant). L'incident ci-dessus (node4/node5) est dans la numérotation d'avant (alarm-1/2).

- **État par nœud** : `/var/lib/alarm/cd/node<N>.digest` = digest déployé avec succès sur node N (écrit après son canary OK). Chaque tick, un nœud déjà au digest courant est sauté. Les 5 à jour → no-op silencieux.
- **Nœud injoignable** (SSH, mêmes options qu'avant) → `WARN node<N> injoignable : reporté au prochain passage`, la chaîne **continue** avec les suivants.
- **Nœud pas prêt** (canary `exit 3` : SSH coupé depuis le préflight, ou digest distant illisible depuis la cible, registre ou DNS injoignable ; rien n'est touché) → `WARN node<N> pas prêt : reporté au prochain passage`, la chaîne **continue**, sans cooldown. Un votant reporté ainsi reporte les votants suivants (quorum). Cas du 2026-11-02 : alarm-1 en 4G de secours sans DNS bloquait Izeron 1 h à chaque passage.
- **Quorum etcd** : un votant n'est redémarré que si **les 3 votants** répondent au préflight (redémarrer un votant pendant qu'un autre est absent perdrait le quorum, INV-090). Sinon aucun votant ce passage, mais les non votants (node2, node3 depuis le jour du déménagement) joignables sont déployés. Les votants (`VOTERS`) sont lus au début du tick dans `${ALARM_DIR:-/opt/alarm}/.env.prod.nodeN` : nœud N votant si son `ETCD_INITIAL_CLUSTER` cite `nodeN=` (aucun votant lu → exit `1`, rien n'est déployé). Le jour du déménagement, seuls les `.env.prod.nodeN` et `NODES_ORDER` changent (`docs/REPLACE_ONSITE_NODE.md`). IP de la cible : toujours `10.99.0.N`.
- **Canary en échec** (health KO → rollback, ou tout exit ≠ 0 du canary) → halt, `failure`, cooldown 1 h, comme avant : une image cassée ne se propage pas.
- **`orchestrate.state`** : `<digest>\t<outcome>\t<ts>`, outcome = `success` (5 nœuds à jour) | `partial` (nœuds en attente) | `failure`. `partial` **n'a pas de cooldown** : le tick suivant (2 min, 15 min avant le 2026-11-09) reprend aussitôt les seuls nœuds en attente. Un nœud qui revient reçoit le digest **courant** (rattrapage), même s'il n'a pas changé depuis.
- **Codes de sortie** : `0` rien à faire / cooldown / `success` / `partial` ; `1` erreur de config (`GATEWAY_KEY`, canary introuvable) ; `2` canary en échec.
- **Tick 2 min** (2026-11-09, 15 min avant ; gigue 30 s au lieu de 2 min) : `OnUnitActiveSec=2min`. Un tick sans travail (5 nœuds au digest du cache OVH) ne lit que ce cache et les `node<N>.digest` : **ni verrou, ni SSH, ni sonde `/health`, aucun log**. Le verrou partagé avec `alarm-chaos.sh` (INV-178) et la découverte du leader Patroni ne viennent qu'ensuite, quand il y a un passage à lancer. Avant, la découverte (7 `curl /health` + une ligne de log) tournait à chaque tick, avant même le verrou.
- **Forcer le redéploiement d'un nœud** : `rm /var/lib/alarm/cd/node<N>.digest` puis `sudo systemctl start alarm-cd-orchestrate.service`. Un nœud retiré durablement doit sortir de `NODES_ORDER`, sinon chaque tick le signale injoignable.
- **Couverture** : `tests/unit/test_cd_orchestrate.py` (vrai script, faux `ssh`/`docker`/canary).

### Bascule planifiée du leader avant son redémarrage (2026-11-06, INV-187)

**Constat** (prod 2026-11-05/06) : chaque étape canary relance Patroni + backend (`docker compose up -d`). Sur le **leader**, c'est une perte brutale : Patroni ne bascule qu'après son TTL (~15-35 s sans écriture), nouvelle timeline à chaque fois (285 → 290 en un jour), et les replicas hors ligne à ce moment reviennent sur l'ancienne timeline avec leurs WAL déjà supprimés (re-clonage, INV-168). Décision du propriétaire : des déploiements « doux ».

`alarm-cd-canary.sh`, une fois établi que la cible doit être redémarrée et **avant** `canary_start` :

1. Lit `GET :8008/cluster` (API Patroni de la cible, sinon d'un autre des 7 nœuds). Illisible → exit `3`, pas de redémarrage.
2. Cible **pas leader** → rien de plus, comme avant.
3. Cible **leader** → choisit un candidat : non leader, `streaming`, sur la timeline du leader, sans `nofailover` ; d'abord un nœud **qui n'est plus à redémarrer dans ce passage** (`--pending`, fourni par l'orchestrateur), puis le **plus haut tag Patroni `failover_priority`** (OVH node1, INV-205), puis un **votant etcd** (`--voters`, = `VOTERS` de l'orchestrateur ; lancé à la main, lus dans les `.env.prod.nodeN` comme l'orchestrateur), puis le **plus petit lag**. Aucun → event `switchover/failure` `no_candidate`, exit `3`.
4. `POST http://<IP WG cible>:8008/switchover` `{"leader": "nodeN", "candidate": "nodeM"}` (Patroni répond de façon synchrone, ~20 s au plus ; sa réponse est journalisée), puis interroge `/cluster` toutes les 2 s jusqu'à ce qu'**un autre membre soit leader et la cible replica**, au plus `SWITCHOVER_TIMEOUT` = **60 s** depuis la demande. Dépassé → event `switchover/failure` `timeout`, exit `3`.
5. Bascule faite → event `switchover/success` `{"from", "to"}`, puis `canary_start` et le redémarrage habituel (la cible est désormais un replica).

Exit `3` = « pas prêt » pour l'orchestrateur : nœud reporté au prochain passage (tick 2 min), sans cooldown ; un votant reporté reporte les votants suivants. **Jamais** de redémarrage du leader sans bascule terminée. Les événements post-bascule suivent le nouveau leader grâce au re-discover de `post_event` (premier POST en 503 « replica » sur l'ancien leader).

Depuis le 2026-11-13 (INV-197, ci-dessous), le leader passe avant-dernier du passage : une seule bascule par passage, vers un nœud déjà à jour. Avant, OVH (alors node3) leader au départ basculait vers onsite-1 ou onsite-2, tous deux encore sur l'ancienne image.

**Non couvert** : `alarm-cd-rollback.sh` (retour arrière, cible déjà basculée par le canary dans le cas nominal) et les redémarrages manuels. **Couverture** : `tests/unit/test_cd_canary_switchover.py`, `tests/unit/test_cd_orchestrate.py` ; non vérifié sur un vrai Patroni.

### Un backend primary après chaque bascule et chaque redémarrage (2026-11-13, INV-197)

**Incident du 2026-11-13** (UTC, numérotation d'avant le 2026-12-18 : node3 = OVH, node1 = onsite-1, node2 = onsite-2) : passage `3 7 6 5 4 2 1` à 07:41:31, node3 leader. À 07:41:41 il bascule vers node1 (onsite-1), dernier du passage, donc encore sur l'**ancienne** image. Patroni a un leader (node1, timeline 324) mais **aucun backend ne se dit primary** jusqu'à 07:59:20, quand le canary de node1 le fait basculer vers node2 (déjà à jour, primary aussitôt). Entre-temps le passage a continué (une étape toutes les ~3 min) : ~18 min sans aucune écriture, « Aucun backend primary disponible » sur les passerelles, SMS INV-171 ; INV-170 muet (Patroni avait un leader). Cause côté backend non prouvée : logs du conteneur perdus à la recréation, `logging_collector` éteint.

`alarm-cd-canary.sh` :

1. **Attente d'un backend primary** après chaque bascule terminée (avant `switchover/success`) et après chaque redémarrage (avant le soak) : exactement un backend répond `/health` avec `role=primary` et `cluster_writable=true` (`discover_leader`, 7 sondes ; après une bascule, l'ancien leader ne compte pas), sondé toutes les 2 s, au plus `PRIMARY_TIMEOUT` = **60 s**. Normal attendu ~7 s (le backend lit `GET patroni:8008/primary` toutes les 5 s, timeout 2 s, et se dit primary avant ses migrations INV-152) ; un tour de sondes coûte jusqu'à 21 s si des nœuds ne répondent pas.
2. **Cible replica** : même attente **avant** de la redémarrer ; aucun primary → exit `3`, rien touché, reportée. Le CD ne redémarre jamais un nœud tant qu'aucun backend n'écrit.
3. **Aucun primary en 60 s** : logs du backend du leader sauvés, **seconde bascule** (`POST :8008/switchover` sur l'API du leader) vers un autre replica sain (règles INV-187 ; après une bascule, l'ancien leader compte comme pas encore à jour), nouvelle attente de 60 s, puis **arrêt du passage quoi qu'il arrive** : exit `2` (orchestrateur : `failure`, cooldown 1 h) et email `[ALARME-MURGAT] CD arrete : aucun backend primary apres …` par `/opt/alarm/send-alert-email.py` (SMTP d'OVH : marche sans base inscriptible, comme §9quinquies). Event `switchover/failure` `no_primary` seulement si un primary est revenu. Une seule seconde bascule, jamais de boucle. Coupure due au CD bornée à ~3 min au pire.
4. **Logs** : avant chaque recréation d'un backend (`start-prod-node.sh`), `docker logs --timestamps --tail 300 nodeN-backend-1` → `/var/lib/alarm/cd/logs/nodeN-<UTC>.log` sur la machine du nœud, 10 gardés.

`alarm-cd-orchestrate.sh` : le nœud du backend primary (cherché à chaque passage, même avec `API_BASE` fixé) passe **avant-dernier** (node1 leader → `5 4 3 2 7 1 6`) ; le dernier de `NODES_ORDER` (node6, onsite-1) reste la fin de chaîne : l'orchestrateur lui passe `--chain-end`, son canary ajoute `"chain_end": true` aux `details` de son `canary_promoted`, et le backend n'envoie « Déploiement complet » que pour cet event (aucun nom de nœud dans le backend). `--pending` compte aussi les nœuds reportés plus tôt dans le passage (ancienne image). Pourquoi l'ordre plutôt que le seul choix du candidat : INV-187 préfère déjà un nœud qui n'est plus à redémarrer, mais un leader premier du passage n'en a aucun.

**Couverture** : `tests/unit/test_cd_canary_primary.py`, `tests/unit/test_cd_orchestrate.py`. Non vérifié sur un vrai Patroni. Scripts posés **à la main** sur OVH : réinstaller (§9bis, commandes au §12, 2026-11-13).

---

## 5. Auto-rollback

### Recommandation

**Triggers** (OR logique, n'importe lequel déclenche le rollback automatique de l'étape canary en cours) :

| Trigger | Source | Seuil | Anti-flapping |
|---|---|---|---|
| `/health` 503 répété | backend local | ≥ 3 sur 60 s consécutifs | Délai de grâce 60 s post-restart |
| Conteneur restart-loop | `docker inspect` | ≥ 3 restarts en 5 min | — |
| etcd local rouge | `etcdctl endpoint health` localhost | rouge ≥ 60 s | — |
| Replication lag explose | `GET :8008/cluster` | > 30 s sur ce nœud ≥ 60 s | — |
| 5xx rate backend | métrique | > 5 % sur 60 s | Délai de grâce 60 s post-restart |

**Mécanisme** :

Avant le `up -d` de la nouvelle image, le script canary :
1. Lit le digest local courant : `docker inspect ghcr.io/.../alarm-backend:stable -f '{{index .RepoDigests 0}}'`
2. Sauvegarde dans `/var/lib/alarm/cd/last-stable-digest` (1 ligne par image)
3. Tag local : `docker tag <current-digest> ghcr.io/.../alarm-backend:rollback-prev` (pour l'avoir prêt)
4. `docker compose --env-file .env.prod.nodeX up -d` avec la nouvelle image

En cas de rollback :
1. `docker tag <last-stable-digest> ghcr.io/.../alarm-backend:stable` (re-pointe le tag local)
2. Charge `.env.prod.secrets` (`set -a ; . ./.env.prod.secrets ; set +a`, comme `start-prod-node.sh` — INV-180, constat OVH 2026-10-30 : sans lui compose refuse « SECRET_KEY missing »), puis `docker compose --env-file .env.prod.nodeX up -d` (relance avec l'ancienne image ; non votant : `up -d --no-deps patroni backend`, rôle lu dans `ETCD_INITIAL_CLUSTER` de `${ALARM_DIR:-/opt/alarm}/.env.prod.nodeX` sur OVH)
3. Logger `kind=rollback` dans `deployment_events` (cf §6) avec les 5 dernières lignes de log de la nouvelle image en `details_json`
4. Email à `direction_technique@charlesmurgat.com`
5. **Halte du canary** : les nœuds restants ne sont pas updatés, pour ne pas répliquer le bug
6. **Hystérésis** : pas de nouvelle tentative de pull `:stable` sur ce nœud pendant **1 h** (anti-boucle si le nouveau `:stable` est cassé)

**Rétention K = 5 digests** par image, par nœud :
- Stockage : `~600 Mo backend × 5 + ~400 Mo patroni × 5 ≈ 5 Go` — tenable même sur les 25 Go libres d'onsite-2
- Fichier index : `/var/lib/alarm/cd/digests.tsv` (`timestamp\timage\tdigest\tpromoted_at`)
- Pruning hebdomadaire : conserver les 5 plus récents qui ont jamais été `:stable`

**Restriction** : auto-rollback **par nœud uniquement**. Pas de rollback global du cluster ; chaque nœud rollback s'il détecte une régression locale, et le canary s'arrête. C'est cohérent avec le design séquentiel — au pire, on a 1 nœud sur ancienne version, 2 sur nouvelle, ce qui est la situation pendant un canary OK.

### Alternatives considérées

- **Conserver 2 digests seulement** : insuffisant si un bug latent apparaît après 2 promotions. K=5 = ~1-2 semaines d'historique. **K=5 retenu**.
- **Rollback sans hystérésis** : risque de boucle infinie pull → restart → rollback → pull. **Rejeté**.
- **Rollback global synchrone** : tentant pour cohérence, mais incompatible avec le quorum etcd (3 restarts simultanés = quorum perdu). **Rejeté**.
- **Trigger rollback sur replication lag > 5 s** : trop sensible pendant le pg_basebackup d'un replica. **30 s retenu**.

### Questions ouvertes

- **Q5.1** Si le nouveau `:stable` est cassé au point de planter le primary Patroni (qui était sur le nœud canary), le rollback du nœud peut **lui-même** déclencher une bascule de leader. Cette bascule peut elle-même temporairement faire passer `/health` à 503 sur les autres nœuds. **Ne pas confondre** un faux positif post-bascule avec un vrai rollback à propager. Solution proposée : période d'observation de 60 s post-rollback avant d'évaluer les autres nœuds.
- **Q5.2** Que faire si rollback **lui-même** échoue (l'ancienne image elle aussi cassée, par ex parce qu'un schéma DB a changé entre temps) ? Réponse défaut : alerte critique (email + log `kind=abort`), nœud laissé dans son état actuel, intervention humaine. **À documenter dans un runbook** avant V1 prod.
- **Q5.3** L'auto-rollback doit-il considérer la **télémétrie du client Android** (taux d'erreurs vu côté apps) ? Élégant mais nécessite une remontée client → backend. **Différé V2**.

---

## 6. Observabilité du déploiement

### Recommandation

**Persistance** : table Postgres `deployment_events` dans la même DB que les alarmes (`alarm_db`). Schéma proposé :

```sql
CREATE TABLE deployment_events (
  id           BIGSERIAL PRIMARY KEY,
  ts           TIMESTAMPTZ NOT NULL DEFAULT now(),
  node         TEXT NOT NULL,                -- 'node1' … 'node7'
  image        TEXT NOT NULL,                -- 'alarm-backend' | 'alarm-patroni'
  kind         TEXT NOT NULL,                -- 'pull' | 'canary_start' | 'canary_promoted'
                                             -- | 'rollback' | 'abort' | 'manual_override'
                                             -- | 'switchover' (INV-187)
  from_digest  TEXT,                         -- digest de l'image avant action
  to_digest    TEXT,                         -- digest de l'image après action
  status       TEXT NOT NULL,                -- 'success' | 'failure' | 'in_progress'
  actor        TEXT,                         -- 'systemd-timer' | github user | 'auto-rollback'
  details_json JSONB                         -- logs, lag, stack trace, etc.
);
CREATE INDEX ON deployment_events (ts DESC);
CREATE INDEX ON deployment_events (node, kind, ts DESC);
```

**Avantages** :
- Réplication native Patroni (cohérent avec INV-100 audit_events).
- Survit aux redémarrages de cluster (cf INV-094).
- Requêtable depuis n'importe quel backend pour le dashboard `/admin/deployments`.

**Notification** :
- **Email** à `direction_technique@charlesmurgat.com` sur :
  - `kind=rollback` (toujours)
  - `kind=abort` (toujours)
  - `kind=canary_promoted` avec `"chain_end": true` dans `details` (= canary du dernier nœud de `NODES_ORDER`, node6 = onsite-1 depuis le 2026-12-18 → déploiement complet ; drapeau posé par l'orchestrateur via `--chain-end`, jusqu'au 2026-12-18 le backend testait `node='node1'`)
  - `kind=manual_override` (l'humain a forcé un truc)
- Pas de webhook Slack V1 (pas configuré dans le projet).
- **Pas de Push FCM aux apps Android sur rollback**. INV-ANDROID-600/601 décrivent les FCM data messages — rajouter un type `deployment_status` serait techniquement faisable mais hors scope V1 (rationale : le rollback automatique remet l'app dans l'état précédent qui marchait, donc rien à signaler côté client ; et un rollback réussi ne devrait causer aucune dégradation perceptible).

**Dashboard** :
- Endpoint `/admin/deployments` (HTML simple, comme `index.html`) qui interroge la table et affiche : timeline des events, état canary actuel par nœud, historique des rollbacks.
- Endpoint `/api/deployment/state` (JSON) consommé par le dashboard.
- **Pas de Grafana V1** — installation prévue côté OVH (cf §17 du provisioning) mais non bloquant pour CD V1.

**Auth** : table protégée par `is_admin=True` (INV-077). Pas de modif via API ; seul l'orchestrateur insère, via psql en local.

### Alternatives considérées

- **journald only** : pas requêtable cross-nœud, ne survit pas à un reboot prolongé (rotation 2 Go cf §8 du provisioning), pas accessible depuis le dashboard. **Rejeté** comme source unique mais **gardé en parallèle** (chaque action écrit aussi un log structuré dans journald local, double écriture pour debug).
- **GitHub Deployments API** : standard, mais (a) nécessite que l'orchestrateur soit GitHub-aware, (b) pas requêtable depuis le backend pour le dashboard interne, (c) pas de réplication ni de durabilité on-prem. **Rejeté** comme source de vérité, **éventuellement** miroir read-only V2.
- **Slack webhook** : aucun canal Slack du projet aujourd'hui. **Différé**.
- **Dashboard Grafana** : préférable mais nécessite l'installation côté OVH. **Différé**, pas bloquant V1.

### Questions ouvertes

- **Q6.1** Faut-il loguer aussi les pulls **sans changement de digest** (les 95 % de hits du timer toutes les 5 min) ? Probablement non — bruit sans valeur. Proposition : logguer uniquement les pulls qui changent le digest local.
- **Q6.2** Quel email exact ? `direction_technique@charlesmurgat.com` est référencé pour les unattended-upgrades (§6 du provisioning). À confirmer s'il est bien la bonne adresse pour les events CD aussi.
- **Q6.3** Doit-on exposer `deployment_events` aux apps Android pour qu'elles affichent un bandeau « déploiement en cours » ? Probablement non V1 — l'app est invisible pour l'opérateur la plupart du temps, et le canary ne devrait pas être perceptible.
- **Q6.4** Combien de temps garder les events ? Proposition : 90 jours, idem audit_events (à confirmer). Pruning par batch nightly.

---

## 7. Articulation avec le bot IA (Phase 4 anticipée)

### Recommandation

**Deux modes de fonctionnement, distincts par état du système** :

#### Mode normal (système en bon état)

- ✅ Le bot peut **commiter** sur `master` via PR + `ai:approved` (mécanisme actuel).
- ✅ Le bot peut **merger** automatiquement (Phase 4 prévue) après ≥ 10 PRs propres consécutives, **sans poser le label** `ai:approved`.
- ❌ Le bot **ne déclenche pas** la promotion `:stable`. Réservé aux humains.
- ❌ Le bot ne modifie pas `infra/`, `.github/workflows/`, `docker-compose.yml`, `tests/INVARIANTS.md` (denylist `.github/ai-bot/denylist.txt` existante).

Le bot opère **avant** la frontière de promotion. Logique : un fix non-urgent peut attendre la validation humaine du matin sans coût opérationnel.

#### Mode urgence (système mesurablement cassé)

Si le service est **mesurablement dégradé** au moment où le bot publie un fix, la balance bénéfice/risque s'inverse : laisser le système cassé toute la nuit est **plus dangereux** que pousser un hotfix non-revu (le risque downside est plafonné par un service déjà KO).

**Conditions de déclenchement (toutes requises)** :

**Condition 0 — préfiltre réseau (obligatoire avant tout)**

Une panne réseau (NAT site down, partition WG, mauvaise route ISP) **ressemble** à une panne de service du point de vue d'un observateur unique. Si le détecteur croit à une panne logicielle alors que c'est du réseau, il déploie un hotfix qui ne résoudra rien et qui peut empirer (image légèrement différente sur un cluster déjà fragmenté = risque de désync).

Avant de juger l'état applicatif, le détecteur **doit prouver** que ses propres voies de communication fonctionnent :

- `ping -c 3 -W 2 1.1.1.1` ET `ping -c 3 -W 2 9.9.9.9` (Cloudflare + Quad9 — déjà sources NTP, cf §7 du provisioning) — **2/2** doivent répondre
- `ping -c 3 -W 2 10.99.0.2` ET `ping -c 3 -W 2 10.99.0.3` (mesh WG vers les 2 onsite) — **2/2** doivent répondre
- `curl -fsS --max-time 5 https://api.github.com/zen` (joindre GitHub depuis OVH, prérequis pour re-tag GHCR ensuite)

Si **n'importe lequel** échoue → le détecteur est en **vue partielle**, ne peut pas conclure → **repli défensif : pas d'emergency**. Logue `kind=emergency_aborted_network` dans `deployment_events` pour traçabilité.

**Condition 1 — état système cassé (vue cross-nœud + vote majoritaire)**

Chaque backend expose un nouvel endpoint `GET /api/system/peer-health` qui retourne **sa vue à lui** des 2 autres :
```json
{
  "self": "node3",
  "peers": {
    "node1": {"reachable": true, "health": "200", "lag_ms": 12, "last_check": "2026-05-10T03:14:00Z"},
    "node2": {"reachable": false, "health": "timeout", "lag_ms": null, "last_check": "2026-05-10T03:14:00Z"}
  },
  "etcd_quorum_seen": true,
  "uptime_s": 84233,
  "container_restart_count": 0
}
```

Le détecteur lit les 3 vues (la sienne + les 2 autres via curl WG) puis applique une logique majoritaire — **un nœud est considéré cassé seulement si ≥ 2/3 vues le voient cassé** :

- *1a — backends 503* : un backend est "en 503" si **≥ 2/3** vues (incluant la sienne propre quand applicable) le voient ainsi sur **≥ 8/10** des derniers checks (30 s période). Trigger : ≥ 2/3 backends sont en 503 par majorité depuis ≥ **5 min**.
  - **Distinction nette** : le détecteur compte uniquement les **503 explicites avec body** (le backend a répondu mais s'auto-déclare malade). Les `connection refused`, `timeout`, `connection reset` sont **exclus** — ce sont des symptômes typiquement réseau, pas logiciels.

- *1b — quorum etcd perdu (durci)* : trigger uniquement si **etcd lui-même répond** mais reporte un état dégradé. Concrètement :
  - `etcdctl member list` répond sur **≥ 2/3** endpoints (= les processus etcd sont vivants)
  - ET `etcdctl endpoint status` reporte `LEADER=null` ou un raft term qui change > 3 fois en 60 s
  - Si etcd ne répond pas du tout (timeout, refused) → c'est probablement réseau ou container down → **inopérant**, on n'utilise pas ce critère
  - Logique : on veut le signal "etcd est conscient et nous dit qu'il est en panne", pas "je n'ai pas de nouvelles d'etcd"

- *1c — heartbeat (durci)* : le détecteur fait `SELECT MAX(last_heartbeat) FROM users WHERE escalation_position > 0` **directement sur le primary Postgres** (pas un replica). Trigger uniquement si :
  - La requête réussit (= primary est joignable et écrit)
  - ET le résultat est < `now() - 5 min`
  - Si la requête échoue (timeout, primary injoignable) → **inopérant**, c'est probablement 1b ou réseau
  - Logique : on veut le signal "le primary tourne mais aucune app ne ping", pas "le primary est inaccessible"

- *1d — restart-loop* : ≥ 2/3 backends rapportent `container_restart_count` croissant (≥ 3 en 5 min) **dans leur propre `peer-health`** (= ils ont relevé eux-mêmes l'incrément, pas une vue externe). Trigger reste : **≥ 2/3** par majorité.

Cette refonte garantit que :
- Une partition OVH ↔ site (NAT down) ne déclenche pas d'emergency : OVH voit onsite-1/2 timeout, mais 1a exclut les timeouts → cond 1 inopérante.
- Une partition entre les 2 onsite (RAR vu le même switch) ne déclenche pas non plus : majorité 2/3 nécessaire.
- Une vraie panne logicielle (image bug) sera vue par les 3 nœuds simultanément → vote unanime → trigger.

**Conditions 2 à 6** (inchangées par rapport à V1 du design) :

2. Une PR du bot (auteur = `alarm-murgat-bot[bot]`) a été **mergée auto** sur master il y a < **1 h**
3. CI complète verte sur ce sha : tier 1 + 1.5 (mutation 100 %) + 2 + 3
4. Le diff de la PR ne touche que la zone autorisée (denylist + restriction `backend/app/**` Python pur, cf §7 mode urgence)
5. `system_config.ai_emergency_promote_enabled = true` (kill switch). Détails :
   - **Default à l'installation : `false`** (opt-in explicite, pas opt-out)
   - **Modifiable uniquement par un admin humain** via la web UI `/admin/config` (session `is_admin=True`, INV-077) ou `psql` en local. **Le bot ne peut pas se l'auto-attribuer** (denylist + protection admin-only).
   - Lu par le détecteur à chaque tour (60 s) → désactivation prend effet en ≤ 1 min sans redémarrage
   - Chaque toggle loggué dans `audit_events` (INV-100) avec auteur + timestamp
   - Cas de panne primary Postgres : le détecteur ne peut pas lire la clé → repli défensif "considérer false". Pas d'emergency tant que la DB elle-même est en rade (ce qui est le bon comportement : on ne déploie pas un hotfix bot sur un cluster où on n'arrive même pas à lire son propre kill switch)
6. Aucun emergency déjà déclenché dans les **24 h** précédentes (anti-boucle dure)

**Workflow** :

L'orchestrateur sur OVH (qui fait déjà le canary §4) tourne aussi un détecteur toutes les 60 s. Si les 6 conditions sont vraies :

1. INSERT `deployment_events (kind='emergency_promote', actor='auto-emergency')` avec contexte
2. Re-tag GHCR : `:stable` ← `:sha-<bot>` (idem la promo manuelle, mais déclenchée par le détecteur)
3. Email **immédiat** à `direction_technique@charlesmurgat.com` (sujet : `[URGENCE] auto-promote bot — service KO`)
4. Trigger pull sur les 3 nœuds (sans attendre les 5 min du timer normal)
5. Canary séquentiel **express** : soak réduit à **3 min** par nœud (au lieu de 10) — on accepte un soak plus court parce que le statu quo est pire
6. Auto-rollback **toujours actif** : si le hotfix lui-même casse encore, on revient à l'image précédente, et on log `kind=abort`. Pas de 2e tentative auto

**Garde-fous** :

- L'humain peut désactiver à tout moment : `UPDATE system_config SET value='false' WHERE key='ai_emergency_promote_enabled'` (clé Postgres, propagée immédiatement par les 3 backends).
- Si le détecteur lui-même est sur un nœud cassé (OVH KO), il ne tourne pas → mode urgence ne se déclenche pas → repli sur l'humain. Acceptable (OVH a moins de causes de panne corrélées avec onsite).
- Limite **dure 1/24 h** : si le hotfix urgent du bot casse à son tour, le système ne re-tente pas en boucle. Email + fallback opérateur (cf ci-dessous).
- Mode urgence ne s'autorise **pas** à modifier l'image `patroni` (uniquement `backend`). Une régression Patroni est trop risquée pour Postgres et la replication.

**Filet de sécurité retenu** :

La confiance accordée au déploiement automatique repose **uniquement** sur la suite de tests, qui agit comme garantie de non-régression. Concrètement :

- **Tier 1.5 mutation testing 100 % bloquant** sur `backend/app/logic/` (déjà en place dans `pr.yml`) — chaque ligne de logique métier doit être tuée par au moins un test unitaire. C'est la défense la plus solide contre les bugs subtils non détectés par /health.
- **Tier 3 E2E** contre vrai cluster Patroni (déjà en place) — couvre les contrats API et les invariants business.
- **Tier 4 nightly chaos** (failback E2E) — exigé vert sur ce sha avant emergency.
- **Auto-rollback toujours actif** sur le canary (§5) — si le hotfix lui-même produit un bug observable (/health 503, restart-loop, lag), il est annulé automatiquement.

Si la suite de tests ne détecte pas un bug logique, le mode urgence ne le détectera pas non plus. C'est une **limite assumée** : on accepte que la qualité du déploiement automatique soit plafonnée par la qualité de la suite. Tier 1.5 mutation 100 % rend cette limite plus haute que la moyenne.

**Fallback opérateur (dernière ligne)** :

Si malgré le mode urgence le service reste cassé (rollback du hotfix s'est déclenché, ou Cond 1 reste vraie après expiration du cooldown 24 h), l'opérateur de garde — dont l'app Android sonne déjà localement via INV-ANDROID-308 (absence de SMS PING pendant 5 min sur heartbeat HTTP KO) — peut joindre l'admin par téléphone hors-bande (numéro perso non lié au système).

C'est intentionnellement **du bas-tech** :
- Pas d'astreinte humaine de première ligne (le mode urgence absorbe le coup)
- Mais un canal humain garanti existe pour le 1 % des cas où l'auto ne suffit pas
- L'opérateur sait qu'il y a panne (sa propre app sonne), il sait qui appeler (numéro pré-établi)
- Latence : 5-15 min selon disponibilité admin

**Ce que le mode urgence n'attrape PAS** (et bascule sur le fallback opérateur) :

- Une panne hardware totale (3/3 nœuds physiquement down). L'orchestrateur ne tourne nulle part. Opérateur appelle.
- Un bug bloquant que le bot **n'a pas su fix** (PR pas ouverte, ou ouverte mais CI rouge). Le mode urgence ne génère pas de fix, il ne fait que les déployer plus vite. Opérateur appelle.
- Un bug subtil non détecté par les indicateurs (ex : alarmes qui se créent mais ne s'escaladent pas — `/health` reste vert). Opérateur peut appeler s'il constate une absence d'alarme attendue.
- Un hotfix bot qui passe la CI mais ne fix pas le vrai bug (filet de sécu insuffisant). Cond 1 reste vraie après le déploiement → cooldown 24 h → opérateur appelle.

**Risques acceptés (transparence)** :

Cette décision a été prise après revue d'avocat du diable (sessions du 2026-05-10). Sont **explicitement acceptés** :

1. *Bot non éprouvé en prod nocturne* : la 1re vraie nuit où le mode urgence se déclenche est aussi le 1er test grandeur nature. Mitigation : restriction `backend/app/**` Python pur (zone safe), tier 1.5 mutation 100 % bloquant, auto-rollback actif.
2. *Pas de validation possible avant incident* : on ne peut pas simuler une vraie panne nocturne avec PR bot prête au bon moment. On verra la 1re fois.
3. *Hotfix qui passe la CI mais ne fix pas le vrai bug* : filet de sécu = qualité de la suite de tests. Pas la peine de dupliquer ailleurs. Si la suite est défaillante, le mode urgence l'est aussi — c'est cohérent, pas un risque ajouté.
4. *Effet de cliquet vers plus d'autonomie bot* : la décision actuelle reste révisable. `ai_emergency_promote_enabled=false` est l'override universel. Audit annuel recommandé.

**Métriques pour « PR propre consécutive »** :

Stockées dans `system_config` (clés Postgres, alignement avec INV-084) :
- `ai_clean_streak` (int) — nombre de PRs propres consécutives
- `ai_clean_streak_last_pr` (int) — # de la dernière PR comptée
- `ai_auto_merge_enabled` (bool) — feature flag global

**Une PR est « propre » ssi tous ces critères sont remplis** :
1. Auteur = `alarm-murgat-bot[bot]`
2. Tier 1 + 1.5 + 2 + 3 verts
3. Mergée (ou auto-mergée Phase 4) sans manual edit du commit (vérifiable : `git log --pretty=full master | head -1` doit montrer un seul author + committer = bot)
4. **Pas de revert** dans les **7 jours** suivant le merge
5. **Pas de hotfix** sur les fichiers touchés par cette PR dans les 7 jours suivants
6. Pas de déclenchement d'un auto-rollback sur les 7 jours suivants impliquant un sha qui inclut cette PR

Un job nightly `.github/workflows/ai-streak-evaluator.yml` :
- Évalue les PRs bot mergées il y a exactement 7 jours
- Met à jour `ai_clean_streak` (incrémente si OK, reset à 0 sinon)
- Si `ai_clean_streak >= 10` ET pas de bug remonté en prod → autorise auto-merge sans `ai:approved`

**Garde-fou** :
- Limite de **blast radius dure** : auto-merge ne marche QUE si le diff touche uniquement la zone autorisée (cf denylist actuel). Et **uniquement** si le diff fait < 100 lignes (anti-PR géante non revue).
- L'humain peut **désactiver** l'auto-merge à tout moment via `system_config.ai_auto_merge_enabled = false`.
- Toute auto-merge déclenchée logue un event `kind=ai_auto_merge` dans une table dédiée (ou `audit_events` existante).

### Alternatives considérées

- **Bot promeut `:stable`** : techniquement faisable, refusé politiquement V1 (alarme critique zero-bug → humain dans la boucle pour le pas dans la prod).
- **`ai_clean_streak` calculé en JSON dans `.github/`** : versionné = audit-friendly, mais pas live (besoin de PR pour bump). Pire UX pour l'humain qui veut désactiver. **Rejeté** (Postgres > fichier).
- **10 PRs propres = trop strict** : seuil arbitraire (tiré de AI_STRATEGY.md). À recalibrer après 30 PRs bot total ; si le taux propre est ~ 100 %, on peut baisser le seuil ; si ~ 50 %, le monter.

### Questions ouvertes

- **Q7.1** Définition exacte de « hotfix » dans le critère 5 : tout commit qui touche ≥ 1 fichier en commun avec la PR évaluée ? Ou seulement les commits avec `fix(` au début du message ? **À trancher**.
- **Q7.2** Si une PR bot fait 80 lignes mais touche 4 fichiers et un seul est dans la denylist (rare car la denylist devrait fail tôt), la PR est-elle « propre » ? Réponse défaut : non, fail le streak — mais à confirmer.
- **Q7.3** Doit-on ajouter un **gate humain post-Phase 4** pour la promo `:stable` du **premier** sha qui contient une PR auto-mergée bot ? Idée : labellisation `ai-touched` sur le sha, qui force l'humain à confirmer explicitement à la promo. **Forte recommandation** comme garde-fou supplémentaire.
- **Q7.4** Que se passe-t-il si l'humain pose le label `ai:approved` sur une PR bot **alors que** `ai_auto_merge_enabled=false` ? Le label `ai:approved` doit l'emporter (workflow Phase 4 actuel). À documenter explicitement.

---

## 8. Plan d'implémentation suggéré (séquence de PRs)

> Ordre proposé. Chaque PR est petite, indépendante, mergeable séparément, testable seule.

| PR | Titre | Fichiers touchés | Bloquant pour |
|---|---|---|---|
| 1 | `ci(cd): workflow build GHCR sur push master` | `.github/workflows/build.yml` (nouveau), `.dockerignore` (peut-être ajustement) | PR 2 |
| 2 | `infra(cd): variabilisation docker-compose pour image:tag` | `docker-compose.yml` (`build:` → `image: ${REGISTRY}/...:${IMAGE_TAG:-stable}`), `.env.prod.node{1,2,3}` (ajout `REGISTRY`/`IMAGE_TAG`) | PR 3 |
| 3 | `infra(cd): systemd timer pull avec lock` | `infra/onsite/systemd/alarm-cd-pull.service`, `…timer`, `scripts/alarm-cd-pull.sh` | PR 4 |
| 4 | `feat(cd): table deployment_events + endpoint admin` | `backend/app/models.py`, `backend/app/api/deployments.py` (nouveau), `backend/app/templates/deployments.html` (ou onglet dans `index.html`), migration Alembic | PR 5 |
| 5 | `feat(cd): orchestrateur canary séquentiel + soak time` | `scripts/alarm-cd-orchestrate.sh` (sur OVH), config SSH par WG | PR 6 |
| 6 | `feat(cd): auto-rollback sur health/restart-loop/lag` | enrichissement de `alarm-cd-orchestrate.sh`, hooks healthcheck | PR 7 |
| 7 | `ci(cd): workflow promote-stable.yml manuel` | `.github/workflows/promote-stable.yml` | (V1.5) |
| 8 | `feat(cd): notification email rollback + promo` | `backend/app/notifications/cd_email.py`, branchement orchestrateur | (V1.5) |

**V1.5** (à activer après 5 déploiements clean) :
- 9 — ✅ `feat(cd): promotion canary auto après soak vert` — **fait 2026-05-22**.
  - `scripts/alarm-cd-orchestrate.sh` chaîne `alarm-cd-canary.sh` pour les 3 nœuds dans l'ordre §4 (OVH → onsite-2 → onsite-1), halt au 1er fail.
  - Idempotence : state file `/var/lib/alarm/cd/orchestrate.state` mémorise `<digest>\t<outcome>\t<ts>` ; no-op si même digest déjà déployé avec succès, cooldown 1 h après fail.
  - Préflight SSH 3 nœuds + lock `/run/alarm-cd-orchestrate/lock`.
  - Unit systemd `alarm-cd-orchestrate.{service,timer}` sur **OVH uniquement**, timer **disable par défaut** (opt-in opérateur après 5 cycles canary manuels validés).
  - Patch couplé sur `alarm-cd-canary.sh` : le check d'early-exit ne se limite plus à `cache vs registry` (qui devient toujours vrai après le pull-timer V1.5) — il vérifie aussi `running container vs cached :stable`, sinon la chaîne auto serait un no-op silencieux laissant la prod sur l'ancienne image.
- 10 — `feat(ai-bot): ai_clean_streak evaluator + auto-merge sans label après ≥ 10 propres`

**V2** (séparé) :
- Smoke tests automatiques post-promo
- Staging dédié (OVH ?)
- Grafana sur OVH
- Multi-arch arm64
- Cosign signing
- Push FCM `deployment_status` aux apps

---

## 9. Questions ouvertes consolidées

> Tous les `Q*.*` à trancher avant ou pendant l'implémentation. **Décision par défaut entre parenthèses** quand applicable. Listées ici pour relecture facile.

### Build (§1)
- **Q1.1** GHCR public ou privé ? *(public, cohérent avec repo public)*
- **Q1.2** Retention `:sha-<short>` GHCR ? *(50 derniers + tous les ex-`:stable`)*
- **Q1.3** Reproductibilité `Dockerfile.patroni` (apt-pinning) ? *(à auditer)*
- **Q1.4** Cosign signing dès V1 ou V2 ? *(V2 sauf si l'utilisateur est sensible)*

### Promotion (§2)
- **Q2.1** Cooldown 24 h, ajustable ? *(oui, input `bypass_cooldown`)*
- **Q2.2** **Environnement de staging dédié — décision majeure non tranchée** *(forte reco : décider avant Phase 3)*
- **Q2.3** Smoke tests post-promo ? *(différé V2)*

### Pull (§3)
- **Q3.1** Pull `:sha-<short>` aussi pour rollback rapide ? *(oui, les 5 derniers ex-`:stable`)*
- **Q3.2** Délai max sans pull réussi avant alerte ? *(6 h)*
- **Q3.3** Authentification GHCR même si public ? *(oui, anti-rate-limit)*

### Canary (§4)
- **Q4.1** Switchover Patroni préventif avant restart du primary ? *(oui)*
- **Q4.2** Lag < 100 ms atteignable depuis OVH ? *(à mesurer ; relâcher à 1 s si non)*
- **Q4.3** Switchover préventif onsite-2 si primary ? *(oui par symétrie)*
- **Q4.4** Différencier soak backend-only vs patroni ? *(soak +90 s pour patroni)*

### Rollback (§5)
- **Q5.1** Distinguer faux positif post-bascule vs vrai rollback ? *(observation 60 s post-rollback)*
- **Q5.2** Rollback du rollback (ancienne image cassée) — runbook ? *(oui, à rédiger avant prod)*
- **Q5.3** Inclure télémétrie Android dans triggers ? *(différé V2)*

### Observabilité (§6)
- **Q6.1** Logger pulls sans changement ? *(non, bruit)*
- **Q6.2** Adresse email confirmée ? *(à valider avec l'utilisateur)*
- **Q6.3** Bandeau « déploiement » dans l'app Android ? *(non V1)*
- **Q6.4** Rétention events ? *(90 j idem audit_events)*

### Bot IA (§7)
- **Q7.1** Définition exacte de « hotfix » ? *(à trancher)*
- **Q7.2** Mix denylist/zone autorisée si fichiers mixtes ? *(non, fail le streak)*
- **Q7.3** Label `ai-touched` sur sha pour gate manuel ? *(forte reco)*
- **Q7.4** Comportement si label `ai:approved` posé alors que `ai_auto_merge_enabled=false` ? *(label l'emporte ; à documenter)*
- **Q7.5** **Définition exacte de "service mesurablement cassé"** pour mode urgence : les seuils proposés (≥ 2/3 backends 503 sur 5 min, etc.) sont des points de départ. À calibrer après le 1er déploiement réel. Faux positifs trop coûteux (auto-promo qui casse pour rien) — préférer un seuil un peu trop strict qu'un peu trop laxe.
- **Q7.6** Mode urgence sur quels modules ? Restreint à `backend` seul (proposition par défaut), ou aussi `patroni` ? Argument pour exclure patroni : régression Postgres = risque INV-094/092 (perte données / replica désynchro), bien plus grave qu'un bug backend. Argument contre : si le bug bloquant est *dans* patroni, on ne peut pas le fix par mode urgence → besoin humain.
- **Q7.7** Soak express 3 min suffisant ? Retient le critère `/health` mais pas la stabilité replication Patroni (pg_basebackup peut prendre 30 s). Si le canary express touche un replica en cours de sync, le rollback peut se déclencher pour faux positif. Proposition : pour patroni, 5 min mini même en mode urgence.
- **Q7.8** **Préfiltre réseau (Cond 0) — quels endpoints exactement ?** Proposition : 1.1.1.1 + 9.9.9.9 + mesh WG 10.99.0.{2,3} + GitHub API. Mais (a) la dépendance à la résolution DNS de `api.github.com` ajoute un mode de défaillance ; (b) si l'utilisateur a un firewall corporate qui bloque ICMP sortant, les pings échouent en permanence → mode urgence jamais armé. À valider sur la conf réelle du site et OVH.
- **Q7.9** **Vote majoritaire 2/3 — comportement quand un nœud est physiquement coupé ?** Si onsite-2 est éteint (panne hardware), il ne répond pas à `/api/system/peer-health` → vue manquante. Proposition : un nœud injoignable compte comme "vue indisponible", pas comme "vue=cassé". Donc le vote tourne sur 2/3 vues disponibles, et il faut **2/2** d'accord. Devient plus strict, pas moins. À confirmer.
- **Q7.10** **Coût en perf de `/api/system/peer-health` qui ping en continu** : chaque backend doit pinger ses 2 voisins toutes les 30 s. Avec 3 nœuds × 2 voisins = 6 requêtes/30 s = 12 /min en interne. Négligeable, mais à mesurer si le mesh WG sature pour autre chose. Risque de feedback loop si peer-health lui-même devient lent et déclenche les triggers.

### Transversales
- **Q-X1** Déclenchement initial du cluster Patroni : la 1re fois que `start-prod-node.sh` tourne sur les 3 nœuds, **aucun** n'a d'image `:stable` locale. Le timer de pull doit donc avoir tourné au moins une fois avant (ou alors `start-prod-node.sh` accepte un fallback `IMAGE_TAG=sha-<short>`). **À documenter dans le bring-up séquentiel**.
- **Q-X2** Coexistence avec le bring-up actuel `docker compose up --build -d` (qui rebuild localement) : on garde le `--build` comme mode dev et on isole le mode prod via une env var `LOCAL_BUILD=true`, ou on supprime carrément le build local en prod ? Proposition : un nouveau script `scripts/start-prod-node.sh --pull` qui pull plutôt que build, sans toucher au comportement existant tant que les images ne sont pas dans GHCR.
- **Q-X3** Comment gérer une PR qui modifie **simultanément** le code backend ET le `docker-compose.yml` (ex: ajout d'un service) ? Le canary doit refléter ce double changement. Proposition : `docker-compose.yml` est désormais versionné via le clone `/opt/alarm` (déjà le cas), un `git pull` est fait dans `start-prod-node.sh` avant le `up -d`. Le pull-image timer ne suffit plus seul ; il faut aussi un pull-git timer (ou les coupler).

---

## 9bis. Activation V1.5 (runbook opérateur)

> Runbook de l'activation (mai 2026, 3 nœuds, numérotation d'avant le 2026-12-18 : `10.99.0.2` / `.3` = onsite-1 / onsite-2, aujourd'hui `.6` / `.7`). Procédure à appliquer **uniquement après 5 cycles canary manuels validés** (cf §4 — "à activer après 5 déploiements clean"). Sans validation préalable, garder le timer désactivé : la chaîne canary reste pilotée à la main via `./scripts/alarm-cd-canary.sh --node N` un nœud après l'autre.

**Pré-requis (sur OVH uniquement)** :
1. `alarm-cd-pull.timer` actif sur les 3 nœuds (sinon l'image n'est jamais en cache pour le canary).
2. Clé SSH `alarm@OVH` → `alarm@10.99.0.{1,2,3}` fonctionnelle sans password.
   **État constaté 2026-05-22** (vérif live SSH) : aucun de ces 3 paths ne marche aujourd'hui. À mettre en place avant activation :
   - **SSH-from-OVH vers onsite (10.99.0.2 + 10.99.0.3) timeout** : UFW sur onsite n'autorise SSH que depuis `172.16.0.0/16` (LAN site). Ajouter sur chaque onsite : `sudo ufw allow from 10.99.0.0/24 to any port 22 proto tcp comment 'SSH mesh WG (CD orchestrator)'`.
   - **SSH-from-OVH vers OVH lui-même (10.99.0.1) refused** : sshd sur OVH écoute sur `Port 50922` (adaptation cloud OVH cf provisioning §22ter), pas 22. Configurer `~/.ssh/config` du user `alarm` sur OVH : `Host 10.99.0.1\n  Port 50922`.
   - **Pas de clé SSH outbound sur OVH** : `/home/alarm/.ssh/` ne contient que `authorized_keys`. Générer une paire dédiée : `sudo -u alarm ssh-keygen -t ed25519 -N "" -C "alarm-cd-orchestrator" -f /home/alarm/.ssh/id_ed25519`, puis déposer la pubkey dans `authorized_keys` de `alarm@onsite-1` et `alarm@onsite-2` (et sur OVH lui-même pour le self-loop du canary `--node 1`, `--node 3` avant le 2026-12-18).
3. Fichier `/etc/alarm/cd.env` avec `GATEWAY_KEY=<même valeur que `.env.prod.secrets`>` ; mode `640 root:alarm`.

**Activation** :
```bash
# === Etape A — Prereqs SSH (depuis ~/poste admin~ et OVH) ===
# A.1. UFW sur onsite-1 ET onsite-2 (le LAN UFW bloque par defaut le SSH depuis WG)
ssh -i ~/.ssh/alarm_onsite_1 alarm@192.168.1.50 \
  "sudo ufw allow from 10.99.0.0/24 to any port 22 proto tcp comment 'SSH mesh WG (CD orchestrator)'"
ssh -i ~/.ssh/alarm_onsite_2 alarm@192.168.1.51 \
  "sudo ufw allow from 10.99.0.0/24 to any port 22 proto tcp comment 'SSH mesh WG (CD orchestrator)'"

# A.2. Keypair outbound sur OVH (alarm) + ssh_config pour le self-loop sur 50922
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  ssh-keygen -t ed25519 -N "" -C "alarm-cd-orchestrator" -f ~/.ssh/id_ed25519
  cat >> ~/.ssh/config <<EOF
Host 10.99.0.1
  Port 50922
EOF
  chmod 600 ~/.ssh/config
'
# Recuperer la pubkey :
ALARM_CD_PUB=$(ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 'cat ~/.ssh/id_ed25519.pub')
# Distribuer aux 3 noeuds (incl. OVH lui-meme) :
ssh -i ~/.ssh/alarm_onsite_1 alarm@192.168.1.50 "echo '$ALARM_CD_PUB' >> ~/.ssh/authorized_keys && sort -u ~/.ssh/authorized_keys -o ~/.ssh/authorized_keys"
ssh -i ~/.ssh/alarm_onsite_2 alarm@192.168.1.51 "echo '$ALARM_CD_PUB' >> ~/.ssh/authorized_keys && sort -u ~/.ssh/authorized_keys -o ~/.ssh/authorized_keys"
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 "echo '$ALARM_CD_PUB' >> ~/.ssh/authorized_keys && sort -u ~/.ssh/authorized_keys -o ~/.ssh/authorized_keys"
# Verif :
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  for ip in 10.99.0.1 10.99.0.2 10.99.0.3; do
    ssh -o BatchMode=yes -o ConnectTimeout=5 alarm@$ip "echo OK on $(hostname)"
  done
'  # Doit afficher 3 lignes "OK on ..."

# === Etape B — Install scripts + units + sudoers + cd.env (sur OVH uniquement) ===
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  cd /opt/alarm && git pull
  sudo install -m 755 scripts/alarm-cd-orchestrate.sh /usr/local/bin/alarm-cd-orchestrate
  sudo install -m 755 scripts/alarm-cd-canary.sh      /usr/local/bin/alarm-cd-canary.sh
  sudo install -m 755 scripts/alarm-cd-rollback.sh    /usr/local/bin/alarm-cd-rollback.sh
  sudo install -m 644 infra/onsite/systemd/alarm-cd-orchestrate.service /etc/systemd/system/
  sudo install -m 644 infra/onsite/systemd/alarm-cd-orchestrate.timer   /etc/systemd/system/
  sudo install -m 440 infra/onsite/sudoers/alarm-cd                     /etc/sudoers.d/alarm-cd
  sudo visudo -c                              # doit afficher "parsed OK"
  sudo install -d -m 750 -o root -g alarm /etc/alarm
  GATEWAY_KEY=$(grep "^GATEWAY_KEY=" /opt/alarm/.env.prod.secrets | cut -d= -f2)
  echo "GATEWAY_KEY=$GATEWAY_KEY" | sudo tee /etc/alarm/cd.env >/dev/null
  sudo chmod 640 /etc/alarm/cd.env && sudo chown root:alarm /etc/alarm/cd.env
  sudo systemctl daemon-reload
'

# === Etape C — Smoke (forcer un cycle pour valider) ===
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  # Le service va detecter que :stable cache == running container sur les 3
  # noeuds -> chaine canary no-op (silent exit 0). Bonne preuve de bon
  # cablage SSH + cd.env + scripts sans rien casser.
  sudo systemctl start alarm-cd-orchestrate.service
  sudo journalctl -u alarm-cd-orchestrate -n 30 --no-pager
'

# === Etape D — Activation du timer (apres validation de l etape C) ===
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  sudo systemctl enable --now alarm-cd-orchestrate.timer
  sudo systemctl is-enabled alarm-cd-orchestrate.timer   # enabled
  sudo systemctl list-timers alarm-cd-orchestrate.timer  # next fire dans < 3 min
'
```

**Désactivation (revert si V1.5 cause des problèmes)** :
```bash
# Sur OVH :
sudo systemctl disable --now alarm-cd-orchestrate.timer
sudo systemctl stop alarm-cd-orchestrate.service
# La chaine canary devient a nouveau manuelle (V1) — alarm-cd-pull.timer
# continue de mettre en cache, mais le restart est pilote a la main.
```

**Diagnostic** :
```bash
# Voir l'etat dernier deploiement orchestre :
cat /var/lib/alarm/cd/orchestrate.state   # <digest>\t<success|partial|failure>\t<unix_ts>
grep . /var/lib/alarm/cd/node*.digest      # digest deploye par noeud (INV-167)
# Voir les events CD cross-noeud :
curl -fsS http://10.99.0.1:8000/api/deployments/state -H "Authorization: Bearer <admin_token>"
# Forcer un cycle (apres mise a jour du :stable sans attendre le tick timer) :
sudo systemctl start alarm-cd-orchestrate.service
```

**Réinstallation après modification de l'orchestrateur ou de son timer** (à la main : `install.sh`/`alarm-host-sync` ne posent pas ces units). **À faire après le merge du 2026-11-09** (tick 15 min → 2 min, no-op sans verrou ni sonde) :
```bash
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  cd /opt/alarm && git pull
  sudo install -m 755 scripts/alarm-cd-orchestrate.sh /usr/local/bin/alarm-cd-orchestrate
  sudo install -m 644 infra/onsite/systemd/alarm-cd-orchestrate.service /etc/systemd/system/
  sudo install -m 644 infra/onsite/systemd/alarm-cd-orchestrate.timer   /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl restart alarm-cd-orchestrate.timer
  systemctl list-timers alarm-cd-orchestrate.timer   # next fire dans < 3 min
  systemctl cat alarm-cd-orchestrate.timer | grep -E "^(OnUnitActiveSec|RandomizedDelaySec)="   # 2min / 30s
'
```
Sans cette réinstallation, OVH garde le timer 15 min : la promotion rapide (§2) marche quand même, mais OVH n'annonce la version qu'au tick suivant (jusqu'à ~17 min).

---

## 9ter. Panne contrôlée (INV-176..179, 2026-10-30)

L'onglet Tests (admin) demande l'**arrêt réel** d'un nœud ou d'un site (`stop`) ou la **coupure de son tunnel WireGuard `wg0`** (`netcut`) pendant 1 à 10 min (`POST /api/chaos`, table `chaos_requests`). Le runner `scripts/alarm-chaos.sh` (timer `alarm-chaos.timer`, 1 min, **OVH uniquement**, livré désactivé) réclame la demande sur le leader (`GET /internal/chaos/next`, clé passerelle), qui **rejoue les garde-fous** : 1..10 min, nœud connu, **jamais deux voteurs etcd** (`etcd_voters` ; Izeron entier refusé), aucune alarme en cours, un seul test à la fois (garanti par un index unique partiel), tous les membres de `node_locations` présents et sains dans Patroni (7 depuis le 2026-11-05) (cf. `tests/INVARIANTS.md` INV-176/177). Juste avant d'agir, le runner sonde `http://<IP WG>:2379/health` de **chaque** voteur etcd : un seul KO → `failed`, rien n'est arrêté.

- **Restauration garantie (INV-178)** : sur la cible, **avant** `docker stop $CIDS` : `docker update --restart=always $CIDS` (un reboot de l'hôte pendant la fenêtre relance les conteneurs ; `unless-stopped` ne relance pas un conteneur arrêté à la main) puis `setsid nohup sh -c 'sleep <échéance+60> ; docker start $CIDS ; docker update --restart=unless-stopped $CIDS'`, prouvé par le marqueur `ARMED` puis par un `pgrep` depuis une nouvelle session SSH. Le nœud redémarre même si le runner, OVH ou le réseau disparaissent. À l'échéance, le runner relance lui-même (`docker start` + `unless-stopped`, puis `pkill -f '[a]larm-chaos-<id>$'` désarme la restauration armée de ce seul test) et attend `/health` 200 + membre Patroni `running` (leader) ou `streaming` (replica) (≤ 300 s) → `restored`, sinon `failed`. Tout échec relance aussitôt tous les nœuds déjà touchés.
- **Arrêt anticipé** : bouton « Restaurer maintenant » (`DELETE /api/chaos/{id}` sur un test en cours) ou alarme survenue pendant la fenêtre : le runner interroge `GET /internal/chaos/{id}/abort` juste avant chaque `docker stop` (raison → `failed`, rien de plus n'est arrêté) puis toutes les 10 s et restaure tout de suite (événement `early_restore`, audité).
- **Verrou partagé avec le CD** : `/var/lib/alarm/cd/orchestrate.lock` (`flock -n`), pris par `alarm-cd-orchestrate.sh` **et** `alarm-chaos.sh` (remplace `/run/alarm-cd-orchestrate/lock`, qui disparaissait avec le oneshot) : pas de déploiement pendant un test, pas de test pendant un déploiement (le runner ne réclame rien et réessaie au tick suivant).
- **Résultat (INV-179)** : `GET /api/chaos` = 10 dernières demandes, événements (`started {leader_before}`, `leader_changed`, `restored {leader_after, restore_seconds}`, `failed {reason}`) et `alerts` = `AuditEvent` de la fenêtre (ce que le système a fait pendant la panne). Audit `chaos_requested|cancelled|started|early_restore|restored|failed`.
- **Mode `netcut` — coupure réseau (INV-177/178)** : le runner ne touche pas à docker ; par SSH il lance sur chaque nœud cible `sudo -n /usr/local/bin/alarm-chaos-net cut T×60`. Ce helper **root, sur la cible** (`scripts/alarm-chaos-net.sh`, posé par `infra/onsite/install.sh` donc déployé partout par `alarm-host-sync` ; `sudo -n` autorisé par l'alias `ALARM_CHAOS` de `infra/onsite/sudoers/alarm-cd`, que `install.sh` pose en 440 après `visudo -c -q -f`) vérifie que `wg-quick@wg0` est l'unit active (sinon exit 1, rien n'est touché : couper une unit inactive serait un faux positif), arme **d'abord** le timer systemd transitoire `alarm-chaos-restore` (`systemd-run --on-active=S --timer-property=AccuracySec=1s`, sans `--collect` : jusqu'à 10 tentatives à 30 s d'écart — unit déjà active → rien, sinon `wg-quick down wg0` (interface résiduelle d'un `ExecStop` en erreur) puis `systemctl start wg-quick@wg0` — journalisés par `journalctl -u alarm-chaos-restore`, un échec final reste dans `systemctl --failed`), vérifie qu'il est actif, puis seulement arme la coupure `alarm-chaos-cut` 5 s plus tard (la session SSH du runner passe par `wg0`) et imprime `ARMED`. `AccuracySec=1s` : sans lui, systemd tire un timer jusqu'à 1 min en retard. Armement en échec → exit 1, rien n'est coupé ; arguments invalides (secondes hors 60..720 ou pas en décimal strict, `0777` serait lu en octal par bash) → exit 2. La restauration ne dépend donc ni d'OVH, ni du VPN, ni d'une session SSH. Sans `ARMED` (refus, SSH interrompu après l'armement) → `failed` et `restore` tenté. `abort` relu juste avant chaque `cut` (raison → `failed`, rien de plus n'est coupé). ~20 s après le dernier `cut`, une sonde de `/health` de chaque cible (toute réponse HTTP compte) : elle répond encore → `failed` « coupure non effective » et `restore`. **Arrêt anticipé** : `restore` tenté par SSH ; la cible est normalement injoignable (le runner passe par `wg0`), son timer remet alors `wg0` à l'échéance et l'attente de santé court jusqu'à l'échéance + 300 s. À l'échéance le runner n'a rien à faire à distance : il attend `wait_healthy` (≤ 300 s) → `restored` / `failed` ; chaque cible revenue reçoit `restore`, qui désarme son timer s'il attend encore. `alarm-chaos-net restore` remet `wg0` à la main (même tentative) puis `systemctl stop alarm-chaos-restore.timer` (timer gardé si `wg0` ne revient pas).
  - **Coupure d'OVH refusée en V1** : `netcut node1` (OVH, `node3` avant le 2026-12-18) est refusé par l'API **et** par le runner (il vit sur OVH et n'atteint les cibles que par `wg0` : il serait aveugle, et l'UI servie par OVH avec lui). `stop node1` reste le test « OVH arrêté ».
  - **Risque assumé — nœud passerelle = site aveugle** : couper un nœud qui héberge une passerelle (`gateway_hosts` ; défaut **`node7` = onsite-2, Izeron** et **`node2` = alarm-1, Beaufort** ; `node3` (alarm-2) n'en héberge aucune) rend **ce site aveugle pendant T min : ni alarme par contact sec, ni SMS, ni appels** : la passerelle ne joint plus aucun backend (ses URLs sont les IP `10.99.0.x` de `wg0`, y compris celle de son propre hôte) et met en file. `netcut node7` isole en plus un voteur etcd (un seul : permis). C'est précisément le scénario à observer (alertes INV-144/172, panneau résilience) ; le `confirm()` de l'onglet Tests l'écrit en toutes lettres ; ne pas le lancer pendant une période d'astreinte sensible.

**Prérequis sur les 5 hôtes** : systemd-logind ne doit pas tuer les processus d'une session SSH fermée, sinon la restauration armée disparaît avec la session (le runner le détecte par `pgrep` et refuse le test, qui devient alors impossible). Défaut Debian 12/13 : `KillUserProcesses=no`. À vérifier une fois par hôte (rien, ou `=no`) : `grep -i '^KillUserProcesses' /etc/systemd/logind.conf /etc/systemd/logind.conf.d/*.conf 2>/dev/null`.

**Installation manuelle sur OVH** (comme l'orchestrateur §9bis, prérequis SSH/cd.env identiques ; **pas** posé par `install.sh` — contrairement au helper `alarm-chaos-net` et à la sudoers, qui le sont sur les nœuds cibles) :
```bash
ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 '
  cd /opt/alarm && git pull
  sudo install -m 755 scripts/alarm-chaos.sh /usr/local/bin/alarm-chaos
  sudo install -m 755 scripts/alarm-cd-orchestrate.sh /usr/local/bin/alarm-cd-orchestrate   # nouveau verrou partage
  sudo install -m 644 infra/onsite/systemd/alarm-chaos.service /etc/systemd/system/
  sudo install -m 644 infra/onsite/systemd/alarm-chaos.timer   /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl start alarm-chaos.service && sudo journalctl -u alarm-chaos -n 10 --no-pager   # rien en attente : silencieux
  sudo systemctl enable --now alarm-chaos.timer
'
```
Premier test conseillé : `stop node3` (alarm-2) 2 min, puis `node2` (alarm-1), puis `node1` (= « OVH arrêté », un seul voteur) ; puis `netcut node3` 2 min (vérifier avant : `ssh alarm@10.99.0.3 sudo -n /usr/local/bin/alarm-chaos-net cut 1` doit répondre `usage` et exit 2, preuve que la sudoers et le helper sont posés). Désactivation : `sudo systemctl disable --now alarm-chaos.timer`. Couverture : `tests/unit/test_alarm_chaos.py` (vrai runner, faux `ssh`/`curl`), `tests/unit/test_alarm_chaos_net.py` (vrai helper, faux `systemd-run`/`systemctl`), `tests/integration/test_chaos_inv176.py`, job `smoke-install-chaos` de `cd-install-smoke.yml` (vrai `systemd-run` sur une unit factice : `AccuracySec=1s`, coupure puis restauration, refus si l'unit est inactive ; sudoers lint + `sudo -n`).

---

## 9quater. Configuration dynamique Patroni (etcd) (INV-188, 2026-11-06)

`patroni/patroni.yml` (`bootstrap.dcs`) ne sert **qu'à la création** du cluster. Ensuite, la configuration qui fait foi est la configuration **dynamique**, stockée dans etcd et commune à tous les membres : la modifier sur un membre la change pour tous, et le dépôt ne la voit pas.

Valeurs de la prod (relevées le 2026-11-09 : la configuration dynamique ne contient que les 4 paramètres `archive_*` / `max_slot_wal_keep_size`, plus `use_pg_rewind` depuis le 2026-11-09 ; le reste est la valeur par défaut de Patroni) :

| Clé | Prod | Bootstrap (`patroni.yml`) | Application |
|---|---|---|---|
| `ttl` / `loop_wait` / `retry_timeout` | `30` / `10` / `10` (défaut) | `20` / `8` / `7` — écart assumé : la prod garde les défauts (décision du 2026-11-09), le bootstrap sert au cluster de la CI | Patroni, sans redémarrage |
| `postgresql.use_pg_rewind` | `true` (depuis le 2026-11-09, après essai sur cluster jetable) | `true` | Patroni, sans redémarrage |
| `maximum_lag_on_failover` | `1048576` (défaut) | `1048576` | Patroni, sans redémarrage |
| `postgresql.parameters.max_wal_senders` | `10` (défaut Patroni) | `10` | **redémarrage** |
| `postgresql.parameters.max_replication_slots` | `10` (défaut Patroni) | `10` | **redémarrage** |
| `postgresql.parameters.wal_keep_size` | `128MB` (défaut Patroni) | `128MB` | reload |
| `postgresql.parameters.max_slot_wal_keep_size` | `8GB` | `8GB` | reload |
| `postgresql.parameters.archive_mode` / `archive_command` | `on` / `'true'` toléré (rien n'est archivé) | absents (pas d'archivage) | redémarrage / reload |
| `postgresql.parameters.archive_timeout` | **`0`** tant qu'`archive_command` n'archive rien | absent | reload |

```bash
P="docker exec node1-patroni-1 patronictl -c /etc/patroni/patroni.yml"   # sur OVH (node1) ; nodeN-patroni-1 sur nodeN
$P show-config                                    # lire (ou : curl -s http://10.99.0.N:8008/config)
$P edit-config -p archive_timeout=0 --force       # paramètre PostgreSQL (-p), sans éditeur
$P edit-config -s loop_wait=8 --force             # clé Patroni (-s)
$P list                                           # « Pending restart » = redémarrage nécessaire
```

- **Reload** (paramètre `sighup` : `archive_timeout`, `archive_command`, `wal_keep_size`, `max_slot_wal_keep_size`) : Patroni l'applique seul sur chaque membre en un `loop_wait`, aucune coupure.
- **Redémarrage** (paramètre `postmaster` : `max_wal_senders`, `max_replication_slots`, `archive_mode`, `wal_level`) : `patronictl list` affiche « Pending restart » ; sans alarme active, `$P restart alarm-cluster <replica> --force` sur chaque replica, puis bascule planifiée (`$P switchover alarm-cluster --leader <leader> --candidate <replica> --force`, cf. INV-187) avant de redémarrer l'ancien leader.
- **Contrôle** : `alarm-node-check` (INV-186) lit `GET http://<IP WireGuard>:8008/config` chaque jour sur alarm-1 à alarm-4 et passe KO `patroni_archive` si `archive_timeout` est non nul sans vraie `archive_command` (INV-188). Les autres valeurs ne sont pas contrôlées.
- **Incident du 2026-11-06** : `archive_mode on`, `archive_command 'true'` et `archive_timeout '10'` dans la configuration dynamique. PostgreSQL forçait un segment WAL de 16 Mo toutes les 10 s : ~100 Mo/min (~6 Go/h) de WAL quasi vides vers les 6 replicas, 4,6 Go de `pg_wal` sur le leader, replicas de Beaufort (relais OVH) re-clonés après la moindre coupure (INV-168). Corrigé à chaud par `edit-config -p archive_timeout=0 --force` (reload) : ~6 Ko/min.
- **Sauvegardes réelles** (pgBackRest) : projet séparé. Il posera une vraie `archive_command` (et `archive_timeout` s'il le faut) ; le contrôle l'accepte. Depuis le 2026-11-09, dump logique quotidien sans archivage des WAL (§9quinquies, INV-191) : rien ne change ici.
- **Journaux PostgreSQL (suggestion du 2026-11-13, NON appliquée, à décider)** : `logging_collector` est éteint, les journaux de PostgreSQL ne vont qu'au conteneur Patroni et disparaissent à sa recréation (incident INV-197 : cause du blocage d'onsite-1, alors node1, impossible à établir). Proposition : `$P edit-config -p logging_collector=on -p log_filename='postgresql-%a.log' -p log_truncate_on_rotation=on -p log_rotation_age=1d -p log_lock_waits=on --force`. Fichiers dans `log/` du répertoire de données (volume `pgdata`, gardé à la recréation), un par jour de la semaine, écrasés au bout de 7 jours : disque borné. `log_lock_waits` trace toute attente de verrou au-delà de `deadlock_timeout` (1 s), l'hypothèse de l'incident. `logging_collector` est un paramètre `postmaster` : redémarrage de chaque membre, replicas d'abord puis bascule planifiée (comme ci-dessus) ; les autres sont rechargés seuls. Lecture : `docker exec nodeN-patroni-1 ls /var/lib/postgresql/data/patroni/log`.

---

## 9quinquies. Sauvegardes de la base (INV-191, 2026-11-09)

Décision du propriétaire du 2026-11-09 : la base `alarm_db` n'avait **aucune** sauvegarde (la réplication Patroni recopie aussi une suppression ou une migration ratée sur les 7 membres). Restauration à un instant donné (pgBackRest, archivage des WAL) : projet ultérieur.

- **Chaque nuit** (`alarm-db-backup.timer`, 03:00 UTC + jusqu'à 30 min, OVH seulement) : `scripts/alarm-db-backup.sh` (`/usr/local/bin/alarm-db-backup`, en `alarm`) choisit dans `GET :8008/cluster` un replica sain (`streaming` sur la timeline du leader, node1 = OVH d'abord, lu dans son conteneur), sinon le leader ; `pg_dump -Fc` dans `node1-patroni-1` (PostgreSQL 16), vérifié par `pg_restore --list`, renommé `alarm_db-<AAAAMMJJTHHMMSSZ>-<nœud>.dump` dans `/var/lib/alarm/db-backup` (0700, fichiers 0600). 14 jours gardés (après une sauvegarde réussie seulement), copie sur **alarm-1** (node2, `alarm@10.99.0.2:/var/lib/alarm/db-backup`, SSH dans WireGuard), même rétention. Une sauvegarde déjà en cours : tour sauté.
- **Rattrapage** (2026-11-12) : chaque nuit, la copie envoie sur alarm-1 **toutes** les sauvegardes locales qu'il n'a pas (liste lue en un `ssh … ls`, même nom = déjà là, la plus ancienne d'abord, 14 jours au plus) ; après une panne d'alarm-1, les nuits manquées y arrivent à son retour sans geste à la main (`N sauvegardes rattrapées sur alarm-1` dans le journal). Une copie en échec : email qui nomme les sauvegardes non copiées, reprises la nuit suivante.
- **Chaque mois** (`alarm-db-restore-test.timer`, le 1er à 05:00 UTC + jusqu'à 30 min) : la plus récente est restaurée dans un conteneur `postgres:16-alpine` jetable (`--network none`), `users`, `escalation_config` et `system_config` doivent avoir des lignes ; conteneur toujours supprimé.
- **Échec** (sauvegarde, copie ou test de restauration) : email `[ALARME-MURGAT] … en echec (<machine>)` par `/opt/alarm/send-alert-email.py` (même voie SMTP que la supervision disque, secrets `/opt/alarm/.env.prod.*` : indépendante du cluster), unit `failed`. Témoin indépendant d'OVH : `alarm-node-check` sur alarm-1, contrôle `sauvegarde_base` KO si la copie la plus récente a plus de 26 h (INV-186).
- **Pas de chiffrement** : OVH et alarm-1 portent déjà la base en clair (membres du cluster) ; la clé devrait vivre sur OVH pour le test mensuel, et la perdre perdrait les sauvegardes. Fichiers 0600 `alarm`, transport SSH dans WireGuard.

**Installation sur OVH** (à la main comme l'orchestrateur §9bis, prérequis SSH identiques ; une fois le commit promu `:stable`), en `alarm` sur OVH (`ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102`) :
```bash
cd /opt/alarm && { test -f scripts/alarm-db-backup.sh || git pull --ff-only; }   # alarm-host-sync l'a normalement deja aligne
sudo install -m 755 scripts/alarm-db-backup.sh /usr/local/bin/alarm-db-backup
sudo install -m 755 scripts/send-alert-email.py /opt/alarm/send-alert-email.py   # deja pose par install.sh (supervision disque)
sudo install -m 644 infra/onsite/systemd/alarm-db-backup.service infra/onsite/systemd/alarm-db-backup.timer \
  infra/onsite/systemd/alarm-db-restore-test.service infra/onsite/systemd/alarm-db-restore-test.timer /etc/systemd/system/
# Mot de passe de l'utilisateur PostgreSQL `alarm`, lu dans le backend en service, jamais affiche (root:alarm 640)
sudo install -d -m 750 -o root -g alarm /etc/alarm
sudo install -m 640 -o root -g alarm /dev/null /etc/alarm/db-backup.env
docker inspect node1-backend-1 -f '{{range .Config.Env}}{{println .}}{{end}}' \
  | sed -n 's|^DATABASE_URL=postgresql://alarm:\([^@]*\)@.*|PGPASSWORD=\1|p' | sudo tee /etc/alarm/db-backup.env >/dev/null
sudo grep -c '^PGPASSWORD=.' /etc/alarm/db-backup.env                 # 1
ssh -o BatchMode=yes alarm@10.99.0.2 'ls -ld /var/lib/alarm/db-backup'   # drwx------ alarm (pose par install.sh sur alarm-1 = node2)
echo "Test de la voie d'alerte des sauvegardes" | /opt/alarm/send-alert-email.py "[ALARME-MURGAT] Test alerte sauvegarde (OVH)"
#   -> « email OK » attendu ; « SMTP incomplet » : /opt/alarm/.env.prod.secrets pas lisible par alarm (chown alarm, 600)
docker pull postgres:16-alpine
sudo systemctl daemon-reload
sudo systemctl start alarm-db-backup.service && sudo journalctl -u alarm-db-backup -n 20 --no-pager   # Source, Sauvegarde OK, Copie OK
sudo systemctl start alarm-db-restore-test.service && sudo journalctl -u alarm-db-restore-test -n 5 --no-pager   # Test de restauration OK
sudo systemctl enable --now alarm-db-backup.timer alarm-db-restore-test.timer
systemctl list-timers 'alarm-db-*'
```
**Sur alarm-1** : rien à la main en temps normal (`alarm-host-sync` applique `install.sh`, qui crée `/var/lib/alarm/db-backup` en `0700 alarm`, et le nouveau contrôle). Si la copie échoue avant ce passage : `sudo install -d -m 700 -o alarm -g alarm /var/lib/alarm/db-backup`. Contrôle : `sudo alarm-node-check | grep sauvegarde_base` (KO « aucune copie » jusqu'à la première sauvegarde, puis OK).

**Restaurer** (perte ou corruption de données ; de préférence sans alarme en cours). La base restaurée est créée **à côté** (`alarm_db_restore`), vérifiée, puis échangée de nom avec `alarm_db`, gardée sous `alarm_db_avant_restauration` : retour arrière possible, coupure de quelques secondes. Tout se fait en `alarm` (propriétaire de `alarm_db`, droit `CREATEDB`), sans superutilisateur. Procédure essayée le 2026-11-09 sur un conteneur PostgreSQL 16 jetable, avec une session ouverte pendant l'échange (pas sur le cluster de prod).
```bash
# Sur OVH (node1) en alarm. OVH perdu : sur alarm-1, memes chemins, avec N=node2 IP=10.99.0.2
N=node1 IP=10.99.0.1
ls -l /var/lib/alarm/db-backup/                                  # choisir la sauvegarde
F=/var/lib/alarm/db-backup/alarm_db-<AAAAMMJJTHHMMSSZ>-<noeud>.dump
export PGPASSWORD=$(docker inspect $N-backend-1 -f '{{range .Config.Env}}{{println .}}{{end}}' \
  | sed -n 's|^DATABASE_URL=postgresql://alarm:\([^@]*\)@.*|\1|p')
read -r LN L < <(curl -fsS http://$IP:8008/cluster | python3 -c 'import json,sys; m=next(m for m in json.load(sys.stdin)["members"] if m["role"]=="leader"); print(m["name"], m["host"])')
[ "$LN" = "$N" ] && L=127.0.0.1                                  # leader local : dans son conteneur (ufw)
P="docker exec -i -e PGPASSWORD $N-patroni-1"
$P pg_restore --list < "$F" | head -5                            # archive lisible
$P psql -h "$L" -U alarm -d postgres -c 'CREATE DATABASE alarm_db_restore'
$P pg_restore -h "$L" -U alarm -d alarm_db_restore --no-owner --exit-on-error < "$F"
$P psql -h "$L" -U alarm -d alarm_db_restore -c 'SELECT count(*) FROM users' -c 'SELECT position, user_id FROM escalation_config ORDER BY 1'
# Echange de nom : les sessions ouvertes sur alarm_db sont coupees
$P psql -h "$L" -U alarm -d postgres -v ON_ERROR_STOP=1 <<'SQL'
ALTER DATABASE alarm_db WITH ALLOW_CONNECTIONS false;
SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = 'alarm_db';
ALTER DATABASE alarm_db RENAME TO alarm_db_avant_restauration;
ALTER DATABASE alarm_db_restore RENAME TO alarm_db;
SQL
# Redemarrer les 7 backends : ceux des replicas gardent sinon leurs connexions vers l'ancienne base ;
# au demarrage, le backend applique ses migrations (sauvegarde d'une version plus ancienne). Depuis OVH
# (cle SSH de l'orchestrateur) ; depuis alarm-1 : `docker restart nodeN-backend-1` sur chaque noeud.
for n in 1 2 3 4 5 6 7; do ssh -o BatchMode=yes alarm@10.99.0.$n "docker restart node$n-backend-1"; done   # nodeN = 10.99.0.N
```
Retour arrière : même échange de noms dans l'autre sens (`ALTER DATABASE alarm_db_avant_restauration WITH ALLOW_CONNECTIONS true`, puis les deux `RENAME`), puis redémarrer les backends. Une fois la restauration validée : `DROP DATABASE alarm_db_avant_restauration`.

**Diagnostic** :
```bash
sudo journalctl -u alarm-db-backup -n 50 --no-pager     # derniere sauvegarde : source, taille, copie, retention
sudo journalctl -u alarm-db-restore-test -n 20 --no-pager # dernier test de restauration
sudo ls -l /var/lib/alarm/db-backup/                     # OVH ; sur alarm-1 : meme chemin
sudo -u alarm alarm-db-backup --restore-test             # test de restauration a la demande
systemctl list-timers 'alarm-db-*'
```
Désactivation : `sudo systemctl disable --now alarm-db-backup.timer alarm-db-restore-test.timer` (le contrôle `sauvegarde_base` d'alarm-1 passe alors KO le lendemain). Couverture : `tests/unit/test_db_backup.py`, `tests/unit/test_node_check.py`.

---

## 9sexies. etcd : compaction, défragmentation, taille de la base (INV-196, 2026-11-13)

**Constat du 2026-11-13** : ~1716 Mo par voteur, tout utilisé (`dbSizeInUse` = `dbSize`), 13 clés à la révision 4,69 millions. Aucune compaction n'était configurée : etcd gardait chaque révision des clés de Patroni. À 2 Gio (quota par défaut, `--quota-backend-bytes` non fixé), etcd lève l'alarme `NOSPACE` et refuse toute écriture : Patroni perd sa clé leader, plus aucune écriture dans le cluster.

- **Compaction automatique** : `ETCD_AUTO_COMPACTION_MODE=periodic`, `ETCD_AUTO_COMPACTION_RETENTION=1h` sur le service `etcd` de `docker-compose.yml` (tous les projets qui lancent etcd : les voteurs de prod node1, node4, node5 depuis le jour du déménagement, node6/node7 avant, dev, CI). Compaction toutes les heures, une heure gardée.
- **Elle ne défragmente pas** : le fichier garde sa taille, les pages libérées sont réutilisées, il cesse donc de grossir. Seule `etcdctl defrag` (ci-dessous) réduit le fichier.
- **Surveillance** : le backend leader lit `POST /v3/maintenance/status` de chaque voteur de `ETCD_HOSTS` à chaque tick (60 s). `dbSize` d'un voteur à 1024 Mo ou plus → email « etcd : base à N Mo sur 2048 » ; alarme `NOSPACE` → email « etcd plein (NOSPACE) ». Un email par épisode et par niveau ; réarmé quand tous les voteurs sont sains. Sans leader (NOSPACE), l'email INV-170 de chaque nœud le dit.

Variables communes (sur OVH ; `nodeN-…-1` sur nodeN) :
```bash
E="docker exec node1-etcd-1 etcdctl"
ALL="--endpoints=http://10.99.0.1:2379,http://10.99.0.4:2379,http://10.99.0.5:2379"   # node1, node4, node5 (jour du déménagement ; .6/.7 avant)
P="docker exec node1-patroni-1 patronictl -c /etc/patroni/patroni.yml"
$E $ALL endpoint status -w table   # DB SIZE, IS LEADER, ERRORS (alarm:NOSPACE)
$E $ALL endpoint health            # 3 sains
$E $ALL alarm list                 # vide attendu
```
Ne pas répéter `--endpoints` (les valeurs s'ajoutent) : `$E $ALL` ou `$E --endpoints=<un voteur>`, jamais les deux.

### Appliquer la compaction automatique (une fois, après le merge d'INV-196)

etcd ne lit ces variables qu'au démarrage : il faut **recréer** son conteneur sur chaque voteur. **Le CD ne le garantit pas.** Sur un voteur, `start-prod-node.sh --pull` (lancé par le canary) fait `docker compose up -d` de tous les services, ce qui recrée etcd si sa configuration a changé. Mais il ne passe que quand l'image `:stable` change, et il lit le `docker-compose.yml` du checkout `/opt/alarm`, mis à jour à part par `alarm-host-sync` (INV-141) : rien ne garantit que ce checkout est à jour quand le canary passe. D'où la recréation à la main, **un voteur à la fois, jamais deux** (2 sur 3 pendant la recréation, marge 0, INV-090), les deux followers etcd d'abord, le leader etcd en dernier. Seul etcd est recréé (`--no-deps`) : Patroni et le backend ne bougent pas, aucune bascule Patroni (INV-187).

```bash
# 0. OVH : CD et panne contrôlée en pause
systemctl is-active alarm-chaos.timer                    # noter : à relancer à la fin seulement s'il était actif
sudo systemctl stop alarm-cd-orchestrate.timer alarm-chaos.timer
systemctl is-active alarm-cd-orchestrate.service         # « inactive » (sinon attendre la fin du passage)
$E $ALL endpoint status -w table                         # IS LEADER : ce voteur passe en dernier
$E $ALL endpoint health && $P list                       # 3 sains, un leader, replicas streaming

# 1. Sur la machine du voteur (OVH = node1, onsite-1 = node6, onsite-2 = node7), N = son numéro
cd /opt/alarm
grep -c ETCD_AUTO_COMPACTION docker-compose.yml          # 2 ; sinon checkout pas à jour (git log -1) : attendre alarm-host-sync
docker inspect nodeN-etcd-1 --format '{{range .Config.Env}}{{println .}}{{end}}' | grep AUTO_COMPACTION
#   déjà les 2 variables : le CD l'a recréé, rien à faire sur ce voteur
set -a && . ./.env.prod.secrets && set +a                # sinon compose refuse (SECRET_KEY)
docker compose --env-file .env.prod.nodeN -p nodeN up -d --no-deps etcd
docker inspect -f '{{.State.Health.Status}}' nodeN-etcd-1   # répéter jusqu'à « healthy »
docker logs --since 5m nodeN-etcd-1 2>&1 | grep -o '"auto-compaction-[a-z]*":"[^"]*"' | sort -u
#   "auto-compaction-mode":"periodic", "auto-compaction-retention":"1h0m0s"

# 2. OVH, avant le voteur suivant
$E $ALL endpoint health && $P list                       # 3 sains, un leader, replicas streaming

# 3. Après les 3 voteurs (OVH)
sudo systemctl start alarm-cd-orchestrate.timer          # + alarm-chaos.timer s'il était actif à l'étape 0
```
Vérifier aussi, sur chaque nœud après le déploiement de cette version, que le backend a reçu les voteurs : `docker exec nodeN-backend-1 printenv ETCD_HOSTS` (vide → la surveillance est sautée sur ce nœud jusqu'à sa prochaine recréation ; pour la forcer : `docker compose --env-file .env.prod.nodeN -p nodeN up -d --no-deps backend`, secrets sourcés, Patroni intact). Une heure après, la compaction a tourné : `docker logs nodeN-etcd-1 2>&1 | grep -c "finished scheduled compaction"` ≥ 1.

### Compacter et défragmenter à la main (procédure du 2026-11-13)

À faire quand l'email INV-196 arrive, ou si `endpoint status` montre une base proche de 2048 Mo. Sans alarme active, et jamais pendant un déploiement (orchestrateur en pause, étape 0 ci-dessus).

```bash
# 1. Compaction de tout l'historique jusqu'à la révision courante : une seule fois, pour tout le cluster
REV=$($E --endpoints=http://10.99.0.1:2379 endpoint status -w json \
      | python3 -c 'import sys,json;print(json.load(sys.stdin)[0]["Status"]["header"]["revision"])')
$E --endpoints=http://10.99.0.1:2379 --command-timeout=30m compaction --physical "$REV"
#   plusieurs minutes sur ~4,7 M de révisions : le délai par défaut (5 s) ne suffit pas
$E $ALL endpoint health && $P list

# 2. Défragmentation, UN membre à la fois : les deux followers etcd, puis le leader etcd (IS LEADER)
$E $ALL endpoint status -w table
$E --endpoints=http://<follower 1>:2379 --command-timeout=10m defrag
$E $ALL endpoint health && $P list                       # 3 sains, un leader Patroni, replicas streaming
$E --endpoints=http://<follower 2>:2379 --command-timeout=10m defrag
$E $ALL endpoint health && $P list
$E --endpoints=http://<leader etcd>:2379 --command-timeout=10m defrag
$E $ALL endpoint health && $P list
$E $ALL endpoint status -w table                         # DB SIZE réduite sur les 3

# 3. Seulement après une alarme NOSPACE : elle reste après compaction et défragmentation
$E $ALL alarm list
$E $ALL alarm disarm
$E $ALL alarm list                                       # vide ; puis $P list : un leader
```
- La compaction n'est pas bloquée par NOSPACE ; la défragmentation non plus.
- Un membre en défragmentation ne sert plus aucune requête : les deux autres tiennent le quorum. **Jamais** `defrag --cluster` ni deux membres à la fois.
- Répété sur un etcd 3.5.17 jetable (quota 2 Mo) le 2026-11-13 : compaction, défragmentation (2,7 Mo → 324 ko), alarme NOSPACE présente jusqu'à `alarm disarm`, écritures acceptées ensuite.

---

## 10. Métriques de réussite Phase 3

Pour considérer Phase 3 « livrée », tous ces points doivent être verts :

1. ✅ Promotion `:stable` manuelle exécutable en < 30 s à partir d'un sha donné
2. ✅ Pull-timer détecte un nouveau `:stable` en ≤ 5 min sur les 3 nœuds
3. ✅ Canary séquentiel complet (3 nœuds) en < 1 h pour un déploiement standard backend-only
4. ✅ 5 déploiements consécutifs sans rollback (= confiance baseline)
5. ✅ 1 rollback déclenché volontairement (test de bout en bout) avec retour à l'état précédent en < 5 min, email reçu, event loggué
6. ✅ Aucun déclenchement de INV-085 (perte quorum cluster) pendant les 5 déploiements
7. ✅ Aucun déclenchement de INV-ANDROID-308 (heartbeat lost + absence de SMS PING pendant 5 min côté apps) pendant les 5 déploiements
8. ✅ Dashboard `/admin/deployments` affiche l'historique correctement
9. ✅ Procédure de rollback documentée (runbook, où aller chercher quoi)
10. ✅ Question Q2.2 (staging) tranchée et appliquée
11. ✅ Mode urgence (§7) testé en simulation : 1 fix bot + service mesurablement cassé → auto-promo + canary express + retour à la normale en < 15 min, **OU** preuve que le rollback du hotfix s'est bien déclenché si le hotfix lui-même est cassé

À l'inverse, Phase 3 est explicitement **incomplète** sans :
- Auto-promo canary mode normal (V1.5)
- Auto-merge bot après 10 propres (V1.5)
- Staging dédié (V2)
- Grafana / Cosign / multi-arch (V2)

---

## 11. Annexe — Vue d'ensemble du flux de déploiement nominal

> Flux du design V1 (3 nœuds, numérotation d'avant le 2026-12-18 : node3 = OVH, node1 = onsite-1). Aujourd'hui : ordre `1 5 4 3 2` (§4, jour du déménagement), email « déploiement complet » sur le `canary_promoted` portant `"chain_end": true` (§6).

```
[1] Dev pousse sur master
   → workflow build.yml lance
   → publie ghcr.io/.../alarm-{backend,patroni}:sha-abc1234

[2] Tier 1+1.5+2+3 verts sur master
   → tier 4 nightly tourne dans la nuit, vert

[3] >= 24h plus tard, humain juge OK
   → workflow_dispatch promote-stable.yml avec sha=abc1234
   → vérifie tous les prérequis
   → re-tag ghcr.io/.../...:stable -> sha-abc1234
   → INSERT deployment_events (kind=manual_override, status=success, actor=<github_user>)
   → email "promu :stable"

[4] Sur OVH (10.99.0.1), le timer alarm-cd-pull.timer fire à T+0 à T+5min
   → détecte digest distant != local
   → docker pull
   → INSERT deployment_events (kind=pull, status=success, node=node3)

   (idem onsite-2, onsite-1 — les 3 nœuds ont la nouvelle image LOCALE en cache, sans encore l'utiliser)

[5] Orchestrateur (sur OVH) déclenche canary étape 1
   → switchover Patroni si OVH est primary
   → start-prod-node.sh 3 (avec IMAGE_TAG=stable)
   → INSERT deployment_events (kind=canary_start, node=node3)
   → soak 10 min, monitoring critères §4

   Cas A — soak vert :
      → INSERT deployment_events (kind=canary_promoted, node=node3)
      → en V1 : attend confirmation humaine pour l'étape 2
      → en V1.5 : bascule auto vers étape 2

   Cas B — auto-rollback déclenché :
      → tag local :stable revient à digest précédent
      → start-prod-node.sh 3 redémarre avec ancienne image
      → INSERT deployment_events (kind=rollback, node=node3, details_json={trigger: "...", logs: [...]})
      → email
      → halt canary, ne pas updater onsite-2/1

[6] Étape 2 — onsite-2 (idem, avec switchover Patroni si primary)
[7] Étape 3 — onsite-1
[8] INSERT deployment_events (kind=canary_promoted, node=node1, status=success)
   → email "déploiement complet :stable=sha-abc1234"
```

### Annexe bis — flux mode urgence (nuit, bot fix bloquant)

```
[T+0]  03h12 — un bug bloquant se manifeste en prod (ex: /health 503 sur 2/3 backends)
        → opérateur de garde commence à recevoir sonnerie locale après ~5 min sans heartbeat HTTP ni SMS PING (INV-ANDROID-308)
        → email INV-085 part vers direction technique

[T+10] 03h22 — bot IA reçoit l'issue (issue auto-créée par alerting OU report manuel)
        OU bot ré-applique son cycle sur une PR existante d'une issue précédente
        → écrit test RED, fix GREEN, ouvre PR
        → CI tourne (~8 min)

[T+18] 03h30 — CI verte, auto-merge Phase 4 si bot a 10 PRs propres déjà
        → workflow build.yml push :sha-fix01 sur GHCR
        → :stable reste sur l'ancien sha (cassé)

[T+20] 03h32 — détecteur emergency sur OVH, tour 60 s
        → check les 6 conditions (cf §7 mode urgence)
        → toutes vraies : service KO depuis 20 min, PR bot fraîche, CI verte, etc.
        → INSERT deployment_events (kind='emergency_promote')
        → re-tag :stable -> sha-fix01
        → email URGENCE direction technique

[T+21] 03h33 — pull immédiat sur les 3 nœuds (skip timer normal)
        → canary express : OVH (toujours up, sinon pas de détecteur)
        → soak 3 min uniquement (vs 10 min normal)

[T+24] 03h36 — OVH vert, propage vers onsite-2
        → soak 3 min

[T+27] 03h39 — onsite-2 vert, propage vers onsite-1
        → soak 3 min

[T+30] 03h42 — déploiement complet :stable=sha-fix01
        → INSERT deployment_events (kind=canary_promoted, status=success, actor=auto-emergency)
        → email "URGENCE — service rétabli automatiquement"

L'humain au matin :
        → voit l'email URGENCE
        → vérifie deployment_events + logs CI
        → décide : OK on garde, OU revert manuel si le fix bot a un effet de bord pas urgent
```

Dans ce flux, on a remplacé 8 h de service KO + nuit blanche pour l'humain par 30 min de service KO + email à lire au réveil. Trade-off acceptable pour un système alarme critique, **à condition** que les conditions de déclenchement (§7) soient strictes et que le mode urgence reste opt-in (kill switch dans `system_config`).

---

## 12. Dernière mise à jour

- **2026-05-09** — création du document, design initial.
- **2026-05-10** — ajout du **mode urgence** §7 (auto-promo bot conditionnelle si service mesurablement cassé). Issu d'une question utilisateur sur le cas « panne nocturne, bot fix, personne pour valider ». Design : balance bénéfice/risque qui s'inverse quand le statu quo est déjà KO. Voir §11 Annexe bis pour le flux. Q7.5/7.6/7.7 ajoutées.
- **2026-05-10 (suite)** — durcissement mode urgence pour exclure les pannes réseau : ajout **Cond 0 préfiltre réseau** (Internet + mesh WG + GitHub joignables avant tout jugement applicatif), refonte **Cond 1** en **vue cross-nœud avec vote majoritaire 2/3** via nouvel endpoint `/api/system/peer-health`. Distinction explicite 503-explicite vs timeout/refused (réseau-like). Triggers 1b/1c durcis : ne déclenchent que si etcd/Postgres répondent et reportent eux-mêmes l'état dégradé, jamais sur leur silence. Q7.8/7.9/7.10 ajoutées.
- **2026-05-10 (final)** — décision tranchée après 2 rounds d'avocat du diable (mode urgence puis stratégie self-healing alternative). Self-healing **rejeté** (action sans diagnostic, code non-validé, pas de baseline, ROI faible vs SMS-réveil). Mode urgence **retenu** avec : (a) filet de sécurité explicite = suite de tests (tier 1.5 mutation 100 % bloquant), (b) fallback opérateur hors-bande = appel téléphonique vers admin, (c) section "Risques acceptés" formalisant les 4 risques pris en connaissance de cause. La complexité de Cond 0 + vote majoritaire est conservée parce qu'elle protège contre un faux positif net (pannes réseau), distinct des risques liés au bot lui-même.
- **2026-05-22** — **CD V1.5 livré (PR 9 §8)** : `scripts/alarm-cd-orchestrate.sh` + units systemd `alarm-cd-orchestrate.{service,timer}` chaînent automatiquement `alarm-cd-canary.sh` pour les 3 nœuds dans l'ordre §4. Idempotence par state file + cooldown 1 h post-fail. Patch couplé sur `alarm-cd-canary.sh` (check du container en cours d'exécution, pas seulement du cache vs registry — sinon no-op silencieux après pull-timer). Timer `alarm-cd-orchestrate.timer` livré **disable**, à activer explicitement par l'opérateur après 5 cycles canary manuels validés (`sudo systemctl enable --now alarm-cd-orchestrate.timer` sur OVH). Sudoers `infra/onsite/sudoers/alarm-cd` étendu en miroir (`ALARM_CD_INSTALL`, `ALARM_CD_SYSTEMCTL`, `ALARM_CD_JOURNAL`). Smoke test `cd-install-smoke.yml` étend le job au nouvel orchestrateur (RuntimeDirectory/StateDirectory/EnvironmentFile présents, timer disable par défaut, pas de Permission denied, pas de duplication logs).
- **2026-05-22 (vérif live)** — état prod inspecté par SSH avant merge de PR 9. **Constat** : les 3 nœuds tournent `:stable` sha-de1131ac (promu 2026-05-19) depuis 3 jours, `alarm-cd-pull.timer` enabled + active partout, cluster Patroni sain (leader `node1`=onsite-1, replicas sync lag=0). **Pré-requis SSH-from-OVH manquants** : (a) `ufw` onsite n'autorise SSH que depuis LAN 172.16.0.0/16 — ajouter règle `from 10.99.0.0/24` ; (b) `/home/alarm/.ssh/` sur OVH n'a pas de keypair outbound ; (c) sshd OVH écoute `Port 50922` (adaptation cloud), nécessite `~/.ssh/config` pour le self-loop canary `--node 3`. Ces 3 prérequis ajoutés au runbook §9bis. Sans eux, l'orchestrate `Preflight SSH` exit 1 proprement (pas de risque de chaîne incomplète).
- **2026-10-27** — **5 nœuds** : ajout de node4 (alarm-1, 10.99.0.4) et node5 (alarm-2, 10.99.0.5), **non votants** etcd (Patroni + backend, pas d'etcd local). Ordre canary §4 `(3 5 4 2 1)`. `alarm-cd-canary.sh`, `alarm-cd-rollback.sh` et `start-prod-node.sh` acceptent les nœuds 1 à 5. Pour 4/5, ils lancent `up --no-deps patroni backend`. Le preflight SSH de l'orchestrateur couvre les 5 IP : n'installer cette version sur OVH qu'une fois node4/5 en service.
- **2026-11-05** — **7 nœuds** : node6 (alarm-3, 10.99.0.6) et node7 (alarm-4, 10.99.0.7), **non votants**, futurs nœuds d'Izeron (affichés Izeron, physiquement à Beaufort jusqu'au déménagement). Ordre canary §4 `(3 7 6 5 4 2 1)`. `alarm-cd-canary.sh`, `alarm-cd-rollback.sh`, `alarm-cd-orchestrate.sh`, `alarm-chaos.sh`, `start-prod-node.sh` acceptent node6/node7 : **réinstaller à la main sur OVH** les scripts posés en `/usr/local/bin` (§9bis, §9ter). Web : `machine · nœud` et badge « bientôt obsolète » (onsite-1/onsite-2), INV-161.
- **2026-10-29** — **Déploiement indépendant par site** (§4, INV-167) après l'incident node4/5 hors ligne 2 jours (préflight `exit 1` → aucun déploiement, 4 versions bloquées). État par nœud `node<N>.digest`, nœud injoignable reporté sans bloquer les autres ni déclencher de cooldown (outcome `partial`), votants redémarrés seulement si les 3 répondent. Remplace la consigne du 2026-10-27 ci-dessus.
- **2026-10-30** — **Panne contrôlée** (§9ter, INV-176..179) : `scripts/alarm-chaos.sh` + `alarm-chaos.{service,timer}` sur OVH (manuel, désactivé), API `/api/chaos` + `/internal/chaos/*`, carte « Panne contrôlée » dans l'onglet Tests. Verrou de l'orchestrateur déplacé de `/run/alarm-cd-orchestrate/lock` vers `/var/lib/alarm/cd/orchestrate.lock` pour être partagé avec le runner.
- **2026-10-30 (suite)** — **Coupure réseau** (§9ter, INV-177/178 étendus) : mode `netcut` du runner, helper root `scripts/alarm-chaos-net.sh` → `/usr/local/bin/alarm-chaos-net` (timer systemd de restauration armé sur la cible avant la coupure), alias sudoers `ALARM_CHAOS`. `infra/onsite/install.sh` pose désormais la sudoers `alarm-cd` (après `visudo -c -q -f`) et le helper : plus de pose à la main (§3.3 de PROVISIONING_ONSITE). Coupure d'OVH refusée en V1.
- **2026-11-06** — **Configuration dynamique Patroni** (§9quater, INV-188) : valeurs attendues, lecture et modification (`show-config`, `edit-config`, reload ou redémarrage) ; incident `archive_timeout '10'` sans archivage (~6 Go/h de WAL), corrigé à chaud ; contrôle quotidien `patroni_archive` dans `alarm-node-check`.
- **2026-11-09** — **Sauvegardes de la base** (§9quinquies, INV-191, décision du propriétaire) : `scripts/alarm-db-backup.sh` + `alarm-db-backup.{service,timer}` (chaque nuit : `pg_dump -Fc` depuis un replica sain, sinon le leader, vérifié, 14 jours sur OVH, copie sur alarm-1) et `alarm-db-restore-test.{service,timer}` (chaque mois : restauration dans un conteneur jetable) sur OVH, posés à la main ; échec → email (`send-alert-email.py`) ; contrôle `sauvegarde_base` sur alarm-1 (INV-186) ; procédure de restauration à côté puis échange de noms. Pas de chiffrement (justifié §9quinquies). pgBackRest reste un projet ultérieur.
- **2026-11-09** — **Version annoncée ~10 min après le merge au lieu d'~1 h** (choix du propriétaire : l'app attend toujours que le serveur annonce la version, INV-ANDROID-705 ; c'est le pipeline qui accélère). Mesure release 1.9.5 : merge PR #321 14:37:03Z, CD Build fini 14:37:32Z, puis ~35 min de CI master avant `:stable`, pull 5 min, tick orchestrateur 15 min ± 2. (1) **Promotion immédiate** d'un commit au même arbre que sa PR verte (§2, INV-190, `.github/scripts/promote_decision.py`), garde anti-retour-arrière de `:stable` ; (2) **tick orchestrateur 2 min** (gigue 30 s), no-op sans verrou ni réseau ni log (§4, INV-167) ; pull gardé à 5 min (§3). **Réinstaller à la main `alarm-cd-orchestrate.{sh,service,timer}` sur OVH** (§9bis).
- **2026-11-12** — **Rattrapage de la copie des sauvegardes sur alarm-1** (§9quinquies, INV-191, demande du propriétaire) après alarm-1 éteint 2 jours (copies du 11-11 et du 11-12 jamais arrivées, recopiées à la main) : chaque nuit, `alarm-db-backup` copie toutes les sauvegardes locales absentes d'alarm-1, la plus ancienne d'abord. **Réinstaller à la main sur OVH** : `ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 'cd /opt/alarm && git pull --ff-only && sudo install -m 755 scripts/alarm-db-backup.sh /usr/local/bin/alarm-db-backup'`.
- **2026-11-13** — **etcd : compaction automatique et surveillance de la base** (§9sexies, INV-196, demande du propriétaire) après le constat de ~1716 Mo par voteur (révision 4,69 M, aucune compaction ; quota 2 Gio) : `ETCD_AUTO_COMPACTION_MODE=periodic` / `RETENTION=1h` sur le service `etcd`, email du leader quand une base atteint 1024 Mo ou qu'une alarme NOSPACE est active. **Recréer etcd à la main, un voteur à la fois** (le CD ne le garantit pas) ; procédure de compaction et de défragmentation à la main.
- **2026-11-13** — **Un backend primary après chaque bascule et chaque redémarrage** (§4, INV-197, demande du propriétaire) après ~18 min sans écriture (bascule de node3 vers node1, encore sur l'ancienne image). Canary : attente 60 s d'un backend primary, sinon seconde bascule, arrêt du passage (exit 2) et email par `send-alert-email.py` ; jamais de redémarrage sans primary ; logs du backend sauvés avant chaque recréation (`/var/lib/alarm/cd/logs`, 10 gardés). Orchestrateur : leader Patroni avant-dernier, nœuds reportés comptés dans `--pending`. Suggestion `logging_collector` (§9quater), non appliquée. **Réinstaller à la main sur OVH**, hors d'un passage en cours (`systemctl is-active alarm-cd-orchestrate.service` → `inactive`) : `ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 'cd /opt/alarm && git pull --ff-only && sudo install -m 755 scripts/alarm-cd-orchestrate.sh /usr/local/bin/alarm-cd-orchestrate && sudo install -m 755 scripts/alarm-cd-canary.sh /usr/local/bin/alarm-cd-canary.sh && test -x /opt/alarm/send-alert-email.py && echo "Test de la voie d alerte du CD" | /opt/alarm/send-alert-email.py "[ALARME-MURGAT] Test alerte CD (OVH)"'`.
- **2026-11-13** — **OVH mis à jour par `alarm-host-sync`** (INV-141 étendu, décision du propriétaire) après le constat d'`/opt/alarm` figé au 27/10 sur OVH (97 commits). Drop-in `alarm-host-sync.service.d/node3.conf` (`HOST_INSTALLER=infra/node3/install.sh`) : checkout au commit promu, puis seuls les fichiers d'OVH qui ont changé (orchestrateur, canary, rollback, `alarm-cd-pull`, `alarm-db-backup`, `send-alert-email.py`, leurs units, `alarm-host-sync`) ; jamais la pile modem ni la sudoers du site. `--auto` ne démarre jamais un timer arrêté (maintenance) et ne relance qu'un timer actif dont l'unit a changé. Verrou de l'orchestrateur pris avant le checkout : jamais pendant un passage CD ni un test de panne. **Fin des « réinstaller à la main sur OVH »** pour ces fichiers ; `alarm-chaos` reste manuel. Bootstrap, une fois, après le merge : `ssh -p 50922 -i ~/.ssh/alarm_node3 alarm@51.210.105.102 'cd /opt/alarm && git fetch -q origin && git checkout -q --detach origin/master && sudo bash infra/node3/install.sh && sudo systemctl start alarm-host-sync.service'`.
- **2026-12-18** — **Renumérotation : nœud N = `10.99.0.N`** (décision du propriétaire du 2026-12-17, table en tête de document). OVH = node1, alarm-1 à alarm-4 = node2 à node5, onsite-1/2 = node6/node7 ; voteurs etcd node1, node6, node7. `NODES_ORDER=(1 5 4 3 2 7 6)` (mêmes machines, même ordre). Rôle de voteur lu dans `ETCD_INITIAL_CLUSTER` des `.env.prod.nodeN` (plus de règle sur le numéro : `^[4-7]$`, `VOTERS=(1 2 3)`, `case` du rollback) ; IP = `10.99.0.N` partout (plus de table `NODE_IP` ni `NODE_SITE`). Fin de chaîne : `--chain-end` passé par l'orchestrateur au canary du dernier nœud (node6), `"chain_end": true` dans son `canary_promoted`, seul déclencheur de l'email « Déploiement complet » (le backend ne teste plus `node1`). `infra/node3/` renommé `infra/node1/` (drop-in `node1.conf` ; `install.sh` supprime l'ancien `node3.conf`), `21-wireguard-node3.sh` renommé `21-wireguard-node1.sh`. Cluster dev/CI (`.env.node1..3`) inchangé.
- **Jour du déménagement** (PR #299, « NE PAS FUSIONNER AVANT LE JOUR J ») — onsite-1/2 (node6/node7) retirés : `.env.prod.node6/7` supprimés, `NODES_ORDER=(1 5 4 3 2)` (fin de chaîne node2, alarm-1), votants node1, node4, node5 lus dans `ETCD_INITIAL_CLUSTER` ; canary, rollback, `start-prod-node.sh`, runner de pannes et sauvegarde limités à node1..node5 (`10.99.0.1` à `.5`). Procédure : `docs/REPLACE_ONSITE_NODE.md`, « Jour du déménagement ».
