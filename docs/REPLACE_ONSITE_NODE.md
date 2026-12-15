# Remplacer un nœud sur site du cluster de prod

Remplacer onsite-1 ou onsite-2 par une nouvelle machine **sans interrompre le service**.
On remplace **un nœud à la fois** : etcd et Patroni gardent 2 membres sur 3 et les alarmes continuent.

Cible (décisions du propriétaire du 2026-11-05 et du 2026-12-15 ; remplace le plan du 2026-10-22 où alarm-1/alarm-2 devaient remplacer onsite-1/onsite-2) :

| Machine | IP LAN | `NODE_NAME` | IP WireGuard | Site affiché (`node_locations`) | Rôle |
|---|---|---|---|---|---|
| onsite-1 | 192.168.1.50 | node1 | 10.99.0.2 | Izeron | **retiré le jour du déménagement** (plus membre etcd, plus déployé) |
| onsite-2 | 192.168.1.51 | node2 | 10.99.0.3 | Izeron | **retiré le jour du déménagement** ; ses SMS et appels passent par alarm-2 et alarm-4 |
| OVH | 51.210.105.102 | node3 | 10.99.0.1 | OVH | voteur etcd + relais WireGuard |
| alarm-1 | 172.16.1.118 | node4 | 10.99.0.4 | Beaufort | non votant + passerelle Beaufort ; **reste à Beaufort** |
| alarm-2 | 192.168.1.120 (172.16.1.119 à Beaufort avant) | node5 | 10.99.0.5 | Izeron (Beaufort avant) | **voteur etcd** + Patroni + backend + passerelle Izeron (jour du déménagement) |
| alarm-3 | 172.16.1.120 | node6 | 10.99.0.6 | Beaufort | non votant + passerelle Beaufort ; **reste à Beaufort** (définitif, 2026-12-15) |
| alarm-4 | 192.168.1.121 (172.16.1.121 à Beaufort avant) | node7 | 10.99.0.7 | Izeron | **voteur etcd** + Patroni + backend + passerelle Izeron (jour du déménagement) |

