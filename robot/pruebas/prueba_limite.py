"""Pruebas del parche [limite] de openai.py (aviso hablado ante un 429). Contenedor DESECHABLE con la
imagen del robot y --network none: el proveedor está SIMULADO con httpx.MockTransport.

  /x/openai.py       = parche (robot/parches/openai.py)
  /x/openai.py.orig  = original de la imagen, para comparar las respuestas normales
Uso: bash robot/pruebas/correr.sh
"""

import importlib.util
import json
import sys
import time

sys.path.insert(0, "/opt/xiaozhi-esp32-server")

import httpx  # noqa: E402
import openai  # noqa: E402


def cargar(ruta, nombre):
    import importlib.machinery
    spec = importlib.util.spec_from_file_location(nombre, ruta, loader=importlib.machinery.SourceFileLoader(nombre, ruta))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


P = cargar("/x/openai.py", "parche")
O = cargar("/x/openai.py.orig", "original")

FALLOS, N = [], 0


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {detalle}" if detalle and not cond else ""))


CFG_GROQ = {"type": "openai", "model_name": "llama-3.3-70b-versatile", "url": "https://api.groq.com/openai/v1", "api_key": "CLAVE_FALSA_DE_PRUEBA_LIMITE_GROQ"}
CFG_CLAUDE = {"type": "openai", "model_name": "claude-haiku-5-5", "url": "https://api.anthropic.com/v1/", "api_key": "CLAVE_FALSA_DE_PRUEBA_LIMITE_CLAUDE"}
DIALOGO = [{"role": "system", "content": "Eres Latiddo."}, {"role": "user", "content": "Hola"}]
TOOLS = [{"type": "function", "function": {"name": "get_weather", "description": "tiempo",
                                           "parameters": {"type": "object", "properties": {"ciudad": {"type": "string"}}, "required": []}}}]

SSE_TEXTO = ['data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"role":"assistant","content":"Ho"}}]}',
             'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"la, ¿qué tal?"}}]}',
             'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
             "data: [DONE]"]
SSE_TOOL = ['data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"c1","type":"function","function":{"name":"get_weather","arguments":""}}]}}]}',
            'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"ciudad\\":\\"Madrid\\"}"}}]}}]}',
            'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}',
            "data: [DONE]"]

