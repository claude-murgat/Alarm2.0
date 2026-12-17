"""INV-186 : conformite d'une machine sur site au standard (docs/STANDARD_MACHINE.md), chaque jour.

2026-11-06 : 4 OptiPlex 9020M avec 3 versions de BIOS, Secure Boot sur une seule, alarm-2 qui ne
redemarrait pas seule (Boot List Option Legacy). Le vrai script tourne contre un faux /sys et /etc
(ALARM_ROOT) et de fausses commandes (PATH), avec le vrai infra/onsite/standard.env.
INV-188 : configuration dynamique Patroni (faux curl) sans archive_timeout inutile.
INV-199 : wg1 vers la facade publique (VPS 51.77.222.190), sans regle ufw en entree.
Renumerotation du 2026-12-18 (INV-204) : alarm-1..4 = node2..node5 / 10.99.0.2..5, pair WireGuard OVH (node1),
cle STD_OVH_PUBKEY, controle wg0_ovh.
"""
import json
import os
import pathlib
import re
import subprocess
import time

import pytest

# no_mutation : lance le vrai script bash, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "alarm-node-check.sh"
STANDARD = REPO / "infra" / "onsite" / "standard.env"
OVH = "GDN64aY60tBSWKN4qA6GBd/JhistmDP2oF1qN0Xj9gw="  # cle WireGuard d'OVH (node1), infra/onsite/peers.md
FACADE = "EO723NGhs9D1ZR7xPTVNUl+ZLAYYKxoQPNmXzuOWdz8="  # VPS facade (infra/onsite/peers.md)
SECUREBOOT = "sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
KEY = "cle-passerelle-de-test-ne-doit-pas-sortir"

EFI_OK = ("BootCurrent: 0001\nTimeout: 0 seconds\nBootOrder: 0001,0002\n"
          "Boot0001* debian\tHD(1,GPT,0c5e1d2a-0000-4000-8000-000000000001,0x800,0x1e8000)/File(\\EFI\\debian\\shimx64.efi)\n"
          "Boot0002* UEFI: IP4 Intel(R) Ethernet Connection I217-LM\tPciRoot(0x0)/Pci(0x19,0x0)/MAC(f8bc12000000,0)/IPv4(0.0.0.0)\n")
FAKES = {
    "id": 'echo "${FAKE_UID:-0}"',
    "hostname": 'cat "$H/hostname"',
    "efibootmgr": 'cat "$H/efibootmgr"',
    "dpkg": '[ "$1" = --audit ] && cat "$H/dpkg_audit"',
    "ufw": 'cat "$H/ufw"',
    "chronyc": 'cat "$H/chronyc"',
    "ip": 'cat "$H/ip_${@: -1}"',  # ip -4 -o addr show dev <interface> : ip_wg0, ip_wg1
    # INV-188 : API Patroni du membre local (GET :8008/config) ; exit 7 = connexion refusee
    "curl": '[ -f "$H/patroni_down" ] && exit 7; echo "$*" > "$H/curl_args"; cat "$H/patroni_config"',
    # wg show <interface> latest-handshakes : fichier wg (wg0) ou wg1
    "wg": 'f="$H/wg"; [ "$2" = wg1 ] && f="$H/wg1"; '
          '[ -f "${f}_down" ] && { echo "Unable to access interface: No such device" >&2; exit 1; }; cat "$f"',
    "systemctl": r'''case "$1" in
  show) cat "$H/watchdog" ;;
  is-enabled) cat "$H/enabled/$2" 2>/dev/null || echo enabled ;;
  is-active) cat "$H/active/$2" 2>/dev/null || echo active ;;
esac''',
}


def patroni_config(**params):
    """GET :8008/config de prod (2026-11-06, apres correction : archive_timeout 0)."""
    p = {"wal_level": "replica", "hot_standby": "on", "max_wal_senders": 10, "max_replication_slots": 10,
         "wal_keep_size": "128MB", "max_slot_wal_keep_size": "8GB",
         "archive_mode": "on", "archive_command": "true", "archive_timeout": 0}
    p.update(params)
    p = {k: v for k, v in p.items() if v is not None}
    return json.dumps({"ttl": 20, "loop_wait": 8, "retry_timeout": 7, "maximum_lag_on_failover": 1048576,
                       "postgresql": {"use_pg_rewind": True, "parameters": p}})


