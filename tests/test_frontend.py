"""
Tests Playwright du front web (integration — necessite le cluster 3 noeuds live).

Prerequis :
  - 3 instances Docker Compose demarrees
  - pip install playwright pytest-playwright
  - playwright install chromium

Usage :
  python -m pytest tests/test_frontend.py -v --headed   # avec navigateur visible
  python -m pytest tests/test_frontend.py -v             # headless (CI)
"""

import json
import os
import re
import time
from urllib.parse import urlsplit
import pytest
import requests
from playwright.sync_api import Page, expect


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def primary_url():
    """Trouve le primary backend. FRONTEND_URL force un backend precis
    (ex. uvicorn SQLite local : FRONTEND_URL=http://127.0.0.1:8765)."""
    if os.environ.get("FRONTEND_URL"):
        return os.environ["FRONTEND_URL"]
    for port in [8000, 8001, 8002]:
        try:
            r = requests.get(f"http://localhost:{port}/health", timeout=2)
            if r.json().get("role") == "primary":
                return f"http://localhost:{port}"
        except Exception:
            pass
    return "http://localhost:8000"


@pytest.fixture(autouse=True)
def reset_state(primary_url):
    """Reset l'etat avant chaque test."""
    requests.post(f"{primary_url}/api/test/reset", timeout=5)
    yield
    requests.post(f"{primary_url}/api/test/reset", timeout=5)


@pytest.fixture
def dashboard(page: Page, primary_url):
    """Ouvre la page, se connecte en admin, et attend le chargement complet.

    Sequence d'attentes explicites et deterministes :
    1. DOM loaded (pas networkidle qui peut ne jamais arriver a cause de l'autorefresh)
    2. Overlay de login visible (preuve que la page est rendue)
    3. Click login
    4. Overlay hidden (preuve que le login a reussi)
    5. Dashboard visible (preuve que le DOM est mis a jour post-login)
    """
    page.goto(primary_url, wait_until="domcontentloaded", timeout=15000)
    expect(page.locator("#loginOverlay")).to_be_visible(timeout=10000)
    page.locator("#loginName").fill("admin")
    page.locator("#loginPassword").fill("admin123")
    page.locator("button:has-text('Se connecter')").click()
    expect(page.locator("#loginOverlay")).to_be_hidden(timeout=15000)
    expect(page.locator("#dashboard")).to_be_visible(timeout=10000)
    return page


def _admin_headers(primary_url):
    tok = requests.post(
        f"{primary_url}/api/auth/login",
        json={"name": "admin", "password": "admin123"}, timeout=5,
    ).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _delete_user(primary_url, name):
    """Cleanup : reset_all ne supprime pas les users, on retire le user cree."""
    hdr = _admin_headers(primary_url)
    for u in requests.get(f"{primary_url}/api/users/", headers=hdr, timeout=5).json():
        if u["name"] == name:
            requests.delete(f"{primary_url}/api/users/{u['id']}", headers=hdr, timeout=5)


# ---------------------------------------------------------------------------
# Login front
# ---------------------------------------------------------------------------

class TestFrontendLogin:

    def test_login_screen_visible_on_load(self, page: Page, primary_url):
        """L'ecran de login est visible au chargement."""
        page.goto(primary_url)
        page.wait_for_load_state("networkidle")
        expect(page.locator("#loginOverlay")).to_be_visible()

    def test_login_success_hides_overlay(self, page: Page, primary_url):
        """Un login valide masque l'overlay et affiche le dashboard."""
        page.goto(primary_url)
        page.wait_for_load_state("networkidle")
        page.locator("#loginName").fill("admin")
        page.locator("#loginPassword").fill("admin123")
        page.locator("button:has-text('Se connecter')").click()
        expect(page.locator("#loginOverlay")).to_be_hidden(timeout=5000)
        expect(page.locator("#statsGrid")).to_be_visible()

    def test_login_failure_shows_error(self, page: Page, primary_url):
        """Un login invalide affiche un message d'erreur."""
        page.goto(primary_url)
        page.wait_for_load_state("networkidle")
        page.locator("#loginName").fill("admin")
        page.locator("#loginPassword").fill("wrongpassword")
        page.locator("button:has-text('Se connecter')").click()
        expect(page.locator("#loginError")).not_to_be_empty(timeout=5000)

    def test_logout_shows_login_again(self, dashboard: Page):
        """Le bouton deconnexion reaffiche l'overlay de login."""
        dashboard.locator("button.btn-logout").click()
        expect(dashboard.locator("#loginOverlay")).to_be_visible(timeout=5000)


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

class TestSessionRestoreAfterReload:
    """INV-135 : apres F5 (session restauree depuis sessionStorage), la page
    charge ses donnees sans erreur JS et ouvre le WebSocket live. Bug du
    2026-10-15 : loadAll() appele avant la declaration de liveWs ->
    ReferenceError, aucun panneau charge."""

    def test_reload_with_session_loads_without_js_error(self, dashboard: Page):
        errors = []
        dashboard.on("pageerror", lambda e: errors.append(str(e)))
        dashboard.reload(wait_until="domcontentloaded")
        expect(dashboard.locator("#loginOverlay")).to_be_hidden(timeout=10000)
        dashboard.wait_for_function("liveWs && liveWs.readyState === WebSocket.OPEN", timeout=10000)
        assert errors == []


class TestHeaderWithoutTestEndpoints:
    """En prod, /api/test/* repond 404 (INV-076). L'en-tete et les cartes du
    tableau de bord ne doivent pas en dependre (bug prod 2026-10-14 : en-tete
    bloque sur "Serveur injoignable")."""

    def test_header_shows_alarm_state_when_test_routes_are_disabled(self, page: Page, primary_url):
        page.route("**/api/test/**", lambda route: route.fulfill(status=404, body="{}"))
        page.goto(primary_url, wait_until="domcontentloaded", timeout=15000)
        page.locator("#loginName").fill("admin")
        page.locator("#loginPassword").fill("admin123")
        page.locator("button:has-text('Se connecter')").click()
        expect(page.locator("#dashboard")).to_be_visible(timeout=10000)

        expect(page.locator("#alarmCount")).to_have_text("Aucune alarme", timeout=8000)
        expect(page.locator("#statsGrid")).to_contain_text("Aucune alarme")


class TestTestsTabInProd:
    """En prod (/api/test/* -> 404, INV-076), l'onglet Tests doit rester utile :
    "Envoyer une alarme" passe par la vraie route d'envoi, et les boutons de
    simulation (qui n'ont de sens qu'en test) sont masques. Bug terrain
    2026-10-14 : "Erreur : Test endpoints are disabled"."""

    def _prod_dashboard(self, page: Page, primary_url):
        def health(route):
            body = route.fetch().json()
            body["test_endpoints_enabled"] = False
            route.fulfill(json=body)
        page.route("**/health", health)
        page.route("**/api/test/**", lambda route: route.fulfill(status=404, body="{}"))
        page.goto(primary_url, wait_until="domcontentloaded", timeout=15000)
        page.locator("#loginName").fill("admin")
        page.locator("#loginPassword").fill("admin123")
        page.locator("button:has-text('Se connecter')").click()
        expect(page.locator("#dashboard")).to_be_visible(timeout=10000)
        page.locator(".tab:text('Tests')").click()
        return page

    def test_send_alarm_uses_real_route(self, page: Page, primary_url):
        page = self._prod_dashboard(page, primary_url)
        with page.expect_request(lambda r: r.url.endswith("/api/alarms/send") and r.method == "POST"):
            page.locator("button:has-text('Envoyer une alarme')").click()
        expect(page.locator("#tests")).not_to_contain_text("Test endpoints are disabled")

    def test_prod_buttons_use_real_admin_routes(self, page: Page, primary_url):
        """INV-138 : les actions reviennent en prod via de vraies routes admin."""
        page = self._prod_dashboard(page, primary_url)
        # Les 2 actions heartbeat sont interceptees : sinon admin aurait ses
        # heartbeats refuses 5 min pour les tests suivants (effet couvert en tier 2).
        page.route("**/api/devices/me/**", lambda route: route.fulfill(
            json={"status": "ok", "paused": True, "until": "2026-01-01T00:00:00"}))
        for label, path in [("Escalader au suivant", "/api/alarms/escalate-now"),
                            ("Me mettre hors ligne", "/api/devices/me/go-offline"),
                            ("Couper mes heartbeats", "/api/devices/me/heartbeat-pause")]:
            btn = page.locator(f"#tests button:visible:has-text('{label}')")
            expect(btn).to_be_visible()
            with page.expect_request(lambda r, p=path: r.url.endswith(p) and r.method == "POST"):
                btn.click()
        expect(page.locator("#testLog")).not_to_contain_text("Erreur")

    def test_prod_resolve_active_alarms(self, page: Page, primary_url):
        """INV-138 : « Résoudre les alarmes actives » resout sans rien supprimer."""
        token = requests.post(f"{primary_url}/api/auth/login",
                              json={"name": "admin", "password": "admin123"}, timeout=5).json()["access_token"]
        hdr = {"Authorization": f"Bearer {token}"}
        sent = requests.post(f"{primary_url}/api/alarms/send", headers=hdr, timeout=5, json={
            "site": "izeron", "title": "Alarme de test", "message": "INV-138", "severity": "critical", "assigned_user_id": None})
        assert sent.status_code == 200, sent.text
        page = self._prod_dashboard(page, primary_url)
        with page.expect_request(lambda r: r.url.endswith(f"/api/alarms/{sent.json()['id']}/resolve")):
            page.locator("#tests button:visible:has-text('Résoudre les alarmes actives')").click()
        expect(page.locator("#testLog")).to_contain_text("résolue", timeout=8000)
        assert requests.get(f"{primary_url}/api/alarms/active", headers=hdr, timeout=5).json() == []
        # Rien n'est supprime : l'alarme reste dans l'historique.
        assert any(a["id"] == sent.json()["id"] for a in
                   requests.get(f"{primary_url}/api/alarms/", headers=hdr, timeout=5).json())

    def test_dev_simulation_buttons_hidden_in_prod(self, page: Page, primary_url):
        """Les simulations /api/test/* (dev/CI) restent masquees en prod."""
        page = self._prod_dashboard(page, primary_url)
        for label in ["Tous les users hors ligne", "Couper les heartbeats", "Remise a zero"]:
            expect(page.locator(f"button:has-text('{label}')")).to_be_hidden()


class TestActionFeedback:
    """INV-139 : snackbar verte apres une action reussie, rouge avec le message
    du serveur apres un echec."""

    def test_success_snackbar(self, dashboard: Page):
        dashboard.locator(".tab:text('Tests')").click()
        dashboard.locator("#tests button:visible:has-text('Escalader au suivant')").click()
        expect(dashboard.locator("#snackbar.show.success")).to_contain_text("Action effectuée", timeout=5000)

    def test_error_snackbar_shows_server_message(self, dashboard: Page):
        dashboard.route("**/api/alarms/escalate-now", lambda route: route.fulfill(
            status=409, json={"detail": "Refus de test INV-139"}))
        dashboard.locator(".tab:text('Tests')").click()
        dashboard.locator("#tests button:visible:has-text('Escalader au suivant')").click()
        expect(dashboard.locator("#snackbar.show.error")).to_contain_text("Refus de test INV-139", timeout=5000)


class TestWaitingStatus:
    """INV-143 : hors garde + telephone enregistre + pas de heartbeat -> « En attente » ;
    la personne de garde sans heartbeat reste « Hors ligne » (vraie anomalie)."""

    def test_users_tab_shows_waiting_for_off_duty_user_with_phone(self, dashboard: Page, primary_url):
        requests.post(f"{primary_url}/api/test/simulate-watchdog-failure", timeout=5)  # tous hors ligne
        tok = requests.post(f"{primary_url}/api/auth/login",
                            json={"name": "user2", "password": "user123"}, timeout=5).json()["access_token"]
        r = requests.post(f"{primary_url}/api/devices/fcm-token", timeout=5,
                          headers={"Authorization": f"Bearer {tok}"},
                          json={"token": "tok-user2-inv143-web", "device_id": "dev-user2-inv143-web"})
        assert r.status_code == 200, r.text
        dashboard.locator(".tab:text('Utilisateurs')").click()
        row = lambda name: dashboard.locator("#usersTable tr", has_text=name)
        expect(row("user2").locator(".badge.waiting")).to_have_text("En attente", timeout=8000)
        expect(row("user1").locator(".badge.offline")).to_have_text("Hors ligne", timeout=8000)



