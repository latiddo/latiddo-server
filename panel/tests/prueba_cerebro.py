"""Pruebas de la pieza Cerebro. Se ejecutan en un contenedor DESECHABLE con la imagen nueva:
  - el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre copias (memoria / /tmp)
  - Docker y los proveedores estan SIMULADOS: no se reinicia nada ni se llama a internet
La clave real se lee solo para comprobar que NUNCA aparece en ninguna salida; no se imprime.
"""

import asyncio
import base64
import copy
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
CLAVE_REAL = CFG["LLM"]["ClaudeLLM"]["api_key"]
ACTUAL = CFG["LLM"]["ClaudeLLM"]["model_name"]  # el que haya en produccion (cambia cuando se guarda desde el panel)
OTRO_MODELO = "claude-opus-5-5" if ACTUAL != "claude-opus-5-5" else "claude-sonnet-5-5"
FALSA = "CLAVE_FALSA_DE_PRUEBA_CEREBRO"
OTRA = "CLAVE_FALSA_DE_PRUEBA_CEREBRO_OTRA"

TMP = Path(tempfile.mkdtemp())
shutil.copy2(REAL, TMP / ".config.yaml")
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(TMP / ".config.yaml"),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9"})  # aplicador inalcanzable salvo que se simule
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import cerebro as cb  # noqa: E402
from app.historial import secretos as _secretos  # noqa: E402
OTRAS_REALES = [v for v in _secretos(CFG).values() if v != CLAVE_REAL and cb.es_clave_real(v)]  # p. ej. la del oído
from app import validacion_llm as vl  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

FALLOS = []
N = 0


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
    claves = claves or (CLAVE_REAL, FALSA, OTRA, *OTRAS_REALES)
    return not any(c in texto for c in claves if c)  # una instalación nueva no tiene clave real («»)


def diff(a, b):
    import difflib
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


def error_de(f, *a):
    try:
        f(*a)
    except ErrorEdicion as exc:
        return str(exc)
    return None


# =========================================================================== A. funciones puras
print("A. Edición acotada (cerebro.py) sobre copia en memoria del config real")
est = cb.leer_cerebro(CFG)
caso(f"estado actual: Claude + {ACTUAL}", est["proveedor"] == "claude" and est["modelo"] == ACTUAL)
caso("estado: clave configurada, 4 últimos y longitud", est["proveedores"]["claude"]["clave"]["configurada"]
     and len(est["proveedores"]["claude"]["clave"]["ultimos4"]) == 4 and est["proveedores"]["claude"]["clave"]["longitud"] == len(CLAVE_REAL))
caso("estado: NO contiene la clave", sin_clave(json.dumps(est)))
caso("estado: DeepSeek con clave de relleno => no configurada ni modelo preseleccionado",
     not est["proveedores"]["deepseek"]["clave"]["configurada"] and est["proveedores"]["deepseek"]["modelo_configurado"] == "")
caso("estado: OpenAI y Gemini aún sin bloque", not est["proveedores"]["openai"]["existe"] and not est["proveedores"]["gemini"]["existe"])

n = cb.preparar(TEXTO, "claude", OTRO_MODELO, None)
d = diff(TEXTO, n)
caso("Claude: cambiar solo el modelo => 1 línea cambiada", len(d) == 2 and "model_name" in d[1], d)
caso("Claude: la clave guardada se conserva", yaml.safe_load(n)["LLM"]["ClaudeLLM"]["api_key"] == CLAVE_REAL)
n = cb.preparar(TEXTO, "claude", ACTUAL, OTRA)
caso("Claude: clave nueva => solo cambia la línea api_key", len(diff(TEXTO, n)) == 2 and yaml.safe_load(n)["LLM"]["ClaudeLLM"]["api_key"] == OTRA)
caso("Sin cambios => texto idéntico", cb.preparar(TEXTO, "claude", ACTUAL, None) == TEXTO)

