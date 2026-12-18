"""
Configuration de la gateway modem on-site — Alarm 2.0.
Toutes les valeurs sont lisibles depuis les variables d'environnement.
Creer /etc/alarm-gateway.env avec ces variables pour la production.
"""
import os
import socket

# URLs des noeuds backend (cluster Patroni). En prod (/etc/alarm-gateway.env), NODEk_URL = http://10.99.0.k:8000
# = nodek (INV-204 : 1 = OVH, 2..5 = alarm-1..4 ; 6/7 = onsite-1/2, retires le jour du demenagement). NODE4 a NODE7
# optionnels : vides par defaut, ignores dans ALL_NODE_URLS (dev/CI inchanges : localhost:8000-8002).
NODE1_URL = os.getenv("NODE1_URL", "http://localhost:8000")
NODE2_URL = os.getenv("NODE2_URL", "http://localhost:8001")
NODE3_URL = os.getenv("NODE3_URL", "http://localhost:8002")
NODE4_URL = os.getenv("NODE4_URL", "")
NODE5_URL = os.getenv("NODE5_URL", "")
NODE6_URL = os.getenv("NODE6_URL", "")
NODE7_URL = os.getenv("NODE7_URL", "")
ALL_NODE_URLS = [u for u in (NODE1_URL, NODE2_URL, NODE3_URL, NODE4_URL, NODE5_URL, NODE6_URL, NODE7_URL) if u]

# Legacy aliases (sms_gateway.py et health_monitor.py, pas modem_gateway.py en service). En prod, VPS2_URL = NODE2_URL
# = alarm-1 depuis la renumerotation du 2026-12-18 (onsite-1 avant).
VPS1_URL = NODE1_URL
VPS2_URL = NODE2_URL

# Cle d'authentification pour les endpoints /internal/sms/* et /internal/calls/*
GATEWAY_KEY = os.getenv("GATEWAY_KEY", "changeme-in-prod")

# Numeros de telephone d'alerte (pour le health monitor)
# Format E.164 separe par virgules : "+33600000001,+33600000002"
ALERT_RECIPIENTS = [
    n.strip() for n in os.getenv("ALERT_RECIPIENTS", "").split(",") if n.strip()
]

# Modem SIM7600E-H
MODEM_AT_PORT = os.getenv("MODEM_AT_PORT", "")  # Vide = auto-detect
MODEM_BAUD_RATE = int(os.getenv("MODEM_BAUD_RATE", "115200"))

# Intervalles (secondes)
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))
HEALTH_CHECK_INTERVAL_SECONDS = int(os.getenv("HEALTH_CHECK_INTERVAL_SECONDS", "300"))

# Cooldown entre deux alertes health monitor (evite le spam)
ALERT_COOLDOWN_SECONDS = int(os.getenv("ALERT_COOLDOWN_SECONDS", "1800"))

# Timeout HTTP pour les requetes vers les backends
HTTP_TIMEOUT_SECONDS = int(os.getenv("HTTP_TIMEOUT_SECONDS", "10"))
# INV-174 : sonde /health des candidats autres que le primary memorise (un noeud mort coute 3 s,
# une fois par bascule grace au cache) ; le primary memorise et les echanges de donnees gardent
# HTTP_TIMEOUT_SECONDS.
PRIMARY_PROBE_TIMEOUT_SECONDS = 3

# ── Contact sec NC local (INV-120 V2) ──────────────────────────────────────
# Déclenchement d'alarme par capteur câblé en NC (Normally Closed) sur la
# GPIO 43 du module SIM7600. Refonte 2026-05-18 (issue #112) : level-based
# reconciliation. La gateway poll son contact toutes les N secondes et POST
# son état courant ("open" ou "closed") vers le backend, qui reconcilie.
# Stateless : aucun cache local, aucune mémoire d'événement. Un reboot de la
# gateway est sans conséquence — le prochain poll reconcilie tout.
#
# Politique d'agrégation côté backend = OR fail-to-alarm (INV-122) sur les N
# gateways alive. Détection dissensus si states divergents > 5 min (INV-123).
#
# Sur le HAT Waveshare SIM7600X 4G HAT (vérifié 2026-05-13 sur node2 onsite,
# firmware SIM7600M22_V2.0.1) :
#   - Label silkscreen "IO43" du header droit jaune = GPIO 43 du module
#     SIM7600 (lecture via AT+CGGETV=43 / AT+CGDRT=43,0). Mapping confirmé
#     empiriquement : touch 3V3 → CGGETV=43 lit 1 ; lâché → lit 0.
#   - GPIO 43 supporte le maintien 3V3 sans freeze (30s testé, 4818/4818
#     stable, AT health 5/5 OK). Default-low naturel quand floating.
#   - Câblage minimaliste : un fil entre 3V3 et IO43 avec le contact NC
#     coupé au milieu. Pas de résistance externe nécessaire.

