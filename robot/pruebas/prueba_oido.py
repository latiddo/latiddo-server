"""Prueba del parche [oido] (data/asr_openai.py) en un contenedor DESECHABLE con la imagen del robot.
Servidor HTTP falso en el propio contenedor: no se llama a ningún proveedor salvo el caso final (Groq real,
clave FALSA, si hay red). La caída a Vosk usa el modelo real (montado :ro) y una frase grabada con Piper.
Uso: bash robot/pruebas/correr.sh   (monta el parche en /parche.py y el original de la imagen en /orig.py)
"""
import asyncio, cgi, json, sys, tempfile, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader

sys.path.insert(0, "/opt/xiaozhi-esp32-server")
from loguru import logger as LOGURU
LOG = []
P = SourceFileLoader("parche_oido", "/parche.py").load_module()  # setup_logging del robot rehace los sinks: el nuestro, después
LOGURU.add(lambda m: LOG.append(str(m).rstrip("\n")), level="DEBUG", format="{level} {message}")
O = SourceFileLoader("orig_oido", "/orig.py").load_module()
from core.providers.asr.base import ASRProviderBase
from core.providers.asr import vosk as VOSK_ROBOT

N, MAL = 0, []
CLAVE = "CLAVE_FALSA_DE_PRUEBA_OIDO_ROBOT"
def caso(n, c, d=""):
    global N; N += 1
    if not c: MAL.append(n)
    print(("  ok   " if c else "  FALLO ") + n + (f" — {d}" if d and not c else ""))

RECIBIDO = {}
MODO = {"v": "ok"}
RESP = {"ok": (200, {"text": "hola latido"}), "vacio": (200, {"text": ""}), "429": (429, {"error": {"message": "Rate limit reached ... per day (RPD)"}}),
        "401": (401, {"error": {"message": "Invalid API Key"}}), "403": (403, {"error": "forbidden"}), "400": (400, {"error": "bad"}),
        "500": (500, {"error": "boom"}), "503": (503, {"error": "over capacity"}), "lento": (200, {"text": "tarde"}),
        "lento5": (200, {"text": "tarde"}), "lento9": (200, {"text": "tarde"}),
        "ilegible": (200, "<html>no es json</html>"), "sin_text": (200, {"texto": 1})}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        fs = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": self.headers["Content-Type"]})
        RECIBIDO.clear(); RECIBIDO.update({k: (fs[k].value if not fs[k].filename else ("FILE", fs[k].filename, len(fs[k].value))) for k in fs.keys()})
        RECIBIDO["auth"] = self.headers.get("Authorization")
        time.sleep({"lento": 2.5, "lento5": 5, "lento9": 9}.get(MODO["v"], 0))
        cod, cuerpo = RESP[MODO["v"]]
        b = (cuerpo if isinstance(cuerpo, str) else json.dumps(cuerpo)).encode(); self.send_response(cod); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/openai/v1/audio/transcriptions"

with wave.open("/frase.wav") as w:  # Piper: «Pon música para concentrarme y dime qué tiempo hará mañana en Sevilla.»
    PCM = w.readframes(w.getnframes())
art = ASRProviderBase.AudioArtifacts(pcm_frames=[PCM], pcm_bytes=PCM, file_path="/frase.wav", temp_path=None)

def prov(mod, **extra):
    return mod.ASRProvider({"api_key": CLAVE, "base_url": URL, "model_name": "whisper-large-v3-turbo",
                            "output_dir": tempfile.mkdtemp(), **extra}, True)

async def stt(p, a=art): return await p.speech_to_text([], "s", a)

# referencia: lo que oye el VoskASR del robot (proveedor de serie) con esa misma frase
REF = asyncio.run(VOSK_ROBOT.ASRProvider({"model_path": P.CAIDA_MODELO_DEF, "output_dir": tempfile.mkdtemp()}, True)
                  .speech_to_text([], "s", art))[0]
print(f"(VoskASR de serie oye: «{REF}»)")

print("A. Idioma y nube que funciona")
LLAMADAS = {"n": 0}
_vt = P._vosk_texto
def contar(*a):
    LLAMADAS["n"] += 1; return _vt(*a)