e = error_de(cb.preparar, TEXTO, "deepseek", "deepseek-flash", None)
caso("DeepSeek sin clave (la guardada es de relleno) => rechazo", e is not None and "clave" in e, e)
n = cb.preparar(TEXTO, "deepseek", "deepseek-flash", FALSA)
d = diff(TEXTO, n)
y = yaml.safe_load(n)
caso("DeepSeek con clave => 3 líneas (selected, model, key)", len(d) == 6, d)
caso("DeepSeek: selected_module.LLM = DeepSeekLLM", y["selected_module"]["LLM"] == "DeepSeekLLM")

e = error_de(cb.preparar, TEXTO, "openai", "gpt-6.2-sol", None)
caso("OpenAI sin bloque ni clave => rechazo", e is not None, e)
n = cb.preparar(TEXTO, "openai", "gpt-6.2-sol", FALSA)
y = yaml.safe_load(n)
d = diff(TEXTO, n)
caso("OpenAI: se añade la plantilla dentro de LLM", y["LLM"]["OpenAILLM"] == {"type": "openai", "model_name": "gpt-6.2-sol",
                                                                            "url": "https://api.openai.com/v1", "api_key": FALSA})
caso("OpenAI: diff = selected (2) + 6 líneas añadidas", len(d) == 8 and sum(1 for l in d if l.startswith("+")) == 7, d)
caso("OpenAI: el resto de LLM sigue igual", all(y["LLM"][k] == CFG["LLM"][k] for k in CFG["LLM"]))
caso("OpenAI: la plantilla queda antes de la siguiente sección", list(y.keys()) == list(CFG.keys()))
n2 = cb.preparar(n, "openai", "gpt-6.2-astra", None)
caso("OpenAI ya creado: cambiar modelo sin reteclear clave", yaml.safe_load(n2)["LLM"]["OpenAILLM"]["api_key"] == FALSA and len(diff(n, n2)) == 2)
n = cb.preparar(TEXTO, "gemini", "gemini-3.5-flash-lite", FALSA)
caso("Gemini: bloque GeminiOpenAILLM con la URL compatible", yaml.safe_load(n)["LLM"]["GeminiOpenAILLM"]["url"]
     == "https://generativelanguage.googleapis.com/v1beta/openai/" and yaml.safe_load(n)["LLM"]["GeminiLLM"] == CFG["LLM"]["GeminiLLM"])
from app.edicion import leer_campos, preparar as preparar_voz  # noqa: E402
try:
    c = leer_campos(yaml.safe_load(n))
    preparar_voz(n, c["prompt"], c["ciudad"], c["velocidad"], c["motor"], c["voz"])
    caso("Tras cambiar el cerebro, el guardado de voz/personalidad sigue funcionando", True)
except ErrorEdicion as exc:
    caso("Tras cambiar el cerebro, el guardado de voz/personalidad sigue funcionando", False, str(exc))

for raro in ("1.5", "@modelo", "true", "null", "a:b"):
    y_ = yaml.safe_load(cb.preparar(TEXTO, "claude", raro, None))
    caso(f"modelo {raro!r} se escribe como texto (comillas si hacen falta)", y_["LLM"]["ClaudeLLM"]["model_name"] == raro)

print("A2. Entradas maliciosas o inválidas")
for prov in ("local", "ollama", "AliLLM", "ClaudeLLM", "", None, "../claude"):
    caso(f"proveedor {prov!r} rechazado", error_de(cb.preparar, TEXTO, prov, "x", FALSA) is not None)
for mod in ("", "a b", 'x"\nselected_module:\n  LLM: AliLLM', "x#y", "m" * 101, "ñ"):
    caso(f"modelo {mod[:20]!r} rechazado", error_de(cb.preparar, TEXTO, "claude", mod, None) is not None)
for cl in ("corta", "con espacio 123456789", 'comi"lla12345678', "salto\nlinea123456", "x" * 301, "你的deepseek web key"):
    e = error_de(cb.preparar, TEXTO, "deepseek", "deepseek-flash", cl)
    caso(f"clave {cl[:14]!r} rechazada sin repetirla", e is not None and cl not in e, e)
