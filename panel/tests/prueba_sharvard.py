"""Pruebas de las dos voces sharvard (voz 1 hombre = hablante 0; voz 2 mujer = alias local NO descargable).
Contenedor DESECHABLE, --network none, config real :ro (se trabaja sobre copias). Docker y Piper SIMULADOS."""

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
TEXTO = REAL.read_text(encoding="utf-8")
CFG = yaml.safe_load(TEXTO)
TMP = Path(tempfile.mkdtemp())
shutil.copy2(REAL, TMP / ".config.yaml")
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(TMP / ".config.yaml"),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import edicion  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

V1, V2 = "es_ES-sharvard-medium", "es_ES-sharvard-medium-voz2"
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


def falla(f, *a):
    try:
        f(*a)
        return False
    except ErrorEdicion:
        return True


def cambios(a, b):
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


CAMPOS = edicion.leer_campos(CFG)
ARGS = (CAMPOS["prompt"], CAMPOS["ciudad"], CAMPOS["velocidad"])

# =========================================================================== A. catalogo
print("A. Catálogo y lista blanca")
piper = edicion.VOCES_POR_MOTOR["piper"]
caso("Voz 1: «Sharvard · voz 1 · hombre»", piper.get(V1) == "Sharvard · voz 1 · hombre", str(piper.get(V1)))
caso("Voz 2: «Sharvard · voz 2 · mujer»", piper.get(V2) == "Sharvard · voz 2 · mujer", str(piper.get(V2)))
ids = list(piper)
caso("Voz 2 justo detrás de la voz 1 en el desplegable", ids.index(V2) == ids.index(V1) + 1)
caso("Ya no queda la etiqueta antigua «Sharvard · España · media»", "Sharvard · España · media" not in piper.values())
caso("Solo la voz 2 es no descargable", edicion.NO_DESCARGABLES == {"piper": {V2}, "edge": set()}, str(edicion.NO_DESCARGABLES))
cat = {v["id"]: v for v in edicion.MOTORES["piper"]["voces"]}
caso("Licencia CC BY 3.0 anotada en las dos", all("CC BY 3.0" in cat[v].get("licencia", "") for v in (V1, V2)))
caso("7 voces Piper (las 9 de producción sin las 2 retiradas del catálogo publicado)", len(piper) == 7, str(len(piper)))
caso("La voz 2 no está en EdgeTTS", V2 not in edicion.VOCES_POR_MOTOR["edge"])

# =========================================================================== B. edicion acotada
print("B. Edición acotada (sobre el texto real)")
for v in (V1, V2):
    nuevo = edicion.preparar(TEXTO, *ARGS, "piper", v)
    esperado = copy.deepcopy(CFG)
    esperado["selected_module"]["TTS"] = "OpenAITTS"
    esperado["TTS"]["OpenAITTS"]["voice"] = v
    ch = cambios(TEXTO, nuevo)
    caso(f"{v}: el YAML solo cambia en TTS.OpenAITTS.voice (y el módulo si no era Piper)", yaml.safe_load(nuevo) == esperado)
    ya = CFG["selected_module"].get("TTS") == "OpenAITTS" and CFG["TTS"]["OpenAITTS"].get("voice") == v  # ya puesta: sin diff
    caso(f"{v}: diff de una sola línea de voz", (ch == [] if ya else any(l.startswith("+    voice: " + v) for l in ch))
         and all(re.match(r"[+-](    voice: |  TTS: )", l) for l in ch), str(ch))
caso("Voz 2 con el motor Edge => rechazada", falla(edicion.preparar, TEXTO, *ARGS, "edge", V2))
caso("Voz inventada «…-voz3» => rechazada", falla(edicion.preparar, TEXTO, *ARGS, "piper", "es_ES-sharvard-medium-voz3"))
caso("Validar: si cambia otra clave además de la voz => rechazado",
     falla(edicion.validar, TEXTO, edicion.preparar(TEXTO, *ARGS, "piper", V2).replace("  VAD: SileroVAD", "  VAD: OtroVAD", 1),
           *ARGS, "piper", V2))

