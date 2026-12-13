"""Pruebas de la tarjeta «Conectar tu robot» (punto 9) y del nombre amable de la voz en el resumen (punto 11), 12/12/2026.
Contenedor DESECHABLE: el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre una copia en /tmp. El aplicador
está SIMULADO (MockTransport): no se lee el log real del robot.
"""

import base64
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
TMP = Path(tempfile.mkdtemp())
CONF = TMP / ".config.yaml"
shutil.copy2(REAL, CONF)
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(CONF),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://aplicador"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import aplicador as ap  # noqa: E402
from app import historial as hi  # noqa: E402
from app import main as web  # noqa: E402
from app.edicion import preparar as preparar_voz, leer_campos  # noqa: E402

CFG = yaml.safe_load(CONF.read_text(encoding="utf-8"))
REALES = [v for v in hi.secretos(CFG).values() if len(v) >= 8]
FALLOS, N = [], 0


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    d = re.sub(r"\b(gsk_|sk-|xai-|m0-)[A-Za-z0-9_\-]{6,}", r"\1<clave>", str(detalle))
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {d}" if detalle and not cond else ""))


# =========================================================================== A. dirección OTA
print("A. Dirección OTA (de server.vision_explain)")
caso("IP y puerto OTA => http://IP:puerto/xiaozhi/ota/",
     web.url_ota({"server": {"vision_explain": "http://10.0.0.7:8003/mcp/vision/explain"}}) == "http://10.0.0.7:8003/xiaozhi/ota/")
caso("Otro puerto OTA (de .env) => se respeta", web.url_ota({"server": {"vision_explain": "http://10.0.0.7:9103/mcp/vision/explain"}})
     == "http://10.0.0.7:9103/xiaozhi/ota/")
for malo in ("", None, "http://nombre:8003/mcp/vision/explain", "https://10.0.0.7:8003/mcp/vision/explain",
             "http://10.0.0.7:8003/otra", "http://10.0.0.7:8003/mcp/vision/explain<script>"):
    caso(f"Sin la forma esperada ({malo!r}) => vacía", web.url_ota({"server": {"vision_explain": malo}}) == "")
caso("Sin sección server => vacía", web.url_ota({}) == "")

# =========================================================================== B. última conexión (log simulado)
print("B. Última conexión (solo horas del log)")
T0 = 1_800_000_000.0


