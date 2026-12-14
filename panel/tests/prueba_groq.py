"""Pruebas de Groq como cerebro (11/12/2026). Contenedor DESECHABLE con la imagen nueva:
  - el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre copias
  - Groq esta SIMULADO (httpx.MockTransport): no se llama a internet ni se reinicia nada
La clave real se lee solo para comprobar que NUNCA aparece en ninguna salida.
"""

import asyncio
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
TEXTO = REAL.read_text(encoding="utf-8")
CFG = yaml.safe_load(TEXTO)
CLAVE_REAL = CFG["LLM"]["ClaudeLLM"]["api_key"]
FALSA = "CLAVE_FALSA_DE_PRUEBA_GROQ"

TMP = Path(tempfile.mkdtemp())
shutil.copy2(REAL, TMP / ".config.yaml")
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(TMP / ".config.yaml"),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import cerebro as cb  # noqa: E402
from app import validacion_llm as vl  # noqa: E402
from app.historial import secretos as _secretos  # noqa: E402
OTRAS_REALES = [v for v in _secretos(CFG).values() if v != CLAVE_REAL and cb.es_clave_real(v)]  # p. ej. la del oído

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


def sin_clave(texto):
    return CLAVE_REAL not in texto and FALSA not in texto and not any(c in texto for c in OTRAS_REALES)


def diff(a, b):
    import difflib
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


AVISO_GROQ = "Plan gratis con límite diario; si se supera, el robot no podrá responder hasta el día siguiente."
AVISO_GEMINI = "En el plan gratis, Google usa las conversaciones para mejorar sus productos y pueden leerlas personas, salvo en el EEE (España incluida), Suiza y Reino Unido, donde no se usan para eso."

