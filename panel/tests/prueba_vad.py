"""Pruebas de la pieza Escucha (VAD). Contenedor DESECHABLE, --network none, config real :ro (se trabaja
sobre copias). Docker SIMULADO: no se reinicia nada. El navegador solo puede elegir un perfil por nombre."""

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

from app import vad  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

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


# =========================================================================== A. funciones puras
print("A. Perfiles y edición acotada (sobre el texto real)")
est = vad.leer_vad(CFG)
caso("Config actual: SileroVAD, bloque OK y perfil Normal (0.5 / 0.3 / 200 ms)",
     est["ok"] and est["perfil"] == "normal" and est["texto"] == "0.5 / 0.3 / 200 ms", str(est))
caso("Perfiles exactos aprobados", {p: vad.valores_de(p) for p in vad.PERFILES} == {
    "normal": {"threshold": 0.5, "threshold_low": 0.3, "min_silence_duration_ms": 200},
    "ruido": {"threshold": 0.6, "threshold_low": 0.4, "min_silence_duration_ms": 400},
    "muy_ruidoso": {"threshold": 0.8, "threshold_low": 0.6, "min_silence_duration_ms": 600}})
caso("«Muy ruidoso» explica pausas de ~0,5 s y zumbidos de electrodomésticos",
     "~0,5 s a mitad de frase" in vad.PERFILES["muy_ruidoso"]["descripcion"] and "electrodomésticos" in vad.PERFILES["muy_ruidoso"]["descripcion"])
caso("Aviso honesto: tele/voces de fondo, pulsar para hablar o bajar la tele",
     all(t in vad.AVISO_TELE for t in ("Ningún perfil", "tele", "voces de fondo", "pulsar para hablar", "bajar la tele")))
caso("Normal sobre la config actual = texto idéntico", vad.preparar(TEXTO, "normal") == TEXTO)
for pid in ("ruido", "muy_ruidoso"):
    nuevo = vad.preparar(TEXTO, pid)
    c = cambios(TEXTO, nuevo)
    y = yaml.safe_load(nuevo)
    caso(f"{pid}: cambian exactamente 3 líneas (3 − y 3 +), todas de VAD.SileroVAD",
         len(c) == 6 and all(re.match(r"^[+-]    (threshold|threshold_low|min_silence_duration_ms): ", l) for l in c), "\n".join(c))
    caso(f"{pid}: valores escritos y releídos = perfil", vad.leer_vad(y)["perfil"] == pid)
    caso(f"{pid}: se conserva el comentario chino de min_silence_duration_ms",
         re.search(r"min_silence_duration_ms: \d+  # 如果说话停顿比较长", nuevo) is not None)
    caso(f"{pid}: vuelta a Normal = texto original byte a byte", vad.preparar(nuevo, "normal") == TEXTO)
for malo in ("", "Normal", "otro", None, 5, {"threshold": 0.1}, ["ruido"], "ruido; rm -rf"):
    caso(f"Perfil no permitido {malo!r} => ErrorEdicion", falla(vad.preparar, TEXTO, malo))

otro = copy.deepcopy(CFG)
otro["selected_module"]["VAD"] = "OtroVAD"
caso("Si el VAD activo no es SileroVAD: leer_vad ok=False", vad.leer_vad(otro)["ok"] is False)
t_otro = TEXTO.replace("  VAD: SileroVAD", "  VAD: OtroVAD", 1)
caso("…y preparar lo rechaza sin escribir", "  VAD: OtroVAD" in t_otro and falla(vad.preparar, t_otro, "ruido"))
t_sin = re.sub(r"\n    threshold_low: [^\n]*", "", TEXTO, count=1)
caso("Bloque sin threshold_low => rechazado", falla(vad.preparar, t_sin, "ruido"))
t_pers = re.sub(r"(\n    threshold: )0\.5", r"\g<1>0.55", TEXTO, count=1)
ep = vad.leer_vad(yaml.safe_load(t_pers))
caso("Valores a mano (0.55) => «Personalizado» (perfil vacío)", ep["perfil"] == "" and ep["texto"] == "0.55 / 0.3 / 200 ms", str(ep))
caso("…y elegir un perfil lo sustituye", vad.leer_vad(yaml.safe_load(vad.preparar(t_pers, "ruido")))["perfil"] == "ruido")
caso("Invariante: si cambia otra clave, validar lo rechaza",
     falla(vad.validar, TEXTO, vad.aplicar_cambios(TEXTO, "ruido").replace("  ASR: " + CFG["selected_module"]["ASR"] + "\n", "  ASR: FunASR\n", 1), "ruido"))