P._vosk_texto = contar
MODO["v"] = "ok"
n_log = len(LOG); p = prov(P, language="es")
caso("Vosk precargado al crear el proveedor (caida_vosk sin línea = encendida)", P._VOSK["modelo"] is not None
     and any("Vosk precargado" in l for l in LOG[n_log:]))
t, _ = asyncio.run(stt(p))
caso("con language: es -> envía language=es", RECIBIDO.get("language") == "es" and "languages[]" not in RECIBIDO, str(RECIBIDO))
caso("modelo y fichero wav llegan igual que antes", RECIBIDO.get("model") == "whisper-large-v3-turbo" and RECIBIDO.get("file", ("",))[0] == "FILE")
caso("cabecera Bearer", RECIBIDO.get("auth") == "Bearer " + CLAVE)
caso("pista por defecto: envía prompt=Latiddo (nombre del robot)", RECIBIDO.get("prompt") == "Latiddo", str(RECIBIDO))
asyncio.run(stt(prov(P, language="es", pista="")))
caso("pista: \"\" en el bloque -> sin prompt", "prompt" not in RECIBIDO, str(RECIBIDO))
asyncio.run(stt(prov(P, language="es", pista="  Latiddo,   Sevilla ")))
caso("pista propia -> se envía tal cual (espacios normalizados)", RECIBIDO.get("prompt") == "Latiddo, Sevilla", str(RECIBIDO))
caso("pista larga -> se corta a 200 caracteres", len(prov(P, pista="x" * 500).pista) == 200)
asyncio.run(stt(prov(O, language="es")))
caso("(el original no enviaba prompt)", "prompt" not in RECIBIDO)
asyncio.run(stt(p))
caso("nube OK -> devuelve su texto y NO toca Vosk", t == "hola latido" and LLAMADAS["n"] == 0, f"{t} {LLAMADAS}")
MODO["v"] = "vacio"; t, _ = asyncio.run(stt(p))
caso("nube OK con texto vacío (silencio) -> vacío, sin caída", t == "" and LLAMADAS["n"] == 0)
MODO["v"] = "sin_text"; t, _ = asyncio.run(stt(p))
caso("200 sin campo «text» -> vacío como el original, sin caída", t == "" and LLAMADAS["n"] == 0)
MODO["v"] = "ok"
asyncio.run(stt(prov(P, language="es", model_name="gpt-transcribe")))
caso("gpt-transcribe -> languages[]=es (y no language) y también la pista", RECIBIDO.get("languages[]") == "es" and "language" not in RECIBIDO
     and RECIBIDO.get("prompt") == "Latiddo", str(RECIBIDO))
asyncio.run(stt(prov(P)))
caso("sin language en el bloque -> no envía idioma (como el original)", "language" not in RECIBIDO and "languages[]" not in RECIBIDO)
asyncio.run(stt(prov(O, language="es")))
caso("(el original ignoraba language)", "language" not in RECIBIDO)
n_log = len(LOG); m0 = P._VOSK["modelo"]; prov(P, language="es"); prov(P, language="es")
caso("cada conexión nueva reutiliza el MISMO modelo (no recarga)", P._VOSK["modelo"] is m0 and not any("Vosk precargado" in l for l in LOG[n_log:]))

print("B. Caída a Vosk: cada fallo de la nube transcribe ESA frase con Vosk")
P.TIEMPO_RESPUESTA_S = 1
CASOS = [("429", URL, "límite de uso (429)"), ("401", URL, "clave rechazada (401)"), ("403", URL, "clave rechazada (403)"),
         ("500", URL, "fallo del proveedor (500)"), ("503", URL, "fallo del proveedor (503)"), ("400", URL, "respuesta 400 del proveedor"),
         ("ilegible", URL, "respuesta ilegible del proveedor"),
         ("lento", URL, "tiempo máximo (1 s)"), ("ok", "http://127.0.0.1:1/x", "sin conexión"),
         ("ok", "http://no-existe.invalid/openai/v1/audio/transcriptions", "sin conexión")]
for modo, url, motivo in CASOS:
    MODO["v"] = modo; LLAMADAS["n"] = 0; n_log = len(LOG); t0 = time.time()
    t, fp = asyncio.run(stt(prov(P, language="es", base_url=url))); dt = time.time() - t0
    linea = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
    caso(f"{modo:8s} {url.split('/')[2][:22]:22s} -> Vosk oye lo mismo que VoskASR · log «{motivo}» ({dt:.2f} s)",
         t == REF and fp == "/frase.wav" and LLAMADAS["n"] == 1 and len(linea) == 1 and linea[0].endswith("[oido] caida a Vosk: " + motivo),
         f"{t!r} {LLAMADAS} {linea}")