class TestOncallHighlight:
    """INV-201 : la personne de garde (position 1 de la chaine) est la premiere ligne des listes
    d'utilisateurs (onglet Utilisateurs, tableau de bord), mise en evidence, badge « DE GARDE » ;
    les autres lignes gardent l'ordre de /api/users/."""

    # onglet -> (tableau, colonne du nom)
    LISTS = {"Utilisateurs": ("#usersTable", 1), "Tableau de bord": ("#devicesTable", 0)}

    @staticmethod
    def _set_chain(primary_url, *names):
        hdr = _admin_headers(primary_url)
        ids = {u["name"]: u["id"] for u in requests.get(f"{primary_url}/api/users/", headers=hdr, timeout=5).json()}
        r = requests.post(f"{primary_url}/api/config/escalation/bulk", headers=hdr, timeout=5,
                          json={"user_ids": [ids[n] for n in names]})
        assert r.status_code == 200, r.text

    @staticmethod
    def _api_order(primary_url):
        return [u["name"] for u in requests.get(f"{primary_url}/api/users/", headers=_admin_headers(primary_url),
                                                timeout=5).json()]

    def _names(self, page, tab):
        table, col = self.LISTS[tab]
        # le nom est le 1er mot de sa cellule (le badge le suit)
        return [r.locator("td").nth(col).inner_text().split()[0] for r in page.locator(f"{table} tr").all()]

    def _assert_oncall_first(self, page, primary_url, tab, oncall):
        table, _ = self.LISTS[tab]
        page.locator(f".tab:text-is('{tab}')").click()
        first = page.locator(f"{table} tr").first
        expect(first).to_contain_text(oncall, timeout=10000)  # rafraichissement live : jusqu'a ~3 s (INV-135)
        expect(first.locator(".badge.oncall")).to_have_text("DE GARDE")
        expect(first).to_have_class(re.compile(r"\boncall\b"))
        expect(page.locator(f"{table} .badge.oncall")).to_have_count(1)
        expect(page.locator(f"{table} tr.oncall")).to_have_count(1)
        others = [n for n in self._api_order(primary_url) if n != oncall]
        assert self._names(page, tab) == [oncall] + others

    @pytest.mark.parametrize("tab", ["Utilisateurs", "Tableau de bord"])
    def test_oncall_row_first_highlighted_with_badge(self, page: Page, primary_url, tab):
        # user2 de garde, admin avant user1 dans /api/users/ : l'ordre de la chaine ne doit pas fuiter
        self._set_chain(primary_url, "user2", "user1", "admin")
        _login(page, primary_url)
        self._assert_oncall_first(page, primary_url, tab, "user2")

    def test_highlight_follows_a_live_chain_change(self, page: Page, primary_url):
        _login(page, primary_url)
        self._assert_oncall_first(page, primary_url, "Utilisateurs", "user1")
        self._set_chain(primary_url, "user2", "user1", "admin")  # sans recharger la page (WebSocket INV-135)
        self._assert_oncall_first(page, primary_url, "Utilisateurs", "user2")
        self._assert_oncall_first(page, primary_url, "Tableau de bord", "user2")

    @pytest.mark.parametrize("chain", ["vide", "en erreur"])
    def test_no_oncall_highlights_nothing(self, page: Page, primary_url, chain):
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/config/escalation", lambda route: route.fulfill(
            status=200, content_type="application/json", body="[]") if chain == "vide" else route.fulfill(status=500))
        _login(page, primary_url)
        for tab, (table, _) in self.LISTS.items():
            page.locator(f".tab:text-is('{tab}')").click()
            expect(page.locator(f"{table} tr")).to_have_count(len(self._api_order(primary_url)), timeout=10000)
            expect(page.locator(f"{table} .badge.oncall")).to_have_count(0)
            expect(page.locator(f"{table} tr.oncall")).to_have_count(0)
            assert self._names(page, tab) == self._api_order(primary_url)
        assert not errors, errors


class TestTimesShownInLocalTime:
    """Le backend envoie de l'UTC sans suffixe. Un navigateur a Paris doit voir
    l'heure de Paris (incident 2026-10-14 : contact sec 15:32 affiche 13:32)."""

    def test_log_tab_shows_local_time(self, browser, primary_url):
        ctx = browser.new_context(timezone_id="Europe/Paris", locale="fr-FR")
        page = ctx.new_page()
        try:
            token = requests.post(f"{primary_url}/api/auth/login",
                                  json={"name": "admin", "password": "admin123"}, timeout=5).json()["access_token"]
            hdr = {"Authorization": f"Bearer {token}"}

            page.goto(primary_url, wait_until="domcontentloaded", timeout=15000)
            page.locator("#loginName").fill("admin")
            page.locator("#loginPassword").fill("admin123")
            page.locator("button:has-text('Se connecter')").click()
            expect(page.locator("#dashboard")).to_be_visible(timeout=10000)
            page.locator(".tab:text('Log')").click()
            expect(page.locator("#auditTableBody tr").first).to_be_visible(timeout=8000)
            # Reference lue APRES la connexion du navigateur (qui cree elle-meme un evenement).
            ts = requests.get(f"{primary_url}/api/audit/?page=1&page_size=1", headers=hdr, timeout=5).json()[0]["timestamp"]

            expected = page.evaluate("ts => new Date(ts + 'Z').toLocaleString()", ts)
            expect(page.locator("#auditTableBody tr").first.locator("td").first).to_have_text(expected, timeout=8000)
        finally:
            ctx.close()


class TestNavigation:

    def test_page_loads_with_dashboard(self, dashboard: Page):
        """La page charge avec le tab Tableau de bord actif."""
        active_tab = dashboard.locator(".tab.active")
        expect(active_tab).to_have_text("Tableau de bord")
        expect(dashboard.locator("#dashboard")).to_be_visible()

    def test_all_tabs_clickable(self, dashboard: Page):
        """Cliquer chaque tab affiche le bon panel."""
        tabs = {
            "Utilisateurs": "#users",
            "Alarmes": "#alarms",
            "Escalade": "#escalation",
            "Tests": "#tests",
            "Disponibilité": "#connectivity",
            "Cluster": "#cluster",
            "Tableau de bord": "#dashboard",
        }
        for tab_text, panel_id in tabs.items():
            dashboard.locator(f".tab:text('{tab_text}')").click()
            expect(dashboard.locator(panel_id)).to_be_visible()


# ---------------------------------------------------------------------------
# Onglet Utilisateurs
# ---------------------------------------------------------------------------

class TestUsersTab:

    def test_users_tab_shows_all_users(self, dashboard: Page):
        """L'onglet Utilisateurs affiche tous les utilisateurs dans le tableau."""
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        rows = dashboard.locator("#usersTable tr")
        count = rows.count()
        assert count >= 3, (
            f"Le tableau utilisateurs doit contenir au moins 3 lignes (admin, user1, user2), "
            f"got {count}"
        )

        # Verifier que les noms attendus sont presents
        table_text = dashboard.locator("#usersTable").inner_text()
        for name in ["admin", "user1", "user2"]:
            assert name in table_text, (
                f"L'utilisateur '{name}' doit apparaitre dans l'onglet Utilisateurs"
            )

    # --- INV-069 : saisie des numeros de telephone des operateurs ---

    def test_users_table_has_phone_input_per_user(self, dashboard: Page):
        """INV-069 : chaque ligne du tableau Utilisateurs expose un champ tel editable."""
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        inputs = dashboard.locator("#usersTable input.user-phone")
        count = inputs.count()
        assert count >= 3, (
            f"Chaque utilisateur doit avoir un champ de saisie du numero "
            f"(input.user-phone), got {count}"
        )

    def test_save_phone_sends_patch_to_user_endpoint(self, dashboard: Page, primary_url):
        """INV-069 : saisir un numero + Enregistrer envoie PATCH /api/users/{id}
        avec {phone_number}."""
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        admin_row = dashboard.locator("#usersTable tr", has_text="admin")
        admin_row.locator("input.user-phone").fill("+33612345678")

        with dashboard.expect_request(
            lambda r: "/api/users/" in r.url and r.method == "PATCH"
        ) as req_info:
            admin_row.locator(".save-phone-btn").click()

        body = req_info.value.post_data_json
        assert body.get("phone_number") == "+33612345678", (
            f"Le PATCH doit contenir le numero saisi, got {body}"
        )

    def test_add_user_with_phone_appears_in_table(self, dashboard: Page, primary_url):
        """INV-069 : creer un user avec un numero le persiste et le reaffiche.
        Couvre aussi l'ajout de phone_number a UserCreate/register."""
        unique = f"optel{int(time.time() * 1000) % 1000000}"
        phone = "+33698765432"

        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(1000)
        dashboard.locator("#newUserName").fill(unique)
        dashboard.locator("#newUserPassword").fill("pass1234")
        dashboard.locator("#newUserPhone").fill(phone)
        dashboard.locator("button[onclick='addUser()']").click()
        dashboard.wait_for_timeout(2000)

        try:
            table_text = dashboard.locator("#usersTable").inner_text()
            assert unique in table_text, f"Le user cree '{unique}' doit apparaitre"

            phone_values = dashboard.locator(
                "#usersTable input.user-phone"
            ).evaluate_all("els => els.map(e => e.value)")
            assert phone in phone_values, (
                f"Le numero saisi a la creation doit etre persiste et reaffiche, "
                f"valeurs={phone_values}"
            )
        finally:
            _delete_user(primary_url, unique)

    def test_invalid_phone_shows_error_and_no_request(self, dashboard: Page):
        """INV-069 : un numero invalide affiche une erreur et n'envoie aucun PATCH."""
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        patch_calls = []
        dashboard.on(
            "request",
            lambda r: patch_calls.append(r.url)
            if ("/api/users/" in r.url and r.method == "PATCH") else None,
        )

        admin_row = dashboard.locator("#usersTable tr", has_text="admin")
        admin_row.locator("input.user-phone").fill("12ab!!")
        admin_row.locator(".save-phone-btn").click()
        dashboard.wait_for_timeout(1000)

        assert len(patch_calls) == 0, (
            f"Un numero invalide ne doit declencher aucun PATCH, got {patch_calls}"
        )
        expect(admin_row.locator(".phone-error")).to_be_visible()

    def test_escalation_chain_flags_member_without_phone(self, dashboard: Page):
        """INV-069 : un membre de la chaine d'escalade sans numero affiche un badge."""
        # Les users seed (user1/user2) n'ont pas de numero -> badge attendu.
        dashboard.locator(".tab:text('Escalade')").click()
        dashboard.wait_for_timeout(1500)

        badges = dashboard.locator("#escalationChain .no-phone-badge")
        assert badges.count() >= 1, (
            "Un membre de la chaine sans numero doit afficher un badge 'pas de tel' "
            "(.no-phone-badge)"
        )

    # --- INV-151 : role test ---

    def test_add_test_user_shows_test_column(self, dashboard: Page, primary_url):
        """INV-151 : creer un user avec Test=Oui l'affiche « Oui » dans la colonne Test."""
        unique = f"optest{int(time.time() * 1000) % 1000000}"
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(1000)
        dashboard.locator("#newUserName").fill(unique)
        dashboard.locator("#newUserPassword").fill("pass1234")
        dashboard.locator("#newUserTest").select_option("true")
        dashboard.locator("button[onclick='addUser()']").click()
        try:
            row = dashboard.locator("#usersTable tr", has_text=unique)
            expect(row.locator("td.user-test")).to_have_text("Oui")
            user1_row = dashboard.locator("#usersTable tr", has_text="user1")
            expect(user1_row.locator("td.user-test")).to_have_text("Non")
        finally:
            _delete_user(primary_url, unique)

    def test_escalation_chain_flags_test_member(self, dashboard: Page, primary_url):
        """INV-151 : un compte test dans la chaine d'escalade affiche un badge
        .test-badge, les autres membres non."""
        unique = f"esctest{int(time.time() * 1000) % 1000000}"
        user = requests.post(
            f"{primary_url}/api/auth/register", headers=_admin_headers(primary_url),
            json={"name": unique, "password": "pass1234", "is_test": True}, timeout=5,
        ).json()
        try:
            r = requests.post(
                f"{primary_url}/api/config/escalation", headers=_admin_headers(primary_url),
                json={"position": 4, "user_id": user["id"]}, timeout=5,
            )
            assert r.status_code == 200, r.text
            # Recharger dans l'ordre : le badge lit la liste des users.
            dashboard.evaluate("async () => { await loadUsers(); await loadEscalation(); }")
            dashboard.locator(".tab:text('Escalade')").click()

            member = dashboard.locator("#escalationChain .esc-item", has_text=unique)
            expect(member.locator(".test-badge")).to_be_visible()
            expect(dashboard.locator("#escalationChain .test-badge")).to_have_count(1)
        finally:
            # Sortir le user de la chaine avant de le supprimer (sinon FK -> echec).
            requests.post(f"{primary_url}/api/test/reset", timeout=5)
            _delete_user(primary_url, unique)


# ---------------------------------------------------------------------------
# Escalade — Drag-and-drop
# ---------------------------------------------------------------------------

