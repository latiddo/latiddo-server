"""Prueba del proveedor [oido-gemini] (data/asr_gemini.py) en un contenedor DESECHABLE con la imagen del robot.
Servidor HTTP falso de Google en el propio contenedor: no se llama a Google salvo el caso final (clave FALSA, si hay red).
El proveedor se carga como lo carga el robot (core.utils.asr.create_instance("gemini")), con el parche [oido] montado
como core/providers/asr/openai.py. La caída a Vosk usa el modelo real (montado :ro) y la frase grabada con Piper.
Uso (D = data del robot, M = models/vosk del robot, A = app/prueba_oido.wav del panel; O = /opt/xiaozhi-esp32-server):
  docker run --rm --network none -w $O -v $D/.config.yaml:$O/data/.config.yaml:ro -v $M:$O/models/vosk:ro -v $A:/frase.wav:ro \
    -v $D/asr_openai.py:$O/core/providers/asr/openai.py:ro -v $D/asr_gemini.py:$O/core/providers/asr/gemini.py:ro \
    -v <esta carpeta>:/t:ro --entrypoint python <imagen del robot> /t/prueba_gemini.py
"""
import asyncio, base64, json, sys, tempfile, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, "/opt/xiaozhi-esp32-server")
from loguru import logger as LOGURU
LOG = []
from core.utils import asr as FABRICA
from core.providers.asr import openai as P  # el parche [oido] montado
from core.providers.asr.base import ASRProviderBase
from core.providers.asr import vosk as VOSK_ROBOT
LOGURU.add(lambda m: LOG.append(str(m).rstrip("\n")), level="DEBUG", format="{level} {message}")

N, MAL = 0, []
CLAVE = "CLAVE_FALSA_DE_PRUEBA_OIDO_GEMINI"
def caso(n, c, d=""):
    global N; N += 1
    if not c: MAL.append(n)
    print(("  ok   " if c else "  FALLO ") + n + (f" — {d}" if d and not c else ""))

def cand(*partes, fin="STOP"):
    return {"candidates": [{"content": {"role": "model", "parts": list(partes)}, "finishReason": fin}],
            "usageMetadata": {"promptTokenCount": 91}, "modelVersion": "gemini-transcribe-1"}
def parte(t):  # como responde gemini-transcribe-1: cada parte trae text y audioTranscription.text
    return {"text": t, "audioTranscription": {"text": t, "languageCode": "es"}}
CLAVE_MALA = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT",
                        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID", "domain": "googleapis.com"}]}}
RESP = {"ok": (200, cand(parte("hola latido"))), "dos": (200, cand(parte("hola"), parte("latido"))),
        "solo_text": (200, cand({"text": "solo texto"})),
        "clave": (400, CLAVE_MALA), "clave_lista": (400, [CLAVE_MALA]),
        "429": (429, {"error": {"code": 429, "message": "Resource has been exhausted (e.g. check quota).", "status": "RESOURCE_EXHAUSTED"}}),
        "403": (403, {"error": {"code": 403, "message": "Permission denied", "status": "PERMISSION_DENIED"}}),
        "400": (400, {"error": {"code": 400, "message": "Invalid value at 'contents'", "status": "INVALID_ARGUMENT"}}),
        "404": (404, {"error": {"code": 404, "message": "models/x is not found", "status": "NOT_FOUND"}}),
        "500": (500, {"error": {"code": 500, "status": "INTERNAL"}}), "503": (503, {"error": {"code": 503, "status": "UNAVAILABLE"}}),
        "sin_cand": (200, {"usageMetadata": {}}), "cand_vacia": (200, {"candidates": []}),
        "texto_vacio": (200, cand(parte("  "))), "sin_partes": (200, {"candidates": [{"content": {"role": "model"}, "finishReason": "STOP"}]}),
        "bloq_prompt": (200, {"promptFeedback": {"blockReason": "SAFETY"}}),
        "bloq_fin": (200, {"candidates": [{"finishReason": "SAFETY"}]}),
        "ilegible": (200, "<html>no es json</html>"), "lista": (200, [1, 2]),
        "lento": (200, cand(parte("tarde"))), "lento5": (200, cand(parte("tarde"))), "lento9": (200, cand(parte("tarde")))}
