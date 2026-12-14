"""Paso 0 del Oído (en la WEB, que es la que tiene internet): transcribe DE VERDAD un audio corto en español y lo
compara con el texto esperado. Misma petición que hace el robot:
  - parche [oido] (Groq, OpenAI): POST multipart a la URL fija del catálogo con model, language=es (gpt-transcribe:
    languages[]=es), prompt=<pista> y el WAV 16 kHz mono que manda el robot;
  - proveedor [oido-gemini] (14/12/2026): POST JSON a {url}/{modelo}:generateContent con x-goog-api-key, el WAV en línea
    (base64) y audioTranscriptionConfig {mode VERBATIM, languageCodes [es-ES], customVocabulary [pista]}.

El audio (app/prueba_oido.wav, 3,6 s) se generó con Piper (voz es_ES-davefx-medium) el 11/12/2026 y se pasó a
16 kHz mono como lo graba el robot. Groq cobra un mínimo de 10 s por petición: cada prueba gasta 10 s del cupo. En Gemini gratis, 1 de las 300 frases del día.
La clave nunca sale: todo texto devuelto pasa por cerebro.tapar().
"""

import base64
import difflib
import json
import re
import time
import unicodedata
from pathlib import Path

import httpx

from app import cerebro
from app import oido
from app.validacion_llm import _entero, _miles, _motivo

AUDIO = Path(__file__).with_name("prueba_oido.wav")
TEXTO_ESPERADO = "Pon música para concentrarme y dime qué tiempo hará mañana en Sevilla."
DURACION_S = 3.6
UMBRAL = 0.8            # palabras acertadas / palabras esperadas para dar la prueba por buena
TIEMPO = httpx.Timeout(20.0, connect=5.0)   # igual que el parche [oido] del robot
MODELOS_LANGUAGES = {"gpt-transcribe"}      # igual que el parche [oido]
IDIOMAS_GEMINI = {"es": "es-ES"}            # igual que [oido-gemini]: el panel escribe «es», Gemini pide BCP-47