- alarm-3 et alarm-4 ont rejoint le cluster comme **non votants** node6 / node7 le 2026-11-05 ([dernière section](#ajouter-un-nœud-non-votant-patroni--backend-sans-etcd)). **Disposition du 2026-12-15** : alarm-3 reste à Beaufort (affiché « Beaufort », #371) ; alarm-2 (node5) et alarm-4 (node7) déménagent à Izeron le jour J. D'ici là, alarm-4 est affiché « Izeron » alors qu'il est **physiquement à Beaufort** (limite assumée, INV-161), et alarm-2 « Beaufort » jusqu'à la fusion de la PR du jour J.
- onsite-1 / onsite-2 restent voteurs etcd et en service jusqu'au déménagement ; l'interface les marque « bientôt obsolète » (`retiring_nodes`, INV-161). **Décision du propriétaire du 2026-11-05 (INV-090)** : les voteurs ne changent que **le jour du déménagement** : node5 / node7 deviennent voteurs (`etcdctl member add`, un à la fois ; node6 / node7 avant le 2026-12-15), node1 / node2 sont retirés d'etcd ; état final 3 voteurs node3, node5, node7. Runbook « Jour du déménagement » et configuration finale : PR brouillon dédiée, à ne fusionner que ce jour-là. **Pas avant** : tant qu'alarm-2/4 sont à Beaufort, tout passe par le relais NODE3, et 5 voteurs (dont 2 à Beaufort) perdraient le leader si OVH tombe. Avant le déménagement, le panneau Résilience montrait ce qu'il corrige : ligne « Legacy débranché (node1 + node2) », sans leader (INV-175) ; elle disparaît avec `retiring_nodes` vide. Les §0-§5 ci-dessous décrivent le remplacement d'un voteur à `NODE_NAME` et IP WireGuard constants.
- Affichage (web, onglets Cluster et Tests ; app Android) : `machine · nœud` (« alarm-3 · node6 ») d'après les clés SystemConfig `node_machines` et `retiring_nodes`, groupé « Izeron », « Beaufort », « OVH », puis « Legacy (Izeron) » en dernier (champ `group`, INV-161) ; un changement de machine ou de site se fait par ces clés, sans redéploiement.

> **2026-10-27** : alarm-1 et alarm-2 sont entrés en prod comme nœuds **non votants** node4 / node5.

Pour remplacer un voteur, on garde le **même `NODE_NAME` et la même IP WireGuard** que le nœud remplacé. Ainsi `.env.prod.nodeN`, `ETCD_INITIAL_CLUSTER`, l'orchestrateur CD (`alarm-cd-orchestrate`, `NODES_ORDER=(3 6 4 7 5)`, `VOTERS=(3 5 7)`) et les URLs de l'app ne changent pas. Seuls changent la clé WireGuard, les clés SSH et l'IP LAN (et `node_machines`, pour l'affichage).

## 0. Avant le jour J (nouvelle machine prête, hors cluster)
- Machine au standard ([`docs/STANDARD_MACHINE.md`](STANDARD_MACHINE.md)), ajoutée au plan (`STD_PLAN` de `infra/onsite/standard.env`, avec le `NODE_NAME` et l'IP WireGuard du nœud remplacé), provisionnée par [`scripts/provision/`](../scripts/provision/README.md) jusqu'à `30-secrets.sh` (`00-base`, `10-harden`, `install.sh`, clé WireGuard). `sudo alarm-node-check` : seuls `wg0`/`wg0_node3` peuvent être KO tant que l'ancien nœud porte l'IP.
- Passerelle : posée et démarrée par `install.sh` sur **chaque** machine (INV-182) ; poser `GATEWAY_KEY` et `GATEWAY_SITE` dans `/etc/alarm-gateway.env` (`docs/PROVISIONING_ONSITE.md` §21). Si la machine porte le modem : modem testé (SMS + appel).
- Timers CD installés : `alarm-cd-pull` (`infra/onsite/systemd/alarm-cd-pull.*`, **non installé par `install.sh`** : posé par `scripts/provision/10-harden.sh`), `alarm-host-sync`, `alarm-gateway-sync`.
- Images `:stable` déjà en cache (`alarm-cd-pull` a tourné une fois).
- Clé WireGuard prod générée (`wg genkey`), mais `wg0` prod **pas encore monté** : l'IP 10.99.0.X est encore portée par l'ancien nœud.
- Secrets copiés depuis l'ancien nœud, mode 600, propriétaire `alarm` :
  - `/opt/alarm/.env.prod.secrets` (même `SECRET_KEY` sur les 3 nœuds) ;
  - `/etc/alarm-gateway.env` : `GATEWAY_KEY` (copié) et `GATEWAY_SITE` (site de la **nouvelle** machine), sur chaque machine.
- Clé SSH de l'orchestrateur NODE3 ajoutée dans `~alarm/.ssh/authorized_keys`, avec la règle ufw `allow from 10.99.0.0/24 to any port 22 proto tcp` (`docs/CD_DESIGN.md` §9bis).
- Vérifier sur le web prod que les 3 nœuds sont sains et qu'**aucune alarme n'est active**.

## 1. Retirer l'ancien nœud
Sur l'ancien nœud :
```bash
cd /opt/alarm && docker compose --env-file .env.prod.nodeN -p nodeN down   # garder les volumes : retour arrière possible
sudo systemctl disable --now wg-quick@wg0 alarm-sms-gateway 2>/dev/null   # libere l'IP WG (+ le modem si node2)
```
Depuis un nœud restant (ici NODE3, etcd sur 10.99.0.1) :
```bash
E="docker exec node3-etcd-1 etcdctl --endpoints=http://10.99.0.1:2379"
$E member list -w table                          # noter l'ID de nodeN
$E member remove <ID_nodeN>
$E member add nodeN --peer-urls=http://10.99.0.X:2380
```
etcd tourne alors à 2 membres actifs sur 3 déclarés : le quorum (2) est tenu. Patroni garde son leader ou en élit un sur les 2 nœuds restants.

Façade publique (INV-199) : sur le VPS, retirer le `BalancerMember` puis le pair `wg0` de l'ancien nœud ([`infra/facade/README.md`](../infra/facade/README.md) « Retirer un nœud ») ; **le jour du déménagement : `10.200.0.5` et `.6` (onsite-1, onsite-2)**.

## 2. Mettre la nouvelle machine dans le mesh
1. Monter `wg0` prod avec l'IP 10.99.0.X et la **nouvelle** clé (`infra/onsite/wg0.conf.example`).
2. Sur NODE3 et sur l'autre nœud sur site, remplacer la clé publique de l'ancien peer par la nouvelle (`infra/onsite/peers.md` §Procédure d'ajout d'un peer), puis `wg syncconf`.
3. Vérifier les poignées de main : `sudo wg show` (latest handshake < 2 min), puis `ping 10.99.0.1`.
4. Mettre à jour la table des clés publiques dans `infra/onsite/peers.md`.

## 3. Démarrer le nouveau nœud
```bash
cd /opt/alarm
ETCD_INITIAL_CLUSTER_STATE=existing ./scripts/start-prod-node.sh --pull N
```
- etcd rejoint le cluster (`existing`). La variable ne sert qu'au premier démarrage : une fois `/etcd-data` initialisé, la valeur par défaut `new` est sans effet.
- Patroni trouve un leader dans etcd et, son volume étant vide, **se clone en replica** depuis lui (basebackup). Rien à faire.
- Passerelle et pile modem : déjà actives (`install.sh`, INV-182). Brancher le modem et l'Arduino suffit (section suivante).

## 4. Vérifier
```bash
$E member list -w table && $E endpoint health --cluster              # 3 membres sains
docker exec nodeN-patroni-1 patronictl list                           # nodeN « replica », lag ~0
curl -s http://10.99.0.X:8000/health                                  # role replica, boucle vivante
```
- Web prod, onglet Cluster : 3 nœuds au vert.
- Nœud passerelle : `Gateway operationnelle`, modem inscrit (icône signal), puis une **alarme de test** complète (SMS → appel → escalade → résolution).
- CD : au prochain tag promu, `alarm-cd-orchestrate` doit passer sur les 3 nœuds (SSH depuis NODE3 OK).

## 5. Retour arrière (nouveau nœud en échec)
1. Nouveau nœud : `docker compose … down`, puis `wg-quick down wg0`.
2. `$E member remove <ID_nouveau>` puis `$E member add nodeN --peer-urls=http://10.99.0.X:2380`.
3. Ancien nœud : remettre son ancienne clé WireGuard comme peer sur les 2 autres nœuds, puis `wg-quick up wg0`.
4. **Vider son volume etcd** : son ancien ID de membre a été retiré. Démarrer avec `ETCD_INITIAL_CLUSTER_STATE=existing ./scripts/start-prod-node.sh --pull N`. Son volume Patroni est conservé et rattrape le leader.

## Ordre conseillé
1. **node1 (onsite-1) en premier** : pas de modem, risque le plus faible.
2. Après 24 h stables, **node2 (onsite-2)**, qui déplace aussi la passerelle SMS/appels.

## Le matériel (modem, Arduino) peut changer de machine
Depuis le 2026-11-05 (INV-182, INV-183, INV-184), chaque machine sur site a la passerelle et la pile modem, actives même sans matériel : le modem SIM7600 et l'Arduino du contact sec se débranchent d'une machine et se rebranchent sur une autre **sans aucune commande**. La passerelle de la machine d'arrivée trouve le modem en 15 s au plus (puis son démarrage) et l'Arduino en 5 s, et les rattache à **son** `GATEWAY_SITE` (le site suit la machine, pas le matériel : vérifier `GATEWAY_KEY` et `GATEWAY_SITE` de la machine d'arrivée). **Plusieurs modems par site** depuis le 2026-11-12 (INV-193) : chaque SMS et chaque appel est réservé par une seule passerelle ; brancher le nouveau matériel avant de retirer l'ancien évite tout trou. Un Arduino déplacé n'alarme qu'après avoir lu son contact fermé une fois (INV-198). Effets attendus sur la machine de départ, une fois chacun : le watchdog tente **une** récupération USB et envoie **un** email « Modem SIM7600 DOWN » (normal, il attend ensuite sans rien toucher ; un reboot ou `sudo rm /run/alarm-modem-seen` lui fait oublier ce modem) ; si l'Arduino est parti, l'email « Passerelle <machine> muette » au bout de 10 min (INV-172 ; la ligne est oubliée après 7 jours). L'en-tête web ne compte plus le modem de l'ancienne machine au bout de 24 h sans rapport (INV-158) ; l'app et l'onglet Cluster la montrent « inconnu » tant que sa ligne `modem_status:<machine>` existe : la supprimer de `system_config` sur le leader si elle gêne. Un modem rebranché sur le même site en moins de 10 min ne déclenche pas l'email « Site … sans modem » (INV-185) ; au-delà, un email part, et le suivant seulement après un retour puis une nouvelle absence.

---

## Ajouter un nœud non votant (Patroni + backend, sans etcd)

Décisions du propriétaire (node4/node5 le 2026-10-27, node6/node7 le 2026-11-05, disposition finale le 2026-12-15) :

| Machine | `NODE_NAME` | IP WireGuard | Site affiché | Rôle |
|---|---|---|---|---|
| alarm-1 | node4 | 10.99.0.4 | Beaufort | Patroni + backend + passerelle du site **beaufort** |
| alarm-2 | node5 | 10.99.0.5 | Izeron (Beaufort avant le jour J) | Patroni + backend ; voteur etcd et passerelle d'Izeron depuis le jour du déménagement |
| alarm-3 | node6 | 10.99.0.6 | Beaufort | Patroni + backend + passerelle du site **beaufort** (définitif, 2026-12-15) |
| alarm-4 | node7 | 10.99.0.7 | Izeron | Patroni + backend ; voteur etcd et passerelle d'Izeron depuis le jour du déménagement |

Un nœud non votant n'a **aucun conteneur etcd** : son Patroni utilise les 3 etcd voteurs (10.99.0.1/.5/.7 depuis le jour du déménagement ; .1/.2/.3 avant) via WireGuard, relayés par NODE3 (`infra/onsite/peers.md`). Le quorum etcd reste 2 sur 3 : perdre le site beaufort ne le touche pas, et `ETCD_INITIAL_CLUSTER` ne change pas. `.env.prod.node4` à `.env.prod.node7` existent dans le repo ; les `PEER_TEST_URLS` des 5 nœuds listent 10.99.0.4 à .7.

1. **Avant** : comme le §0 ci-dessus (provisionnement, timers CD, `.env.prod.secrets`, clé SSH de l'orchestrateur), dans l'ordre de [`scripts/provision/README.md`](../scripts/provision/README.md). WireGuard (`20-wireguard-node.sh` sur la machine, `21-wireguard-node3.sh` sur NODE3) : générer la clé de la machine, déclarer son peer `10.99.0.X/32` **sur NODE3 seulement** (relais, `infra/onsite/peers.md`), noter la clé publique dans `peers.md`. `wg0` monté avec 10.99.0.X, puis vérifier que les votants répondent à travers le relais : `curl -s http://10.99.0.1:2379/health` (idem `.5`, `.7` depuis le jour du déménagement).
2. **Capacité de réplication, une seule fois avant le 1er ajout** : 4 replicas + un clonage dépassent `max_wal_senders=5`. `patroni/patroni.yml` (10) ne sert qu'au bootstrap. À 7 nœuds (6 replicas + un clonage = 7), 10 suffit encore : avant node6/node7, vérifier seulement `$P show-config` (`max_wal_senders: 10`, `max_replication_slots: 10`). Sur le cluster en service, sans alarme active :
   ```bash
   P="docker exec node3-patroni-1 patronictl -c /etc/patroni/patroni.yml"
   $P edit-config --pg max_wal_senders=10 --pg max_replication_slots=10 --force
   $P list                                # « Pending restart » sur chaque membre
   $P restart alarm-cluster <replica> --force   # chaque replica d'abord, le leader en dernier
   ```
3. **Démarrer** : `cd /opt/alarm && ./scripts/start-prod-node.sh --pull N` (N = 4 ou 6 ; 5 et 7 sont voteurs depuis le jour du déménagement), ou `sudo bash scripts/provision/40-join.sh` qui le lance et attend `streaming`. Le script ne lance que `patroni` et `backend` (`--no-deps`). Ni `ETCD_INITIAL_CLUSTER_STATE`, ni `etcdctl member add` : le nœud n'est pas membre etcd. Patroni se clone en replica depuis le leader.
4. **Vérifier** :
   ```bash
   docker compose --env-file .env.prod.nodeN -p nodeN ps   # patroni + backend, PAS d'etcd
   $E member list -w table                                  # toujours 3 membres etcd
   $P list                                                  # nodeN « replica », lag ~0
   curl -s http://10.99.0.X:8000/health                     # role replica
   ```
5. **Passerelle (alarm-1, alarm-3)** : comme un nœud passerelle du §0, avec `GATEWAY_SITE=beaufort` dans `/etc/alarm-gateway.env`. `install.sh` y ajoute `NODE4_URL` à `NODE7_URL` s'ils manquent (sur toutes les passerelles, au prochain `alarm-host-sync`).
6. **CD** : l'orchestrateur suit `NODES_ORDER=(3 6 4 7 5)`. Depuis le 2026-10-29 (INV-167), un non votant (node4 à node7) qui ne répond pas est **reporté au prochain passage** sans bloquer les autres nœuds ; il reçoit la version courante dès qu'il revient (`docs/CD_DESIGN.md` §4, « Déploiement indépendant par site »). Orchestrateur, canary et rollback de NODE3 sont posés par `alarm-host-sync` (INV-141, depuis le 2026-11-13) ; le runner de panne contrôlée (`alarm-chaos.sh`) reste à réinstaller à la main (`docs/CD_DESIGN.md` §9ter) après le merge qui ajoute un nœud.
7. **Affichage** : machine et site viennent de `node_machines` / `node_locations` (SystemConfig, INV-161). Défauts déjà prévus pour node4 à node7 ; une clé enregistrée en base remplace son défaut entier : la compléter si elle existe.

**Retrait** : `docker compose --env-file .env.prod.nodeN -p nodeN down` sur le nœud. Aucun geste etcd. Patroni oublie le membre au bout du TTL.

---

## Ordre des nœuds dans `/etc/alarm-gateway.env` (passerelle, INV-174)

La passerelle cherche le backend primary dans l'ordre `NODE1_URL … NODE7_URL` et **mémorise** le dernier trouvé : en régime établi, une requête ne coûte qu'un `/health` ; après une bascule, l'ancien primary coûte `HTTP_TIMEOUT_SECONDS` (10 s, sa sonde garde la tolérance des échanges) puis le balayage repart dans l'ordre configuré, à 3 s par autre nœud mort (constante du code, INV-174). Tant qu'aucun nœud ne répond `primary` (élection, cluster sans quorum), chaque requête refait le balayage complet à 3 s par nœud. `HTTP_TIMEOUT_SECONDS` (10 s) reste celui des échanges de données et de la sonde du primary mémorisé : ne pas le baisser.

Ordre conseillé (son site d'abord, OVH ensuite, l'autre site en dernier) — **édition manuelle optionnelle**, `install.sh` ne la fait pas :

| Passerelle | `NODE1_URL` | `NODE2_URL` | `NODE3_URL` | `NODE4_URL` | `NODE5_URL` | `NODE6_URL` | `NODE7_URL` |
|---|---|---|---|---|---|---|---|
| Izeron (alarm-2) | `http://10.99.0.5:8000` | `http://10.99.0.7:8000` | `http://10.99.0.1:8000` | `http://10.99.0.4:8000` | `http://10.99.0.6:8000` | (vide) | (vide) |
| Izeron (alarm-4) | `http://10.99.0.7:8000` | `http://10.99.0.5:8000` | `http://10.99.0.1:8000` | `http://10.99.0.4:8000` | `http://10.99.0.6:8000` | (vide) | (vide) |
| Beaufort (alarm-1) | `http://10.99.0.4:8000` | `http://10.99.0.6:8000` | `http://10.99.0.1:8000` | `http://10.99.0.5:8000` | `http://10.99.0.7:8000` | (vide) | (vide) |
| Beaufort (alarm-3) | `http://10.99.0.6:8000` | `http://10.99.0.4:8000` | `http://10.99.0.1:8000` | `http://10.99.0.5:8000` | `http://10.99.0.7:8000` | (vide) | (vide) |

État final, après le jour du déménagement (disposition du 2026-12-15 ; onsite-1/2 et leurs 10.99.0.2/.3 retirés) : le site de la passerelle d'abord (Beaufort `.4`, `.6` ; Izeron `.5`, `.7`), puis NODE3, puis l'autre site. Les noms `NODEx_URL` ne désignent pas un nœud : seule la position compte. « (vide) » = ligne gardée sans valeur (`NODE6_URL=`) : une ligne vide est ignorée, une ligne **absente** de `NODE1_URL` à `NODE3_URL` prendrait le défaut de dev `localhost:800x`, et `install.sh` rajoute toute ligne manquante. Après édition : `sudo systemctl restart alarm-sms-gateway`.

---

## Jour du déménagement : onsite-1/2 retirés, alarm-2/4 voteurs à Izeron

**État final** (décisions du propriétaire du 2026-11-05 et du 2026-12-15, INV-090) : **3 voteurs etcd node3 (OVH), node5 (alarm-2), node7 (alarm-4)**, quorum 2 ; à Beaufort, alarm-1 (node4) et alarm-3 (node6) non votants ; onsite-1/onsite-2 (node1/node2) retirés d'etcd, de Patroni et du CD. alarm-2 et alarm-4 déménagent à Izeron, en `192.168.1.120` et `192.168.1.121` ; alarm-3 reste à Beaufort (`172.16.1.120`, place définitive depuis le 2026-12-15, #371). Une passerelle par machine sur site, deux par site, chacune avec modem et Arduino (INV-193). Pairs WireGuard LAN directs : alarm-2 ↔ alarm-4 à Izeron (les deux voteurs), alarm-1 ↔ alarm-3 à Beaufort. Façade publique (INV-199) sans onsite-1/2 ; app : façade, NODE3, LAN d'Izeron puis de Beaufort (INV-ANDROID-402, APK publié à l'étape 8, le jour même). La PR qui porte cet état (#299, « NE PAS FUSIONNER AVANT LE JOUR J ») n'est fusionnée qu'à l'étape 6.

**Pourquoi ces voteurs** (INV-090) : Beaufort et Izeron ne se parlent que par le relais NODE3. Avec node3 et les deux nœuds d'Izeron, OVH en panne laisse Izeron avec 2 voteurs sur 3 (node5 et node7 se joignent par leur pair LAN) : le leader reste, Beaufort est isolé. Un voteur par site (1 sur 3 de chaque côté) ou 5 voteurs (2 sur 5 de chaque côté) perdraient le quorum partout quand OVH tombe. Izeron entier arrêté = plus de leader, comme avant le déménagement.

Notation (sur NODE3) :
```bash
E="docker exec node3-etcd-1 etcdctl --endpoints=http://10.99.0.1:2379"
P="docker exec node3-patroni-1 patronictl -c /etc/patroni/patroni.yml"
```
Marge = nombre de voteurs etcd qu'on peut encore perdre sans perdre le quorum. Avec la procédure ci-dessous, la marge ne descend **jamais à 0**, sauf pendant le redémarrage d'un voteur par le CD à l'étape 6 (comme tout déploiement à 3 voteurs).

**Répétée pour de vrai le 2026-11-06** (commentaire de la PR #299) : cluster jetable, image prod `alarm-patroni:stable` (Patroni 4.1.5), etcd v3.5.17, etcd et Patroni de node1, node2, node3 et Patroni de node4 à node7 sur les IP WireGuard de la prod, sonde d'écriture sur le leader chaque seconde. Les commandes ci-dessous sont celles qui ont tourné, avec node6 comme premier nouveau voteur : la disposition du 2026-12-15 fait les mêmes gestes avec node5 (seuls le numéro, l'IP WireGuard et la machine changent). Durées mesurées en réseau local : y ajouter la latence du mesh et le temps de passer d'une machine à l'autre. Non répétés : WireGuard (relais NODE3, changement d'IP LAN, pairs LAN), timers systemd, scripts CD (redéploiement simulé dans le même ordre), backends, passerelles, alarmes de test.
**Durées de la prod** : la répétition tournait avec `ttl` 20 / `loop_wait` 8 ; la prod est à **30 / 10 / 10** (`retry_timeout`, INV-188 amendé le 2026-11-09). Liste des membres etcd relue par Patroni toutes les ttl × 10 = **~300 s** (200 s en répétition) ; membre arrêté proprement oublié de `$P list` en **~30 s** (~20 s en répétition).

**Décisions du propriétaire** :
- **Disposition** (2026-12-15) : alarm-2 et alarm-4 déménagent à Izeron et deviennent voteurs ; alarm-1 et alarm-3 restent à Beaufort, non votants. Remplace « alarm-3 et alarm-4 à Izeron » (2026-11-05 au 2026-12-14).
- **IP LAN d'Izeron** (2026-11-30, reportées sur la nouvelle paire le 2026-12-15) : alarm-2 = **`192.168.1.120`**, alarm-4 = **`192.168.1.121`** (`/24`, passerelle `192.168.1.1`).
- **APK** : la liste finale des backends est dans cette PR (INV-ANDROID-402 : façade, NODE3, `192.168.1.120`/`.121`, `172.16.1.118`/`.120`) ; elle part avec la release qui suit la fusion, le jour même (étape 8).
- **Façade publique** (INV-199, #361) : elle reste. Ses membres onsite-1/2 (`10.200.0.5`/`.6`) sont retirés à l'étape 5 ; alarm-2/4 gardent leurs adresses `wg1` `10.200.0.8`/`.10` (voir l'étape 1).

**Prérequis** :
- **alarm-2 et alarm-4 allumés, à Beaufort, au moins la veille** : alarm-2 est éteint depuis le 2026-11-27, alarm-4 depuis le 2026-11-25. Après le démarrage, vérifier : `$P list` → node5 et node7 « replica » `streaming`, lag ~0 (un replica resté `running` sur une ancienne timeline est re-cloné seul après 10 min, INV-168 ; sinon `$P reinit alarm-cluster nodeN --force`) ; `cat /var/lib/alarm/cd/host-sha` = dernier commit de master (`alarm-host-sync`) ; sur NODE3, `/var/lib/alarm/cd/node5.digest` et `node7.digest` = digest courant (le CD les a rattrapés, INV-167) ; `sudo alarm-node-check` sans KO nouveau ; `sudo wg show wg1 latest-handshakes` < 2 min (façade). alarm-4 a déjà `GATEWAY_SITE=izeron` : à Beaufort, ne lui brancher aucun Arduino câblé au contact sec de Beaufort (il alarmerait pour Izeron).
- Aucune alarme active ; `$E endpoint health --cluster` → node1, node2, node3 sains ; `$P list` → node4 à node7 « replica » `streaming`.
- **`192.168.1.120` et `.121` libres à Izeron**. `60-change-ip.sh` refuse une adresse qui répond déjà, mais il tourne à Beaufort, où le LAN d'Izeron n'est pas joignable : il ne voit donc pas un conflit à Izeron. Vérifier avant, depuis onsite-1 ou onsite-2 (sur le LAN d'Izeron) :
  ```bash
  for ip in 192.168.1.120 192.168.1.121; do ping -c2 -W1 $ip; ip neigh show $ip; done
  #   attendu pour chacune : 100% packet loss, et ip neigh vide, FAILED ou INCOMPLETE (aucune adresse MAC : personne ne la porte)
  ```
  Et, dans l'interface de la box d'Izeron, que `.120` et `.121` sont **hors de la plage DHCP** (sinon les réserver, ou réduire la plage) : un appareil pourrait les recevoir plus tard.
- **APK** : l'APK en service (1.9.12, 1.9.13) essaie la façade, NODE3, puis onsite-1/2 (`192.168.1.50`/`.51`, morts après l'étape 5), puis Beaufort `172.16.1.118` à `.121` (alarm-1 à alarm-4 ; `.119` et `.121` morts après l'étape 1). Pendant et après le jour J, il joint donc le cluster par la façade ou NODE3 (Internet), et à Beaufort sans Internet par alarm-1 et alarm-3 ; seul le secours LAN d'Izeron sans Internet manque, jusqu'au nouvel APK de l'étape 8.
- **Pairs WireGuard LAN d'aujourd'hui**, tous à Beaufort : alarm-1 ↔ alarm-2 (historique) et alarm-3 ↔ alarm-4 (2026-11-23). Sur chacune des quatre machines, relever `sudo wg show wg0 allowed-ips` (pairs `/32` présents) et `sudo wg show wg0 public-key` (clé publique, pour les nouveaux pairs). Un pair absent n'a rien à retirer.
- Matériel d'Izeron prêt : un modem (avec SIM) et un Arduino par machine, alarm-2 et alarm-4, et le câblage du contact sec. Si alarm-2 porte un modem ou un Arduino de Beaufort, il reste à Beaufort : le brancher sur alarm-1 ou alarm-3 **avant** de le débrancher d'alarm-2 (INV-193, INV-198).
- Aucune autre fusion sur master d'ici l'étape 6 : l'étape 6 vérifie que chaque machine est au commit de cette PR.

**Facultatif, n'importe quel jour avant le jour J : pair LAN alarm-1 ↔ alarm-3 à Beaufort.** Les deux machines sont déjà à leur place définitive et ne votent pas : ce pair se pose sans attendre, sans toucher aux pairs d'aujourd'hui (un `/32` de plus de chaque côté, IP différentes) et sans effet sur le quorum ; il garde le trafic node4 ↔ node6 sur le LAN au lieu du relais NODE3. Sur alarm-1, ajouter à `/etc/wireguard/wg0.conf` (sur alarm-3, le symétrique : clé publique d'alarm-1, `AllowedIPs = 10.99.0.4/32`, `Endpoint = 172.16.1.118:51820`) :
```
[Peer]
# alarm-3 (node6), pair LAN de Beaufort
PublicKey = <sudo wg show wg0 public-key, sur alarm-3>
AllowedIPs = 10.99.0.6/32
Endpoint = 172.16.1.120:51820
```
Puis, sur chacune, `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'` (en root : `wg0.conf` est en 600). Vérifier sur alarm-1 : `sudo wg show wg0 latest-handshakes` (alarm-3 < 2 min) et `ping -c3 10.99.0.6` < 1 ms (par NODE3 : ~30 ms). En cas de doute, retirer les deux blocs et `wg syncconf` : le trafic repasse par NODE3. Posé avant le jour J, sauter ce geste à l'étape 1.

**0. Mettre l'orchestrateur en pause** (NODE3) : `sudo systemctl stop alarm-cd-orchestrate.timer` (et `alarm-chaos.timer` s'il est actif : noter s'il l'était). Aucun déploiement ne doit relancer etcd ou Patroni pendant la bascule.
Marge : 3 voteurs (node1, node2, node3), quorum 2 → **marge 1**.

**1. alarm-2 puis alarm-4 à Izeron (toujours non votants), une machine à la fois.**
- **D'abord, retirer les pairs LAN de Beaufort qui visent alarm-2 et alarm-4**, des deux côtés (`docs/STANDARD_MACHINE.md` §9.3 : un `/32` périmé ne retombe pas sur le relais ; sans ce geste, node4 ↔ node5 et node6 ↔ node7 seraient perdus dès le départ d'alarm-2 et d'alarm-4). Dans `/etc/wireguard/wg0.conf`, supprimer le bloc `[Peer]` : sur alarm-1 celui d'alarm-2 (`AllowedIPs = 10.99.0.5/32`), sur alarm-2 celui d'alarm-1 (`10.99.0.4/32`), sur alarm-3 celui d'alarm-4 (`10.99.0.7/32`), sur alarm-4 celui d'alarm-3 (`10.99.0.6/32`) ; puis sur chacune `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'`. Vérifier : `sudo wg show wg0 allowed-ips` → plus que NODE3 (`10.99.0.0/24`) sur alarm-2 et alarm-4 ; NODE3 (et le pair alarm-1 ↔ alarm-3 s'il est posé) sur alarm-1 et alarm-3 ; depuis alarm-1, `ping -c3 10.99.0.5` répond par NODE3 (~30 ms).
- À Beaufort, sur alarm-2 (alarm-4 : `192.168.1.121/24`) :
  ```bash
  cat /etc/resolv.conf; grep dns- /etc/network/interfaces   # noter le résolveur de la box de Beaufort
  sudo bash /opt/alarm/scripts/provision/60-change-ip.sh 192.168.1.120/24 192.168.1.1
  ```
  Elle redémarre 5 s après, hors réseau (mauvais sous-réseau à Beaufort) : sans gravité, ce n'est pas un voteur (node5 absent de `$P list`). L'éteindre (appui court sur le bouton marche), la transporter, la brancher au LAN d'Izeron. Absence de conflit à Izeron : vérifiée dans les prérequis (le script ne la voit pas depuis Beaufort).
- À Izeron, sur alarm-2 (`ssh alarm@192.168.1.120` ; sur le poste `ssh-keygen -R 172.16.1.119` ; alarm-4 : `192.168.1.121`, `ssh-keygen -R 172.16.1.121`) :
  ```bash
  sudo bash /opt/alarm/scripts/provision/10-harden.sh   # ufw : SSH et 8000 (apps Android) ouverts à 192.168.1.0/24
  docker network inspect node5_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
  #   172.18.0.0/16 attendu (règle « Patroni (conteneur) -> etcd local » de 10-harden.sh, indispensable une fois voteur) ;
  #   sinon : sudo ufw allow from <ce sous-réseau> to 10.99.0.5 port 2379 proto tcp   (alarm-4 : node7_default, 10.99.0.7)
  sudo ufw status numbered   # facultatif : retirer les règles 172.16.0.0/16 de Beaufort (sudo ufw delete <n>)
  ```
  DNS : `60-change-ip.sh` ne touche pas au DNS. Dans `/etc/resolv.conf` (et une éventuelle ligne `dns-nameservers` de `/etc/network/interfaces`), remplacer le résolveur de la box de Beaufort par `192.168.1.1`. Sinon chaque requête attend la box absente avant 1.1.1.1 (tirage des images, emails).
  Le tunnel vers NODE3 se rétablit seul (roaming, `PersistentKeepalive`) : `$P list` → node5 `streaming`, lag ~0 (répété : 3 s après le redémarrage de son Patroni).
  Façade (`wg1`, INV-199) : **rien à faire**. alarm-2/4 gardent `10.200.0.8`/`.10` : leur `wg1` vise l'IP publique du VPS (`51.77.222.190:51820`) et le VPS n'a pas d'`Endpoint` pour eux, donc le tunnel repart seul de la nouvelle IP (`PersistentKeepalive 25`). Vérifier : `sudo wg show wg1 latest-handshakes` (< 2 min), puis `sudo alarm-node-check | grep wg1` → `wg1`, `wg1_facade`, `wg1_ufw` OK.
- **`GATEWAY_SITE` d'alarm-2 → `izeron`, avant de lui brancher modem ou Arduino** (alarm-4 a déjà `izeron`). Jusqu'ici alarm-2 garde `beaufort` (à Beaufort, son matériel était celui de Beaufort). Le plan de `/opt/alarm` dit encore `beaufort` pour alarm-2 jusqu'à l'étape 6 : `50-gateway.sh` avec le plan final, sur alarm-2 :
  ```bash
  sed 's/alarm-2=node5:10.99.0.5:beaufort/alarm-2=node5:10.99.0.5:izeron/' /opt/alarm/infra/onsite/standard.env > /tmp/standard-jourj.env
  grep -o 'alarm-2=[^ "]*' /tmp/standard-jourj.env   # alarm-2=node5:10.99.0.5:izeron
  sudo ALARM_STANDARD_ENV=/tmp/standard-jourj.env bash /opt/alarm/scripts/provision/50-gateway.sh
  #   « modifie : GATEWAY_SITE ; passerelle relancee (site izeron, … ) »
  ```
  D'ici l'étape 6, `alarm-node-check` signale `passerelle_site` KO sur alarm-2 (plan de `/opt/alarm` : `beaufort`) : attendu, OK après l'`alarm-host-sync` de l'étape 6.
- Même chose pour alarm-4 (sans le geste `GATEWAY_SITE`).
- **Pair LAN d'Izeron alarm-2 ↔ alarm-4** (les deux sont à Izeron, **avant l'étape 2** : sans lui, OVH en panne couperait node5 de node7). Sur alarm-2, ajouter à `/etc/wireguard/wg0.conf` un bloc `[Peer]` (clé publique d'alarm-4, `AllowedIPs = 10.99.0.7/32`, `Endpoint = 192.168.1.121:51820`) ; sur alarm-4 celui d'alarm-2 (clé publique d'alarm-2, `AllowedIPs = 10.99.0.5/32`, `Endpoint = 192.168.1.120:51820`) ; puis sur chacune `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'`. Vérifier : `sudo wg show wg0 latest-handshakes`, `ping -c3 10.99.0.7` depuis alarm-2 < 1 ms.
- **Pair LAN de Beaufort alarm-1 ↔ alarm-3** : s'il n'a pas été posé avant (facultatif ci-dessus), même geste avec `172.16.1.118` / `.120`. Sans effet sur le quorum : il peut aussi attendre la fin de l'étape 7.
- **Passerelles d'Izeron, sans trou de SMS ni d'appel** (INV-193 : plusieurs modems par site, chaque SMS et appel réservé par une seule passerelle) : brancher modem et Arduino sur alarm-2 (après son `GATEWAY_SITE=izeron`) **et** sur alarm-4, contact sec câblé, **avant** de retirer ceux d'onsite-2 (ils restent jusqu'à l'étape 5). Onglet Cluster (INV-192) : modem `ok` et contact « fermé » pour alarm-2 et alarm-4 ; en-tête : Izeron « 3/3 » (INV-158). Un Arduino déplacé ou neuf n'alarme qu'après avoir lu son contact **fermé** une fois (INV-198) ; le site d'une alarme est celui de la machine (`GATEWAY_SITE`). Faire une **alarme de test** à Izeron (SMS + appel). Un seul jeu de matériel : le déplacer d'onsite-2 vers alarm-2 (quelques minutes sans SMS ni appel à Izeron) et enregistrer à l'étape 6 `gateway_hosts` sans alarm-4 (`alarm-1:node4,alarm-2:node5,alarm-3:node6`) ; de même sans alarm-3 s'il n'a ni modem ni Arduino à Beaufort.
Marge etcd inchangée : **marge 1**.

**Fenêtre des étapes 2 à 4 (de la promotion de node5 au retrait de node2 : 4 puis 5 voteurs)** : onsite-1/2 et alarm-2/4 ne se joignent **que par NODE3**, même sur le LAN d'Izeron (aucun pair WireGuard direct entre eux). Une panne d'OVH pendant cette fenêtre = plus de leader : {node1, node2} et {node5, node7} n'ont jamais la majorité (3 sur 4 ou sur 5), même avec le pair LAN alarm-2 ↔ alarm-4 (il ne sert qu'à partir de l'étape 4, voteurs node3, node5, node7). Vérifier OVH juste avant et enchaîner 2 à 4 (quelques minutes). Le panneau Résilience ne le montre pas (même site = se voient).

**2. node5 devient voteur** (ajouté en *learner*, qui ne vote pas, puis promu : la marge reste 1).
- Sur NODE3 :
  ```bash
  $E member add node5 --learner --peer-urls=http://10.99.0.5:2380
  # Member 801db2c6269179ea added to cluster a9d671f148d5a0b5   <- noter cet ID (ID5)
  # ETCD_INITIAL_CLUSTER="node2=http://10.99.0.3:2380,node5=http://10.99.0.5:2380,node3=http://10.99.0.1:2380,node1=http://10.99.0.2:2380"
  ```
  Copier la ligne `ETCD_INITIAL_CLUSTER` telle quelle (4 membres, ordre quelconque). `member list` montre node5 `unstarted`, `IS LEARNER true`, sans nom : l'ID se lit sur la ligne `Member … added`.
  Refus `Error: etcdserver: unhealthy cluster` (rien n'est changé) : un voteur est absent, ou le dernier membre a rejoint il y a moins de 5 s (etcd exige tous les voteurs connectés depuis 5 s). Réparer ou attendre 10 s, puis relancer.
- Sur alarm-2 (le dépôt y est encore à l'état d'avant cette PR : `start-prod-node.sh 5` n'y lance pas etcd, d'où la commande directe) :
  ```bash
  cd /opt/alarm && set -a && . ./.env.prod.secrets && set +a
  docker volume ls | grep node5_etcd_data    # rien attendu (sinon : docker volume rm node5_etcd_data)
  ETCD_INITIAL_CLUSTER='<valeur imprimée par member add>' ETCD_INITIAL_CLUSTER_STATE=existing \
    docker compose --env-file .env.prod.node5 -p node5 up -d etcd
  ```
  Vérifié (`docker compose config`, `--dry-run`) : la variable du shell l'emporte sur `--env-file`, seul etcd est créé, volume `node5_etcd_data`. Sans `.env.prod.secrets` sourcé, compose refuse : `required variable SECRET_KEY is missing a value`. `ETCD_INITIAL_CLUSTER` doit lister **exactement** les membres déclarés ; les deux variables ne servent qu'au premier démarrage.
- Sur NODE3 : `$E member promote <ID5>` → `Member … promoted`. Tant que node5 rattrape le leader : `can only promote a learner member which is in sync with leader`, relancer après quelques secondes (répété : promu 0,7 s après son démarrage).
  Avant la promotion, `$E endpoint health --cluster` dit node5 `unhealthy … rpc not supported for learner` (exit 1) : normal pour un learner.
- `$E member list -w table` : node5 `started`, `IS LEARNER false` ; `$E endpoint health --cluster` : 4 sains. 4 voteurs en marche, quorum 3 → **marge 1**. Durée machine : ~1 s.

**3. node7 devient voteur.** Au moins 10 s après la promotion de node5 (sinon `unhealthy cluster`, vu en répétition), même chose : `$E member add node7 --learner --peer-urls=http://10.99.0.7:2380` (noter ID7), sur alarm-4 la même commande avec `-p node7`, `.env.prod.node7`, `node7_etcd_data` et la liste à **5** membres imprimée, puis `$E member promote <ID7>`. Attendre 5 sains.
5 voteurs en marche, quorum 3 → **marge 2**.

**4. Leader Patroni hors d'onsite-1/2, puis node1 et node2 retirés d'etcd** (NODE3), **avant** de les débrancher : ils sont encore en marche, donc la marge ne passe jamais à 0.
```bash
$P list                                   # leader ?
$P switchover alarm-cluster --leader <node1|node2> --candidate node5 --force   # seulement si node1/node2 est leader
$P list                                   # attendre node5 Leader et les replicas « streaming » sur la nouvelle TL
$E member list -w table                   # noter les ID de node1 et node2
$E member remove <ID_node1>               # 4 voteurs, 4 en marche, quorum 3 : marge 1
$E member remove <ID_node2>               # 3 voteurs (node3, node5, node7), quorum 2 : marge 1
$E endpoint health --cluster              # node3, node5, node7 sains
```
- Répété : bascule `Successfully switched over to "node6"` (node5 dans cette disposition) en 3,3 s, ~2 s sans écriture ; les replicas restent `running` 1 à 2 s avant `streaming`.
- Un etcd retiré s'arrête seul (`the member has been permanently removed from the cluster`, code 0 ; en prod, `restart: unless-stopped` le relancera en boucle, non répété, sans effet sur les autres : `docker compose … down` à l'étape 5 l'arrête). Si c'était le leader etcd : réélection en ~1-2 s, sans effet sur Patroni (aucune écriture perdue).
- Les Patroni de node1/node2 continuent en replicas `streaming` (ils joignent etcd par 10.99.0.1 et les membres découverts, voir ci-dessous).

**5. Débrancher onsite-1 et onsite-2.**
- **Façade d'abord** (VPS `51.77.222.190`, root, après la sauvegarde de [`infra/facade/README.md`](../infra/facade/README.md) ; « Retirer un nœud ») : supprimer les deux `BalancerMember` `http://10.200.0.5:8000` et `http://10.200.0.6:8000` de `/etc/apache2/conf-available/alarme-murgat-balancer.conf`, `apache2ctl configtest && systemctl reload apache2` ; puis leurs deux `[Peer]` (`AllowedIPs = 10.200.0.5/32`, `10.200.0.6/32`) de `/etc/wireguard/wg0.conf`, `wg syncconf wg0 <(wg-quick strip wg0)`. Ne toucher à rien d'autre (`.2` à `.4` ne sont pas à nous). Garder `.7` à `.10` (alarm-1 à alarm-4) et NODE3. Vérifier : `curl -s -o /dev/null -w '%{http_code}\n' https://alarme.charlesmurgat.com/health` → `200`.
- Puis sur chacune, `docker compose --env-file .env.prod.nodeN -p nodeN down` et `sudo systemctl disable --now alarm-sms-gateway`, débrancher le modem et l'Arduino d'onsite-2, puis arrêt de la machine. Patroni les oublie (arrêt propre : absents de `$P list` en ~30 s en prod). Ils ne votent plus : **marge 1**, aucune écriture perdue.

**Entre les étapes 5 et 6, `ETCD_HOSTS` des Patroni liste encore 10.99.0.1/.2/.3** (répété) :
- Un Patroni **en marche** découvre seul les membres etcd (`use_proxies` désactivé) : Patroni 4.1.5 relit la liste des membres toutes les ttl × 10 (**~300 s** en prod) auprès d'un etcd joignable. Répété : etcd de NODE3 arrêté 4 min après l'étape 5 → leader conservé, aucune écriture perdue (les Patroni n'utilisaient plus que les deux nouveaux voteurs). Rien à faire.
- Un Patroni **démarré** après l'étape 5 (conteneur relancé, machine redémarrée, et chaque `patronictl`) ne connaît que ses `ETCD_HOSTS` et apprend les autres par 10.99.0.1. Si l'etcd de NODE3 est alors absent, il boucle sur `waiting on etcd` (PostgreSQL non démarré, absent de `$P list`) et `patronictl` reste bloqué ; il repart ~8 s après le retour de l'etcd de NODE3. Donc : enchaîner l'étape 6, ne redémarrer ni Patroni ni machine d'ici là, garder NODE3 debout.
- `$P list` marche, mais prend ~4 s et affiche deux `ERROR - Failed to get list of machines from http://10.99.0.3:2379` (puis `.2`) : attendu.
- Secours, si un nœud est bloqué ainsi et que l'etcd de NODE3 ne revient pas : relancer son seul Patroni avec les nouveaux hôtes (la variable du shell l'emporte sur `--env-file`, vérifié par `docker compose config`) :
  ```bash
  cd /opt/alarm && set -a && . ./.env.prod.secrets && set +a
  ETCD_HOSTS=10.99.0.1:2379,10.99.0.5:2379,10.99.0.7:2379 \
    docker compose --env-file .env.prod.nodeN -p nodeN up -d --no-deps patroni
  ```
- **Emails attendus** (normal, rien à faire) : si le transport d'alarm-2 ou d'alarm-4 dure plus de 10 min (étape 1), INV-189 « Nœud injoignable : alarm-2 · node5 » (ou alarm-4 · node7) puis « rétabli », et INV-172 pour sa passerelle. Si le déploiement de l'étape 6 finit plus de 10 min après l'étape 5 : INV-172 « Passerelle onsite-1 (Izeron) muette » et « … onsite-2 … » (une fois, ligne oubliée après 7 jours) ; INV-189 « Nœud injoignable : onsite-1 · node1 (Izeron) » et « … onsite-2 · node2 … » (encore dans `node_locations` jusqu'au déploiement de la nouvelle image, puis oubliés sans « rétabli »). Pour éviter ces deux-là : enregistrer dès l'étape 5 la clé SystemConfig `node_locations` = `node3:ovh,node4:beaufort,node5:izeron,node6:beaufort,node7:izeron`, et la supprimer à l'étape 6. Si le matériel d'Izeron manque plus de 10 min (étape 1) : INV-172 (alarm-2, alarm-4), INV-185 « site sans modem » Izeron, INV-195 « Site Izeron sans contact sec » (puis « rétabli »).

**6. Fusionner la PR « NE PAS FUSIONNER AVANT LE JOUR J », vérifier les machines, reprendre le CD.**
- Fusionner (noter le SHA `M` du commit de fusion) et attendre `:stable` (INV-190 : ~10 min si la PR est à jour de master et toute verte, sinon après la CI master). L'image porte les nouveaux défauts (`etcd_voters` node3, node5, node7, lieux, machines, `retiring_nodes` vide, `gateway_hosts`, email de fin de chaîne sur node5).
- `alarm-host-sync` (toutes les 5 min) aligne `/opt/alarm` sur `M` sur chaque machine et, sur NODE3, installe orchestrateur, canary et rollback (`infra/node3/install.sh`, INV-141, depuis #351) : plus rien à réinstaller à la main, sauf `alarm-chaos.sh` (§9ter de `docs/CD_DESIGN.md`, si `alarm-chaos.timer` doit reprendre). **Avant de reprendre le CD**, vérifier :
  ```bash
  cat /var/lib/alarm/cd/host-sha           # = M, sur NODE3 et sur alarm-1 à alarm-4 (ssh alarm@10.99.0.N)
  grep -E '^(VOTERS|NODES_ORDER)=' /usr/local/bin/alarm-cd-orchestrate   # NODE3 : VOTERS=(3 5 7), NODES_ORDER=(3 6 4 7 5)
  grep ^ETCD_HOSTS= /opt/alarm/.env.prod.node3                          # 10.99.0.1, .5, .7
  ```
  Une machine pas encore à `M` (`journalctl -u alarm-host-sync -n 50`) : attendre. Sinon son canary la redémarrerait avec l'ancien `.env.prod.nodeN` (`ETCD_HOSTS` sur .1/.2/.3).
- Sur alarm-2, une fois à `M` : `sudo bash /opt/alarm/scripts/provision/50-gateway.sh` → « deja au standard (site izeron, … ) » ; `sudo alarm-node-check | grep passerelle_site` → OK.
- Reprendre le CD : `sudo rm /var/lib/alarm/cd/node*.digest` (force le redéploiement des 5 nœuds) puis `sudo systemctl start alarm-cd-orchestrate.timer` : `alarm-host-sync --auto` ne démarre jamais un timer arrêté.
- Le CD redéploie 3, 6, 4, 7, 5 (le leader Patroni passe avant-dernier, INV-197) : chaque Patroni reçoit `ETCD_HOSTS` = 10.99.0.1/.5/.7 ; les etcd de node3/node5/node7 sont recréés. Répété : le nouveau `ETCD_INITIAL_CLUSTER` (3 membres) et `ETCD_INITIAL_CLUSTER_STATE=new` sont ignorés sur un volume existant (journal etcd : `"member-initialized":true`, `"initial-cluster":""`), le membre repart en < 1 s ; 4 à 7 s par nœud ; le redémarrage du leader est précédé d'une bascule planifiée (INV-187). Pendant le redémarrage d'un voteur : 2 sur 3, **marge 0** (comme tout déploiement à 3 voteurs) ; sinon **marge 1**.
- SystemConfig : si `node_locations` (étape 5), `node_machines`, `retiring_nodes`, `etcd_voters` ou `gateway_hosts` ont été enregistrées à la main, les corriger ou les supprimer (une clé enregistrée remplace son défaut ; une valeur vide vaut défaut).

**7. Vérifier.**
- `$E member list -w table` : node3, node5, node7 seuls ; `$E endpoint health --cluster` : 3 sains.
- `$P list` : node3 à node7, un leader, replicas `streaming`, lag ~0 (plus de ligne `ERROR` : les nouveaux `ETCD_HOSTS` sont en place).
- Web, onglet Cluster : groupes Izeron (alarm-2, alarm-4), Beaufort (alarm-1, alarm-3), OVH ; plus de « Legacy (Izeron) ». Onglet Tests, Résilience : voteurs node3, node5, node7, passerelles alarm-1 à alarm-4 ; plus de ligne « Legacy débranché ». « OVH » → leader oui (2/3) : vrai physiquement **seulement grâce au pair LAN alarm-2 ↔ alarm-4** (sans lui, node5 et node7 ne se joignent que par NODE3, et OVH en panne = plus de leader) : `ping -c3 10.99.0.7` depuis alarm-2 < 1 ms ; à Beaufort, `ping -c3 10.99.0.6` depuis alarm-1 < 1 ms (pair alarm-1 ↔ alarm-3).
- Alarme de test à Izeron et à Beaufort (SMS, appel, escalade, résolution). En-tête : Izeron « 2/3 » pendant 24 h (modem d'onsite-2 encore compté, INV-158), puis « 2/2 ».
- CD : passage suivant `success` sur les 5 nœuds ; relancer `alarm-chaos.timer` s'il l'était (après réinstallation d'`alarm-chaos.sh`).
- Passerelles (alarm-1 à alarm-4) : dans `/etc/alarm-gateway.env`, **vider** `NODE2_URL=` et `NODE3_URL=` (10.99.0.2/.3) **sans supprimer les lignes** : une ligne vide est ignorée, une ligne absente donnerait le défaut de dev `localhost:8001/8002` (et l'`install.sh` d'avant cette PR la remettait à .2/.3). Sinon 3 s perdues par nœud mort à chaque recherche du primary (INV-174). Ordre conseillé par site : tableau ci-dessus (Beaufort `.4`, `.6` d'abord ; Izeron `.5`, `.7` d'abord). Puis `sudo systemctl restart alarm-sms-gateway`.
- NODE3 : retirer les pairs WireGuard 10.99.0.2/.3 de `/etc/wireguard/wg0.conf`, puis `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'`.
- Façade : `curl -s -o /dev/null -w '%{http_code}\n' https://alarme.charlesmurgat.com/health` → `200` ; sur le VPS, plus de `10.200.0.5`/`.6` (`grep -c '10\.200\.0\.[56][/:]' /etc/apache2/conf-available/alarme-murgat-balancer.conf /etc/wireguard/wg0.conf` → `0` pour chacun).
- `sudo alarm-node-check` sur alarm-1 à alarm-4 : `passerelle_site` OK partout (alarm-2 et alarm-4 `izeron`, alarm-1 et alarm-3 `beaufort`).

**8. Publier l'APK du jour J, le jour même** (après l'étape 7, CD `success`). Les téléphones gardent l'ancienne liste de backends tant que ce n'est pas fait (prérequis « APK »).
- PR qui ne change que `VERSION` (version suivant celle du fichier `VERSION` au moment du jour J : `1.9.13` → `1.9.14` si rien n'a été publié d'ici là), fusion, puis `git tag vX.Y.Z <commit de fusion> && git push origin vX.Y.Z` (`CLAUDE.md`, « Faire une release »). `android-release.yml` publie l'APK (il refuse si `VERSION` ≠ tag) ; ses notes listent les 6 backends (INV-ANDROID-402). Cette fusion redéploie les 5 nœuds comme toute fusion (nouvelle `VERSION` affichée, INV-164).
- Les téléphones se mettent à jour par le bandeau du tableau de bord (INV-ANDROID-705).
- Vérifier : un téléphone à jour affiche la nouvelle version (menu) ; au WiFi d'Izeron, son navigateur ouvre `http://192.168.1.120:8000/health` et `http://192.168.1.121:8000/health` (secours LAN : ufw de `10-harden.sh` ouvre `8000` au LAN d'Izeron) ; au WiFi de Beaufort, `http://172.16.1.118:8000/health` et `http://172.16.1.120:8000/health`.

**Retour arrière** (répété) : avant l'étape 4, `$E member remove <ID7>` puis `<ID5>` (promus ou encore learners ; l'etcd retiré s'arrête seul, code 0), puis sur alarm-4 et alarm-2 `docker compose --env-file .env.prod.nodeN -p nodeN rm -sf etcd && docker volume rm nodeN_etcd_data` : on retrouve node1, node2, node3 sains. Après l'étape 4, revenir en arrière = ré-ajouter onsite-1/2 comme de nouveaux voteurs (même procédure qu'à l'étape 2, volumes etcd vidés).

**Ordre d'origine (sans `--learner`, débranchement avant `member remove`)** : répété aussi, il marche, mais la marge tombe à 0 entre `member add` du premier nouveau voteur et le démarrage de son etcd, puis entre le débranchement d'onsite-2 et `member remove node1` (le temps de passer d'une machine à l'autre). Piège vu pendant la première fenêtre : `$E endpoint health --cluster` affiche 3 membres sains, code 0 (le membre pas encore démarré n'a pas d'URL client) ; seul `member list` montre `unstarted`.