P.TIEMPO_RESPUESTA_S = 8
MODO["v"] = "ok"
p = prov(P, language="es", base_url="http://127.0.0.1:1/x"); t0 = time.time(); asyncio.run(stt(p)); dt = time.time() - t0
caso(f"la caída no tarda: sin conexión -> texto de Vosk en {dt:.2f} s (< 2 s)", dt < 2)
p = prov(P, language="es", base_url="http://10.255.255.1:9/x")  # IP no enrutable
P.TIEMPO_CONEXION_S = 2; t0 = time.time(); r = asyncio.run(stt(p)); dt = time.time() - t0; P.TIEMPO_CONEXION_S = 5
caso("red colgada -> corta por tiempo máximo y cae a Vosk (no espera para siempre)", r[0] == REF and dt < 6, f"{dt:.1f}s {r}")
caso("ninguna línea del log contiene la clave", not any(CLAVE in l for l in LOG))
caso("ninguna línea [oido] dice error/exception (la verificación del panel no la confunde)",
     not any(w in l.lower() for l in LOG if "[oido]" in l for w in ("error", "traceback", "exception")))

print("C. Casilla apagada y modelo ausente (módulos nuevos: estado limpio)")
P2 = SourceFileLoader("parche_oido2", "/parche.py").load_module()
n_log = len(LOG); p = P2.ASRProvider({"api_key": CLAVE, "base_url": URL, "model_name": "whisper-large-v3-turbo", "language": "es",
                                     "output_dir": tempfile.mkdtemp(), "caida_vosk": False}, True)
caso("caida_vosk: false -> no carga Vosk (sin RAM extra)", P2._VOSK["modelo"] is None)
MODO["v"] = "500"; r = asyncio.run(stt(p))
caso("…y si la nube falla -> texto vacío como antes, log «apagada»", r == ("", None)
     and any("caída a Vosk está apagada" in l and "fallo del proveedor (500)" in l for l in LOG[n_log:]))
for v, esp in ((None, True), (True, True), ("true", True), (False, False), ("false", False), ("no", False), ("0", False)):
    caso(f"caida_vosk = {v!r} -> {'encendida' if esp else 'apagada'}", P2._si(v) is esp)
P3 = SourceFileLoader("parche_oido3", "/parche.py").load_module()
n_log = len(LOG); p = P3.ASRProvider({"api_key": CLAVE, "base_url": URL, "model_name": "whisper-large-v3-turbo", "language": "es",
                                     "output_dir": tempfile.mkdtemp(), "caida_vosk_modelo": "/no/existe"}, True)
caso("modelo Vosk ausente -> aviso en el log y el proveedor arranca igual", P3._VOSK["modelo"] is None
     and any("caída a Vosk no disponible" in l for l in LOG[n_log:]))
MODO["v"] = "ok"; r = asyncio.run(stt(p))
caso("…la nube sigue funcionando", r[0] == "hola latido")
MODO["v"] = "429"; r = asyncio.run(stt(p))
caso("…y si falla, texto vacío (sin excepción)", r == ("", None))
r = asyncio.run(stt(prov(P, language="es"), ASRProviderBase.AudioArtifacts(pcm_frames=[], pcm_bytes=b"", file_path="/frase.wav", temp_path=None)))
caso("fallo de nube sin audio PCM -> vacío, sin excepción", r == ("", None))
MODO["v"] = "ok"
caso("artifacts None -> vacío (como el original)", asyncio.run(prov(P).speech_to_text([], "s", None)) == ("", None))

print("D. No bloquea el bucle")
MODO["v"] = "lento"
async def latidos(mod, **kw):
    n = 0
    async def tic():
        nonlocal n
        while True:
            await asyncio.sleep(0.1); n += 1
    t = asyncio.create_task(tic()); await asyncio.sleep(0); await stt(prov(mod, **kw)); t.cancel(); return n
