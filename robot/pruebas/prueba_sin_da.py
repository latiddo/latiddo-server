"""Pruebas de [sin-da] (data/openai.py) y del filtro de temporales de [memfix] (data/mem_local_short.py), en un
contenedor DESECHABLE con la imagen del robot y --network none (proveedor simulado con httpx.MockTransport).
Los ejemplos temporales se generan con el código REAL del servidor (ConnectionHandler._inject_tool_call_fewshot y
Dialogue.get_llm_dialogue_with_memory), no con una copia.

Montajes (O = /opt/xiaozhi-esp32-server):
  data/openai.py          -> $O/core/providers/llm/openai/openai.py
  data/openai.py.orig     -> /x/openai.py.orig
  data/mem_local_short.py -> $O/core/providers/memory/mem_local_short/mem_local_short.py
  (opcional) el mem_local_short.py anterior -> /x/mem_previo.py, para enseñar el fallo que se corrige
"""
import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import types

sys.path.insert(0, "/opt/xiaozhi-esp32-server")
import httpx  # noqa: E402

from core.providers.llm.openai import openai as P  # noqa: E402  el parche montado
from core.utils.dialogue import Dialogue, Message  # noqa: E402
from core.connection import ConnectionHandler, DIRECT_ANSWER_TOOL  # noqa: E402
from core.providers.memory.mem_local_short import mem_local_short as M  # noqa: E402


def cargar(ruta, nombre):
    spec = importlib.util.spec_from_file_location(nombre, ruta, loader=importlib.machinery.SourceFileLoader(nombre, ruta))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


O = cargar("/x/openai.py.orig", "original")
FALLOS, N = [], 0


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {detalle}" if detalle and not cond else ""))


CFG = {"type": "openai", "model_name": "claude-haiku-5-5", "url": "https://api.anthropic.com/v1/", "api_key": "CLAVE_FALSA_DE_PRUEBA_SIN_DA"}
TOOL = lambda n: {"type": "function", "function": {"name": n, "description": n, "parameters": {"type": "object", "properties": {}}}}  # noqa: E731
SSE = ['data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"role":"assistant","content":"unos "}}]}',
       'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"mil años"}}]}',
       'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
       "data: [DONE]"]


def proveedor(modulo, cfg):
    vistos = []

    def h(req):
        vistos.append(json.loads(req.content))
        return httpx.Response(200, text="\n\n".join(SSE) + "\n\n", headers={"content-type": "text/event-stream"})

    p = modulo.LLMProvider(dict(cfg))
    p.client = p.client.with_options(http_client=httpx.Client(transport=httpx.MockTransport(h)))
    return p, vistos


def dialogo(con_salida=True, reales=()):
    """Diálogo como lo arma el servidor: system + ejemplos temporales (código real) + mensajes reales."""
    d = Dialogue()
    d.put(Message(role="system", content="Eres Latiddo."))
    nombres = ["get_weather", "self_screen_draw"] + (["handle_exit_intent"] if con_salida else [])
    falso = types.SimpleNamespace(intent_type="function_call", dialogue=d,
                                  func_handler=types.SimpleNamespace(get_functions=lambda: [TOOL(n) for n in nombres]),
                                  logger=types.SimpleNamespace(bind=lambda **k: types.SimpleNamespace(debug=lambda *a: None)))
    ConnectionHandler._inject_tool_call_fewshot(falso)
    for m in reales:
        d.put(m)
    return d


def texto(msgs):
    return json.dumps(msgs, ensure_ascii=False)


REALES = [Message(role="user", content="dime un dato curioso"),
          Message(role="assistant", tool_calls=[{"id": "call_real_1", "function": {"name": "self_screen_draw", "arguments": "{\"tipo\": \"fraccion\"}"}, "type": "function", "index": 0}]),
          Message(role="tool", tool_call_id="call_real_1", content="Dibujado."),
          Message(role="assistant", content="Hecho, ahí tienes 3/4."),
          Message(role="user", content="¿y otro?")]
FUNCS = [TOOL("get_weather"), TOOL("self_screen_draw"), TOOL("handle_exit_intent"), DIRECT_ANSWER_TOOL]

