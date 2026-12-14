"""Pruebas del Oído (ASR) (11/12/2026). Contenedor DESECHABLE con la imagen nueva:
  - el .config.yaml real se monta en SOLO LECTURA y se trabaja sobre copias
  - Groq/OpenAI SIMULADOS (httpx.MockTransport) y Docker SIMULADO: no se llama a internet ni se reinicia nada
Las claves reales se leen solo para comprobar que NUNCA aparecen en ninguna salida.
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

import httpx
import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TEXTO = REAL.read_text(encoding="utf-8")
CFG = yaml.safe_load(TEXTO)
FALSA = "CLAVE_FALSA_DE_PRUEBA_OIDO_GROQ"       # clave «tecleada» para el oído
FALSA_LLM = "CLAVE_FALSA_DE_PRUEBA_CEREBRO_GROQ"    # clave del Cerebro Groq (para «la misma»)
FALSA_OAI = "CLAVE_FALSA_DE_PRUEBA_OIDO_OPENAI"
FALSA_GEM = "CLAVE_FALSA_DE_PRUEBA_OIDO_GEMINI"     # clave «tecleada» para el oído Gemini
FALSA_GLLM = "CLAVE_FALSA_DE_PRUEBA_CEREBRO_GEMINI"  # clave del Cerebro Gemini (para «la misma»)

TMP = Path(tempfile.mkdtemp())
CONF = TMP / ".config.yaml"
shutil.copy2(REAL, CONF)
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(CONF),
                   "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_USUARIO": "u",
                   "LATIDDO_APLICADOR_URL": "http://latiddo-aplicador:8091"})
sal = "00" * 16
os.environ["LATIDDO_CLAVE_HASH"] = f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()

from app import cerebro as cb  # noqa: E402
from app import historial as hi  # noqa: E402
from app import oido as od  # noqa: E402
from app import validacion_asr as va  # noqa: E402
from app.edicion import ErrorEdicion  # noqa: E402

REALES = [v for v in hi.secretos(CFG).values() if cb.es_clave_real(v)]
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
    return not any(c in texto for c in REALES + [FALSA, FALSA_LLM, FALSA_OAI, FALSA_GEM, FALSA_GLLM])


def diff(a, b):
    import difflib
    return [l for l in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


def error_de(f, *a):
    try:
        f(*a)
        return None
    except ErrorEdicion as exc:
        return str(exc)


def modo(p):
    return stat.S_IMODE(p.stat().st_mode)


# base fija: robot en Vosk; el Cerebro Groq con clave (para «usar la misma clave»), el oído sin clave
def oido_de_serie(t):
    """El config real cambia cuando se guarda desde el panel (p. ej. Groq con su clave). Las pruebas parten del oído DE SERIE:
    Local, sin «language», «caida_vosk» ni «tiempo_maximo_s» en los bloques de nube y sin clave real en ellos (marcador de serie).
    GeminiASR no es de serie: si el config ya lo tiene (guardado desde el panel), se quita entero."""
    t = od.preparar(t, "local") if od.leer_oido(yaml.safe_load(t))["modo"] != "local" else t
    lineas, bloque, out, seccion = t.split("\n"), None, [], None
    for ln in lineas:
        s0 = re.match(r"^(\w+):", ln)
        if s0:
            seccion, bloque = s0.group(1), None
        m = re.match(r"^  (\w+):\s*(#.*)?$", ln)
        if m:
            bloque = m.group(1)
        if seccion == "ASR" and bloque == "GeminiASR" and (m or ln.startswith("    ") or not ln.strip()):
            continue
        if bloque in ("GroqASR", "OpenaiASR"):
            if re.match(r"^    (language|caida_vosk|tiempo_maximo_s):", ln):  # líneas que escribe el panel (o a mano)
                continue
            if re.match(r"^    api_key:", ln):
                ln = "    api_key: " + {"GroqASR": "你的Groq API密钥", "OpenaiASR": "你的OpenAI API密钥"}[bloque]
        out.append(ln)
    return "\n".join(out)


SERIE = oido_de_serie(TEXTO)
BASE = cb.preparar(SERIE, "groq", "llama-3.3-70b-versatile", FALSA_LLM)
BASE = od.preparar(BASE, "local") if od.leer_oido(yaml.safe_load(BASE))["modo"] != "local" else BASE
CB = yaml.safe_load(BASE)

# =========================================================================== A. catálogo y lectura
print("A. Catálogo y lectura")
caso("Tres proveedores de nube, Groq primero (y Gemini desde el 14/12/2026)", list(od.PROVEEDORES) == ["groq", "openai", "gemini"])
caso("URLs oficiales de transcripción", od.PROVEEDORES["groq"]["url"] == "https://api.groq.com/openai/v1/audio/transcriptions"
     and od.PROVEEDORES["openai"]["url"] == "https://api.openai.com/v1/audio/transcriptions")
caso("Groq: turbo por defecto y large-v3; Plan gratis", od.PROVEEDORES["groq"]["modelo_defecto"] == "whisper-large-v3-turbo"
     and [m for m, _ in od.PROVEEDORES["groq"]["modelos"]] == ["whisper-large-v3-turbo", "whisper-large-v3"] and od.PROVEEDORES["groq"]["plan_gratis"])
caso("OpenAI: solo gpt-transcribe (los que se retiran en 2027 no se ofrecen); de pago",
     [m for m, _ in od.PROVEEDORES["openai"]["modelos"]] == ["gpt-transcribe"] and not od.PROVEEDORES["openai"]["plan_gratis"])
caso("Idioma fijo «es»", od.IDIOMA == "es")
caso("Bloques del catálogo: los de serie están en el config; el que no (Gemini) trae su plantilla",
     all(od.PROVEEDORES[p]["bloque"] in CFG["ASR"] for p in ("groq", "openai")) and "VoskASR" in CFG["ASR"]
     and bool(od.PROVEEDORES["gemini"].get("plantilla")) and not any(od.PROVEEDORES[p].get("plantilla") for p in ("groq", "openai")))
e = od.leer_oido(CB)
caso("Config real: Local (Vosk) con el modelo español pequeño", e["modo"] == "local" and e["vosk"] == {"ok": True, "modelo": "vosk-model-small-es-0.42"}, e)
caso("Lectura: Groq tiene la clave del Cerebro disponible (sin valor)", e["proveedores"]["groq"]["clave_cerebro"]["configurada"]
     and e["proveedores"]["groq"]["clave_cerebro"]["ultimos4"] == FALSA_LLM[-4:])
caso("Lectura: sin claves en lo que va al navegador", sin_clave(json.dumps(e)))

# =========================================================================== B. edición de texto
print("B. Edición del config (texto)")
n1 = od.preparar(BASE, "nube", "groq", "whisper-large-v3-turbo", FALSA)
d1 = diff(BASE, n1)
c1 = yaml.safe_load(n1)
caso("Nube Groq con clave tecleada: selected_module.ASR, api_key y language", c1["selected_module"]["ASR"] == "GroqASR"
     and c1["ASR"]["GroqASR"]["api_key"] == FALSA and c1["ASR"]["GroqASR"]["language"] == "es")
caso("…solo cambian esas líneas (model_name ya era turbo; + language y caida_vosk)", len(d1) == 6 and sum(1 for l in d1 if l.startswith("+")) == 4
     and any("language: es" in l for l in d1 if l.startswith("+")) and any(l.startswith("+    caida_vosk: true") for l in d1), d1)
caso("…comentarios conservados", sum(1 for l in BASE.split("\n") if l.lstrip().startswith("#")) ==
     sum(1 for l in n1.split("\n") if l.lstrip().startswith("#")))
caso("…lo demás del YAML idéntico", {k: v for k, v in c1.items() if k not in ("selected_module", "ASR")} ==
     {k: v for k, v in CB.items() if k not in ("selected_module", "ASR")})
caso("Idempotente: repetir no cambia nada", od.preparar(n1, "nube", "groq", "whisper-large-v3-turbo", FALSA) == n1)
n2 = od.preparar(n1, "nube", "groq", "whisper-large-v3")
caso("Cambiar solo el modelo manteniendo la clave guardada", diff(n1, n2) == [
    "-    model_name: whisper-large-v3-turbo", "+    model_name: whisper-large-v3"], diff(n1, n2))
n3 = od.preparar(BASE, "nube", "groq", "whisper-large-v3-turbo", None, True)
caso("«La misma clave que el Cerebro»: copia la del bloque GroqLLM", yaml.safe_load(n3)["ASR"]["GroqASR"]["api_key"] == FALSA_LLM)
caso("…y leer_oido lo reconoce (misma_que_cerebro)", od.leer_oido(yaml.safe_load(n3))["proveedores"]["groq"]["misma_que_cerebro"])
n4 = od.preparar(n1, "local")
caso("Volver a Local: solo cambia selected_module.ASR", diff(n1, n4) == ["-  ASR: GroqASR", "+  ASR: VoskASR"] or
     (len(diff(n1, n4)) == 2 and "VoskASR" in diff(n1, n4)[1]), diff(n1, n4))
caso("Local con Local: sin cambios", od.preparar(BASE, "local") == BASE)
ma = BASE.replace("model_name: whisper-large-v3-turbo", "model_name: whisper-large-v3-turbo\n    language: en", 1)
caso("language existente (en) se sustituye por es", yaml.safe_load(od.preparar(ma, "nube", "groq", "whisper-large-v3-turbo", FALSA))["ASR"]["GroqASR"]["language"] == "es")
n5 = od.preparar(BASE, "nube", "openai", "gpt-transcribe", FALSA_OAI)
caso("OpenAI con gpt-transcribe: modelo, clave e idioma", yaml.safe_load(n5)["ASR"]["OpenaiASR"] == {**CB["ASR"]["OpenaiASR"],
     "model_name": "gpt-transcribe", "api_key": FALSA_OAI, "language": "es", "caida_vosk": True})
# errores (sin la clave en el mensaje)
errs = {
    "sin clave guardada ni tecleada": error_de(od.preparar, BASE, "nube", "groq", "whisper-large-v3-turbo"),
    "clave y «la misma» a la vez": error_de(od.preparar, BASE, "nube", "groq", "whisper-large-v3-turbo", FALSA, True),
    "modelo fuera de la lista": error_de(od.preparar, BASE, "nube", "groq", "whisper-1", FALSA),
    "proveedor desconocido": error_de(od.preparar, BASE, "nube", "deepgram", "nova-3", FALSA),
    "modo raro": error_de(od.preparar, BASE, "auto"),
    "clave con espacios": error_de(od.preparar, BASE, "nube", "groq", "whisper-large-v3-turbo", "gsk mala con espacios"),
    "misma_clave no booleano": error_de(od.preparar, BASE, "nube", "groq", "whisper-large-v3-turbo", None, "si"),
    "OpenAI «la misma» sin Cerebro OpenAI": error_de(od.preparar, BASE, "nube", "openai", "gpt-transcribe", None, True),
    "bloque con URL cambiada a mano": error_de(od.preparar, BASE.replace("https://api.groq.com/openai/v1/audio/transcriptions",
                                                                         "https://evil.example/v1/audio/transcriptions"), "nube", "groq", "whisper-large-v3-turbo", FALSA),
    "falta el bloque GroqASR": error_de(od.preparar, BASE.replace("  GroqASR:", "  GroqASRx:"), "nube", "groq", "whisper-large-v3-turbo", FALSA),
}
for k, v in errs.items():
    caso(f"Rechaza: {k}", v is not None, v)
caso("…ningún error lleva clave", sin_clave(json.dumps(errs, ensure_ascii=False)))
caso("…mensaje útil para «la misma» sin Cerebro", "Cerebro no tiene guardada una clave de OpenAI" in (errs["OpenAI «la misma» sin Cerebro OpenAI"] or ""))
roto = BASE.replace("  VoskASR:", "  VoskASRx:")
caso("Local sin bloque VoskASR: rechazado", error_de(od.preparar, roto.replace("ASR: VoskASR", "ASR: GroqASR", 1), "local") is not None)

# =========================================================================== C. Paso 0 (transcripción simulada)
print("C. Paso 0: transcripción (proveedor SIMULADO)")
caso("Audio de prueba: WAV 16 kHz mono 16 bit, ~3,6 s", va.AUDIO.read_bytes()[:4] == b"RIFF" and abs(len(va.AUDIO.read_bytes()) / 32000 - 3.6) < 0.1)
caso("Normalización: sin tildes ni signos", va.palabras("¿Qué tiempo hará, Sevilla?") == ["que", "tiempo", "hara", "sevilla"])
caso("Parecido: idéntico = 100 %", va.parecido(va.TEXTO_ESPERADO, va.TEXTO_ESPERADO)[0] == 1.0)
a, f = va.parecido(va.TEXTO_ESPERADO, "pues música para concentrarme y dime qué tiempo hará mañana en sevilla")
caso("Parecido: lo que oyó Vosk = 11/12 y falla en «pon»", round(a, 3) == round(11 / 12, 3) and f == ["pon"], (a, f))

PET = []


def falso(status=200, cuerpo=None, cab=None, error=None):
    def h(req):
        PET.append(req)
        if error:
            raise error
        return httpx.Response(status, json=cuerpo if cuerpo is not None else {"text": va.TEXTO_ESPERADO}, headers=cab or {})
    return httpx.MockTransport(h)


def partes(req):
    """campos del multipart: {nombre: valor} (el fichero como ('FILE', filename, bytes))."""
    ct = req.headers["content-type"]
    lim = ct.split("boundary=")[1].encode()
    out = {}
    for trozo in req.content.split(b"--" + lim)[1:-1]:
        cab, _, cuerpo = trozo.partition(b"\r\n\r\n")
        nombre = re.search(rb'name="([^"]+)"', cab).group(1).decode()
        fn = re.search(rb'filename="([^"]+)"', cab)
        cuerpo = cuerpo[:-2]
        out[nombre] = ("FILE", fn.group(1).decode(), cuerpo) if fn else cuerpo.decode()
    return out


r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(cab={"x-ratelimit-limit-requests": "2000", "x-ratelimit-remaining-requests": "1999"})))
p = partes(PET[-1])
caso("Transcripción perfecta => OK con 100 %", r["ok"] and r["acierto"] == 1.0 and "100 %" in r["pasos"][1]["detalle"], r)
caso("Petición: URL oficial, POST, Bearer", str(PET[-1].url) == od.PROVEEDORES["groq"]["url"] and PET[-1].method == "POST"
     and PET[-1].headers["authorization"] == f"Bearer {FALSA}")
caso("Petición: model + language=es + el WAV tal cual", p.get("model") == "whisper-large-v3-turbo" and p.get("language") == "es"
     and p["file"][0] == "FILE" and p["file"][1].endswith(".wav") and p["file"][2] == va.AUDIO.read_bytes(), {k: (v if k != "file" else v[:2]) for k, v in p.items()})
caso("Petición: pista prompt=Latiddo (nombre del robot, como el parche)", p.get("prompt") == "Latiddo", list(p))
caso("Mide la latencia (número, en el paso 0a)", isinstance(r["latencia"], float) and re.search(r"audio de 3,6 s en español → respuesta en \d+,\d\d s \(subida incluida\)", r["pasos"][0]["detalle"]))
caso("Lee el cupo diario de Groq (0c)", r["pasos"][2]["paso"] == "0c. Límites de la cuenta" and "admite 2.000 frases al día" in r["pasos"][2]["detalle"] and "quedan 1.999 hoy" in r["pasos"][2]["detalle"], r["pasos"])
asyncio.run(va.validar("openai", "gpt-transcribe", FALSA_OAI, falso()))
p = partes(PET[-1])
caso("gpt-transcribe: languages[]=es y NO language (como el parche)", p.get("languages[]") == "es" and "language" not in p, list(p))
caso("gpt-transcribe: también la pista prompt=Latiddo (como el parche)", p.get("prompt") == "Latiddo", list(p))
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(cuerpo={"text": "pues música para concentrarme y dime qué tiempo hará mañana en sevilla"})))
caso("Como Vosk (11/12) => pasa, y dice dónde falla", r["ok"] and "falla en: pon" in r["pasos"][1]["detalle"], r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(cuerpo={"text": "Put music to concentrate and tell me the weather in Seville."})))
caso("Lo pasa a inglés => NO pasa (no se guardaría)", not r["ok"] and "hace falta al menos 80 %" in r["pasos"][1]["detalle"], r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(cuerpo={"text": ""})))
caso("No entiende nada => NO pasa", not r["ok"] and "(nada)" in r["pasos"][1]["detalle"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(401, {"error": {"message": f"Invalid API Key {FALSA}"}})))
caso("401 => «clave no válida», sin la clave aunque el proveedor la repita", not r["ok"] and "clave no válida" in r["pasos"][0]["detalle"] and sin_clave(json.dumps(r)), r)
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(429, {"error": {"message": "Rate limit reached for model whisper-large-v3-turbo on requests per day (RPD): Limit 2000"}})))
caso("429 diario => «límite gratis de HOY agotado»", not r["ok"] and r["pasos"][0]["detalle"].startswith("límite gratis de HOY agotado"), r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(429, {"error": {"message": "Rate limit reached ... audio seconds per hour (ASH)"}})))
caso("429 por hora/minuto => «espera y vuelve a probar»", not r["ok"] and "espera y vuelve a probar" in r["pasos"][0]["detalle"], r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(400, {"error": {"message": "model `x` does not support language"}})))
caso("400 => el proveedor rechaza la petición (con su motivo)", not r["ok"] and "rechaza" in r["pasos"][0]["detalle"], r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(error=httpx.ReadTimeout("t"))))
caso("Sin respuesta => «no responde… el robot tampoco oiría»", not r["ok"] and "no responde" in r["pasos"][0]["detalle"], r["pasos"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(error=httpx.ConnectError("x"))))
caso("Sin internet => «no se puede conectar»", not r["ok"] and "no se puede conectar" in r["pasos"][0]["detalle"])
r = asyncio.run(va.validar("groq", "whisper-large-v3-turbo", FALSA, falso(cuerpo=["raro"])))
caso("Respuesta rara => no pasa", not r["ok"])

# =========================================================================== D. aplicador
print("D. Aplicador con Docker SIMULADO sobre copia del config")
import app.aplicador as ap  # noqa: E402

REINICIOS, MONTADO, LIBRE = [], {"v": False}, {"v": True}
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
ap.estado_conexion = lambda: ({"abierta": False, "segundos_quieto": 300, "libre": True} if LIBRE["v"]
                              else {"abierta": True, "segundos_quieto": 3, "libre": False})
ap.docker_montajes = lambda: [ap.MUSICA_DESTINO, ap.TTS_DESTINO] + ([od.ASR_DESTINO] if MONTADO["v"] else [])
CONF.write_text(BASE, encoding="utf-8")
os.chmod(CONF, 0o640)
copias = lambda: sorted(p.name for p in TMP.iterdir() if hi.BAK_PANEL_RE.match(p.name))  # noqa: E731

res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", FALSA)
caso("Nube SIN el parche [oido] montado => rechazado sin escribir ni reiniciar", not res["ok"] and res["pasos"][0]["paso"] == "0. Parche [oido]"
     and CONF.read_text(encoding="utf-8") == BASE and not REINICIOS and not copias(), res)
caso("…sin la clave en la respuesta", sin_clave(json.dumps(res)))
MONTADO["v"] = True
time.sleep(1.05)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", FALSA)
c = yaml.safe_load(CONF.read_text(encoding="utf-8"))
caso("Con el parche: guardado OK, reinicio y paso 6 «Comprobar valores»", res["ok"] and len(REINICIOS) == 1 and res["pasos"][-1]["paso"] == "6. Comprobar valores"
     and res["pasos"][-1]["ok"] and "Groq · whisper-large-v3-turbo, idioma es" in res["pasos"][-1]["detalle"], res["pasos"])
caso("…el config queda en GroqASR, español, con la clave", c["selected_module"]["ASR"] == "GroqASR" and c["ASR"]["GroqASR"]["language"] == "es"
     and c["ASR"]["GroqASR"]["api_key"] == FALSA)
caso("…permisos del config sin cambiar (640)", modo(CONF) == 0o640, oct(modo(CONF)))
caso("…respuesta sin claves", sin_clave(json.dumps(res)))
m = json.loads(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8"))
caso("Historial: tarjeta «Oído» y resumen en español", m["tarjeta"] == "Oído" and m["resultado"] == "aplicado"
     and m["resumen"] == ["Oído: «Vosk (local)» → «Groq · whisper-large-v3-turbo»", "Clave nueva: oído en la nube (Groq)"], m)
caso("…metadato sin claves", sin_clave(json.dumps(m)))
time.sleep(1.05)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", None, True)
caso("«La misma clave que el Cerebro» desde el aplicador", res["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA_LLM, res["pasos"])
caso("…sin claves en la respuesta", sin_clave(json.dumps(res)))
time.sleep(1.05)
antes = CONF.read_text(encoding="utf-8")
ap.verificar = lambda antes, t0: {"ok": False, "detalle": "fallo simulado", "errores": [], "estado": ap.docker_estado()}
res = ap.aplicar_oido("local")
caso("Si el robot no arranca sano => vuelta atrás automática", res.get("rollback") and CONF.read_text(encoding="utf-8") == antes)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
time.sleep(1.05)
res = ap.aplicar_oido("local")
caso("Volver a Local (sin parche ni clave)", res["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["ASR"] == "VoskASR")
m = json.loads(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8"))
caso("…historial «Oído: Groq → Vosk»", m["resumen"] == ["Oído: «Groq · whisper-large-v3-turbo» → «Vosk (local)»"], m["resumen"])
res = ap.aplicar_oido("nube", "groq", "whisper-1", FALSA)
caso("Modelo fuera de lista => no escribe", not res["ok"] and "lista" in res["pasos"][0]["detalle"], res["pasos"])
# restaurar una copia que usa la nube con el parche desmontado
con_nube = next(n for n in reversed(copias()) if yaml.safe_load((TMP / n).read_text(encoding="utf-8"))["selected_module"]["ASR"] == "GroqASR")
MONTADO["v"] = False
res = ap.restaurar(con_nube, True)
caso("Restaurar copia con oído en la nube SIN parche => rechazado", not res["ok"] and any(p["paso"] == "0. Oído" for p in res["pasos"]), res["pasos"])
MONTADO["v"] = True
res = ap.restaurar(con_nube, True)
caso("…con el parche montado sí se restaura", res["ok"], res["pasos"])
caso("…sin claves en la respuesta", sin_clave(json.dumps(res)))
caso("Copias y metadatos en 600", all(modo(p) == 0o600 for p in TMP.iterdir() if hi.META_RE.match(p.name) or hi.BAK_PANEL_RE.match(p.name)))

# =========================================================================== E. web
print("E. Web (TestClient) con el aplicador en memoria y el proveedor SIMULADO")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
JS = {**AUT, "Content-Type": "application/json"}
web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
PARCHE_WEB = {"v": True}
web.estado_aplicador_oido = lambda timeout=3: {"parche_montado": PARCHE_WEB["v"]}
ASR_RESP = {"v": (200, {"text": va.TEXTO_ESPERADO})}
asgi = httpx.ASGITransport(app=ap.app)


GEM_RESP = {"v": (200, {"candidates": [{"content": {"parts": [{"text": va.TEXTO_ESPERADO}]}, "finishReason": "STOP"}]})}


async def enrutar(req):
    if req.url.host in ("api.groq.com", "api.openai.com"):
        PET.append(req)
        return httpx.Response(ASR_RESP["v"][0], json=ASR_RESP["v"][1])
    if req.url.host == "generativelanguage.googleapis.com":
        PET.append(req)
        return httpx.Response(GEM_RESP["v"][0], json=GEM_RESP["v"][1])
    return await asgi.handle_async_request(req)

_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(**{**kw, "transport": httpx.MockTransport(enrutar)})
CONF.write_text(BASE, encoding="utf-8")
cw = TestClient(web.app)
html = cw.get("/", headers=AUT).text
ed = html[html.index('<div class="editables">'):html.index('<details class="avanzado')]
caso("Tarjeta Oído en el bloque central, tras Cerebro y antes de Memoria",
     re.findall(r'id="(sec-[a-z]+)"', ed)[:7] == ["sec-conectar", "sec-personalidad", "sec-tiempo", "sec-voz", "sec-cerebro", "sec-oido", "sec-memoria"], re.findall(r'id="(sec-[a-z]+)"', ed))
sec = ed[ed.index('id="sec-oido"'):ed.index('id="sec-memoria"')]
caso("Color propio (k-oido) y variable en ambos temas", 'class="card k-oido ancho" id="sec-oido"' in ed and html.count("--c-oido:") == 2)
caso("Local por defecto marcado y Nube; Groq primero con «Plan gratis»; OpenAI «de pago»", "value='local' checked" in sec and "value='nube'" in sec
     and sec.index("Groq — ") < sec.index("OpenAI — ") and "Groq — Plan gratis" in sec and "OpenAI — de pago" in sec)
caso("Idioma fijo español, privacidad y estado del parche", "español, fijo" in sec and "Aviso de privacidad" in sec and "Parche [oido]" in sec)
caso("JS: «Con Nube, tu voz se envía a <proveedor> para transcribirla»", "'Con Nube, tu voz se envía a ' + p.nombre" in html and "para transcribirla" in html)
caso("«Usar la misma clave que el Cerebro» sin mostrarla", "Usar la misma clave que el Cerebro" in html and sin_clave(html))
caso("Resumen de arriba: la tarjeta Oído enlaza a #sec-oido con su color", 'class="res k-oido" href="#sec-oido"' in html)
caso("HTML sin claves", sin_clave(html))
r = cw.get("/api/oido", headers=AUT)
caso("GET /api/oido sin claves", r.status_code == 200 and r.json()["estado"]["modo"] == "local" and sin_clave(r.text))
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "local"}))
caso("Probar en Local => 400 «no necesita prueba»", r.status_code == 400 and "no necesita prueba" in r.json()["error"])
n_antes = len(PET)
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "clave": FALSA}))
d = r.json()
caso("Probar Nube con clave tecleada => transcribe y OK", r.status_code == 200 and d["ok"] and len(PET) == n_antes + 1 and d["acierto"] == 1.0, d)
caso("…sin claves en la respuesta", sin_clave(r.text))
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "misma_clave": True}))
caso("Probar con «la misma clave»: usa la del Cerebro", r.json().get("ok") and PET[-1].headers["authorization"] == f"Bearer {FALSA_LLM}" and sin_clave(r.text))
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo"}))
caso("Probar sin clave => 400 con mensaje claro", r.status_code == 400 and "aún no tiene clave" in r.json()["error"], r.text)
r = cw.post("/api/oido/aplicar", headers={**JS, "Origin": "http://evil.example"}, content=json.dumps({"modo": "local"}))
caso("CSRF: Origin ajeno => 403", r.status_code == 403)
r = cw.post("/api/oido/aplicar", headers=AUT, content="modo=local")
caso("No JSON => 415", r.status_code == 415)
PARCHE_WEB["v"] = False
n_antes = len(PET)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "clave": FALSA}))
caso("Guardar Nube sin parche => rechazado ANTES de gastar una prueba", not r.json()["ok"] and len(PET) == n_antes
     and r.json()["pasos"][0]["paso"] == "0. Parche [oido]" and CONF.read_text(encoding="utf-8") == BASE)
PARCHE_WEB["v"] = True
ASR_RESP["v"] = (200, {"text": "Put music to concentrate"})
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "clave": FALSA}))
caso("Guardar Nube con prueba fallida => no se escribe", not r.json()["ok"] and CONF.read_text(encoding="utf-8") == BASE
     and r.json()["pasos"][-1]["detalle"].startswith("no se ha guardado nada"))
ASR_RESP["v"] = (200, {"text": va.TEXTO_ESPERADO})
time.sleep(1.05)
nr = len(REINICIOS)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "misma_clave": True}))
d = r.json()
caso("Guardar Nube (la misma clave) de punta a punta: prueba + pipeline + paso 6", d["ok"] and len(REINICIOS) == nr + 1
     and [p["paso"][:2] for p in d["pasos"]][:2] == ["0a", "0b"] and d["pasos"][-1]["paso"] == "6. Comprobar valores", d.get("pasos"))
caso("…devuelve el estado nuevo (Nube, Groq) sin claves", d["oido"]["modo"] == "nube" and d["oido"]["proveedor"] == "groq" and sin_clave(r.text))
caso("…el config tiene la clave del Cerebro en el oído", yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA_LLM)
html = cw.get("/", headers=AUT).text
caso("La tarjeta de arriba refleja el cambio (Nube · Groq · whisper-large-v3-turbo)", re.search(
    r'class="res k-oido".*?badge nube.*?whisper-large-v3-turbo.*?GroqASR · openai', html, re.S) is not None)
caso("…y sigue sin claves", sin_clave(html))
time.sleep(1.05)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "local"}))
caso("Guardar Local desde la web (sin prueba)", r.json()["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["ASR"] == "VoskASR")
r = cw.get("/api/historial", headers=AUT)
caso("Historial muestra los cambios del Oído sin claves", "Oído: «Groq · whisper-large-v3-turbo» → «Vosk (local)»" in r.text and sin_clave(r.text))


# =========================================================================== F. «misma clave» oculta sin clave en el Cerebro
print("F. Casilla «Usar la misma clave que el Cerebro»: entera fuera si el Cerebro no tiene clave de ese proveedor")


def datos_oido(h):
    i = h.index('id="datos-oido">') + len('id="datos-oido">')
    return json.loads(h[i:h.index("</script>", i)])


caso("CSS: «hidden» gana siempre ([hidden]{display:none!important}); label.modo lleva display:flex propio",
     "[hidden]{display:none!important}" in html and "label.modo{display:flex" in html)
caso("La casilla y su texto van en UNA etiqueta que nace oculta (sin texto en el HTML)",
     re.search(r'<label class="modo" id="o-misma-l" hidden><input type="checkbox" id="o-misma" name="misma"><span id="o-misma-txt"></span></label>', html) is not None)
caso("JS: oculta la etiqueta entera, desmarca y vacía el texto si el Cerebro no tiene clave",
     "oMismaL.hidden = !kc.configurada;" in html and "oMisma.checked = kc.configurada &&" in html
     and "document.getElementById('o-misma-txt').textContent = kc.configurada" in html)
CONF.write_text(SERIE, encoding="utf-8")  # Cerebro en Claude (como hoy), sin bloque GroqLLM ni clave de OpenAI
h2 = cw.get("/", headers=AUT).text
d2 = datos_oido(h2)
caso("Cerebro en Claude: ni Groq ni OpenAI tienen clave del Cerebro => la casilla no se pinta",
     not d2["proveedores"]["groq"]["clave_cerebro"]["configurada"] and not d2["proveedores"]["openai"]["clave_cerebro"]["configurada"],
     {p: d2["proveedores"][p]["clave_cerebro"] for p in d2["proveedores"]})
n_antes = len(PET)
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "misma_clave": True}))
caso("…y aunque llegue «misma_clave» a mano, el servidor la rechaza sin llamar a Groq",
     r.status_code == 400 and "no tiene guardada una clave de Groq" in r.json()["error"] and len(PET) == n_antes, r.text)
CONF.write_text(BASE, encoding="utf-8")  # Cerebro en Groq con clave
d3 = datos_oido(cw.get("/", headers=AUT).text)
caso("Cerebro en Groq con clave: Groq sí la ofrece (••••últimos 4, sin valor); OpenAI no",
     d3["proveedores"]["groq"]["clave_cerebro"]["configurada"] and d3["proveedores"]["groq"]["clave_cerebro"]["ultimos4"] == FALSA_LLM[-4:]
     and not d3["proveedores"]["openai"]["clave_cerebro"]["configurada"] and sin_clave(json.dumps(d3)))


# =========================================================================== G. caída a Vosk y clave que sobrevive a Local
print("G. «Si la nube falla, usar Vosk local» (caida_vosk) y la clave de Groq al ir a Local y volver")
caso("Sin la línea caida_vosk => encendida (misma regla que el parche)", od.leer_oido(CB)["proveedores"]["groq"]["caida_vosk"] is True
     and all(od.caida_de({"caida_vosk": v}) is e for v, e in ((None, True), (True, True), ("true", True), (False, False), ("false", False), ("no", False))))
n_off = od.preparar(n1, "nube", "groq", "whisper-large-v3-turbo", None, False, False)
caso("Apagarla: solo cambia esa línea (clave y modelo intactos)", [l.split("#")[0].rstrip() for l in diff(n1, n_off)] ==
     ["-    caida_vosk: true", "+    caida_vosk: false"], diff(n1, n_off))
e_off = od.leer_oido(yaml.safe_load(n_off))
caso("…leer_oido la ve apagada y el nombre lo dice", e_off["caida_vosk"] is False and od.nombre(e_off) == "Groq · whisper-large-v3-turbo · sin caída a Vosk")
caso("…volver a encenderla devuelve el texto de antes", od.preparar(n_off, "nube", "groq", "whisper-large-v3-turbo", None, False, True) == n1)
caso("caida no booleana => rechazada", "sí o no" in error_de(od.preparar, n1, "nube", "groq", "whisper-large-v3-turbo", None, False, "si"))
caso("validar: si caida_vosk no queda como se pidió => rechazado",
     "Vosk local" in error_de(od.validar, n1, n1.replace("caida_vosk: true", "caida_vosk: false", 1), "nube", "groq", "whisper-large-v3-turbo", None, True))
caso("Local no toca la línea caida_vosk", "caida_vosk: false" in od.preparar(n_off, "local"))

# --- C) Nube -> Local -> Nube sin volver a pegar la clave (texto)
n_loc = od.preparar(n1, "local")
e_loc = od.leer_oido(yaml.safe_load(n_loc))
caso("C. Nube -> Local: la clave de Groq SIGUE en el config", yaml.safe_load(n_loc)["ASR"]["GroqASR"]["api_key"] == FALSA
     and e_loc["modo"] == "local" and e_loc["proveedores"]["groq"]["clave"]["configurada"] and e_loc["proveedores"]["groq"]["clave"]["ultimos4"] == FALSA[-4:])
n_vuelta = od.preparar(n_loc, "nube", "groq", "whisper-large-v3-turbo")  # sin clave ni «la misma»
caso("C. …y volver a Nube sin pegarla: guarda con la clave guardada (solo cambia selected_module.ASR)",
     n_vuelta == n1 and diff(n_loc, n_vuelta) == ["-  ASR: VoskASR", "+  ASR: GroqASR"], diff(n_loc, n_vuelta))

# --- aplicador: caida + recuento de caídas de hoy
MONTADO["v"] = True
CONF.write_text(BASE, encoding="utf-8")
time.sleep(1.05)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", FALSA, caida_vosk=False)
caso("Aplicador: Nube con la caída apagada => paso 6 «caída a Vosk no»", res["ok"] and "caída a Vosk no" in res["pasos"][-1]["detalle"]
     and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["caida_vosk"] is False, res["pasos"])
time.sleep(1.05)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", None)
caso("…encenderla sin tocar la clave (historial: «sin caída a Vosk» → normal, sin «Clave nueva»)", res["ok"]
     and json.loads(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8"))["resumen"] ==
     ["Oído: «Groq · whisper-large-v3-turbo · sin caída a Vosk» → «Groq · whisper-large-v3-turbo»"], res.get("pasos"))
time.sleep(1.05)
res = ap.aplicar_oido("local")
caso("C. Aplicador Nube -> Local: la clave de Groq sigue guardada", res["ok"] and
     yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA)
time.sleep(1.05)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", None, False)
caso("C. …Local -> Nube SIN pegar la clave: guardado OK con la misma clave y sin «Clave nueva»", res["ok"]
     and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA
     and json.loads(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8"))["resumen"] == ["Oído: «Vosk (local)» → «Groq · whisper-large-v3-turbo»"], res.get("pasos"))
LINEAS = ["2026-12-11T08:00:01.000000000Z 261211 09:00:01[0.9.8][core]-INFO-识别文本: hola",
          "2026-12-11T09:15:00.123456789Z 261211 10:15:00[0.9.8][core.providers.asr.openai]-WARNING-[oido] caida a Vosk: límite de uso (429)",
          "2026-12-11T13:09:05.123456789Z 261211 14:09:05[0.9.8][core.providers.asr.openai]-WARNING-[oido] caida a Vosk: sin conexión",
          "2026-12-11T13:09:06.000000000Z 261211 14:09:06[0.9.8][core.providers.asr.openai]-INFO-[oido] Vosk ha transcrito la frase en 0.81 s"]
caso("Caídas de hoy desde el log: 2, última 14:09 (hora de Madrid) · sin conexión",
     ap.caidas_hoy(LINEAS) == {"hoy": 2, "ultima": "14:09", "motivo": "sin conexión"}, ap.caidas_hoy(LINEAS))
caso("…sin caídas => 0", ap.caidas_hoy(LINEAS[:1] + LINEAS[3:]) == {"hoy": 0, "ultima": None, "motivo": None})
PEDIDO = {}
ap.docker_log = lambda desde: (PEDIDO.update(desde=desde), LINEAS)[1]
r = ap.oido_estado(x_latiddo_token=ap.TOKEN)
import datetime as _dt  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402
med = _dt.datetime.now(ZoneInfo("Europe/Madrid")).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
caso("/oido/estado: parche + caídas, pidiendo el log desde la medianoche de Madrid", r["parche_montado"] is True
     and r["caidas"]["hoy"] == 2 and abs(PEDIDO["desde"] - med) < 1, r)
ap.docker_log = lambda desde: (_ for _ in ()).throw(RuntimeError("sin docker"))
r = ap.oido_estado(x_latiddo_token=ap.TOKEN)
caso("…si el log no se puede leer: caídas None, el parche se sigue informando", r["parche_montado"] is True and r["caidas"] is None, r)

# --- web: casilla, caídas, clave guardada al volver de Local
web.estado_aplicador_oido = lambda timeout=3: {"parche_montado": True, "caidas": {"hoy": 2, "ultima": "14:09", "motivo": "sin conexión"}}
CONF.write_text(od.preparar(cb.preparar(SERIE, "groq", "llama-3.3-70b-versatile", FALSA_LLM), "nube", "groq", "whisper-large-v3-turbo", FALSA), encoding="utf-8")
h4 = cw.get("/", headers=AUT).text
s4 = h4[h4.index('id="sec-oido"'):h4.index('id="sec-memoria"')]
caso("Web: casilla «Si la nube falla, usar Vosk local» (marcada de serie) con su explicación", '<input type="checkbox" id="o-caida" name="caida" checked>' in s4
     and "Si la nube falla, usar Vosk local" in s4 and "≈100 MB de RAM" in s4)
caso("Web: caídas de hoy en la tarjeta Oído y en Estado", "Caídas a Vosk: <b id=\"o-caidas\">2 hoy (última 14:09 · sin conexión)</b>" in s4
     and "id='estado-caidas'" in h4 and "caídas a Vosk <b>2 hoy (última 14:09 · sin conexión)</b>" in h4)
caso("Web: el JS manda caida_vosk y la cuenta en «no hay cambios»", "caida_vosk: oCaida.checked" in h4 and "oCaida.checked === (p.caida_vosk !== false)" in h4)
caso("Web: «Clave guardada» visible (no solo en el placeholder)", '<div class="ayuda" id="o-clave-estado"></div>' in s4 and "'✔ Clave guardada para '" in h4)
caso("…sin claves en la página", sin_clave(h4))
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo", "caida_vosk": "si"}))
caso("Web: caida_vosk no booleana => 400 sin escribir", r.status_code == 400 and "sí o no" in r.json()["error"])
time.sleep(1.05)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "local"}))
caso("C. Web: Nube -> Local", r.json()["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA)
d5 = datos_oido(cw.get("/", headers=AUT).text)
caso("C. …la tarjeta (en Local) sigue diciendo que Groq tiene clave guardada (••••últimos 4, sin valor)",
     d5["actual"] == "local" and d5["proveedores"]["groq"]["clave"]["configurada"] and d5["proveedores"]["groq"]["clave"]["ultimos4"] == FALSA[-4:]
     and sin_clave(json.dumps(d5)))
time.sleep(1.05)
n_antes = len(PET)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "groq", "modelo": "whisper-large-v3-turbo",
                                                                  "clave": None, "misma_clave": False, "caida_vosk": True}))
d = r.json()
caso("C. …Local -> Nube sin volver a pegarla: prueba con la guardada, guarda y la clave no cambia", d["ok"] and len(PET) == n_antes + 1
     and PET[-1].headers["authorization"] == "Bearer " + FALSA and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GroqASR"]["api_key"] == FALSA
     and sin_clave(r.text), d.get("pasos"))

# =========================================================================== H. Gemini
print("H. Gemini (14/12/2026): catálogo, bloque desde la plantilla, paso 0, montajes y web")
g = od.PROVEEDORES["gemini"]
caso("Catálogo: tipo gemini, URL base de Google, gemini-transcribe-1, Plan gratis y Cerebro gemini", od.tipo_de("gemini") == "gemini"
     and g["url"] == "https://generativelanguage.googleapis.com/v1beta/models" and g["modelo_defecto"] == "gemini-transcribe-1"
     and [m for m, _ in g["modelos"]] == ["gemini-transcribe-1"] and g["plan_gratis"] and g["cerebro"] == "gemini")
caso("Aviso del plan gratis: 300 frases al día, Vosk al pasarse y el matiz del EEE (como el Cerebro)", len(g["aviso"]) <= 200
     and all(x in g["aviso"] for x in ("300 frases", "Vosk", "EEE (España incluida)", "Suiza", "Reino Unido")), g["aviso"])
caso("Necesita el parche [oido] Y su proveedor [oido-gemini]; Groq y OpenAI solo el parche", od.montajes_de("gemini") == [od.ASR_DESTINO, od.GEMINI_DESTINO]
     and od.montajes_de("groq") == od.montajes_de("openai") == [od.ASR_DESTINO])
caso("montado(): hace falta todo", od.montado("gemini", [od.ASR_DESTINO, od.GEMINI_DESTINO]) and not od.montado("gemini", [od.ASR_DESTINO])
     and od.montado("groq", [od.ASR_DESTINO]))
caso("Pista común «Latiddo»", od.PISTA == "Latiddo")
e = od.leer_oido(CB)
caso("Lectura: sin bloque GeminiASR en el config, pero se puede elegir (lo añade el panel al guardar)",
     not e["proveedores"]["gemini"]["existe"] and e["proveedores"]["gemini"]["se_crea"] and e["proveedores"]["gemini"]["url_ok"]
     and not e["proveedores"]["groq"]["se_crea"])
g1 = od.preparar(BASE, "nube", "gemini", "gemini-transcribe-1", FALSA_GEM)
cg = yaml.safe_load(g1)
caso("Nube Gemini con clave: añade GeminiASR EXACTO (plantilla + language es + caida_vosk)", cg["selected_module"]["ASR"] == "GeminiASR"
     and cg["ASR"]["GeminiASR"] == {"type": "gemini", "base_url": g["url"], "model_name": "gemini-transcribe-1", "api_key": FALSA_GEM,
                                    "output_dir": "tmp/", "language": "es", "caida_vosk": True}, cg["ASR"].get("GeminiASR"))
dg = diff(BASE, g1)
caso("…solo cambia selected_module.ASR y añade el bloque (con su comentario y las 2 líneas del panel)",
     [l for l in dg if l.startswith("-")] == ["-  ASR: VoskASR"] and len(dg) == 2 + len(g["plantilla"]) + 2, dg)
caso("…el resto del YAML idéntico (también los otros bloques ASR)", {k: v for k, v in cg.items() if k not in ("selected_module", "ASR")}
     == {k: v for k, v in CB.items() if k not in ("selected_module", "ASR")} and all(cg["ASR"][k] == CB["ASR"][k] for k in CB["ASR"]))
caso("…comentarios conservados (+1, el de la plantilla)", sum(1 for l in g1.split("\n") if l.lstrip().startswith("#"))
     == sum(1 for l in BASE.split("\n") if l.lstrip().startswith("#")) + 1)
caso("Idempotente: el bloque no se duplica", od.preparar(g1, "nube", "gemini", "gemini-transcribe-1", FALSA_GEM) == g1 and g1.count("  GeminiASR:") == 1)
caso("Con el bloque ya creado: Local y vuelta a Gemini sin pegar la clave", od.preparar(od.preparar(g1, "local"), "nube", "gemini", "gemini-transcribe-1") == g1)
caso("…y leer_oido lo ve (existe, clave guardada, modelo)", (lambda x: x["proveedor"] == "gemini" and x["modelo"] == "gemini-transcribe-1"
     and x["proveedores"]["gemini"]["existe"] and x["proveedores"]["gemini"]["clave"]["configurada"])(od.leer_oido(cg)))
BASEG = cb.preparar(BASE, "gemini", "gemini-3.5-flash-lite", FALSA_GLLM)
eg = od.leer_oido(yaml.safe_load(BASEG))
caso("Cerebro Gemini con clave => el oído Gemini la ofrece (sin valor)", eg["proveedores"]["gemini"]["clave_cerebro"]["configurada"]
     and eg["proveedores"]["gemini"]["clave_cerebro"]["ultimos4"] == FALSA_GLLM[-4:] and sin_clave(json.dumps(eg)))
g2 = od.preparar(BASEG, "nube", "gemini", "gemini-transcribe-1", None, True)
caso("«La misma clave que el Cerebro»: copia la del bloque GeminiOpenAILLM al bloque nuevo", yaml.safe_load(g2)["ASR"]["GeminiASR"]["api_key"] == FALSA_GLLM
     and od.leer_oido(yaml.safe_load(g2))["proveedores"]["gemini"]["misma_que_cerebro"])
mal_extra = g1.replace("    output_dir: tmp/", "    output_dir: tmp/\n    extra: 1", 1)
errs = {
    "Gemini sin clave (ni tecleada ni guardada)": error_de(od.preparar, BASE, "nube", "gemini", "gemini-transcribe-1"),
    "Gemini «la misma» sin Cerebro Gemini": error_de(od.preparar, BASE, "nube", "gemini", "gemini-transcribe-1", None, True),
    "Gemini con un modelo fuera de la lista": error_de(od.preparar, BASE, "nube", "gemini", "gemini-3.5-flash", FALSA_GEM),
    "bloque GeminiASR con URL cambiada a mano": error_de(od.preparar, g1.replace(g["url"], "https://evil.example/v1beta/models"), "nube", "gemini", "gemini-transcribe-1"),
    "bloque GeminiASR con type openai": error_de(od.preparar, g1.replace("    type: gemini", "    type: openai"), "nube", "gemini", "gemini-transcribe-1"),
    "bloque añadido con algo más que la plantilla": error_de(od.validar, BASE, mal_extra, "nube", "gemini", "gemini-transcribe-1", FALSA_GEM, True),
}
for k, v in errs.items():
    caso(f"Rechaza: {k}", v is not None, v)
caso("…ningún error lleva clave y «la misma» explica qué falta", sin_clave(json.dumps(errs, ensure_ascii=False))
     and "Cerebro no tiene guardada una clave de Gemini" in (errs["Gemini «la misma» sin Cerebro Gemini"] or ""))

print("H2. Paso 0 de Gemini (Google SIMULADO)")
_web_cliente = httpx.AsyncClient
httpx.AsyncClient = _orig  # aquí, cada caso con su transporte simulado (la web lo cambia por el suyo desde E)


def falso_g(status=200, cuerpo=None, error=None):
    def h(req):
        PET.append(req)
        if error:
            raise error
        return httpx.Response(status, json=cuerpo if cuerpo is not None else {"candidates": [{"content": {"parts": [
            {"text": va.TEXTO_ESPERADO, "audioTranscription": {"text": va.TEXTO_ESPERADO}}]}, "finishReason": "STOP"}]})
    return httpx.MockTransport(h)


r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g()))
q = PET[-1]
j = json.loads(q.content)
caso("Transcripción perfecta => OK con 100 % (texto sin duplicar)", r["ok"] and r["acierto"] == 1.0 and r["texto"] == va.TEXTO_ESPERADO, r)
caso("POST a {url}/gemini-transcribe-1:generateContent con x-goog-api-key (sin Bearer ni clave en la URL)",
     q.method == "POST" and str(q.url) == g["url"] + "/gemini-transcribe-1:generateContent" and q.headers.get("x-goog-api-key") == FALSA_GEM
     and "authorization" not in q.headers and FALSA_GEM not in str(q.url) and q.headers.get("content-type") == "application/json")
caso("El WAV EN LÍNEA (base64) con VERBATIM, es-ES y vocabulario [Latiddo]: igual que el robot",
     base64.b64decode(j["contents"][0]["parts"][0]["inlineData"]["data"]) == va.AUDIO.read_bytes()
     and j["contents"][0]["parts"][0]["inlineData"]["mimeType"] == "audio/wav"
     and j["generationConfig"]["audioTranscriptionConfig"] == {"mode": "VERBATIM", "languageCodes": ["es-ES"], "customVocabulary": ["Latiddo"]}, j.get("generationConfig"))
caso("Mide la latencia y no inventa límites de cuenta (Google no los da en cabeceras)", re.search(r"respuesta en \d+,\d\d s", r["pasos"][0]["detalle"])
     and len(r["pasos"]) == 2, r["pasos"])
mala = {"error": {"code": 400, "message": f"API key not valid. Please pass a valid API key. {FALSA_GEM}", "status": "INVALID_ARGUMENT",
                  "details": [{"reason": "API_KEY_INVALID"}]}}
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(400, mala)))
caso("400 API_KEY_INVALID => «clave no válida», sin la clave aunque Google la repita", not r["ok"] and r["pasos"][0]["detalle"].startswith("clave no válida")
     and sin_clave(json.dumps(r)), r)
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                                                                                "message": "Resource has been exhausted"}})))
caso("429 RESOURCE_EXHAUSTED => límite de uso", not r["ok"] and "límite" in r["pasos"][0]["detalle"], r["pasos"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(cuerpo={"candidates": []})))
caso("Respuesta vacía => NO pasa y dice que el robot pasaría a Vosk", not r["ok"] and "vacía" in r["pasos"][0]["detalle"] and "Vosk" in r["pasos"][0]["detalle"], r["pasos"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(cuerpo={"promptFeedback": {"blockReason": "SAFETY"}})))
caso("Respuesta bloqueada => NO pasa («bloqueado … SAFETY»)", not r["ok"] and "bloqueado" in r["pasos"][0]["detalle"] and "SAFETY" in r["pasos"][0]["detalle"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(cuerpo={"candidates": [{"finishReason": "SAFETY"}]})))
caso("Candidato sin texto con finishReason SAFETY => bloqueado", not r["ok"] and "SAFETY" in r["pasos"][0]["detalle"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(cuerpo={"candidates": [{"content": {"parts": [{"text": "Put music to concentrate"}]}}]})))
caso("Lo pasa a inglés => NO pasa", not r["ok"] and "hace falta al menos 80 %" in r["pasos"][1]["detalle"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(cuerpo=["raro"])))
caso("Respuesta rara => no pasa", not r["ok"])
r = asyncio.run(va.validar("gemini", "gemini-transcribe-1", FALSA_GEM, falso_g(error=httpx.ConnectError("x"))))
caso("Sin internet => «no se puede conectar»", not r["ok"] and "no se puede conectar" in r["pasos"][0]["detalle"])

httpx.AsyncClient = _web_cliente

print("H3. Aplicador: Gemini solo con [oido-gemini] montado")
MONT_G = {"v": False}
ap.docker_montajes = lambda: [ap.MUSICA_DESTINO, ap.TTS_DESTINO, od.ASR_DESTINO] + ([od.GEMINI_DESTINO] if MONT_G["v"] else [])
CONF.write_text(BASEG, encoding="utf-8")
os.chmod(CONF, 0o640)
time.sleep(1.05)
nr, n_copias = len(REINICIOS), len(copias())
res = ap.aplicar_oido("nube", "gemini", "gemini-transcribe-1", FALSA_GEM)
caso("Gemini SIN [oido-gemini] montado => rechazado sin escribir ni reiniciar", not res["ok"] and res["pasos"][0]["paso"] == "0. Proveedor [oido-gemini]"
     and "data/asr_gemini.py" in res["pasos"][0]["detalle"] and CONF.read_text(encoding="utf-8") == BASEG and len(REINICIOS) == nr
     and len(copias()) == n_copias, res)
est = ap.oido_estado("tok-prueba")
caso("/oido/estado: montados por proveedor (Gemini no; Groq y OpenAI sí)", est.get("montados") == {"groq": True, "openai": True, "gemini": False}, est)
res = ap.aplicar_oido("nube", "groq", "whisper-large-v3-turbo", None, True)
caso("…Groq sigue pudiéndose guardar (no necesita [oido-gemini])", res["ok"], res["pasos"])
MONT_G["v"] = True
time.sleep(1.05)
res = ap.aplicar_oido("nube", "gemini", "gemini-transcribe-1", None, True)
c = yaml.safe_load(CONF.read_text(encoding="utf-8"))
caso("Con [oido-gemini] montado: guardado OK con la clave del Cerebro, bloque nuevo y paso 6", res["ok"] and c["selected_module"]["ASR"] == "GeminiASR"
     and c["ASR"]["GeminiASR"]["api_key"] == FALSA_GLLM and c["ASR"]["GeminiASR"]["type"] == "gemini" and res["pasos"][-1]["ok"], res["pasos"])
caso("…permisos 640 y respuesta y metadato sin claves", modo(CONF) == 0o640 and sin_clave(json.dumps(res))
     and sin_clave(hi.ruta_meta(TMP / res["backup"]).read_text(encoding="utf-8")))
caso("/oido/estado con todo montado", ap.oido_estado("tok-prueba").get("montados") == {"groq": True, "openai": True, "gemini": True})
time.sleep(1.05)
res = ap.aplicar_oido("local")
caso("Volver a Local desde Gemini", res["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["ASR"] == "VoskASR")
con_gem = next(n for n in reversed(copias()) if yaml.safe_load((TMP / n).read_text(encoding="utf-8"))["selected_module"]["ASR"] == "GeminiASR")
MONT_G["v"] = False
res = ap.restaurar(con_gem, True)
caso("Restaurar una copia con Gemini SIN [oido-gemini] => rechazado", not res["ok"] and any(p["paso"] == "0. Oído" and "oido-gemini" in p["detalle"]
                                                                                          for p in res["pasos"]), res["pasos"])
MONT_G["v"] = True
res = ap.restaurar(con_gem, True)
caso("…con todo montado sí se restaura, sin claves en la respuesta", res["ok"] and sin_clave(json.dumps(res)), res["pasos"])

print("H4. Web: tarjeta Oído con Gemini")
MONT_W = {"gemini": False}
web.estado_aplicador_oido = lambda timeout=3: {"parche_montado": True, "caidas": None,
                                               "montados": {"groq": True, "openai": True, "gemini": MONT_W["gemini"]}}
time.sleep(1.05)
CONF.write_text(BASEG, encoding="utf-8")
os.chmod(CONF, 0o640)
h = cw.get("/", headers=AUT).text
sg = h[h.index('id="sec-oido"'):h.index('id="sec-memoria"')]
dg = datos_oido(h)
caso("Opción «Gemini (Google) — Plan gratis» con «falta montar su proveedor» y la línea de estado", "Gemini (Google) — Plan gratis — falta montar su proveedor en el robot" in sg
     and "Gemini no se puede guardar hasta montarlo" in sg, sg[:1500])
caso("Textos: Nube con Gemini, idioma es-ES, pista Latiddo y cupo de la prueba", "Groq, OpenAI o Gemini" in sg and "es-ES" in sg and "Pista: «Latiddo»" in sg
     and "1 de tus 300 frases del día" in sg)
caso("Datos del JS: aviso del plan gratis (300 frases, EEE), montado=false y la clave del Cerebro Gemini sin valor",
     "300 frases" in dg["proveedores"]["gemini"]["aviso"] and "EEE" in dg["proveedores"]["gemini"]["aviso"] and dg["proveedores"]["gemini"]["montado"] is False
     and dg["proveedores"]["gemini"]["clave_cerebro"]["configurada"] and dg["proveedores"]["gemini"]["cerebro_nombre"] == "Gemini (Google)"
     and sin_clave(json.dumps(dg)), dg["proveedores"]["gemini"])
caso("…sin claves en la página", sin_clave(h))
n_antes = len(PET)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "gemini", "modelo": "gemini-transcribe-1", "misma_clave": True}))
caso("Guardar Gemini sin [oido-gemini] montado => rechazado ANTES de gastar una prueba", not r.json()["ok"] and len(PET) == n_antes
     and (r.json().get("pasos") or [{}])[0].get("paso") == "0. Proveedor [oido-gemini]" and CONF.read_text(encoding="utf-8") == BASEG, r.json())
MONT_W["gemini"] = True
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "gemini", "modelo": "gemini-transcribe-1", "misma_clave": True}))
caso("Probar Gemini con la clave del Cerebro => OK, con x-goog-api-key de esa clave", r.json().get("ok") and PET[-1].headers.get("x-goog-api-key") == FALSA_GLLM
     and sin_clave(r.text), r.text[:400])
time.sleep(1.05)
nr = len(REINICIOS)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "gemini", "modelo": "gemini-transcribe-1", "misma_clave": True}))
d = r.json()
caso("Guardar Gemini de punta a punta: prueba + pipeline + paso 6, bloque creado con la clave del Cerebro", d["ok"] and len(REINICIOS) == nr + 1
     and d["oido"]["proveedor"] == "gemini" and yaml.safe_load(CONF.read_text(encoding="utf-8"))["ASR"]["GeminiASR"]["api_key"] == FALSA_GLLM
     and sin_clave(r.text), d.get("pasos"))
GEM_RESP["v"] = (200, {"candidates": []})
r = cw.post("/api/oido/probar", headers=JS, content=json.dumps({"modo": "nube", "proveedor": "gemini", "modelo": "gemini-transcribe-1"}))
caso("Probar con respuesta vacía => no pasa (con la clave guardada, sin mostrarla)", not r.json().get("ok") and sin_clave(r.text))
GEM_RESP["v"] = (200, {"candidates": [{"content": {"parts": [{"text": va.TEXTO_ESPERADO}]}, "finishReason": "STOP"}]})
time.sleep(1.05)
r = cw.post("/api/oido/aplicar", headers=JS, content=json.dumps({"modo": "local"}))
caso("Y vuelta a Local desde la web", r.json()["ok"] and yaml.safe_load(CONF.read_text(encoding="utf-8"))["selected_module"]["ASR"] == "VoskASR")

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
