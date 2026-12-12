"""Pruebas de la Música (concentración): tarjeta propia en el bloque central; Extensions solo la enlaza. Contenedor DESECHABLE, --network none, config real :ro (se
trabaja sobre copias). Docker SIMULADO: no se reinicia nada. El navegador envía {encendida, estilo, max_minutos} y, si
cambian, {emisoras}; la lectura real de 2 s con ffmpeg se prueba contra un servidor HTTP FALSO en 127.0.0.1 (sección D)."""

import base64
import copy
import difflib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import httpx
import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TEXTO_REAL = REAL.read_text(encoding="utf-8")
# Emisoras de las pruebas, una por estilo (tranquila, espacial, con_ritmo), y el nombre que muestra el panel.
URLS = ("https://tranquila.radio.example/stream", "https://espacial.radio.example/stream", "https://ritmo.radio.example/stream")
NOMBRES = ["tranquila.radio.example", "espacial.radio.example", "ritmo.radio.example"]
URL_T, URL_E, URL_R = URLS
# Base FIJA para que las pruebas no dependan del config real (lo que se haya guardado desde el panel, o una
# instalación nueva sin emisoras): su bloque plugins.musica_foco pasa a ser el de prueba (encendida, tranquila,
# 30 min) y, si faltan, se añaden las dos funciones tras get_weather en Intent.function_call.functions.
BLOQUE_PRUEBA = (f"    urls:\n      - {URL_T}      # tranquila\n      - {URL_E}   # espacial\n      - {URL_R}    # con_ritmo\n"
                 f"    estilos:   # estilo -> emisora (cada una tiene que estar en urls)\n"
                 f"      tranquila: {URL_T}\n      espacial: {URL_E}\n      con_ritmo: {URL_R}\n"
                 "    estilo_defecto: tranquila\n    max_minutos: 30\n")
TEXTO = re.sub(r"(\n  musica_foco:\n)(?:    [^\n]*\n)+", lambda m: m.group(1) + BLOQUE_PRUEBA, TEXTO_REAL, count=1)
_i = TEXTO.index("\n  function_call:\n")
if "      - poner_musica_concentracion\n" not in TEXTO[_i:]:
    _j = TEXTO.index("      - get_weather\n", _i) + len("      - get_weather\n")
    TEXTO = TEXTO[:_j] + "      - poner_musica_concentracion\n      - parar_musica\n" + TEXTO[_j:]
CFG = yaml.safe_load(TEXTO)
TMP = Path(tempfile.mkdtemp())


def base_a_tmp():
    (TMP / ".config.yaml").write_text(TEXTO, encoding="utf-8")


base_a_tmp()
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(TMP / ".config.yaml"),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import musica as mu  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

FALLOS, N = [], 0
FX = ("poner_musica_concentracion", "parar_musica")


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


def falla(f, *a):
    try:
        f(*a)
        return False
    except ErrorEdicion:
        return True


def cambios(a, b):
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


def fx(texto):
    return yaml.safe_load(texto)["Intent"]["function_call"]["functions"]


# =========================================================================== A. funciones puras
print("A. Lectura y edición acotada (sobre el texto real)")
er = mu.leer_musica(yaml.safe_load(TEXTO_REAL))
if er.get("ok"):
    caso("Config REAL: se lee, es editable y sus valores guardados son válidos",
         er["ok"] and not er["parcial"] and er["estilo"] in mu.ESTILOS and mu.MIN_MINUTOS <= er["max_minutos"] <= mu.MAX_MINUTOS, str(er))
    caso("…y guardar sus mismos valores no cambia ni un byte", mu.preparar(TEXTO_REAL, er["encendida"], er["estilo"], er["max_minutos"]) == TEXTO_REAL)
else:  # instalación nueva: el bloque está, pero sin emisoras
    caso("Config REAL sin emisoras: no editable", not er["ok"], str(er))
    caso("…y preparar lo rechaza", falla(mu.preparar, TEXTO_REAL, True, "tranquila", 30))
caso("Base de las pruebas = config real salvo el bloque musica_foco y, como mucho, las 2 funciones",
     all(re.match(r"^[+-](    (urls|estilos|estilo_defecto|max_minutos|#)|      |      - (poner_musica_concentracion|parar_musica)$)", l)
         for l in cambios(TEXTO_REAL, TEXTO)), "\n".join(cambios(TEXTO_REAL, TEXTO)))
est = mu.leer_musica(CFG)
caso("Config actual: editable, encendida, tranquila, 30 min, 3 emisoras",
     est["ok"] and est["encendida"] and not est["parcial"] and est["estilo"] == "tranquila" and est["max_minutos"] == 30
     and list(est["emisoras"]) == ["tranquila", "espacial", "con_ritmo"], str(est))
caso("Nombres de las emisoras: " + " / ".join(NOMBRES), [v["nombre"] for v in est["emisoras"].values()] == NOMBRES)
caso("Valores por defecto de una instalación nueva: encendida, tranquila, 30 min",
     mu.DEFECTOS == {"encendida": True, "estilo": "tranquila", "max_minutos": 30})
caso("Mismos valores = texto idéntico", mu.preparar(TEXTO, True, "tranquila", 30) == TEXTO)
FUERA = TEXTO.split("\n")

nuevo = mu.preparar(TEXTO, False, "tranquila", 30)
c = cambios(TEXTO, nuevo)
caso("Apagar: salen las 2 líneas de las funciones y entra musica_apagada [10]",
     sorted(c) == ["+      - musica_apagada", "-      - parar_musica", "-      - poner_musica_concentracion"], "\n".join(c))
caso("…el resto de funciones sigue igual y en orden", [f for f in fx(nuevo) if f != mu.APAGADA] == [f for f in fx(TEXTO) if f not in FX])
caso("…el bloque plugins.musica_foco (URLs incluidas) se queda", yaml.safe_load(nuevo)["plugins"]["musica_foco"] == CFG["plugins"]["musica_foco"])
caso("…y se lee como apagada", mu.leer_musica(yaml.safe_load(nuevo))["encendida"] is False)
caso("Encender de nuevo = texto original byte a byte", mu.preparar(nuevo, True, "tranquila", 30) == TEXTO)

