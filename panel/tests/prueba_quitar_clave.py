"""Pruebas de «Quitar clave» (punto 12, 12/12/2026). Contenedor DESECHABLE con la imagen nueva:
  - el .config.yaml real se monta en SOLO LECTURA; se trabaja sobre una copia en /tmp en la que TODAS las claves reales
    se sustituyen antes por claves FALSAS (la prueba nunca escribe ni tacha una clave real)
  - Docker está SIMULADO: no se reinicia nada; la web habla con el aplicador en memoria (ASGI)
"""

import base64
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
TEXTO_REAL = REAL.read_text(encoding="utf-8")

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
from app import memoria as mm  # noqa: E402
from app import oido as od  # noqa: E402
from app import quitar_clave as qc  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

REALES = sorted({v for v in hi.secretos(yaml.safe_load(TEXTO_REAL)).values() if cb.es_clave_real(v)}, key=len, reverse=True)
FALSAS = {"claude": "prueba-quitar-claude-abcdefghijk0123", "groq_llm": "prueba-quitar-groqllm-abcdefghijk0123",
          "groq_asr": "prueba-quitar-groqasr-abcdefghijk0123", "mem0": "prueba-quitar-mem0-abcdefghijk0123",
          "nueva": "prueba-quitar-nueva-abcdefghijk0123"}

FALLOS, N = [], 0


def tapar_detalle(detalle):
    return re.sub(r"\b(gsk_|sk-|xai-|m0-)[A-Za-z0-9_\-]{6,}", r"\1<clave>", str(detalle))


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {tapar_detalle(detalle)}" if detalle and not cond else ""))


def sin_clave(texto, *extra):
    return not any(c in texto for c in REALES + list(extra))


def modo(p):
    return p.stat().st_mode & 0o777


# base: claves reales -> vacías; luego claves FALSAS conocidas. Cerebro Claude, oído Groq (nube), memoria local.
BASE = TEXTO_REAL
for c in REALES:
    BASE = BASE.replace(c, "")
caso("La base de pruebas no contiene ninguna clave real", sin_clave(BASE))
modelo_claude = (yaml.safe_load(BASE)["LLM"].get("ClaudeLLM") or {}).get("model_name") or "claude-haiku-5-5"
BASE = cb.preparar(BASE, "groq", "llama-3.3-70b-versatile", FALSAS["groq_llm"])
BASE = cb.preparar(BASE, "claude", modelo_claude, FALSAS["claude"])            # en uso: Claude; Groq con clave, sin usar
BASE = od.preparar(BASE, "nube", "groq", od.PROVEEDORES["groq"]["modelo_defecto"], FALSAS["groq_asr"])
if mm.leer_memoria(yaml.safe_load(BASE))["modo"] != "local":
    BASE = mm.preparar(BASE, "local", None)
CB = yaml.safe_load(BASE)
caso("Base: Claude en uso, Groq (cerebro) guardado, oído Groq en uso",
     CB["selected_module"]["LLM"] == "ClaudeLLM" and cb.clave_guardada(CB, "groq") == FALSAS["groq_llm"]
     and CB["selected_module"]["ASR"] == od.PROVEEDORES["groq"]["bloque"])

# =========================================================================== A. funciones puras
print("A. Funciones puras")
n, ob = qc.preparar(BASE, "cerebro", "claude")
cn = yaml.safe_load(n)
caso("Cerebro en uso: clave vacía y pasa a SinCerebroLLM", ob["en_uso"] and cn["LLM"]["ClaudeLLM"]["api_key"] == ""
     and cn["selected_module"]["LLM"] == "SinCerebroLLM" and cn["LLM"]["SinCerebroLLM"]["type"] == "sin_cerebro")
caso("…el modelo de Claude se conserva", cn["LLM"]["ClaudeLLM"].get("model_name") == CB["LLM"]["ClaudeLLM"].get("model_name"))
caso("…el resto de claves (Groq) intacto", cb.clave_guardada(cn, "groq") == FALSAS["groq_llm"])
caso("…los comentarios del archivo se conservan", sum(1 for l in BASE.split("\n") if l.lstrip().startswith("#"))
     <= sum(1 for l in n.split("\n") if l.lstrip().startswith("#")))