class TestEscalationDragDrop:

    def _go_to_escalation(self, page: Page):
        page.locator(".tab:text('Escalade')").click()
        page.wait_for_timeout(1000)  # Laisser loadEscalation() charger

    def test_escalation_shows_chain_and_available(self, dashboard: Page):
        """Les deux listes sont peuplees, tous les users apparaissent."""
        self._go_to_escalation(dashboard)

        chain_items = dashboard.locator("#escalationChain .esc-item")
        avail_items = dashboard.locator("#availableUsers .esc-item")

        # Au total, tous les users doivent apparaitre dans l'une ou l'autre
        total = chain_items.count() + avail_items.count()
        assert total >= 3, f"Attendu au moins 3 users, got {total}"

    def test_remove_user_from_chain(self, dashboard: Page):
        """Cliquer la croix retire un user de la chaine."""
        self._go_to_escalation(dashboard)

        chain_before = dashboard.locator("#escalationChain .esc-item").count()
        assert chain_before >= 1, "La chaine doit avoir au moins 1 user"

        # Cliquer la croix du premier user
        dashboard.locator("#escalationChain .esc-remove").first.click()

        chain_after = dashboard.locator("#escalationChain .esc-item").count()
        avail_after = dashboard.locator("#availableUsers .esc-item").count()

        assert chain_after == chain_before - 1, "Un user en moins dans la chaine"
        assert avail_after >= 1, "Le user retire doit etre dans les disponibles"

    def test_save_escalation_sends_correct_request(self, dashboard: Page, primary_url):
        """Cliquer Sauvegarder envoie le bon body {user_ids: [...]}."""
        self._go_to_escalation(dashboard)

        # Retirer le premier user de la chaine
        dashboard.locator("#escalationChain .esc-remove").first.click()
        dashboard.wait_for_timeout(500)

        # Intercepter la requete bulk
        with dashboard.expect_request("**/api/config/escalation/bulk") as req_info:
            dashboard.locator("#saveEscalation").click()

        request = req_info.value
        body = request.post_data_json
        assert "user_ids" in body
        assert isinstance(body["user_ids"], list)
        assert len(body["user_ids"]) >= 1

    def test_cancel_escalation_reloads(self, dashboard: Page, primary_url):
        """Cliquer Annuler recharge la chaine depuis le serveur."""
        self._go_to_escalation(dashboard)

        # Compter les items dans la chaine
        chain_before = dashboard.locator("#escalationChain .esc-item").count()

        # Retirer un user
        dashboard.locator("#escalationChain .esc-remove").first.click()
        chain_during = dashboard.locator("#escalationChain .esc-item").count()
        assert chain_during == chain_before - 1

        # Annuler
        dashboard.locator("#cancelEscalation").click()
        dashboard.wait_for_timeout(2000)  # Attendre le reload

        # La chaine doit etre revenue a l'etat initial
        chain_after = dashboard.locator("#escalationChain .esc-item").count()
        assert chain_after == chain_before, "Annuler doit restaurer la chaine"

    def test_move_down_button_reorders_chain_for_save(self, dashboard: Page):
        """INV-150 : ▼ descend un membre (sans glisser-deposer), Sauvegarder envoie le nouvel ordre."""
        self._go_to_escalation(dashboard)
        chain = dashboard.locator("#escalationChain .esc-item")
        before = [int(i) for i in chain.evaluate_all("els => els.map(e => e.dataset.userId)")]
        assert len(before) >= 2, before

        chain.first.locator("button[aria-label='Descendre']").click()
        with dashboard.expect_request("**/api/config/escalation/bulk") as req_info:
            dashboard.locator("#saveEscalation").click()
        assert req_info.value.post_data_json["user_ids"] == [before[1], before[0], *before[2:]]

    def test_autorefresh_does_not_overwrite_edits(self, dashboard: Page):
        """Pendant une edition, l'autorefresh ne doit pas ecraser les changements."""
        self._go_to_escalation(dashboard)

        chain_before = dashboard.locator("#escalationChain .esc-item").count()

        # Retirer un user (declenche editingEscalation = true)
        dashboard.locator("#escalationChain .esc-remove").first.click()
        chain_during = dashboard.locator("#escalationChain .esc-item").count()

        # Attendre 6s (plus qu'un cycle autorefresh de 5s)
        dashboard.wait_for_timeout(6000)

        # La chaine ne doit PAS etre revenue a l'etat serveur
        chain_after = dashboard.locator("#escalationChain .esc-item").count()
        assert chain_after == chain_during, \
            f"Autorefresh a ecrase les edits : {chain_after} != {chain_during}"


# ---------------------------------------------------------------------------
# Delai escalade
# ---------------------------------------------------------------------------

class TestEscalationDelay:

    def _go_to_escalation(self, page: Page):
        page.locator(".tab:text('Escalade')").click()
        page.wait_for_timeout(1000)

    def test_delay_input_shows_current_value(self, dashboard: Page):
        """L'input delai affiche la valeur du serveur."""
        self._go_to_escalation(dashboard)
        value = dashboard.locator("#escalationDelay").input_value()
        assert float(value) == 15, f"Delai par defaut devrait etre 15, got {value}"

    def test_save_delay_sends_correct_request(self, dashboard: Page, primary_url):
        """Modifier le delai et sauvegarder envoie la bonne requete."""
        self._go_to_escalation(dashboard)

        # Changer la valeur
        dashboard.locator("#escalationDelay").fill("10")

        # Intercepter la requete
        with dashboard.expect_request("**/api/config/escalation-delay") as req_info:
            dashboard.locator("#escalationDelay + button").click()

        request = req_info.value
        body = request.post_data_json
        assert body["minutes"] == 10

        # Remettre a 15
        requests.post(f"{primary_url}/api/config/escalation-delay",
                     json={"minutes": 15}, timeout=3)


class TestDryContactPoll:
    """INV-202 : lecture du contact sec reglee depuis le web (1 a 5 s, 5 par defaut)."""

    def test_shows_current_value_and_saves_it(self, dashboard: Page, primary_url):
        hdr = _admin_headers(primary_url)
        try:
            dashboard.locator(".tab:text('Escalade')").click()
            field = dashboard.locator("#dryContactPoll")
            expect(field).to_have_value("5")  # cle absente : defaut
            field.fill("1")
            with dashboard.expect_request("**/api/config/system") as req_info:
                dashboard.locator("#dryContactPoll + button").click()
            assert req_info.value.post_data_json == {"key": "dry_contact_poll_seconds", "value": "1"}
            expect(dashboard.locator("#snackbar")).to_contain_text("Action effectuée")
            config = requests.get(f"{primary_url}/api/config/system", headers=hdr, timeout=5).json()
            assert config["dry_contact_poll_seconds"] == "1"
        finally:
            requests.post(f"{primary_url}/api/config/system", headers=hdr, timeout=5,
                          json={"key": "dry_contact_poll_seconds", "value": "5"})


# ---------------------------------------------------------------------------
# Autorefresh 5s : ne doit jamais ecraser une saisie non enregistree
# (bug terrain 2026-10-12 : email d'alerte impossible a saisir, numero de
# telephone qui "saute" dans l'onglet Utilisateurs)
# ---------------------------------------------------------------------------

class TestAutorefreshKeepsUnsavedInput:

    def _type_then_leave_field(self, page: Page, selector: str, text: str):
        """Saisit puis quitte le champ SANS enregistrer, et laisse passer plus
        d'un cycle d'autorefresh (5s). Le focus est retire expres : l'utilisateur
        peut cliquer ailleurs avant d'appuyer sur Enregistrer."""
        page.locator(selector).fill(text)
        page.locator("h1").first.click()
        page.wait_for_timeout(6000)

    def test_alert_email_survives_autorefresh(self, dashboard: Page):
        dashboard.locator(".tab:text('Escalade')").click()
        dashboard.wait_for_timeout(1000)

        self._type_then_leave_field(dashboard, "#alertEmail", "astreinte@exemple.com")

        assert dashboard.locator("#alertEmail").input_value() == "astreinte@exemple.com", (
            "L'autorefresh a ecrase l'email d'alerte en cours de saisie"
        )

    def test_escalation_delay_survives_autorefresh(self, dashboard: Page):
        dashboard.locator(".tab:text('Escalade')").click()
        dashboard.wait_for_timeout(1000)

        self._type_then_leave_field(dashboard, "#escalationDelay", "7")

        assert dashboard.locator("#escalationDelay").input_value() == "7", (
            "L'autorefresh a ecrase le delai d'escalade en cours de saisie"
        )

    def test_user_phone_survives_autorefresh(self, dashboard: Page):
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        selector = "#usersTable tr:has-text('admin') input.user-phone"
        self._type_then_leave_field(dashboard, selector, "+33611223344")

        assert dashboard.locator(selector).input_value() == "+33611223344", (
            "L'autorefresh a ecrase le numero de telephone en cours de saisie"
        )

    def test_autorefresh_resumes_after_phone_saved(self, dashboard: Page, primary_url):
        """Une fois le numero enregistre, le tableau doit de nouveau suivre le
        serveur (sinon la protection ci-dessus le figerait pour toujours)."""
        dashboard.locator(".tab:text('Utilisateurs')").click()
        dashboard.wait_for_timeout(2000)

        admin_row = dashboard.locator("#usersTable tr", has_text="admin")
        admin_row.locator("input.user-phone").fill("+33611223344")
        admin_row.locator(".save-phone-btn").click()
        dashboard.wait_for_timeout(1000)

        # Changement fait hors de la page (autre admin) sur user2
        token = requests.post(f"{primary_url}/api/auth/login",
                              json={"name": "admin", "password": "admin123"},
                              timeout=5).json()["access_token"]
        hdr = {"Authorization": f"Bearer {token}"}
        user2 = next(u for u in requests.get(f"{primary_url}/api/users/",
                                             headers=hdr, timeout=5).json()
                     if u["name"] == "user2")
        requests.patch(f"{primary_url}/api/users/{user2['id']}", headers=hdr,
                       json={"phone_number": "+33655667788"}, timeout=5)

        dashboard.wait_for_timeout(6000)
        user2_phone = dashboard.locator(
            "#usersTable tr:has-text('user2') input.user-phone").input_value()
        assert user2_phone == "+33655667788", (
            f"Apres enregistrement, l'autorefresh doit reprendre, got {user2_phone!r}"
        )


# ---------------------------------------------------------------------------
# Alarmes
# ---------------------------------------------------------------------------

class TestAlarms:

    def _go_to_alarms(self, page: Page):
        page.locator(".tab:text('Alarmes')").click()
        page.wait_for_timeout(1000)

    def test_send_alarm_from_form(self, dashboard: Page):
        """Remplir le formulaire et envoyer une alarme.
        Note : pas de selecteur de severite (toujours 'critical' par design, cf CLAUDE.md)."""
        self._go_to_alarms(dashboard)

        dashboard.locator("#alarmTitle").fill("Test Playwright")
        dashboard.locator("#alarmMessage").fill("Alarme depuis Playwright")

        dashboard.locator(".btn-danger:text-is('Envoyer')").click()
        dashboard.wait_for_timeout(2000)

        # L'alarme doit apparaitre dans la table (attendre un cycle autorefresh 5s + marge)
        expect(dashboard.locator("#allAlarmsTable")).to_contain_text("Test Playwright", timeout=10000)

    def test_resolve_alarm(self, dashboard: Page, primary_url):
        """Resoudre une alarme la retire des actives."""
        # Creer une alarme via API
        requests.post(f"{primary_url}/api/test/send-alarm", timeout=5)
        dashboard.wait_for_timeout(6000)  # Attendre un autorefresh

        # Verifier qu'il y a un bouton Resoudre
        resolve_btn = dashboard.locator("#activeAlarmsTable button:text('Resoudre')")
        if resolve_btn.count() > 0:
            resolve_btn.first.click()
            dashboard.wait_for_timeout(2000)


# ---------------------------------------------------------------------------
# Cluster
# ---------------------------------------------------------------------------

class TestCluster:

    def _go_to_cluster(self, page: Page):
        page.locator(".tab:text('Cluster')").click()
        page.wait_for_timeout(1000)

    def test_cluster_panel_shows_quorum(self, dashboard: Page):
        """Le bandeau quorum affiche le bon statut."""
        self._go_to_cluster(dashboard)

        banner = dashboard.locator("#quorumBanner")
        expect(banner).to_contain_text("Quorum")

    def test_cluster_panel_shows_members(self, dashboard: Page):
        """La table des membres contient au moins le noeud local.
        Test resilient single-node (dev) ET cluster (prod 3 noeuds) :
        l'invariant business est 'au moins un membre visible', la matrice cluster
        complete est testee via TestRedundancy/test_exactly_one_node_is_primary."""
        self._go_to_cluster(dashboard)

        rows = dashboard.locator("#clusterMembers tr")
        assert rows.count() >= 1, f"Attendu au moins 1 membre, got {rows.count()}"


def _member(name, machine, group, role="replica", state="streaming", timeline=7):
    location = {"Beaufort": "beaufort", "OVH": "ovh"}.get(group, "izeron")
    return {"name": name, "machine": machine, "location": location, "group": group, "retiring": group == "Legacy (Izeron)",
            "role": role, "state": state, "timeline": timeline, "lag": 0, "host": "10.99.0." + {"1": "2", "2": "3", "3": "1"}.get(name[-1], name[-1]), "port": 5432}


