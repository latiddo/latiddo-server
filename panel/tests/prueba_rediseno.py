"""Rediseño visual: estructura (resumen arriba, editables en medio, Avanzado plegable abajo), colores por
tarjeta con contraste AA, coral solo en logo y «Guardar y aplicar», y el badge de Voz (Nube con EdgeTTS,
Local con Piper). Contenedor desechable, sin red, config real :ro (se copia a un temporal)."""

import base64
import copy
import hashlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

TMP = Path(tempfile.mkdtemp())
shutil.copy2("/srv/xiaozhi-data/.config.yaml", TMP / ".config.yaml")
sal = "00" * 16
os.environ.update({"LATIDDO_CONFIG": str(TMP / ".config.yaml"), "LATIDDO_USUARIO": "u", "LATIDDO_CLAVE_HASH":
                   f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()})

from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "no hay GPU NVIDIA (sin /dev/nvidia*)"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
AUTH = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
CFG = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))

FALLOS, N = [], 0


def tapar_detalle(detalle):
    """Las líneas de FALLO nunca imprimen una clave (ni real ni de prueba): solo su prefijo."""
    import re as _re
    return _re.sub(r"\b(gsk_|sk-|xai-)[A-Za-z0-9_\-]{6,}", r"\1<clave>", str(detalle))


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {tapar_detalle(detalle)}" if detalle and not cond else ""))


