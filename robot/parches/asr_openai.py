import time
import os
import json  # [oido]
import threading  # [oido]
import asyncio  # [oido]
from config.logger import setup_logging
from typing import Optional, Tuple, List
from core.providers.asr.dto.dto import InterfaceType
from core.providers.asr.base import ASRProviderBase

import requests

TAG = __name__
logger = setup_logging()

# [oido] Panel Latiddo 11/12/2026 (original: data/asr_openai.py.orig). Cinco cambios, nada más:
#  1) idioma fijo: si el bloque trae «language» (el panel escribe «es»), se envía al proveedor para que
#     no adivine otro idioma. gpt-transcribe (OpenAI) usa el campo «languages[]» en vez de «language».
#  2) tiempo máximo: sin él, una red colgada dejaba al robot esperando para siempre. Respuesta: 8 s por defecto
#     (11/12: antes 20 s); se puede cambiar con «tiempo_maximo_s: N» en el bloque ASR (entre 2 y 30 s).
#  3) la petición corre en un hilo (asyncio.to_thread): antes bloqueaba el bucle del servidor mientras esperaba.
#  4) caída a Vosk: si la nube falla (sin conexión, tiempo máximo, 429, clave rechazada, 5xx, respuesta rara),
#     ESA MISMA frase se transcribe con Vosk local y la conversación sigue. «caida_vosk: false» en el bloque la
#     apaga (sin la línea: encendida). El modelo Vosk se carga UNA vez por proceso al arrancar (precargado; el
#     proveedor de nube se crea por conexión y todas comparten el mismo modelo). Log: «[oido] caida a Vosk: <motivo>».
#  5) pista (14/12/2026): se envía «prompt: Latiddo» para que Whisper / GPT Transcribe escriban bien el nombre del
#     robot. «pista: <texto>» en el bloque la cambia y «pista: ""» la quita (sin la línea: Latiddo). El proveedor
#     de Gemini (asr_gemini.py, [oido-gemini]) usa la misma pista como vocabulario propio.
TIEMPO_CONEXION_S = 5   # [oido]
TIEMPO_RESPUESTA_S = 8   # [oido] por defecto; «tiempo_maximo_s» en el bloque lo cambia
TIEMPO_MIN_S, TIEMPO_MAX_S = 2, 30  # [oido] límites de «tiempo_maximo_s»
MODELOS_LANGUAGES = {"gpt-transcribe"}  # [oido] modelos que usan «languages[]»
PISTA_DEF = "Latiddo"  # [oido] pista por defecto (nombre del robot)
PISTA_MAX = 200  # [oido] caracteres como mucho (Whisper admite 224 tokens)
CAIDA_MODELO_DEF = "models/vosk/vosk-model-small-es-0.42"  # [oido] el mismo que usa VoskASR
_VOSK = {"modelo": None, "ruta": None, "no_disponible": None}  # [oido] compartido por todas las conexiones
_VOSK_CERROJO = threading.Lock()  # [oido]


def _si(v) -> bool:  # [oido] «caida_vosk»: sin valor = encendida
    if v is None:
        return True
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("false", "no", "0", "off", "")


def _vosk_modelo(ruta: str):  # [oido] carga única (con cerrojo); None si no se puede
    with _VOSK_CERROJO:
        if _VOSK["modelo"] is not None and _VOSK["ruta"] == ruta:
            return _VOSK["modelo"]
        if _VOSK["no_disponible"] == ruta:
            return None
        if not os.path.isdir(ruta):
            _VOSK["no_disponible"] = ruta
            logger.bind(tag=TAG).warning(f"[oido] caída a Vosk no disponible: no está el modelo {ruta}")
            return None
        try:
            import vosk
            t0 = time.time()
            m = vosk.Model(ruta)
        except Exception as e:
            _VOSK["no_disponible"] = ruta
            logger.bind(tag=TAG).warning(f"[oido] caída a Vosk no disponible: no se pudo cargar {ruta} ({type(e).__name__})")
            return None
        _VOSK.update(modelo=m, ruta=ruta, no_disponible=None)
        logger.bind(tag=TAG).info(f"[oido] Vosk precargado para la caída ({ruta}, {time.time() - t0:.2f} s)")
        return m


def _vosk_texto(modelo, pcm: bytes) -> str:  # [oido] igual que VoskASR (16 kHz, trozos de 2000 bytes)
    import vosk
    rec = vosk.KaldiRecognizer(modelo, 16000)  # un reconocedor por frase: el modelo se comparte sin riesgo
    partes = []
    for i in range(0, len(pcm), 2000):
        if rec.AcceptWaveform(pcm[i:i + 2000]):
            partes.append(json.loads(rec.Result()).get("text", ""))
    partes.append(json.loads(rec.FinalResult()).get("text", ""))
    return " ".join(p for p in partes if p).strip()


def _pista(v) -> Optional[str]:  # [oido] «pista» del bloque: sin valor = Latiddo; vacía = ninguna
    if v is None:
        return PISTA_DEF
    t = " ".join(str(v).split())[:PISTA_MAX]
    return t or None


def _tiempo(v) -> float:  # [oido] «tiempo_maximo_s» del bloque; sin valor o inválido: TIEMPO_RESPUESTA_S
    if v is None or isinstance(v, bool):
        return TIEMPO_RESPUESTA_S
    try:
        t = float(str(v).strip().lower().rstrip("s").strip())
    except ValueError:
        logger.bind(tag=TAG).warning(f"[oido] tiempo_maximo_s no válido; uso {TIEMPO_RESPUESTA_S} s")
        return TIEMPO_RESPUESTA_S
    if t != t:  # NaN
        return TIEMPO_RESPUESTA_S
    return min(max(t, TIEMPO_MIN_S), TIEMPO_MAX_S)


