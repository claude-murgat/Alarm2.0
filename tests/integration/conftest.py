"""
Fixtures pour les tests d'integration tier 2.

Strategie : FastAPI TestClient contre SQLite temp (un fichier par session pytest).
- Pas besoin de cluster Patroni / Docker compose (rapide, isole).
- Les seed users (admin, user1, user2) sont crees au demarrage du lifespan.
- Pour CI, DATABASE_URL peut etre overridee (ex: postgres service container).

Important : DATABASE_URL DOIT etre defini AVANT l'import de backend.app,
car backend/app/database.py:8-15 cree l'engine au moment de l'import.
"""
import os
import tempfile

# --- Setup env AVANT tout import de backend.app ---
_TEST_DB_FILE = os.environ.get("TEST_DB_FILE")
if not _TEST_DB_FILE:
    _f = tempfile.NamedTemporaryFile(delete=False, suffix=".db", prefix="alarm-int-")
    _f.close()
    _TEST_DB_FILE = _f.name
    os.environ["TEST_DB_FILE"] = _TEST_DB_FILE

os.environ.setdefault("DATABASE_URL", f"sqlite:///{_TEST_DB_FILE}")
os.environ.setdefault("SECRET_KEY", "integration-test-secret-not-for-prod")
# /api/test/* endpoints disponibles en tier 2 (utilises par les tests E2E,
# notamment connected-users-detailed pour le chantier #21 failover bloquant).
# En prod, ENABLE_TEST_ENDPOINTS=false => 404 (cf INV-076).
os.environ.setdefault("ENABLE_TEST_ENDPOINTS", "true")
# Empeche les background tasks (escalation/watchdog) de spammer pendant les tests :
# elles tournent quand meme via lifespan mais leur tick est de l'ordre de la minute.

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _horloge_injectable_a_zero():
    """Horloge injectable (backend.app.clock) a zero avant et apres chaque test. En ordre aleatoire (CI), un test
    qui l'avancait sans la remettre faussait les suivants : test_site_dry_contact_inv195 vu a +3 h (2026-11-24),
    laisse par test_inv018b_kpi_mttr (+3 h), d'autres laissaient +8 j, +70 j, +120 s."""
    from backend.app import clock
    clock.reset()
    yield
    clock.reset()


@pytest.fixture(scope="session")
def real_gateway_silence_check():
    """INV-172 : le tick de fond de quorum_monitor_loop (60 s, is_leader pose en SQLite) ne doit pas
    signaler pendant un autre test une passerelle laissee par un test avec l'horloge avancee (email,
    audit). Neutralise pour la session du TestClient ; renvoie le vrai controle (test_gateway_silence_inv172)."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_gateway_silence_check
    quorum_monitor._run_gateway_silence_check = lambda now: None
    yield real
    quorum_monitor._run_gateway_silence_check = real


@pytest.fixture(scope="session")
def real_site_modem_check():
    """INV-185 : meme raison qu'INV-172 (tick de fond, etats de modem laisses par d'autres tests).
    Neutralise pour la session ; renvoie le vrai controle (test_site_modem_inv185)."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_site_modem_check
    quorum_monitor._run_site_modem_check = lambda now: None
    yield real
    quorum_monitor._run_site_modem_check = real


@pytest.fixture(scope="session")
def real_site_dry_contact_check():
    """INV-195 : meme raison qu'INV-172 (tick de fond, lignes gateway_states laissees par d'autres tests avec
    l'horloge avancee). Neutralise pour la session ; renvoie le vrai controle (test_site_dry_contact_inv195)."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_site_dry_contact_check
    quorum_monitor._run_site_dry_contact_check = lambda now: None
    yield real
    quorum_monitor._run_site_dry_contact_check = real


@pytest.fixture(scope="session")
def real_node_down_check():
    """INV-189 : meme raison (tick de fond, faux Patroni d'autres tests : un episode ouvert par un
    tick reel pourrait signaler un noeud plus tard). Neutralise pour la session ; renvoie le vrai
    controle (test_node_down_inv189)."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_node_down_check
    quorum_monitor._run_node_down_check = lambda now: None
    yield real
    quorum_monitor._run_node_down_check = real


@pytest.fixture(scope="session")
def real_etcd_space_check():
    """INV-196 : meme raison (tick de fond, faux etcd d'autres tests via ETCD_HOSTS). Neutralise pour la
    session ; renvoie le vrai controle (test_etcd_space_inv196)."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_etcd_space_check
    quorum_monitor._run_etcd_space_check = lambda: None
    yield real
    quorum_monitor._run_etcd_space_check = real


@pytest.fixture(scope="session")
def real_replica_reinit_check():
    """INV-168 : un tick de fond tombe entre l'installation du faux Patroni et le premier tick du
    test notait node4 bloque depuis l'heure reelle ; le tick du test (2030) le voyait bloque depuis
    ~3 ans et re-clonait aussitot. Neutralise pour la session ; renvoie le vrai controle."""
    from backend.app import quorum_monitor
    real = quorum_monitor._run_replica_reinit_check
    quorum_monitor._run_replica_reinit_check = lambda now: None
    yield real
    quorum_monitor._run_replica_reinit_check = real


@pytest.fixture(scope="session")
def client(real_gateway_silence_check, real_site_modem_check, real_site_dry_contact_check, real_node_down_check,
           real_replica_reinit_check, real_etcd_space_check):
    """TestClient FastAPI avec lifespan complet (tables crees + users seeded)."""
    # Import differe : garantit que DATABASE_URL est lu apres notre setenv.
    from backend.app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_token(client):
    """JWT admin (admin/admin123 seede par main.py:38-71)."""
    r = client.post("/api/auth/login", json={"name": "admin", "password": "admin123"})
    assert r.status_code == 200, f"login admin failed: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}