def pagina(cfg) -> str:
    (TMP / ".config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    r = TestClient(web.app).get("/", headers=AUTH)
    assert r.status_code == 200, r.status_code
    return r.text


def resumen(html: str) -> list:
    """[(etiqueta, badge, valor, linea1, linea2, href)] de la fila de arriba."""
    nav = re.search(r'<nav class="resumen".*?</nav>', html, re.S).group(0)
    out = []
    for href, a in re.findall(r'<a class="res[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', nav, re.S):
        et = re.search(r'<span class="et">(.*?)<span class=\'badge (\w+)\'>([^<]*)</span>', a, re.S)
        datos = re.findall(r'<span class="dato mono"[^>]*>([^<]*)</span>', a)
        val = re.search(r'<span class="val"[^>]*>([^<]*)</span>', a)
        out.append((re.sub(r"<[^>]+>", "", et.group(1)), et.group(3), val.group(1) if val else "", *datos, href))
    return out


print("1. Bug: badge de Voz")
con_edge = copy.deepcopy(CFG); con_edge["selected_module"]["TTS"] = "EdgeTTS"
con_piper = copy.deepcopy(CFG); con_piper["selected_module"]["TTS"] = "OpenAITTS"
se, sp = web.build_summary(con_edge), web.build_summary(con_piper)
caso("EdgeTTS => Voz «nube» (antes «off» = «—»)", se["voz"]["donde"] == ("nube", "Microsoft"), str(se["voz"]["donde"]))
caso("Piper => Voz «local»", sp["voz"]["donde"][0] == "local", str(sp["voz"]["donde"]))
caso("La fila Voz de la pila coincide con la tarjeta", [r["donde"] for r in se["pila"] if r["funcion"] == "Voz (TTS)"] == [se["voz"]["donde"]])

print("2. Página con EdgeTTS (estructura)")
html = pagina(con_edge)
res = resumen(html)
caso("ARRIBA: una fila con 4 tarjetas Cerebro, Voz, Oído, Memoria", [r[0] for r in res] == ["Cerebro", "Voz", "Oído", "Memoria"], str([r[0] for r in res]))
caso("Cada tarjeta: badge Local/Nube/Off (nunca «—»), valor y 2 líneas", all(r[1] in ("Local", "Nube", "Off") and r[2] and len(r) == 6 and r[3] and r[4] for r in res), str(res))
caso("Voz con EdgeTTS: badge «Nube»", res[1][1] == "Nube", res[1][1])
caso("Cerebro: valor = modelo y clave enmascarada", res[0][2] == se["cerebro"]["modelo"] and ("****" in res[0][4] or "conexión" in res[0][4]), str(res[0]))
ids = set(re.findall(r'id="([^"]+)"', html))
caso("Cada tarjeta del resumen lleva a una sección que existe", all(r[5].startswith("#") and r[5][1:] in ids for r in res), str([r[5] for r in res]))
caso("Destinos: cada tarjeta del resumen a su editable (Oído ya tiene la suya)", [r[5] for r in res] == ["#sec-cerebro", "#sec-voz", "#sec-oido", "#sec-memoria"])
caso("Tiempo ya no está en el resumen", "Tiempo" not in re.search(r'<nav class="resumen".*?</nav>', html, re.S).group(0))
caso("Sin la rejilla antigua de tarjetas de solo lectura", 'class="grid"' not in html and "Editar · se aplica" not in html)

ini_av = html.index('<details class="avanzado')
editables = re.findall(r'<section class="card [^"]*" id="(sec-[a-z]+)"', html[:ini_av])
caso("MEDIO: Conectar, Personalidad, Tiempo, Voz, Cerebro, Oído, Memoria, Música (en ese orden, fuera de Avanzado)",
     editables == ["sec-conectar", "sec-personalidad", "sec-tiempo", "sec-voz", "sec-cerebro", "sec-oido", "sec-memoria", "sec-musica"], str(editables))
av = html[ini_av:html.index("</details>", ini_av)]
caso("ABAJO: Avanzado plegable y CERRADO por defecto", re.match(r'<details class="avanzado k-gris" id="avanzado">', av) is not None and " open" not in av[:80])
caso("Avanzado contiene Extensions, Escucha (VAD), Historial, Local (Ollama) + hardware, Estado y Acerca de",
     re.findall(r'id="(sec-[a-z]+)"', av) == ["sec-extensions", "sec-vad", "sec-historial", "sec-clave", "sec-local", "sec-estado", "sec-acerca"] and 'id="local"' in av and 'class="equipo"' in av)
av_sin_vad = av[:av.index('id="sec-vad"')] + av[av.index('id="sec-local"'):]
caso("En Avanzado, los únicos formularios son Escucha (VAD) y Cambiar contraseña; el resto, sin botones activos",
     "<form" not in av_sin_vad and "<input" not in av_sin_vad and all("disabled" in b for b in re.findall(r"<button[^>]*>", av_sin_vad))
     and av.count("<form") == 2 and 'id="clave-form"' in av[av.index('id="sec-clave"'):av.index('id="sec-local"')])
for campo in ("prompt", "ciudad", "motor", "voz", "velocidad"):
    caso(f"Campo «{campo}» asociado al formulario editar", re.search(rf'<(?:textarea|input|select)[^>]*id="{campo}"[^>]*form="editar"', html) is not None)
gs = re.findall(r"<button([^>]*)>Guardar y aplicar</button>", html)
caso("8 «Guardar y aplicar» (Personalidad, Tiempo, Voz, Cerebro, Oído, Memoria, Música, Escucha), todos con clase aplicar",
     len(gs) == 8 and all('class="aplicar"' in g for g in gs), str(gs))
caso("Los 3 del formulario editar con su tarjeta", re.findall(r'data-guardar="(\w+)"', html) == ["personalidad", "tiempo", "voz"])

print("3. Colores, coral y contraste")
css = web.CSS
caso("Tarjetas con borde COMPLETO de 1 px en su color y esquinas redondeadas",
     re.search(r"\.card\{[^}]*border:1px solid var\(--c,[^}]*border-radius:12px", css) is not None
     and "border-left" not in css and "border-right" not in css)
caso("Cada tarjeta lleva su clase de color", all(re.search(rf'<section class="card (k-\w+)[^"]*" id="{i}"', html) for i in
                                                  ["sec-personalidad", "sec-tiempo", "sec-voz", "sec-cerebro", "sec-oido", "sec-memoria", "sec-musica", "sec-extensions", "sec-vad", "sec-local", "sec-estado"]))
ESPERADO = {"pers": "#b0a9ec", "tiempo": "#5dcaa5", "voz": "#ef9f27", "cerebro": "#85b7eb", "mem": "#97c459", "musica": "#ed93b1", "oido": "#d9c24a", "gris": "#9aa0ad"}
oscuro = re.search(r":root\{(.*?)\}", css, re.S).group(1)
claro = re.search(r":root\[data-tema=claro\]\{(.*?)\}", css, re.S).group(1)
caso("Colores pedidos en el tema oscuro", all(f"--c-{k}:{v}" in oscuro for k, v in ESPERADO.items()))
caso("Título/icono en el color de la tarjeta", re.search(r"\.card h2\{[^}]*color:var\(--c", css) is not None
     and ".ico{" in css and "stroke:currentColor" in css)
usos = [ln.strip() for ln in css.splitlines() if "var(--coral" in ln]
caso("Coral SOLO en el logo y en button.aplicar", usos and all(u.startswith((".logo", "button.aplicar")) for u in usos), str(usos))
caso("Sin el coral antiguo como color de texto o borde (accent)", "--accent" not in css and "--borde-edit" not in css)


def lum(h):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contraste(a, b):
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def var(bloque, n):
    h = re.search(rf"--{n}:#([0-9a-f]{{6}}|[0-9a-f]{{3}})\b", bloque, re.I).group(1).lower()
    return "#" + (h if len(h) == 6 else "".join(c * 2 for c in h))


peor = min(contraste(var(t, f"c-{k}"), var(t, fondo)) for t in (oscuro, claro) for k in ESPERADO for fondo in ("card", "bg", "campo"))
caso("Contraste AA (>= 4,5:1) de los 8 colores en oscuro y claro, sobre tarjeta, fondo y campo", peor >= 4.5, f"{peor:.2f}")
caso("Botón «Guardar y aplicar»: texto blanco sobre coral >= 4,5:1", contraste(var(oscuro, "coral-btn"), "#ffffff") >= 4.5
     and contraste(var(oscuro, "coral-hover"), "#ffffff") >= 4.5)
_amb_o, _amb_c = contraste(var(oscuro, "ambar"), var(oscuro, "card")), contraste(var(claro, "ambar"), var(claro, "card"))
_h = lambda c: __import__("colorsys").rgb_to_hls(*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))[0] * 360  # noqa: E731
caso(f"Marca: ámbar #E69500 (el del corazón) en oscuro, >= 4,5:1 ({_amb_o:.1f}:1)", var(oscuro, "ambar") == "#e69500" and _amb_o >= 4.5)
caso(f"Marca en claro: variante más oscura del mismo tono, >= 3:1 sobre la cabecera ({_amb_c:.1f}:1) y sobre el fondo "
     f"({contraste(var(claro, 'ambar'), var(claro, 'bg')):.1f}:1)", var(claro, "ambar") == "#b87700" and _amb_c >= 3
     and contraste(var(claro, "ambar"), var(claro, "bg")) >= 3 and abs(_h(var(claro, "ambar")) - _h(var(oscuro, "ambar"))) < 1)
