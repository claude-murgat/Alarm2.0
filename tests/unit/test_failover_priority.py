"""INV-205 : leader Patroni de preference sur OVH (node1), par le tag Patroni `failover_priority`.

Patroni 4.1.5 ne lit aucun tag dans l'environnement : le `command` du service `patroni` (docker-compose.yml)
ecrit /tmp/patroni.yml = /etc/patroni/patroni.yml + `tags: {failover_priority: N}` (N = PATRONI_FAILOVER_PRIORITY
du .env.prod.nodeN, defaut 1) et lance Patroni sur ce fichier. Le test lance ce vrai `command` par `sh`,
interpole comme compose (`${VAR:-defaut}`), chemins du conteneur rediriges (depot, tmp_path), faux `patroni`.
"""
import os
import pathlib
import re
import subprocess

import pytest
import yaml

# no_mutation : lance une commande shell, sans toucher backend/app/logic.
pytestmark = [pytest.mark.unit, pytest.mark.no_mutation]

REPO = pathlib.Path(__file__).resolve().parents[2]
BASE = REPO / "patroni" / "patroni.yml"


def env_of(node):
    return dict(l.split("=", 1) for l in (REPO / f".env.prod.node{node}").read_text().splitlines()
                if "=" in l and not l.startswith("#"))


def start_patroni(tmp_path, node):
    """Le `command` du service patroni pour nodeN : (configuration ecrite, arguments recus par patroni)."""
    cmd = yaml.safe_load((REPO / "docker-compose.yml").read_text())["services"]["patroni"]["command"]
    env = env_of(node)
    # Interpolation de compose : ${VAR:-defaut} = defaut si VAR est absente ou vide.
    cmd = [re.sub(r"\$\{(\w+):-([^}]*)\}", lambda m: env.get(m[1]) or m[2], a)
           .replace("/etc/patroni/patroni.yml", str(BASE)).replace("/tmp/patroni.yml", str(tmp_path / "patroni.yml"))
           for a in cmd]
    (tmp_path / "bin").mkdir()
    fake = tmp_path / "bin" / "patroni"
    fake.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/argv"\n')
    fake.chmod(0o755)
    subprocess.run(cmd, env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
                   check=True, timeout=10)
    return yaml.safe_load((tmp_path / "patroni.yml").read_text()), (tmp_path / "argv").read_text().split()


@pytest.mark.parametrize("node", [1, 2, 3, 4, 5])
def test_patroni_starts_with_the_failover_priority_of_its_node(tmp_path, node):
    """node1 (OVH) a 2, les 4 autres 1 (defaut de Patroni ; 0 voudrait dire jamais promu). node6/node7 (onsite-1/2)
    retires le jour du demenagement (INV-090)."""
    config, argv = start_patroni(tmp_path, node)
    assert config.pop("tags") == {"failover_priority": 2 if node == 1 else 1}
    assert config == yaml.safe_load(BASE.read_text())  # le reste de patroni.yml, inchange
    assert argv == [str(tmp_path / "patroni.yml")]
