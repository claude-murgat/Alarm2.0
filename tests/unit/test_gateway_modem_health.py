"""Unit test (tier 1) — sante du lien serie gateway <-> modem (`gateway/modem_health.py`).

Regression de l'incident onsite-2 2026-09-12 07:11 → 2026-10-13 : le modem
SIM7600 s'est re-enumere sur l'USB (ttyUSB4 disparu, AT passe sur ttyUSB3).
La gateway a garde l'ancien port : `Input/output error` chaque seconde pendant
un mois, 45 212 logs "tentative de reconnexion" sans aucune reconnexion.
`send_at_command` avale l'erreur et renvoie "" :
  - SMS → CMGF_FAILED (abandonnes apres 3 retries) ;
  - appels → "no_answer" alors qu'aucun appel n'etait parti.

Charge uniquement `gateway/modem_health.py` (aucun import) → pas de dependance
pyserial/numpy en tier 1, meme pattern que test_gateway_locking.py.
"""
import importlib.util
import pathlib

import pytest

pytestmark = pytest.mark.unit

_PATH = pathlib.Path(__file__).resolve().parents[2] / "gateway" / "modem_health.py"
_spec = importlib.util.spec_from_file_location("gateway_modem_health", _PATH)
_mh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mh)


class TestCallWasDialed:
    """Un appel n'est compte "passe" que si le modem a accepte ATD (OK)."""

    def test_ok_means_dialed(self):
        assert _mh.call_was_dialed("OK") is True

    @pytest.mark.parametrize("response", [
        "",               # port serie mort : send_at_command renvoie ""
        "ERROR",
        "+CME ERROR: 3",
        "NO CARRIER",
    ])
    def test_anything_else_is_not_dialed(self, response):
        assert _mh.call_was_dialed(response) is False


class TestKeepaliveExit:
    """Le keepalive (AT toutes les 60s) doit faire sortir la gateway quand le
    modem ne repond plus, pour que systemd (Restart=always) la relance et
    re-detecte le port. Un echec isole ne suffit pas (modem occupe)."""

    def test_ok_resets_failures(self):
        assert _mh.at_failures_after("OK", 1) == 0

    def test_no_answer_increments_failures(self):
        assert _mh.at_failures_after("", 0) == 1
        assert _mh.at_failures_after("", 1) == 2

    def test_single_failure_does_not_exit(self):
        assert _mh.at_failures_after("", 0) < _mh.MAX_AT_FAILURES

    def test_consecutive_failures_reach_exit_threshold(self):
        failures = 0
        for _ in range(_mh.MAX_AT_FAILURES):
            failures = _mh.at_failures_after("", failures)
        assert failures >= _mh.MAX_AT_FAILURES


# --- INV-128 / INV-129 : etat reseau du modem (reponses AT reelles d'onsite-2) ---

CPSI_LTE = ("+CPSI: LTE,Online,208-01,0x0262,11174659,41,EUTRAN-BAND20,6400,3,3,"
            "-160,-1157,-826,9\nOK")
CPSI_NONE = "+CPSI: NO SERVICE,Online\nOK"


class TestParseNetwork:
    """Lecture de AT+CREG? / AT+CPSI? / AT+CSQ, telles que renvoyees par le SIM7600."""

    def test_lte_registered(self):
        st = _mh.parse_network("+CREG: 0,1\nOK", CPSI_LTE, "+CSQ: 15,99\nOK")
        assert st == {"registered": True, "tech": "LTE", "rsrp": -115.7, "csq": 15}

    def test_roaming_counts_as_registered(self):
        assert _mh.parse_network("+CREG: 0,5\nOK", CPSI_LTE, "+CSQ: 15,99\nOK")["registered"] is True

    @pytest.mark.parametrize("creg", ["+CREG: 0,0\nOK", "+CREG: 0,2\nOK", ""])
    def test_not_registered(self, creg):
        st = _mh.parse_network(creg, CPSI_NONE, "+CSQ: 99,99\nOK")
        assert st == {"registered": False, "tech": None, "rsrp": None, "csq": 0}

    def test_csq_99_means_unknown_zero(self):
        assert _mh.parse_network("+CREG: 0,1\nOK", CPSI_LTE, "+CSQ: 99,99\nOK")["csq"] == 0

    def test_wcdma_has_no_rsrp(self):
        cpsi = "+CPSI: WCDMA,Online,208-01,0x2905,23481260,WCDMA 900,505,3000,0,20.0,107,65532,11,500\nOK"
        st = _mh.parse_network("+CREG: 0,1\nOK", cpsi, "+CSQ: 18,99\nOK")
        assert st == {"registered": True, "tech": "WCDMA", "rsrp": None, "csq": 18}