def palabras(texto: str) -> list:
    """Minúsculas, sin tildes ni signos: «¿Qué tiempo hará?» -> ['que', 'tiempo', 'hara']."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9ñ]+", t)


def parecido(esperado: str, oido_txt: str) -> tuple[float, list]:
    """(acierto 0..1, palabras esperadas que faltan o salen cambiadas)."""
    e, o = palabras(esperado), palabras(oido_txt)
    sm = difflib.SequenceMatcher(a=e, b=o, autojunk=False)
    bien = sum(b.size for b in sm.get_matching_blocks())
    fallos = [w for tag, i1, i2, _, _ in sm.get_opcodes() if tag != "equal" for w in e[i1:i2]]
    return (bien / len(e) if e else 0.0), fallos


def _coma(x: float, d: int) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def campos(proveedor: str, modelo: str) -> dict:
    return {"model": modelo, ("languages[]" if modelo in MODELOS_LANGUAGES else "language"): oido.IDIOMA, "prompt": oido.PISTA}


def cuerpo_gemini(datos: bytes) -> dict:
    """El mismo JSON que envía el proveedor [oido-gemini] del robot."""
    return {"contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(datos).decode("ascii")}}]}],
            "generationConfig": {"audioTranscriptionConfig": {"mode": "VERBATIM", "languageCodes": [IDIOMAS_GEMINI.get(oido.IDIOMA, oido.IDIOMA)],
                                                              "customVocabulary": [oido.PISTA]}}}


def texto_gemini(d):
    """(texto, None) o (None, motivo) — mismas reglas que [oido-gemini]: vacía o bloqueada no vale."""
    if not isinstance(d, dict):
        return None, "respuesta del proveedor no válida (no es JSON con «candidates»)"
    fb = d.get("promptFeedback")
    if isinstance(fb, dict) and fb.get("blockReason"):
        return None, f"Gemini ha bloqueado la respuesta ({fb['blockReason']})"
    cands = d.get("candidates")
    if not isinstance(cands, list) or not cands or not isinstance(cands[0], dict):
        return None, "respuesta vacía de Gemini (sin texto): el robot pasaría esa frase a Vosk"
    partes = (cands[0].get("content") or {}).get("parts") if isinstance(cands[0].get("content"), dict) else None
    textos = []
    for p in partes if isinstance(partes, list) else []:
        if isinstance(p, dict):
            t = (p.get("audioTranscription") or {}).get("text") if isinstance(p.get("audioTranscription"), dict) else None
            t = t if isinstance(t, str) else p.get("text")
            if isinstance(t, str) and t.strip():
                textos.append(t.strip())
    if not textos:
        fin = str(cands[0].get("finishReason") or "")
        return None, (f"Gemini ha bloqueado la respuesta ({fin})" if fin and fin != "STOP"
                      else "respuesta vacía de Gemini (sin texto): el robot pasaría esa frase a Vosk")
    return " ".join(textos), None


def tipo_429(cuerpo: str) -> str:
    t = re.sub(r"[\s_\-]", "", str(cuerpo).lower())
    if any(k in t for k in ("perday", "(rpd)", "(asd)", "daily")):
        return "dia"
    if any(k in t for k in ("perminute", "perhour", "(rpm)", "(ash)")):
        return "minuto"
    return ""


def limites_audio(cab) -> str | None:
    """Groq: x-ratelimit-*-requests = peticiones POR DÍA (cada frase del robot es una)."""
    lim, quedan = _entero(cab.get("x-ratelimit-limit-requests")), _entero(cab.get("x-ratelimit-remaining-requests"))
    if lim is None:
        return None
    return f"tu cuenta admite {_miles(lim)} frases al día con este modelo" + (f"; quedan {_miles(quedan)} hoy" if quedan is not None else "")


async def transcribir(proveedor: str, modelo: str, clave: str, transport=None) -> dict:
    """{ok, texto, latencia, status, detalle, cabeceras} — una petición real."""
    p = oido.PROVEEDORES[proveedor]
    datos = AUDIO.read_bytes()
    t0 = time.perf_counter()
    gemini = oido.tipo_de(proveedor) == "gemini"
    try:
        async with httpx.AsyncClient(timeout=TIEMPO, transport=transport) as c:
            if gemini:  # la clave en la cabecera, nunca en la URL
                r = await c.post(f"{p['url'].rstrip('/')}/{modelo}:generateContent",
                                 headers={"x-goog-api-key": clave, "Content-Type": "application/json"},
                                 content=json.dumps(cuerpo_gemini(datos)))
            else:
                r = await c.post(p["url"], headers={"Authorization": f"Bearer {clave}"}, data=campos(proveedor, modelo),
                                 files={"file": ("prueba.wav", datos, "audio/wav")})
    except httpx.TimeoutException:
        return {"ok": False, "detalle": f"{p['nombre']} no responde (más de {TIEMPO.read:.0f} s): el robot tampoco oiría"}
    except httpx.HTTPError as exc:
        return {"ok": False, "detalle": f"no se puede conectar con {p['nombre']} ({type(exc).__name__})"}
    lat = time.perf_counter() - t0
    if r.status_code != 200:
        det = _motivo(r.status_code, r.text, clave)
        if r.status_code == 429:
            partes = det.split(" — ", 1)
            det = {"dia": "límite gratis de HOY agotado", "minuto": "límite por minuto/hora: espera y vuelve a probar"}.get(
                tipo_429(r.text), "límite de uso o saldo agotado") + (" — " + partes[1] if len(partes) == 2 else "")
        return {"ok": False, "status": r.status_code, "detalle": det, "latencia": lat}
    if gemini:
        try:
            texto, motivo = texto_gemini(r.json())
        except ValueError:
            texto, motivo = None, "respuesta del proveedor no válida (no es JSON)"
        if texto is None:
            return {"ok": False, "detalle": motivo, "latencia": lat}
        return {"ok": True, "texto": " ".join(texto.split())[:300], "latencia": lat, "cabeceras": {}}
    try:
        texto = str(r.json().get("text", ""))
    except (ValueError, AttributeError):
        return {"ok": False, "detalle": "respuesta del proveedor no válida (no es JSON con «text»)", "latencia": lat}
    return {"ok": True, "texto": " ".join(texto.split())[:300], "latencia": lat, "cabeceras": dict(r.headers)}


async def validar(proveedor: str, modelo: str, clave: str, transport=None) -> dict:
    """Paso 0 completo. {ok, pasos[], texto, latencia, acierto}. Nada se guarda."""
    nom = oido.PROVEEDORES[proveedor]["nombre"]
    pasos = []
    r = await transcribir(proveedor, modelo, clave, transport)
    if not r["ok"]:
        pasos.append({"paso": f"0a. Transcribir con {nom}", "ok": False, "detalle": r["detalle"]})
        return cerebro_tapar({"ok": False, "pasos": pasos}, clave)
    lat = r["latencia"]
    pasos.append({"paso": f"0a. Transcribir con {nom}", "ok": True,
                  "detalle": f"audio de {_coma(DURACION_S, 1)} s en español → respuesta en {_coma(lat, 2)} s (subida incluida)"})
    acierto, fallos = parecido(TEXTO_ESPERADO, r["texto"])
    ok = acierto >= UMBRAL
    det = f"entendió «{r['texto'] or '(nada)'}» · {round(acierto * 100)} % de las palabras"
    if fallos:
        det += " · falla en: " + ", ".join(fallos[:6])
    if not ok:
        det += f" (hace falta al menos {round(UMBRAL * 100)} %)"
    pasos.append({"paso": "0b. Comparar con el texto esperado", "ok": ok, "detalle": det})
    lim = limites_audio(r.get("cabeceras") or {})
    if lim:
        pasos.append({"paso": "0c. Límites de la cuenta", "ok": True, "detalle": lim})
    return cerebro_tapar({"ok": ok, "pasos": pasos, "texto": r["texto"], "latencia": round(lat, 2),
                          "acierto": round(acierto, 3)}, clave)


def cerebro_tapar(obj, clave):
    if isinstance(obj, dict):
        return {k: cerebro_tapar(v, clave) for k, v in obj.items()}
    if isinstance(obj, list):
        return [cerebro_tapar(v, clave) for v in obj]
    return cerebro.tapar(obj, clave) if isinstance(obj, str) else obj