RECIBIDO, MODO = {}, {"v": "ok"}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        largo = int(self.headers.get("Content-Length") or 0)
        crudo = self.rfile.read(largo)
        RECIBIDO.clear(); RECIBIDO.update({"ruta": self.path, "clave": self.headers.get("x-goog-api-key"),
                                           "auth": self.headers.get("Authorization"), "tipo": self.headers.get("Content-Type"), "crudo": crudo})
        try:
            RECIBIDO["json"] = json.loads(crudo)
        except Exception:
            RECIBIDO["json"] = None
        time.sleep({"lento": 2.5, "lento5": 5, "lento9": 9}.get(MODO["v"], 0))
        cod, cuerpo = RESP[MODO["v"]]
        b = (cuerpo if isinstance(cuerpo, str) else json.dumps(cuerpo)).encode()
        self.send_response(cod); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}/v1beta/models"

WAV = open("/frase.wav", "rb").read()
with wave.open("/frase.wav") as w:  # Piper: «Pon música para concentrarme y dime qué tiempo hará mañana en Sevilla.»
    PCM = w.readframes(w.getnframes())
art = ASRProviderBase.AudioArtifacts(pcm_frames=[PCM], pcm_bytes=PCM, file_path="/frase.wav", temp_path=None)

def prov(**extra):
    return FABRICA.create_instance("gemini", {"type": "gemini", "api_key": CLAVE, "base_url": BASE, "model_name": "gemini-transcribe-1",
                                              "language": "es", "output_dir": tempfile.mkdtemp(), **extra}, True)
async def stt(p, a=art): return await p.speech_to_text([], "s", a)
def cfg_audio(): return ((RECIBIDO.get("json") or {}).get("generationConfig") or {}).get("audioTranscriptionConfig") or {}

REF = asyncio.run(VOSK_ROBOT.ASRProvider({"model_path": P.CAIDA_MODELO_DEF, "output_dir": tempfile.mkdtemp()}, True)
                  .speech_to_text([], "s", art))[0]
print(f"(VoskASR de serie oye: «{REF}»)")
LLAMADAS = {"n": 0}
_vt = P._vosk_texto
def contar(*a):
    LLAMADAS["n"] += 1; return _vt(*a)
P._vosk_texto = contar

print("A. Petición a Gemini y respuesta buena")
n_log = len(LOG); p = prov()
G = sys.modules["core.providers.asr.gemini"]
caso("el robot lo carga por «type: gemini» y hereda del parche [oido]", isinstance(p, P.ASRProvider) and type(p).__module__ == "core.providers.asr.gemini")
caso("Vosk precargado con el MISMO modelo que el parche [oido] (una sola copia en memoria)",
     P._VOSK["modelo"] is not None and G._oido is P)
t, fp = asyncio.run(stt(p))
caso("URL: {base_url}/gemini-transcribe-1:generateContent", RECIBIDO.get("ruta") == "/v1beta/models/gemini-transcribe-1:generateContent", RECIBIDO.get("ruta"))
caso("clave en la cabecera x-goog-api-key (ni en la URL ni como Bearer)", RECIBIDO.get("clave") == CLAVE and RECIBIDO.get("auth") is None
     and CLAVE not in (RECIBIDO.get("ruta") or "") and "key=" not in (RECIBIDO.get("ruta") or ""))
caso("cuerpo JSON (Content-Type application/json)", (RECIBIDO.get("tipo") or "").startswith("application/json") and RECIBIDO.get("json") is not None)
d = (((RECIBIDO.get("json") or {}).get("contents") or [{}])[0].get("parts") or [{}])[0].get("inlineData") or {}
caso("audio EN LÍNEA: inlineData audio/wav con el WAV entero en base64 (sin subir antes)", d.get("mimeType") == "audio/wav"
     and base64.b64decode(d.get("data") or "") == WAV)
caso("modo VERBATIM, idioma es-ES (el bloque dice «es») y vocabulario [Latiddo]",
     cfg_audio() == {"mode": "VERBATIM", "languageCodes": ["es-ES"], "customVocabulary": ["Latiddo"]}, str(cfg_audio()))