def linea(seg, texto):
    import datetime
    return datetime.datetime.fromtimestamp(T0 + seg, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f000Z") + " " + texto


r = ap.ultima_conexion([], ahora=T0)
caso("Sin líneas => nunca conectado", r == {"conectado_ahora": False, "segundos": None, "ventana_dias": 7}, r)
r = ap.ultima_conexion([linea(-120, "250101 [core.api.ota_handler]-INFO-OTA请求设备ID: aa:bb:cc:dd:ee:ff")], ahora=T0)
caso("OTA hace 120 s => segundos 120, no conectado ahora", r["segundos"] == 120 and r["conectado_ahora"] is False, r)
caso("…la respuesta no lleva el identificador del dispositivo", "aa:bb" not in json.dumps(r))
r = ap.ultima_conexion([linea(-60, "x conn - Headers: {...}")], ahora=T0)
caso("Websocket abierto (sin cerrar) => conectado ahora", r["conectado_ahora"] is True and r["segundos"] == 60, r)
r = ap.ultima_conexion([linea(-60, "x conn - Headers: {...}"), linea(-30, "x 客户端断开连接")], ahora=T0)
caso("Abierto y luego cerrado => no conectado ahora, última hace 60 s", r["conectado_ahora"] is False and r["segundos"] == 60, r)
r = ap.ultima_conexion(["sin fecha OTA请求设备ID", linea(-5, "otra cosa")], ahora=T0)
caso("Líneas sin fecha o sin señal => se ignoran", r["segundos"] is None, r)

# =========================================================================== C. web
print("C. Web (TestClient, aplicador simulado)")
from fastapi.testclient import TestClient  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
RESP = {"v": {"conectado_ahora": False, "segundos": 3700, "ventana_dias": 7, "extra": "aa:bb:cc"}}


def enrutar(req):
    if req.url.path == "/robot/conexion":
        return httpx.Response(200, json=RESP["v"])
    return httpx.Response(404, json={})


web._aplicador = lambda: httpx.Client(base_url="http://aplicador", transport=httpx.MockTransport(enrutar))
cw = TestClient(web.app)
CONF.write_text(CONF.read_text(encoding="utf-8").replace(
    str(CFG["server"]["vision_explain"]), "http://10.9.8.7:8003/mcp/vision/explain"), encoding="utf-8")
html = cw.get("/", headers=AUT).text
ed = html[html.index('<div class="editables">'):html.index('<details class="avanzado')]
caso("La tarjeta «Conectar tu robot» es la primera editable", re.findall(r'id="(sec-[a-z]+)"', ed)[:1] == ["sec-conectar"])
sec = ed[ed.index('id="sec-conectar"'):ed.index('id="sec-personalidad"')]
caso("Muestra la dirección OTA en un campo de solo lectura", re.search(r'<input[^>]*id="ota-url"[^>]*readonly', sec) is not None
     and 'value="http://10.9.8.7:8003/xiaozhi/ota/"' in sec, sec[:600])
caso("Botón «Copiar» y estado", 'id="ota-copiar"' in sec and 'id="ota-estado"' in sec)
_js = html[html.index("fetch('/api/robot/conexion')"):][:900]
caso("Etiqueta verde «conectado» SOLO con un robot conectado ahora", _js.count('badge si') == 1
     and "if (d.conectado_ahora) est.innerHTML = '<span class=\"badge si\">conectado</span>" in _js)
caso("Conectado hace un rato => gris «última conexión»; nunca => gris «sin conectar»",
     "(d.segundos != null) est.innerHTML = '<span class=\"badge off\">última conexión</span>" in _js
     and "(d.conectado_ahora === false) est.innerHTML = '<span class=\"badge off\">sin conectar</span>" in _js)
caso("Pasos cortos (lista numerada)", '<ol class="pasos' in sec and sec.count("<li>") >= 3)
caso("Paso 2: red del robot con los dos nombres (oficial y Latiddo) y aviso de que puede variar",
     'Conéctate a la red que crea el robot (<span class="mono">Xiaozhi-XXXX</span> con el firmware oficial, '
     '<span class="mono">Latiddo-XXXX</span> con el firmware de Latiddo; el nombre puede variar según el firmware) '
     'y abre <span class="mono">http://192.168.4.1</span>.' in sec, sec[-900:])
caso("La página no lleva claves", not any(c in html for c in REALES))
r = cw.get("/api/robot/conexion", headers=AUT)
caso("/api/robot/conexion: solo los 3 campos (nada del dispositivo)", r.status_code == 200 and r.json() == {"conectado_ahora": False, "segundos": 3700, "ventana_dias": 7}, r.text)
web._aplicador = lambda: (_ for _ in ()).throw(httpx.ConnectError("x"))
r = cw.get("/api/robot/conexion", headers=AUT)
caso("Aplicador caído => 503 con estado desconocido", r.status_code == 503 and r.json()["conectado_ahora"] is None, r.text)
caso("Sin usuario => 401", cw.get("/api/robot/conexion").status_code == 401)

# =========================================================================== D. nombre amable de la voz (punto 11)
print("D. Resumen de Voz con el nombre amable")
c = leer_campos(CFG)
texto = preparar_voz(CONF.read_text(encoding="utf-8"), c["prompt"], c["ciudad"], c["velocidad"], "piper", "es_ES-sharvard-medium-voz2")
s = web.build_summary(yaml.safe_load(texto))
caso("build_summary: nombre «Sharvard · voz 2 · mujer»", s["voz"].get("nombre") == "Sharvard · voz 2 · mujer", s["voz"])
fila = web.fila_resumen(s, None)
caso("La tarjeta-resumen muestra el nombre amable, no el técnico", '<span class="val" title="Sharvard · voz 2 · mujer">Sharvard · voz 2 · mujer</span>' in fila, fila[:800])
s2 = web.build_summary({**yaml.safe_load(texto), "TTS": {**yaml.safe_load(texto)["TTS"], "OpenAITTS": {**yaml.safe_load(texto)["TTS"]["OpenAITTS"], "voice": "voz-rara"}}})
caso("Voz sin nombre conocido => se muestra la técnica", s2["voz"].get("nombre") == "" and "voz-rara" in web.fila_resumen(s2, None))

# =========================================================================== E. Piper por la red interna (punto 5)
print("E. Piper por la red interna de Docker")
caso("http://piper-tts:5000/… => «local» (este equipo)", web.locality({"api_url": "http://piper-tts:5000/v1/audio/speech"}) == ("local", "este equipo · piper-tts:5000"))
caso("Un dominio de internet sigue siendo «nube»", web.locality({"api_url": "https://api.example.com/v1"})[0] == "nube")
caso("Una IP privada sigue siendo «red local»", web.locality({"api_url": "http://10.0.0.5:8001/v1"})[0] == "local")

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