for e in ("espacial", "con_ritmo"):
    n2 = mu.preparar(TEXTO, True, e, 30)
    c = cambios(TEXTO, n2)
    caso(f"Estilo {e}: cambia exactamente la línea de estilo_defecto", c == ["-    estilo_defecto: tranquila", f"+    estilo_defecto: {e}"], "\n".join(c))
n3 = mu.preparar(TEXTO, True, "tranquila", 45)
caso("Corte 45 min: cambia exactamente la línea de max_minutos", cambios(TEXTO, n3) == ["-    max_minutos: 30", "+    max_minutos: 45"])
caso("…y se relee como entero 45", yaml.safe_load(n3)["plugins"]["musica_foco"]["max_minutos"] == 45)
for m in (5, 120, "60", 90.0):
    caso(f"Corte {m!r} admitido", mu.leer_musica(yaml.safe_load(mu.preparar(TEXTO, True, "tranquila", m)))["max_minutos"] == int(float(m)))
for m in (4, 121, 0, -5, 30.5, "treinta", None, True, [30], "", "1e9"):
    caso(f"Corte {m!r} => ErrorEdicion", falla(mu.preparar, TEXTO, True, "tranquila", m))
for e in ("", "Tranquila", "rock", None, 3, ["espacial"], "tranquila; rm -rf"):
    caso(f"Estilo {e!r} => ErrorEdicion", falla(mu.preparar, TEXTO, True, e, 30))
for enc in ("si", 1, 0, None, "true"):
    caso(f"Interruptor {enc!r} (no booleano) => ErrorEdicion", falla(mu.preparar, TEXTO, enc, "tranquila", 30))

# claves ausentes: se insertan dentro del bloque; un config sin ellas se lee con los valores por defecto
sin = re.sub(r"\n    estilo_defecto: [^\n]*", "", TEXTO, count=1)
sin = re.sub(r"\n    max_minutos: [^\n]*", "", sin, count=1)
e2 = mu.leer_musica(yaml.safe_load(sin))
caso("Sin estilo_defecto ni max_minutos: se leen tranquila y 30 (los del plugin)", e2["estilo"] == "tranquila" and e2["max_minutos"] == 30)
n4 = mu.preparar(sin, True, "espacial", 20)
b4 = yaml.safe_load(n4)["plugins"]["musica_foco"]
caso("…y al guardar se añaden las 2 claves dentro de plugins.musica_foco",
     b4["estilo_defecto"] == "espacial" and b4["max_minutos"] == 20 and b4["urls"] == CFG["plugins"]["musica_foco"]["urls"]
     and cambios(sin, n4) == ["+    estilo_defecto: espacial", "+    max_minutos: 20"], "\n".join(cambios(sin, n4)))

# a medias: solo una de las dos funciones
media = TEXTO.replace("\n      - parar_musica", "", 1)
em = mu.leer_musica(yaml.safe_load(media))
caso("Solo una de las dos funciones => «a medias» (ni encendida)", em["parcial"] and not em["encendida"])
caso("…encender añade solo la que falta", fx(mu.preparar(media, True, "tranquila", 30)).count("parar_musica") == 1
     and fx(mu.preparar(media, True, "tranquila", 30)) == fx(TEXTO))
caso("…apagar quita la que queda", not any(f in fx(mu.preparar(media, False, "tranquila", 30)) for f in FX))

# apagada desde un config sin las funciones: encender las añade tras la última activa, sin tocar los comentados
apag = mu.preparar(TEXTO, False, "tranquila", 30)
caso("Los elementos comentados (# - …) de la lista no se tocan", all(l in apag for l in ("# - search_from_ragflow", "#- hass_state")))

# protecciones
otro = TEXTO.replace("\n  musica_foco:\n", "\n  musica_focus:\n", 1)
caso("Sin bloque plugins.musica_foco => no editable y preparar lo rechaza",
     not mu.leer_musica(yaml.safe_load(otro))["ok"] and falla(mu.preparar, otro, True, "tranquila", 30))
caso("…y leer dice «no instalada»", mu.leer_musica(yaml.safe_load(otro))["instalada"] is False)
sin_urls = re.sub(r"(\n  musica_foco:\n)", r"\1    urls_x: 1\n", TEXTO, count=1).replace("\n    urls:\n", "\n    urls_viejas:\n", 1)
caso("Bloque sin lista blanca (urls): encender un estilo sin emisora => rechazado", falla(mu.preparar, sin_urls, True, "tranquila", 30))
t_int = TEXTO.replace("  Intent: function_call", "  Intent: intent_llm", 1)
caso("Intent activo distinto de function_call => rechazado", "  Intent: intent_llm" in t_int and falla(mu.preparar, t_int, True, "tranquila", 30))
fuera = TEXTO.replace("      espacial: " + URL_E, "      espacial: https://evil.example/x.mp3", 1)
caso("Estilo cuya emisora NO está en la lista blanca => no se ofrece y no se puede elegir",
     "espacial" not in mu.leer_musica(yaml.safe_load(fuera))["emisoras"] and falla(mu.preparar, fuera, True, "espacial", 30))
# La lista Intent.function_call.functions del config real cambia (11/12: fuera change_role): los casos se construyen
# sustituyendo SOLO esa lista (bloque function_call), sin depender de qué otras funciones tenga.
_FC_RE = re.compile(r"(\n  function_call:\n(?:(?!\n  [A-Za-z]).)*?\n    functions:)\n((?:      (?:- [^\n]*|#[^\n]*)\n)+)", re.S)