caso("respuesta buena -> su texto, sin Vosk", (t, fp) == ("hola latido", "/frase.wav") and LLAMADAS["n"] == 0, f"{t!r} {LLAMADAS}")
caso("log «[oido-gemini] transcrito en X s»", any("[oido-gemini] transcrito en" in l for l in LOG[n_log:]))
MODO["v"] = "dos"; t, _ = asyncio.run(stt(p))
caso("varias partes -> se unen (cada una una vez, sin duplicar text/audioTranscription)", t == "hola latido", repr(t))
MODO["v"] = "solo_text"; t, _ = asyncio.run(stt(p))
caso("parte solo con «text» -> se usa", t == "solo texto", repr(t))
MODO["v"] = "ok"
asyncio.run(stt(prov(pista="")))
caso("pista: \"\" -> sin customVocabulary", "customVocabulary" not in cfg_audio(), str(cfg_audio()))
asyncio.run(stt(prov(pista="Latiddo Sevilla")))
caso("pista propia -> customVocabulary con ella", cfg_audio().get("customVocabulary") == ["Latiddo Sevilla"])
asyncio.run(stt(prov(language=None)))
caso("sin language en el bloque -> sin languageCodes (detección automática)", "languageCodes" not in cfg_audio(), str(cfg_audio()))
asyncio.run(stt(prov(language="es-419")))
caso("language ya en BCP-47 (es-419) -> se envía tal cual", cfg_audio().get("languageCodes") == ["es-419"])
n_log = len(LOG); m0 = P._VOSK["modelo"]; prov(); prov()
caso("cada conexión nueva reutiliza el MISMO modelo Vosk (no recarga)", P._VOSK["modelo"] is m0 and not any("Vosk precargado" in l for l in LOG[n_log:]))

print("B. Caída a Vosk: cada fallo de Gemini transcribe ESA frase con Vosk")
P.TIEMPO_RESPUESTA_S = 1
CASOS = [("clave", BASE, "clave rechazada (400 API_KEY_INVALID)"), ("clave_lista", BASE, "clave rechazada (400 API_KEY_INVALID)"),
         ("429", BASE, "límite de uso (429)"), ("403", BASE, "clave rechazada (403)"), ("400", BASE, "respuesta 400 del proveedor"),
         ("404", BASE, "respuesta 404 del proveedor"), ("500", BASE, "fallo del proveedor (500)"), ("503", BASE, "fallo del proveedor (503)"),
         ("sin_cand", BASE, "respuesta vacía del proveedor"), ("cand_vacia", BASE, "respuesta vacía del proveedor"),
         ("texto_vacio", BASE, "respuesta vacía del proveedor"), ("sin_partes", BASE, "respuesta vacía del proveedor"),
         ("bloq_prompt", BASE, "respuesta bloqueada (SAFETY)"), ("bloq_fin", BASE, "respuesta bloqueada (SAFETY)"),
         ("ilegible", BASE, "respuesta ilegible del proveedor"), ("lista", BASE, "respuesta ilegible del proveedor"),
         ("lento", BASE, "tiempo máximo (1 s)"), ("ok", "http://127.0.0.1:1/v1beta/models", "sin conexión"),
         ("ok", "http://no-existe.invalid/v1beta/models", "sin conexión")]
for modo, url, motivo in CASOS:
    MODO["v"] = modo; LLAMADAS["n"] = 0; n_log = len(LOG); t0 = time.time()
    t, fp = asyncio.run(stt(prov(base_url=url))); dt = time.time() - t0
    linea = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
    caso(f"{modo:11s} -> Vosk oye lo mismo que VoskASR · log «{motivo}» ({dt:.2f} s)",
         t == REF and fp == "/frase.wav" and LLAMADAS["n"] == 1 and len(linea) == 1 and linea[0].endswith("[oido] caida a Vosk: " + motivo),
         f"{t!r} {LLAMADAS} {linea}")