# Configuration dynamique trouvee en prod le 2026-11-06 : un segment WAL de 16 Mo force toutes les 10 s
INCIDENT = patroni_config(archive_timeout="10")


def write(p, content):
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.write_bytes if isinstance(content, bytes) else p.write_text)(content)


def handshake(age, key=OVH):
    return f"OtherPeerKeyxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx=\t0\n{key}\t{int(time.time()) - age}\n"


# `ufw status` d'une machine standard (10-harden.sh) : tout wg0, rien en entree sur wg1 (INV-199)
UFW_OK = ("Status: active\n\nTo                         Action      From\n--                         ------      ----\n"
          "22/tcp                     ALLOW       172.16.0.0/16\n8000/tcp                   ALLOW       172.16.0.0/16\n"
          "Anywhere on wg0            ALLOW       Anywhere\n51820/udp                  ALLOW       Anywhere\n"
          "Anywhere (v6) on wg0       ALLOW       Anywhere (v6)\n"
          "Anywhere                   ALLOW OUT   Anywhere on wg1\n")  # sortie : sans effet sur l'exposition
# ce qu'ajoutait `ufw allow in on wg1` (scripts/wg-facade-setup.sh jusqu'au 2026-11-24)
UFW_WG1 = UFW_OK + "Anywhere on wg1            ALLOW       Anywhere\nAnywhere (v6) on wg1       ALLOW       Anywhere (v6)\n"


