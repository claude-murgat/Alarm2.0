# Remplacer un nœud sur site du cluster de prod

Remplacer onsite-1 ou onsite-2 par une nouvelle machine **sans interrompre le service**.
On remplace **un nœud à la fois** : etcd et Patroni gardent 2 membres sur 3 et les alarmes continuent.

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

> **Jour du déménagement (PR #299, état final)** : voteurs etcd **node1, node4, node5** (OVH, alarm-3/4 à Izeron en
> `192.168.1.120` / `.121`), node6/node7 (onsite-1/2) retirés (`.env.prod.node6/7` supprimés, `NODES_ORDER=(1 5 4 3 2)`,
> fin de chaîne node2). Procédure : section « Jour du déménagement » en fin de document. Les tableaux ci-dessous
> décrivent la transition (alarm-3/4 non votants à Beaufort, onsite-1/2 voteurs).

Cible (décision du propriétaire du 2026-11-05 ; remplace le plan du 2026-10-22 où alarm-1/alarm-2 devaient remplacer onsite-1/onsite-2) :

| Machine | IP LAN | `NODE_NAME` | IP WireGuard | Site affiché (`node_locations`) | Rôle |
|---|---|---|---|---|---|
| OVH | 51.210.105.102 | node1 | 10.99.0.1 | OVH | voteur etcd + relais WireGuard |
| alarm-1 | 172.16.1.118 | node2 | 10.99.0.2 | Beaufort | non votant + passerelle Beaufort ; **reste à Beaufort** |
| alarm-2 | 172.16.1.119 | node3 | 10.99.0.3 | Beaufort | non votant ; **reste à Beaufort** |
| alarm-3 | 172.16.1.120 | node4 | 10.99.0.4 | Izeron | **futur nœud d'Izeron**, entre d'abord comme non votant |
| alarm-4 | 172.16.1.121 | node5 | 10.99.0.5 | Izeron | **futur nœud d'Izeron**, entre d'abord comme non votant |
| onsite-1 | 192.168.1.50 | node6 | 10.99.0.6 | Izeron | voteur etcd + Patroni + backend — **bientôt obsolète**, gardé jusqu'au déménagement |
| onsite-2 | 192.168.1.51 | node7 | 10.99.0.7 | Izeron | idem + passerelle Izeron — **bientôt obsolète**, gardé jusqu'au déménagement |

Nœud N = WireGuard `10.99.0.N` depuis le 2026-12-18 (voir la note en tête ; avant : onsite-1/2 = node1/node2, OVH = node3, alarm-1 à alarm-4 = node4 à node7).

