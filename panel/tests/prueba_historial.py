"""Pruebas del Historial de cambios (11/12/2026). Contenedor DESECHABLE con la imagen nueva:
  - el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre copias en /tmp
  - Docker está SIMULADO: no se reinicia nada; la web habla con el aplicador en memoria (ASGI)
La clave real se lee solo para comprobar que NUNCA aparece en ninguna salida ni metadato.
"""

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import httpx
import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TEXTO = REAL.read_text(encoding="utf-8")
CFG = yaml.safe_load(TEXTO)
CLAVE_REAL = CFG["LLM"]["ClaudeLLM"]["api_key"]
FALSA = "CLAVE_FALSA_DE_PRUEBA_HISTORIAL"

TMP = Path(tempfile.mkdtemp())
CONF = TMP / ".config.yaml"
shutil.copy2(REAL, CONF)
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(CONF),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://aplicador"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import cerebro as cb  # noqa: E402
from app import historial as hi  # noqa: E402
from app import musica as mu  # noqa: E402
from app import vad as vd  # noqa: E402
from app import oido as od  # noqa: E402
from app.historial import secretos as _secretos  # noqa: E402
OTRAS_REALES = [v for v in _secretos(CFG).values() if v != CLAVE_REAL and cb.es_clave_real(v)]  # p. ej. la del oído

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


def sin_clave(texto):
    return CLAVE_REAL not in texto and FALSA not in texto and not any(c in texto for c in OTRAS_REALES)


def modo(p):
    return p.stat().st_mode & 0o777


# base fija (el config real cambia cuando se guarda desde el panel): música encendida, tranquila, 30 min; VAD tal cual
BASE = mu.preparar(TEXTO, True, "tranquila", 30) if not (mu.leer_musica(CFG)["encendida"] and mu.leer_musica(CFG)["estilo"] == "tranquila"
                                                        and mu.leer_musica(CFG)["max_minutos"] == 30) else TEXTO
BASE = od.preparar(BASE, "local") if od.leer_oido(yaml.safe_load(BASE))["modo"] != "local" else BASE  # oído fijo en Local

# =========================================================================== A. resumen (puro)
print("A. Resumen en español (funciones puras)")
caso("Sin cambios", hi.resumir(BASE, BASE) == ["sin cambios en la configuración"])
r = hi.resumir(BASE, mu.preparar(BASE, True, "con_ritmo", 45))
caso("Música: estilo y corte", r == ["Música, estilo por defecto: «Tranquila» → «Con ritmo»", "Música, corte: «30 min» → «45 min»"], r)
r = hi.resumir(BASE, mu.preparar(BASE, False, "tranquila", 30))
caso("Música: apagada", r == ["Música: «encendida» → «apagada»"], r)
otro_vad = next(p for p in vd.PERFILES if p != vd.leer_vad(CFG)["perfil"])
r = hi.resumir(BASE, vd.preparar(BASE, otro_vad))
caso("Escucha: perfil", len(r) == 1 and r[0].startswith("Escucha: ") and vd.PERFILES[otro_vad]["nombre"] in r[0], r)
n = cb.preparar(BASE, "groq", "llama-3.3-70b-versatile", FALSA)
r = hi.resumir(BASE, n)
caso("Cerebro: proveedor y modelo + «Clave nueva» sin valor", r[0].startswith("Cerebro: «Claude (Anthropic) · ") and "Groq · llama-3.3-70b-versatile" in r[0]
     and "Clave nueva: cerebro Groq" in r, r)