def _s(t: float) -> str:  # [oido] «8» / «2.5» para el log
    return f"{t:g}"


def _motivo_http(cod: int) -> str:  # [oido] sin el cuerpo de la respuesta (nunca la clave)
    if cod == 429:
        return "límite de uso (429)"
    if cod in (401, 403):
        return f"clave rechazada ({cod})"
    if cod >= 500:
        return f"fallo del proveedor ({cod})"
    return f"respuesta {cod} del proveedor"


class ASRProvider(ASRProviderBase):
    def __init__(self, config: dict, delete_audio_file: bool):
        self.interface_type = InterfaceType.NON_STREAM
        self.api_key = config.get("api_key")
        self.api_url = config.get("base_url")
        self.model = config.get("model_name")
        self.output_dir = config.get("output_dir")
        self.delete_audio_file = delete_audio_file
        self.language = str(config.get("language") or "").strip() or None  # [oido]
        self.caida_vosk = _si(config.get("caida_vosk"))  # [oido]
        self.ruta_vosk = str(config.get("caida_vosk_modelo") or CAIDA_MODELO_DEF)  # [oido]
        self.tiempo_respuesta = _tiempo(config.get("tiempo_maximo_s"))  # [oido]
        self.pista = _pista(config.get("pista"))  # [oido]
        if self.caida_vosk:  # [oido] precarga: la primera instancia (al arrancar) carga; las demás la reutilizan
            _vosk_modelo(self.ruta_vosk)

        os.makedirs(self.output_dir, exist_ok=True)

    def requires_file(self) -> bool:
        return True

    def _enviar(self, file_path, data, headers):  # [oido] en un hilo, con tiempo máximo
        with open(file_path, "rb") as audio_file:  # 使用with语句确保文件关闭
            return requests.post(self.api_url, files={"file": audio_file}, data=data, headers=headers,
                                 timeout=(TIEMPO_CONEXION_S, self.tiempo_respuesta))

    async def _caida(self, motivo: str, artifacts, file_path) -> Tuple[Optional[str], Optional[str]]:  # [oido]
        if not self.caida_vosk:
            logger.bind(tag=TAG).warning(f"[oido] la nube ha fallado ({motivo}) y la caída a Vosk está apagada: esa frase no se ha oído")
            return "", None
        modelo = _vosk_modelo(self.ruta_vosk)
        if modelo is None or not artifacts or not artifacts.pcm_bytes:
            logger.bind(tag=TAG).warning(f"[oido] la nube ha fallado ({motivo}) y Vosk no está disponible: esa frase no se ha oído")
            return "", None
        logger.bind(tag=TAG).warning(f"[oido] caida a Vosk: {motivo}")
        try:
            t0 = time.time()
            texto = await asyncio.to_thread(_vosk_texto, modelo, artifacts.pcm_bytes)
            logger.bind(tag=TAG).info(f"[oido] Vosk ha transcrito la frase en {time.time() - t0:.2f} s")
            return texto, file_path
        except Exception as e:
            logger.bind(tag=TAG).warning(f"[oido] Vosk tampoco ha podido transcribir la frase ({type(e).__name__})")
            return "", None

    async def speech_to_text(self, opus_data: List[bytes], session_id: str, artifacts=None) -> Tuple[Optional[str], Optional[str]]:
        file_path = None
        try:
            if artifacts is None:
                return "", None
            file_path = artifacts.file_path

            logger.bind(tag=TAG).info(f"file path: {file_path}")
            headers = {
                "Authorization": f"Bearer {self.api_key}",
            }

            # 使用data参数传递模型名称
            data = {
                "model": self.model
            }
            if self.language:  # [oido] idioma fijo
                data["languages[]" if self.model in MODELOS_LANGUAGES else "language"] = self.language
            if self.pista:  # [oido] nombre del robot bien escrito
                data["prompt"] = self.pista

            start_time = time.time()
            try:  # [oido] cada fallo de la nube tiene su motivo (para el log y la caída a Vosk)
                response = await asyncio.to_thread(self._enviar, file_path, data, headers)
            except requests.exceptions.ConnectTimeout:
                return await self._caida(f"sin conexión (no responde en {TIEMPO_CONEXION_S} s)", artifacts, file_path)
            except requests.exceptions.Timeout:
                return await self._caida(f"tiempo máximo ({_s(self.tiempo_respuesta)} s)", artifacts, file_path)
            except requests.exceptions.ConnectionError:
                return await self._caida("sin conexión", artifacts, file_path)
            except requests.exceptions.RequestException:
                return await self._caida("fallo de red", artifacts, file_path)
            logger.bind(tag=TAG).debug(
                f"语音识别耗时: {time.time() - start_time:.3f}s | 结果: {response.text}"
            )

            if response.status_code == 200:
                try:  # [oido]
                    text = response.json().get("text", "")
                except Exception:
                    text = None
                if not isinstance(text, str):
                    return await self._caida("respuesta ilegible del proveedor", artifacts, file_path)
                return text, file_path
            return await self._caida(_motivo_http(response.status_code), artifacts, file_path)  # [oido]

        except Exception as e:
            logger.bind(tag=TAG).error(f"语音识别失败: {e}")
            return "", None