class TestReregisterDue:
    """INV-128 : apres 5 keepalives (≈5 min) sans reseau, UNE tentative de
    reinscription (radio coupee/rallumee) par episode."""

    def test_not_before_threshold(self):
        assert _mh.reregister_due(_mh.UNREGISTERED_CHECKS_BEFORE_RECOVERY - 1, tried=False) is False

    def test_at_threshold(self):
        assert _mh.reregister_due(_mh.UNREGISTERED_CHECKS_BEFORE_RECOVERY, tried=False) is True

    def test_only_once_per_episode(self):
        assert _mh.reregister_due(_mh.UNREGISTERED_CHECKS_BEFORE_RECOVERY + 3, tried=True) is False


class TestSendsAllowed:
    """INV-145 : la gateway ne tente un SMS/appel que si le modem repond a AT et est
    inscrit sur un reseau. Sinon l'essai echouerait a coup sur et brulerait un des
    3 essais (INV-064) : alarme 886 du 2026-10-21, SMS abandonne en 1 min 30 modem muet."""

    def test_ready_modem_sends(self):
        assert _mh.sends_allowed(at_failures=0, registered=True) is True

    def test_unregistered_modem_does_not_send(self):
        assert _mh.sends_allowed(at_failures=0, registered=False) is False

    def test_mute_modem_does_not_send(self):
        assert _mh.sends_allowed(at_failures=1, registered=True) is False


class TestPcmRebootAllowed:
    """INV-169 : canal audio bloque -> redemarrage du modem (AT+CFUN=1,1) au plus une fois
    par 30 min. Encore bloque dans la fenetre -> pas de redemarrage (repli TTS), sinon
    la gateway relancee par systemd redemarrerait le modem en boucle."""

    NOW = 1_800_000_000.0

    def test_window_is_30_min(self):
        assert _mh.PCM_REBOOT_MIN_INTERVAL_S == 30 * 60

    def test_never_rebooted(self):
        assert _mh.pcm_reboot_allowed(None, self.NOW) is True

    @pytest.mark.parametrize("ago", [0, 60, 29 * 60])
    def test_rebooted_recently_is_refused(self, ago):
        assert _mh.pcm_reboot_allowed(self.NOW - ago, self.NOW) is False

    @pytest.mark.parametrize("ago", [30 * 60, 3600])
    def test_rebooted_long_ago_is_allowed(self, ago):
        assert _mh.pcm_reboot_allowed(self.NOW - ago, self.NOW) is True

    def test_timestamp_in_the_future_does_not_block_forever(self):
        # Horloge recalee en arriere : la trace ne doit pas bloquer l'auto-reparation des heures.
        assert _mh.pcm_reboot_allowed(self.NOW + 3600, self.NOW) is True


class TestProbeOrder:
    """INV-174 : le dernier backend primary connu est sonde en premier ; les autres suivent dans
    l'ordre configure (NODE1_URL..NODE5_URL), sans doublon."""

    URLS = ["http://10.99.0.3:8000", "http://10.99.0.2:8000", "http://10.99.0.1:8000"]

    def test_cached_second_comes_first_others_keep_their_order(self):
        assert _mh.probe_order("http://10.99.0.2:8000", self.URLS) == [
            "http://10.99.0.2:8000", "http://10.99.0.3:8000", "http://10.99.0.1:8000"]

    def test_cached_already_first_is_unchanged(self):
        assert _mh.probe_order("http://10.99.0.3:8000", self.URLS) == self.URLS

    def test_no_cache_keeps_configured_order(self):
        assert _mh.probe_order(None, self.URLS) == self.URLS

    def test_cached_url_no_longer_configured_is_ignored(self):
        assert _mh.probe_order("http://10.99.0.9:8000", self.URLS) == self.URLS

    def test_no_duplicate(self):
        order = _mh.probe_order("http://10.99.0.1:8000", self.URLS)
        assert len(order) == len(set(order)) == len(self.URLS)