r = hi.resumir(BASE, n)
caso("Resumen: «Cerebro: … → «sin elegir»» y «Clave quitada»", any(x.startswith("Cerebro: «Claude (Anthropic)") and x.endswith("«sin elegir»") for x in r)
     and "Clave quitada: cerebro Claude (Anthropic)" in r and not any(x.startswith("Clave nueva") for x in r), r)
caso("Resumen sin claves", sin_clave(json.dumps(r), *FALSAS.values()))

n2, ob2 = qc.preparar(BASE, "cerebro", "groq")
c2 = yaml.safe_load(n2)
caso("Cerebro NO en uso: solo se vacía su clave; el en uso sigue", not ob2["en_uso"] and c2["selected_module"]["LLM"] == "ClaudeLLM"
     and c2["LLM"]["GroqLLM"]["api_key"] == "" and c2["LLM"].get("SinCerebroLLM") == CB["LLM"].get("SinCerebroLLM"))
dif = [l for l in __import__("difflib").unified_diff(BASE.split("\n"), n2.split("\n"), lineterm="", n=0) if l[:1] in "+-" and not l.startswith(("+++", "---"))]
caso("…cambia exactamente 1 línea", len(dif) == 2, dif)

# dos veces seguidas (el bloque SinCerebroLLM no se duplica)
n3 = cb.preparar(n, "groq", "llama-3.3-70b-versatile", None)
n4, _ = qc.preparar(n3, "cerebro", "groq")
caso("Quitar dos cerebros seguidos: un solo bloque SinCerebroLLM", n4.count("  SinCerebroLLM:") == 1 and yaml.safe_load(n4)["selected_module"]["LLM"] == "SinCerebroLLM")

for args, que in ((("cerebro", "openai"), "sin clave guardada"), (("cerebro", "nada"), "proveedor inexistente"),
                  (("vad", None), "tarjeta sin claves"), (("memoria", None), "Mem0 sin clave")):
    try:
        qc.preparar(BASE, *args)
        caso(f"Rechaza: {que}", False)
    except ErrorEdicion as exc:
        caso(f"Rechaza: {que}", sin_clave(str(exc), *FALSAS.values()), str(exc))

n5, ob5 = qc.preparar(BASE, "oido", "groq")
c5 = yaml.safe_load(n5)
caso("Oído en uso: clave vacía y vuelve a Vosk", ob5["en_uso"] and c5["selected_module"]["ASR"] == od.LOCAL["bloque"]
     and od.clave_guardada(c5, "groq") is None)
caso("…la clave del Cerebro Groq (otra ruta) no se toca", cb.clave_guardada(c5, "groq") == FALSAS["groq_llm"])
caso("…resumen «Oído: … → «Vosk (local)»» y «Clave quitada: oído…»", "Clave quitada: oído en la nube (Groq)" in hi.resumir(BASE, n5)
     and any(x.startswith("Oído: ") and "Vosk" in x for x in hi.resumir(BASE, n5)), hi.resumir(BASE, n5))

bm = mm.preparar(BASE, "nube", FALSAS["mem0"])
n6, ob6 = qc.preparar(bm, "memoria")
c6 = yaml.safe_load(n6)
caso("Mem0 en uso: clave vacía y memoria Off", ob6["en_uso"] and mm.leer_memoria(c6)["modo"] == "off" and mm.clave_guardada(c6) is None)
n7, ob7 = qc.preparar(mm.preparar(bm, "local", None), "memoria")
caso("Mem0 sin usar: memoria sigue en Local", not ob7["en_uso"] and mm.leer_memoria(yaml.safe_load(n7))["modo"] == "local")

