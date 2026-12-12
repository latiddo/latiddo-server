"""Pruebas de «Usar un Ollama que ya tengo» (punto 8, 12/12/2026). Contenedor DESECHABLE, --network none:
  - el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre una copia en /tmp
  - Ollama está SIMULADO (httpx.MockTransport, como el de la prueba en Mint: 0.40.16 con qwen3.5:2b)
  - Docker está SIMULADO: no se reinicia nada; la web habla con el aplicador en memoria (ASGI)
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
import time
from pathlib import Path

import httpx
import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TEXTO = REAL.read_text(encoding="utf-8")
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
from app import ollama as ol  # noqa: E402
from app import validacion_ollama as vo  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

CFG = yaml.safe_load(TEXTO)
REALES = [v for v in hi.secretos(CFG).values() if cb.es_clave_real(v)]
FALLOS, N = [], 0


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    d = re.sub(r"\b(gsk_|sk-|xai-|m0-)[A-Za-z0-9_\-]{6,}", r"\1<clave>", str(detalle))
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {d}" if detalle and not cond else ""))


def sin_clave(t):
    return not any(c in t for c in REALES)


def correr(c):
    return asyncio.run(c)


# =========================================================================== A. dirección
print("A. Dirección de Ollama (solo red de casa)")
for entrada, esperado in (("192.168.0.50", "http://192.168.0.50:11434"), ("http://192.168.0.50:11434/", "http://192.168.0.50:11434"),
                          ("http://192.168.0.50:11434/v1", "http://192.168.0.50:11434"), ("10.0.0.3:8080", "http://10.0.0.3:8080"),
                          ("http://172.20.1.2:11434", "http://172.20.1.2:11434"), ("pc-salon", "http://pc-salon:11434"),
                          ("http://NAS.local:11434", "http://nas.local:11434"), ("https://192.168.0.9:443", "https://192.168.0.9:443")):
    try:
        caso(f"{entrada!r} => {esperado}", ol.normalizar_url(entrada) == esperado, ol.normalizar_url(entrada))
    except ErrorEdicion as exc:
        caso(f"{entrada!r} => {esperado}", False, str(exc))
for entrada, que in (("localhost", "OLLAMA_HOST"), ("http://127.0.0.1:11434", "OLLAMA_HOST"), ("0.0.0.0", "OLLAMA_HOST"),
                     ("8.8.8.8", "red de casa"), ("http://ollama.example.com", "red de casa"), ("169.254.1.1", "red de casa"),
                     ("http://u:p@192.168.0.5", "no es válida"), ("http://192.168.0.5:11434/api", "no lleva ruta"),
                     ("http://192.168.0.5:99999", "puerto"), ("ftp://192.168.0.5", "no es válida"), ("http://[fe80::1]:11434", "IPv4"),
                     ("", "Escribe"), (None, "Escribe"), ("http://192.168.0.5?x=1", "no es válida"), ("a b", "no es válida")):
    try:
        ol.normalizar_url(entrada)
        caso(f"Rechaza {entrada!r}", False)
    except ErrorEdicion as exc:
        caso(f"Rechaza {entrada!r} ({que})", que in str(exc), str(exc))

# =========================================================================== B. edición del config
print("B. Edición del config (texto)")
URL = "http://192.168.0.50:11434"
n = ol.preparar(TEXTO, URL, "qwen3.5:2b")
c = yaml.safe_load(n)
caso("Bloque añadido exacto (type openai, base_url /v1, relleno «ollama»)", c["LLM"][ol.BLOQUE] ==
     {"type": "openai", "model_name": "qwen3.5:2b", "base_url": URL + "/v1", "api_key": "ollama"}, c["LLM"].get(ol.BLOQUE))
caso("selected_module.LLM => OllamaOpenAILLM", c["selected_module"]["LLM"] == ol.BLOQUE)
caso("Las claves de los demás proveedores no cambian", hi.secretos(c) | {} and all(hi.secretos(c).get(r) == v for r, v in hi.secretos(CFG).items()))
caso("El bloque lleva su comentario [ollama]", "# [ollama]" in n)
est = cb.leer_cerebro(c)
caso("leer_cerebro: proveedor «ollama», modelo y dirección", est["proveedor"] == "ollama" and est["modelo"] == "qwen3.5:2b"
     and est["proveedores"]["ollama"]["url"] == URL, est.get("proveedores", {}).get("ollama"))
caso("«ollama» no cuenta como clave (ni nueva ni distinta)", hi.claves_distintas(CFG, c) == [])
r = hi.resumir(TEXTO, n)
caso("Historial: «Cerebro: … → «Ollama · qwen3.5:2b»»", len(r) == 1 and r[0].startswith("Cerebro: ") and r[0].endswith("«Ollama · qwen3.5:2b»"), r)
n2 = ol.preparar(n, "http://192.168.0.60:11434", "qwen3:4b")
dif = [l for l in __import__("difflib").unified_diff(n.split("\n"), n2.split("\n"), lineterm="", n=0) if l[:1] in "+-" and not l.startswith(("+++", "---"))]
caso("Bloque existente: solo cambian modelo y dirección (2 líneas)", len(dif) == 4 and n2.count(f"  {ol.BLOQUE}:") == 1, dif)
modelo_claude = (CFG["LLM"].get("ClaudeLLM") or {}).get("model_name") or "claude-haiku-5-5"
if cb.clave_guardada(CFG, "claude"):
    n3 = cb.preparar(n2, "claude", modelo_claude, None)
    caso("Volver a Claude conserva su clave y deja el bloque de Ollama", yaml.safe_load(n3)["selected_module"]["LLM"] == "ClaudeLLM"
         and ol.leer(yaml.safe_load(n3))["url"] == "http://192.168.0.60:11434")
mano = n.replace("    type: openai\n    model_name: qwen3.5:2b", "    type: ollama\n    model_name: qwen3.5:2b")
try:
    ol.preparar(mano, URL, "qwen3.5:2b")
    caso("Bloque editado a mano (type ollama) => rechazado", False)
except ErrorEdicion as exc:
    caso("Bloque editado a mano (type ollama) => rechazado", "a mano" in str(exc))
for m in ("", "qwen 3", "x" * 101, None):
    try:
        ol.preparar(TEXTO, URL, m)
        caso(f"Modelo {m!r} => rechazado", False)
    except ErrorEdicion:
        caso(f"Modelo {m!r} => rechazado", True)
try:
    cb.preparar(TEXTO, "ollama", "qwen3.5:2b", None)
    caso("El camino de las claves (cerebro.preparar) no acepta «ollama»", False)
except ErrorEdicion:
    caso("El camino de las claves (cerebro.preparar) no acepta «ollama»", True)

# =========================================================================== C. paso 0 contra un Ollama simulado
print("C. Paso 0 contra un Ollama simulado (0.40.16, qwen3.5:2b)")
EST = {"tools": "si", "vram": 0, "ctx": 4096, "caido": False, "modelos": ["qwen3.5:2b", "nomic-embed-text:latest"]}
PEDIDOS = []


def sse(trozos):
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          content=("".join(f"data: {json.dumps(t)}\n\n" for t in trozos) + "data: [DONE]\n\n").encode())


def ollama_falso(req: httpx.Request):
    PEDIDOS.append((req.method, str(req.url)))
    if EST["caido"]:
        raise httpx.ConnectError("caído")
    if req.url.path == "/api/version":
        return httpx.Response(200, json={"version": "0.40.16"})
    if req.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": m, "size": 2_700_000_000} for m in EST["modelos"]]})
    if req.url.path == "/api/ps":
        return httpx.Response(200, json={"models": [{"name": "qwen3.5:2b", "size_vram": EST["vram"], "context_length": EST["ctx"]}]})
    if req.url.path == "/v1/chat/completions":
        cuerpo = json.loads(req.content)
        assert req.headers.get("authorization") == "Bearer ollama"
        if EST["tools"] == "no":
            return httpx.Response(400, json={"error": {"message": "registry.ollama.ai/library/qwen3.5:2b does not support tools"}})
        if cuerpo["tools"][0]["function"]["name"] == "hora_de_prueba":
            if EST["tools"] == "no_la_pide":
                return sse([{"choices": [{"delta": {"content": "Son las diez."}}]}])
            return sse([{"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "hora_de_prueba", "arguments": ""}}]}}]},
                        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"ciudad\": \"Madrid\"}"}}]}}]}])
        return sse([{"choices": [{"delta": {"content": "hola"}}]}])
    return httpx.Response(404, json={})


T = httpx.MockTransport(ollama_falso)
ok, det, ver, lista = correr(vo.modelos(URL, T))
caso("Ver modelos: versión y solo modelos de chat (sin embeddings)", ok and ver == "0.40.16" and [m["nombre"] for m in lista] == ["qwen3.5:2b"]
     and lista[0]["tam"] == "2.7 GB", (det, lista))
r = correr(vo.validar(URL, "qwen3.5:2b", "192.168.0.45", T))
pasos = {p["paso"]: p for p in r["pasos"]}
caso("Validar: OK con los 6 pasos", r["ok"] and list(pasos) == ["0a. Conexión con Ollama", "0b. Modelo", "0c. Llamada real como la del robot",
                                                                 "0d. Uso de herramientas", "0e. Dónde corre", "0f. Velocidad para conversar"], r["pasos"])
caso("0f: rápido => da los tiempos, sin aviso, y «lento» falso", r["lento"] is False and r["aviso_lento"] == ""
     and "primera respuesta en" in pasos["0f. Velocidad para conversar"]["detalle"] and "AVISO" not in pasos["0f. Velocidad para conversar"]["detalle"])
caso("0e: el contexto corto cita la cifra única (unos 13.000 por frase)", "unos 13.000 por frase" in pasos["0e. Dónde corre"]["detalle"], pasos["0e. Dónde corre"])
vo.UMBRAL_LENTO_S = -1  # simula un equipo lento sin esperar: cualquier tiempo «pasa de» -1 s
r = correr(vo.validar(URL, "qwen3.5:2b", "192.168.0.45", T))
caso("0f: lento (> umbral) => sigue OK pero con «lento» y el aviso fuerte", r["ok"] and r["lento"] is True
     and "Con este equipo el robot tardará demasiado en contestar: no es usable para conversar" in r["aviso_lento"]
     and "⚠ AVISO" in r["pasos"][-1]["detalle"] and r["pasos"][-1]["ok"], r["pasos"][-1])
vo.UMBRAL_LENTO_S = 30
caso("Umbral de lentitud: 30 s", vo.UMBRAL_LENTO_S == 30)
caso("0c mide el tiempo (primera respuesta y completa)", "primera respuesta en" in pasos["0c. Llamada real como la del robot"]["detalle"]
     and "respuesta completa en" in pasos["0c. Llamada real como la del robot"]["detalle"])
caso("0d: pide la herramienta (ciudad Madrid)", "hora_de_prueba" in pasos["0d. Uso de herramientas"]["detalle"])
caso("0e avisa: CPU (sin GPU) y contexto corto con OLLAMA_CONTEXT_LENGTH", "CPU" in pasos["0e. Dónde corre"]["detalle"]
     and "OLLAMA_CONTEXT_LENGTH=16384" in pasos["0e. Dónde corre"]["detalle"], pasos["0e. Dónde corre"])
EST.update(vram=2_000_000_000, ctx=16384)
r = correr(vo.validar(URL, "qwen3.5:2b", "", T))
_0e = next(p for p in r["pasos"] if p["paso"].startswith("0e."))
caso("GPU y contexto suficiente => sin avisos de CPU ni contexto", r["ok"] and "GPU" in _0e["detalle"]
     and "OLLAMA_CONTEXT_LENGTH" not in _0e["detalle"], _0e)
EST["tools"] = "no_la_pide"
r = correr(vo.validar(URL, "qwen3.5:2b", "", T))
caso("El modelo no pide la herramienta => AVISO, no fallo", r["ok"] and r["pasos"][3]["ok"] and "AVISO" in r["pasos"][3]["detalle"], r["pasos"][3])
EST["tools"] = "no"
r = correr(vo.validar(URL, "qwen3.5:2b", "", T))
caso("«does not support tools» => falla con una explicación", not r["ok"] and "no admite herramientas" in r["pasos"][-1]["detalle"], r["pasos"][-1])
EST["tools"] = "si"
r = correr(vo.validar(URL, "llama3.1:8b", "", T))
caso("Modelo no descargado => falla con «ollama pull»", not r["ok"] and "ollama pull llama3.1:8b" in r["pasos"][-1]["detalle"], r["pasos"][-1])
EST["caido"] = True
r = correr(vo.validar(URL, "qwen3.5:2b", "", T))
caso("Ollama no responde => explica OLLAMA_HOST=0.0.0.0", not r["ok"] and "OLLAMA_HOST=0.0.0.0" in r["pasos"][0]["detalle"], r["pasos"][0])
EST["caido"] = False
r = correr(vo.validar("http://127.0.0.1:11434", "qwen3.5:2b", "", T))
caso("Dirección localhost => falla sin llamar a nada", not r["ok"] and "localhost" in r["pasos"][0]["detalle"].lower(), r["pasos"])
caso("Nunca se llama fuera de la dirección pedida", all(u.startswith(URL) for _m, u in PEDIDOS), {u for _m, u in PEDIDOS})

# =========================================================================== D. aplicador + web
print("D. Aplicador (Docker simulado) y web")
import app.aplicador as ap  # noqa: E402

REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
ap.estado_conexion = lambda: {"abierta": False, "segundos_quieto": 300, "libre": True}
CONF.write_text(TEXTO, encoding="utf-8")
os.chmod(CONF, 0o640)
res = ap.aplicar_cerebro("ollama", "qwen3.5:2b", url="http://192.168.0.50:11434")
caso("Aplicador: escribe el bloque y reinicia", res["ok"] and ol.leer(yaml.safe_load(CONF.read_text(encoding="utf-8")))["en_uso"] and len(REINICIOS) == 1, res)
caso("…metadato del Historial con tarjeta Cerebro", json.loads(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8"))["tarjeta"] == "Cerebro")
time.sleep(1.05)
res = ap.aplicar_cerebro("ollama", "qwen3.5:2b", url="http://8.8.8.8:11434")
caso("Aplicador: dirección de internet => rechazado sin escribir", not res["ok"] and len(REINICIOS) == 1)
caso("Respuestas del aplicador sin claves", sin_clave(json.dumps(res, ensure_ascii=False)))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
_orig = httpx.AsyncClient
ASGI = httpx.ASGITransport(app=ap.app)


class Ruteo(httpx.AsyncBaseTransport):
    async def handle_async_request(self, req):
        if req.url.host == "aplicador":
            return await ASGI.handle_async_request(req)
        return await T.handle_async_request(req)


httpx.AsyncClient = lambda **kw: _orig(**{**kw, "transport": Ruteo()})
cw = TestClient(web.app)
CONF.write_text(TEXTO, encoding="utf-8")
html = cw.get("/", headers=AUT).text
caso("La opción «Ollama (tu equipo)» está habilitada", re.search(r'<option value="ollama"(?! disabled)[^>]*>Ollama \(tu equipo\)', html) is not None)
caso("Bloque de dirección + «Ver modelos» (oculto hasta elegir Ollama)", 'id="c-ollama" hidden' in html and 'id="c-ollama-ver"' in html)
caso("Explica OLLAMA_HOST=0.0.0.0 y avisa de AVX2/GPU", "OLLAMA_HOST=0.0.0.0" in html and "AVX2" in html)
_cmd = re.search(r'<pre class="cmd" id="c-ollama-cmd">(.*?)</pre>', html, re.S)
caso("Bloque de comandos listo para copiar: mkdir, latiddo.conf con OLLAMA_HOST y OLLAMA_CONTEXT_LENGTH, daemon-reload y restart",
     _cmd is not None and web.html.unescape(_cmd.group(1)).split("\n") == list(ol.COMANDOS_RED)
     and "ollama.service.d/latiddo.conf" in ol.COMANDOS_RED[1] and 'OLLAMA_HOST=0.0.0.0' in ol.COMANDOS_RED[1]
     and 'OLLAMA_CONTEXT_LENGTH=16384' in ol.COMANDOS_RED[1] and ol.COMANDOS_RED[2:] == ("sudo systemctl daemon-reload", "sudo systemctl restart ollama"))
caso("…con «sudo -v» antes, a solas, botón Copiar y el aviso de «sin contraseña» en la red de casa",
     '<pre class="cmd">sudo -v</pre>' in html and 'id="c-ollama-copiar" data-copiar="c-ollama-cmd">Copiar</button>' in html
     and "sin contraseña</b>\n            para cualquier equipo de la red de casa" in html and "No abras el puerto 11434 en el router" in html)
caso("…el aviso dice que dura MIENTRAS exista latiddo.conf", "⚠ Mientras exista <span class=\"mono\" style=\"overflow-wrap:anywhere\">/etc/systemd/system/ollama.service.d/latiddo.conf</span>, Ollama queda accesible <b>sin contraseña</b>" in html)
_desh = re.search(r'<pre class="cmd" id="c-ollama-deshacer">(.*?)</pre>', html, re.S)
caso("Mejora 21: comando para DESHACERLO, en una línea, con su botón Copiar",
     _desh is not None and web.html.unescape(_desh.group(1)) == ol.COMANDO_DESHACER
     == "sudo rm -f /etc/systemd/system/ollama.service.d/latiddo.conf && sudo systemctl daemon-reload && sudo systemctl restart ollama"
     and 'id="c-ollama-deshacer-copiar" data-copiar="c-ollama-deshacer">Copiar</button>' in html)
caso("…borra el MISMO archivo que crean los comandos y avisa de elegir antes otro cerebro",
     ol.COMANDOS_RED[1].endswith("| sudo tee " + ol.ARCHIVO_RED) and ol.ARCHIVO_RED in ol.COMANDO_DESHACER
     and "Para deshacerlo</b>" in html and "antes elige otro cerebro" in html)
caso("JS: cada botón Copiar copia su propio bloque (data-copiar)", "document.querySelectorAll('.cmd-ollama button[data-copiar]')" in html
     and "document.getElementById(cOlCopiar.dataset.copiar).textContent" in html)
caso("…y explica el contexto con la cifra única (unos 13.000 tokens)", "OLLAMA_CONTEXT_LENGTH=16384</span>: cada frase envía unos\n            13.000 tokens" in html)
caso("JS: con Ollama, «Probar modelo», ayuda propia y desplegable «Pulsa «Ver modelos»» (sin «Sugeridos» vacío)",
     "cProbar.textContent = o ? 'Probar modelo' : 'Probar clave y modelo';" in html
     and "'Carga el modelo y hace una llamada como la del robot. Gratis. No guarda ni reinicia.'" in html
     and "opt(cMod, '', 'Pulsa «Ver modelos»')" in html and "if (p.modelos.length) { const g1 = grupo('Sugeridos');" in html)
caso("JS: aviso fuerte de lentitud y confirmación antes de guardar", "confirmar_lento: true" in html and "if (d.lento && !d.ok)" in html)
ip = web.urlparse(web.url_ota(CFG)).hostname
dc = json.loads(re.search(r'<script type="application/json" id="datos-cerebro">(.*?)</script>', html, re.S).group(1))
caso("Dirección sugerida con la IP de este equipo", (dc.get("ollama_sugerida") == f"http://{ip}:11434") if ip else dc.get("ollama_sugerida") == "", dc.get("ollama_sugerida"))
r = cw.post("/api/cerebro/ollama/modelos", headers=JS, content=json.dumps({"url": "192.168.0.50"}))
caso("Web: Ver modelos => lista y dirección normalizada", r.status_code == 200 and r.json()["ok"] and r.json()["url"] == URL
     and [m["nombre"] for m in r.json()["modelos"]] == ["qwen3.5:2b"], r.text[:300])
r = cw.post("/api/cerebro/ollama/modelos", headers=JS, content=json.dumps({"url": "localhost:11434"}))
caso("Web: localhost => 400 con la explicación", r.status_code == 400 and "OLLAMA_HOST=0.0.0.0" in r.json()["error"])
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b"}))
caso("Web: Probar => OK con pasos y modelos de tu Ollama", r.status_code == 200 and r.json()["ok"] and r.json()["modelos_cuenta"] == ["qwen3.5:2b"], r.text[:300])
vo.UMBRAL_LENTO_S = -1  # equipo «lento» simulado
r = cw.post("/api/cerebro/probar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b"}))
caso("Web lento: Probar => OK, «lento» y el aviso", r.json()["ok"] and r.json()["lento"] and "no es usable para conversar" in r.json()["aviso_lento"], r.text[:300])
antes_lento = CONF.read_text(encoding="utf-8")
time.sleep(1.05)
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b"}))
caso("Web lento: Guardar SIN confirmar => no guarda (lento + aviso) y el config no cambia",
     not r.json()["ok"] and r.json()["lento"] and "no es usable para conversar" in r.json()["aviso_lento"]
     and "no se ha guardado nada" in r.json()["pasos"][-1]["detalle"] and CONF.read_text(encoding="utf-8") == antes_lento, r.text[:400])
n_pedidos = len(PEDIDOS)
time.sleep(1.05)
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b", "confirmar_lento": True}))
caso("Web lento: confirmado => guarda reutilizando la prueba (sin volver a llamar a Ollama)",
     r.status_code == 200 and r.json()["ok"] and "reutilizo" in r.json()["pasos"][0]["detalle"] and len(PEDIDOS) == n_pedidos
     and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["LLM"] == ol.BLOQUE, r.text[:400])
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "otro:1b", "confirmar_lento": True}))
caso("Web lento: la prueba guardada solo vale para el MISMO Ollama y modelo", not r.json().get("ok")
     and not any("reutilizo" in p["detalle"] for p in r.json().get("pasos", [])), r.text[:300])
vo.UMBRAL_LENTO_S = 30
CONF.write_text(antes_lento, encoding="utf-8")
time.sleep(1.05)
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b"}))
caso("Web: Guardar y aplicar => el robot usa Ollama", r.status_code == 200 and r.json()["ok"] and r.json()["cerebro"]["proveedor"] == "ollama"
     and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["LLM"] == ol.BLOQUE, r.text[:400])
caso("Web: respuestas sin claves", sin_clave(r.text))
html = cw.get("/", headers=AUT).text
caso("Resumen: Cerebro «Ollama (192.168.0.50)» · qwen3.5:2b", "Ollama (192.168.0.50)" in html and "qwen3.5:2b" in html)
caso("La opción Ollama sale como «— actual»", re.search(r'<option value="ollama" selected>Ollama \(tu equipo\) — actual', html) is not None)
EST["tools"] = "no"
time.sleep(1.05)
antes = CONF.read_text(encoding="utf-8")
r = cw.post("/api/cerebro/aplicar", headers=JS, content=json.dumps({"proveedor": "ollama", "url": URL, "modelo": "qwen3.5:2b"}))
caso("Web: si el paso 0 falla, no se escribe nada", not r.json()["ok"] and CONF.read_text(encoding="utf-8") == antes)
httpx.AsyncClient = _orig

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