class TestProbeTimeout:
    """INV-174 : le primary memorise garde la tolerance des echanges (HTTP_TIMEOUT_SECONDS) : un leader
    vivant mais lent ne fait pas sauter le poll ; seuls les autres candidats sont sondes a 3 s."""

    CACHED = "http://10.99.0.2:8000"

    def test_cached_primary_keeps_data_timeout(self):
        assert _mh.probe_timeout(self.CACHED, self.CACHED, 10, 3) == 10

    def test_other_candidate_is_probed_at_3_seconds(self):
        assert _mh.probe_timeout("http://10.99.0.3:8000", self.CACHED, 10, 3) == 3

    def test_nothing_cached_every_candidate_at_3_seconds(self):
        assert _mh.probe_timeout(self.CACHED, None, 10, 3) == 3


class TestHttpTimeoutDefault:
    """INV-174 : la sonde /health des autres candidats est bornee a 3 s ; les echanges de
    donnees et le HealthMonitor gardent HTTP_TIMEOUT_SECONDS (10 s), qui absorbe une pointe de latence."""

    @staticmethod
    def _config():
        spec = importlib.util.spec_from_file_location("gateway_config", _PATH.parent / "config.py")
        cfg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cfg)
        return cfg

    def test_data_timeout_default_is_10_seconds(self, monkeypatch):
        monkeypatch.delenv("HTTP_TIMEOUT_SECONDS", raising=False)
        assert self._config().HTTP_TIMEOUT_SECONDS == 10

    def test_primary_probe_is_3_seconds_even_with_env_at_10(self, monkeypatch):
        monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "10")  # modele d'install.sh des passerelles posees
        assert self._config().PRIMARY_PROBE_TIMEOUT_SECONDS == 3


class TestAllNodeUrls:
    """INV-174 (2026-11-05) : NODE6_URL/NODE7_URL sondes apres les 5 autres ; une URL vide est ignoree.
    NODEk_URL = 10.99.0.k = nodek (INV-204 : onsite-1/onsite-2 depuis le 2026-12-18, alarm-3/alarm-4 avant)."""

    def test_node6_node7_appended_and_empty_ignored(self, monkeypatch):
        for i in range(1, 8):
            monkeypatch.setenv(f"NODE{i}_URL", f"http://10.99.0.{i}:8000")
        assert TestHttpTimeoutDefault._config().ALL_NODE_URLS == [f"http://10.99.0.{i}:8000" for i in range(1, 8)]
        monkeypatch.setenv("NODE6_URL", "")
        monkeypatch.delenv("NODE7_URL")
        assert TestHttpTimeoutDefault._config().ALL_NODE_URLS == [f"http://10.99.0.{i}:8000" for i in range(1, 6)]
class TestBackendsDown:
    """INV-171 : la passerelle alerte quand aucun backend ne peut ecrire. /health repond 200 meme
    sans leader (un 503 ferait reculer le canary a tort) : c'est cluster_writable qui compte.
    Entree : par noeud, (code HTTP, corps JSON) ou None si injoignable."""

    OK = (200, {"status": "ok", "role": "secondary", "cluster_writable": True})
    READ_ONLY = (200, {"status": "ok", "role": "secondary", "cluster_writable": False})
    DEGRADED = (503, {"status": "degraded", "role": "secondary", "cluster_writable": True})
    OLD = (200, {"status": "ok", "role": "secondary"})  # backend d'avant INV-171

    def test_one_writable_backend_is_enough(self):
        assert _mh.backends_down([None, self.READ_ONLY, self.OK]) is False

    def test_all_unreachable(self):
        assert _mh.backends_down([None, None, None]) is True

    def test_no_backend_configured(self):
        assert _mh.backends_down([]) is True

    def test_all_read_only_means_no_leader(self):
        assert _mh.backends_down([self.READ_ONLY, self.READ_ONLY, None]) is True

    def test_503_does_not_count_as_up(self):
        assert _mh.backends_down([self.DEGRADED, None]) is True

    def test_old_backend_without_the_field_counts_as_writable(self):
        assert _mh.backends_down([self.OLD]) is False