print("A. [sin-da] petición al modelo")
d = dialogo(reales=REALES)
lista = d.get_llm_dialogue_with_memory(None, None)
caso("el servidor real mete los ejemplos (cuento y salida) en el diálogo", "给我讲个故事吧" in texto(lista) and "拜拜" in texto(lista))
p, v = proveedor(P, CFG)
r = list(p.response_with_functions("s", [dict(m) for m in lista], functions=list(FUNCS)))
req = v[0]
nombres = [t["function"]["name"] for t in req.get("tools", [])]
caso("sin direct_answer en tools; las demás, en el mismo orden", nombres == ["get_weather", "self_screen_draw", "handle_exit_intent"], str(nombres))
caso("sin ningún ejemplo temporal (cuento, salida, fewshot_*)", not any(s in texto(req["messages"]) for s in ("给我讲个故事吧", "拜拜", "再见", "fewshot_", "已直接回复", "退出意图")), texto(req["messages"])[:300])
esperado = [m for m in lista if m not in [x for x in lista if "fewshot_" in texto(x) or texto(x).count("给我讲个故事吧") or "拜拜" in texto(x) or "再见" in texto(x)]]
esperado = O.LLMProvider.normalize_dialogue([dict(m) for m in esperado])  # como de serie: content "" en las llamadas
caso("system y conversación real intactos y en orden", req["messages"] == esperado, texto(req["messages"]))
caso("la herramienta real (call_real_1) y su respuesta siguen", "call_real_1" in texto(req["messages"]) and "Dibujado." in texto(req["messages"]))
caso("el flujo de salida no cambia (texto tal cual, con su espacio)", "".join(c or "" for c, _ in r) == "unos mil años", str(r))
caso("el diálogo del servidor no se modifica", "给我讲个故事吧" in texto(lista))

d2 = dialogo(con_salida=False, reales=REALES[:1])
p, v = proveedor(P, CFG)
list(p.response_with_functions("s", d2.get_llm_dialogue_with_memory(None, None), functions=[TOOL("get_weather"), DIRECT_ANSWER_TOOL]))
caso("sin handle_exit_intent (sin despedida de ejemplo): también se quita el ejemplo del cuento", "给我讲个故事吧" not in texto(v[0]["messages"])
     and [m["role"] for m in v[0]["messages"]] == ["system", "user"], texto(v[0]["messages"]))

p, v = proveedor(P, CFG)
list(p.response_with_functions("s", [{"role": "system", "content": "x"}, {"role": "user", "content": "hola"}], functions=[DIRECT_ANSWER_TOOL]))
caso("si solo quedaba direct_answer, la petición va sin «tools»", "tools" not in v[0], str(v[0].keys()))

p, v = proveedor(P, CFG)
list(p.response_with_functions("s", [{"role": "user", "content": "hola"}], functions=None))
caso("sin herramientas (functions=None) tampoco manda «tools»", "tools" not in v[0])

vecino = [{"role": "system", "content": "x"},
          {"role": "user", "content": "拜拜"},
          {"role": "assistant", "tool_calls": [{"id": "fewshot_exit_001", "type": "function", "function": {"name": "handle_exit_intent", "arguments": "{\"say_goodbye\": \"再见\"}"}}]},
          {"role": "tool", "tool_call_id": "fewshot_exit_001", "content": "ok"},
          {"role": "assistant", "content": "Esto lo dijo de verdad"},
          {"role": "user", "content": "hola"}]
caso("un mensaje real del asistente tras un ejemplo NO se quita (solo si repite el argumento)",
     [m.get("content") for m in P.sin_fewshot(vecino)] == ["x", "Esto lo dijo de verdad", "hola"], texto(P.sin_fewshot(vecino)))

print("B. «direct_answer: true» lo deja como de serie (= original)")
for desc, cfg in (("direct_answer: true", {**CFG, "direct_answer": True}), ("direct_answer: \"sí\"", {**CFG, "direct_answer": "sí"})):
    p, v = proveedor(P, cfg)
    po, vo = proveedor(O, CFG)
    msgs = d.get_llm_dialogue_with_memory(None, None)
    list(p.response_with_functions("s", [dict(m) for m in msgs], functions=list(FUNCS)))
    list(po.response_with_functions("s", [dict(m) for m in msgs], functions=list(FUNCS)))
    caso(f"{desc}: petición idéntica a la del original", v[0] == vo[0])
