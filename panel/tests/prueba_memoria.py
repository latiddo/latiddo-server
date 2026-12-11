"""Pruebas de la pieza Memory. Contenedor DESECHABLE con la imagen nueva y --network none:
  - el .config.yaml real y el parche data/mem_local_short.py se montan en SOLO LECTURA; se trabaja sobre copias
  - Docker, Mem0 y el proveedor del cerebro estan SIMULADOS: no se reinicia nada ni se llama a internet
Las claves reales se leen solo para comprobar que NUNCA aparecen en ninguna salida; no se imprimen.
"""

import asyncio
import base64
import datetime
import difflib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx
import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
PARCHE_REAL = Path("/srv/xiaozhi-data/mem_local_short.py")
TEXTO = REAL.read_text(encoding="utf-8")
CFG = yaml.safe_load(TEXTO)
CLAVE_LLM = CFG["LLM"]["ClaudeLLM"]["api_key"]
ACTUAL = CFG["LLM"]["ClaudeLLM"]["model_name"]
M0 = "CLAVE_FALSA_DE_PRUEBA_MEMCERO"
M0_OTRA = "CLAVE_FALSA_DE_PRUEBA_MEMCERO_OTRA"
SECRETO = "DATO-PERSONAL-DE-PRUEBA-7731"

TMP = Path(tempfile.mkdtemp())
shutil.copy2(REAL, TMP / ".config.yaml")
shutil.copy2(PARCHE_REAL, TMP / "mem_local_short.py")
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(TMP / ".config.yaml"),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import memoria as mm  # noqa: E402
from app import validacion_memoria as vm  # noqa: E402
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


def sin_clave(texto, *claves):
    return not any(c in texto for c in (claves or (CLAVE_LLM, M0, M0_OTRA)))


def diff(a, b):
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


def error_de(f, *a):
    try:
        f(*a)
    except ErrorEdicion as exc:
        return str(exc)
    return None


def correr(c):
    return asyncio.run(c)


# =========================================================================== A. memoria.py (puro)
print("A. Edición acotada (memoria.py) sobre copia en memoria del config real")
est = mm.leer_memoria(CFG)
caso(f"estado actual: modo «{est['modo']}» ({est['modulo']}), 3 bloques correctos", est["modo"] in mm.MODOS and all(est["bloques_ok"].values()))
caso("estado: la clave de Mem0 (marcador de ejemplo) cuenta como NO configurada", est["clave_mem0"]["configurada"] is False)
caso("estado: sin claves", sin_clave(json.dumps(est)))

loc = mm.preparar(TEXTO, "local", None)
d = diff(TEXTO, loc)
y = yaml.safe_load(loc)
caso("Local: selected_module.Memory = mem_local_short y llm = \"\"", y["selected_module"]["Memory"] == "mem_local_short"
     and y["Memory"]["mem_local_short"]["llm"] == "")
caso("Local: solo cambian esas líneas (≤ 2 + 2 en el diff)", len(d) <= 4 and all(("Memory:" in l or "llm:" in l) for l in d), d)
caso("Local: los comentarios se conservan", TEXTO.count("#") == loc.count("#"))
caso("Local: idempotente", mm.preparar(loc, "local", None) == loc)

off = mm.preparar(loc, "off", None)
y = yaml.safe_load(off)
caso("Off: vuelve a nomem y llm sigue \"\"", y["selected_module"]["Memory"] == "nomem" and y["Memory"]["mem_local_short"]["llm"] == "")

e = error_de(mm.preparar, TEXTO, "nube", None)
caso("Nube sin clave guardada ni tecleada => error", e is not None and "clave" in e)
nube = mm.preparar(TEXTO, "nube", M0)
y = yaml.safe_load(nube)
caso("Nube con clave: escribe mem0ai.api_key y selecciona mem0ai", y["selected_module"]["Memory"] == "mem0ai"
     and y["Memory"]["mem0ai"]["api_key"] == M0)
caso("Nube: el comentario de la línea de la clave y el resto del bloque, intactos",
     "# https://app.mem0.ai/dashboard/api-keys" in nube and len(diff(TEXTO, nube)) <= 6)