GROQ_DIA = {"error": {"message": "Rate limit reached for model `llama-3.3-70b-versatile` in organization `org_x` service tier `on_demand` on tokens per day (TPD): Limit 100000, Used 99980, Requested 9123. Please try again in 2h11m.", "type": "tokens", "code": "rate_limit_exceeded"}}
GROQ_RPD = {"error": {"message": "Rate limit reached for model `openai/gpt-oss-120b` in organization `org_x` service tier `on_demand` on requests per day (RPD): Limit 1000, Used 1000, Requested 1.", "type": "requests", "code": "rate_limit_exceeded"}}
GROQ_MIN = {"error": {"message": "Rate limit reached for model `llama-3.3-70b-versatile` in organization `org_x` service tier `on_demand` on tokens per minute (TPM): Limit 12000, Used 9100, Requested 9123. Please try again in 30.6s.", "type": "tokens", "code": "rate_limit_exceeded"}}
GEMINI_DIA = [{"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.", "status": "RESOURCE_EXHAUSTED",
                         "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests", "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}]
GEMINI_MIN = [{"error": {"code": 429, "message": "You exceeded your current quota.", "status": "RESOURCE_EXHAUSTED",
                         "details": [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}]}}]
ANTHROPIC_MIN = {"type": "error", "error": {"type": "rate_limit_error", "message": "This request would exceed the rate limit for your organization of 50,000 input tokens per minute."}}
OPENAI_MIN = {"error": {"message": "Rate limit reached for gpt-x in organization org-x on tokens per min (TPM): Limit 30000, Used 29000, Requested 2000.", "type": "tokens", "code": "rate_limit_exceeded"}}
OPENAI_SALDO = {"error": {"message": "You exceeded your current quota, please check your plan and billing details.", "type": "insufficient_quota", "code": "insufficient_quota"}}


def proveedor(modulo, cfg, respuestas):
    """respuestas: lista de (status, cuerpo|sse_lineas, cabeceras). La última se repite."""
    vistos = []

    def h(req):
        vistos.append(req)
        st, cuerpo, cab = respuestas[min(len(vistos) - 1, len(respuestas) - 1)]
        if st == 200:
            return httpx.Response(200, text="\n\n".join(cuerpo) + "\n\n", headers={"content-type": "text/event-stream", **cab})
        return httpx.Response(st, json=cuerpo, headers=cab)

    p = modulo.LLMProvider(dict(cfg))
    p.client = p.client.with_options(http_client=httpx.Client(transport=httpx.MockTransport(h)))
    return p, vistos


def todo(gen):
    return list(gen)


def con_funciones(p):
    return [(c, None if t is None else json.dumps([x.model_dump() for x in t])) for c, t in p.response_with_functions("s", [dict(m) for m in DIALOGO], functions=TOOLS)]


print("A. Clasificación del 429")
for nombre, cuerpo, esperado in (("Groq TPD", GROQ_DIA, "dia"), ("Groq RPD", GROQ_RPD, "dia"), ("Groq TPM", GROQ_MIN, "minuto"),
                                 ("Gemini PerDay", GEMINI_DIA, "dia"), ("Gemini PerMinute", GEMINI_MIN, "minuto"),
                                 ("Anthropic per minute", ANTHROPIC_MIN, "minuto"), ("OpenAI per min", OPENAI_MIN, "minuto"),
                                 ("OpenAI sin saldo (insufficient_quota)", OPENAI_SALDO, None)):
    p, _ = proveedor(P, CFG_GROQ, [(429, cuerpo, {"retry-after": "3600"})])
    try:
        p.client.chat.completions.create(model="m", messages=DIALOGO)
        tipo = "sin error"
    except openai.RateLimitError as exc:
        tipo = P.tipo_limite(exc)
    caso(f"{nombre} => {esperado}", tipo == esperado, tipo)

print("B. Groq simulado: aviso hablado y reintentos")
caso("Cliente del parche = _ClienteLatiddo con los reintentos de serie (2)", isinstance(P.LLMProvider(dict(CFG_GROQ)).client, P._ClienteLatiddo)
     and P.LLMProvider(dict(CFG_GROQ)).client.max_retries == 2)
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_DIA, {"retry-after": "7860"})])
t0 = time.monotonic()
r = con_funciones(p)
caso("Cupo diario (con herramientas): dice el aviso del día", r == [(P.MENSAJE_LIMITE_DIA, None)], r)
caso("Cupo diario: espera pedida > 10 s => sin reintento (1 petición, sin esperar)", len(v) == 1 and time.monotonic() - t0 < 2, (len(v), time.monotonic() - t0))
caso("Texto exacto del aviso del día", P.MENSAJE_LIMITE_DIA == "He llegado al límite gratis de hoy, prueba más tarde.")
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_MIN, {"retry-after": "1"})])
t0 = time.monotonic()
r = con_funciones(p)
caso("Por minuto: dice el aviso del minuto", r == [(P.MENSAJE_LIMITE_MINUTO, None)], r)
caso("Por minuto con espera 1 s: UN solo reintento (2 peticiones)", len(v) == 2 and 0.9 < time.monotonic() - t0 < 4, (len(v), time.monotonic() - t0))
caso("Texto exacto del aviso del minuto", P.MENSAJE_LIMITE_MINUTO == "Espera un minuto y vuelve a preguntarme.")
caso("El reintento lleva x-stainless-retry-count=1", v[1].headers.get("x-stainless-retry-count") == "1")
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_MIN, {"retry-after": "1"}), (200, SSE_TEXTO, {})])
r = con_funciones(p)
caso("Si el reintento sale bien, respuesta normal", "".join(c or "" for c, _ in r) == "Hola, ¿qué tal?" and len(v) == 2, r)
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_MIN, {"retry-after": "30"})])
t0 = time.monotonic()
r = con_funciones(p)
caso("Por minuto con espera 30 s: no reintenta (no deja al robot callado)", r == [(P.MENSAJE_LIMITE_MINUTO, None)] and len(v) == 1 and time.monotonic() - t0 < 2)
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_MIN, {"retry-after": "1", "x-should-retry": "false"})])
con_funciones(p)
caso("x-should-retry: false se respeta", len(v) == 1)
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_DIA, {"retry-after": "7860"})])
r = todo(p.response("s", [dict(m) for m in DIALOGO]))
caso("response() (modo sin herramientas): también avisa", r == [P.MENSAJE_LIMITE_DIA], r)
p, v = proveedor(P, CFG_GROQ, [(429, GROQ_DIA, {"retry-after": "7860"})])
try:
    p.response_no_stream("sistema", "usuario")
    caso("Resumen de memoria: el 429 se propaga (nunca guarda el aviso)", False)