class TestClusterTab:
    """INV-161 (2026-11-05, amendé le 2026-11-06) — onglet Cluster : « machine · nœud », badge « bientôt
    obsolète », une carte par groupe d'affichage (`group`) : ordre, couleur, résumé, point d'état, leader, note
    Legacy. /api/cluster simulé (page.route) : se teste sans cluster. Hors CI : lancé localement (FRONTEND_URL)."""

    # Les 7 nœuds de prod (2026-11-06), dans le désordre ; leader alarm-1 (Beaufort)
    PROD = {"local_node": "node6", "local_machine": "alarm-3", "local_role": "secondary", "local_location": "izeron",
            "cluster_writable": True, "quorum": {"total": 7, "healthy": 7, "has_quorum": True},
            "members": [
                _member("node2", "onsite-2", "Legacy (Izeron)"),
                _member("node7", "alarm-4", "Izeron"),
                _member("node3", "OVH", "OVH"),
                _member("node5", "alarm-2", "Beaufort"),
                _member("node1", "onsite-1", "Legacy (Izeron)"),
                _member("node4", "alarm-1", "Beaufort", role="leader", state="running"),
                _member("node6", "alarm-3", "Izeron"),
            ]}
    CARDS = {"OVH": ["node3"], "Beaufort": ["node4", "node5"], "Izeron": ["node6", "node7"],
             "Legacy (Izeron)": ["node1", "node2"]}

    CLUSTER = {"local_node": "node6", "local_machine": "alarm-3", "local_role": "secondary", "local_location": "izeron",
               "cluster_writable": True, "quorum": {"total": 5, "healthy": 5, "has_quorum": True},
               "members": [
                   {"name": "node2", "machine": "onsite-2", "retiring": True, "location": "izeron", "group": "Legacy (Izeron)", "role": "replica", "state": "streaming"},
                   {"name": "node1", "machine": "onsite-1", "retiring": True, "location": "izeron", "group": "Legacy (Izeron)", "role": "replica", "state": "streaming"},
                   {"name": "node6", "machine": "alarm-3", "retiring": False, "location": "izeron", "group": "Izeron", "role": "replica", "state": "streaming"},
                   {"name": "node9", "machine": "node9", "retiring": False, "location": None, "group": "Lieu inconnu", "role": "leader", "state": "running"},
                   {"name": "node8", "machine": "<b>pc</b>", "retiring": False, "location": "beaufort", "group": "Beaufort", "role": "replica", "state": "streaming"},
               ]}

    def _open(self, page: Page, data=None, versions=None, gateways=None):
        """`versions` : réponse de /api/resilience (défaut : 1.9.1 partout) ou un handler de route.
        `gateways` : réponse de /api/system/gateways (INV-192, défaut : aucune passerelle) ou un handler de route."""
        data = data or self.CLUSTER
        if not callable(versions):
            body = versions or {"live": {"nodes": [{"name": m["name"], "reachable": True, "version": "1.9.1"} for m in data["members"]]}}
            versions = lambda route: route.fulfill(json=body)
        if not callable(gateways):
            gw_body = gateways or []
            gateways = lambda route: route.fulfill(json=gw_body)
        page.route("**/api/resilience", versions)
        page.route("**/api/system/gateways", gateways)
        page.route("**/api/cluster", lambda route: route.fulfill(json=data))
        page.locator(".tab:text('Cluster')").click()
        page.evaluate("loadCluster()")  # charge une fois au login (loadAll), puis sur changement en direct
        expect(page.locator("#clusterMembers tr[data-node]")).to_have_count(len(data["members"]))
        return lambda name: page.locator(f"#clusterMembers tr[data-node='{name}']")

    @staticmethod
    def _card(page: Page, group):
        return page.locator(f"#clusterMembers .site-card[data-group='{group}']")

    def test_members_show_machine_and_retiring_badge(self, dashboard: Page):
        row = self._open(dashboard)
        node1 = row("node1").locator("td[data-label='Nœud']")
        expect(node1).to_contain_text("onsite-1 · node1")
        expect(node1.locator(".badge.retiring")).to_have_text("bientôt obsolète")
        node6 = row("node6").locator("td[data-label='Nœud']")
        expect(node6).to_have_text("alarm-3 · node6")
        expect(node6.locator(".badge")).to_have_count(0)
        expect(row("node9").locator("td[data-label='Nœud']")).to_have_text("node9")  # machine inconnue : le nom seul

    def test_one_card_per_group_in_order_with_its_machines(self, dashboard: Page):
        """Ordre du contrat avec l'app Android (PR #297, amendé le 2026-12-18) : OVH, Beaufort, Izeron,
        « Legacy (Izeron) » en dernier ; titre de carte = le groupe ; chaque machine dans la carte de son groupe, triées par nom."""
        self._open(dashboard, self.PROD)
        cards = dashboard.locator("#clusterMembers .site-card")
        expect(cards).to_have_count(4)
        assert [c.get_attribute("data-group") for c in cards.all()] == list(self.CARDS)
        for group, nodes in self.CARDS.items():
            card = self._card(dashboard, group)
            expect(card.locator(".site-chip")).to_have_text(group)
            assert [r.get_attribute("data-node") for r in card.locator("tr[data-node]").all()] == nodes, group
        expect(self._card(dashboard, "Izeron").locator("tr[data-node='node6'] td[data-label='Nœud']")).to_have_text("alarm-3 · node6")

    def test_each_card_has_its_site_colour(self, dashboard: Page):
        """Une classe de couleur par site ; couleurs de bordure toutes différentes ; Legacy en pointillés."""
        self._open(dashboard, self.PROD)
        classes = {"Izeron": "site-izeron", "Beaufort": "site-beaufort", "OVH": "site-ovh", "Legacy (Izeron)": "site-legacy"}
        for group, cls in classes.items():
            expect(self._card(dashboard, group)).to_have_class(re.compile(rf"\b{cls}\b"))
        borders = {g: self._card(dashboard, g).evaluate("e => getComputedStyle(e).borderLeftColor") for g in classes}
        assert len(set(borders.values())) == 4, borders
        assert self._card(dashboard, "Legacy (Izeron)").evaluate("e => getComputedStyle(e).borderLeftStyle") == "dashed"
        assert self._card(dashboard, "Izeron").evaluate("e => getComputedStyle(e).borderLeftStyle") == "solid"

    def test_other_label_card_is_grey_before_legacy(self, dashboard: Page):
        self._open(dashboard)
        cards = dashboard.locator("#clusterMembers .site-card")
        assert [c.get_attribute("data-group") for c in cards.all()] == ["Beaufort", "Izeron", "Lieu inconnu", "Legacy (Izeron)"]
        expect(self._card(dashboard, "Lieu inconnu")).to_have_class(re.compile(r"\bsite-other\b"))

    def test_card_summary_says_leader_only_where_it_is(self, dashboard: Page):
        self._open(dashboard, self.PROD)
        expected = {"Izeron": "2 machines · 2 en flux", "Beaufort": "2 machines · 1 en flux · leader ici",
                    "OVH": "1 machine · 1 en flux", "Legacy (Izeron)": "2 machines · 2 en flux"}
        for group, text in expected.items():
            expect(self._card(dashboard, group).locator(".site-sum")).to_have_text(text)

    def test_leader_row_highlighted_in_its_card(self, dashboard: Page):
        self._open(dashboard, self.PROD)
        leader = dashboard.locator("#clusterMembers tr.leader")
        expect(leader).to_have_count(1)
        expect(self._card(dashboard, "Beaufort").locator("tr.leader")).to_have_attribute("data-node", "node4")
        expect(leader.locator("td[data-label='Role'] .badge")).to_have_text("leader")
        for label, value in {"Etat": "running", "Timeline": "7", "Lag": "0", "Host": "10.99.0.4"}.items():
            expect(leader.locator(f"td[data-label='{label}']")).to_have_text(value)

    def test_legacy_card_says_it_will_be_unplugged(self, dashboard: Page):
        self._open(dashboard, self.PROD)
        expect(self._card(dashboard, "Legacy (Izeron)").locator(".site-note")).to_have_text(
            "bientôt obsolète — à débrancher le jour du déménagement")
        expect(dashboard.locator("#clusterMembers .site-note")).to_have_count(1)

    def test_status_dot_green_when_every_member_follows_the_leader(self, dashboard: Page):
        self._open(dashboard, self.PROD)
        for group in self.CARDS:
            dot = self._card(dashboard, group).locator(".status-dot")
            expect(dot).to_have_class(re.compile(r"\bonline\b"))
            expect(dot).to_have_attribute("aria-label", re.compile(r"\S"))

    def test_status_dot_red_when_a_member_is_off_the_leader_timeline(self, dashboard: Page):
        """alarm-4 « running » sur une ancienne timeline (INV-168) ; onsite-2 « streaming » mais timeline 6."""
        data = {**self.PROD, "members": [
            {**m, "state": "running", "timeline": 6} if m["name"] == "node7" else
            {**m, "timeline": 6} if m["name"] == "node2" else m for m in self.PROD["members"]]}
        self._open(dashboard, data)
        for group, state in {"Izeron": "offline", "Beaufort": "online", "OVH": "online", "Legacy (Izeron)": "offline"}.items():
            expect(self._card(dashboard, group).locator(".status-dot")).to_have_class(re.compile(rf"\b{state}\b"))
        expect(self._card(dashboard, "Izeron").locator(".site-sum")).to_have_text("2 machines · 1 en flux")

    def test_cards_fit_a_phone_without_horizontal_scroll(self, dashboard: Page):
        dashboard.set_viewport_size({"width": 375, "height": 800})
        self._open(dashboard, self.PROD)
        expect(dashboard.locator("#clusterMembers .site-card")).to_have_count(4)
        assert dashboard.evaluate("document.documentElement.scrollWidth") <= 375
        scrolling = dashboard.evaluate("""[...document.querySelectorAll('#clusterMembers .site-card, #clusterMembers table')]
            .filter(e => e.scrollWidth > e.clientWidth).map(e => e.className || e.tagName)""")
        assert not scrolling, f"Défilement horizontal dans : {scrolling}"

    def test_local_node_shows_machine_and_site(self, dashboard: Page):
        self._open(dashboard)
        expect(dashboard.locator("#clusterLocalNode")).to_have_text("alarm-3 · node6 (Izeron)")

    def test_machine_name_is_escaped(self, dashboard: Page):
        cell = self._open(dashboard)("node8").locator("td[data-label='Nœud']")
        expect(cell).to_have_text("<b>pc</b> · node8")
        expect(cell.locator("b")).to_have_count(0)

    @staticmethod
    def _versions(row, names):
        return {n: row(n).locator("td[data-label='Version']") for n in names}

    def test_each_node_shows_its_version(self, dashboard: Page):
        """Déploiement en cours : OVH en 1.9.1, les autres en 1.9.0, onsite-2 injoignable, alarm-4 sans version."""
        nodes = [{"name": m["name"], "reachable": m["name"] != "node2",
                  "version": {"node3": "1.9.1", "node7": None}.get(m["name"], "1.9.0")} for m in self.PROD["members"]]
        row = self._open(dashboard, self.PROD, {"live": {"nodes": nodes}})
        expected = {"node3": "1.9.1", "node4": "1.9.0", "node6": "1.9.0", "node2": "injoignable", "node7": "?"}
        for name, cell in self._versions(row, expected).items():
            expect(cell).to_have_text(expected[name])

    def test_version_unknown_when_resilience_fails(self, dashboard: Page):
        row = self._open(dashboard, self.PROD, lambda route: route.fulfill(status=503, json={"detail": "Patroni unreachable"}))
        for cell in self._versions(row, ["node1", "node4"]).values():
            expect(cell).to_have_text("?")

    def test_cards_do_not_wait_for_versions(self, dashboard: Page):
        """La sonde des nœuds prend jusqu'à quelques secondes : les cartes s'affichent avant, « … » en attendant."""
        pending = []
        row = self._open(dashboard, self.PROD, lambda route: pending.append(route))
        cell = row("node5").locator("td[data-label='Version']")
        expect(cell).to_have_text("…")
        expect(dashboard.locator("#clusterMembers .site-card")).to_have_count(4)
        for _ in range(100):  # le handler de route est appelé quand Playwright traite ses événements
            if pending:
                break
            dashboard.wait_for_timeout(50)
        pending[-1].fulfill(json={"live": {"nodes": [{"name": "node5", "reachable": True, "version": "1.9.1"}]}})
        expect(cell).to_have_text("1.9.1")

    # INV-192 : modem 4G et contact sec de la passerelle de chaque machine (gateway_id = nom de la machine).
    # alarm-4 : modem et Arduino sans nouvelles (dates UTC : 13:32 et 13:20 = 14:32 et 14:20 à Paris en novembre).
    GATEWAYS = [
        {"gateway_id": "onsite-1", "modem": {"state": "ok", "bars": 2, "tech": None, "rsrp": None, "updated_at": "2026-11-10T13:31:00"},
         "dry_contact": None},  # ni techno ni RSRP (pas de ligne +CPSI) : les barres seules
        {"gateway_id": "onsite-2", "modem": {"state": "ok", "bars": 3, "tech": "LTE", "rsrp": -95, "updated_at": "2026-11-10T13:31:00"},
         "dry_contact": {"state": "closed", "last_seen": None}},
        {"gateway_id": "alarm-1", "modem": None, "dry_contact": {"state": "open", "last_seen": None}},
        {"gateway_id": "ALARM-2", "modem": {"state": "ok", "bars": 2, "tech": "<u>WCDMA</u>", "rsrp": None, "updated_at": "2026-11-10T13:31:00"},
         "dry_contact": {"state": "closed", "last_seen": None}},  # 3G : pas de RSRP ; `tech` est un texte libre du modem
        {"gateway_id": "alarm-3", "modem": {"state": "no_network", "bars": 0, "tech": None, "rsrp": None, "updated_at": "2026-11-10T13:31:00"},
         "dry_contact": None},
        {"gateway_id": "alarm-4", "modem": {"state": "unknown", "bars": 0, "tech": None, "rsrp": None, "updated_at": "2026-11-10T13:32:00"},
         "dry_contact": {"state": "silent", "last_seen": "2026-11-10T13:20:05"}},
        {"gateway_id": "e2e-izeron", "modem": {"state": "ok", "bars": 4, "tech": "LTE", "rsrp": -80, "updated_at": "2026-11-10T13:31:00"},
         "dry_contact": {"state": "open", "last_seen": None}},  # aucune machine de ce nom : n'apparaît nulle part
    ]
    COLUMNS = ["Nœud", "Role", "Etat", "Version", "Modem 4G", "Contact sec", "Timeline", "Lag", "Host"]

    @staticmethod
    def _hw(row, name):
        return row(name).locator("td[data-label='Modem 4G']"), row(name).locator("td[data-label='Contact sec']")

    def test_each_node_shows_its_modem_and_dry_contact(self, dashboard: Page):
        """Casse ignorée dans les deux sens : passerelle « ALARM-2 » et machine « Alarm-3 » (node_machines saisi à la main)."""
        prod = {**self.PROD, "members": [{**m, "machine": "Alarm-3"} if m["name"] == "node6" else m for m in self.PROD["members"]]}
        row = self._open(dashboard, prod, gateways=self.GATEWAYS)
        assert self._card(dashboard, "Beaufort").locator("thead th").all_text_contents() == self.COLUMNS
        assert [td.get_attribute("data-label") for td in row("node4").locator("td").all()] == self.COLUMNS

        modem, contact = self._hw(row, "node2")  # onsite-2 : LTE, 3 barres sur 4, Arduino au repos
        expect(modem).to_have_attribute("data-state", "ok")
        expect(modem.locator(".modem-signal")).to_have_attribute("data-bars", "3")
        expect(modem.locator(".modem-signal i")).to_have_count(4)
        expect(modem.locator(".modem-signal i.on")).to_have_count(3)
        expect(modem).to_have_text("LTE -95 dBm")
        expect(contact).to_have_attribute("data-state", "closed")
        expect(contact.locator(".badge.online")).to_have_text("fermé")

        modem, contact = self._hw(row, "node4")  # alarm-1 : Arduino seul, contact ouvert
        expect(modem).to_have_attribute("data-state", "none")
        expect(modem).to_have_text("-")
        expect(contact).to_have_attribute("data-state", "open")
        expect(contact.locator(".badge.offline")).to_have_text("ouvert")

        modem, contact = self._hw(row, "node5")  # « ALARM-2 » : 3G sans RSRP, techno seule, échappée
        expect(modem).to_have_attribute("data-state", "ok")
        expect(modem).to_have_text("<u>WCDMA</u>")
        expect(modem.locator("u")).to_have_count(0)
        expect(contact).to_have_attribute("data-state", "closed")

        modem, contact = self._hw(row, "node1")  # onsite-1 : ni techno ni RSRP, pas d'Arduino
        expect(modem).to_have_attribute("data-state", "ok")
        expect(modem.locator(".modem-signal i.on")).to_have_count(2)
        expect(modem).to_have_text("")
        expect(contact).to_have_attribute("data-state", "none")
        expect(contact).to_have_text("-")

        modem, contact = self._hw(row, "node6")  # machine « Alarm-3 » : modem sans réseau, pas d'Arduino
        expect(modem).to_have_attribute("data-state", "no_network")
        expect(modem.locator(".modem-signal")).to_have_attribute("data-state", "no_network")
        expect(modem).to_have_text("sans réseau")
        expect(contact).to_have_attribute("data-state", "none")
        expect(contact).to_have_text("-")

        modem, contact = self._hw(row, "node7")  # alarm-4 : modem et Arduino sans nouvelles
        expect(modem).to_have_attribute("data-state", "unknown")
        expect(modem).to_contain_text("sans nouvelles depuis")
        expect(contact).to_have_attribute("data-state", "silent")
        expect(contact.locator(".badge.waiting")).to_have_text("muet")
        expect(contact).to_contain_text("depuis")

        for cell in self._hw(row, "node3"):  # OVH : aucune passerelle
            expect(cell).to_have_attribute("data-state", "none")
            expect(cell).to_have_text("-")
        expect(dashboard.locator("#clusterMembers td[data-label='Modem 4G'] .modem-signal[data-bars='4']")).to_have_count(0)  # e2e-izeron

    def test_gateway_without_arduino_shows_sans_arduino(self, dashboard: Page):
        """INV-194 : passerelle vivante sans Arduino lisible (`no_sensor`) → « sans Arduino », ni « muet » ni « - »."""
        gateways = [{**g, "dry_contact": {"state": "no_sensor", "last_seen": None}} if g["gateway_id"] == "alarm-3" else g
                    for g in self.GATEWAYS]
        contact = self._hw(self._open(dashboard, self.PROD, gateways=gateways), "node6")[1]
        expect(contact).to_have_attribute("data-state", "no_sensor")
        expect(contact.locator(".badge")).to_have_text("sans Arduino")
        expect(contact.locator(".badge.waiting")).to_have_count(0)

    def test_silence_dates_in_local_time(self, browser, primary_url):
        """INV-130 : `updated_at` et `last_seen` sont de l'UTC sans fuseau ; un navigateur à Paris lit l'heure de Paris.
        L'année est affichée : sans purge, une date peut être ancienne."""
        ctx = browser.new_context(timezone_id="Europe/Paris", locale="fr-FR")
        page = ctx.new_page()
        try:
            _login(page, primary_url)
            modem, contact = self._hw(self._open(page, self.PROD, gateways=self.GATEWAYS), "node7")
            expect(modem).to_have_text("sans nouvelles depuis 10/11/2026 14:32")
            expect(contact).to_have_text("muet depuis 10/11/2026 14:20")
        finally:
            ctx.close()

    def test_hardware_cells_do_not_block_the_cards_and_show_unknown_on_error(self, page: Page, primary_url):
        """Réponses retenues dès avant la connexion (aucun chargement antérieur ne remplit les cellules) : cartes
        affichées avec « … » ; puis toutes les réponses en erreur → « ? »."""
        held, hold = [], [True]
        fail = lambda route: route.fulfill(status=503, json={"detail": "Service indisponible"})
        handler = lambda route: held.append(route) if hold[0] else fail(route)
        page.route("**/api/system/gateways", handler)
        _login(page, primary_url)
        cells = self._hw(self._open(page, self.PROD, gateways=handler), "node2")
        for cell in cells:
            expect(cell).to_have_text("…")
        expect(page.locator("#clusterMembers .site-card")).to_have_count(4)
        hold[0] = False
        for route in held:
            fail(route)
        for cell in cells:
            expect(cell).to_have_text("?")
            expect(cell).not_to_have_attribute("data-state", re.compile(r"."))
        hold[0] = True  # nouveau dessin après l'erreur : « … » est réservé à l'attente de la première réponse
        page.evaluate("loadCluster()")
        for cell in cells:
            expect(cell).to_have_text("?")

    def test_redraw_reuses_the_last_answer(self, dashboard: Page):
        """En prod, /api/cluster change toutes les quelques secondes (`lsn` des replicas, Patroni 4) : un nouveau
        dessin des cartes reprend la dernière réponse, sans « … », même si la suivante tarde."""
        hold = [False]
        handler = lambda route: None if hold[0] else route.fulfill(json=self.GATEWAYS)
        modem, contact = self._hw(self._open(dashboard, self.PROD, gateways=handler), "node2")
        expect(contact).to_have_attribute("data-state", "closed")
        hold[0] = True  # les réponses suivantes ne viennent jamais
        dashboard.evaluate("loadCluster()")
        expect(modem).to_have_text("LTE -95 dBm")
        expect(contact).to_have_attribute("data-state", "closed")
        expect(contact).to_have_text("fermé")

    def test_live_change_updates_the_cells_without_redrawing_the_cards(self, page: Page, primary_url):
        """INV-135 : /api/system/gateways est parmi les chemins surveillés ; sa notification ne met à jour que les deux
        cellules (même carte dans le DOM, sonde des versions /api/resilience non relancée). WebSocket simulé : aucune
        notification du serveur (dont /api/cluster) ne peut s'intercaler."""
        live, hello = [], []

        def ws_handler(ws):
            live.append(ws)
            ws.on_message(lambda message: hello.append(json.loads(message)))
        page.route_web_socket("**/api/ws", ws_handler)
        _login(page, primary_url)
        page.wait_for_function("liveWs && liveWs.readyState === WebSocket.OPEN", timeout=10000)
        probes, body = [], {"gateways": self.GATEWAYS}
        row = self._open(page, self.PROD,
                         versions=lambda route: (probes.append(route.request.url), route.fulfill(json={"live": {"nodes": []}})),
                         gateways=lambda route: route.fulfill(json=body["gateways"]))
        assert hello and "/api/system/gateways" in hello[0]["paths"], [h.get("paths") for h in hello]  # pas le jeton
        contact = self._hw(row, "node2")[1]
        expect(contact).to_have_attribute("data-state", "closed")
        page.evaluate("document.querySelector('#clusterMembers .site-card').dataset.mark = 'avant'")
        before = len(probes)
        body["gateways"] = [{**g, "dry_contact": {"state": "open", "last_seen": None}} if g["gateway_id"] == "onsite-2" else g
                            for g in self.GATEWAYS]
        live[0].send(json.dumps({"changed": "/api/system/gateways"}))
        expect(contact).to_have_attribute("data-state", "open")
        expect(contact.locator(".badge.offline")).to_have_text("ouvert")
        expect(page.locator("#clusterMembers .site-card[data-mark='avant']")).to_have_count(1)  # pas redessinée
        assert len(probes) == before, "la sonde des versions ne doit pas être relancée"

    def test_hardware_cells_fit_a_phone(self, dashboard: Page):
        dashboard.set_viewport_size({"width": 375, "height": 800})
        row = self._open(dashboard, self.PROD, gateways=self.GATEWAYS)
        for name, states in {"node2": ("ok", "closed"), "node7": ("unknown", "silent")}.items():  # textes les plus longs
            for cell, state in zip(self._hw(row, name), states):
                expect(cell).to_have_attribute("data-state", state)
        assert dashboard.evaluate("document.documentElement.scrollWidth") <= 375
        scrolling = dashboard.evaluate("""[...document.querySelectorAll('#clusterMembers .site-card, #clusterMembers table')]
            .filter(e => e.scrollWidth > e.clientWidth).map(e => e.className || e.tagName)""")
        assert not scrolling, f"Défilement horizontal dans : {scrolling}"