caso("Nube sin clave tecleada pero ya guardada => mantiene la guardada", yaml.safe_load(mm.preparar(nube, "nube", None))["Memory"]["mem0ai"]["api_key"] == M0)
e = error_de(mm.preparar, TEXTO, "local", M0)
caso("Clave con modo Local => error (y sin repetirla)", e is not None and M0 not in e)
e = error_de(mm.preparar, TEXTO, "nube", "con espacio mala 1234")
caso("Clave con formato inválido => error sin repetirla", e is not None and "con espacio" not in e)
caso("Modo inexistente => error", error_de(mm.preparar, TEXTO, "powermem", None) is not None)
caso("Modo no-texto => error", error_de(mm.preparar, TEXTO, ["local"], None) is not None)

malo = loc.replace("close_connection_no_voice_time: 120", "close_connection_no_voice_time: 121")
caso("Invariante: otra clave cambiada => error", error_de(mm.validar, TEXTO, malo, "local", None) is not None)
cambiada = nube.replace(M0, M0_OTRA)
caso("Invariante: cambiar la clave de Mem0 SIN teclearla => error",
     error_de(mm.validar, nube, mm.aplicar_cambios(cambiada, "local", None), "local", None) is not None)
sin_bloque = TEXTO.replace("  nomem:\n    # 不想使用记忆功能，可以使用nomem\n    type: nomem\n", "")
caso("Bloque del modo ausente => error", sin_bloque != TEXTO and error_de(mm.preparar, sin_bloque, "off", None) is not None)
caso("Tapar: patrón m0- de Mem0", "«clave»" in __import__("app.cerebro", fromlist=["x"]).tapar("token m0-" "abcdefghijklmnopqrst raro"))

arch = TMP / "archivo"
arch.mkdir()
caso("leer_archivo: sin archivo => existe False", mm.leer_archivo(arch) == {"existe": False, "entradas": []})
(arch / ".memory.yaml").write_text(yaml.dump({"98:c3:77:a0:45:2c": '{"perfil": {"nombre": "Ana"}, "gustos": ["café"]}',
                                              "otro": "texto libre"}, allow_unicode=True), encoding="utf-8")
la = mm.leer_archivo(arch)
caso("leer_archivo: 2 dispositivos, JSON con sangría y texto libre tal cual",
     la["existe"] and len(la["entradas"]) == 2 and '"nombre": "Ana"' in la["entradas"][0]["memoria"] and la["entradas"][1]["memoria"] == "texto libre")
(arch / ".memory.yaml").write_text("a: [", encoding="utf-8")
caso("leer_archivo: YAML roto => error controlado", "error" in mm.leer_archivo(arch))
(arch / ".memory.yaml").write_text("x" * (mm.MAX_ARCHIVO + 1), encoding="utf-8")
caso("leer_archivo: > 1 MB => no se muestra", mm.leer_archivo(arch)["entradas"] == [] and "grande" in mm.leer_archivo(arch)["error"])


# =========================================================================== B. paso 0 (proveedores simulados)
print("B. Paso 0 (validacion_memoria.py) con el cerebro y Mem0 SIMULADOS")
ok, det, prompt = vm.leer_parche(TMP)
caso("Parche real: [memfix], sin temperature, prompt en español", ok and prompt.lstrip().startswith("# Memoria del usuario"), det)
caso("Parche: el prompt pide JSON con claves en español", '"perfil"' in prompt and '"pendientes"' in prompt)
vacio = TMP / "vacio"
vacio.mkdir()
caso("Parche ausente => falla", vm.leer_parche(vacio)[0] is False)
(vacio / "mem_local_short.py").write_text('short_term_memory_prompt = """x"""\n', encoding="utf-8")
caso("Archivo sin [memfix] => falla", vm.leer_parche(vacio)[0] is False)
(vacio / "mem_local_short.py").write_text('# [memfix]\nshort_term_memory_prompt = """x"""\nf(a, temperature=0.2)\n', encoding="utf-8")
caso("Parche que aún pasa temperature => falla", vm.leer_parche(vacio)[0] is False and "temperature" in vm.leer_parche(vacio)[1])