def con_lista(texto, funciones=None, flujo=False):
    m = _FC_RE.search(texto)
    assert m, "no se encuentra Intent.function_call.functions"
    nueva = (f" [{', '.join(funciones)}]\n" if flujo else "\n" + "".join(f"      - {f}\n" for f in funciones))
    return texto[:m.start(1)] + m.group(1) + nueva + texto[m.end(2):]


solo_mus = con_lista(TEXTO, list(FX))
caso("Apagar con solo las funciones de la música => queda solo musica_apagada (la lista nunca se vacía)",
     fx(solo_mus) == list(FX) and fx(mu.preparar(solo_mus, False, "tranquila", 30)) == ["musica_apagada"])

# [10] música apagada: el robot dice una frase fija (función musica_apagada del plugin) en vez de improvisar
AP = "musica_apagada"
apagada = mu.preparar(TEXTO, False, "tranquila", 30)
caso("[10] Apagar añade musica_apagada una vez y quita las dos de la música",
     fx(apagada).count(AP) == 1 and not any(f in fx(apagada) for f in FX))
caso("[10] …y leer la da por apagada (ni encendida ni a medias)",
     not mu.leer_musica(yaml.safe_load(apagada))["encendida"] and not mu.leer_musica(yaml.safe_load(apagada))["parcial"])
caso("[10] Apagar dos veces no la repite", fx(mu.preparar(apagada, False, "tranquila", 30)).count(AP) == 1)
encendida_otra = mu.preparar(apagada, True, "tranquila", 30)
caso("[10] Encender quita musica_apagada y deja la lista como estaba", AP not in fx(encendida_otra) and fx(encendida_otra) == fx(TEXTO))
antigua = mu.preparar(TEXTO, False, "tranquila", 30).replace("\n      - musica_apagada", "", 1)
caso("[10] Config antigua apagada sin musica_apagada: se lee apagada y al guardar se añade",
     AP not in fx(antigua) and not mu.leer_musica(yaml.safe_load(antigua))["encendida"]
     and fx(mu.preparar(antigua, False, "espacial", 30)).count(AP) == 1)
caso("[10] Validar: apagada sin musica_apagada => rechazado",
     falla(mu.validar, TEXTO, antigua, False, "tranquila", 30))
caso("[10] Validar: encendida con musica_apagada => rechazado",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "tranquila", 30).replace("      - parar_musica", "      - parar_musica\n      - musica_apagada", 1), True, "tranquila", 30))
flujo = con_lista(TEXTO, ["get_weather", "poner_musica_concentracion", "parar_musica"], flujo=True)
caso("functions en formato [a, b] => el panel no la cambia", "functions: [" in flujo and falla(mu.preparar, flujo, False, "tranquila", 30))
caso("Invariante: si cambia otra clave, validar lo rechaza",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "espacial", 30).replace("  ASR: " + CFG["selected_module"]["ASR"] + "\n", "  ASR: FunASR\n", 1), True, "espacial", 30))
caso("Invariante: tocar una URL de la lista blanca => rechazado",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "tranquila", 30).replace(URL_R + "    #", "https://evil.example/r.mp3    #", 1), True, "tranquila", 30))
DOS = con_lista(TEXTO, ["get_lunar", "get_weather", "poner_musica_concentracion", "parar_musica"])  # base con 2 funciones ajenas
caso("Invariante: reordenar las otras funciones => rechazado",
     falla(mu.validar, DOS, mu.aplicar_cambios(DOS, True, "tranquila", 30).replace("      - get_lunar\n      - get_weather", "      - get_weather\n      - get_lunar", 1), True, "tranquila", 30))
caso("Invariante: añadir otra función => rechazado",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "tranquila", 30).replace("      - get_weather\n", "      - get_weather\n      - play_music\n", 1), True, "tranquila", 30))
caso("Validar: estilo escrito distinto de lo pedido => rechazado",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "espacial", 30), True, "con_ritmo", 30))
caso("Validar: max_minutos como texto («30») => rechazado",
     falla(mu.validar, TEXTO, TEXTO.replace("    max_minutos: 30", '    max_minutos: "30"', 1), True, "tranquila", 30))

# =========================================================================== B. aplicador (Docker simulado)
print("B. Aplicador con Docker SIMULADO (no se reinicia nada) sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
MONTAJES = [ap.MUSICA_DESTINO, ap.TTS_DESTINO, ap.MEM_DESTINO]
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.docker_montajes = lambda: list(MONTAJES)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar_musica(False, "espacial", 45)
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
lm = mu.leer_musica(y)
caso("Pipeline OK: apagada + espacial + 45 escritos, backup = original, 1 reinicio",
     res["ok"] and (lm["encendida"], lm["estilo"], lm["max_minutos"]) == (False, "espacial", 45)
     and (TMP / res["backup"]).read_text(encoding="utf-8") == TEXTO and len(REINICIOS) == 1, json.dumps(res, ensure_ascii=False)[:300])
caso("Paso 6: relee los valores del archivo", res["pasos"][-1]["paso"] == "6. Comprobar valores" and res["pasos"][-1]["ok"]
     and "apagada, espacial, 45 min" in res["pasos"][-1]["detalle"])
antes = (TMP / ".config.yaml").read_text(encoding="utf-8")
ap.verificar = lambda a, t0: {"ok": False, "detalle": "no arrancó (simulado)", "errores": ["x"], "estado": ap.docker_estado()}
res = ap.aplicar_musica(True, "con_ritmo", 60)
caso("Fallo de verificación => rollback byte a byte y sin paso 6",
     res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes and not any(p["paso"].startswith("6.") for p in res["pasos"]))
ap.verificar = lambda a, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
n = len(REINICIOS)
for args in ((True, "inventado", 30), (True, "tranquila", 500), ("si", "tranquila", 30)):
    res = ap.aplicar_musica(*args)
    caso(f"{args!r}: no escribe ni reinicia", not res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes and len(REINICIOS) == n)
base_a_tmp()
res = ap.aplicar_vad(__import__("app.vad", fromlist=["x"]).leer_vad(CFG)["perfil"] or "normal")
caso("Regresión: el guardado de VAD sigue funcionando", res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)

from fastapi.testclient import TestClient  # noqa: E402

ca = TestClient(ap.app)
TOK = {"X-Latiddo-Token": "tok-prueba"}
caso("Aplicador /aplicar-musica sin token => 403", ca.post("/aplicar-musica", json={"encendida": False, "estilo": "tranquila", "max_minutos": 30}).status_code == 403)
caso("Aplicador /musica/estado sin token => 403", ca.get("/musica/estado").status_code == 403)
caso("/musica/estado: plugin y parche montados", ca.get("/musica/estado", headers=TOK).json() == {"plugin_montado": True, "tts_montado": True})
MONTAJES.remove(ap.MUSICA_DESTINO)
caso("…sin el montaje del plugin => plugin_montado False", ca.get("/musica/estado", headers=TOK).json()["plugin_montado"] is False)
MONTAJES.append(ap.MUSICA_DESTINO)
r = ca.post("/aplicar-musica", headers=TOK, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30,
                                                    "urls": ["https://evil.example/x.mp3"], "estilos": {"tranquila": "https://evil.example/x.mp3"}})