# tachar
k = FALSAS["claude"]
t, nlin = qc.tachar(f'a:\n  b:\n    api_key: {k}\n    otra: "{k}"  # comentario\n    x: 1\n', k)
caso("tachar: valor con y sin comillas -> marcador; comentario conservado", nlin == 2 and k not in t and t.count(qc.MARCADOR) == 2
     and "# comentario" in t and yaml.safe_load(t)["a"]["b"]["api_key"] == qc.MARCADOR, t)
try:
    qc.tachar(f"a:\n  url: http://x/?key={k}\n", k)
    caso("tachar: clave dentro de otro texto => error (no se toca a ciegas)", False)
except ErrorEdicion as exc:
    caso("tachar: clave dentro de otro texto => error (no se toca a ciegas)", k not in str(exc))
caso("tachar: sin la clave => 0 cambios", qc.tachar("a: 1\n", k) == ("a: 1\n", 0))
caso("El marcador no cuenta como clave real", not cb.es_clave_real(qc.MARCADOR))

# rellenar_marcadores
copia_uso, _ = qc.tachar(BASE, FALSAS["claude"])          # copia que USABA Claude
caso("Copia tachada: marcador en Claude", qc.marcadores(yaml.safe_load(copia_uso)) == [("LLM", "ClaudeLLM", "api_key")])
_, faltan = qc.rellenar_marcadores(copia_uso, yaml.safe_load(n))
caso("Rellenar: la copia usaba Claude y ahora no hay clave => falta «Cerebro (Claude…)»", faltan == ["Cerebro (Claude (Anthropic))"], faltan)
ahora_con = cb.preparar(n, "claude", modelo_claude, FALSAS["nueva"])
t, faltan = qc.rellenar_marcadores(copia_uso, yaml.safe_load(ahora_con))
caso("Rellenar: hay clave actual => se usa la actual (no la vieja)", not faltan and yaml.safe_load(t)["LLM"]["ClaudeLLM"]["api_key"] == FALSAS["nueva"]
     and qc.MARCADOR not in t)
copia_sin, _ = qc.tachar(BASE, FALSAS["groq_llm"])          # copia con Groq guardado pero sin usar
t, faltan = qc.rellenar_marcadores(copia_sin, yaml.safe_load(n2))
caso("Rellenar: la copia no usaba ese bloque y no hay clave => queda vacía", not faltan and yaml.safe_load(t)["LLM"]["GroqLLM"]["api_key"] == "")

# =========================================================================== B. aplicador
print("B. Aplicador con Docker SIMULADO")
import app.aplicador as ap  # noqa: E402

REINICIOS, MONTADO = [], {"v": False}
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
ap.estado_conexion = lambda: {"abierta": False, "segundos_quieto": 300, "libre": True}
ap.docker_montajes = lambda: [ap.MUSICA_DESTINO, ap.TTS_DESTINO, od.ASR_DESTINO] + ([ap.SIN_CEREBRO_DESTINO] if MONTADO["v"] else [])
CONF.write_text(BASE, encoding="utf-8")
os.chmod(CONF, 0o640)
for p in TMP.iterdir():
    if p.name.startswith(".config.yaml.bak"):
        p.unlink()
# copias previas: una del Historial con la clave, una de setup.sh con la clave, otra copia manual que NO se toca
(TMP / ".config.yaml.bak_panel_20260101-000000").write_text(BASE, encoding="utf-8")
(TMP / ".config.yaml.bak_setup_20260101-000001").write_text(BASE, encoding="utf-8")
(TMP / ".config.yaml.bak_manual").write_text(BASE, encoding="utf-8")
for p in TMP.iterdir():
    if p.name.startswith(".config.yaml.bak"):
        os.chmod(p, 0o600)

r = ap.aplicar_quitar_clave("cerebro", "claude")
caso("Cerebro en uso sin el proveedor sin_cerebro montado => rechazado sin escribir", not r["ok"] and CONF.read_text(encoding="utf-8") == BASE
     and "sin_cerebro" in json.dumps(r, ensure_ascii=False) and not REINICIOS, r)