caso("Validar: valor distinto del perfil => rechazado",
     falla(vad.validar, TEXTO, vad.aplicar_cambios(TEXTO, "ruido").replace("    threshold: 0.6", "    threshold: 0.65", 1), "ruido"))

# =========================================================================== B. aplicador (Docker simulado)
print("B. Aplicador con Docker SIMULADO (no se reinicia nada) sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar_vad("ruido")
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Pipeline OK: perfil escrito, backup = original, 1 reinicio",
     res["ok"] and vad.leer_vad(y)["perfil"] == "ruido" and (TMP / res["backup"]).read_text(encoding="utf-8") == TEXTO and len(REINICIOS) == 1)
caso("Paso 6: relee los valores del archivo", res["pasos"][-1]["paso"] == "6. Comprobar valores" and res["pasos"][-1]["ok"]
     and "0.6 / 0.4 / 400 ms" in res["pasos"][-1]["detalle"])
antes = (TMP / ".config.yaml").read_text(encoding="utf-8")
ap.verificar = lambda a, t0: {"ok": False, "detalle": "no arrancó (simulado)", "errores": ["x"], "estado": ap.docker_estado()}
res = ap.aplicar_vad("muy_ruidoso")
caso("Fallo de verificación => rollback byte a byte y sin paso 6",
     res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes and not any(p["paso"].startswith("6.") for p in res["pasos"]))
ap.verificar = lambda a, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
n = len(REINICIOS)
res = ap.aplicar_vad("inventado")
caso("Perfil inventado: no escribe ni reinicia", not res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes and len(REINICIOS) == n)
shutil.copy2(REAL, TMP / ".config.yaml")
MODO_ACTUAL = {"mem_local_short": "local", "nomem": "off", "mem0ai": "nube"}[CFG["selected_module"]["Memory"]]
res = ap.aplicar_memoria(MODO_ACTUAL)
caso("Regresión: el guardado de Memoria sigue funcionando", res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)

from fastapi.testclient import TestClient  # noqa: E402

ca = TestClient(ap.app)
TOK = {"X-Latiddo-Token": "tok-prueba"}
caso("Aplicador /aplicar-vad sin token => 403", ca.post("/aplicar-vad", json={"perfil": "ruido"}).status_code == 403)
r = ca.post("/aplicar-vad", headers=TOK, json={"perfil": {"threshold": 0.01}})
caso("Aplicador: números en vez de perfil => 422 sin eco", r.status_code == 422 and "0.01" not in r.text)
r = ca.post("/aplicar-vad", headers=TOK, json={"perfil": "ruido", "threshold": 0.01, "min_silence_duration_ms": 9999})
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Aplicador: campos extra ignorados; solo valen los del perfil", r.status_code == 200 and r.json()["ok"]
     and vad.leer_vad(y)["valores"] == {"threshold": 0.6, "threshold_low": 0.4, "min_silence_duration_ms": 400.0})
codigo_ap = Path("/app/app/aplicador.py").read_text(encoding="utf-8")
caso("El aplicador sigue con sus 3 rutas de Docker", sorted(re.findall(r"^_RUTA_\w+ = ", codigo_ap, re.M)) == ["_RUTA_JSON = ", "_RUTA_LOGS = ", "_RUTA_RESTART = "])
shutil.copy2(REAL, TMP / ".config.yaml")

