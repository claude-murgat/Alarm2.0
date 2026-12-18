# `infra/onsite/` — Configs versionnées des nœuds on-site

Ce dossier contient les fichiers de configuration de référence pour le provisioning des
nœuds on-site du cluster Alarme Murgat. Voir **[`docs/PROVISIONING_ONSITE.md`](../../docs/PROVISIONING_ONSITE.md)**
pour la procédure complète et les explications.

## Contenu

| Fichier | Destination sur la machine | Sujet |
|---|---|---|
| `ssh/99-hardening.conf` | `/etc/ssh/sshd_config.d/99-hardening.conf` | Désactive password auth + root SSH |
| `fail2ban/sshd.local` | `/etc/fail2ban/jail.d/sshd.local` | Jail SSH (permissif maxretry=100 phase install) |
| `apt.conf.d/52unattended-upgrades-local` | `/etc/apt/apt.conf.d/52unattended-upgrades-local` | Security-only, no auto-reboot |
| `apt.conf.d/20auto-upgrades` | `/etc/apt/apt.conf.d/20auto-upgrades` | Active les timers MAJ |
| `chrony.conf` | `/etc/chrony/chrony.conf` | NTP — pools FR + Debian |
| `journald.conf.d/persistent.conf` | `/etc/systemd/journald.conf.d/persistent.conf` | Logs persistants 2 Go max |
| `sysctl.d/99-alarm-postgres.conf` | `/etc/sysctl.d/99-alarm-postgres.conf` | swappiness=1, dirty ratios bas |
| `wg0.conf.example` | `/etc/wireguard/wg0.conf` (avec privatekey injectée) | Mesh Wireguard cluster (10.99.0.x) |
| `wg1-facade.conf.example` | `/etc/wireguard/wg1.conf` (via `scripts/wg-facade-setup.sh`) | **2ᵉ** tunnel WG vers le VPS OVH façade (10.200.0.x) — expose l'UI alarme publiquement. Interface séparée, ne touche pas wg0 |
| `peers.md` | (doc seulement, pas de cible) | Index des public keys + plans d'adressage WG (mesh **et** façade OVH) |
| `systemd/alarm-cd-pull.service` | `/etc/systemd/system/alarm-cd-pull.service` | Pull idempotent GHCR `:stable` (CD V1) |
| `systemd/alarm-cd-pull.timer` | `/etc/systemd/system/alarm-cd-pull.timer` | Timer 5 min pour le pull (CD V1) |
| `systemd/alarm-4g-standby.service` | `/etc/systemd/system/alarm-4g-standby.service` | Secours internet 4G en standby chaud (QMI, métrique 300) |
| `systemd/alarm-modem-rat.service` | `/etc/systemd/system/alarm-modem-rat.service` | Remet `CNMP=2` (sélection réseau automatique) au boot — `CNMP=54` bloquait l'inscription (2026-10-21) |
| `systemd/alarm-modem-watchdog.service` | `/etc/systemd/system/alarm-modem-watchdog.service` | Watchdog modem : auto-récup d'un drop USB (PCI rescan, une fois par épisode, seulement pour un modem déjà vu — INV-184) + alerte email |
| `systemd/alarm-sms-gateway.service` | `/etc/systemd/system/alarm-sms-gateway.service` | Passerelle `modem_gateway.py` (SMS, appels, contact sec) sur chaque machine ; attend le modem sans sortir (INV-182/183) ; Arduinos armés dans `/var/lib/alarm-gateway` (INV-198) |
| `udev/99-alarm-arduino-dfu.rules` | `/etc/udev/rules.d/99-alarm-arduino-dfu.rules` | Bootloader DFU de l'Arduino UNO R4 (`2341:0369`) ouvrable par la passerelle (groupe `dialout`) : programmation automatique, INV-198 (avec le `dfu-util` d'Arduino épinglé, posé par `install.sh` en `/usr/local/lib/alarm-gateway/dfu-util`) |
| `systemd/alarm-disk-check.service` | `/etc/systemd/system/alarm-disk-check.service` | Sonde remplissage disque (`/` + `/var/lib/docker`) → alerte email si seuil dépassé (oneshot, lancé par le timer) |
| `systemd/alarm-disk-check.timer` | `/etc/systemd/system/alarm-disk-check.timer` | Timer 15 min de la sonde disque (garde-fou anti-saturation, cf incident WAL 2026-06-22) |
| `standard.env` | `/usr/local/share/alarm/standard.env` | Valeurs attendues de la **machine standard** (plan des machines, modèle, BIOS, Secure Boot, units…) : `docs/STANDARD_MACHINE.md`, lu par `alarm-node-check` et `scripts/provision/` |
| `systemd/alarm-node-check.service` | `/etc/systemd/system/alarm-node-check.service` | Contrôle de conformité au standard (INV-186), lecture seule ; KO au niveau warning du journal |
| `systemd/alarm-node-check.timer` | `/etc/systemd/system/alarm-node-check.timer` | Le lance chaque jour à 06:00 (rattrapé au démarrage) |
| `install.sh` | *(exécutable)* | **Installe toute la stack modem + la supervision disque** : units ci-dessus + scripts `/opt/alarm/{4g-standby.sh,modem-set-rat.py,modem-watchdog.py,disk-check.sh,send-alert-email.py}` (sources dans `scripts/`) + user `alarm-gateway` (groupe `dialout`) + code gateway `→ /opt/alarm-gateway/` + `/etc/alarm-gateway.env` (valeurs non secrètes) |