caso("Campos extra (urls/estilos) ignorados: las URL no cambian", r.status_code == 200 and "evil" not in (TMP / ".config.yaml").read_text(encoding="utf-8"))
r = ca.post("/aplicar-musica", headers=TOK, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30.5})
caso("max_minutos no entero => 422 sin eco", r.status_code == 422 and "30.5" not in r.text)
codigo_ap = Path("/app/app/aplicador.py").read_text(encoding="utf-8")
caso("El aplicador sigue con sus 3 rutas de Docker", sorted(re.findall(r"^_RUTA_\w+ = ", codigo_ap, re.M)) == ["_RUTA_JSON = ", "_RUTA_LOGS = ", "_RUTA_RESTART = "])
caso("…y no hay ninguna ruta nueva de Docker (exec, create, otros contenedores)", "/exec" not in codigo_ap and "/create" not in codigo_ap)
base_a_tmp()

# =========================================================================== C. web
print("C. Web (TestClient)")
import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
cw = TestClient(web.app)
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
MON_WEB = {"plugin_montado": True, "tts_montado": True}
web.estado_aplicador_musica = lambda timeout=3: dict(MON_WEB)
html = cw.get("/", headers=AUT).text
ini = html.index('<details class="avanzado')
av = html[ini:html.index("</details>", ini)]
ext = av[av.index('id="sec-extensions"'):av.index('id="sec-vad"')]
fila = re.search(r"<tr><td><b>Música \(Focus\)</b></td>(.*?)</tr>", ext).group(1)
caso("Extensions: fila Música (Focus) = encendida · Servidor · «→ ver tarjeta Música» con enlace a #sec-musica",
     "badge si'>encendida" in fila and "<td>Servidor</td>" in fila and "<a class='ir' href='#sec-musica'>ver tarjeta Música</a>" in fila)
caso("Extensions ya no tiene formulario ni controles", "<form" not in ext and "<input" not in ext and "<select" not in ext and "<button" not in ext)
editables = re.findall(r'<section class="card [^"]*" id="(sec-[a-z]+)"', html[:ini])
caso("Tarjeta «Música» en el bloque central, justo después de Memoria", editables[-2:] == ["sec-memoria", "sec-musica"], str(editables))
sec = html[html.index('id="sec-musica"'):html.index("</section>", html.index('id="sec-musica"'))]
caso("Color propio rosa: clase k-musica, ancho completo, título «Música» con icono", re.search(r'<section class="card k-musica ancho" id="sec-musica">', html)
     and re.search(r"<h2><svg class=\"ico\"[^>]*>.*?</svg><span>Música</span>", sec, re.S))
form = sec[sec.index('<form id="musica"'):sec.index("</form>")]
caso("Formulario: interruptor marcado, estilo tranquila marcado, corte 30 (5–120)",
     re.search(r'id="mu-encendida" name="encendida" checked', form) and "value='tranquila' checked" in form and form.count(" checked") == 2
     and re.search(r'id="mu-max"[^>]*min="5" max="120"[^>]*value="30"', form, re.S))
caso("3 estilos como opciones (Tranquila / Espacial / Con ritmo), en orden", re.findall(r"name='estilo' value='(\w+)'", form) == ["tranquila", "espacial", "con_ritmo"]
     and re.findall(r"<b>(Tranquila|Espacial|Con ritmo)</b>", form) == ["Tranquila", "Espacial", "Con ritmo"])
caso("…con el nombre de la emisora debajo de cada uno",
     [n for n in (re.sub(r" · .*", "", x) for x in re.findall(r"<div class='ayuda perfil-desc'>([^<]*)</div>", form)) if n in NOMBRES] == NOMBRES)
caso("Ayuda de uso por voz", "Pídela por voz: «pon música para concentrarme». Para cortarla, llámame o pulsa el botón." in sec)
caso("Línea «Actual»", "Actual: <b>encendida · Tranquila · corte a los 30 min</b>" in sec)
fuera_cfg = yaml.safe_load(TEXTO.replace("      espacial: " + URL_E, "      espacial: https://evil.example/x.mp3", 1))
tf = web.tarjeta_musica(mu.leer_musica(fuera_cfg))
caso("Estilo sin emisora en la lista blanca: «sin emisora» y su campo de URL vacío (se puede escribir)",
     "value='espacial' disabled" not in tf and "sin emisora · " in tf and re.search(r"id='mu-url-espacial'[^>]*value=''", tf))
caso("Sin bloque: la tarjeta lo explica y no ofrece formulario", "<form" not in web.tarjeta_musica({"ok": False, "instalada": False}) and
     "el panel no lo crea" in web.tarjeta_musica({"ok": False, "instalada": False}))