P.TIEMPO_RESPUESTA_S = 8
MODO["v"] = "ok"
p = prov(base_url="http://10.255.255.1:9/v1beta/models")  # IP no enrutable
P.TIEMPO_CONEXION_S = 2; t0 = time.time(); r = asyncio.run(stt(p)); dt = time.time() - t0; P.TIEMPO_CONEXION_S = 5
caso("red colgada -> corta por tiempo de conexión y cae a Vosk", r[0] == REF and dt < 6, f"{dt:.1f}s {r}")
art_mal = ASRProviderBase.AudioArtifacts(pcm_frames=[PCM], pcm_bytes=PCM, file_path="/no/existe.wav", temp_path=None)
LLAMADAS["n"] = 0; r = asyncio.run(stt(prov(), art_mal))
caso("WAV que no se puede leer -> Vosk con el PCM", r[0] == REF and LLAMADAS["n"] == 1, str(r))
caso("artifacts None -> vacío (como el parche [oido])", asyncio.run(prov().speech_to_text([], "s", None)) == ("", None))

print("C. Casilla apagada")
n_log = len(LOG); MODO["v"] = "clave"; LLAMADAS["n"] = 0
r = asyncio.run(stt(prov(caida_vosk=False)))
caso("caida_vosk: false y clave rechazada -> vacío, sin Vosk, log «apagada»", r == ("", None) and LLAMADAS["n"] == 0
     and any("caída a Vosk está apagada" in l and "clave rechazada (400 API_KEY_INVALID)" in l for l in LOG[n_log:]))
MODO["v"] = "ok"

print("D. Tiempo máximo y bucle libre")
caso("por defecto 8 s (como el parche [oido]); conexión 5 s", prov().tiempo_respuesta == 8 and P.TIEMPO_CONEXION_S == 5)
MODO["v"] = "lento9"; LLAMADAS["n"] = 0; n_log = len(LOG); t0 = time.time()
t, _ = asyncio.run(stt(prov())); dt = time.time() - t0
linea = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
caso(f"Gemini que tarda 9 s => corta a los 8 s y cae a Vosk ({dt:.2f} s)", t == REF and 8 <= dt < 10.5
     and linea and linea[0].endswith("tiempo máximo (8 s)"), f"{t!r} {dt:.2f} {linea}")
MODO["v"] = "lento5"; LLAMADAS["n"] = 0; t0 = time.time()
t, _ = asyncio.run(stt(prov(tiempo_maximo_s=3))); dt = time.time() - t0
caso(f"tiempo_maximo_s: 3 => la de 5 s corta a los 3 s y cae a Vosk ({dt:.2f} s)", t == REF and 3 <= dt < 5, f"{t!r} {dt:.2f}")
LLAMADAS["n"] = 0; t, _ = asyncio.run(stt(prov()))
caso("la de 5 s con el máximo por defecto (8 s) -> su texto, sin Vosk", t == "tarde" and LLAMADAS["n"] == 0)
MODO["v"] = "lento"
async def latidos():
    n = 0
    async def tic():
        nonlocal n
        while True:
            await asyncio.sleep(0.1); n += 1
    tk = asyncio.create_task(tic()); await asyncio.sleep(0); await stt(prov()); tk.cancel(); return n
caso("durante una transcripción de 2,5 s el servidor sigue atendiendo (≥18 latidos de 0,1 s)", asyncio.run(latidos()) >= 18)
MODO["v"] = "ok"

print("E. Gemini real con clave FALSA (si hay red)")
p = prov(base_url="https://generativelanguage.googleapis.com/v1beta/models")
n_log = len(LOG); t0 = time.time(); r = asyncio.run(stt(p)); dt = time.time() - t0
motivo = [l for l in LOG[n_log:] if "[oido] caida a Vosk:" in l]
caso("clave falsa (o sin red) -> cae a Vosk y sigue funcionando", r[0] == REF and len(motivo) == 1, f"{r} {motivo}")
print(f"   ({dt:.2f} s · {motivo[0].split('Vosk: ')[1] if motivo else '—'})")
caso("ninguna línea del log contiene la clave", not any(CLAVE in l for l in LOG))
caso("ninguna línea [oido] dice error/exception (la verificación del panel no la confunde)",
     not any(w in l.lower() for l in LOG if "[oido" in l for w in ("error", "traceback", "exception")))
print(f"\n{N - len(MAL)}/{N} casos" + (" · FALLOS: " + ", ".join(MAL) if MAL else ""))
sys.exit(1 if MAL else 0)