pid, modelo, clave = vm.cerebro_activo(CFG)
caso(f"Cerebro activo: claude · {ACTUAL} con clave real", pid == "claude" and modelo == ACTUAL and clave == CLAVE_LLM)
try:
    vm.cerebro_activo({"selected_module": {"LLM": "ChatGLMLLM"}, "LLM": {}})
    motivo = ""
except ValueError as exc:
    motivo = str(exc)
caso("…(ChatGLMLLM) rechazado con motivo", "catálogo" in motivo)

PETICIONES = []


def proveedor_falso(status=200, trozos=None, cuerpo_err=""):
    def h(req: httpx.Request):
        PETICIONES.append(req)
        if status != 200:
            return httpx.Response(status, text=cuerpo_err)
        sse = "".join("data: " + json.dumps({"choices": [{"delta": {"content": t}}]}) + "\n\n" for t in trozos) + "data: [DONE]\n\n"
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
    return httpx.MockTransport(h)


BUENO = ['```json\n{"perfil": {"nombre": "Prueba", "como_llamarle": "", "datos": []},', ' "gustos": ["café con leche"], "personas": ["Lucía (hermana)"],'
         ' "eventos": [{"que": "cumpleaños de Lucía", "cuando": "sábado"}], "pendientes": [], "preferencias": []}\n```']
ok, det, lat, datos = correr(vm.resumen_real("claude", ACTUAL, CLAVE_LLM, prompt, proveedor_falso(trozos=BUENO)))
req = PETICIONES[-1]
cuerpo = json.loads(req.content)
caso("Resumen simulado: JSON válido y recuerda el nombre", ok and datos["perfil"]["nombre"] == "Prueba" and "nombre" in det, det)
caso("Petición como la del robot: /chat/completions, stream, max_tokens 2000", str(req.url) == "https://api.anthropic.com/v1/chat/completions"
     and cuerpo["stream"] is True and cuerpo["max_tokens"] == 2000 and cuerpo["model"] == ACTUAL)
caso("Petición SIN temperature (Claude 5.5 la rechaza) y sin tools", "temperature" not in cuerpo and "tools" not in cuerpo)
caso("Petición: system = prompt del parche; user = conversación con «Fecha y hora actual»",
     cuerpo["messages"][0]["content"] == prompt and "Fecha y hora actual:" in cuerpo["messages"][1]["content"])
caso("Petición: Authorization Bearer con la clave del cerebro", req.headers["authorization"] == f"Bearer {CLAVE_LLM}")
ok, det, _, _ = correr(vm.resumen_real("claude", ACTUAL, CLAVE_LLM, prompt, proveedor_falso(trozos=["Claro, aquí tienes un resumen."])))
caso("Respuesta que no es JSON => falla («el robot no guardaría»)", not ok and "no guardaría" in det)
ok, det, _, datos = correr(vm.resumen_real("claude", ACTUAL, CLAVE_LLM, prompt, proveedor_falso(trozos=["<think>pienso", "</think>", '{"perfil": {}}'])))
caso("Razonamiento <think> descartado como hace el robot", ok and datos == {"perfil": {}}, det)
ok, det, _, _ = correr(vm.resumen_real("claude", ACTUAL, CLAVE_LLM, prompt, proveedor_falso(
    400, cuerpo_err=json.dumps({"error": {"message": "`temperature` is deprecated for this model."}}))))
caso("Error del proveedor (400) => falla con el motivo", not ok and "deprecated" in det)
ok, det, _, _ = correr(vm.resumen_real("claude", ACTUAL, CLAVE_LLM, prompt, proveedor_falso(
    401, cuerpo_err=json.dumps({"error": {"message": f"invalid x-api-key {CLAVE_LLM}"}}))))
caso("401 => «clave no válida» y sin la clave", not ok and "clave no válida" in det and sin_clave(det))