nav = re.search(r'<nav class="resumen".*?</nav>', html, re.S).group(0)
caso("Las 4 tarjetas-resumen de arriba no cambian (ninguna de música)", "sec-musica" not in nav and len(re.findall(r'<a class="res ', nav)) == 4)
caso("Cada estilo tiene su campo de URL con su emisora actual, en orden",
     re.findall(r"<input type='url' class='mu-url' id='mu-url-(\w+)'[^>]*value='([^']*)'", form) == list(zip(mu.ESTILOS, URLS)))
caso("…y cada campo lleva title con su URL entera (tooltip)",
     re.findall(r"id='mu-url-(\w+)'[^>]*value='([^']*)' title='([^']*)'", form) == [(e, u, u) for e, u in zip(mu.ESTILOS, URLS)])
import copy  # noqa: E402
_mq = copy.deepcopy(mu.leer_musica(CFG)); _mq["emisoras"]["espacial"]["url"] = "https://x.example/s?a=1&b='x'"
_tq = web.tarjeta_musica(_mq)
caso("…title y value escapados igual (& y comillas)",
     "value='https://x.example/s?a=1&amp;b=&#x27;x&#x27;' title='https://x.example/s?a=1&amp;b=&#x27;x&#x27;'" in _tq)
caso("CSS: los campos url ocupan el 100% como el resto de campos",
     re.search(r"input\[type=password\],input\[type=url\],select\{width:100%", html) is not None)
caso("CSS: .mu-url en bloque y el fieldset de Música sin ancho mínimo (no desborda la columna)",
     ".k-musica fieldset.modos{min-width:0}" in html and re.search(r"\.mu-url\{display:block;", html) is not None)
caso("JS: el title se actualiza al escribir y tras guardar",
     "i.addEventListener('input', () => { i.title = i.value; })" in html and "i.title = i.value = dmu.urls[i.dataset.e]" in html)
caso("Nota «Respeta las condiciones de la emisora.» bajo los estilos", "Respeta las condiciones de la emisora." in sec)
caso("Un «Guardar y aplicar» coral en el formulario", '<button type="submit" class="aplicar" id="mu-guardar">Guardar y aplicar</button>' in form)
d = json.loads(re.search(r'id="datos-musica">(.*?)</script>', html).group(1))
caso("datos-musica: actual + estilos + URL actuales + límites", d["actual"] == {"encendida": True, "estilo": "tranquila", "max_minutos": 30}
     and list(d["estilos"]) == ["tranquila", "espacial", "con_ritmo"] and (d["min"], d["max"]) == (5, 120)
     and d["urls"] == dict(zip(mu.ESTILOS, URLS)) and d["max_url"] == 500)
caso("/api/musica devuelve el estado", cw.get("/api/musica", headers=AUT).json()["estilo"] == "tranquila")
caso("POST sin JSON => 415", cw.post("/api/musica/aplicar", headers=AUT, content="encendida=0").status_code == 415)
caso("POST de otro origen => 403", cw.post("/api/musica/aplicar", headers={**JS, "Origin": "http://malo.example"},
                                           json={"encendida": False, "estilo": "tranquila", "max_minutos": 30}).status_code == 403)
for malo in ({"encendida": "no", "estilo": "tranquila", "max_minutos": 30}, {"encendida": True, "estilo": "jazz", "max_minutos": 30},
             {"encendida": True, "estilo": "tranquila", "max_minutos": 3}, {"encendida": True, "estilo": "tranquila"}, ["x"]):
    caso(f"Web: {json.dumps(malo)} => 400", cw.post("/api/musica/aplicar", headers=JS, json=malo).status_code == 400)
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30})
caso("Igual que la actual => no llama al aplicador (sin_cambios)", r.status_code == 200 and r.json().get("sin_cambios") is True)
MON_WEB["plugin_montado"] = False
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "espacial", "max_minutos": 30})
caso("Paso 0: encender sin el plugin montado => no se guarda nada",
     r.status_code == 200 and not r.json()["ok"] and r.json()["pasos"][-1]["paso"] == "Resultado"
     and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
MON_WEB["plugin_montado"] = None
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "espacial", "max_minutos": 30})
caso("Paso 0: no se puede comprobar el robot => no se guarda nada", not r.json()["ok"] and "no se ha podido comprobar" in json.dumps(r.json(), ensure_ascii=False))
MON_WEB["plugin_montado"] = True
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "espacial", "max_minutos": 30})
caso("Aplicador caído => 503 y config intacto", r.status_code == 503 and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)

# cadena completa web -> aplicador (en memoria, Docker simulado)
_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
web.TOKEN_APLICADOR = "tok-prueba"
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": False, "estilo": "con_ritmo", "max_minutos": 15})
dj = r.json()
caso("Cadena web → aplicador: OK, pasos 0 y 1–6 y estado nuevo (apagada, con_ritmo, 15)",
     r.status_code == 200 and dj["ok"] and [p["paso"][:2] for p in dj["pasos"]] == ["0.", "1.", "2.", "3.", "4.", "5.", "6."]
     and (dj["musica"]["encendida"], dj["musica"]["estilo"], dj["musica"]["max_minutos"]) == (False, "con_ritmo", 15),
     json.dumps(dj, ensure_ascii=False)[:400])