class TestSmsAlertStep:
    """INV-171 : (SMS a envoyer, date du dernier SMS, passages inscriptibles consecutifs).
    Le cooldown n'est rearme qu'apres 2 passages inscriptibles d'affilee : un backend qui
    (re)demarre se dit inscriptible jusqu'a son 1er controle (60 s) ; un passage isole ne doit pas
    relancer un SMS a chaque redeploiement."""

    COOLDOWN = 1800

    def _sent(self, passes):
        """passes : (instant, aucun backend inscriptible). Renvoie les instants des SMS."""
        last, streak, sent = 0, 0, []
        for now, down in passes:
            send, last, streak = _mh.sms_alert_step(down, last, streak, now, self.COOLDOWN)
            if send:
                sent.append(now)
        return sent

    def test_all_down_sends_sms(self):
        assert self._sent([(10_000, True)]) == [10_000]

    def test_never_down_never_sends(self):
        assert self._sent([(10_000, False), (10_300, False)]) == []

    def test_cooldown_is_strict(self):
        assert self._sent([(10_000, True), (11_800, True), (11_801, True)]) == [10_000, 11_801]

    def test_one_writable_pass_does_not_rearm_the_cooldown(self):
        # Backend redemarre pendant l'episode : inscriptible par defaut le temps de son 1er controle.
        assert self._sent([(10_000, True), (10_300, False), (10_600, True)]) == [10_000]

    def test_two_writable_passes_rearm_the_cooldown(self):
        assert self._sent([(10_000, True), (10_300, False), (10_600, False), (10_900, True)]) == [10_000, 10_900]

    def test_a_down_pass_restarts_the_streak(self):
        passes = [(10_000, True), (10_300, False), (10_600, True), (10_900, False), (11_200, True)]
        assert self._sent(passes) == [10_000]


class TestModemSearchStep:
    """INV-183 : recherche du modem toutes les 15 s. Absent (aucun port SIMCom) -> attente sans
    sortie ; present et repond -> utilise ; present mais muet 2 recherches de suite -> sortie
    (INV-126, relance comptee par le watchdog INV-146). Alarm-1 sans modem, 2026-11-05 : la gateway
    sortait toutes les 10 s jusqu'a `failed`, et son contact sec n'etait jamais lu."""

    def _run(self, scans):
        """scans : (sur l'USB, repond a AT) par recherche. Renvoie les actions."""
        mute, actions = 0, []
        for on_usb, answered in scans:
            action, mute = _mh.modem_search_step(on_usb, answered, mute)
            actions.append(action)
        return actions

    def test_absent_modem_waits_forever(self):
        assert self._run([(False, False)] * 50) == ["attendre"] * 50

    def test_answering_modem_is_used(self):
        assert self._run([(True, True)]) == ["utiliser"]

    def test_mute_once_waits_then_mute_again_exits(self):
        assert _mh.MUTE_SCANS_BEFORE_EXIT == 2
        assert self._run([(True, False), (True, False)]) == ["attendre", "sortir"]

    def test_hot_plug_booting_modem_is_used_once_it_answers(self):
        assert self._run([(False, False), (False, False), (True, False), (True, True)]) == \
            ["attendre", "attendre", "attendre", "utiliser"]

    def test_mute_count_restarts_when_the_modem_leaves_the_usb(self):
        assert self._run([(True, False), (False, False), (True, False)]) == ["attendre"] * 3

    def test_rescan_period_is_15_s(self):
        assert _mh.MODEM_RESCAN_SECONDS == 15


class TestRepeatLogDue:
    """INV-183 (revue F5) : une meme erreur HTTP repetee (401 toutes les 5 s) n'est journalisee
    qu'une fois par 10 min."""

    def test_interval_is_10_min(self):
        assert _mh.LOG_REPEAT_SECONDS == 600

    def test_first_occurrence_is_logged(self):
        assert _mh.repeat_log_due(None, 1000.0) is True

    def test_repeat_within_10_min_is_silent(self):
        assert _mh.repeat_log_due(1000.0, 1599.9) is False

    def test_after_10_min_it_is_logged_again(self):
        assert _mh.repeat_log_due(1000.0, 1600.0) is True