caso("Pantallas estrechas: resumen en 2x2", re.search(r"@media \(max-width:820px\)\{\.resumen\{grid-template-columns:repeat\(2,", css) is not None)

print("4. Página con Piper")
hp = pagina(con_piper)
rp = resumen(hp)
caso("Voz con Piper: badge «Local» y velocidad en la 2.ª línea", rp[1][1] == "Local" and "velocidad" in rp[1][4], str(rp[1]))

print("5. Seguridad")
secretos = []


def recoger(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if web.SECRET_KEY_RE.search(str(k)) and isinstance(v, str) and len(v.strip()) >= 12 and v.isascii():
                secretos.append(v.strip())
            recoger(v)
    elif isinstance(o, list):
        for v in o:
            recoger(v)


recoger(CFG)
caso(f"Ninguna de las {len(secretos)} claves del config aparece en la página", secretos and not any(s in html or s in hp for s in secretos))


print("Favicon (el corazón del portal del robot)")
import io  # noqa: E402
import struct as _st  # noqa: E402
cl = TestClient(web.app)
caso("<head> enlaza ico, png 32, svg y apple-touch-icon", all(x in html for x in (
     '<link rel="icon" href="/favicon.ico"', '<link rel="icon" href="/favicon-32.png" type="image/png" sizes="32x32">',
     '<link rel="icon" href="/favicon.svg" type="image/svg+xml">', '<link rel="apple-touch-icon" href="/apple-touch-icon.png">')))
for ruta, tipo in (("/favicon.svg", "image/svg+xml"), ("/favicon.ico", "image/x-icon"), ("/favicon-32.png", "image/png"),
                   ("/apple-touch-icon.png", "image/png")):
    r = cl.get(ruta)  # SIN contraseña
    caso(f"{ruta}: 200 sin contraseña, {tipo}, caché de un día", r.status_code == 200 and r.headers["content-type"].startswith(tipo)
         and r.headers["cache-control"] == "public, max-age=86400" and r.headers["x-content-type-options"] == "nosniff", (r.status_code, dict(r.headers)))
svg = cl.get("/favicon.svg").text
caso("SVG con la marca: borde ámbar #E69500, relleno #0c0e1a, ojos #7df0ff; sin scripts ni enlaces",
     "stroke='#E69500'" in svg and "fill='#0c0e1a'" in svg and svg.count("fill='#7df0ff'") == 2
     and not any(x in svg.lower() for x in ("<script", "href", "onload")))
png = cl.get("/favicon-32.png").content
caso("PNG de respaldo de 32×32", png[:8] == b"\x89PNG\r\n\x1a\n" and _st.unpack(">II", png[16:24]) == (32, 32))
ico = cl.get("/favicon.ico").content
n_ico = _st.unpack("<HHH", ico[:6])
caso("ICO con 16, 32 y 48 px", n_ico[:2] == (0, 1) and sorted((ico[6 + 16 * i] or 256) for i in range(n_ico[2])) == [16, 32, 48])
at = cl.get("/apple-touch-icon.png").content
caso("apple-touch-icon de 180×180", at[:8] == b"\x89PNG\r\n\x1a\n" and _st.unpack(">II", at[16:24]) == (180, 180))
caso("El resto sigue pidiendo contraseña (/, /api/oido, /favicon.svgx) y con no-store",
     cl.get("/").status_code == 401 and cl.get("/api/oido").status_code == 401 and cl.get("/favicon.svgx").status_code == 401
     and TestClient(web.app).get("/", headers=AUTH).headers["cache-control"] == "no-store")
caso("Las rutas de icono no aceptan parámetros raros (?r=...) => mismo icono", cl.get("/favicon.svg?r=/salud").text == svg)

print("Marca de la cabecera")
_pag = pagina(con_edge)
_cab = re.search(r"<header>.*?</header>", _pag, re.S).group(0)
caso("Cabecera: el corazón de Latiddo (el SVG del favicon) en lugar del cuadrado con la «L»",
     '<img class="logo" src="/favicon.svg" alt="" width="34" height="34">' in _cab and '<div class="logo">L</div>' not in _pag)
caso("«Latiddo.» con la doble «dd» y el punto en ámbar, y «· Panel» en gris suave",
     '<h1 class="marca">Lati<span class="amb">dd</span>o<span class="amb">.</span> <span class="sub">· Panel</span></h1>' in _cab
     and "--ambar:#E69500;" in _pag and ".marca .amb{color:var(--ambar)}" in _pag and ".marca .sub{color:var(--muted);font-weight:400}" in _pag)
caso("El coral queda SOLO para «Guardar y aplicar» (sin --coral ni logo coral)", "--coral:" not in _pag and "var(--coral)" not in _pag
     and "button.aplicar{background:var(--coral-btn)" in _pag)
caso("Móvil: los botones de la cabecera no se parten y «Editable» se oculta en pantallas muy estrechas",
     "header .ro,#tema{white-space:nowrap;flex:none}" in _pag and "@media (max-width:360px){header .ro{display:none}" in _pag)
caso("El corazón de la cabecera es el mismo SVG que sirve /favicon.svg", cl.get("/favicon.svg").status_code == 200
     and cl.get("/favicon.svg").headers["content-type"].startswith("image/svg+xml"))

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