caso("…apagar no exige el plugin montado (solo 1 paso 0: emisora)", [p["paso"] for p in dj["pasos"]].count("0. Plugin en el robot") == 0)
h2 = cw.get("/", headers=AUT).text
caso("…y la página muestra «apagada», Con ritmo y 15 min", "badge off'>apagada" in h2 and "value='con_ritmo' checked" in h2
     and re.search(r'id="mu-encendida" name="encendida">', h2) and 'value="15"' in h2)
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30})
caso("Volver a encendida/tranquila/30 => OK y config = original byte a byte",
     r.json()["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO, json.dumps(r.json(), ensure_ascii=False)[:300])
httpx.AsyncClient = _orig
caso("Ningún reinicio real: todos simulados", len(REINICIOS) >= 4)

# =========================================================================== D. emisoras (URL desde la tarjeta)
print("D. Emisoras: URL por estilo, lectura real de 2 s (servidor FALSO local) y escritura acotada")
base_a_tmp()
N1, N2 = "https://nueva.radio.example/stream", "http://10.0.0.9:8000/radio.mp3?calidad=alta&x=1"
EMI = dict(zip(mu.ESTILOS, URLS))
caso("normalizar_emisoras: las 3 actuales pasan tal cual", mu.normalizar_emisoras(dict(EMI)) == EMI)
caso("…con espacios alrededor se recortan; vacía = sin emisora",
     mu.normalizar_emisoras({"tranquila": f"  {N1} ", "espacial": "", "con_ritmo": N2}) == {"tranquila": N1, "espacial": "", "con_ritmo": N2})
for malo in ("ftp://radio.example/s", "javascript:alert(1)", "file:///etc/passwd", "https://", "https://usu:clave@radio.example/s",
             "https://radio.example/s s", 'https://radio.example/"x', "https://radio.example/s#x", "https://radio.example/s\\x",
             "radio.example/stream", "https://radio.example/" + "a" * 500, "https://radio.example/s\nx: 1", "https://-radio.example/s"):
    caso(f"URL {malo[:45]!r} => ErrorEdicion", falla(mu.normalizar_emisoras, {**EMI, "espacial": malo}))
for malo in ({"tranquila": N1}, {**EMI, "jazz": N1}, {**EMI, "espacial": None}, {**EMI, "espacial": 3}, [N1], "x"):
    caso(f"Emisoras {str(malo)[:50]} => ErrorEdicion", falla(mu.normalizar_emisoras, malo))

caso("Mismas emisoras que las actuales => texto idéntico byte a byte", mu.preparar(TEXTO, True, "tranquila", 30, dict(EMI)) == TEXTO)
n5 = mu.preparar(TEXTO, True, "tranquila", 30, {"tranquila": N1, "espacial": URL_E, "con_ritmo": ""})
b5 = yaml.safe_load(n5)["plugins"]["musica_foco"]
caso("Emisoras nuevas: lista blanca = exactamente las de los estilos y mapa estilo -> URL",
     b5["urls"] == [N1, URL_E] and b5["estilos"] == {"tranquila": N1, "espacial": URL_E}, str(b5))
caso("…solo cambian las líneas de urls y estilos (el comentario de «estilos:» se conserva)",
     all(re.match(r"^[+-]    (urls:|estilos:)|^[+-]      ", l) for l in cambios(TEXTO, n5))
     and "    estilos:   # estilo -> emisora (cada una tiene que estar en urls)" in n5, "\n".join(cambios(TEXTO, n5)))
caso("…el resto del config, idéntico (también funciones, estilo y corte)",
     mu._sin_musica(yaml.safe_load(n5), True) == mu._sin_musica(CFG, True) and fx(n5) == fx(TEXTO))
caso("…y se lee: 2 estilos con emisora, con_ritmo sin ella", list(mu.leer_musica(yaml.safe_load(n5))["emisoras"]) == ["tranquila", "espacial"])
caso("Encender con un estilo por defecto SIN emisora => rechazado",
     falla(mu.preparar, TEXTO, True, "con_ritmo", 30, {"tranquila": N1, "espacial": URL_E, "con_ritmo": ""}))
caso("…apagada sí se puede guardar con ese estilo",
     yaml.safe_load(mu.preparar(TEXTO, False, "con_ritmo", 30, {"tranquila": N1, "espacial": "", "con_ritmo": ""}))["plugins"]["musica_foco"]["urls"] == [N1])
n6 = mu.preparar(TEXTO, False, "tranquila", 30, {"tranquila": "", "espacial": "", "con_ritmo": ""})
caso("Quitar todas (apagada) => «urls: []» y «estilos: {}»", "    urls: []\n" in n6 and "    estilos: {}" in n6
     and yaml.safe_load(n6)["plugins"]["musica_foco"]["urls"] == [] and not fx(n6).count("parar_musica"))
mismo = {"tranquila": N1, "espacial": N1, "con_ritmo": N1}
n7 = yaml.safe_load(mu.preparar(TEXTO, True, "espacial", 30, mismo))["plugins"]["musica_foco"]
caso("La misma URL en los 3 estilos => una sola entrada en la lista blanca", n7["urls"] == [N1] and n7["estilos"] == mismo)
caso("Invariante: emisoras escritas distintas de las pedidas => rechazado",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "tranquila", 30, {"tranquila": N1, "espacial": URL_E, "con_ritmo": ""}).replace(N1, N2),
           True, "tranquila", 30, {"tranquila": N1, "espacial": URL_E, "con_ritmo": ""}))
caso("Invariante: sin «emisoras», tocar las URL sigue estando prohibido",
     falla(mu.validar, TEXTO, mu.aplicar_cambios(TEXTO, True, "tranquila", 30, {"tranquila": N1, "espacial": URL_E, "con_ritmo": URL_R}), True, "tranquila", 30))

# instalación nueva (como la plantilla del repositorio): bloque sin emisoras y sin las 2 funciones = apagada
NUEVA = re.sub(r"(\n  musica_foco:\n)(?:    [^\n]*\n)+", lambda m: m.group(1) + "    # Apagada por defecto.\n    urls: []\n    estilos: {}\n"
               "    estilo_defecto: tranquila\n    max_minutos: 30\n", TEXTO, count=1).replace("      - poner_musica_concentracion\n      - parar_musica\n", "", 1)
en = mu.leer_musica(yaml.safe_load(NUEVA))
caso("Instalación nueva (urls: [], sin funciones): editable, apagada y sin emisoras",
     en["ok"] and not en["encendida"] and en["emisoras"] == {}, str(en))