# Feature flag — défaut OFF pour ne pas surprendre les déploiements existants.
DRY_CONTACT_ENABLED = os.getenv("DRY_CONTACT_ENABLED", "false").lower() in ("true", "1", "yes")

# Identifiant unique de cette gateway côté backend (INV-122 multi-gateway).
# Doit être stable dans le temps pour qu'une row gateway_states soit upserted
# au même endroit à chaque poll. Par défaut = hostname système (suffisant pour
# 2 nœuds onsite identifiés par leur nom de host).
GATEWAY_ID = os.getenv("GATEWAY_ID", socket.gethostname())

# INV-155 : site de cette gateway (izeron, beaufort). Vide = default_site du backend.
# Une liste "izeron,beaufort" n'est admise que sur le cluster de test (un modem, deux sites).
GATEWAY_SITE = os.getenv("GATEWAY_SITE", "").strip()

# Numéro de GPIO module SIM7600. Sur le HAT Waveshare SIM7600X : 43 = label
# IO43 (mapping validé 2026-05-13). Pins addressables découvertes sur
# firmware SIM7600M22_V2.0.1 : 3, 6, 41, 43, 44, 77 (40=STATUS réservé).
# Default 43 car c'est la seule physiquement exposée en breakout sur ce HAT.
DRY_CONTACT_GPIO_PIN = int(os.getenv("DRY_CONTACT_GPIO_PIN", "43"))

# Valeur brute lue par AT+CGGETV au REPOS (0 ou 1).
# Câblage GPIO 43 retenu : 3V3 ─── [contact NC] ─── IO43.
# Repos NC fermé → IO43=3V3 → CGGETV=43 lit 1 → mappé en "closed".
# Alarme NC ouvert → IO43 flottant, default-low → CGGETV=43 lit 0 → "open".
# NORMAL_VALUE=1 par défaut. Tout sample != NORMAL_VALUE est mappé en "open".
DRY_CONTACT_NORMAL_VALUE = int(os.getenv("DRY_CONTACT_NORMAL_VALUE", "1"))

# Période de polling en secondes : REPLI seulement (INV-202). La cadence se règle
# depuis le web (1 à 5 s, onglet Escalade) et arrive dans la réponse de chaque
# report-state ; cette valeur ne sert que si le backend est injoignable, pas à
# jour ou renvoie une valeur invalide. Défaut 5 s (cf design level-based issue
# #112). Le backend marque une gateway comme silencieuse au-delà de
# GATEWAY_LIVENESS_WINDOW_SECONDS (défaut 15 s, soit 3 polls à 5 s manqués).
DRY_CONTACT_POLL_SECONDS = float(os.getenv("DRY_CONTACT_POLL_SECONDS", "5"))

# Source du contact sec : "modem" (GPIO SIM7600 via AT, historique) ou "host"
# (microcontrôleur USB type Arduino qui pousse "DC:<0|1>"). Le mode "host"
# DÉCOUPLE le contact-sec du modem : il reste lisible même quand le SIM7600
# drop du bus USB (cf incidents 2026-06). Un GPIO du modem est un mauvais
# endroit pour un input de sécurité (1,8 V, pulls imposés, couplé au circuit
# d'allumage PWR). Défaut "modem" pour ne pas changer les déploiements existants.
DRY_CONTACT_SOURCE = os.getenv("DRY_CONTACT_SOURCE", "modem").strip().lower()

# Mode host : port série du µC. Vide = auto-détect (/dev/serial/by-id/*Arduino*
# puis /dev/ttyACM*). Préférer le chemin by-id (stable) en prod.
DRY_CONTACT_HOST_PORT = os.getenv("DRY_CONTACT_HOST_PORT", "")
DRY_CONTACT_HOST_BAUD = int(os.getenv("DRY_CONTACT_HOST_BAUD", "115200"))

# Mode host : fenêtre de fraîcheur. Si le µC se tait plus longtemps (débranché /
# HS / firmware planté), la gateway cesse de reporter → le backend voit le
# silence (INV-122) au lieu d'un état périmé. Le firmware émet ~1 Hz, donc 5 s
# = 5 heartbeats manqués.
DRY_CONTACT_LIVENESS_SECONDS = float(os.getenv("DRY_CONTACT_LIVENESS_SECONDS", "5"))

# NB câblage host (Arduino UNO R4, INPUT_PULLUP) : contact NC entre une GPIO et
# GND → fermé=LOW=0, ouvert/coupé=HIGH=1. Donc en mode host, mettre
# DRY_CONTACT_NORMAL_VALUE=0 (l'inverse du mode modem).

# INV-198 : numéros de série des Arduinos armés (contact déjà lu fermé), un par ligne.
# Dossier créé par StateDirectory=alarm-gateway (unit alarm-sms-gateway).
DRY_CONTACT_ARMED_FILE = "/var/lib/alarm-gateway/armed-arduinos"


# Legacy (deprecated)
GAMMU_CONFIG = os.getenv("GAMMU_CONFIG", "/etc/gammurc")