caso("Cerebro: el resumen no lleva claves", sin_clave(json.dumps(r)))
n2 = cb.preparar(BASE, "claude", CFG["LLM"]["ClaudeLLM"]["model_name"], FALSA)
r = hi.resumir(BASE, n2)
caso("Solo clave de Claude nueva => «Clave nueva: cerebro Claude (Anthropic)»", r == ["Clave nueva: cerebro Claude (Anthropic)"], r)
caso("…sin la clave real ni la nueva", sin_clave(json.dumps(r)))
from app.edicion import leer_campos, preparar as preparar_voz  # noqa: E402
c = leer_campos(CFG)
r = hi.resumir(BASE, preparar_voz(BASE, c["prompt"] + " Sé breve.", "Sevilla", c["velocidad"], c["motor"], c["voz"]))
caso("Personalidad y ciudad", "Personalidad: texto cambiado" in r and any(x.startswith("Ciudad del tiempo: ") and "«Sevilla»" in x for x in r), r)
caso("El texto de la personalidad NO aparece en el resumen", "Sé breve" not in json.dumps(r, ensure_ascii=False))
r = hi.resumir(BASE, BASE.replace("system_error_response:", "system_error_response_x:", 1) if "system_error_response:" in BASE else BASE + "\n# x\n")
caso("Cambio no reconocido => «otros cambios (N líneas)»", len(r) == 1 and r[0].startswith("otros cambios en el archivo ("), r)
caso("YAML roto => frase genérica", hi.resumir(BASE, "a: [") == ["cambios en el archivo (no se puede leer como YAML)"])
caso("secretos(): max_tokens NO es un secreto", not any(k[-1] == "max_tokens" for k in hi.secretos({"LLM": {"X": {"max_tokens": 5, "api_key": "k"}}})))
caso("claves_distintas: placeholder vs placeholder no cuenta", hi.claves_distintas({"LLM": {"X": {"api_key": "你的key"}}}, {"LLM": {"X": {"api_key": "otro你的"}}}) == [])
caso("claves_distintas: Mem0 con nombre legible", hi.claves_distintas({"Memory": {"mem0ai": {"api_key": "CLAVE_FALSA_DE_PRUEBA_MEMCERO_A"}}},
                                                                     {"Memory": {"mem0ai": {"api_key": "CLAVE_FALSA_DE_PRUEBA_MEMCERO_B"}}}) == ["memoria en la nube (Mem0)"])
ahora = datetime.datetime(2026, 12, 11, 12, 0)
caso("Fechas legibles: hoy / ayer / día de la semana / fecha", [hi.fecha_legible(datetime.datetime(2026, 12, d, 10, 37), ahora) for d in (11, 10, 8, 1)]
     == ["hoy 10:37", "ayer 10:37", "el martes 10:37", "01/12/2026 10:37"])