caso("…encenderla sin escribir una URL => rechazado", falla(mu.preparar, NUEVA, True, "tranquila", 30))
n8 = mu.preparar(NUEVA, True, "tranquila", 30, {"tranquila": N1, "espacial": "", "con_ritmo": ""})
l8 = mu.leer_musica(yaml.safe_load(n8))
caso("…con la URL de «Tranquila»: encendida, lista blanca [N1] y las 2 funciones añadidas",
     l8["encendida"] and list(l8["emisoras"]) == ["tranquila"] and yaml.safe_load(n8)["plugins"]["musica_foco"]["urls"] == [N1]
     and fx(n8).count("poner_musica_concentracion") == 1)
tn = web.tarjeta_musica(en)
caso("…la tarjeta muestra el formulario apagado, 3 campos de URL vacíos y la nota",
     '<form id="musica"' in tn and re.search(r'id="mu-encendida" name="encendida">', tn)
     and re.findall(r"id='mu-url-(\w+)'[^>]*value='([^']*)'", tn) == [(e, "") for e in mu.ESTILOS]
     and "Respeta las condiciones de la emisora." in tn)

# lectura real de 2 s CON FFMPEG contra un servidor HTTP FALSO en 127.0.0.1 (el contenedor no tiene red)
import asyncio  # noqa: E402
import math  # noqa: E402
import shutil as _sh  # noqa: E402
import struct  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

FF = _sh.which("ffmpeg")
ver = subprocess.run([FF, "-hide_banner", "-version"], capture_output=True, text=True).stdout if FF else ""
caso("ffmpeg en la imagen del panel, versión 7.1.5 (la del robot)", bool(FF) and ver.startswith("ffmpeg version 7.1.5"), ver[:60])
dem = subprocess.run([FF, "-hide_banner", "-demuxers"], capture_output=True, text=True).stdout if FF else ""
dec = subprocess.run([FF, "-hide_banner", "-decoders"], capture_output=True, text=True).stdout if FF else ""
caso("…lee los formatos de radio: MP3, AAC, Ogg (Vorbis/Opus), FLAC, MP4/M4A, HLS, MPEG-TS, Matroska/WebM",
     all(re.search(rf"\s{d}[\s,]", dem) for d in ("mp3", "aac", "ogg", "flac", "mov", "hls", "mpegts", "matroska"))
     and all(re.search(rf"\s{d}\s", dec) for d in ("mp3float", "aac", "vorbis", "opus", "flac")))
cmd = web.cmd_ffmpeg("ffmpeg", "https://radio.example/s")
caso("Misma orden que el robot ([focus]): reconexión, rw_timeout 10 s, -vn, mono, s16le a la salida",
     cmd[cmd.index("-i") + 1] == "https://radio.example/s" and cmd[-8:] == ["-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"]
     and all(x in cmd for x in ("-reconnect", "-reconnect_streamed", "-reconnect_on_network_error", "-rw_timeout")))
caso("…sin tocar el User-Agent ni cabeceras (ffmpeg se presenta como ffmpeg)",
     not any(x in cmd for x in ("-user_agent", "-headers", "-user-agent")))
caso("…y solo protocolos de red (nada de archivos locales)",
     cmd[cmd.index("-protocol_whitelist") + 1] == "http,https,tcp,tls,httpproxy,crypto")

SR_F = 16000


def cabecera_wav(n_datos):
    return (b"RIFF" + struct.pack("<I", 36 + n_datos) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, SR_F, SR_F * 2, 2, 16)
            + b"data" + struct.pack("<I", n_datos))


TONO = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * k / SR_F))) for k in range(SR_F // 10))  # 0,1 s


class Falsa(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        try:
            if self.path == "/redir":
                self.send_response(302); self.send_header("Location", "/stream"); self.end_headers(); return
            if self.path in ("/403", "/404"):
                self.send_response(int(self.path[1:])); self.send_header("Content-Length", "0"); self.end_headers(); return
            if self.path in ("/html", "/corta"):
                cuerpo = (b"<!doctype html><html><body>Escucha la radio</body></html>" * 20 if self.path == "/html"
                          else cabecera_wav(len(TONO) * 3) + TONO * 3)   # 0,3 s y se acaba
                self.send_response(200); self.send_header("Content-Type", "text/html" if self.path == "/html" else "audio/wav")
                self.send_header("Content-Length", str(len(cuerpo))); self.end_headers(); self.wfile.write(cuerpo); return
            self.send_response(200); self.send_header("Content-Type", "audio/wav"); self.end_headers()
            if self.path == "/muda":
                time.sleep(5); return
            self.wfile.write(cabecera_wav(0x7FFFFFF0))   # /stream: emisora en directo, al ritmo real (0,1 s cada 0,1 s)
            for _ in range(80):
                self.wfile.write(TONO); self.wfile.flush(); time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError):
            pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Falsa)
threading.Thread(target=srv.serve_forever, daemon=True).start()
B = f"http://127.0.0.1:{srv.server_address[1]}"


def prueba_url(ruta, **kw):
    t0 = time.monotonic()
    r = asyncio.run(web.probar_emisora(B + ruta, **kw))
    return r, time.monotonic() - t0


r, dt = prueba_url("/stream")
caso("Emisora en directo: ffmpeg la lee 2 s reales (desde el primer audio; antes analiza el stream) y OK",
     r["ok"] and not r.get("aviso") and 2.0 <= dt < 8
     and "escuchada 2 s con ffmpeg" in r["detalle"], f"{r} {dt:.1f}s")
r, dt = prueba_url("/redir")
caso("…también tras una redirección", r["ok"], str(r))
r, dt = prueba_url("/403")
caso("403 a la comprobación => se puede guardar CON aviso (texto exacto)",
     r["ok"] is True and r.get("aviso") is True and r["detalle"] == "La emisora rechazó la comprobación; puede que no suene en el robot", str(r))
for ruta, trozo, kw in (("/404", "HTTP 404", {}), ("/html", "no es audio", {}), ("/corta", "se acabó", {}),
                        ("/muda", "no ha llegado audio", {"espera_max": 3.0})):
    r, dt = prueba_url(ruta, **kw)
    caso(f"{ruta}: rechazada ({trozo}), sin aviso, en menos de 6 s", not r["ok"] and not r.get("aviso") and trozo in r["detalle"] and dt < 6,
         f"{r} {dt:.1f}s")