p, v = proveedor(P, {**CFG, "direct_answer": False})
list(p.response_with_functions("s", [dict(m) for m in lista], functions=list(FUNCS)))
caso("direct_answer: false = quitado (lo mismo que sin la línea)", "direct_answer" not in texto(v[0].get("tools")))
p, v = proveedor(P, CFG)
po, vo = proveedor(O, CFG)
llano = [{"role": "system", "content": "x"}, {"role": "user", "content": "hola"}]
list(p.response_with_functions("s", [dict(m) for m in llano], functions=[TOOL("get_weather")]))
list(po.response_with_functions("s", [dict(m) for m in llano], functions=[TOOL("get_weather")]))
caso("sin direct_answer ni ejemplos, la petición es idéntica a la del original", v[0] == vo[0])
p, v = proveedor(P, CFG)
po, vo = proveedor(O, CFG)
list(p.response("s", [dict(m) for m in lista]))
list(po.response("s", [dict(m) for m in lista]))
caso("response() (sin herramientas) no cambia", v[0] == vo[0])

print("C. [memfix] el resumen de memoria no ve los ejemplos temporales")


class LLMFalso:
    model_name = "falso"
    api_key = "CLAVE_FALSA_DE_PRUEBA_MEMORIA"

    def __init__(self):
        self.vistos = []

    def response_no_stream(self, prompt, msg, **kw):
        self.vistos.append(msg)
        return '{"perfil": {"nombre": ""}}'


def memoria(modulo):
    llm = LLMFalso()
    m = modulo.MemoryProvider({}, None)
    m.memory_path = os.path.join(tempfile.mkdtemp(), ".memory.yaml")
    m.init_memory("98:00:00:00:00:01", llm, save_to_file=True)
    m.memory_path = os.path.join(tempfile.mkdtemp(), ".memory.yaml")
    return m, llm


m, llm = memoria(M)
d = dialogo(reales=[Message(role="user", content="dime un dato curioso"),
                    Message(role="assistant", tool_calls=[{"id": "call_real_1", "function": {"name": "self_screen_draw", "arguments": "{}"}, "type": "function", "index": 0}]),
                    Message(role="tool", tool_call_id="call_real_1", content="Dibujado."),
                    Message(role="assistant", content="La tablilla Plimpton 322.")])
asyncio.run(m.save_memory(d.dialogue, "s1"))
caso("se resume la conversación real", len(llm.vistos) == 1 and "User: dime un dato curioso" in llm.vistos[0] and "Plimpton 322" in llm.vistos[0])
caso("sin el cuento ni la despedida de ejemplo", llm.vistos and not any(s in llm.vistos[0] for s in ("给我讲个故事吧", "拜拜", "再见")), (llm.vistos or [""])[0][:200])
caso("sin «Assistant: None» de las llamadas a herramientas", llm.vistos and "None" not in llm.vistos[0])
caso("se guarda en el archivo", os.path.exists(m.memory_path))

m, llm = memoria(M)
asyncio.run(m.save_memory(dialogo().dialogue, "s2"))
caso("conexión sin conversación real (solo ejemplos): no se resume ni se guarda", llm.vistos == [] and not os.path.exists(m.memory_path))
m, llm = memoria(M)
asyncio.run(m.save_memory(dialogo(reales=[Message(role="assistant", content="Hola")]).dialogue, "s3"))
caso("sin ningún mensaje del usuario: no se resume", llm.vistos == [])

if os.path.exists("/x/mem_previo.py"):
    previo = cargar("/x/mem_previo.py", "core.providers.memory.mem_local_short.mem_previo")
    m, llm = memoria(previo)
    asyncio.run(m.save_memory(dialogo().dialogue, "s4"))
    caso("(el fallo) la versión anterior resumía «User: 给我讲个故事吧» sin conversación real",
         len(llm.vistos) == 1 and "User: 给我讲个故事吧" in llm.vistos[0])

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