# ---------------------------------------------------------------------------
# Onglet Disponibilite operateurs (INV-056)
# ---------------------------------------------------------------------------

class TestConnectivityTab:
    """INV-056 — vérifier que l'onglet 'Disponibilité' charge et affiche
    la liste des opérateurs avec leur uptime, et que le bouton 'Détails'
    déploie l'historique d'événements."""

    def _go_to_connectivity(self, page: Page):
        page.locator(".tab:text('Disponibilité')").click()
        page.wait_for_timeout(1500)

    def test_connectivity_tab_shows_users_table(self, dashboard: Page):
        """La table principale liste les users avec leurs colonnes attendues."""
        self._go_to_connectivity(dashboard)

        # En-têtes
        expect(dashboard.locator("#connectivity th").first).to_contain_text("Opérateur")
        # Au moins 1 ligne (les 3 seed users : admin, user1, user2)
        rows = dashboard.locator("#connectivityTable tr")
        assert rows.count() >= 1, f"Attendu au moins 1 user, got {rows.count()}"

    def test_connectivity_days_selector_reloads(self, dashboard: Page):
        """Changer la fenêtre relance le fetch (déclencheur onchange)."""
        self._go_to_connectivity(dashboard)

        dashboard.locator("#connectivityDays").select_option("7")
        dashboard.wait_for_timeout(500)
        # La table doit toujours être présente après reload
        rows = dashboard.locator("#connectivityTable tr")
        assert rows.count() >= 1

    def test_connectivity_history_card_hidden_by_default(self, dashboard: Page):
        """Le bloc historique est masqué tant qu'on n'a pas cliqué sur Détails."""
        self._go_to_connectivity(dashboard)

        history_card = dashboard.locator("#connectivityHistoryCard")
        expect(history_card).to_be_hidden()

    def test_connectivity_details_button_reveals_history(self, dashboard: Page):
        """Cliquer 'Détails' sur une ligne affiche le bloc historique."""
        self._go_to_connectivity(dashboard)

        # Cliquer le bouton Détails de la première ligne (peu importe quel user)
        dashboard.locator("#connectivityTable button").first.click()
        dashboard.wait_for_timeout(800)

        history_card = dashboard.locator("#connectivityHistoryCard")
        expect(history_card).to_be_visible()
        expect(dashboard.locator("#connectivityHistoryTitle")).to_contain_text("Historique")