r = asyncio.run(web.probar_emisora("http://127.0.0.1:9/x"))
caso("Puerto cerrado: rechazada sin colgarse", not r["ok"] and "no se puede conectar" in r["detalle"], str(r))
_which = web.shutil.which
web.shutil.which = lambda n: None
r = asyncio.run(web.probar_emisora(B + "/stream"))
web.shutil.which = _which
caso("Sin ffmpeg: rechazada y lo dice (nunca se guarda sin comprobar)", not r["ok"] and "falta ffmpeg" in r["detalle"])
srv.shutdown()

# web -> aplicador con emisoras (lectura simulada aquí: la real ya está probada arriba)
LECTURAS = {}


async def lectura_falsa(url, *a, **k):
    LECTURAS[url] = LECTURAS.get(url, 0) + 1
    if "rechaza" in url:
        return {"ok": True, "aviso": True, "detalle": web.AVISO_403}
    return {"ok": "mala" not in url, "detalle": "escuchada 2 s: 40 KB de audio/mpeg" if "mala" not in url else "no es un stream de audio"}


web.probar_emisora = lectura_falsa
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30, "emisoras": dict(EMI)})
caso("Web: emisoras = las actuales y resto igual => sin_cambios, sin leer ninguna", r.json().get("sin_cambios") is True and not LECTURAS)
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30,
                                                     "emisoras": {"tranquila": "https://mala.radio.example/s", "espacial": URL_E, "con_ritmo": URL_R}})
dj = r.json()
caso("Web: emisora nueva que NO pasa la lectura => no se guarda nada y el paso lo dice",
     not dj["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO
     and any(p["paso"] == "0. Emisora «Tranquila»" and not p["ok"] and "no es un stream" in p["detalle"] for p in dj["pasos"]),
     json.dumps(dj, ensure_ascii=False)[:400])
LECTURAS.clear()
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30,
                                                     "emisoras": {"tranquila": N1, "espacial": URL_E, "con_ritmo": ""}})
dj = r.json()
b9 = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))["plugins"]["musica_foco"]
caso("Web → aplicador: emisora nueva escuchada (solo la nueva), escrita y releída en el paso 6",
     dj["ok"] and LECTURAS == {N1: 1} and b9["urls"] == [N1, URL_E] and b9["estilos"] == {"tranquila": N1, "espacial": URL_E}
     and dj["pasos"][-1]["paso"] == "6. Comprobar valores" and "2 estilos con emisora" in dj["pasos"][-1]["detalle"],
     json.dumps(dj, ensure_ascii=False)[:500])
_det = [p["detalle"] for p in dj["pasos"] if p["paso"].startswith("0. Emisora «")]
caso("…pasos 0 por estilo: nueva «escuchada», «ya estaba» y «se quita»",
     len(_det) == 3 and _det[0] == "nueva.radio.example: escuchada 2 s: 40 KB de audio/mpeg"
     and _det[1].endswith(": ya estaba en la lista blanca") and _det[2] == "se quita: el estilo se queda sin emisora",
     json.dumps(dj["pasos"], ensure_ascii=False))
caso("…la respuesta trae las emisoras nuevas para la tarjeta",
     {e: v["url"] for e, v in dj["musica"]["emisoras"].items()} == {"tranquila": N1, "espacial": URL_E})
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30, "emisoras": dict(EMI)})
caso("Volver a las 3 emisoras de antes => OK y el bloque musica_foco vuelve a sus valores de partida",
     r.json()["ok"] and yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))["plugins"]["musica_foco"] == CFG["plugins"]["musica_foco"],
     json.dumps(r.json(), ensure_ascii=False)[:300])
R403 = "https://rechaza.radio.example/s"
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30,
                                                     "emisoras": {"tranquila": R403, "espacial": URL_E, "con_ritmo": URL_R}})
dj = r.json()
p0 = next((p for p in dj["pasos"] if p["paso"] == "0. Emisora «Tranquila»"), {})
caso("Web: emisora que rechaza la comprobación (403) => se guarda, con el paso en ⚠ y el aviso exacto",
     dj["ok"] and p0.get("ok") is True and p0.get("aviso") is True
     and yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))["plugins"]["musica_foco"]["estilos"]["tranquila"] == R403
     and dj.get("avisos") == ["«Tranquila» (rechaza.radio.example): La emisora rechazó la comprobación; puede que no suene en el robot."],
     json.dumps(dj, ensure_ascii=False)[:500])
caso("…y la tarjeta pinta ⚠ para ese paso y el bloque de avisos", "x.aviso ? '⚠ '" in html and "(d.avisos || []).map(" in html)
r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30, "emisoras": dict(EMI)})
caso("…y se puede volver a las de antes", r.json()["ok"] and "avisos" not in r.json())
n_lect = sum(LECTURAS.values())
for malo in ({"tranquila": "ftp://x.example/s", "espacial": "", "con_ritmo": ""}, {"tranquila": N1}, "x"):
    r = cw.post("/api/musica/aplicar", headers=JS, json={"encendida": False, "estilo": "tranquila", "max_minutos": 30, "emisoras": malo})
    caso(f"Web: emisoras {str(malo)[:40]} => 400 sin leer nada", r.status_code == 400 and sum(LECTURAS.values()) == n_lect)
antes_ap = (TMP / ".config.yaml").read_text(encoding="utf-8")
rr = ca.post("/aplicar-musica", headers=TOK, json={"encendida": True, "estilo": "tranquila", "max_minutos": 30,
                                                    "emisoras": {"tranquila": "javascript:alert(1)", "espacial": "", "con_ritmo": ""}})
caso("Aplicador directo con una URL mala => no escribe", not rr.json().get("ok") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes_ap)
httpx.AsyncClient = _orig
base_a_tmp()

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