def mem0_falso(status=200, cuerpo=None, colgar=False):
    def h(req: httpx.Request):
        PETICIONES.append(req)
        if colgar:
            raise httpx.ConnectTimeout("t")
        return httpx.Response(status, json=cuerpo if cuerpo is not None else {"status": "ok", "org_id": "o", "project_id": "p"})
    return httpx.MockTransport(h)


ok, det = correr(vm.ping_mem0(M0, mem0_falso()))
req = PETICIONES[-1]
caso("Mem0 ping OK: GET https://api.mem0.ai/v1/ping/ con «Token <clave>»", ok and req.method == "GET"
     and str(req.url) == "https://api.mem0.ai/v1/ping/" and req.headers["authorization"] == f"Token {M0}")
ok, det = correr(vm.ping_mem0(M0, mem0_falso(401, {"detail": f"Invalid API key {M0}"})))
caso("Mem0 401 => «clave no válida» sin la clave", not ok and "clave no válida" in det and sin_clave(det))
ok, det = correr(vm.ping_mem0(M0, mem0_falso(colgar=True)))
caso("Mem0 sin respuesta => falla", not ok and "tiempo" in det)

r = correr(vm.validar("off", CFG, TMP))
caso("validar(off) => ok sin llamadas", r["ok"])
r = correr(vm.validar("local", CFG, TMP, None, False, proveedor_falso(trozos=BUENO)))
caso("validar(local) con el parche NO montado => falla en 0a", not r["ok"] and "NO montado" in r["pasos"][0]["detalle"])
r = correr(vm.validar("local", CFG, TMP, None, None, proveedor_falso(trozos=BUENO)))
caso("validar(local) sin poder comprobar el montaje => falla", not r["ok"])
r = correr(vm.validar("local", CFG, TMP, None, True, proveedor_falso(trozos=BUENO)))
caso("validar(local) montado + resumen OK => ok, 3 pasos y ejemplo de memoria", r["ok"] and len(r["pasos"]) == 3 and r["resumen"]["perfil"]["nombre"] == "Prueba")
caso("validar(local): nada de la clave en la salida", sin_clave(json.dumps(r, ensure_ascii=False)))
r = correr(vm.validar("nube", CFG, TMP, None))
caso("validar(nube) sin clave => falla", not r["ok"])


# =========================================================================== C. web (TestClient)
print("C. Web (TestClient) — sin claves ni memoria en la página")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
cw = TestClient(web.app)
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
(TMP / ".memory.yaml").write_text(yaml.dump({"98:c3:77:a0:45:2c": json.dumps({"perfil": {"nombre": SECRETO}})}, allow_unicode=True), encoding="utf-8")
caso("DATA_DIR de la web = carpeta del config", web.DATA_DIR == TMP)

r = cw.get("/", headers=AUT)
caso("GET / 200 con la tarjeta Memoria", r.status_code == 200 and 'id="sec-memoria"' in r.text and 'id="datos-memoria"' in r.text)
caso("GET / sin claves", sin_clave(r.text))
caso("GET / SIN el contenido de la memoria (solo al pulsar «Ver»)", SECRETO not in r.text)
caso("GET / dice que hay memoria guardada (1 dispositivo)", "1 dispositivo(s)" in r.text)
caso("GET / marca el modo actual", f"value='{est['modo']}' checked" in r.text)
caso("GET / con el parche montado ✔", "montado en el robot ✔" in r.text)
caso("GET / sigue mostrando Cerebro (regresión)", 'id="datos-cerebro"' in r.text)
r = cw.get("/api/memoria/ver", headers=AUT)
caso("/api/memoria/ver: devuelve la memoria y no-store", r.status_code == 200 and SECRETO in r.text and r.headers.get("cache-control") == "no-store")
caso("/api/memoria/ver sin auth => 401", cw.get("/api/memoria/ver").status_code == 401)
caso("/api/memoria sin claves", sin_clave(cw.get("/api/memoria", headers=AUT).text))