# =========================================================================== A. catalogo
print("A. Catálogo")
g = cb.FUNCIONALES.get("groq")
caso("Groq está en el catálogo y es funcional", g is not None)
caso("URL FIJA compatible con OpenAI", g["url"] == "https://api.groq.com/openai/v1" and g["campo_url"] == "url")
caso("Lista de modelos en la URL oficial con Bearer", g["lista_modelos"] == {"url": "https://api.groq.com/openai/v1/models", "auth": "bearer"})
caso("2 modelos de producción sugeridos; por defecto Llama 3.3 70B",
     [m for m, _ in g["modelos"]] == ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"] and g["modelo_defecto"] == "llama-3.3-70b-versatile")
caso("Sin extra_body (el robot no le añade nada a api.groq.com)", g["extra_body"] is None)
caso("Plantilla = bloque GroqLLM tipo openai con la URL fija", yaml.safe_load("LLM:\n" + "\n".join(g["plantilla"]))["LLM"]["GroqLLM"]
     == {"type": "openai", "model_name": "", "url": "https://api.groq.com/openai/v1", "api_key": ""})
caso("Groq: plan gratis + aviso exacto + prueba de herramienta", g["plan_gratis"] is True and g["aviso"] == AVISO_GROQ and g["prueba_herramienta"] is True)
caso("Gemini: plan gratis + aviso exacto, sin prueba extra", cb.FUNCIONALES["gemini"]["plan_gratis"] is True
     and cb.FUNCIONALES["gemini"]["aviso"] == AVISO_GEMINI and not cb.FUNCIONALES["gemini"].get("prueba_herramienta"))
caso("Claude, OpenAI y DeepSeek sin etiqueta de plan gratis", not any(cb.FUNCIONALES[p].get("plan_gratis") for p in ("claude", "openai", "deepseek")))
caso("Orden del catálogo: Groq tras DeepSeek y antes de Ollama", list(cb.PROVEEDORES) == ["claude", "openai", "gemini", "deepseek", "groq", "ollama"])

# =========================================================================== B. edicion
print("B. Edición del config (copia en memoria del real)")
est = cb.leer_cerebro(CFG)
caso("estado: Groq aún sin bloque ni clave", not est["proveedores"]["groq"]["existe"] and not est["proveedores"]["groq"]["clave"]["configurada"])
caso("estado: sin la clave real", sin_clave(json.dumps(est)))
e = None
try:
    cb.preparar(TEXTO, "groq", "llama-3.3-70b-versatile", None)
except Exception as exc:  # noqa: BLE001
    e = str(exc)
caso("Groq sin clave => rechazo", e is not None and "clave" in e.lower(), e)
n = cb.preparar(TEXTO, "groq", "llama-3.3-70b-versatile", FALSA)
y = yaml.safe_load(n)
d = diff(TEXTO, n)
caso("Groq: bloque GroqLLM añadido con modelo, URL fija y clave", y["LLM"]["GroqLLM"] == {"type": "openai", "model_name": "llama-3.3-70b-versatile",
                                                                                          "url": "https://api.groq.com/openai/v1", "api_key": FALSA})
caso("Groq: selected_module.LLM = GroqLLM", y["selected_module"]["LLM"] == "GroqLLM")
caso("Groq: diff = selected (2) + 6 líneas añadidas", len(d) == 8 and sum(1 for l in d if l.startswith("+")) == 7, d)
caso("Groq: el resto de LLM sigue igual (ClaudeLLM con su clave incluido)", all(y["LLM"][k] == CFG["LLM"][k] for k in CFG["LLM"]))
caso("Groq: GroqASR (ASR) no se toca", y["ASR"].get("GroqASR") == CFG["ASR"].get("GroqASR"))
caso("Groq: secciones de primer nivel en el mismo orden", list(y.keys()) == list(CFG.keys()))
n2 = cb.preparar(n, "groq", "openai/gpt-oss-120b", None)
caso("Groq ya creado: cambiar a gpt-oss-120b sin reteclear clave (1 línea)", yaml.safe_load(n2)["LLM"]["GroqLLM"]["api_key"] == FALSA
     and yaml.safe_load(n2)["LLM"]["GroqLLM"]["model_name"] == "openai/gpt-oss-120b" and len(diff(n, n2)) == 2)
n3 = cb.preparar(n, "claude", CFG["LLM"]["ClaudeLLM"]["model_name"], None)
caso("Volver a Claude: solo cambia selected (GroqLLM se queda con su clave)", len(diff(n, n3)) == 2
     and yaml.safe_load(n3)["selected_module"]["LLM"] == "ClaudeLLM" and yaml.safe_load(n3)["LLM"]["GroqLLM"]["api_key"] == FALSA)
malo = n.replace("url: https://api.groq.com/openai/v1\n    api_key", "url: https://evil.example/v1\n    api_key")
caso("Bloque GroqLLM con URL cambiada a mano => url_ok False (no se usa)", not cb.leer_cerebro(yaml.safe_load(malo))["proveedores"]["groq"]["url_ok"])

# =========================================================================== C. paso 0 simulado
print("C. Paso 0 contra Groq SIMULADO (streaming + llamada a herramienta + límites)")
VISTO = []
LIM_OK = {"x-ratelimit-limit-requests": "1000", "x-ratelimit-limit-tokens": "14000",
          "x-ratelimit-remaining-requests": "999", "x-ratelimit-remaining-tokens": "13950"}
SSE_TEXTO = ['data: {"choices":[{"delta":{"role":"assistant","content":""}}]}',
             'data: {"choices":[{"delta":{"content":"Hola"}}]}', 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}', 'data: [DONE]']
# argumentos troceados en varios deltas, como puede mandarlos el streaming
SSE_TOOL = ['data: {"choices":[{"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"hora_de_prueba","arguments":""}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"ciu"}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"dad\\": \\"Madrid\\"}"}}]}}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}', 'data: [DONE]']


def groq_falso(sse_tool=None, lim=None, chat2=200, cuerpo2=None, chat1=200):
    def h(req: httpx.Request):
        VISTO.append(req)
        if req.method == "GET":
            return httpx.Response(200, json={"object": "list", "data": [
                {"id": "llama-3.3-70b-versatile"}, {"id": "openai/gpt-oss-120b"}, {"id": "whisper-large-v3"},
                {"id": "meta-llama/llama-prompt-guard-2-86m"}, {"id": "canopylabs/orpheus-v1-english"}, {"id": "llama-3.1-8b-instant"}]})
        cuerpo = json.loads(req.content)
        cab = {"content-type": "text/event-stream", **(LIM_OK if lim is None else lim)}
        if cuerpo["tools"][0]["function"]["name"] == "comprobar_conexion":
            if chat1 != 200:
                return httpx.Response(chat1, json={"error": {"message": "x"}}, headers=cab)
            return httpx.Response(200, text="\n\n".join(SSE_TEXTO) + "\n\n", headers=cab)
        if chat2 != 200:
            return httpx.Response(chat2, json=cuerpo2 or {"error": {"message": "rate limit"}}, headers=cab)
        return httpx.Response(200, text="\n\n".join(sse_tool or SSE_TOOL) + "\n\n", headers=cab)
    return httpx.MockTransport(h)


def correr(*a, **k):
    return asyncio.run(vl.validar(*a, **k))


VISTO.clear()
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso())
pasos = {p["paso"][:3]: p for p in r["pasos"]}
caso("Groq OK: 0a+0b+0c+0d+0e y ok", r["ok"] and list(pasos) == ["0a.", "0b.", "0c.", "0d.", "0e."], r["pasos"])
caso("3 peticiones: lista + llamada como el robot + llamada a herramienta", len(VISTO) == 3)
caso("Lista en https://api.groq.com/openai/v1/models con Bearer", str(VISTO[0].url) == "https://api.groq.com/openai/v1/models"
     and VISTO[0].headers["authorization"] == f"Bearer {FALSA}")