MONTADO["v"] = True
time.sleep(1.05)
r = ap.aplicar_quitar_clave("cerebro", "claude")
cfg = yaml.safe_load(CONF.read_text(encoding="utf-8"))
caso("Con el proveedor montado => aplicado y reiniciado", r["ok"] and cfg["selected_module"]["LLM"] == "SinCerebroLLM" and len(REINICIOS) == 1, r)
caso("La respuesta no lleva ninguna clave", sin_clave(json.dumps(r, ensure_ascii=False), *FALSAS.values()))
caso("Paso «6. Copias del Historial» OK", any(p["paso"] == "6. Copias del Historial" and p["ok"] for p in r["pasos"]), r["pasos"])
bak = TMP / r["backup"]
caso("Ninguna copia del Historial ni de setup.sh conserva la clave", all(FALSAS["claude"] not in p.read_text(encoding="utf-8")
     for p in TMP.iterdir() if ap.BAK_TACHAR_RE.match(p.name)))
caso("…la copia nueva (la de antes de quitar) lleva el marcador", qc.MARCADOR in bak.read_text(encoding="utf-8"))
caso("…las demás claves siguen en las copias", FALSAS["groq_llm"] in bak.read_text(encoding="utf-8"))
caso("Una copia que no es del Historial ni de setup.sh no se toca", FALSAS["claude"] in (TMP / ".config.yaml.bak_manual").read_text(encoding="utf-8"))
caso("Copias en 600", all(modo(p) == 0o600 for p in TMP.iterdir() if ap.BAK_TACHAR_RE.match(p.name)))
m = json.loads(hi.ruta_meta(bak).read_text(encoding="utf-8"))
caso("Historial: tarjeta Cerebro, «Clave quitada» en el resumen", m["tarjeta"] == "Cerebro" and "Clave quitada: cerebro Claude (Anthropic)" in m["resumen"], m)
lista = hi.listar(TMP, CONF)
caso("El Historial lista la entrada sin claves", lista[0]["copia"] == bak.name and sin_clave(json.dumps(lista, ensure_ascii=False), *FALSAS.values()))