# =========================================================================== C. web
print("C. Web (TestClient)")
import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
cw = TestClient(web.app)
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
html = cw.get("/", headers=AUT).text
ini = html.index('<details class="avanzado')
av = html[ini:html.index("</details>", ini)]
caso("Tarjeta «Escucha (VAD)» DENTRO de Avanzado (cerrado), entre Extensions e Historial",
     re.findall(r'id="(sec-[a-z]+)"', av) == ["sec-extensions", "sec-vad", "sec-historial", "sec-clave", "sec-local", "sec-estado", "sec-acerca"] and " open" not in av[:80]
     and 'id="sec-vad"' not in html[:ini])
sec = av[av.index('id="sec-vad"'):av.index('id="sec-historial"')]
caso("3 perfiles como opciones; marcado el actual (Normal)",
     re.findall(r"value='(\w+)'", sec) == ["normal", "ruido", "muy_ruidoso"] and "value='normal' checked" in sec and sec.count(" checked") == 1)
caso("Valores visibles de cada perfil", all(t in sec for t in ("0.5 / 0.3 / 200 ms", "0.6 / 0.4 / 400 ms", "0.8 / 0.6 / 600 ms")))
caso("Descripción de Muy ruidoso y aviso de la tele en la página",
     "~0,5 s a mitad de frase" in sec and "pulsar para hablar o bajar la tele" in sec)
caso("Un «Guardar y aplicar» coral en la tarjeta", re.search(r'<button type="submit" class="aplicar" id="v-guardar">Guardar y aplicar</button>', sec) is not None)
nav = re.search(r'<nav class="resumen".*?</nav>', html, re.S).group(0)
caso("Tarjeta Oído del resumen: «VAD: SileroVAD · perfil Normal»", "VAD: SileroVAD · perfil Normal" in nav)
d = json.loads(re.search(r'id="datos-vad">(.*?)</script>', html).group(1))
caso("datos-vad: actual + nombre/texto de los 3 perfiles", d["actual"] == "normal" and list(d["perfiles"]) == ["normal", "ruido", "muy_ruidoso"])
caso("/api/vad devuelve el estado", cw.get("/api/vad", headers=AUT).json()["perfil"] == "normal")
caso("POST sin JSON => 415", cw.post("/api/vad/aplicar", headers=AUT, content="perfil=ruido").status_code == 415)
caso("POST de otro origen => 403", cw.post("/api/vad/aplicar", headers={**JS, "Origin": "http://malo.example"}, json={"perfil": "ruido"}).status_code == 403)
for malo in ({"perfil": "inventado"}, {"perfil": {"threshold": 0.1}}, {"threshold": 0.1}, ["ruido"]):
    caso(f"Web: {json.dumps(malo)} => 400", cw.post("/api/vad/aplicar", headers=JS, json=malo).status_code == 400)
r = cw.post("/api/vad/aplicar", headers=JS, json={"perfil": "normal"})
caso("Mismo perfil que el actual => no llama al aplicador (sin_cambios)", r.status_code == 200 and r.json().get("sin_cambios") is True)
r = cw.post("/api/vad/aplicar", headers=JS, json={"perfil": "ruido"})
caso("Aplicador caído => 503 y config intacto", r.status_code == 503 and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)

# cadena completa web -> aplicador (en memoria, Docker simulado)
_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
web.TOKEN_APLICADOR = "tok-prueba"
r = cw.post("/api/vad/aplicar", headers=JS, json={"perfil": "muy_ruidoso"})
dj = r.json()
caso("Cadena web → aplicador: OK, pasos 1–6 y estado nuevo «muy_ruidoso»",
     r.status_code == 200 and dj["ok"] and [p["paso"][:2] for p in dj["pasos"]] == ["1.", "2.", "3.", "4.", "5.", "6."]
     and dj["vad"]["perfil"] == "muy_ruidoso", json.dumps(dj, ensure_ascii=False)[:300])
caso("…y la página ya muestra Muy ruidoso marcado", "value='muy_ruidoso' checked" in cw.get("/", headers=AUT).text)
httpx.AsyncClient = _orig
caso("Ningún reinicio real: todos simulados", len(REINICIOS) >= 3)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