caso("Chat en https://api.groq.com/openai/v1/chat/completions (las dos)", all(str(v.url) == "https://api.groq.com/openai/v1/chat/completions" for v in VISTO[1:]))
c1, c2 = json.loads(VISTO[1].content), json.loads(VISTO[2].content)
caso("Las dos con stream + tools, sin extra_body ni tool_choice (como el robot)",
     set(c1) == set(c2) == {"model", "messages", "stream", "tools"} and c1["stream"] is True and c2["stream"] is True)
caso("0d: la herramienta de prueba tiene un argumento obligatorio", c2["tools"][0]["function"]["parameters"]["required"] == ["ciudad"])
caso("0d: argumentos troceados reconstruidos (ciudad «Madrid»)", pasos["0d."]["ok"] and "Madrid" in pasos["0d."]["detalle"], pasos["0d."])
caso("0e: límites leídos de las cabeceras (1.000/día, 14.000/min)", pasos["0e."]["ok"] and "1.000 peticiones al día" in pasos["0e."]["detalle"]
     and "14.000 tokens por minuto" in pasos["0e."]["detalle"], pasos["0e."])
caso("0e: con 14.000/min avisa de que cabe UNA llamada por minuto", "UNA llamada por minuto" in pasos["0e."]["detalle"])
caso("Lista de la cuenta sin whisper, guard ni orpheus", r["modelos_cuenta"] == ["llama-3.1-8b-instant", "llama-3.3-70b-versatile", "openai/gpt-oss-120b"], r["modelos_cuenta"])
caso("Resultado sin la clave", sin_clave(json.dumps(r)))

r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(lim={"x-ratelimit-limit-requests": "14400", "x-ratelimit-limit-tokens": "30000"}))
caso("TPM 30.000 => unas 2 llamadas por minuto (13.000 por frase)", r["ok"] and "unas 2 llamadas por minuto" in r["pasos"][-1]["detalle"], r["pasos"][-1])

r = correr("groq", "openai/gpt-oss-120b", FALSA, transport=groq_falso(lim={"x-ratelimit-limit-requests": "1000", "x-ratelimit-limit-tokens": "8000"}))
caso("TPM 8.000 < 13.000 por frase => NO se guarda, con el motivo", not r["ok"] and not r["pasos"][-1]["ok"]
     and "rechazaría" in r["pasos"][-1]["detalle"] and "8.000 tokens por minuto" in r["pasos"][-1]["detalle"], r["pasos"][-1])
caso("…y no devuelve respuesta", r["respuesta"] == "")

r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(lim={}))
caso("Sin cabeceras de límites: 0e no aparece y vale con 0d", r["ok"] and r["pasos"][-1]["paso"].startswith("0d."), r["pasos"][-1])

r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(sse_tool=SSE_TEXTO))
caso("El modelo contesta texto en vez de pedir la herramienta => falla", not r["ok"] and "no pidió la herramienta" in r["pasos"][3]["detalle"], r["pasos"])
roto = [SSE_TOOL[0], 'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"ciudad\\": "}}]}}]}', "data: [DONE]"]
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(sse_tool=roto))
caso("Argumentos que no son JSON => falla", not r["ok"] and "formato" in r["pasos"][3]["detalle"])
otra = [SSE_TOOL[0].replace("hora_de_prueba", "otra_cosa"), SSE_TOOL[1], SSE_TOOL[2], "data: [DONE]"]
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(sse_tool=otra))
caso("Herramienta con otro nombre => falla", not r["ok"])
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(chat2=429, cuerpo2={"error": {"message": f"Rate limit reached for model on tokens per day (TPD) {FALSA}"}}))
caso("429 en 0d => falla «límite de uso» con el mensaje tapado", not r["ok"] and "límite de uso" in r["pasos"][3]["detalle"] and sin_clave(json.dumps(r)), r["pasos"])
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(chat2=413, cuerpo2={"error": {"message": "Request too large"}}))
caso("413 => «supera el límite de tu plan»", not r["ok"] and "supera el límite de tu plan" in r["pasos"][3]["detalle"])
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(chat2=400, cuerpo2={"error": {"message": "Failed to call a function", "code": "tool_use_failed", "failed_generation": "<function=x>"}}))
caso("400 tool_use_failed => falla con el motivo", not r["ok"] and "rechaza" in r["pasos"][3]["detalle"])
VISTO.clear()
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(chat1=401))
caso("Si 0c falla, NO se hace 0d (2 peticiones)", not r["ok"] and len(VISTO) == 2 and len(r["pasos"]) == 3)