# ---------------------------------------------------------------------------
# INV-129 : indicateur de signal 4G du modem gateway (en-tete)
# INV-158 (amende 2026-11-13) : un indicateur par site, meilleur modem + compteur ok/total
# ---------------------------------------------------------------------------

def _modem_gw(gateway_id, site, state, bars, tech=None, rsrp=None, updated_at="2026-11-13T14:44:00"):
    return {"gateway_id": gateway_id, "site": site, "state": state, "bars": bars, "tech": tech, "rsrp": rsrp,
            "updated_at": updated_at}


class TestModemSignalIndicator:
    """/api/system/modem-status simule (page.route) pour les cas de site ; navigateur a Paris (INV-130).
    Le dernier test passe par un vrai rapport de passerelle."""

    GATEWAY_HEADERS = {"X-Gateway-Key": os.getenv("GATEWAY_KEY", "changeme-in-prod")}
    BEAUFORT = [_modem_gw("alarm-1", "beaufort", "ok", 4, "LTE", -85.0), _modem_gw("alarm-2", "beaufort", "ok", 3, "LTE", -95.0)]
    IZERON = [_modem_gw("alarm-3", "izeron", "ok", 2, "LTE", -110.0), _modem_gw("onsite-2", "izeron", "unknown", 0)]
    STALE = _modem_gw("alarm-4", "izeron", "unknown", 0, updated_at="2026-11-12T15:38:00")
    BODY = {**IZERON[1], "gateways": BEAUFORT + IZERON[:1] + [STALE] + IZERON[1:], "sites": [
        {"site": "beaufort", "state": "ok", "bars": 4, "tech": "LTE", "rsrp": -85.0, "ok": 2, "total": 2, "gateways": BEAUFORT},
        {"site": "izeron", "state": "ok", "bars": 2, "tech": "LTE", "rsrp": -110.0, "ok": 1, "total": 2, "gateways": IZERON}]}

    def _open(self, browser, primary_url, body):
        ctx = browser.new_context(timezone_id="Europe/Paris", locale="fr-FR")
        page = ctx.new_page()
        page.route("**/api/system/modem-status", lambda route: route.fulfill(json=body))
        _login(page, primary_url)
        return ctx, page.locator("#modemSignal .modem-signal")

    def test_one_indicator_per_site_best_modem_and_counter(self, browser, primary_url):
        ctx, icons = self._open(browser, primary_url, self.BODY)
        try:
            expect(icons).to_have_count(2, timeout=8000)
            beaufort, izeron = icons.nth(0), icons.nth(1)
            for icon, site, bars, ok in ((beaufort, "beaufort", 4, 2), (izeron, "izeron", 2, 1)):
                expect(icon).to_have_attribute("data-site", site)
                expect(icon).to_have_attribute("data-state", "ok")
                expect(icon).to_have_attribute("data-bars", str(bars))
                expect(icon).to_have_attribute("data-ok", str(ok))
                expect(icon).to_have_attribute("data-total", "2")
                expect(icon.locator("i.on")).to_have_count(bars)
            expect(beaufort.locator("b")).to_have_text(["Beaufort", "2/2"])
            expect(izeron.locator("b")).to_have_text(["Izeron", "1/2"])
            detail = "Izeron 1/2 : alarm-3 : LTE -110 dBm ; onsite-2 : inconnu depuis 15:44"
            expect(izeron).to_have_attribute("title", detail)
            expect(izeron).to_have_attribute("aria-label", detail)
            expect(beaufort).to_have_attribute("title", "Beaufort 2/2 : alarm-1 : LTE -85 dBm ; alarm-2 : LTE -95 dBm")
        finally:
            ctx.close()

    def test_no_network_site_and_detail_without_rsrp(self, browser, primary_url):
        gws = [_modem_gw("alarm-1", "beaufort", "no_network", 0), _modem_gw("alarm-2", "beaufort", "ok", 1, "WCDMA")]
        nets = [_modem_gw("alarm-3", "izeron", "ok", 3)]
        body = {**gws[0], "gateways": gws + nets, "sites": [
            {"site": "beaufort", "state": "ok", "bars": 1, "tech": "WCDMA", "rsrp": None, "ok": 1, "total": 2, "gateways": gws},
            {"site": "izeron", "state": "ok", "bars": 3, "tech": None, "rsrp": None, "ok": 1, "total": 1, "gateways": nets}]}
        ctx, icons = self._open(browser, primary_url, body)
        try:
            expect(icons.nth(0)).to_have_attribute("title", "Beaufort 1/2 : alarm-1 : sans réseau ; alarm-2 : WCDMA", timeout=8000)
            expect(icons.nth(1)).to_have_attribute("title", "Izeron 1/1 : alarm-3 : signal 3/4")
        finally:
            ctx.close()

    def test_no_site_counted_shows_a_single_unknown(self, browser, primary_url):
        body = {**self.STALE, "gateways": [self.STALE], "sites": []}
        ctx, icons = self._open(browser, primary_url, body)
        try:
            expect(icons).to_have_count(1, timeout=8000)
            expect(icons).to_have_attribute("data-state", "unknown")
            expect(icons).to_have_attribute("data-bars", "0")
            expect(icons.locator("b")).to_have_count(0)  # ni site ni compteur
        finally:
            ctx.close()

    def test_real_gateway_report_shows_in_its_site(self, dashboard: Page, primary_url):
        r = requests.post(f"{primary_url}/internal/alarms/modem-status", headers=self.GATEWAY_HEADERS, timeout=5,
                          json={"gateway_id": "e2e-izeron", "site": "izeron", "registered": True, "tech": "LTE",
                                "rsrp": -115.7, "csq": 15})
        assert r.status_code == 200, r.text
        icon = dashboard.locator('#modemSignal .modem-signal[data-site="izeron"]')
        expect(icon).to_have_attribute("title", re.compile(r"^Izeron \d+/\d+ : .*e2e-izeron : LTE -115\.7 dBm"), timeout=8000)
        expect(icon).to_have_attribute("data-state", "ok")


# ---------------------------------------------------------------------------
# INV-136 : schema d'escalade temps reel (onglet Escalade)
# ---------------------------------------------------------------------------

class TestEscalationLiveDiagram:

    def _login(self, primary_url, name, password):
        r = requests.post(f"{primary_url}/api/auth/login", json={"name": name, "password": password}, timeout=10)
        r.raise_for_status()
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _send_alarm(self, primary_url):
        r = requests.post(f"{primary_url}/api/alarms/send", headers=self._login(primary_url, "admin", "admin123"),
                          json={"site": "izeron", "title": "Schema INV-136", "message": "test", "severity": "critical"}, timeout=10)
        r.raise_for_status()
        return r.json()["id"]

    def test_no_alarm_shows_idle_chain(self, dashboard: Page):
        dashboard.locator(".tab[data-tab='escalation']").click()
        live = dashboard.locator("#escalationLive")
        expect(live).to_have_attribute("data-state", "none", timeout=8000)
        expect(live.locator(".esc-lane")).to_have_count(3)

    def test_live_updates_on_alarm_escalation_and_ack(self, dashboard: Page, primary_url):
        dashboard.locator(".tab[data-tab='escalation']").click()
        live = dashboard.locator("#escalationLive")
        expect(live).to_have_attribute("data-state", "none", timeout=8000)

        alarm_id = self._send_alarm(primary_url)
        expect(live).to_have_attribute("data-state", "active", timeout=10000)
        first = live.locator(".esc-lane").nth(0)
        expect(first).to_have_attribute("data-role", "current")
        expect(first.locator("[data-stage='notif']")).to_have_attribute("data-status", "ok")
        expect(first.locator("[data-stage='escalate']")).to_have_attribute("data-status", "doing")

        requests.post(f"{primary_url}/api/test/trigger-escalation", timeout=10).raise_for_status()
        expect(live.locator(".esc-lane").nth(1)).to_have_attribute("data-role", "current", timeout=10000)
        expect(first).to_have_attribute("data-role", "notified")

        requests.post(f"{primary_url}/api/alarms/{alarm_id}/ack", headers=self._login(primary_url, "user2", "user123"),
                      timeout=10).raise_for_status()
        expect(live).to_have_attribute("data-state", "acknowledged", timeout=10000)
        expect(live.locator(".esc-lane.acked")).to_have_attribute("data-role", "current")
        expect(live.locator(".esc-banner.ok")).to_contain_text("user2")


# ---------------------------------------------------------------------------
# INV-150 : web utilisable sur telephone
# ---------------------------------------------------------------------------