r = cw.post("/api/memoria/probar", headers={**JS, "Origin": "http://evil.example"}, content=json.dumps({"modo": "off"}))
caso("CSRF: Origin ajeno => 403", r.status_code == 403)
r = cw.post("/api/memoria/borrar", headers={**JS, "Origin": "http://evil.example"}, content="{}")
caso("CSRF en borrar => 403", r.status_code == 403)
r = cw.post("/api/memoria/probar", headers={**AUT, "Content-Type": "text/plain"}, content="x")
caso("No-JSON => 415", r.status_code == 415)
r = cw.post("/api/memoria/probar", headers=JS, content=json.dumps({"modo": "nube"}))
caso("Nube sin clave guardada ni tecleada => 400", r.status_code == 400 and "clave" in r.json()["error"])
r = cw.post("/api/memoria/probar", headers=JS, content=json.dumps({"modo": "local", "clave": M0}))
caso("Clave con modo Local => 400 sin repetirla", r.status_code == 400 and sin_clave(r.text))
r = cw.post("/api/memoria/probar", headers=JS, content=json.dumps({"modo": "powermem"}))
caso("Modo fuera de lista => 400", r.status_code == 400)

LLAMADAS = []


async def validar_eco(modo, cfg, data_dir, clave_mem0=None, parche_montado=None, transport=None):
    LLAMADAS.append((modo, clave_mem0, parche_montado))
    return {"ok": True, "pasos": [{"paso": "eco", "ok": True, "detalle": f"{clave_mem0} {CLAVE_LLM}"}]}

web.validacion_memoria.validar = validar_eco
r = cw.post("/api/memoria/probar", headers=JS, content=json.dumps({"modo": "nube", "clave": M0}))
caso("Probar Nube: usa la clave tecleada en el servidor…", r.status_code == 200 and LLAMADAS[-1][1] == M0)
caso("…pero la respuesta sale tapada (Mem0 y la del cerebro)", sin_clave(r.text) and "«clave»" in r.text)
r = cw.post("/api/memoria/probar", headers=JS, content=json.dumps({"modo": "local"}))
caso("Probar Local: pasa el estado del montaje del aplicador", LLAMADAS[-1] == ("local", None, True) and sin_clave(r.text))


async def validar_falla(modo, cfg, data_dir, clave_mem0=None, parche_montado=None, transport=None):
    return {"ok": False, "pasos": [{"paso": "0", "ok": False, "detalle": f"falla {clave_mem0}"}]}