## Stack modem on-site (gateway SMS/voix + secours 4G + watchdog)

Le SIM7600 porte 3 fonctions : **SMS + appels vocaux** d'escalade, **secours internet 4G**,
et un **watchdog** qui le récupère s'il drop du bus USB. (Le **contact sec** est lu depuis
2026-06-18 par un **Arduino UNO R4 sur USB**, `DRY_CONTACT_SOURCE=host` — **découplé du modem**
pour qu'il survive à un drop USB ; cf INV-120 + `gateway/firmware/dry_contact_r4/`.) Tout se
déploie d'un coup, de façon idempotente, depuis un checkout du repo sur le nœud :

```bash
sudo bash infra/onsite/install.sh
```

Le script tourne sur **chaque** machine sur site (INV-182 : modem et Arduino branchables sur
n'importe laquelle) : il crée le user `alarm-gateway` (groupe `dialout`, sinon `Permission denied`
sur `/dev/ttyUSB*`), copie les units + scripts, déploie le code gateway (`modem_gateway.py`, le
superset contact+voix+SMS — **pas** le legacy `sms_gateway.py`), crée `/etc/alarm-gateway.env`, puis
active et démarre la passerelle et la pile modem (sans modem : elles attendent, sans échec).
Runbook complet : [`docs/FAILOVER_4G.md`](../../docs/FAILOVER_4G.md).
À poser à la main (non posés par le script) : `GATEWAY_KEY` (secret) et `GATEWAY_SITE` (site de la
machine) dans `/etc/alarm-gateway.env`, `SMTP_*` dans `/opt/alarm/.env.prod.{node<N>,secrets}`
(alertes email du watchdog).

## Supervision disque (garde-fou anti-saturation)

Le **2026-06-22** le cluster est tombé en entier (plus de leader Patroni, alarme
incapable de sonner) parce que du **WAL a saturé les disques** d'onsite-1 (alors node1, 207 Go de WAL
→ 100 %) et d'OVH (alors node3, 100 %) ; PostgreSQL ne redémarrait plus. Surtout, la panne
est restée **silencieuse 2,5 jours** : *rien* ne surveillait le remplissage disque.

`alarm-disk-check.timer` (15 min) lance [`scripts/disk-check.sh`](../../scripts/disk-check.sh),
qui vérifie `/` et `/var/lib/docker` via `df` et envoie **un** email par épisode au-delà
d'un seuil (**WARN ~85 %**, **CRIT ~92 %**), re-notifie un problème persistant au plus
toutes les 6 h, puis un email de retour à la normale. L'envoi réutilise **exactement** la
même voie SMTP que le watchdog modem — [`scripts/send-alert-email.py`](../../scripts/send-alert-email.py),
mêmes secrets `/opt/alarm/.env.prod.*`. Aucune dépendance (bash + `df` + `python3` stdlib).

Posé sur **les 3 nœuds** par `install.sh` (le timer est `enable --now` : une sonde
read-only sans risque, et ne pas la démarrer reproduirait l'incident). **OVH** (node1, cloud,
sans modem) n'a besoin que de la sonde + des `SMTP_*` dans `/opt/alarm/.env.prod.{node1,secrets}`
— les avertissements modem de `install.sh` y sont attendus et sans effet.

```bash
sudo /opt/alarm/disk-check.sh --dry-run      # affiche les % et niveaux, n'envoie rien
sudo /opt/alarm/disk-check.sh --test-email   # vérifie la chaîne SMTP de bout en bout
```

Seuils et chemins surchargeables par variables d'env (`DISK_WARN_PCENT`, `DISK_CRIT_PCENT`,
`DISK_CHECK_PATHS`, `DISK_RENOTIFY_HOURS`) — cf en-tête du script.

## Exposition publique via VPS OVH (tunnel façade `wg1`)

En plus du mesh cluster (`wg0`, 10.99.0.x), chaque nœud sur site monte un **2ᵉ tunnel
WireGuard `wg1`** (sous-réseau `10.200.0.0/24`) vers un **VPS OVH à IP fixe** qui
sert `https://alarme.charlesmurgat.com` (backends port `8000`, INV-199,
[`infra/facade/`](../facade/README.md)). Interface **séparée** — `wg0` n'est jamais
touché. Roaming complet (survit au déménagement de site). Aucune règle ufw sur `wg1`.

```bash
sudo bash /opt/alarm/scripts/wg-facade-setup.sh 10.200.0.7/24   # alarm-1 (.8 alarm-2, .9 alarm-3, .10 alarm-4 : STD_FACADE_PLAN)
```

Détails (adressage, clés publiques à déclarer côté OVH, MTU 1280, pas de règle ufw) :
[`peers.md` § Tunnel façade OVH](peers.md). Template : [`wg1-facade.conf.example`](wg1-facade.conf.example).

## Maintenance

**Si tu modifies une de ces configs sur une machine en prod, MAJ également ce dossier
dans le même commit.** Sinon la 2e machine on-site divergera silencieusement et le clone
deviendra impossible.

Pour mettre une nouvelle machine au standard : `docs/STANDARD_MACHINE.md` et
`scripts/provision/README.md` ; vérifier ensuite `sudo alarm-node-check` (INV-186).