except openai.RateLimitError:
    caso("Resumen de memoria: el 429 se propaga (nunca guarda el aviso)", True)

print("C. Resto de errores: como hoy")
p, v = proveedor(P, CFG_GROQ, [(429, OPENAI_SALDO, {})])
try:
    con_funciones(p)
    caso("429 sin tipo reconocible => se propaga (system_error_response)", False)
except openai.RateLimitError:
    caso("429 sin tipo reconocible => se propaga (system_error_response)", len(v) == 2)
p, v = proveedor(P, CFG_GROQ, [(401, {"error": {"message": "Invalid API Key"}}, {})])
try:
    con_funciones(p)
    caso("401 => se propaga igual que antes, sin reintento", False)
except openai.AuthenticationError:
    caso("401 => se propaga igual que antes, sin reintento", len(v) == 1)
p, v = proveedor(P, CFG_GROQ, [(500, {"error": {"message": "boom"}}, {})])
po, vo = proveedor(O, CFG_GROQ, [(500, {"error": {"message": "boom"}}, {})])
for prov in (p, po):
    try:
        con_funciones(prov)
    except openai.InternalServerError:
        pass
caso("500 => mismos reintentos que el original (3 peticiones)", len(v) == len(vo) == 3, (len(v), len(vo)))
p, v = proveedor(P, CFG_GROQ, [(413, {"error": {"message": "Request too large for model on tokens per minute (TPM)"}}, {})])
try:
    con_funciones(p)
    caso("413 (petición demasiado grande) => se propaga como hoy", False)
except openai.APIStatusError:
    caso("413 (petición demasiado grande) => se propaga como hoy", len(v) == 1)
po, _ = proveedor(O, CFG_GROQ, [(429, GROQ_DIA, {"retry-after": "7860"})])
try:
    con_funciones(po)
    caso("(referencia) el ORIGINAL ante un 429 lanza la excepción", False)
except openai.RateLimitError:
    caso("(referencia) el ORIGINAL ante un 429 lanza la excepción", True)

print("D. Regresión con Claude (mismas respuestas que el original)")
for nombre, sse in (("texto en streaming", SSE_TEXTO), ("llamada a herramienta en streaming", SSE_TOOL)):
    p, v = proveedor(P, CFG_CLAUDE, [(200, sse, {})])
    po, vo = proveedor(O, CFG_CLAUDE, [(200, sse, {})])
    a, b = con_funciones(p), con_funciones(po)
    caso(f"Claude {nombre}: idéntico al original", a == b and len(a) > 0, (a, b))
    caso(f"Claude {nombre}: misma petición (URL y cuerpo)", str(v[0].url) == str(vo[0].url) == "https://api.anthropic.com/v1/chat/completions"
         and json.loads(v[0].content) == json.loads(vo[0].content))
p, _ = proveedor(P, CFG_CLAUDE, [(200, SSE_TEXTO, {})])
po, _ = proveedor(O, CFG_CLAUDE, [(200, SSE_TEXTO, {})])
caso("Claude response(): idéntico al original", todo(p.response("s", [dict(m) for m in DIALOGO])) == todo(po.response("s", [dict(m) for m in DIALOGO])))
p, _ = proveedor(P, CFG_CLAUDE, [(200, SSE_TEXTO, {})])
po, _ = proveedor(O, CFG_CLAUDE, [(200, SSE_TEXTO, {})])
caso("Claude response_no_stream (resumen de memoria): idéntico", p.response_no_stream("a", "b") == po.response_no_stream("a", "b") == "Hola, ¿qué tal?")
p, v = proveedor(P, CFG_CLAUDE, [(429, ANTHROPIC_MIN, {"retry-after": "1"})])
r = con_funciones(p)
caso("Claude 429 por minuto: aviso del minuto tras 1 reintento", r == [(P.MENSAJE_LIMITE_MINUTO, None)] and len(v) == 2)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