web.validacion_memoria.validar = validar_falla
r = cw.post("/api/memoria/aplicar", headers=JS, content=json.dumps({"modo": "nube", "clave": M0}))
d = r.json()
caso("Aplicar con paso 0 fallido: NO llama al aplicador", d["ok"] is False and "no se ha guardado nada" in d["pasos"][-1]["detalle"] and "Aplicador" not in r.text)
caso("…sin la clave y config intacto", sin_clave(r.text) and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
web.validacion_memoria.validar = validar_eco
r = cw.post("/api/memoria/aplicar", headers=JS, content=json.dumps({"modo": "local"}))
caso("Aplicar con aplicador caído => 503 y config intacto", r.status_code == 503 and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
r = cw.post("/api/memoria/borrar", headers=JS, content="{}")
caso("Borrar con aplicador caído => 503 y la memoria sigue", r.status_code == 503 and (TMP / ".memory.yaml").exists())


# =========================================================================== D. aplicador (Docker simulado)
print("D. Aplicador con Docker SIMULADO (no se reinicia nada) sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar_memoria("local")
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Pipeline Local OK: mem_local_short + llm \"\" + backup + 1 reinicio", res["ok"] and y["selected_module"]["Memory"] == "mem_local_short"
     and y["Memory"]["mem_local_short"]["llm"] == "" and (TMP / res["backup"]).read_text(encoding="utf-8") == TEXTO and len(REINICIOS) == 1)
res = ap.aplicar_memoria("nube", M0)
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Pipeline Nube OK: clave guardada y respuesta sin ella", res["ok"] and y["Memory"]["mem0ai"]["api_key"] == M0 and sin_clave(json.dumps(res)))
antes = (TMP / ".config.yaml").read_text(encoding="utf-8")
ap.verificar = lambda a, t0: {"ok": False, "detalle": f"error Mem0 {M0}", "errores": [f"连接到 Mem0ai 服务时发生错误 {M0}"], "estado": ap.docker_estado()}
res = ap.aplicar_memoria("nube", M0_OTRA)
caso("Fallo de verificación => rollback byte a byte", res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes)
caso("Rollback: errores tapados (clave nueva y anterior)", sin_clave(json.dumps(res, ensure_ascii=False)) and "«clave»" in json.dumps(res, ensure_ascii=False))
res = ap.aplicar_memoria("local", M0)
caso("Aplicador: clave con modo Local => no escribe", not res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes)
shutil.copy2(REAL, TMP / ".config.yaml")
ap.verificar = lambda a, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar_cerebro("claude", ACTUAL, None)
caso("Regresión: el guardado del cerebro sigue funcionando", res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)


def linea(hace_s, txt):
    t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=hace_s)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z 261210 12:00:00[0.9.8][core.connection]-INFO-" + txt


ABRE = "10.0.0.7 conn - Headers: {...}"
CIERRA = "客户端断开连接"
(TMP / ".memory.yaml").write_text("x: '{}'\n", encoding="utf-8")
ap.docker_log = lambda desde: [linea(300, ABRE), linea(200, CIERRA), linea(20, ABRE), linea(15, "大模型收到用户消息: hola")]
r = ap.borrar_memoria()
caso("Borrar con una conversación ABIERTA => no borra", not r["ok"] and "abierta" in r["detalle"] and (TMP / ".memory.yaml").exists())
ap.docker_log = lambda desde: [linea(300, ABRE), linea(30, CIERRA)]
r = ap.borrar_memoria()
caso("Borrar 30 s después de cerrar => espera (no borra)", not r["ok"] and "60" in r["detalle"] and (TMP / ".memory.yaml").exists())


def log_roto(desde):
    raise RuntimeError("docker caído")

ap.docker_log = log_roto
r = ap.borrar_memoria()
caso("Borrar sin poder leer el log => no borra", not r["ok"] and (TMP / ".memory.yaml").exists())
ap.docker_log = lambda desde: [linea(400, ABRE), linea(120, CIERRA)]
caso("estado_conexion: cerrada hace 120 s => libre", ap.estado_conexion()["libre"] is True)
r = ap.borrar_memoria()
caso("Borrar con el robot libre => borra SOLO .memory.yaml", r["ok"] and not (TMP / ".memory.yaml").exists()
     and (TMP / ".config.yaml").exists() and (TMP / "mem_local_short.py").exists())
r = ap.borrar_memoria()
caso("Borrar otra vez => «no había memoria guardada»", r["ok"] and "no había" in r["detalle"])
ap.docker_log = lambda desde: []
caso("Sin ninguna conexión desde el arranque => libre", ap.estado_conexion()["libre"] is True)

ca = TestClient(ap.app)
caso("Aplicador /memoria/borrar sin token => 403", ca.post("/memoria/borrar").status_code == 403)
caso("Aplicador /aplicar-memoria sin token => 403", ca.post("/aplicar-memoria", json={"modo": "off"}).status_code == 403)
r = ca.post("/aplicar-memoria", headers={"X-Latiddo-Token": "tok-prueba"}, json={"clave": M0})
caso("Aplicador 422 NO repite la entrada (la clave)", r.status_code == 422 and sin_clave(r.text))
ap.docker_montajes = lambda: ["/opt/xiaozhi-esp32-server/data", ap.MEM_DESTINO]
r = ca.get("/memoria/estado", headers={"X-Latiddo-Token": "tok-prueba"})
caso("Aplicador /memoria/estado: parche montado + conexión", r.status_code == 200 and r.json()["parche_montado"] is True and r.json()["conexion"]["libre"] is True)
ap.docker_montajes = lambda: ["/opt/xiaozhi-esp32-server/data"]
caso("…y detecta cuando NO está montado", ca.get("/memoria/estado", headers={"X-Latiddo-Token": "tok-prueba"}).json()["parche_montado"] is False)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