malo = TEXTO.replace("url: https://api.anthropic.com/v1/", "url: https://evil.example/v1/")
assert malo != TEXTO
e = error_de(cb.preparar, malo, "claude", "claude-haiku-5-5", None)
caso("Bloque con URL cambiada a mano => rechazo (la clave no se usa)", e is not None and "URL" in e, e)
caso("estado: proveedor con URL cambiada marcado url_ok=False", cb.leer_cerebro(yaml.safe_load(malo))["proveedores"]["claude"]["url_ok"] is False)
caso("tapar: quita la clave exacta", cb.tapar(f"error {FALSA} fin", FALSA) == "error «clave» fin")
caso("tapar: quita restos tipo «sk-abc***xyz»", "sk-ab" not in cb.tapar("Incorrect API key provided: sk-" "abc12345****************wxyz."))
caso("tapar: no toca texto normal", cb.tapar("modelo claude-haiku-5-5 importante") == "modelo claude-haiku-5-5 importante")


# =========================================================================== B. validacion con proveedores simulados
print("B. Validación (paso 0) contra proveedores SIMULADOS")
VISTO = []


def proveedor_falso(lista=200, chat=200, sse=None, cuerpo_err=None, colgar=False):
    def h(req: httpx.Request):
        VISTO.append(req)
        if colgar:
            raise httpx.ReadTimeout("t", request=req)
        if req.method == "GET":
            if lista != 200:
                return httpx.Response(lista, json=cuerpo_err or {"error": {"message": "invalid x-api-key"}})
            return httpx.Response(200, json={"data": [{"id": "claude-haiku-5-5"}, {"id": "models/gemini-3.5-flash-lite"},
                                                      {"id": "text-embedding-9"}, {"id": "gpt-6.2-sol"}]})
        if chat != 200:
            return httpx.Response(chat, json=cuerpo_err or {"error": {"message": "model not found"}})
        lineas = sse or ['data: {"choices":[{"delta":{"role":"assistant"}}]}',
                         'data: {"choices":[{"delta":{"content":"Hola"}}]}', 'data: [DONE]']
        return httpx.Response(200, text="\n\n".join(lineas) + "\n\n", headers={"content-type": "text/event-stream"})
    return httpx.MockTransport(h)


def correr(*a, **k):
    return asyncio.run(vl.validar(*a, **k))


VISTO.clear()
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso())
caso("Claude OK: ok + latencia + respuesta", r["ok"] and r["latencia_s"] is not None and r["respuesta"] == "Hola", r)
caso("Claude: lista con x-api-key en la URL del catálogo", VISTO[0].url == httpx.URL("https://api.anthropic.com/v1/models?limit=1000")
     and VISTO[0].headers.get("x-api-key") == FALSA and "authorization" not in VISTO[0].headers)
caso("Claude: chat a https://api.anthropic.com/v1/chat/completions con Bearer", str(VISTO[1].url) == "https://api.anthropic.com/v1/chat/completions"
     and VISTO[1].headers["authorization"] == f"Bearer {FALSA}")
cuerpo = json.loads(VISTO[1].content)
caso("Claude: petición como la del robot (stream + tools, sin extra)", cuerpo["stream"] is True and cuerpo["tools"][0]["function"]["name"] == "comprobar_conexion"
     and set(cuerpo) == {"model", "messages", "stream", "tools"})
caso("Lista de la cuenta filtrada (sin embeddings, sin «models/»)", r["modelos_cuenta"] == ["claude-haiku-5-5", "gemini-3.5-flash-lite", "gpt-6.2-sol"], r["modelos_cuenta"])
caso("Resultado sin la clave", sin_clave(json.dumps(r)))