# =========================================================================== B. aplicador
print("B. Aplicador con Docker SIMULADO sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS, LIBRE, MONTADO = [], {"v": True}, {"v": True}
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
ap.estado_conexion = lambda: ({"abierta": False, "segundos_quieto": 300, "libre": True} if LIBRE["v"]
                              else {"abierta": True, "segundos_quieto": 3, "libre": False})
ap.docker_montajes = lambda: [ap.MUSICA_DESTINO, ap.TTS_DESTINO] if MONTADO["v"] else []
CONF.write_text(BASE, encoding="utf-8")
os.chmod(CONF, 0o640)


def guardar(*a):
    time.sleep(1.05)  # sello por segundos: una copia distinta en cada guardado
    return ap.aplicar_musica(*a)


res = guardar(True, "con_ritmo", 45)
bk = TMP / res["backup"]
meta = hi.ruta_meta(bk)
caso("Guardado OK deja copia + metadato", res["ok"] and bk.is_file() and meta.is_file())
caso("Metadato en 600", modo(meta) == 0o600, oct(modo(meta)))
m = json.loads(meta.read_text(encoding="utf-8"))
caso("Metadato: tarjeta, resultado «aplicado», resumen en español", m["tarjeta"] == "Música" and m["resultado"] == "aplicado"
     and m["resumen"] == ["Música, estilo por defecto: «Tranquila» → «Con ritmo»", "Música, corte: «30 min» → «45 min»"], m)
caso("Metadato: solo campos conocidos (sin ruta interna)", set(m) <= {"version", "fecha", "tarjeta", "resultado", "resumen", "restaurada_de"}, set(m))
caso("Metadato sin claves", sin_clave(meta.read_text(encoding="utf-8")))
caso("El paso 2 sigue diciendo 600 y la rotación", "(600; se conservan" in res["pasos"][1]["detalle"], res["pasos"][1])

ap.verificar = lambda antes, t0: {"ok": False, "detalle": "fallo simulado", "errores": [], "estado": ap.docker_estado()}
antes_rb = CONF.read_text(encoding="utf-8")
res_rb = guardar(True, "espacial", 45)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
m_rb = json.loads(hi.ruta_meta(TMP / res_rb["backup"]).read_text(encoding="utf-8"))
caso("Vuelta atrás: metadato «vuelta_atras» y config intacto", res_rb.get("rollback") and m_rb["resultado"] == "vuelta_atras"
     and CONF.read_text(encoding="utf-8") == antes_rb)

# historial con una copia ANTIGUA sin metadato (como las de antes de hoy)
vieja = TMP / ".config.yaml.bak_panel_20261201-090000"
vieja.write_text(mu.preparar(BASE, True, "espacial", 30), encoding="utf-8")
os.chmod(vieja, 0o600)
lst = hi.listar(TMP, CONF, ahora=datetime.datetime.now())
caso("Lista: de la más reciente a la más antigua", [e["copia"] for e in lst] == sorted([e["copia"] for e in lst], reverse=True) and len(lst) == 3)
e_v = lst[-1]
caso("Copia sin metadato: resumen deducido comparando con la siguiente", e_v["deducido"] and e_v["tarjeta"] == ""
     and e_v["resumen"] == ["Música, estilo por defecto: «Espacial» → «Tranquila»"], e_v)
caso("Fecha legible de la copia antigua", e_v["fecha"] == "01/12/2026 09:00", e_v["fecha"])
caso("Entrada con resultado vuelta atrás => texto para la web", lst[0]["resultado"] == "vuelta_atras" and "vuelta atrás" in lst[0]["resultado_texto"])
caso("es_actual: la copia del guardado fallido es igual que el config actual", lst[0]["es_actual"] is True and lst[1]["es_actual"] is False)
caso("Lista sin claves", sin_clave(json.dumps(lst)))

print("B2. Rotación con metadatos")
huerfano = TMP / ".config.yaml.bak_panel_20250101-000000.json"
huerfano.write_text("{}", encoding="utf-8")
raro = TMP / ".config.yaml.bak_panel_20250101-000000.json.otro"
raro.write_text("x", encoding="utf-8")
enlace = TMP / ".config.yaml.bak_panel_20250102-000000.json"
os.symlink("/etc/hostname", enlace)
for i in range(12):
    p = TMP / f".config.yaml.bak_panel_202511{10 + i:02d}-120000"
    p.write_text(BASE, encoding="utf-8")
    hi.escribir_meta(p, {"version": 1, "tarjeta": "Música", "resultado": "aplicado", "resumen": ["x"]})
    os.chmod(hi.ruta_meta(p), 0o644)
rot = ap.rotar_backups(None, conservar=10)
quedan = sorted(p.name for p in TMP.iterdir() if hi.BAK_PANEL_RE.match(p.name))
metas = sorted(p.name for p in TMP.iterdir() if hi.META_RE.match(p.name) and not p.is_symlink())
caso("Rotación: quedan 10 copias", len(quedan) == 10, quedan)
caso("Rotación: cada copia borrada se lleva su metadato", all(hi.ruta_meta(TMP / b).exists() is False for b in rot["borradas"]) and len(rot["borradas"]) == 5)
caso("Rotación: metadatos solo de copias vivas (huérfano borrado)", all(m[:-5] in quedan for m in metas) and not huerfano.exists() and rot["metadatos_huerfanos"] >= 1)
caso("Rotación: metadatos que quedan en 600", all(modo(TMP / m) == 0o600 for m in metas))
caso("Rotación: no toca nombres raros ni enlaces", raro.exists() and enlace.is_symlink())
raro.unlink()
enlace.unlink()

print("B3. Restaurar")
for malo in ("../.config.yaml", ".config.yaml", "/etc/passwd", ".config.yaml.bak_panel_2026121-1", ".config.yaml.bak_panel_20991231-000000", "", None):
    r = ap.restaurar(malo)
    caso(f"Nombre {malo!r} => rechazo sin tocar nada", not r["ok"] and "no se ha cambiado nada" in r["pasos"][-1]["detalle"])
os.symlink(str(CONF), TMP / ".config.yaml.bak_panel_20261130-000000")
caso("Enlace con nombre válido => rechazo", not ap.restaurar(".config.yaml.bak_panel_20261130-000000")["ok"])
(TMP / ".config.yaml.bak_panel_20261130-000000").unlink()
(TMP / ".config.yaml.bak_panel_20261129-000000").write_text("a: [", encoding="utf-8")
caso("Copia con YAML roto => rechazo", not ap.restaurar(".config.yaml.bak_panel_20261129-000000")["ok"])
(TMP / ".config.yaml.bak_panel_20261129-000000").unlink()

objetivo = TMP / bk.name  # la versión de antes del guardado «con ritmo 45»: tranquila 30
if not objetivo.exists():  # la rotación de arriba puede haberla borrado: se recrea igual
    objetivo.write_text(BASE, encoding="utf-8")
actual = CONF.read_text(encoding="utf-8")
LIBRE["v"] = False
n0 = len(REINICIOS)
r = ap.restaurar(objetivo.name)
caso("Robot en uso => NO restaura (ni copia ni reinicio)", not r["ok"] and r.get("robot_ocupado") and CONF.read_text(encoding="utf-8") == actual
     and len(REINICIOS) == n0, r["pasos"])
LIBRE["v"] = True
MONTADO["v"] = False
r = ap.restaurar(objetivo.name)
caso("Copia con música encendida y plugin sin montar => rechazo", not r["ok"] and any(p["paso"] == "0. Música" for p in r["pasos"]))
MONTADO["v"] = True

copia_clave = TMP / ".config.yaml.bak_panel_20261128-000000"
copia_clave.write_text(cb.preparar(objetivo.read_text(encoding="utf-8"), "claude", CFG["LLM"]["ClaudeLLM"]["model_name"], FALSA), encoding="utf-8")
r = ap.restaurar(copia_clave.name)
caso("Clave distinta => pide confirmación, dice DÓNDE y no escribe", not r["ok"] and r.get("necesita_confirmacion")
     and r["claves"] == ["cerebro Claude (Anthropic)"] and CONF.read_text(encoding="utf-8") == actual and len(REINICIOS) == n0, r)
caso("…sin mostrar ninguna clave", sin_clave(json.dumps(r)))
r = ap.restaurar(copia_clave.name, confirmar_claves=True)
caso("Confirmado => restaura la copia byte a byte", r["ok"] and CONF.read_text(encoding="utf-8") == copia_clave.read_text(encoding="utf-8"), r.get("pasos"))
caso("…con su propia copia de seguridad (se puede deshacer)", (TMP / r["backup"]).read_text(encoding="utf-8") == actual)
mr = json.loads(hi.ruta_meta(TMP / r["backup"]).read_text(encoding="utf-8"))
caso("…metadato: tarjeta Historial, restaurada_de y resumen", mr["tarjeta"] == "Historial" and mr["restaurada_de"] == copia_clave.name
     and mr["resultado"] == "aplicado" and "Clave nueva: cerebro Claude (Anthropic)" in mr["resumen"], mr)
caso("…respuesta y metadato sin claves", sin_clave(json.dumps(r)) and sin_clave(json.dumps(mr)))
caso("…permisos del config conservados (640)", modo(CONF) == 0o640, oct(modo(CONF)))
r = ap.restaurar(copia_clave.name, confirmar_claves=True)
caso("Restaurar la versión que ya está => sin cambios, sin reinicio", not r["ok"] and r.get("sin_cambios"))
n1 = len(REINICIOS)
time.sleep(1.05)
r = ap.restaurar(objetivo.name, confirmar_claves=True)
caso("Deshacer la restauración (volver a la de antes)", r["ok"] and len(REINICIOS) == n1 + 1)
ap.verificar = lambda antes, t0: {"ok": False, "detalle": "fallo simulado", "errores": [], "estado": ap.docker_estado()}
antes_f = CONF.read_text(encoding="utf-8")
time.sleep(1.05)
r = ap.restaurar(copia_clave.name, confirmar_claves=True)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
caso("Si el robot no arranca con la versión restaurada => vuelta atrás automática", r.get("rollback") and CONF.read_text(encoding="utf-8") == antes_f)

# =========================================================================== C. web
print("C. Web (TestClient) hablando con el aplicador en memoria")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
cw = TestClient(web.app)
html = cw.get("/", headers=AUT).text
ini_av = html.index('<details class="avanzado')
av = html[ini_av:html.index("</details>", ini_av)]
caso("Tarjeta «Historial de cambios» dentro de Avanzado, tras Escucha", re.findall(r'id="(sec-[a-z]+)"', av) == ["sec-extensions", "sec-vad", "sec-historial", "sec-clave", "sec-local", "sec-estado", "sec-acerca"])
seccion = av[av.index('id="sec-historial"'):av.index('id="sec-clave"')]
caso("La tarjeta no trae formularios ni botones en el HTML (los pinta el JS)", "<form" not in seccion and "<button" not in seccion and "<input" not in seccion)
caso("Explica que cada versión es la de JUSTO ANTES y que hace falta el robot libre", "justo antes" in seccion and "robot libre" in seccion)
caso("Resumen de Avanzado menciona historial", "escucha, historial, contraseña, local" in html)
caso("JS: botón «Volver a esta versión» y confirmación de clave", "Volver a esta versión" in html and "necesita_confirmacion" in html and "no se muestra" in html)
r = cw.get("/api/historial", headers=AUT)
d = r.json()
caso("GET /api/historial 200 con entradas", r.status_code == 200 and d["ok"] and len(d["entradas"]) >= 5, d.get("error"))
caso("…solo campos de la lista blanca", all(set(e) == set(web._CAMPOS_HIST) for e in d["entradas"]))
caso("…sin claves", sin_clave(r.text))
caso("Sin auth => 401", cw.get("/api/historial").status_code == 401)
r = cw.post("/api/historial/restaurar", headers={**JS, "Origin": "http://evil.example"}, content=json.dumps({"copia": objetivo.name}))
caso("CSRF: Origin ajeno => 403", r.status_code == 403)
r = cw.post("/api/historial/restaurar", headers=AUT, content="copia=x")
caso("No-JSON => 415", r.status_code == 415)
for malo in ({"copia": "../../etc/passwd"}, {"copia": 5}, {"copia": objetivo.name, "confirmar_claves": "si"}, []):
    r = cw.post("/api/historial/restaurar", headers=JS, content=json.dumps(malo))
    caso(f"Petición {str(malo)[:40]} => 400", r.status_code == 400)
LIBRE["v"] = False
r = cw.post("/api/historial/restaurar", headers=JS, content=json.dumps({"copia": copia_clave.name}))
caso("Web: robot en uso => no restaura y lo dice", r.status_code == 200 and not r.json()["ok"] and r.json().get("robot_ocupado"))
LIBRE["v"] = True
r = cw.post("/api/historial/restaurar", headers=JS, content=json.dumps({"copia": copia_clave.name}))
caso("Web: clave distinta => necesita_confirmacion con el sitio, sin la clave", r.json().get("necesita_confirmacion") and r.json()["claves"] == ["cerebro Claude (Anthropic)"]
     and sin_clave(r.text))
time.sleep(1.05)
r = cw.post("/api/historial/restaurar", headers=JS, content=json.dumps({"copia": copia_clave.name, "confirmar_claves": True}))
caso("Web: confirmado => restaurado", r.status_code == 200 and r.json()["ok"] and CONF.read_text(encoding="utf-8") == copia_clave.read_text(encoding="utf-8"), r.text[:300])
caso("Web: respuesta sin claves", sin_clave(r.text))
httpx.AsyncClient = _orig
todos = "".join(p.read_text(encoding="utf-8") for p in TMP.iterdir() if hi.META_RE.match(p.name))
caso("Ningún metadato contiene claves", sin_clave(todos))
caso("Todos los metadatos y copias en 600", all(modo(p) == 0o600 for p in TMP.iterdir() if hi.META_RE.match(p.name) or hi.BAK_PANEL_RE.match(p.name)))

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