# =========================================================================== C. aplicador
print("C. Aplicador con Docker SIMULADO (no se reinicia nada) sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar(*ARGS, "piper", V2)
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Pipeline: voz 2 escrita, backup = original, 1 reinicio",
     res["ok"] and y["TTS"]["OpenAITTS"]["voice"] == V2 and (TMP / res["backup"]).read_text(encoding="utf-8") == TEXTO
     and len(REINICIOS) == 1, json.dumps(res, ensure_ascii=False)[:300])
antes = (TMP / ".config.yaml").read_text(encoding="utf-8")
ap.verificar = lambda a, t0: {"ok": False, "detalle": "no arrancó (simulado)", "errores": ["x"], "estado": ap.docker_estado()}
res = ap.aplicar(*ARGS, "piper", V1)
caso("Fallo de verificación => rollback byte a byte", res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
codigo_ap = Path("/app/app/aplicador.py").read_text(encoding="utf-8")
caso("El aplicador sigue con sus 3 rutas de Docker y sin «speaker»",
     sorted(re.findall(r"^_RUTA_\w+ = ", codigo_ap, re.M)) == ["_RUTA_JSON = ", "_RUTA_LOGS = ", "_RUTA_RESTART = "]
     and "speaker" not in codigo_ap)
shutil.copy2(REAL, TMP / ".config.yaml")

# =========================================================================== D. web
print("D. Web (TestClient, Piper simulado)")
import app.main as web  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
cw = TestClient(web.app)
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
INST = {"valor": set()}
web.piper_voces_instaladas = lambda cfg, timeout=3: INST["valor"]
SINTESIS = []


async def _sintetizar(cfg, voz, velocidad, timeout=180):
    SINTESIS.append(voz)
    return b"RIFF"


async def _prueba(cfg, motor, voz, vel):
    SINTESIS.append(voz)
    return b"RIFF", "audio/wav"

web.piper_sintetizar = _sintetizar
web.sintetizar_prueba = _prueba


def opcion(html, vid):
    m = re.search(r'<option value="' + re.escape(vid) + r'"([^>]*)>([^<]*)</option>', html)
    return (m.group(1), m.group(2)) if m else (None, None)


def datos(html):
    return {v[0]: v for v in json.loads(re.search(r'id="datos-motores"[^>]*>(.*?)</script>', html, re.S).group(1))["motores"]["piper"]["voces"]}


INST["valor"] = {"es_ES-carlfm-x_low", "es_ES-davefx-medium", V1, V2}
html = cw.get("/", headers=AUT).text
a1, t1 = opcion(html, V1)
a2, t2 = opcion(html, V2)
caso("Instaladas: voz 1 «… · descargada», elegible", t1 == f"{V1} — Sharvard · voz 1 · hombre · descargada" and "disabled" not in a1, f"{a1} {t1}")
caso("Instaladas: voz 2 «… · instalada», elegible", t2 == f"{V2} — Sharvard · voz 2 · mujer · instalada" and "disabled" not in a2, f"{a2} {t2}")
caso("datos-motores: ninguna bloqueada", not any(v[2] for v in datos(html).values()))

INST["valor"] = {"es_ES-carlfm-x_low"}
html = cw.get("/", headers=AUT).text
a1, t1 = opcion(html, V1)
a2, t2 = opcion(html, V2)
caso("Sin instalar: voz 1 «se descargará al usarla» y elegible", t1.endswith("· se descargará al usarla") and "disabled" not in a1, f"{a1} {t1}")
caso("Sin instalar: voz 2 «no instalada (no se puede descargar)» y DESACTIVADA",
     t2.endswith("· no instalada (no se puede descargar)") and "disabled" in a2, f"{a2} {t2}")
d = datos(html)
caso("datos-motores: solo la voz 2 bloqueada (para el JS al cambiar de motor)", [k for k, v in d.items() if v[2]] == [V2])

INST["valor"] = None
html = cw.get("/", headers=AUT).text
a2, t2 = opcion(html, V2)
caso("Piper sin respuesta: voz 2 sin estado y sin bloquear en la lista (el guardado sí la frena)",
     t2 == f"{V2} — Sharvard · voz 2 · mujer" and "disabled" not in a2, f"{a2} {t2}")

# Probar voz
INST["valor"] = {"es_ES-carlfm-x_low"}
SINTESIS.clear()
r = cw.post("/api/probar-voz", headers=JS, json={"motor": "piper", "voz": V2, "velocidad": 1.0})
caso("Probar voz 2 sin instalar => 409 con el aviso y sin sintetizar",
     r.status_code == 409 and "herramientas/piper_voz2.sh" in r.json()["error"] and not SINTESIS, r.text[:200])
INST["valor"] = {V2}
r = cw.post("/api/probar-voz", headers=JS, json={"motor": "piper", "voz": V2, "velocidad": 1.0})
caso("Probar voz 2 instalada => audio", r.status_code == 200 and SINTESIS == [V2])
SINTESIS.clear()
r = cw.post("/api/probar-voz", headers=JS, json={"motor": "piper", "voz": V1, "velocidad": 1.0})
caso("Probar voz 1 (aunque no esté) => sintetiza (Piper la baja)", r.status_code == 200 and SINTESIS == [V1])
r = cw.post("/api/probar-voz", headers={**JS, "Origin": "http://malo.example"}, json={"motor": "piper", "voz": V2, "velocidad": 1.0})
caso("Probar voz desde otro origen => 403", r.status_code == 403)

# Guardar (paso 0 en la web)
CUERPO = {"prompt": ARGS[0], "ciudad": ARGS[1], "velocidad": ARGS[2], "motor": "piper"}
for inst, motivo in (({"es_ES-carlfm-x_low"}, "herramientas/piper_voz2.sh"), (None, "no se ha podido comprobar")):
    INST["valor"] = inst
    SINTESIS.clear()
    r = cw.post("/api/aplicar", headers=JS, json={**CUERPO, "voz": V2})
    dj = r.json()
    caso(f"Guardar voz 2 con Piper {'sin ella' if inst is not None else 'sin respuesta'} => paso 0 falla, no llama al aplicador",
         not dj["ok"] and len(dj["pasos"]) == 1 and dj["pasos"][0]["paso"] == "0. Preparar voz en Piper"
         and motivo in dj["pasos"][0]["detalle"] and not SINTESIS
         and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO, json.dumps(dj, ensure_ascii=False)[:300])

# cadena completa web -> aplicador (en memoria, Docker simulado)
_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
web.TOKEN_APLICADOR = "tok-prueba"
INST["valor"] = {V2}
SINTESIS.clear()
n = len(REINICIOS)
r = cw.post("/api/aplicar", headers=JS, json={**CUERPO, "voz": V2})
dj = r.json()
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Cadena web → aplicador con voz 2 instalada: OK, sin paso 0 ni síntesis, voz escrita",
     r.status_code == 200 and dj["ok"] and not SINTESIS and not dj["pasos"][0]["paso"].startswith("0.")
     and y["TTS"]["OpenAITTS"]["voice"] == V2 and len(REINICIOS) == n + 1, json.dumps(dj, ensure_ascii=False)[:300])
a2, _ = opcion(cw.get("/", headers=AUT).text, V2)
caso("…y la página la muestra seleccionada", a2 is not None and "selected" in a2)
INST["valor"] = set()
SINTESIS.clear()
r = cw.post("/api/aplicar", headers=JS, json={**CUERPO, "voz": V1})
dj = r.json()
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Voz 1 sin descargar: paso 0 la prepara (síntesis) y se guarda",
     dj["ok"] and SINTESIS == [V1] and dj["pasos"][0]["paso"] == "0. Preparar voz en Piper" and y["TTS"]["OpenAITTS"]["voice"] == V1,
     json.dumps(dj, ensure_ascii=False)[:300])
httpx.AsyncClient = _orig
caso("Ningún reinicio real: todos simulados", len(REINICIOS) >= 3)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