VISTO.clear()
r = correr("deepseek", "deepseek-flash", FALSA, transport=proveedor_falso())
cuerpo = json.loads(VISTO[1].content)
caso("DeepSeek: lleva thinking disabled como el robot", cuerpo.get("thinking") == {"type": "disabled"} and str(VISTO[1].url) == "https://api.deepseek.com/chat/completions")
VISTO.clear()
correr("gemini", "gemini-3.5-flash-lite", FALSA, transport=proveedor_falso())
caso("Gemini: URLs compatibles con OpenAI", str(VISTO[0].url) == "https://generativelanguage.googleapis.com/v1beta/openai/models"
     and str(VISTO[1].url) == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
VISTO.clear()
correr("openai", "gpt-6.2-sol", FALSA, transport=proveedor_falso())
caso("OpenAI: URLs del catálogo", str(VISTO[0].url) == "https://api.openai.com/v1/models" and str(VISTO[1].url) == "https://api.openai.com/v1/chat/completions")

VISTO.clear()
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso(lista=401))
caso("Clave mala (401): falla en 0a y NO hace la llamada de pago", not r["ok"] and len(VISTO) == 1 and "clave no válida" in r["pasos"][0]["detalle"])
r = correr("openai", "gpt-x", FALSA, transport=proveedor_falso(chat=404, cuerpo_err={"error": {"message": f"Incorrect key {FALSA} / sk-" "abc1234567890****wxyz"}}))
caso("Modelo inexistente (404): falla y el mensaje del proveedor sale tapado", not r["ok"] and "no existe" in r["pasos"][-1]["detalle"]
     and sin_clave(json.dumps(r)) and "sk-abc" not in json.dumps(r), r["pasos"][-1])
r = correr("openai", "gpt-6-luna", FALSA, transport=proveedor_falso(chat=400, cuerpo_err={"error": {"message": "function calling requires reasoning_effort none"}}))
caso("400 (p. ej. modelo sin herramientas): falla con el motivo", not r["ok"] and "rechaza" in r["pasos"][-1]["detalle"])
r = correr("gemini", "gemini-3.5-flash-lite", FALSA, transport=proveedor_falso(lista=400, cuerpo_err=[{"error": {"message": "Please pass a valid API key"}}]))
caso("Gemini: 400 por clave mala => «clave no válida»", not r["ok"] and r["pasos"][0]["detalle"].startswith("clave no válida"), r["pasos"][0])
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso(sse=['data: {"error":{"message":"overloaded"}}']))
caso("Error dentro del stream: falla", not r["ok"])
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso(sse=[": ping"]))
caso("Stream vacío: falla", not r["ok"])
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso(colgar=True))
caso("Proveedor colgado: falla por tiempo", not r["ok"] and "no responde" in r["pasos"][0]["detalle"])
r = correr("claude", "claude-haiku-5-5", FALSA, transport=proveedor_falso(
    sse=['data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"t","function":{"name":"comprobar_conexion","arguments":""}}]}}]}', "data: [DONE]"]))
caso("Si el modelo pide la herramienta, también vale", r["ok"] and "herramienta" in r["pasos"][-1]["detalle"])


# =========================================================================== C. web
print("C. Web (TestClient) — la clave nunca vuelve al navegador")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
cw = TestClient(web.app)
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
r = cw.get("/", headers=AUT)
caso("GET / 200 con la tarjeta Cerebro", r.status_code == 200 and 'id="datos-cerebro"' in r.text and 'id="c-clave"' in r.text)
caso("GET / sin la clave", sin_clave(r.text))
datos = json.loads(re.search(r'id="datos-cerebro">(.*?)</script>', r.text).group(1))
caso("datos-cerebro: 5 proveedores con clave + Ollama [8], sin campos de clave", set(datos["proveedores"]) == {"claude", "openai", "gemini", "deepseek", "groq", "ollama"}
     and all(set(p["clave"]) == {"configurada", "ultimos4", "longitud"} for p in datos["proveedores"].values()))
caso("Ollama aparece HABILITADO (la antigua entrada «Local» ya no existe) [8]", re.search(r'<option value="ollama"(?! disabled)[^>]*>Ollama', r.text) is not None
     and 'value="local"' not in r.text.split('id="c-proveedor"')[1].split("</select>")[0])
caso("GET /api/cerebro sin la clave", sin_clave(cw.get("/api/cerebro", headers=AUT).text))
caso("Sin auth => 401", cw.get("/api/cerebro").status_code == 401)
r = cw.post("/api/cerebro/probar", headers={**JS, "Origin": "http://evil.example"}, content=json.dumps({"proveedor": "claude", "modelo": "m"}))
caso("CSRF: Origin ajeno => 403", r.status_code == 403)
r = cw.post("/api/cerebro/probar", headers={**AUT, "Content-Type": "text/plain"}, content="x")
caso("No-JSON => 415", r.status_code == 415)
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "claude", "modelo": "m", "clave": "mala con espacio 12345"}))
caso("Clave con formato inválido => 400 sin repetirla", r.status_code == 400 and "mala con espacio" not in r.text)
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "deepseek", "modelo": "deepseek-flash"}))
caso("Proveedor sin clave guardada y sin teclear => 400", r.status_code == 400 and "clave" in r.json()["error"])