- alarm-3 et alarm-4 rejoignent le cluster comme **non votants** node4 / node5 ([dernière section](#ajouter-un-nœud-non-votant-patroni--backend-sans-etcd)). Ils sont affichés « Izeron » dès maintenant, alors qu'ils sont **physiquement à Beaufort jusqu'au déménagement** : le panneau Résilience et la panne contrôlée (`site:izeron`) les comptent à Izeron (limite assumée, INV-161).
- onsite-1 / onsite-2 restent voteurs etcd et en service jusqu'au déménagement ; l'interface les marque « bientôt obsolète » (`retiring_nodes`, INV-161). **Décision du propriétaire du 2026-11-05 (INV-090)** : les voteurs ne changent que **le jour du déménagement** : node4 / node5 (alarm-3/4) deviennent voteurs (`etcdctl member add`, un à la fois), node6 / node7 (onsite-1/2) sont retirés d'etcd ; état final 3 voteurs node1, node4, node5 (le rôle suit `ETCD_INITIAL_CLUSTER` des `.env.prod.nodeN`). Runbook « Jour du déménagement » et configuration finale : PR brouillon dédiée, à ne fusionner que ce jour-là. **Pas avant** : tant qu'alarm-3/4 sont à Beaufort, tout passe par le relais OVH (node1), et 5 voteurs (dont 2 à Beaufort) perdraient le leader si OVH tombe. Le panneau Résilience montre déjà ce que le déménagement corrige : ligne « Legacy débranché (node6 + node7) », aujourd'hui sans leader (INV-175). Les §0-§5 ci-dessous décrivent le remplacement d'un voteur à `NODE_NAME` et IP WireGuard constants.
- Affichage (web, onglets Cluster et Tests ; app Android) : `machine · nœud` (« alarm-3 · node4 ») d'après les clés SystemConfig `node_machines` et `retiring_nodes`, groupé « OVH », « Beaufort », « Izeron », puis « Legacy (Izeron) » en dernier (champ `group`, INV-161) ; un changement de machine ou de site se fait par ces clés, sans redéploiement.

> **2026-10-27** : alarm-1 et alarm-2 sont entrés en prod comme nœuds **non votants** node4 / node5 (node2 / node3 depuis le 2026-12-18).

Pour remplacer un voteur, on garde le **même `NODE_NAME` et la même IP WireGuard** que le nœud remplacé. Ainsi `.env.prod.nodeN`, `ETCD_INITIAL_CLUSTER`, l'orchestrateur CD (`alarm-cd-orchestrate`, `NODES_ORDER=(1 5 4 3 2)` depuis le jour du déménagement) et les URLs de l'app ne changent pas. Seuls changent la clé WireGuard, les clés SSH et l'IP LAN (et `node_machines`, pour l'affichage).

## 0. Avant le jour J (nouvelle machine prête, hors cluster)
- Machine au standard ([`docs/STANDARD_MACHINE.md`](STANDARD_MACHINE.md)), ajoutée au plan (`STD_PLAN` de `infra/onsite/standard.env`, avec le `NODE_NAME` et l'IP WireGuard du nœud remplacé), provisionnée par [`scripts/provision/`](../scripts/provision/README.md) jusqu'à `30-secrets.sh` (`00-base`, `10-harden`, `install.sh`, clé WireGuard). `sudo alarm-node-check` : seuls `wg0`/`wg0_ovh` peuvent être KO tant que l'ancien nœud porte l'IP.
- Passerelle : posée et démarrée par `install.sh` sur **chaque** machine (INV-182) ; poser `GATEWAY_KEY` et `GATEWAY_SITE` dans `/etc/alarm-gateway.env` (`docs/PROVISIONING_ONSITE.md` §21). Si la machine porte le modem : modem testé (SMS + appel).
- Timers CD installés : `alarm-cd-pull` (`infra/onsite/systemd/alarm-cd-pull.*`, **non installé par `install.sh`** : posé par `scripts/provision/10-harden.sh`), `alarm-host-sync`, `alarm-gateway-sync`.
- Images `:stable` déjà en cache (`alarm-cd-pull` a tourné une fois).
- Clé WireGuard prod générée (`wg genkey`), mais `wg0` prod **pas encore monté** : l'IP 10.99.0.X est encore portée par l'ancien nœud.
- Secrets copiés depuis l'ancien nœud, mode 600, propriétaire `alarm` :
  - `/opt/alarm/.env.prod.secrets` (même `SECRET_KEY` sur les 3 nœuds) ;
  - `/etc/alarm-gateway.env` : `GATEWAY_KEY` (copié) et `GATEWAY_SITE` (site de la **nouvelle** machine), sur chaque machine.
- Clé SSH de l'orchestrateur d'OVH ajoutée dans `~alarm/.ssh/authorized_keys`, avec la règle ufw `allow from 10.99.0.0/24 to any port 22 proto tcp` (`docs/CD_DESIGN.md` §9bis).
- Vérifier sur le web prod que les 3 nœuds sont sains et qu'**aucune alarme n'est active**.

## 1. Retirer l'ancien nœud
Sur l'ancien nœud :
```bash
cd /opt/alarm && docker compose --env-file .env.prod.nodeN -p nodeN down   # garder les volumes : retour arrière possible
sudo systemctl disable --now wg-quick@wg0 alarm-sms-gateway 2>/dev/null   # libere l'IP WG (+ le modem si node7 = onsite-2)
```
Depuis un nœud restant (ici OVH = node1, etcd sur 10.99.0.1) :
```bash
E="docker exec node1-etcd-1 etcdctl --endpoints=http://10.99.0.1:2379"
$E member list -w table                          # noter l'ID de nodeN
$E member remove <ID_nodeN>
$E member add nodeN --peer-urls=http://10.99.0.X:2380
```
etcd tourne alors à 2 membres actifs sur 3 déclarés : le quorum (2) est tenu. Patroni garde son leader ou en élit un sur les 2 nœuds restants.

Façade publique (INV-199) : sur le VPS, retirer le `BalancerMember` puis le pair `wg0` de l'ancien nœud ([`infra/facade/README.md`](../infra/facade/README.md) « Retirer un nœud ») ; **le jour du déménagement : `10.200.0.5` et `.6` (onsite-1, onsite-2)**.

## 2. Mettre la nouvelle machine dans le mesh
1. Monter `wg0` prod avec l'IP 10.99.0.X et la **nouvelle** clé (`infra/onsite/wg0.conf.example`).
2. Sur OVH et sur l'autre nœud sur site, remplacer la clé publique de l'ancien peer par la nouvelle (`infra/onsite/peers.md` §Procédure d'ajout d'un peer), puis `wg syncconf`.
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
- CD : au prochain tag promu, `alarm-cd-orchestrate` doit passer sur les 3 nœuds (SSH depuis OVH OK).

## 5. Retour arrière (nouveau nœud en échec)
1. Nouveau nœud : `docker compose … down`, puis `wg-quick down wg0`.
2. `$E member remove <ID_nouveau>` puis `$E member add nodeN --peer-urls=http://10.99.0.X:2380`.
3. Ancien nœud : remettre son ancienne clé WireGuard comme peer sur les 2 autres nœuds, puis `wg-quick up wg0`.
4. **Vider son volume etcd** : son ancien ID de membre a été retiré. Démarrer avec `ETCD_INITIAL_CLUSTER_STATE=existing ./scripts/start-prod-node.sh --pull N`. Son volume Patroni est conservé et rattrape le leader.

## Ordre conseillé
1. **node6 (onsite-1) en premier** : pas de modem, risque le plus faible.
2. Après 24 h stables, **node7 (onsite-2)**, qui déplace aussi la passerelle SMS/appels.

## Le matériel (modem, Arduino) peut changer de machine
Depuis le 2026-11-05 (INV-182, INV-183, INV-184), chaque machine sur site a la passerelle et la pile modem, actives même sans matériel : le modem SIM7600 et l'Arduino du contact sec se débranchent d'une machine et se rebranchent sur une autre **sans aucune commande**. La passerelle de la machine d'arrivée trouve le modem en 15 s au plus (puis son démarrage) et l'Arduino en 5 s, et les rattache à **son** `GATEWAY_SITE` (le site suit la machine, pas le matériel : vérifier `GATEWAY_KEY` et `GATEWAY_SITE` de la machine d'arrivée). **Un seul modem par site à la fois** : deux modems sur un même site enverraient chaque SMS et chaque appel deux fois. Effets attendus sur la machine de départ, une fois chacun : le watchdog tente **une** récupération USB et envoie **un** email « Modem SIM7600 DOWN » (normal, il attend ensuite sans rien toucher ; un reboot ou `sudo rm /run/alarm-modem-seen` lui fait oublier ce modem) ; si l'Arduino est parti, l'email « Passerelle <machine> muette » au bout de 10 min (INV-172 ; la ligne est oubliée après 7 jours). L'en-tête web ne compte plus le modem de l'ancienne machine au bout de 24 h sans rapport (INV-158) ; l'app et l'onglet Cluster la montrent « inconnu » tant que sa ligne `modem_status:<machine>` existe : la supprimer de `system_config` sur le leader si elle gêne. Un modem rebranché sur le même site en moins de 10 min ne déclenche pas l'email « Site … sans modem » (INV-185) ; au-delà, un email part, et le suivant seulement après un retour puis une nouvelle absence.

---

## Ajouter un nœud non votant (Patroni + backend, sans etcd)

Décisions du propriétaire (alarm-1/2 le 2026-10-27, alarm-3/4 le 2026-11-05 ; renumérotés node2 à node5 le 2026-12-18) :

| Machine | `NODE_NAME` | IP WireGuard | Site affiché | Rôle |
|---|---|---|---|---|
| alarm-1 | node2 | 10.99.0.2 | Beaufort | Patroni + backend + passerelle du site **beaufort** |
| alarm-2 | node3 | 10.99.0.3 | Beaufort | Patroni + backend |
| alarm-3 | node4 | 10.99.0.4 | Izeron (physiquement à Beaufort jusqu'au déménagement) | Patroni + backend |
| alarm-4 | node5 | 10.99.0.5 | Izeron (physiquement à Beaufort jusqu'au déménagement) | Patroni + backend |

Un nœud non votant n'a **aucun conteneur etcd** : son Patroni utilise les 3 etcd votants (10.99.0.1/.4/.5 depuis le jour du déménagement, `ETCD_HOSTS`) via WireGuard, relayés par OVH (`infra/onsite/peers.md`). Le quorum etcd reste 2 sur 3 : perdre le site beaufort ne le touche pas, et `ETCD_INITIAL_CLUSTER` ne change pas. Un nœud est non votant **parce que** son `.env.prod.nodeN` ne cite pas `nodeN=` dans `ETCD_INITIAL_CLUSTER` (seule source du rôle, lue par `start-prod-node.sh` et les scripts CD). `.env.prod.node2` à `.env.prod.node5` existent dans le repo ; les `PEER_TEST_URLS` des 5 nœuds listent les 4 autres (pair du même site d'abord, puis OVH, puis l'autre site).

**Avant l'arrivée d'un nœud annoncé par le dépôt** (alarm-3/4 = node4/node5 éteints) : chaque passage du CD le trouve injoignable et le reporte (`partial`, sans cooldown, les autres sont déployés, INV-167) ; la panne contrôlée refuse toute demande (« membre absent du cluster Patroni : node4 », INV-176) — pour tester avant leur arrivée, enregistrer `node_locations` sans eux (SystemConfig).

1. **Avant** : comme le §0 ci-dessus (provisionnement, timers CD, `.env.prod.secrets`, clé SSH de l'orchestrateur), dans l'ordre de [`scripts/provision/README.md`](../scripts/provision/README.md). WireGuard (`20-wireguard-node.sh` sur la machine, `21-wireguard-node1.sh` sur OVH) : générer la clé de la machine, déclarer son peer `10.99.0.X/32` **sur OVH seulement** (relais, `infra/onsite/peers.md`), noter la clé publique dans `peers.md`. `wg0` monté avec 10.99.0.X, puis vérifier que les votants répondent à travers le relais : `curl -s http://10.99.0.1:2379/health` (idem `.4`, `.5`).
2. **Capacité de réplication, une seule fois avant le 1er ajout** : 4 replicas + un clonage dépassent `max_wal_senders=5`. `patroni/patroni.yml` (10) ne sert qu'au bootstrap. À 7 nœuds (6 replicas + un clonage = 7), 10 suffit encore : avant alarm-3/alarm-4, vérifier seulement `$P show-config` (`max_wal_senders: 10`, `max_replication_slots: 10`). Sur le cluster en service, sans alarme active :
   ```bash
   P="docker exec node1-patroni-1 patronictl -c /etc/patroni/patroni.yml"
   $P edit-config --pg max_wal_senders=10 --pg max_replication_slots=10 --force
   $P list                                # « Pending restart » sur chaque membre
   $P restart alarm-cluster <replica> --force   # chaque replica d'abord, le leader en dernier
   ```
3. **Démarrer** : `cd /opt/alarm && ./scripts/start-prod-node.sh --pull N` (N = 2 à 5), ou `sudo bash scripts/provision/40-join.sh` qui le lance et attend `streaming`. Le script ne lance que `patroni` et `backend` (`--no-deps`). Ni `ETCD_INITIAL_CLUSTER_STATE`, ni `etcdctl member add` : le nœud n'est pas membre etcd. Patroni se clone en replica depuis le leader.
4. **Vérifier** :
   ```bash
   docker compose --env-file .env.prod.nodeN -p nodeN ps   # patroni + backend, PAS d'etcd
   $E member list -w table                                  # toujours 3 membres etcd
   $P list                                                  # nodeN « replica », lag ~0
   curl -s http://10.99.0.X:8000/health                     # role replica
   ```
5. **Passerelle (alarm-1 = node2)** : comme un nœud passerelle du §0, avec `GATEWAY_SITE=beaufort` dans `/etc/alarm-gateway.env`. `install.sh` y ajoute `NODE4_URL` et `NODE5_URL` s'ils manquent (sur toutes les passerelles, au prochain `alarm-host-sync`).
6. **CD** : l'orchestrateur suit `NODES_ORDER=(1 5 4 3 2)`. Depuis le 2026-10-29 (INV-167), un non votant (node2, node3) qui ne répond pas est **reporté au prochain passage** sans bloquer les autres nœuds ; il reçoit la version courante dès qu'il revient (`docs/CD_DESIGN.md` §4, « Déploiement indépendant par site »). Les scripts CD d'OVH sont réinstallés par `alarm-host-sync` (`infra/node1/install.sh`, INV-141) ; le runner de panne contrôlée est **installé à la main** (`docs/CD_DESIGN.md` §9ter) : le réinstaller depuis `/opt/alarm` après le merge qui ajoute un nœud.
7. **Affichage** : machine et site viennent de `node_machines` / `node_locations` (SystemConfig, INV-161). Défauts déjà prévus pour node1 à node5 ; une clé enregistrée en base remplace son défaut entier : la compléter si elle existe.

**Retrait** : `docker compose --env-file .env.prod.nodeN -p nodeN down` sur le nœud. Aucun geste etcd. Patroni oublie le membre au bout du TTL.

---

## Ordre des nœuds dans `/etc/alarm-gateway.env` (passerelle, INV-174)

La passerelle cherche le backend primary dans l'ordre `NODE1_URL … NODE7_URL` et **mémorise** le dernier trouvé : en régime établi, une requête ne coûte qu'un `/health` ; après une bascule, l'ancien primary coûte `HTTP_TIMEOUT_SECONDS` (10 s, sa sonde garde la tolérance des échanges) puis le balayage repart dans l'ordre configuré, à 3 s par autre nœud mort (constante du code, INV-174). Tant qu'aucun nœud ne répond `primary` (élection, cluster sans quorum), chaque requête refait le balayage complet à 3 s par nœud. `HTTP_TIMEOUT_SECONDS` (10 s) reste celui des échanges de données et de la sonde du primary mémorisé : ne pas le baisser.

Ordre conseillé (son site d'abord, OVH ensuite, l'autre site en dernier) — **édition manuelle optionnelle**, `install.sh` ne la fait pas :

| Passerelle | `NODE1_URL` | `NODE2_URL` | `NODE3_URL` | `NODE4_URL` | `NODE5_URL` | `NODE6_URL` | `NODE7_URL` |
|---|---|---|---|---|---|---|---|
| Izeron (alarm-3, alarm-4) | `http://10.99.0.4:8000` | `http://10.99.0.5:8000` | `http://10.99.0.1:8000` | `http://10.99.0.2:8000` | `http://10.99.0.3:8000` | (vide) | (vide) |
| Beaufort (alarm-1, alarm-2) | `http://10.99.0.2:8000` | `http://10.99.0.3:8000` | `http://10.99.0.1:8000` | `http://10.99.0.4:8000` | `http://10.99.0.5:8000` | (vide) | (vide) |

Depuis le jour du déménagement (onsite-1/2 = node6/node7 retirés) ; avant : Izeron (onsite-2) `.7, .6, .1, .2, .3, .4, .5`, Beaufort `.2, .3, .1, .6, .7, .4, .5`. `NODE6_URL` / `NODE7_URL` vides ou absents : ignorés (défaut vide de `gateway/config.py`).

Les noms `NODEx_URL` ne désignent pas un nœud : seule la position compte. Défaut posé par `install.sh` : `NODEk_URL = http://10.99.0.k:8000`, qui depuis la renumérotation du 2026-12-18 est aussi le backend de nodek (rien à changer sur les machines). Après édition : `sudo systemctl restart alarm-sms-gateway`.

---

## Jour du déménagement : onsite-1/2 retirés, alarm-3/4 voteurs à Izeron

**État final** (décisions du propriétaire du 2026-11-05, du 2026-11-23 et du 2026-11-30, INV-090 ; numérotation du 2026-12-18, INV-204) : **3 voteurs etcd node1 (OVH), node4 (alarm-3), node5 (alarm-4)**, quorum 2 ; node2/node3 (alarm-1/2, Beaufort) non votants ; onsite-1/onsite-2 (node6/node7) retirés d'etcd, de Patroni et du CD (`.env.prod.node6/7` supprimés, `NODES_ORDER=(1 5 4 3 2)`, fin de chaîne node2). alarm-3 et alarm-4, à Izeron en `192.168.1.120` et `192.168.1.121`, ont chacun modem et Arduino (INV-193) et un pair WireGuard LAN direct l'un vers l'autre. Façade (INV-199) sans onsite-1/2 ; app : façade, OVH, LAN d'Izeron puis de Beaufort (INV-ANDROID-402, APK publié à l'étape 8). La PR qui porte cet état (#299, « NE PAS FUSIONNER AVANT LE JOUR J ») n'est fusionnée qu'à l'étape 6.

| Machine | Nœud | WireGuard `wg0` / façade `wg1` | IP LAN finale | etcd final |
|---|---|---|---|---|
| OVH | node1 | `10.99.0.1` / (IP publique) | 51.210.105.102 | voteur, seul relais entre les sites |
| alarm-1 | node2 | `10.99.0.2` / `10.200.0.7` | 172.16.1.118/16 (Beaufort, inchangée) | non votant |
| alarm-2 | node3 | `10.99.0.3` / `10.200.0.8` | 172.16.1.119/16 (Beaufort, inchangée) | non votant |
| alarm-3 | node4 | `10.99.0.4` / `10.200.0.9` | **192.168.1.120/24**, passerelle 192.168.1.1 (172.16.1.120 avant) | **voteur** |
| alarm-4 | node5 | `10.99.0.5` / `10.200.0.10` | **192.168.1.121/24** (172.16.1.121 avant) | **voteur** |
| onsite-1, onsite-2 | node6, node7 | `10.99.0.6/.7` / `10.200.0.5/.6` | 192.168.1.50/.51 | retirés |

Pairs WireGuard LAN finaux : Beaufort alarm-1 ↔ alarm-2 (`.2` / `.3`, existe), Izeron alarm-3 ↔ alarm-4 (`.4` / `.5` sur `192.168.1.120` / `.121`, posé à l'étape 1). Aucune adresse WireGuard ne change ce jour-là : seules les IP LAN d'alarm-3/4.

**Option ouverte, pas décidée (propriétaire, 2026-12-18)** : 5 voteurs (node1 à node5) avec un lien WireGuard **direct Beaufort ↔ Izeron** (pairs entre sites, sans passer par OVH). Sans ce lien, 5 voteurs perdent le leader quand OVH tombe (2 voteurs de chaque côté, quorum 3 : raison du choix à 3 voteurs, INV-090) ; avec lui, OVH en panne laisserait 4 voteurs sur 5 qui se joignent. Non implémentée : cette PR et ce runbook portent **3 voteurs**. Si elle est retenue : `ETCD_INITIAL_CLUSTER` / `ETCD_HOSTS` des 5 fichiers (node2/node3 en plus), défaut `etcd_voters`, pairs `wg0` entre sites, `relay_nodes` (le modèle INV-175 ne connaît qu'OVH comme relais), et deux `member add --learner` / `promote` de plus.

Notation (sur OVH) :
```bash
E="docker exec node1-etcd-1 etcdctl --endpoints=http://10.99.0.1:2379"
P="docker exec node1-patroni-1 patronictl -c /etc/patroni/patroni.yml"
```
Marge = nombre de voteurs etcd qu'on peut encore perdre sans perdre le quorum. Avec la procédure ci-dessous, la marge ne descend **jamais à 0**, sauf pendant le redémarrage d'un voteur par le CD à l'étape 6 (comme tout déploiement à 3 voteurs). Procédure répétée le 2026-11-06 sur un cluster jetable (ancienne numérotation, PR #299 ; Patroni 4.1.5, etcd 3.5.17) : mêmes commandes, noms changés. Durées de la prod : `ttl` 30 / `loop_wait` 10 / `retry_timeout` 10 (INV-188) ; liste des membres etcd relue par Patroni toutes les ~300 s ; membre arrêté proprement oublié de `$P list` en ~30 s.

**Règles apprises en direct le 2026-12-18 (renumérotation), appliquées ci-dessous** :
- **Timers en pause partout avant de commencer** : `alarm-cd-orchestrate.timer` (OVH) et, sur **chaque** machine, `alarm-host-sync.timer`, `alarm-cd-pull.timer`, `alarm-gateway-sync.timer`. Au redémarrage, un timer monotone dont l'échéance est passée reste « elapsed » **sans prochain déclenchement** : relancer chaque service une fois (`sudo systemctl start --no-block <svc>.service`) puis vérifier la colonne NEXT de `systemctl list-timers 'alarm-*'`.
- **`:stable` d'abord** : ne redémarrer aucun nœud avant que `:stable` soit promu sur le commit fusionné (un nœud a tiré l'ancien `:stable` et servi les anciens libellés). Vérifier sur la machine : `docker image inspect ghcr.io/claude-murgat/alarm-backend:stable --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'` = SHA fusionné.
- **etcd** : un membre qui rejoint reçoit la liste imprimée par `member add` dans l'environnement du shell (`ETCD_INITIAL_CLUSTER=<imprimée> ETCD_INITIAL_CLUSTER_STATE=existing`), qui l'emporte sur `--env-file` ; toujours **depuis `/opt/alarm`** (`start-prod-node.sh` et compose y lisent `.env.prod.*`). Règle ufw « Patroni (conteneur) -> etcd local » (`from 172.18.0.0/16 to <IP WG> port 2379`, posée par `10-harden.sh`) présente sur tout nouveau voteur ; réseau compose `172.18.0.0/16` (à vérifier). Volumes etcd d'un ancien membre supprimés avant de rejoindre.
- **Arrêter l'ancienne pile avant de changer le commit de `/opt/alarm`** : après la fusion, `.env.prod.node6/7` n'existent plus (et un `.env.prod.N` désigne toujours une machine précise).
- **Leader Patroni** : le faire basculer (`curl -s -X POST http://<IP WG du leader>:8008/switchover -H 'Content-Type: application/json' -d '{"leader":"nodeX","candidate":"nodeY"}'`, ou `$P switchover`) avant d'éteindre, déplacer ou retirer le nœud qui le porte.
- **WireGuard** : éditer `wg0.conf` par programme en cherchant la clé avec `re.escape` (les clés contiennent `+` et `/`), puis comparer `sudo wg-quick strip wg0` et `sudo wg showconf wg0` après `wg syncconf` (le fichier doit être ce qui tourne). Pour changer l'adresse d'un pair sans coupure : le hub et les pairs portent temporairement l'ancienne et la nouvelle `/32` (`wg set wg0 peer <clé> allowed-ips <a>,<b>`), la machine ajoute la nouvelle adresse en secondaire, et c'est **seulement** quand elle a retiré l'ancienne que le hub et les pairs la retirent (pas utile ce jour-là : aucune adresse WireGuard ne change).
- **`known_hosts` d'OVH** (utilisateur `alarm`, celui du CD) : une entrée qui change d'IP est retirée (`sudo -u alarm ssh-keygen -R <IP>`), la nouvelle n'est apprise qu'après comparaison de l'empreinte (`ssh-keyscan -t ed25519 <IP> | ssh-keygen -lf -` contre `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` lu sur la machine).
- **SSH imbriqué par OVH** : `ssh -n` (sinon la commande intérieure avale l'entrée de la boucle) ; le mot de passe sudo d'onsite-1/2 est différent et n'est jamais écrit dans le dépôt.

**Prérequis** :
- **alarm-3 et alarm-4 rallumées à Beaufort au moins la veille** : `$P list` → node4, node5 « replica » `streaming`, lag ~0 ; à jour (`cat /var/lib/alarm/cd/host-sha` = master, `/var/lib/alarm/cd/node4.digest` et `node5.digest` sur OVH = digest de `:stable`) ; `sudo alarm-node-check` sans KO.
- Aucune alarme active ; `$E endpoint health --cluster` → node1, node6, node7 sains.
- **`192.168.1.120` et `.121` libres à Izeron** (`60-change-ip.sh` tourne à Beaufort et ne voit pas un conflit à Izeron). Depuis onsite-1 ou onsite-2 : `for ip in 192.168.1.120 192.168.1.121; do ping -c2 -W1 $ip; ip neigh show $ip; done` → 100 % de perte et `ip neigh` vide, `FAILED` ou `INCOMPLETE`. Dans la box d'Izeron : `.120` et `.121` **hors de la plage DHCP**.
- **APK** : l'APK en service essaie la façade, OVH, puis des IP LAN qui seront mortes (onsite-1/2 après l'étape 5, alarm-3/4 à Beaufort après l'étape 1) : le jour J il joint le cluster par Internet ; seul le secours LAN d'Izeron sans Internet manque jusqu'à l'APK de l'étape 8.
- Matériel d'Izeron : un modem (avec SIM) et un Arduino par machine, alarm-3 et alarm-4, câblage du contact sec. `/etc/alarm-gateway.env` d'alarm-3/4 : `GATEWAY_SITE=izeron` (déjà posé, INV-182 ; `STD_PLAN` les met déjà à Izeron).
- Clés publiques `wg0` d'alarm-3 et d'alarm-4 relevées (`infra/onsite/peers.md`, ou `sudo wg show wg0 public-key` sur chacune) pour le pair LAN.
- Aucune autre fusion sur master d'ici l'étape 6.

**0. Tout mettre en pause** (noter ce qui était actif) :
- OVH : `sudo systemctl stop alarm-cd-orchestrate.timer` (et `alarm-chaos.timer` s'il tourne).
- Sur chaque machine (OVH, alarm-1 à alarm-4, onsite-1, onsite-2) : `sudo systemctl stop alarm-host-sync.timer alarm-cd-pull.timer alarm-gateway-sync.timer`.
Marge : 3 voteurs (node1, node6, node7), quorum 2 → **marge 1**.

**1. alarm-3 puis alarm-4 à Izeron (toujours non votants), une machine à la fois.**
- `$P list` : si node4 (ou node5) est leader, le faire basculer vers node1 d'abord (règle « Leader Patroni »).
- À Beaufort, sur alarm-3 (alarm-4 : `192.168.1.121/24`) :
  ```bash
  cat /etc/resolv.conf; grep dns- /etc/network/interfaces   # noter le résolveur de la box de Beaufort
  sudo bash /opt/alarm/scripts/provision/60-change-ip.sh 192.168.1.120/24 192.168.1.1
  ```
  Elle redémarre 5 s après, hors réseau (mauvais sous-réseau à Beaufort) : sans gravité, ce n'est pas un voteur. L'éteindre, la transporter, la brancher au LAN d'Izeron.
- À Izeron, sur alarm-3 (`ssh alarm@192.168.1.120` depuis le LAN d'Izeron, ou `ssh alarm@10.99.0.4` par OVH ; sur le poste `ssh-keygen -R 172.16.1.120`, empreinte comparée avant d'accepter la nouvelle IP) :
  ```bash
  sudo bash /opt/alarm/scripts/provision/10-harden.sh   # ufw : SSH et 8000 ouverts à 192.168.1.0/24
  docker network inspect node4_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'   # 172.18.0.0/16 attendu
  sudo ufw status | grep 2379     # « Patroni (conteneur) -> etcd local » vers 10.99.0.4 (alarm-4 : node5_default, 10.99.0.5)
  sudo ufw status numbered        # facultatif : retirer les règles 172.16.0.0/16 de Beaufort (sudo ufw delete <n>)
  ```
  Sous-réseau compose différent : `sudo ufw allow from <ce sous-réseau> to 10.99.0.4 port 2379 proto tcp`. DNS : remplacer le résolveur de la box de Beaufort par `192.168.1.1` dans `/etc/resolv.conf` (et une éventuelle ligne `dns-nameservers`), sinon chaque requête attend la box absente.
  Le tunnel vers OVH repart seul (roaming, `PersistentKeepalive`) : `$P list` → node4 `streaming`, lag ~0. Façade (`wg1`) : rien à faire (le VPS n'a pas d'`Endpoint` pour eux) ; vérifier `sudo wg show wg1 latest-handshakes` (< 2 min) et `sudo alarm-node-check | grep wg1`.
- Même chose pour alarm-4.
- **Pair LAN alarm-3 ↔ alarm-4** (avant l'étape 2 ; le standard n'en a pas, `docs/STANDARD_MACHINE.md` §5.2) : sur alarm-3, ajouter à `/etc/wireguard/wg0.conf`
  ```ini
  [Peer]
  # alarm-4 (node5), pair LAN direct a Izeron (INV-090)
  PublicKey = <clé wg0 d'alarm-4>
  Endpoint = 192.168.1.121:51820
  AllowedIPs = 10.99.0.5/32
  ```
  et sur alarm-4 le symétrique (`<clé wg0 d'alarm-3>`, `192.168.1.120:51820`, `10.99.0.4/32`), puis sur chacun `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'` et la comparaison `wg-quick strip` / `wg showconf`. Un pair alarm-3 ↔ alarm-4 déjà posé à Beaufort (`172.16.1.120/.121`) : repointer ses **deux** `Endpoint` (un `/32` périmé ne retombe pas sur le relais, §9.3). Vérifier : `sudo wg show wg0 latest-handshakes`, `ping -c3 10.99.0.5` depuis alarm-3 < 1 ms (par OVH : ~30 ms).
- **Passerelles d'Izeron, sans trou de SMS ni d'appel** (INV-193) : modem et Arduino sur alarm-3 **et** sur alarm-4, contact sec câblé, **avant** de retirer ceux d'onsite-2 (gardés jusqu'à l'étape 5). Onglet Cluster : modem `ok` et contact « fermé » pour alarm-3 et alarm-4 (un Arduino déplacé n'alarme qu'après avoir lu son contact fermé une fois, INV-198). **Alarme de test** à Izeron (SMS + appel). Un seul jeu de matériel : le déplacer d'onsite-2 vers alarm-3 (quelques minutes sans SMS ni appel à Izeron) et enregistrer `gateway_hosts` sans alarm-4 à l'étape 6.
Marge etcd inchangée : **marge 1**.

**Fenêtre des étapes 2 à 4 (de la promotion de node4 au retrait de node7 : 4 puis 5 voteurs)** : onsite-1/2 et alarm-3/4 ne se joignent **que par OVH**, même sur le LAN d'Izeron. Une panne d'OVH pendant cette fenêtre = plus de leader. Vérifier OVH juste avant et enchaîner 2 à 4 (quelques minutes).

**2. node4 devient voteur** (learner, qui ne vote pas, puis promu : la marge reste 1).
- Sur OVH :
  ```bash
  $E member add node4 --learner --peer-urls=http://10.99.0.4:2380
  # Member <ID4> added to cluster …                 <- noter cet ID
  # ETCD_INITIAL_CLUSTER="node6=…,node4=http://10.99.0.4:2380,node1=…,node7=…"   <- copier telle quelle (4 membres)
  ```
  Refus `unhealthy cluster` (rien n'est changé) : un voteur absent, ou le dernier membre a rejoint il y a moins de 5 s ; réparer ou attendre 10 s.
- Sur alarm-3, **depuis `/opt/alarm`** (encore au commit d'avant cette PR : `.env.prod.node4` n'y cite pas `node4=`, donc `start-prod-node.sh 4` ne lancerait pas etcd ; d'où la commande directe) :
  ```bash
  cd /opt/alarm && set -a && . ./.env.prod.secrets && set +a
  docker volume ls | grep node4_etcd_data     # rien attendu (sinon : docker volume rm node4_etcd_data)
  ETCD_INITIAL_CLUSTER='<valeur imprimée par member add>' ETCD_INITIAL_CLUSTER_STATE=existing \
    docker compose --env-file .env.prod.node4 -p node4 up -d etcd
  ```
- Sur OVH : `$E member promote <ID4>` (« not in sync with leader » : relancer après quelques secondes). Avant la promotion, `$E endpoint health --cluster` dit node4 `rpc not supported for learner` : normal.
- `$E member list -w table` : node4 `started`, `IS LEARNER false` ; `$E endpoint health --cluster` : 4 sains. 4 voteurs, quorum 3 → **marge 1**.

**3. node5 devient voteur**, au moins 10 s après : même chose avec `node5`, `10.99.0.5`, sur alarm-4 `.env.prod.node5`, `-p node5`, `node5_etcd_data` et la liste à **5** membres imprimée ; `$E member promote <ID5>` ; 5 sains. 5 voteurs, quorum 3 → **marge 2**.

**4. Leader Patroni hors d'onsite-1/2, puis node6 et node7 retirés d'etcd** (OVH), **avant** de les débrancher (encore en marche : la marge ne passe jamais à 0).
```bash
$P list                                     # leader ?
curl -s -X POST http://10.99.0.6:8008/switchover -H 'Content-Type: application/json' \
  -d '{"leader":"node6","candidate":"node4"}'   # seulement si node6 est leader (node7 : 10.99.0.7, "node7")
$P list                                     # node4 Leader, replicas « streaming » sur la nouvelle timeline
$E member list -w table                     # noter les ID de node6 et node7
$E member remove <ID_node6>                 # 4 voteurs, quorum 3 : marge 1
$E member remove <ID_node7>                 # 3 voteurs (node1, node4, node5), quorum 2 : marge 1
$E endpoint health --cluster                # node1, node4, node5 sains
```
Un etcd retiré s'arrête seul (`permanently removed`), `restart: unless-stopped` le relance en boucle sans effet sur les autres jusqu'à l'étape 5. Les Patroni de node6/node7 restent replicas `streaming`.

**5. Débrancher onsite-1 et onsite-2.**
- **Façade d'abord** (VPS `51.77.222.190`, root, après la sauvegarde de [`infra/facade/README.md`](../infra/facade/README.md), « Retirer un nœud ») : supprimer les `BalancerMember` `http://10.200.0.5:8000` et `http://10.200.0.6:8000`, `apache2ctl configtest && systemctl reload apache2` ; puis leurs deux `[Peer]` (`AllowedIPs = 10.200.0.5/32`, `10.200.0.6/32`, clés de `peers.md`, recherchées avec `re.escape`) de `/etc/wireguard/wg0.conf`, `wg syncconf wg0 <(wg-quick strip wg0)`, comparaison `wg-quick strip` / `wg showconf`. Ne toucher à rien d'autre (`.2` à `.4` ne sont pas à nous). Vérifier : `curl -s -o /dev/null -w '%{http_code}\n' https://alarme.charlesmurgat.com/health` → `200`.
- Puis sur chacune, **avant tout changement de commit de `/opt/alarm`** : `cd /opt/alarm && docker compose --env-file .env.prod.node6 -p node6 down` (onsite-2 : `node7`), `sudo systemctl disable --now alarm-sms-gateway`, modem et Arduino d'onsite-2 débranchés, arrêt de la machine (volumes `node6_*` / `node7_*` à supprimer si la machine resert). Patroni les oublie en ~30 s. **Marge 1**, aucune écriture perdue.
- **Entre les étapes 5 et 6**, les Patroni ont encore `ETCD_HOSTS` = 10.99.0.1/.6/.7 : un Patroni **en marche** découvre seul les membres etcd (relecture ~300 s), rien à faire ; un Patroni **redémarré** d'ici là ne connaît que ces hôtes et apprend les autres par 10.99.0.1 (si l'etcd d'OVH manque : `waiting on etcd`). Donc enchaîner l'étape 6, ne redémarrer ni Patroni ni machine, garder OVH debout. `$P list` affiche deux `ERROR - Failed to get list of machines from http://10.99.0.6:2379` (puis `.7`) : attendu. Secours pour un nœud bloqué :
  ```bash
  cd /opt/alarm && set -a && . ./.env.prod.secrets && set +a
  ETCD_HOSTS=10.99.0.1:2379,10.99.0.4:2379,10.99.0.5:2379 \
    docker compose --env-file .env.prod.nodeN -p nodeN up -d --no-deps patroni
  ```
- **Emails attendus** si l'étape 6 finit plus de 10 min après l'étape 5 : INV-172 « Passerelle onsite-2 (Izeron) muette » ; INV-189 « Nœud injoignable : onsite-1 · node6 (Izeron) » et « onsite-2 · node7 » (puis oubliés sans « rétabli » avec la nouvelle image). Pour éviter INV-189 : enregistrer dès l'étape 5 la clé SystemConfig `node_locations` = `node1:ovh,node2:beaufort,node3:beaufort,node4:izeron,node5:izeron`, la supprimer à l'étape 6.

**6. Fusionner la PR « NE PAS FUSIONNER AVANT LE JOUR J », mettre les machines au commit, reprendre le CD.**
- Fusionner (SHA `M` du commit de fusion), attendre `:stable` = `M` (INV-190 : ~10 min si la PR est à jour de master et verte, sinon après la CI master).
- Sur chaque machine (OVH, alarm-1 à alarm-4) : `sudo systemctl start alarm-cd-pull.service` puis le label `org.opencontainers.image.revision` de `alarm-backend:stable` = `M` (règle « `:stable` d'abord ») ; puis `sudo systemctl start alarm-host-sync.service` (aligne `/opt/alarm` sur `M` ; sur OVH, installe orchestrateur, canary et rollback, `infra/node1/install.sh`). Vérifier :
  ```bash
  cat /var/lib/alarm/cd/host-sha                                   # = M, partout
  ls /opt/alarm/.env.prod.node*                                     # node1 à node5, plus node6 ni node7
  grep ^ETCD_INITIAL_CLUSTER= /opt/alarm/.env.prod.node1            # node1=.1, node4=.4, node5=.5
  grep ^NODES_ORDER= /usr/local/bin/alarm-cd-orchestrate            # OVH : NODES_ORDER=(1 5 4 3 2)
  ```
  Une machine pas encore à `M` (`journalctl -u alarm-host-sync -n 50`) : attendre ; son canary la relancerait avec l'ancien `.env.prod.nodeN`. `alarm-chaos.sh` est installé à la main (§9ter de `docs/CD_DESIGN.md`) si `alarm-chaos.timer` doit reprendre.
- Reprendre les timers sur chaque machine : `sudo systemctl start alarm-host-sync.timer alarm-cd-pull.timer alarm-gateway-sync.timer`, puis `sudo systemctl start --no-block alarm-gateway-sync.service` (les deux autres services viennent de tourner) et `systemctl list-timers 'alarm-*'` : chaque timer a une échéance NEXT.
- CD (OVH) : `sudo rm /var/lib/alarm/cd/node*.digest` (redéploie les 5 nœuds, avec les nouveaux `.env.prod.nodeN`), `sudo systemctl start alarm-cd-orchestrate.timer`, `sudo systemctl start --no-block alarm-cd-orchestrate.service`, `systemctl list-timers alarm-cd-orchestrate.timer`. Le CD redéploie 1, 5, 4, 3, 2 (le leader Patroni avant-dernier, INV-197 ; node2 dernier, fin de chaîne) : chaque Patroni reçoit `ETCD_HOSTS` = 10.99.0.1/.4/.5 ; les etcd de node1/node4/node5 sont recréés (le nouvel `ETCD_INITIAL_CLUSTER` est ignoré sur un volume existant). Pendant le redémarrage d'un voteur : **marge 0** (comme tout déploiement à 3 voteurs) ; sinon **marge 1**.
- SystemConfig : `node_locations` (étape 5), `node_machines`, `retiring_nodes`, `etcd_voters`, `relay_nodes` ou `gateway_hosts` enregistrées à la main : les corriger ou les supprimer (une clé enregistrée remplace son défaut). Contrôle sur le leader : `SELECT key, value FROM system_config WHERE key IN ('node_locations','node_machines','retiring_nodes','etcd_voters','relay_nodes','gateway_hosts');`. Une seule passerelle à Izeron (étape 1) : `gateway_hosts` = `alarm-1:node2,alarm-2:node3,alarm-3:node4`.

**7. Vérifier.**
- `$E member list -w table` : node1, node4, node5 seuls ; `$E endpoint health --cluster` : 3 sains. `$P list` : node1 à node5, un leader, replicas `streaming`, lag ~0, plus de ligne `ERROR`.
- Web, onglet Cluster : groupes OVH, Beaufort (alarm-1, alarm-2), Izeron (alarm-3, alarm-4) (ordre INV-161 du 2026-12-18) ; plus de « Legacy (Izeron) ». Onglet Tests, Résilience : voteurs node1, node4, node5, passerelles alarm-1 à alarm-4 ; « OVH » → leader oui (2/3), vrai **seulement grâce au pair LAN alarm-3 ↔ alarm-4** (`ping -c3 10.99.0.5` depuis alarm-3 < 1 ms).
- Alarme de test à Izeron et à Beaufort (SMS, appel, escalade, résolution). En-tête : Izeron compte encore le modem d'onsite-2 pendant 24 h (INV-158).
- CD : passage suivant `success` sur les 5 nœuds ; `alarm-chaos.timer` relancé s'il l'était.
- Passerelles (alarm-1 à alarm-4), `/etc/alarm-gateway.env` : vider ou supprimer `NODE6_URL` / `NODE7_URL` (sinon 3 s perdues par nœud mort à chaque recherche du primary, INV-174), ordre conseillé du tableau ci-dessus, puis `sudo systemctl restart alarm-sms-gateway`.
- OVH : retirer les pairs `10.99.0.6/32` et `10.99.0.7/32` de `/etc/wireguard/wg0.conf` (clés d'onsite-1/2 de `peers.md`, `re.escape`), `sudo bash -c 'wg syncconf wg0 <(wg-quick strip wg0)'`, comparaison `wg-quick strip` / `wg showconf` ; `sudo -u alarm ssh-keygen -R 10.99.0.6` et `-R 10.99.0.7` (`known_hosts` du CD).
- `sudo alarm-node-check` sur alarm-1 à alarm-4 : aucun KO ; façade `200`, plus de `10.200.0.5`/`.6` sur le VPS (`grep -c '10\.200\.0\.[56][/:]' /etc/apache2/conf-available/alarme-murgat-balancer.conf /etc/wireguard/wg0.conf` → `0`).
- `systemctl list-timers 'alarm-*'` sur chaque machine : aucun timer sans échéance.

**8. Publier l'APK du jour J** (après l'étape 7, CD `success`).
- PR qui ne change que `VERSION` (version suivante), fusion, puis `git tag vX.Y.Z <commit de fusion> && git push origin vX.Y.Z` (`CLAUDE.md`, « Faire une release ») ; `android-release.yml` publie l'APK, ses notes listent les 6 backends (INV-ANDROID-402). Les téléphones se mettent à jour par le bandeau (INV-ANDROID-705).
- Vérifier : au WiFi d'Izeron, `http://192.168.1.120:8000/health` et `http://192.168.1.121:8000/health` répondent ; à Beaufort, `172.16.1.118` / `.119`.

**Retour arrière** (répété le 2026-11-06) : avant l'étape 4, `$E member remove <ID5>` puis `<ID4>` (promus ou encore learners ; l'etcd retiré s'arrête seul), puis sur alarm-4 et alarm-3 `cd /opt/alarm && docker compose --env-file .env.prod.nodeN -p nodeN rm -sf etcd && docker volume rm nodeN_etcd_data` : on retrouve node1, node6, node7 sains. Après l'étape 4, revenir en arrière = ré-ajouter onsite-1/2 comme de nouveaux voteurs (même procédure qu'à l'étape 2, volumes etcd vidés).