def otro_falso():
    def h(req):
        VISTO.append(req)
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "claude-haiku-5-5"}]})
        return httpx.Response(200, text="\n\n".join(SSE_TEXTO) + "\n\n", headers={"content-type": "text/event-stream", **LIM_OK})
    return httpx.MockTransport(h)


for prov, mod in (("claude", "claude-haiku-5-5"), ("gemini", "gemini-3.5-flash-lite"), ("deepseek", "deepseek-flash"), ("openai", "gpt-6.2-sol")):
    VISTO.clear()
    r = correr(prov, mod, FALSA, transport=otro_falso())
    caso(f"{prov}: paso 0 como antes (2 peticiones, sin 0d/0e)", r["ok"] and len(VISTO) == 2 and len(r["pasos"]) == 3)

caso("limites_cuenta: cabeceras basura => None", vl.limites_cuenta({"x-ratelimit-limit-tokens": "abc"}) is None)
caso("TOKENS_FRASE: fuente única en cerebro.py (13.000, medida real)", vl.TOKENS_FRASE == 13000 == vl.cerebro.TOKENS_FRASE
     and vl.cerebro.TOKENS_FRASE_TXT == "13.000")
_nota = vl.cerebro.PROVEEDORES["groq"]["nota"]
caso("La nota de Groq sale de la misma cifra (13.000; sin «9.000» ni marcador)", "unos 13.000 tokens" in _nota
     and "9.000" not in _nota and "{tokens_frase}" not in _nota, _nota)
r = correr("groq", "llama-3.3-70b-versatile", FALSA, transport=groq_falso(lim={"x-ratelimit-limit-requests": "1000", "x-ratelimit-limit-tokens": "12000"}))
caso("TPM 12.000 (plan gratis de llama-3.3) < 13.000 => NO se guarda", not r["ok"] and "unos 13.000 tokens" in r["pasos"][-1]["detalle"], r["pasos"][-1])

# =========================================================================== D. web
print("D. Web (TestClient)")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
cw = TestClient(web.app)
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
r = cw.get("/", headers=AUT)
html = r.text
caso("GET / 200", r.status_code == 200)
caso("Opción «Groq — Plan gratis»", re.search(r'<option value="groq">Groq — Plan gratis</option>', html) is not None)
caso("Opción «Gemini (Google) — Plan gratis»", re.search(r'<option value="gemini">Gemini \(Google\) — Plan gratis</option>', html) is not None)
caso("Claude sin «Plan gratis»", re.search(r'<option value="claude"[^>]*>[^<]*Plan gratis', html) is None)
datos = json.loads(re.search(r'id="datos-cerebro">(.*?)</script>', html).group(1))
caso("datos-cerebro: 5 proveedores con Groq (+ Ollama [8]), sin campos de clave", set(datos["proveedores"]) == {"claude", "openai", "gemini", "deepseek", "groq", "ollama"}
     and all(set(p["clave"]) == {"configurada", "ultimos4", "longitud"} for p in datos["proveedores"].values()))
caso("datos-cerebro: avisos exactos de Groq y Gemini", datos["proveedores"]["groq"]["aviso"] == AVISO_GROQ and datos["proveedores"]["gemini"]["aviso"] == AVISO_GEMINI
     and datos["proveedores"]["groq"]["plan_gratis"] and not datos["proveedores"]["claude"]["plan_gratis"])
caso("Caja de aviso presente y oculta de entrada (la muestra el JS)", re.search(r'<div class="aviso-plan" id="c-aviso" hidden><span class="badge">Plan gratis</span>', html) is not None)
caso("El JS muestra el aviso solo si plan_gratis", "cAviso.hidden = !p.plan_gratis" in html)
caso("La ayuda de «Probar» menciona la llamada extra de Groq", "en Groq, otra más que pide una herramienta" in html)
caso("GET / sin la clave", sin_clave(html))

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