LLAMADAS = []


async def validar_falso(proveedor, modelo, clave, transport=None):
    LLAMADAS.append((proveedor, modelo, clave))
    return {"ok": True, "pasos": [{"paso": "eco", "ok": True, "detalle": f"recibida {clave} / Incorrect sk-" "abc123456789012****wxyz"}],
            "latencia_s": 0.5, "modelos_cuenta": ["claude-haiku-5-5"], "respuesta": f"hola {clave}"}

web.validacion_llm.validar = validar_falso
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "claude", "modelo": "claude-haiku-5-5"}))
caso("Probar con la clave GUARDADA: la usa en el servidor…", r.status_code == 200 and LLAMADAS[-1][2] == CLAVE_REAL)
caso("…pero la respuesta sale tapada", sin_clave(r.text) and "«clave»" in r.text)
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "openai", "modelo": "gpt-6.2-sol", "clave": FALSA}))
caso("Probar con clave TECLEADA: respuesta tapada", r.status_code == 200 and LLAMADAS[-1][2] == FALSA and sin_clave(r.text))


async def validar_falla(proveedor, modelo, clave, transport=None):
    return {"ok": False, "pasos": [{"paso": "0a", "ok": False, "detalle": f"clave no válida {clave}"}], "modelos_cuenta": []}

web.validacion_llm.validar = validar_falla
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "openai", "modelo": "gpt-6.2-sol", "clave": FALSA}))
d = r.json()
caso("Aplicar con validación fallida: NO llama al aplicador y no guarda", d["ok"] is False and "no se ha guardado nada" in d["pasos"][-1]["detalle"]
     and "Aplicador" not in r.text)
