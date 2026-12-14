"""[oido-gemini] Oído en la nube con Gemini (Google): gemini-transcribe-1 por la API propia de Google (generateContent).

Panel Latiddo 14/12/2026. Archivo NUEVO (no sustituye nada de la imagen): se monta como core/providers/asr/gemini.py y se
elige con «type: gemini» en el bloque ASR. Hereda del parche [oido] (core/providers/asr/openai.py = data/asr_openai.py)
todo lo que no es la petición: clave, idioma, tiempo máximo (8 s; «tiempo_maximo_s»), hilo (asyncio.to_thread), caída a
Vosk con el MISMO modelo precargado («caida_vosk») y la pista («pista», por defecto Latiddo). Sin el parche [oido]
montado, este proveedor no arranca (lo comprueba el panel antes de guardar).

Petición (comprobada el 14/12/2026 con la documentación oficial y una medición real):
  POST {base_url}/{model_name}:generateContent   cabecera x-goog-api-key (la clave nunca va en la URL ni en el log)
  audio EN LÍNEA (inlineData, audio/wav en base64; una sola petición, sin subir el archivo antes)
  generationConfig.audioTranscriptionConfig = {mode: VERBATIM, languageCodes: [es-ES], customVocabulary: [pista]}
Cualquier fallo de Gemini hace caer ESA frase a Vosk: sin conexión, tiempo máximo, 400 API_KEY_INVALID (clave
rechazada), 429 RESOURCE_EXHAUSTED (límite), 5xx, respuesta ilegible, vacía o bloqueada. Log: «[oido] caida a Vosk: …».
"""

import base64
import json
import time
import asyncio
from typing import Optional, Tuple, List

import requests

from config.logger import setup_logging
from core.providers.asr import openai as _oido  # parche [oido] (data/asr_openai.py)

TAG = __name__
logger = setup_logging()

MODO = "VERBATIM"  # transcripción literal (SMART reescribe)
IDIOMAS = {"es": "es-ES"}  # el panel escribe «language: es»; Gemini pide BCP-47
BLOQUEOS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "OTHER", "LANGUAGE"}


def _idioma(v) -> Optional[str]:
    t = str(v or "").strip()
    return IDIOMAS.get(t.lower(), t) or None


def _error(cuerpo: str) -> dict:
    """El objeto «error» de Google ({code, message, status, details}); a veces viene dentro de una lista."""
    try:
        d = json.loads(cuerpo)
    except Exception:
        return {}
    if isinstance(d, list) and d and isinstance(d[0], dict):
        d = d[0]
    e = d.get("error") if isinstance(d, dict) else None
    return e if isinstance(e, dict) else {}


def _motivo(cod: int, cuerpo: str) -> str:
    """Motivo para el log y la caída (sin el cuerpo: nunca la clave)."""
    e = _error(cuerpo)
    razones = {str(x.get("reason") or "") for x in (e.get("details") or []) if isinstance(x, dict)}
    estado = str(e.get("status") or "")
    if "API_KEY_INVALID" in razones or (cod == 400 and "api key" in str(e.get("message") or "").lower()):
        return f"clave rechazada ({cod} API_KEY_INVALID)"
    if cod == 429 or estado == "RESOURCE_EXHAUSTED":
        return "límite de uso (429)"
    return _oido._motivo_http(cod)


def _texto(r) -> Tuple[Optional[str], Optional[str]]:
    """(texto, None) o (None, motivo de la caída)."""
    try:
        j = r.json()
    except Exception:
        return None, "respuesta ilegible del proveedor"
    if not isinstance(j, dict):
        return None, "respuesta ilegible del proveedor"
    bloqueo = (j.get("promptFeedback") or {}).get("blockReason") if isinstance(j.get("promptFeedback"), dict) else None
    if bloqueo:
        return None, f"respuesta bloqueada ({bloqueo})"
    cands = j.get("candidates")
    if not isinstance(cands, list) or not cands or not isinstance(cands[0], dict):
        return None, "respuesta vacía del proveedor"
    c = cands[0]
    fin = str(c.get("finishReason") or "")
    partes = (c.get("content") or {}).get("parts") if isinstance(c.get("content"), dict) else None
    textos = []
    for p in partes if isinstance(partes, list) else []:
        if not isinstance(p, dict):
            continue
        t = (p.get("audioTranscription") or {}).get("text") if isinstance(p.get("audioTranscription"), dict) else None
        t = t if isinstance(t, str) else p.get("text")  # cada parte trae los dos: se usa uno
        if isinstance(t, str) and t.strip():
            textos.append(t.strip())
    if fin in BLOQUEOS and not textos:
        return None, f"respuesta bloqueada ({fin})"
    if not textos:
        return None, "respuesta vacía del proveedor"
    return " ".join(textos), None


class ASRProvider(_oido.ASRProvider):
    def __init__(self, config: dict, delete_audio_file: bool):
        super().__init__(config, delete_audio_file)  # clave, URL, modelo, idioma, caída, tiempo y pista del parche [oido]
        self.idioma = _idioma(self.language)

    def cuerpo(self, wav: bytes) -> str:
        conf = {"mode": MODO}
        if self.idioma:
            conf["languageCodes"] = [self.idioma]
        if self.pista:
            conf["customVocabulary"] = [self.pista]
        return json.dumps({"contents": [{"role": "user", "parts": [
                               {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav).decode("ascii")}}]}],
                           "generationConfig": {"audioTranscriptionConfig": conf}})

    def _enviar_gemini(self, cuerpo: str):  # en un hilo, con el tiempo máximo del parche [oido]
        url = f"{str(self.api_url or '').rstrip('/')}/{self.model}:generateContent"
        return requests.post(url, data=cuerpo.encode("utf-8"),
                             headers={"x-goog-api-key": str(self.api_key or ""), "Content-Type": "application/json"},
                             timeout=(_oido.TIEMPO_CONEXION_S, self.tiempo_respuesta))

    async def speech_to_text(self, opus_data: List[bytes], session_id: str, artifacts=None) -> Tuple[Optional[str], Optional[str]]:
        file_path = None
        try:
            if artifacts is None:
                return "", None
            file_path = artifacts.file_path
            try:
                with open(file_path, "rb") as f:
                    wav = f.read()
            except Exception:
                return await self._caida("no se pudo leer el audio", artifacts, file_path)
            cuerpo = self.cuerpo(wav)
            t0 = time.time()
            try:
                r = await asyncio.to_thread(self._enviar_gemini, cuerpo)
            except requests.exceptions.ConnectTimeout:
                return await self._caida(f"sin conexión (no responde en {_oido.TIEMPO_CONEXION_S} s)", artifacts, file_path)
            except requests.exceptions.Timeout:
                return await self._caida(f"tiempo máximo ({_oido._s(self.tiempo_respuesta)} s)", artifacts, file_path)
            except requests.exceptions.ConnectionError:
                return await self._caida("sin conexión", artifacts, file_path)
            except requests.exceptions.RequestException:
                return await self._caida("fallo de red", artifacts, file_path)
            if r.status_code != 200:
                return await self._caida(_motivo(r.status_code, r.text), artifacts, file_path)
            texto, motivo = _texto(r)
            if texto is None:
                return await self._caida(motivo, artifacts, file_path)
            logger.bind(tag=TAG).info(f"[oido-gemini] transcrito en {time.time() - t0:.2f} s")
            return texto, file_path
        except Exception as e:
            logger.bind(tag=TAG).error(f"[oido-gemini] fallo inesperado ({type(e).__name__})")
            return "", None
