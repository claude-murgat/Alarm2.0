"""
Tier 2 integration test : INV-203 — l'onglet du navigateur porte l'icone de l'APK.

La page web (GET /) declare un <link rel="icon"> SVG en ligne (base64) qui reprend les traces et les
couleurs de l'icone de lancement Android (vecteur ic_launcher_foreground + fond ic_launcher_background).
"""
import base64
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

RES = Path(__file__).resolve().parents[2] / "android" / "app" / "src" / "main" / "res"
ANDROID = "{http://schemas.android.com/apk/res/android}"


def _favicon_svg(client) -> str:
    html = client.get("/").text
    links = re.findall(r'<link\s+rel="icon"[^>]*>', html)
    assert len(links) == 1, f"un seul <link rel=\"icon\"> attendu, trouve : {links}"
    assert 'type="image/svg+xml"' in links[0]
    m = re.search(r'href="data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)"', links[0])
    assert m, f"href attendu en data:image/svg+xml;base64 : {links[0][:120]}"
    return base64.b64decode(m.group(1)).decode("utf-8")


def _android_icon():
    root = ET.parse(RES / "drawable" / "ic_launcher_foreground.xml").getroot()
    paths, colors = [], set()
    for el in root.iter():
        if el.get(ANDROID + "pathData"):
            paths.append(el.get(ANDROID + "pathData"))
        for attr in ("fillColor", "strokeColor"):
            if el.get(ANDROID + attr):
                colors.add(el.get(ANDROID + attr).upper())
    bg = re.search(r'name="ic_launcher_background">(#[0-9A-Fa-f]{6})<',
                   (RES / "values" / "ic_launcher_background.xml").read_text()).group(1).upper()
    return paths, colors, bg


def test_favicon_is_the_apk_launcher_icon(client):
    svg = _favicon_svg(client)
    root = ET.fromstring(svg)  # SVG bien forme
    assert root.get("viewBox") == "18 18 72 72"
    svg_paths = [el.get("d") for el in root.iter() if el.get("d")]
    svg_colors = {c.upper() for el in root.iter() for c in (el.get("fill"), el.get("stroke")) if c and c.startswith("#")}
    paths, colors, bg = _android_icon()
    assert paths, "vecteur Android sans pathData ?"
    missing = [p for p in paths if p not in svg_paths]
    assert not missing, f"traces de l'APK absents du favicon : {missing}"
    assert colors <= svg_colors, f"couleurs de l'APK absentes du favicon : {colors - svg_colors}"
    assert bg in svg_colors, f"fond {bg} de l'APK absent du favicon"