caso("…respuesta sin la clave", sin_clave(r.text))
caso("El config (copia) sigue intacto", (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
r = cw.post("/api/cerebro/probar", headers=JS, content="{no json")
caso("JSON roto => 400", r.status_code == 400)


# =========================================================================== D. aplicador (Docker simulado)
print("D. Aplicador con Docker SIMULADO (no se reinicia nada) sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
res = ap.aplicar_cerebro("openai", "gpt-6.2-sol", FALSA)
y = yaml.safe_load((TMP / ".config.yaml").read_text(encoding="utf-8"))
caso("Pipeline OK: escribe OpenAILLM y selecciona", res["ok"] and y["selected_module"]["LLM"] == "OpenAILLM" and y["LLM"]["OpenAILLM"]["api_key"] == FALSA)
caso("Pipeline OK: backup creado y 1 reinicio (simulado)", (TMP / res["backup"]).read_text(encoding="utf-8") == TEXTO and len(REINICIOS) == 1)
caso("Pipeline OK: respuesta sin la clave", sin_clave(json.dumps(res)))
caso("Permisos del config conservados", (TMP / ".config.yaml").stat().st_mode & 0o777 == REAL.stat().st_mode & 0o777)

shutil.copy2(REAL, TMP / ".config.yaml")
ap.verificar = lambda antes, t0: {"ok": False, "detalle": f"error en log con {FALSA}", "errores": [f"LLM key {FALSA} 401"], "estado": ap.docker_estado()}
res = ap.aplicar_cerebro("deepseek", "deepseek-flash", FALSA)
caso("Fallo de verificación => rollback byte a byte", res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
caso("Rollback: errores del log y detalles tapados", sin_clave(json.dumps(res)) and "«clave»" in json.dumps(res, ensure_ascii=False))
res = ap.aplicar_cerebro("deepseek", "deepseek-flash", "con espacio malo 123")
caso("Aplicador: entrada inválida => no escribe nada", not res["ok"] and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO and "con espacio" not in json.dumps(res))

shutil.copy2(REAL, TMP / ".config.yaml")
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
c = leer_campos(CFG)
res = ap.aplicar(c["prompt"], c["ciudad"], c["velocidad"], c["motor"], c["voz"])
caso("Regresión: el guardado de voz/personalidad sigue pasando por el pipeline", res["ok"]
     and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)

ca = TestClient(ap.app)
r = ca.post("/aplicar-cerebro", json={"proveedor": "claude", "modelo": "x", "clave": FALSA})
caso("Aplicador sin token => 403", r.status_code == 403)
r = ca.post("/aplicar-cerebro", headers={"X-Latiddo-Token": "tok-prueba"}, json={"proveedor": "claude", "clave": FALSA})
caso("Aplicador 422 NO repite la entrada (la clave)", r.status_code == 422 and sin_clave(r.text), r.text[:200])
r = ca.post("/aplicar-cerebro", headers={"X-Latiddo-Token": "tok-prueba"}, json={"proveedor": "claude", "modelo": "claude-haiku-5-5", "clave": ["lista"]})
caso("Aplicador 422 con tipo erróneo sin eco", r.status_code == 422 and "lista" not in r.text)

print("E. Instalación nueva: sin cerebro elegido (SinCerebroLLM)")
FRASE = "Todavía no tengo cerebro. Abre el panel de Latiddo para elegirlo."
SIN = re.sub(r"(\n  LLM: )\S+", r"\g<1>SinCerebroLLM", TEXTO, count=1)
SIN = SIN.replace("\nLLM:\n", f"\nLLM:\n  SinCerebroLLM:\n    type: sin_cerebro\n    frase: \"{FRASE}\"\n", 1)
cs = yaml.safe_load(SIN)
caso("Base: selected_module.LLM = SinCerebroLLM (type sin_cerebro)", cs["selected_module"]["LLM"] == "SinCerebroLLM"
     and cs["LLM"]["SinCerebroLLM"] == {"type": "sin_cerebro", "frase": FRASE})
res = web.build_summary(cs)
caso("Resumen: cerebro «sin elegir», proveedor «ninguno», apagado", res["cerebro"]["modelo"] == "sin elegir"
     and res["cerebro"]["proveedor"] == "ninguno" and res["cerebro"]["donde"] == ("off", "sin elegir"), str(res["cerebro"]))
caso("Resumen: fila Cerebro (LLM) = sin elegir", any(f["funcion"] == "Cerebro (LLM)" and f["detalle"] == "sin elegir" for f in res["pila"]))
caso("Aviso con la frase que dice el robot y dónde elegirlo", any(FRASE in a and "tarjeta Cerebro" in a for a in res["avisos"]), str(res["avisos"]))
caso("leer_cerebro: ningún proveedor preseleccionado", cb.leer_cerebro(cs)["proveedor"] == "" and cb.leer_cerebro(cs)["modelo"] == "")
caso("Con cerebro elegido no hay ese aviso", not any("no hay cerebro" in a for a in web.build_summary(CFG)["avisos"]))
(TMP / ".config.yaml").write_text(SIN, encoding="utf-8")
r = cw.get("/", headers=AUT)
caso("GET / 200 con «sin elegir» en la tarjeta-resumen del Cerebro y el aviso", r.status_code == 200 and "sin elegir" in r.text
     and FRASE in r.text and sin_clave(r.text), str(r.status_code))
d = json.loads(re.search(r'id="datos-cerebro">(.*?)</script>', r.text).group(1))
caso("datos-cerebro: sin proveedor actual (ninguno marcado «actual»)", d.get("actual") == ""
     and "— actual" not in re.search(r'<select id="c-proveedor".*?</select>', r.text, re.S).group(0), str(d)[:200])
SIN_CLAUDE = cb.preparar(SIN, "claude", "claude-haiku-5-5", FALSA)
caso("Elegir Claude desde «sin cerebro»: selected_module.LLM pasa a ClaudeLLM y SinCerebroLLM se queda",
     yaml.safe_load(SIN_CLAUDE)["selected_module"]["LLM"] == "ClaudeLLM" and "SinCerebroLLM" in yaml.safe_load(SIN_CLAUDE)["LLM"])
(TMP / ".config.yaml").write_text(TEXTO, encoding="utf-8")

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