@pytest.fixture
def h(tmp_path):
    """Une machine alarm-3 conforme au standard."""
    for name, body in FAKES.items():
        write(tmp_path / "bin" / name, f"#!/usr/bin/env bash\n{body}\n")
        (tmp_path / "bin" / name).chmod(0o755)
    r = tmp_path / "root"
    for f, v in (("sys_vendor", "Dell Inc."), ("product_name", "OptiPlex 9020M"), ("bios_version", "A19")):
        write(r / "sys/class/dmi/id" / f, v + "\n")
    write(r / SECUREBOOT, b"\x06\x00\x00\x00\x01")
    write(r / "etc/os-release", 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\n')
    write(r / "etc/resolv.conf", "nameserver 172.16.0.1\nnameserver 1.1.1.1\nnameserver 9.9.9.9\n")
    (r / "var/log/journal").mkdir(parents=True)
    write(r / "etc/alarm-gateway.env", f"DRY_CONTACT_SOURCE=host\nDRY_CONTACT_NORMAL_VALUE=0\n"
                                       f"GATEWAY_ID=alarm-3\nGATEWAY_KEY={KEY}\nGATEWAY_SITE=izeron\n")
    for f, v in (("hostname", "alarm-3\n"), ("efibootmgr", EFI_OK), ("dpkg_audit", ""), ("ufw", UFW_OK),
                 ("chronyc", "Reference ID    : 4D4D4D4D (ntp)\nStratum         : 3\nLeap status     : Normal\n"),
                 ("watchdog", "30s\n"), ("wg", handshake(30)), ("patroni_config", patroni_config()),
                 ("ip_wg0", "5: wg0    inet 10.99.0.4/24 scope global wg0\\       valid_lft forever\n"),
                 # INV-199 : alarm-3 = 10.200.0.9 sur la facade
                 ("ip_wg1", "6: wg1    inet 10.200.0.9/24 scope global wg1\\       valid_lft forever\n"),
                 ("wg1", handshake(30, FACADE)),
                 ("enabled/ModemManager", "masked\n")):
        write(tmp_path / f, v)
    return tmp_path


def run(h, *args, uid=0):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COV_CORE_")}
    env.update(H=str(h), PATH=f"{h / 'bin'}:{os.environ['PATH']}", ALARM_ROOT=str(h / "root"),
               ALARM_STANDARD_ENV=str(STANDARD), FAKE_UID=str(uid), LANG="fr_FR.UTF-8")
    p = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout.splitlines(), p.stdout + p.stderr


def checks(lines, status):
    return sorted(l.split()[1] for l in lines if l.split()[0] == status)


FAMILIES = {"modele", "bios", "demarrage", "entrees_legacy", "secure_boot", "premier_demarrage", "os",
            "dpkg_audit", "dns_secours", "ufw", "chrony", "watchdog", "journald", "modemmanager", "docker",
            "wg0", "wg0_ovh", "wg1", "wg1_facade", "wg1_ufw", "passerelle_cle", "passerelle_site", "passerelle_contact_sec", "patroni_archive"}


def test_conforming_machine_is_all_ok_and_never_prints_the_gateway_key(h):
    rc, lines, out = run(h)
    assert rc == 0, out
    assert all(re.match(r"^(OK|INFO) \S+ ", l) for l in lines), out
    assert FAMILIES <= set(checks(lines, "OK")), out
    units = re.search(r'STD_UNITS="([^"]+)"', STANDARD.read_text()).group(1).split()
    assert {f"unit:{u}" for u in units} <= set(checks(lines, "OK"))
    assert "unit:alarm-node-check.timer" in checks(lines, "OK")  # le controle se surveille lui-meme
    assert "unit:wg-quick@wg1" in checks(lines, "OK")  # INV-199 : wg1 remonte au redemarrage
    assert KEY not in out


def efi(h, text):
    (h / "efibootmgr").write_text(text)


DEVIATIONS = {
    # alarm-1 et alarm-2 le 2026-11-06 : BIOS A08 et A04
    "bios": (lambda h: write(h / "root/sys/class/dmi/id/bios_version", "A04\n"), ["bios"]),
    "modele": (lambda h: write(h / "root/sys/class/dmi/id/product_name", "OptiPlex 7020M\n"), ["modele"]),
    # Demarre en legacy : ni efivars ni NVRAM lisible
    "demarrage": (lambda h: (__import__("shutil").rmtree(h / "root/sys/firmware/efi"),
                             efi(h, "EFI variables are not supported on this system.\n")),
                  ["demarrage", "premier_demarrage", "secure_boot"]),
    # alarm-2 le 2026-11-06 : Boot List Option = Legacy
    "entrees_legacy": (lambda h: efi(h, EFI_OK + "Boot0003* Onboard NIC\tBBS(128,Onboard NIC,0x0)\n"),
                       ["entrees_legacy"]),
    "secure_boot": (lambda h: write(h / "root" / SECUREBOOT, b"\x06\x00\x00\x00\x00"), ["secure_boot"]),
    # alarm-2 le 2026-11-06 : entree « Windows Boot Manager » orpheline en tete
    "premier_demarrage": (lambda h: efi(h, EFI_OK.replace("BootOrder: 0001,0002", "BootOrder: 0000,0001")
                                        + "Boot0000* Windows Boot Manager\tHD(1,GPT,4077e54a-0000-4000-8000-000000000002,"
                                          "0x800,0x32000)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)\n"),
                          ["premier_demarrage"]),
    "os": (lambda h: write(h / "root/etc/os-release", 'ID=debian\nVERSION_ID="12"\n'), ["os"]),
    "dpkg_audit": (lambda h: write(h / "dpkg_audit", "The following packages are only half configured:\n grub-efi-amd64\n"),
                   ["dpkg_audit"]),
    # INV-181 : la box seule
    "dns_secours": (lambda h: write(h / "root/etc/resolv.conf", "nameserver 172.16.0.1\n"), ["dns_secours"]),
    "ufw": (lambda h: write(h / "ufw", "Status: inactive\n"), ["ufw"]),
    "chrony": (lambda h: write(h / "chronyc", "Leap status     : Not synchronised\n"), ["chrony"]),
    "watchdog": (lambda h: write(h / "watchdog", "0\n"), ["watchdog"]),
    "journald": (lambda h: (h / "root/var/log/journal").rmdir(), ["journald"]),
    "modemmanager": (lambda h: write(h / "enabled/ModemManager", "enabled\n"), ["modemmanager"]),
    "docker": (lambda h: write(h / "active/docker", "inactive\n"), ["docker"]),
    # adresse d'avant la renumerotation du 2026-12-18 (alarm-3 = .6) : KO
    "wg0_adresse": (lambda h: write(h / "ip_wg0", "5: wg0    inet 10.99.0.6/24 scope global wg0\n"), ["wg0"]),
    "wg0_vieille_poignee": (lambda h: write(h / "wg", handshake(900)), ["wg0_ovh"]),
    "wg0_jamais": (lambda h: write(h / "wg", f"{OVH}\t0\n"), ["wg0_ovh"]),
    "wg0_absent": (lambda h: (write(h / "ip_wg0", ""), write(h / "wg_down", "")), ["wg0", "wg0_ovh"]),
    # INV-199 : facade publique (wg1) ; .6 = onsite-2, pas alarm-3
    "wg1_adresse": (lambda h: write(h / "ip_wg1", "6: wg1    inet 10.200.0.6/24 scope global wg1\n"), ["wg1"]),
    "wg1_vieille_poignee": (lambda h: write(h / "wg1", handshake(900, FACADE)), ["wg1_facade"]),
    "wg1_jamais": (lambda h: write(h / "wg1", f"{FACADE}\t0\n"), ["wg1_facade"]),
    # poignee de main recente, mais avec un autre pair que le VPS
    "wg1_autre_pair": (lambda h: write(h / "wg1", handshake(30)), ["wg1_facade"]),
    "wg1_absent": (lambda h: (write(h / "ip_wg1", ""), write(h / "wg1_down", "")), ["wg1", "wg1_facade"]),
    "wg1_ufw": (lambda h: write(h / "ufw", UFW_WG1), ["wg1_ufw"]),
    "wg1_ufw_ssh": (lambda h: write(h / "ufw", UFW_OK + "22/tcp on wg1              ALLOW       Anywhere\n"),
                    ["wg1_ufw"]),
    "cle_par_defaut": (lambda h: write(h / "root/etc/alarm-gateway.env",
                                       "DRY_CONTACT_SOURCE=host\nGATEWAY_KEY=changeme-in-prod\nGATEWAY_SITE=izeron\n"),
                       ["passerelle_cle"]),
    "cle_absente": (lambda h: write(h / "root/etc/alarm-gateway.env", "DRY_CONTACT_SOURCE=host\nGATEWAY_SITE=izeron\n"),
                    ["passerelle_cle"]),
    # alarm-3 est « izeron » dans le plan (INV-182), meme physiquement a Beaufort
    "site": (lambda h: write(h / "root/etc/alarm-gateway.env",
                             f"DRY_CONTACT_SOURCE=host\nGATEWAY_KEY={KEY}\nGATEWAY_SITE=beaufort\n"),
             ["passerelle_site"]),
    "contact_sec": (lambda h: write(h / "root/etc/alarm-gateway.env",
                                    f"DRY_CONTACT_SOURCE=modem\nGATEWAY_KEY={KEY}\nGATEWAY_SITE=izeron\n"),
                    ["passerelle_contact_sec"]),
    "unit": (lambda h: write(h / "enabled/alarm-host-sync.timer", "disabled\n"), ["unit:alarm-host-sync.timer"]),
    # INV-188 : incident du 2026-11-06 (archive_timeout '10' et archive_command 'true')
    "patroni_archive_timeout": (lambda h: write(h / "patroni_config", INCIDENT), ["patroni_archive"]),
}


@pytest.mark.parametrize("name", DEVIATIONS)
def test_each_deviation_is_reported_ko_on_its_check_only(h, name):
    mutate, expected = DEVIATIONS[name]
    mutate(h)
    rc, lines, out = run(h)
    assert rc == 1, out
    assert checks(lines, "KO") == sorted(expected), out
    assert KEY not in out


def test_machine_outside_the_plan_is_not_checked(h):
    """onsite-1/onsite-2 (autre materiel, en retrait) et OVH : hors standard, pas de faux KO quotidiens."""
    (h / "hostname").write_text("onsite-1\n")
    (h / "root/sys/class/dmi/id/product_name").write_text("NC03U\n")
    rc, lines, out = run(h)
    assert rc == 0, out
    assert len(lines) == 1 and lines[0].startswith("INFO "), out


def test_refuses_to_run_without_root(h):
    rc, lines, out = run(h, uid=1000)
    assert rc == 2, out
    assert lines == []


def test_journal_mode_logs_ko_lines_at_warning_level(h):
    (h / "root/sys/class/dmi/id/bios_version").write_text("A08\n")
    rc, lines, out = run(h, "--journal")
    assert rc == 1, out
    assert [l for l in lines if l.startswith("<4>")] == [l for l in lines if l.startswith("<4>KO bios ")]
    assert len([l for l in lines if l.startswith("<4>")]) == 1
    assert all(l.startswith(("<6>OK ", "<6>INFO ", "<4>KO ")) for l in lines), out


def test_install_sh_installs_the_check_and_a_daily_timer():
    install = (REPO / "infra/onsite/install.sh").read_text()
    default = re.search(r'ALARM_STANDARD_ENV:-([^}]+)}', SCRIPT.read_text()).group(1)
    assert re.search(rf'standard\.env"? +{re.escape(default)} ', install)  # la ou le script le lit
    assert re.search(r'alarm-node-check\.sh"? +/usr/local/bin/alarm-node-check ', install)
    assert re.search(r"for u in [^\n]*alarm-node-check\.timer[^\n]*; do\n\s*systemctl enable --now", install)
    assert re.search(r"alarm-node-check\.service alarm-node-check\.timer", install)  # units copiees
    service = (REPO / "infra/onsite/systemd/alarm-node-check.service").read_text()
    timer = (REPO / "infra/onsite/systemd/alarm-node-check.timer").read_text()
    assert "ExecStart=/usr/local/bin/alarm-node-check --journal" in service
    assert re.search(r"^OnCalendar=", timer, re.M) and "Persistent=true" in timer


def test_patroni_config_is_read_from_the_local_member_on_its_wireguard_address(h):
    """INV-188 : le port 8008 est lie a ADVERTISE_HOST (IP WireGuard du plan), pas a 127.0.0.1."""
    run(h)
    args = (h / "curl_args").read_text()
    assert "http://10.99.0.4:8008/config" in args
    assert re.search(r"(--max-time|-m) ?\d", args), args  # Patroni muet : le controle ne bloque pas


@pytest.mark.parametrize("command,timeout", [("", 60), ("/bin/true", "10s"), (":", "1min")])
def test_forced_wal_switch_without_real_archiving_is_ko(h, command, timeout):
    """INV-188 : archive_timeout non nul et archive_command sans effet."""
    write(h / "patroni_config", patroni_config(archive_command=command, archive_timeout=timeout))
    rc, lines, out = run(h)
    assert rc == 1, out
    assert checks(lines, "KO") == ["patroni_archive"], out


@pytest.mark.parametrize("params", [
    {"archive_command": "pgbackrest --stanza=alarm archive-push %p", "archive_timeout": 60},  # sauvegardes futures
    {"archive_timeout": None},  # absent = 0
    {"archive_timeout": "0"},
])
def test_archive_timeout_zero_or_real_archiving_is_ok(h, params):
    write(h / "patroni_config", patroni_config(**params))
    rc, lines, out = run(h)
    assert rc == 0, out
    assert "patroni_archive" in checks(lines, "OK"), out


def alarm1(h):
    """alarm-1 (node2, Beaufort) : la machine qui recoit d'OVH la copie des sauvegardes de la base (INV-191)."""
    (h / "hostname").write_text("alarm-1\n")
    write(h / "ip_wg0", "5: wg0    inet 10.99.0.2/24 scope global wg0\n")
    write(h / "ip_wg1", "6: wg1    inet 10.200.0.7/24 scope global wg1\n")
    write(h / "root/etc/alarm-gateway.env", f"DRY_CONTACT_SOURCE=host\nGATEWAY_KEY={KEY}\nGATEWAY_SITE=beaufort\n")
    d = h / "root/var/lib/alarm/db-backup"
    d.mkdir(parents=True)
    return d


def received(d, name, hours_ago):
    write(d / name, "PGDMP")
    t = time.time() - hours_ago * 3600
    os.utime(d / name, (t, t))


@pytest.mark.parametrize("copies,status", [
    ({"alarm_db-20261109T031502Z-node3.dump": 3, "alarm_db-20261107T030940Z-node3.dump": 51}, "OK"),
    # OVH n'a rien envoye la nuit derniere ; une copie en cours (temporaire) ne compte pas
    ({"alarm_db-20261108T032211Z-node3.dump": 27, ".alarm_db-20261109T031502Z-node3.dump.tmp": 0}, "KO"),
    ({}, "KO"),
], ids=["recente", "plus_de_26h", "aucune"])
def test_db_backup_copy_on_alarm1_received_less_than_26_hours_ago(h, copies, status):
    """INV-191 : temoin independant d'OVH (arrete, timer desactive : aucun email)."""
    d = alarm1(h)
    for name, hours in copies.items():
        received(d, name, hours)
    rc, lines, out = run(h)
    assert "sauvegarde_base" in checks(lines, status), out
    assert checks(lines, "KO") == (["sauvegarde_base"] if status == "KO" else []), out
    assert rc == (1 if status == "KO" else 0), out


def test_db_backup_copy_checked_only_on_the_machine_that_receives_it(h):
    rc, lines, out = run(h)  # alarm-3
    assert rc == 0, out
    assert "sauvegarde_base" not in [l.split()[1] for l in lines], out


def test_db_backup_copy_same_machine_and_dir_in_standard_env_install_sh_and_backup_script():
    std = STANDARD.read_text()
    node = re.search(r"^STD_DB_BACKUP_COPY_NODE=(\S+)$", std, re.M).group(1)
    copy_dir = re.search(r"^STD_DB_BACKUP_DIR=(\S+)$", std, re.M).group(1)
    ip = re.search(rf"=({node}):([\d.]+):", std).group(2)
    backup = (REPO / "scripts/alarm-db-backup.sh").read_text()
    assert f'COPY_IP="${{COPY_IP:-{ip}}}"' in backup
    assert f'COPY_DIR="${{COPY_DIR:-{copy_dir}}}"' in backup
    assert re.search(rf"install -d -m ?0?700 -o alarm -g alarm {re.escape(copy_dir)}\b",
                     (REPO / "infra/onsite/install.sh").read_text())


@pytest.mark.parametrize("broken", ["down", "garbage"])
def test_unreachable_patroni_is_info_not_ko(h, broken):
    """INV-188 : Patroni arrete ou machine pas encore dans le cluster : pas de faux KO."""
    if broken == "down":
        write(h / "patroni_down", "")
    else:
        write(h / "patroni_config", "<html>Bad Gateway</html>")
    rc, lines, out = run(h)
    assert rc == 0, out
    assert "patroni_archive" in checks(lines, "INFO"), out
    assert "patroni_archive" not in checks(lines, "OK") + checks(lines, "KO"), out


def std_var(name):
    return re.search(rf'^{name}="?([^"\n]*)"?$', STANDARD.read_text(), re.M).group(1)


def test_facade_plan_gives_each_planned_machine_its_own_free_address():
    """INV-199 : .1 = VPS, .2-.4 = autres clients du VPS (supervision.*), .5/.6 = onsite-1/2, jamais reattribues."""
    machines = [e.split("=")[0] for e in std_var("STD_PLAN").split()]
    facade = dict(e.split("=") for e in std_var("STD_FACADE_PLAN").split())
    assert sorted(facade) == sorted(machines)
    assert (facade["alarm-1"], facade["alarm-4"]) == ("10.200.0.7", "10.200.0.10")  # posees en prod le 2026-11-24
    ips = list(facade.values())
    assert len(set(ips)) == len(ips), ips
    for ip in ips:
        net, last = ip.rsplit(".", 1)
        assert net == "10.200.0" and 7 <= int(last) <= 254, ip


def test_wg_facade_setup_uses_the_standard_vps_key_and_opens_nothing_in_ufw():
    """INV-199 : le VPS relaie entre tous ses clients ; `ufw allow in on wg1` leur ouvrait SSH."""
    setup = (REPO / "scripts/wg-facade-setup.sh").read_text()
    assert std_var("STD_FACADE_PUBKEY") == FACADE
    assert f'OVH_PUBKEY="{FACADE}"' in setup
    assert not re.search(r"^[^#\n]*\bufw\b[^#\n]*\ballow\b", setup, re.M), "regle ufw posee par wg-facade-setup.sh"


def test_standard_plan_node_n_is_wireguard_10_99_0_n():
    """INV-204 (renumerotation du 2026-12-18) : alarm-1..4 = node2..node5 / 10.99.0.2..5, sites inchanges ; copie
    des sauvegardes sur alarm-1 (node2) ; seul pair WireGuard : OVH (node1)."""
    assert std_var("STD_PLAN").split() == ["alarm-1=node2:10.99.0.2:beaufort", "alarm-2=node3:10.99.0.3:beaufort",
                                           "alarm-3=node4:10.99.0.4:izeron", "alarm-4=node5:10.99.0.5:izeron"]
    assert std_var("STD_DB_BACKUP_COPY_NODE") == "node2"
    assert (std_var("STD_OVH_PUBKEY"), std_var("STD_OVH_ENDPOINT")) == (OVH, "51.210.105.102:51820")
    assert "NODE3" not in STANDARD.read_text()