caso("durante una transcripción de 2,5 s el servidor sigue atendiendo (≥18 latidos de 0,1 s)", asyncio.run(latidos(P, language="es")) >= 18)
caso("(el original bloqueaba: ≤2 latidos)", asyncio.run(latidos(O)) <= 2)
MODO["v"] = "500"
async def latidos_vosk():
    n = 0
    async def tic():
        nonlocal n
        while True:
            await asyncio.sleep(0.01); n += 1
    t = asyncio.create_task(tic()); await asyncio.sleep(0); await stt(prov(P, language="es")); t.cancel(); return n
caso("la transcripción con Vosk también va en un hilo (el bucle sigue latiendo)", asyncio.run(latidos_vosk()) >= 3)

print("E. Tiempo máximo de respuesta: 8 s por defecto, «tiempo_maximo_s» en el bloque")
caso("Por defecto 8 s (antes 20); conexión 5 s", P.TIEMPO_RESPUESTA_S == 8 and P.TIEMPO_CONEXION_S == 5 and prov(P).tiempo_respuesta == 8)
MODO["v"] = "lento9"; LLAMADAS["n"] = 0; n_log = len(LOG); t0 = time.time()
t, _ = asyncio.run(stt(prov(P, language="es"))); dt = time.time() - t0
linea = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
caso(f"Nube que tarda 9 s => corta a los 8 s y cae a Vosk ({dt:.2f} s en total)", t == REF and LLAMADAS["n"] == 1 and 8 <= dt < 10.5
     and linea and linea[0].endswith("[oido] caida a Vosk: tiempo máximo (8 s)"), f"{t!r} {dt:.2f} {linea}")
MODO["v"] = "lento5"; LLAMADAS["n"] = 0; t0 = time.time()
t, _ = asyncio.run(stt(prov(P, language="es"))); dt = time.time() - t0
caso(f"Nube que tarda 5 s => espera y usa su texto, sin Vosk ({dt:.2f} s)", t == "tarde" and LLAMADAS["n"] == 0 and dt < 7, f"{t!r} {dt:.2f}")
LLAMADAS["n"] = 0; n_log = len(LOG); t0 = time.time()
t, _ = asyncio.run(stt(prov(P, language="es", tiempo_maximo_s=3))); dt = time.time() - t0
linea = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
caso(f"tiempo_maximo_s: 3 en el bloque => corta a los 3 s y cae a Vosk ({dt:.2f} s)", t == REF and 3 <= dt < 5
     and linea and linea[0].endswith("tiempo máximo (3 s)"), f"{t!r} {dt:.2f} {linea}")
LLAMADAS["n"] = 0; t0 = time.time()
t, _ = asyncio.run(stt(prov(P, language="es", tiempo_maximo_s=12))); dt = time.time() - t0
caso(f"tiempo_maximo_s: 12 => la de 5 s pasa sin Vosk ({dt:.2f} s)", t == "tarde" and LLAMADAS["n"] == 0)
n_log = len(LOG)
for v, esp in ((None, 8), (8, 8), ("8", 8), ("4s", 4), (2.5, 2.5), (0, 2), (-3, 2), (100, 30), ("abc", 8), (True, 8), ("nan", 8)):
    caso(f"tiempo_maximo_s = {v!r} -> {esp:g} s", prov(P, tiempo_maximo_s=v).tiempo_respuesta == esp, str(prov(P, tiempo_maximo_s=v).tiempo_respuesta))
caso("…un valor no válido deja aviso en el log", any("tiempo_maximo_s no válido" in l for l in LOG[n_log:]))
caso("…el log de 2,5 s dice «2.5 s»", P._s(2.5) == "2.5" and P._s(8.0) == "8")
MODO["v"] = "ok"

print("F. Groq real con clave FALSA (si hay red)")
MODO["v"] = "ok"
p = prov(P, language="es", base_url="https://api.groq.com/openai/v1/audio/transcriptions")
n_log = len(LOG); t0 = time.time(); r = asyncio.run(stt(p)); dt = time.time() - t0
motivo = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
caso("clave falsa (o sin red) -> cae a Vosk y sigue funcionando", r[0] == REF and len(motivo) == 1, f"{r} {motivo}")
print(f"   ({dt:.2f} s · {motivo[0].split('Vosk: ')[1] if motivo else '—'})")
print(f"\n{N - len(MAL)}/{N} casos" + (" · FALLOS: " + ", ".join(MAL) if MAL else ""))
sys.exit(1 if MAL else 0)
