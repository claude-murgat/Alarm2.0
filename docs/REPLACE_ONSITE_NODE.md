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
- Affichage (web, onglets Cluster et Tests ; app Android) : `machine · nœud` (« alarm-3 · node4 ») d'après les clés SystemConfig `node_machines` et `retiring_nodes`, groupé « Izeron », « Beaufort », « OVH », puis « Legacy (Izeron) » en dernier (champ `group`, INV-161) ; un changement de machine ou de site se fait par ces clés, sans redéploiement.

> **2026-10-27** : alarm-1 et alarm-2 sont entrés en prod comme nœuds **non votants** node4 / node5 (node2 / node3 depuis le 2026-12-18).

Pour remplacer un voteur, on garde le **même `NODE_NAME` et la même IP WireGuard** que le nœud remplacé. Ainsi `.env.prod.nodeN`, `ETCD_INITIAL_CLUSTER`, l'orchestrateur CD (`alarm-cd-orchestrate`, `NODES_ORDER=(1 5 4 3 2 7 6)`) et les URLs de l'app ne changent pas. Seuls changent la clé WireGuard, les clés SSH et l'IP LAN (et `node_machines`, pour l'affichage).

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

Un nœud non votant n'a **aucun conteneur etcd** : son Patroni utilise les 3 etcd votants (10.99.0.1/.6/.7, `ETCD_HOSTS`) via WireGuard, relayés par OVH (`infra/onsite/peers.md`). Le quorum etcd reste 2 sur 3 : perdre le site beaufort ne le touche pas, et `ETCD_INITIAL_CLUSTER` ne change pas. Un nœud est non votant **parce que** son `.env.prod.nodeN` ne cite pas `nodeN=` dans `ETCD_INITIAL_CLUSTER` (seule source du rôle, lue par `start-prod-node.sh` et les scripts CD). `.env.prod.node2` à `.env.prod.node5` existent dans le repo ; les `PEER_TEST_URLS` des 7 nœuds listent les 6 autres.

**Avant l'arrivée d'un nœud annoncé par le dépôt** (alarm-3/4 = node4/node5 éteints) : chaque passage du CD le trouve injoignable et le reporte (`partial`, sans cooldown, les autres sont déployés, INV-167) ; la panne contrôlée refuse toute demande (« membre absent du cluster Patroni : node4 », INV-176) — pour tester avant leur arrivée, enregistrer `node_locations` sans eux (SystemConfig).

1. **Avant** : comme le §0 ci-dessus (provisionnement, timers CD, `.env.prod.secrets`, clé SSH de l'orchestrateur), dans l'ordre de [`scripts/provision/README.md`](../scripts/provision/README.md). WireGuard (`20-wireguard-node.sh` sur la machine, `21-wireguard-node1.sh` sur OVH) : générer la clé de la machine, déclarer son peer `10.99.0.X/32` **sur OVH seulement** (relais, `infra/onsite/peers.md`), noter la clé publique dans `peers.md`. `wg0` monté avec 10.99.0.X, puis vérifier que les votants répondent à travers le relais : `curl -s http://10.99.0.1:2379/health` (idem `.6`, `.7`).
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
5. **Passerelle (alarm-1 = node2)** : comme un nœud passerelle du §0, avec `GATEWAY_SITE=beaufort` dans `/etc/alarm-gateway.env`. `install.sh` y ajoute `NODE4_URL` à `NODE7_URL` s'ils manquent (sur toutes les passerelles, au prochain `alarm-host-sync`).
6. **CD** : l'orchestrateur suit `NODES_ORDER=(1 5 4 3 2 7 6)`. Depuis le 2026-10-29 (INV-167), un non votant (node2 à node5) qui ne répond pas est **reporté au prochain passage** sans bloquer les autres nœuds ; il reçoit la version courante dès qu'il revient (`docs/CD_DESIGN.md` §4, « Déploiement indépendant par site »). Les scripts CD d'OVH sont réinstallés par `alarm-host-sync` (`infra/node1/install.sh`, INV-141) ; le runner de panne contrôlée est **installé à la main** (`docs/CD_DESIGN.md` §9ter) : le réinstaller depuis `/opt/alarm` après le merge qui ajoute un nœud.
7. **Affichage** : machine et site viennent de `node_machines` / `node_locations` (SystemConfig, INV-161). Défauts déjà prévus pour node1 à node7 ; une clé enregistrée en base remplace son défaut entier : la compléter si elle existe.

**Retrait** : `docker compose --env-file .env.prod.nodeN -p nodeN down` sur le nœud. Aucun geste etcd. Patroni oublie le membre au bout du TTL.

---

## Ordre des nœuds dans `/etc/alarm-gateway.env` (passerelle, INV-174)

La passerelle cherche le backend primary dans l'ordre `NODE1_URL … NODE7_URL` et **mémorise** le dernier trouvé : en régime établi, une requête ne coûte qu'un `/health` ; après une bascule, l'ancien primary coûte `HTTP_TIMEOUT_SECONDS` (10 s, sa sonde garde la tolérance des échanges) puis le balayage repart dans l'ordre configuré, à 3 s par autre nœud mort (constante du code, INV-174). Tant qu'aucun nœud ne répond `primary` (élection, cluster sans quorum), chaque requête refait le balayage complet à 3 s par nœud. `HTTP_TIMEOUT_SECONDS` (10 s) reste celui des échanges de données et de la sonde du primary mémorisé : ne pas le baisser.

Ordre conseillé (son site d'abord, OVH ensuite, l'autre site en dernier) — **édition manuelle optionnelle**, `install.sh` ne la fait pas :

| Passerelle | `NODE1_URL` | `NODE2_URL` | `NODE3_URL` | `NODE4_URL` | `NODE5_URL` | `NODE6_URL` | `NODE7_URL` |
|---|---|---|---|---|---|---|---|
| Izeron (onsite-2) | `http://10.99.0.7:8000` | `http://10.99.0.6:8000` | `http://10.99.0.1:8000` | `http://10.99.0.2:8000` | `http://10.99.0.3:8000` | `http://10.99.0.4:8000` | `http://10.99.0.5:8000` |
| Beaufort (alarm-1) | `http://10.99.0.2:8000` | `http://10.99.0.3:8000` | `http://10.99.0.1:8000` | `http://10.99.0.6:8000` | `http://10.99.0.7:8000` | `http://10.99.0.4:8000` | `http://10.99.0.5:8000` |

Les noms `NODEx_URL` ne désignent pas un nœud : seule la position compte. Défaut posé par `install.sh` : `NODEk_URL = http://10.99.0.k:8000`, qui depuis la renumérotation du 2026-12-18 est aussi le backend de nodek (rien à changer sur les machines). Après édition : `sudo systemctl restart alarm-sms-gateway`.