time.sleep(1.05)
r = ap.restaurar(bak.name)
caso("Restaurar la versión que usaba Claude sin clave actual => pide volver a ponerla, no escribe",
     not r["ok"] and r.get("faltan_claves") == ["Cerebro (Claude (Anthropic))"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["LLM"] == "SinCerebroLLM", r)
caso("…sin claves en la respuesta", sin_clave(json.dumps(r, ensure_ascii=False), *FALSAS.values()))
time.sleep(1.05)
r = ap.aplicar_cerebro("claude", modelo_claude, FALSAS["nueva"])
caso("Volver a poner una clave (nueva) en el Cerebro", r["ok"] and cb.clave_guardada(yaml.safe_load(CONF.read_text(encoding="utf-8")), "claude") == FALSAS["nueva"], r)
time.sleep(1.05)
from app import vad as vd  # noqa: E402  (un cambio más, para que restaurar siempre tenga algo que hacer)
otro = next(x for x in vd.PERFILES if x != vd.leer_vad(yaml.safe_load(CONF.read_text(encoding="utf-8")))["perfil"])
caso("Otro cambio cualquiera (escucha)", ap.aplicar_vad(otro)["ok"])
time.sleep(1.05)
r = ap.restaurar(bak.name)
cfg = yaml.safe_load(CONF.read_text(encoding="utf-8"))
caso("Ahora restaurar funciona y usa la clave ACTUAL", r["ok"] and cfg["selected_module"]["LLM"] == "ClaudeLLM"
     and cfg["LLM"]["ClaudeLLM"]["api_key"] == FALSAS["nueva"] and qc.MARCADOR not in CONF.read_text(encoding="utf-8"), r)

time.sleep(1.05)
r = ap.aplicar_quitar_clave("oido", "groq")
cfg = yaml.safe_load(CONF.read_text(encoding="utf-8"))
caso("Oído en uso => Vosk; clave tachada en las copias", r["ok"] and cfg["selected_module"]["ASR"] == od.LOCAL["bloque"]
     and all(FALSAS["groq_asr"] not in p.read_text(encoding="utf-8") for p in TMP.iterdir() if ap.BAK_TACHAR_RE.match(p.name)), r)
r = ap.aplicar_quitar_clave("oido", "groq")
caso("Quitarla otra vez => «no hay ninguna clave», sin escribir", not r["ok"] and "No hay ninguna clave" in json.dumps(r, ensure_ascii=False))

# misma clave en dos sitios: aviso
time.sleep(1.05)
CONF.write_text(od.preparar(CONF.read_text(encoding="utf-8"), "nube", "groq", od.PROVEEDORES["groq"]["modelo_defecto"], FALSAS["groq_llm"]), encoding="utf-8")
r = ap.aplicar_quitar_clave("cerebro", "groq")
caso("Misma clave en el oído: se quita del cerebro y avisa de dónde sigue", r["ok"] and any(p["paso"] == "Aviso" and "oído" in p["detalle"] for p in r["pasos"])
     and od.clave_guardada(yaml.safe_load(CONF.read_text(encoding="utf-8")), "groq") == FALSAS["groq_llm"], r.get("pasos"))
caso("…sin claves en la respuesta", sin_clave(json.dumps(r, ensure_ascii=False), *FALSAS.values()))

# restaurar una copia sin cerebro con el proveedor desmontado
sin = [p for p in TMP.iterdir() if ap.BAK_PANEL_RE.match(p.name)
       and yaml.safe_load(p.read_text(encoding="utf-8"))["selected_module"]["LLM"] == "SinCerebroLLM"]
caso("Hay una copia «sin cerebro» en el Historial", bool(sin))
if sin:
    sin = sin[0]
    MONTADO["v"] = False
    r = ap.restaurar(sin.name, confirmar_claves=True)
    caso("Restaurar una versión «sin cerebro» sin el proveedor montado => rechazado", not r["ok"] and "sin_cerebro" in json.dumps(r, ensure_ascii=False), r)
    MONTADO["v"] = True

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
caso("La página tiene los 3 botones «Quitar clave» (ocultos hasta que haya clave)",
     all(f'id="{x}-quitar-fila" hidden' in html and f'id="{x}-quitar"' in html for x in ("c", "o", "m")))
caso("…y el JS común con confirmación", "window.latiddoQuitar" in html and "confirm('Quitar la clave de '" in html)
caso("La página no lleva claves", sin_clave(html, *FALSAS.values()))
caso("Sin JSON => 415", cw.post("/api/claves/quitar", headers=AUT, data="x").status_code == 415)
caso("Tarjeta no válida => 400", cw.post("/api/claves/quitar", headers=JS, content=json.dumps({"tarjeta": "vad"})).status_code == 400)
caso("Proveedor no texto => 400", cw.post("/api/claves/quitar", headers=JS, content=json.dumps({"tarjeta": "cerebro", "proveedor": ["x"]})).status_code == 400)
time.sleep(1.05)
r = cw.post("/api/claves/quitar", headers=JS, content=json.dumps({"tarjeta": "cerebro", "proveedor": "claude"}))
caso("Web: quitar la clave del cerebro en uso => ok, sin elegir", r.status_code == 200 and r.json()["ok"] and r.json().get("en_uso") is True
     and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["LLM"] == "SinCerebroLLM", r.text[:300])
caso("Web: respuesta sin claves", sin_clave(r.text, *FALSAS.values()))
caso("Web: no devuelve campos internos", set(r.json()) <= set(web._CAMPOS_APLICADOR) | {"en_uso"}, set(r.json()))
httpx.AsyncClient = _orig
todo = "".join(p.read_text(encoding="utf-8") for p in TMP.iterdir() if hi.META_RE.match(p.name))
caso("Ningún metadato contiene claves", sin_clave(todo, *FALSAS.values()))

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