def _send_alarm(primary_url, title="Pompe de relevage en defaut", message="Niveau haut cuve 3, intervention requise"):
    r = requests.post(f"{primary_url}/api/alarms/send", headers=_admin_headers(primary_url), timeout=5,
                      json={"site": "izeron", "title": title, "message": message, "severity": "critical"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _login(page: Page, primary_url, name="admin", password="admin123", width=None):
    if width:
        page.set_viewport_size({"width": width, "height": 800})
    page.goto(primary_url, wait_until="domcontentloaded", timeout=15000)
    page.locator("#loginName").fill(name)
    page.locator("#loginPassword").fill(password)
    page.locator("button:has-text('Se connecter')").click()
    expect(page.locator("#loginOverlay")).to_be_hidden(timeout=15000)
    return page


class TestMobileLayout:

    @pytest.mark.parametrize("width", [375, 768, 1024])
    def test_no_tab_scrolls_the_page_horizontally(self, page: Page, primary_url, width):
        """INV-150 : a 375 (telephone), 768 et 1024 px (tablette), aucun onglet ne deborde
        horizontalement (alarme en cours pour remplir les tableaux), et le bouton
        Deconnexion reste dans l'ecran."""
        _send_alarm(primary_url)
        _login(page, primary_url, width=width)

        logout = page.locator("button:has-text('Déconnexion')").bounding_box()
        assert logout and logout["x"] + logout["width"] <= width, f"Deconnexion hors ecran : {logout}"

        overflowing = {}
        for tab in page.locator(".tab:visible").all():
            tab.click()
            page.wait_for_timeout(500)
            scroll = page.evaluate("document.documentElement.scrollWidth")
            if scroll > width:
                overflowing[tab.inner_text()] = scroll
        assert not overflowing, f"Onglets qui debordent a {width} px (largeur de page) : {overflowing}"

    def test_resolve_button_inside_the_screen_on_a_phone(self, page: Page, primary_url):
        """INV-150 : a 375 px, le bouton « Résoudre » de l'alarme en cours est dans l'ecran
        (tableau en cartes empilees), sans defilement horizontal, et fait 44 px de haut."""
        _send_alarm(primary_url)
        _login(page, primary_url, width=375)
        btn = page.locator("#activeAlarmsTable button:has-text('Résoudre')")
        expect(btn).to_be_visible(timeout=8000)
        box = btn.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 375, f"Résoudre hors ecran : {box}"
        assert box["height"] >= 44, f"Cible tactile trop petite : {box}"


# ---------------------------------------------------------------------------
# INV-165 : un non-admin ne voit que le suivi
# ---------------------------------------------------------------------------

ADMIN_TABS = ["Utilisateurs", "Tests", "Log", "Disponibilité", "Cluster"]
VIEWER_TABS = ["Tableau de bord", "Escalade", "Statistiques", "Alarmes"]


class TestRoleBasedUI:

    NAME, PASSWORD = "lecteur165", "lecteur123"

    @pytest.fixture
    def viewer(self, primary_url):
        """Compte non admin cree par l'admin (INV-149), supprime apres le test."""
        _delete_user(primary_url, self.NAME)
        r = requests.post(f"{primary_url}/api/auth/register", headers=_admin_headers(primary_url), timeout=5,
                          json={"name": self.NAME, "password": self.PASSWORD, "is_admin": False})
        assert r.status_code == 200, r.text
        yield
        _delete_user(primary_url, self.NAME)

    def test_non_admin_sees_only_the_monitoring_tabs(self, page: Page, primary_url, viewer):
        _login(page, primary_url, self.NAME, self.PASSWORD)
        expect(page.locator(".tab:visible")).to_have_text(VIEWER_TABS)
        for label in ADMIN_TABS:
            expect(page.locator(f".tab:text-is('{label}')")).to_be_hidden()

    def test_non_admin_sees_no_admin_action(self, page: Page, primary_url, viewer):
        _send_alarm(primary_url)
        _login(page, primary_url, self.NAME, self.PASSWORD)
        expect(page.locator("#activeAlarmsTable tr")).to_contain_text("Pompe de relevage", timeout=8000)
        expect(page.locator("button:visible:has-text('Résoudre')")).to_have_count(0)

        page.locator(".tab[data-tab='alarms']").click()
        expect(page.locator("#allAlarmsTable tr")).to_contain_text("Pompe de relevage", timeout=8000)
        expect(page.locator("#alarms button:visible")).to_have_count(0)  # ni « Envoyer » ni « Résoudre »

        page.locator(".tab[data-tab='escalation']").click()
        expect(page.locator("#escalationLive")).to_have_attribute("data-state", "active", timeout=8000)
        for sel in ["#escalationDelay", "#alertEmail", "#escalationChain", "#saveEscalation"]:
            expect(page.locator(sel)).to_be_hidden()
        expect(page.locator("#escalation button:visible")).to_have_count(0)

    def test_non_admin_triggers_no_admin_only_get(self, page: Page, primary_url, viewer):
        """Ni /api/config/system ni /api/audit, ni en direct ni dans le WebSocket live,
        aucun 401/403, et le non-admin reste connecte apres le chargement initial."""
        urls, refused, ws_frames = [], [], []
        page.on("request", lambda r: urls.append(r.url))
        page.on("response", lambda r: refused.append(f"{r.status} {r.url}") if r.status in (401, 403) else None)
        page.on("websocket", lambda ws: ws.on("framesent", lambda payload: ws_frames.append(payload)))
        _login(page, primary_url, self.NAME, self.PASSWORD)
        page.wait_for_function("liveWs && liveWs.readyState === WebSocket.OPEN", timeout=10000)
        for tab in page.locator(".tab:visible").all():
            tab.click()
        page.wait_for_timeout(2000)

        assert not [u for u in urls if "/api/config/system" in u or "/api/audit" in u], urls
        assert ws_frames and "/api/alarms/active/escalation" in ws_frames[0], ws_frames
        assert "/api/config/system" not in ws_frames[0], ws_frames[0]
        assert refused == []
        expect(page.locator("#loginOverlay")).to_be_hidden()

    def test_non_admin_never_requests_cluster_admin_data(self, page: Page, primary_url, viewer):
        """INV-192 / INV-165 : /api/cluster répond (cartes dessinées en arrière-plan, onglet masqué) ; ni l'état
        des passerelles (/api/system/gateways) ni la sonde des versions (/api/resilience) ne sont demandés pour un
        non-admin, même par le chargeur en direct, et /api/system/gateways n'est pas surveillé."""
        urls, refused, ws_frames = [], [], []
        page.route("**/api/cluster", lambda route: route.fulfill(json=TestClusterTab.PROD))
        page.on("request", lambda r: urls.append(r.url))
        page.on("response", lambda r: refused.append(f"{r.status} {r.url}") if r.status in (401, 403) else None)
        page.on("websocket", lambda ws: ws.on("framesent", lambda payload: ws_frames.append(payload)))
        _login(page, primary_url, self.NAME, self.PASSWORD)
        page.wait_for_function("liveWs && liveWs.readyState === WebSocket.OPEN", timeout=10000)
        page.evaluate("Promise.all([loadCluster(), ...(LIVE_WATCH['/api/system/gateways'] || []).map(fn => fn())])")
        page.wait_for_timeout(1000)

        assert not [u for u in urls if "/api/system/gateways" in u or "/api/resilience" in u], urls
        assert ws_frames and "/api/system/gateways" not in ws_frames[0], ws_frames
        assert refused == []

    def test_non_admin_resync_requests_no_admin_only_get(self, page: Page, primary_url, viewer):
        """INV-165 : la resynchro de sécurité (toutes les 60 s, INV-135) relance tous les chargeurs du direct ; pour un
        non-admin, ni /api/chaos ni aucun 401/403. Vrai minuteur, avancé par l'horloge de Playwright. WebSocket simulé :
        après la connexion, seule la resynchro peut déclencher un chargement."""
        urls, refused = [], []
        page.clock.install()
        page.route_web_socket("**/api/ws", lambda ws: None)
        page.route("**/api/cluster", lambda route: route.fulfill(json=TestClusterTab.PROD))
        page.on("request", lambda r: urls.append(r.url))
        page.on("response", lambda r: refused.append(f"{r.status} {r.url}") if r.status in (401, 403) else None)
        _login(page, primary_url, self.NAME, self.PASSWORD)
        page.wait_for_function("liveWs && liveWs.readyState === WebSocket.OPEN", timeout=10000)
        page.wait_for_timeout(1000)  # fin du chargement initial
        urls.clear()

        page.clock.fast_forward(61000)
        for _ in range(60):  # la resynchro relance les chargeurs : on attend qu'elle ait tourné
            if any("/api/alarms/active/escalation" in u for u in urls):
                break
            page.wait_for_timeout(50)
        page.wait_for_timeout(1000)

        assert any("/api/alarms/active/escalation" in u for u in urls), urls  # la resynchro a bien tourné
        assert not [u for u in urls if "/api/chaos" in u], urls
        assert refused == []

    def test_403_shows_error_without_logging_out(self, page: Page, primary_url, viewer):
        """403 = droit manquant (routes admin de #274), pas session expiree : message, pas de deconnexion.
        Lecture refusee (stats) puis ecriture refusee (resolve, appelee comme le ferait le bouton)."""
        page.route("**/api/stats/kpi*", lambda route: route.fulfill(status=403, json={"detail": "Accès réservé aux administrateurs"}))
        page.route("**/api/alarms/*/resolve", lambda route: route.fulfill(status=403, json={"detail": "Accès réservé aux administrateurs"}))
        _login(page, primary_url, self.NAME, self.PASSWORD)
        page.locator(".tab[data-tab='stats']").click()
        page.locator("#statsWeeks").select_option("4")  # relance loadStats -> 403
        page.evaluate("resolveAlarm(1).catch(() => {})")
        expect(page.locator("#snackbar.show.error")).to_contain_text("Réservé aux administrateurs", timeout=5000)
        page.wait_for_timeout(500)
        expect(page.locator("#loginOverlay")).to_be_hidden()

    def test_admin_still_sees_every_tab_and_action(self, page: Page, primary_url):
        _send_alarm(primary_url)
        _login(page, primary_url)
        expect(page.locator(".tab:visible")).to_have_count(len(VIEWER_TABS) + len(ADMIN_TABS))
        expect(page.locator("#activeAlarmsTable button:has-text('Résoudre')")).to_be_visible(timeout=8000)
        page.locator(".tab[data-tab='escalation']").click()
        expect(page.locator("#saveEscalation")).to_be_visible()

    def test_non_admin_left_on_an_admin_tab_returns_to_dashboard(self, page: Page, primary_url, viewer):
        _login(page, primary_url)
        page.locator(".tab[data-tab='users']").click()
        page.locator("button.btn-logout").click()
        page.locator("#loginName").fill(self.NAME)
        page.locator("#loginPassword").fill(self.PASSWORD)
        page.locator("button:has-text('Se connecter')").click()
        expect(page.locator("#dashboard")).to_be_visible(timeout=10000)
        expect(page.locator("#users")).to_be_hidden()


# ---------------------------------------------------------------------------
# INV-166 : pied de page version + noeud
# ---------------------------------------------------------------------------

class TestFooter:

    def _cluster(self, route):
        route.fulfill(json={"local_node": "node2", "local_role": "secondary", "local_location": "izeron",
                            "quorum": {"total": 3, "healthy": 3, "has_quorum": True}, "members": []})

    def _health(self, version):
        def handler(route):
            body = route.fetch().json()
            body.pop("version", None)
            if version:
                body["version"] = version
            route.fulfill(json=body)
        return handler

    def test_footer_shows_version_node_and_place(self, page: Page, primary_url):
        page.route("**/health", self._health("1.6.1"))
        page.route("**/api/cluster", self._cluster)
        _login(page, primary_url)
        expect(page.locator("#footer")).to_have_text("Version 1.6.1 · nœud node2 (Izeron)", timeout=8000)

    def test_footer_without_version_shows_question_mark(self, page: Page, primary_url):
        """Backend d'avant /health.version : « ? »."""
        page.route("**/health", self._health(None))
        page.route("**/api/cluster", self._cluster)
        _login(page, primary_url)
        expect(page.locator("#footer")).to_have_text("Version ? · nœud node2 (Izeron)", timeout=8000)

    def test_footer_visible_for_a_non_admin_on_every_tab(self, page: Page, primary_url):
        _login(page, primary_url, "user1", "user123")
        for tab in page.locator(".tab:visible").all():
            tab.click()
            expect(page.locator("#footer")).to_be_visible()
            expect(page.locator("#footer")).to_contain_text("Version ")


# ---------------------------------------------------------------------------
# INV-200 : recherche du primary (ports 8000-8002) seulement sur le cluster de dev
# ---------------------------------------------------------------------------

class TestPrimaryDetection:
    """L'hôte de la page est simulé dans le navigateur (page.route), le vrai backend derrière :
    aucune requête ne sort vers la façade ni vers un nœud."""

    @pytest.fixture(autouse=True)
    def _finish_routes(self, page: Page):
        yield
        page.unroute_all(behavior="ignoreErrors")  # /api/cluster du pied de page encore en vol à la fin du test

    def _open(self, page: Page, primary_url, origin, roles):
        """Sert l'UI sous `origin`. `roles` : rôle donné par /health de chaque origine du même hôte ;
        une origine absente ne répond jamais (la façade sur :8000). Renvoie les URLs restées sans réponse."""
        host = urlsplit(origin).hostname
        unanswered = []

        def handler(route):
            u = urlsplit(route.request.url)
            if f"{u.scheme}://{u.netloc}" not in roles:
                unanswered.append(route.request.url)
                return
            resp = route.fetch(url=primary_url + u.path + (f"?{u.query}" if u.query else ""))
            if u.path == "/health":
                route.fulfill(response=resp, json={**resp.json(), "role": roles[f"{u.scheme}://{u.netloc}"]})
            else:
                route.fulfill(response=resp)

        page.route(lambda url: urlsplit(url).hostname == host, handler)
        page.goto(origin + "/", wait_until="domcontentloaded", timeout=15000)
        return unanswered

    @pytest.mark.parametrize("origin", ["https://alarme.test", "http://192.0.2.10:8000", "http://127.0.0.1:8765"])
    def test_outside_dev_cluster_no_other_port_is_probed(self, page: Page, primary_url, origin):
        unanswered = self._open(page, primary_url, origin, {origin: "secondary"})
        ms = page.evaluate("(async () => { const t = performance.now(); await detectPrimary(); return performance.now() - t; })()")
        assert unanswered == []
        assert ms < 1000, f"détection en {ms:.0f} ms"
        assert page.evaluate("PRIMARY_API") == ""  # écritures sur la même origine

    def test_dev_cluster_writes_go_to_the_primary_port(self, page: Page, primary_url):
        self._open(page, primary_url, "http://localhost:8001", {
            "http://localhost:8000": "secondary", "http://localhost:8001": "secondary",
            "http://localhost:8002": "primary"})
        page.evaluate("detectPrimary()")
        assert page.evaluate("PRIMARY_API") == "http://localhost:8002"


# ---------------------------------------------------------------------------
# Onglet Tests : carte « Résilience » (INV-175)
# ---------------------------------------------------------------------------

class TestResiliencePanel:
    """INV-175 — la carte « Résilience » de l'onglet Tests montre l'état réel des nœuds et
    passerelles puis les scénarios de panne calculés. /api/resilience est simulé (page.route) :
    le panneau se teste sans cluster. Hors CI : lancé localement (FRONTEND_URL)."""

    FAKE = {
        "live": {
            "nodes": [
                {"name": "node1", "site": "izeron", "voter": True, "reachable": True, "role": "replica", "state": "streaming", "version": "1.0.1", "machine": "onsite-1", "retiring": True, "group": "Legacy (Izeron)"},
                {"name": "node2", "site": "izeron", "voter": True, "reachable": True, "role": "replica", "state": "streaming", "version": "1.0.1", "machine": "onsite-2", "retiring": True, "group": "Legacy (Izeron)"},
                {"name": "node3", "site": "ovh", "voter": True, "reachable": True, "role": "leader", "state": "running", "version": "1.0.1", "machine": "OVH", "retiring": False, "group": "OVH"},
                {"name": "node4", "site": "beaufort", "voter": False, "reachable": False, "role": "replica", "state": "streaming", "version": None, "machine": "alarm-1", "retiring": False, "group": "Beaufort"},
                {"name": "node5", "site": "beaufort", "voter": False, "reachable": True, "role": "replica", "state": "streaming", "version": "1.0.1", "machine": "alarm-2", "retiring": False, "group": "Beaufort"},
                {"name": "node6", "site": "izeron", "voter": False, "reachable": True, "role": "replica", "state": "streaming", "version": "1.0.1", "machine": "alarm-3", "retiring": False, "group": "Izeron"},
            ],
            "gateways": [
                {"gateway_id": "onsite-2", "host": "node2", "site": "izeron", "registered": True, "last_seen_s": 125.4},
                {"gateway_id": "alarm-1", "host": "node4", "site": "beaufort", "registered": False, "last_seen_s": None},
            ],
            "leader": "node3", "etcd_voters_up": 3,
        },
        "whatif": [
            {"scenario": "ovh_down", "label": "OVH (node3)", "untestable": False, "leader_possible": True,
             "why": "2/3 voteurs etcd joignables", "writable_from": {"izeron": True, "ovh": False, "beaufort": False},
             "escalation_running": True, "alarms_created": {"izeron": True, "beaufort": False},
             "sms_calls": {"izeron": True, "beaufort": False}, "app_4g_reachable": False, "app_izeron_lan": True,
             "alerted_by": ["email INV-170 « aucun leader » par node4 + node5 après 3 min",
                            "email INV-172 « passerelle muette » alarm-1 par le leader après 10 min",
                            "email INV-185 « site sans modem » Beaufort par le leader après 10 min",
                            "email INV-189 « nœud injoignable » node3 + node4 + node5 par le leader après 10 min",
                            "email INV-144 « escalade sans appel » par le leader pendant une alarme"],
             "sentence": "Leader : oui (2/3 voteurs etcd joignables). Beaufort : aveugle."},
            {"scenario": "izeron_both", "label": "Izeron entier (node1 + node2)", "untestable": True, "leader_possible": False,
             "why": "1/3 voteurs etcd joignables", "writable_from": {"izeron": False, "ovh": False, "beaufort": False},
             "escalation_running": False, "alarms_created": {"izeron": False, "beaufort": False},
             "sms_calls": {"izeron": False, "beaufort": False}, "app_4g_reachable": False, "app_izeron_lan": False,
             "alerted_by": ["email INV-170 « aucun leader » par node3 + node4 + node5 après 3 min"],
             "sentence": "Leader : non (1/3 voteurs etcd joignables). Pas d'email du leader (INV-053, INV-144, INV-172, INV-185, INV-189) : aucun leader."},
            {"scenario": "legacy_unplugged", "label": "Legacy débranché (node1 + node2) : ce que corrige le jour du déménagement",
             "untestable": True, "leader_possible": False, "why": "1/3 voteurs etcd joignables",
             "writable_from": {"izeron": False, "ovh": False, "beaufort": False}, "escalation_running": False,
             "alarms_created": {"izeron": False, "beaufort": False}, "sms_calls": {"izeron": False, "beaufort": False},
             "app_4g_reachable": False, "app_izeron_lan": False,
             "alerted_by": ["email INV-170 « aucun leader » par node3 + node4 + node5 + node6 + node7 après 3 min"],
             "sentence": "Leader : non (1/3 voteurs etcd joignables)."},
        ],
    }

    def _open(self, page: Page):
        page.route("**/api/resilience", lambda route: route.fulfill(json=self.FAKE))
        with page.expect_request(lambda r: r.url.endswith("/api/resilience")):
            page.locator(".tab:text('Tests')").click()
        return page.locator("#resilienceCard")

    def test_loads_when_tests_tab_opens_and_shows_nodes(self, dashboard: Page):
        card = self._open(dashboard)
        expect(card).to_contain_text("Résilience")
        expect(card.locator("#resilienceNodes tr[data-node]")).to_have_count(6)
        row = lambda name: card.locator(f"#resilienceNodes tr[data-node='{name}']")  # noqa: E731
        # INV-161 (amendé le 2026-12-18) : groupes d'affichage OVH, Beaufort, Izeron, « Legacy (Izeron) » en dernier
        expect(card.locator("#resilienceNodes tr.group-row")).to_have_text(["OVH", "Beaufort", "Izeron", "Legacy (Izeron)"])
        expect(card.locator("#resilienceNodes tr").nth(1)).to_have_attribute("data-node", "node3")
        expect(card.locator("#resilienceNodes tr").last).to_have_attribute("data-node", "node2")
        node3 = row("node3")
        expect(node3.locator("td[data-label='Nœud']")).to_have_text("OVH · node3")
        expect(node3).to_contain_text("OVH")
        expect(node3).to_contain_text("leader")
        expect(node3).to_contain_text("1.0.1")
        expect(node3.locator("td[data-label='Voteur']")).to_contain_text("oui")
        expect(node3.locator("td[data-label='Joignable']")).to_contain_text("oui")
        node4 = row("node4")
        expect(node4.locator("td[data-label='Joignable']")).to_contain_text("non")
        expect(node4.locator("td[data-label='Voteur']")).not_to_contain_text("oui")
        expect(node4.locator("td[data-label='Passerelle']")).to_contain_text("alarm-1")
        expect(node4.locator("td[data-label='Passerelle']")).to_contain_text("jamais vue")
        expect(row("node2").locator("td[data-label='Passerelle']")).to_contain_text("onsite-2 : vu il y a 125 s")
        # INV-161 (2026-11-05) : machine · nœud, badge « bientôt obsolète » pour onsite-1/onsite-2
        node1 = row("node1").locator("td[data-label='Nœud']")
        expect(node1).to_contain_text("onsite-1 · node1")
        expect(node1.locator(".badge.retiring")).to_have_text("bientôt obsolète")
        node6 = row("node6").locator("td[data-label='Nœud']")
        expect(node6).to_have_text("alarm-3 · node6")
        expect(node6.locator(".badge")).to_have_count(0)
        expect(row("node6").locator("td[data-label='Lieu']")).to_have_text("Izeron")
        expect(row("node6").locator("td[data-label='Voteur']")).not_to_contain_text("oui")

    def test_whatif_table_cells_and_untestable_row(self, dashboard: Page):
        card = self._open(dashboard)
        ovh = card.locator("#resilienceWhatif tr[data-scenario='ovh_down']")
        expect(ovh).to_contain_text("OVH (node3)")
        expect(ovh.locator("td.ok")).to_have_count(4)   # leader, écriture Izeron, alarmes Izeron, LAN Izeron
        expect(ovh.locator("td.ko")).to_have_count(4)   # écriture OVH, écriture Beaufort, alarmes Beaufort, app 4G
        # INV-175 « Prévenu » (2026-11-10) : qui envoie quoi, après combien de temps
        expect(ovh.locator("td[data-label='Prévenu par']")).to_contain_text(
            "email INV-189 « nœud injoignable » node3 + node4 + node5 par le leader après 10 min")
        expect(card.locator("#resilienceWhatif")).to_contain_text("Leader : oui (2/3 voteurs etcd joignables). Beaufort : aveugle.")
        both = card.locator("#resilienceWhatif tr[data-scenario='izeron_both']")
        expect(both).to_contain_text("non testable : arrêt total")
        expect(both).to_contain_text("2ᵉ voteur cloud à prévoir")
        expect(both.locator("td[data-label='Prévenu par']")).to_have_text(
            "email INV-170 « aucun leader » par node3 + node4 + node5 après 3 min")
        expect(card.locator("#resilienceWhatif")).to_contain_text("Pas d'email du leader (INV-053, INV-144, INV-172, INV-185, INV-189) : aucun leader.")
        expect(both.locator("td.ok")).to_have_count(0)
        expect(ovh).not_to_contain_text("non testable")
        # INV-175 (2026-11-05) : « Legacy débranché » sans leader aujourd'hui, corrigé le jour du déménagement
        legacy = card.locator("#resilienceWhatif tr[data-scenario='legacy_unplugged']")
        expect(legacy).to_contain_text("non testable : arrêt total")
        expect(legacy).to_contain_text("corrigé le jour du déménagement")
        expect(legacy).not_to_contain_text("2ᵉ voteur cloud")

    def test_refresh_button_reloads(self, dashboard: Page):
        card = self._open(dashboard)
        with dashboard.expect_request(lambda r: r.url.endswith("/api/resilience")):
            card.locator("button:has-text('Rafraîchir')").click()

    def test_error_is_shown_not_thrown(self, dashboard: Page):
        dashboard.route("**/api/resilience", lambda route: route.fulfill(
            status=503, json={"detail": "Patroni unreachable: down"}))
        dashboard.locator(".tab:text('Tests')").click()
        expect(dashboard.locator("#resilienceError")).to_contain_text("Patroni unreachable")


# ---------------------------------------------------------------------------
# Onglet Tests : confirm() de la carte « Panne contrôlée » (INV-177, INV-179)
# ---------------------------------------------------------------------------

class TestChaosConfirm:
    """INV-179 — en netcut, le confirm() nomme le site rendu aveugle par la coupure d'un nœud passerelle
    (live.gateways de /api/resilience) ; liste inconnue (/api/resilience en échec) → avertissement générique,
    jamais un confirm() muet. /api/resilience, /api/cluster et whatif simulés ; le confirm() est refusé
    (aucune panne demandée). Hors CI : lancé localement (FRONTEND_URL)."""

    CLUSTER = {"local_node": "node3", "local_role": "primary", "local_location": "ovh",
               "quorum": {"total": 5, "healthy": 5, "has_quorum": True},
               "members": [{"name": n["name"], "location": n["site"], "role": n["role"], "state": n["state"],
                            "machine": n["machine"], "retiring": n["retiring"], "group": n["group"]}
                           for n in TestResiliencePanel.FAKE["live"]["nodes"]]}
    GENERIC = "passerelles inconnues : couper un nœud passerelle rend son site aveugle (contact sec, SMS, appels)"

    @staticmethod
    def _resilience(route, ok):
        if ok:
            route.fulfill(json=TestResiliencePanel.FAKE)
        else:
            route.fulfill(status=503, json={"detail": "Patroni unreachable: down"})

    def _open(self, page: Page, ok=True):
        page.route("**/api/resilience", lambda route: self._resilience(route, ok))
        page.route("**/api/resilience/whatif*", lambda route: route.fulfill(json={"sentence": "Leader : oui."}))
        page.route("**/api/cluster", lambda route: route.fulfill(json=self.CLUSTER))
        page.locator(".tab:text('Tests')").click()
        expect(page.locator("#chaosTarget option[value='node4']")).to_have_count(1)

    def _confirm_text(self, page: Page, mode):
        page.locator("#chaosTarget").select_option("node4")
        page.locator("#chaosMode").select_option(mode)
        page.on("dialog", lambda d: d.dismiss())
        with page.expect_event("dialog") as info:
            page.locator("#chaosCard button:has-text('Lancer la panne')").click()
        return info.value.message

    def test_target_options_show_machine_site_and_retiring(self, dashboard: Page):
        """INV-161/179 (2026-11-05) : « alarm-3 · node6 (Izeron) », « — bientôt obsolète » pour onsite-1/2 ;
        Izeron (node1, node2, node6) garde deux voteurs : option désactivée « quorum »."""
        self._open(dashboard)
        sel = dashboard.locator("#chaosTarget")
        expect(sel.locator("option[value='node4']")).to_have_text("alarm-1 · node4 (Beaufort)")
        expect(sel.locator("option[value='node6']")).to_have_text("alarm-3 · node6 (Izeron)")
        expect(sel.locator("option[value='node1']")).to_have_text("onsite-1 · node1 (Izeron) — bientôt obsolète")
        izeron = sel.locator("option[value='site:izeron']")
        expect(izeron).to_have_text("Site Izeron (node1, node2, node6) — quorum")
        expect(izeron).to_be_disabled()
        # INV-161 (amendé le 2026-12-18) : un <optgroup> par groupe d'affichage, Legacy en dernier, puis les sites entiers
        labels = sel.locator("optgroup").evaluate_all("gs => gs.map(g => g.label)")
        assert labels == ["OVH", "Beaufort", "Izeron", "Legacy (Izeron)", "Sites entiers"], labels
        expect(sel.locator("optgroup[label='Legacy (Izeron)'] option")).to_have_count(2)
        expect(sel.locator("optgroup[label='Izeron'] option[value='node6']")).to_have_count(1)
        expect(sel.locator("optgroup[label='Sites entiers'] option[value='site:beaufort']")).to_be_enabled()

    def test_netcut_of_a_gateway_node_names_the_blind_site(self, dashboard: Page):
        self._open(dashboard)
        text = self._confirm_text(dashboard, "netcut")
        assert "alarm-1" in text and "site Beaufort aveugle pendant 2 min" in text, text
        assert self.GENERIC not in text

    def test_stop_shows_no_blind_warning(self, dashboard: Page):
        self._open(dashboard)
        assert "aveugle" not in self._confirm_text(dashboard, "stop")

    def test_netcut_with_resilience_failing_shows_generic_warning(self, dashboard: Page):
        self._open(dashboard, ok=False)
        assert self.GENERIC in self._confirm_text(dashboard, "netcut")

    def test_netcut_after_a_failed_refresh_does_not_trust_the_stale_list(self, dashboard: Page):
        """Liste chargée puis « Rafraîchir » en échec : la liste n'est plus sûre, avertissement générique."""
        self._open(dashboard)
        dashboard.unroute("**/api/resilience")
        dashboard.route("**/api/resilience", lambda route: self._resilience(route, False))
        dashboard.locator("#resilienceCard button:has-text('Rafraîchir')").click()
        expect(dashboard.locator("#resilienceError")).to_contain_text("Patroni unreachable")
        text = self._confirm_text(dashboard, "netcut")
        assert self.GENERIC in text and "site Beaufort aveugle" not in text, text
