"""Latiddo · aplicador (contenedor INTERNO, sin puerto publicado).

Es el UNICO componente con privilegios:
  - data/ de produccion en lectura-escritura (solo escribe .config.yaml y sus backups)
  - socket de Docker

SEGURIDAD — el socket de Docker equivale a root en el host. Este codigo lo usa
EXCLUSIVAMENTE para estas 3 llamadas a la API de Docker, siempre sobre el nombre
fijo CONTENEDOR (constante, no viene nunca de la peticion):
    GET  /containers/xiaozhi-esp32-server/json      (estado)
    POST /containers/xiaozhi-esp32-server/restart   (reinicio)
    GET  /containers/xiaozhi-esp32-server/logs      (log para verificar)
No hay ninguna otra ruta, ni exec, ni create, ni otros contenedores.
Solo acepta peticiones con el token interno compartido con la web.
Sin internet propio (red interna): la validacion de claves de LLM la hace la web ANTES.

CLAVES DE LLM — /aplicar-cerebro recibe, como mucho, una clave nueva tecleada por el usuario.
Nunca se devuelve ni se registra: todo texto de respuesta pasa por cerebro.tapar().
Igual con la clave de Mem0 en /aplicar-memoria.

MEMORIA LOCAL — /memoria/borrar borra SOLO data/.memory.yaml (ruta fija) y solo con el robot
libre (sin conexion abierta y >=60 s sin actividad ni desconexion, segun su log). Sin Docker
mas alla de las 3 llamadas de arriba (el estado del parche sale de GET json -> Mounts).

ESCUCHA (VAD) — /aplicar-vad recibe SOLO el nombre de un perfil de la lista blanca (app/vad.py) y
cambia 3 lineas de VAD.SileroVAD con el mismo pipeline; tras verificar, relee los valores del archivo.

MUSICA (Focus) — /aplicar-musica recibe SOLO {encendida, estilo, max_minutos, emisoras?} (lista blanca en app/musica.py):
entran o salen las 2 funciones de Intent.function_call.functions y cambian plugins.musica_foco.estilo_defecto y
.max_minutos con el mismo pipeline y, si llegan emisoras (una URL http/https por estilo, ya leidas 2 s en la web),
plugins.musica_foco.urls y .estilos; tras verificar, relee el archivo. Sin emisoras, las URL no se tocan.
/musica/estado dice si el plugin y el parche [focus] estan montados (GET json -> Mounts, la misma llamada).

COPIAS — cada guardado deja .config.yaml.bak_panel_AAAAMMDD-HHMMSS en 600 (llevan claves). Rotacion: se conservan
las CONSERVAR_BAK mas recientes (por el sello del nombre) y se borran las demas; solo nombres EXACTOS y ficheros
normales (nunca enlaces ni carpetas); la recien creada nunca se borra. Un fallo al rotar no para el guardado.

OIDO (ASR) — /aplicar-oido recibe {modo local|nube, proveedor, modelo, clave nueva|None, misma_clave, caida_vosk}. Lista
blanca en app/oido.py: cambia selected_module.ASR y, en Nube, model_name/api_key/language («es»)/caida_vosk del bloque del
catalogo (URL fija). Volver a Local NO toca el bloque de nube: su clave sigue guardada para la proxima vez.
«misma_clave» = copiar aqui la clave del Cerebro del mismo proveedor (LLM.<bloque>.api_key): no viaja por la red.
Nube SOLO si el parche [oido] (data/asr_openai.py, idioma fijo) esta montado en el robot (GET json -> Mounts).
/oido/estado dice si lo esta y cuantas «[oido] caida a Vosk» hay hoy en el log (GET logs). La clave nunca se devuelve.

HISTORIAL — junto a cada copia se escribe .config.yaml.bak_panel_<sello>.json (600) con fecha, tarjeta, resultado y
un resumen en español de lo que cambió ese guardado (app/historial.py; nunca claves). La rotacion borra el metadato
con su copia y los metadatos huerfanos. GET /historial lista las copias (sin claves). POST /restaurar recibe SOLO el
NOMBRE de una copia (nombre exacto, fichero normal de data/) y la escribe con el mismo pipeline; antes: YAML valido,
robot libre (como /memoria/borrar), plugin de musica montado si la copia la enciende, y si la copia trae claves de API
distintas de las actuales hace falta confirmar_claves=true (se dice DONDE, nunca el valor). Restaurar deja a su vez
una copia: tambien se puede deshacer.

CONTRASEÑA DEL PANEL (12/12/2026) — POST /clave-panel recibe SOLO la huella PBKDF2 ya calculada por la web (la misma
que setup.sh; nunca la contraseña) y la escribe en data/.clave_panel (640: la web la lee por el grupo; atómico). La web
la usa desde la siguiente petición, sin reiniciar nada; .env no se toca. Deja en el historial el evento «Contraseña del
panel cambiada» (sin la huella). No toca el robot ni .config.yaml. setup.sh --nueva-clave-panel borra el archivo.

HARDWARE — la GPU se detecta mirando si existen /dev/nvidia* en el /dev del HOST,
montado en solo lectura en /host-dev (sin llamar a la API de Docker).
"""

import argparse
import datetime
import hmac
import os
import re
import shutil
import struct
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import cerebro
from app import clave_panel
from app import historial
from app import memoria
from app import musica
from app import oido
from app import ollama
from app import quitar_clave
from app import vad
from app.edicion import ErrorEdicion, preparar

# ---- constantes de seguridad (no parametrizables desde fuera) ---------------
CONTENEDOR = "xiaozhi-esp32-server"
_DOCKER_SOCKET = "/var/run/docker.sock"
_RUTA_JSON = f"/containers/{CONTENEDOR}/json"
_RUTA_RESTART = f"/containers/{CONTENEDOR}/restart"
_RUTA_LOGS = f"/containers/{CONTENEDOR}/logs"

DATA = Path(os.environ.get("LATIDDO_DATA", "/srv/xiaozhi-data"))
CONFIG = DATA / ".config.yaml"
TOKEN = os.environ.get("LATIDDO_TOKEN_APLICADOR", "")

LISTO_RE = re.compile(r"Websocket地址是")
ERROR_RE = re.compile(r"error|traceback|exception", re.I)
ACTIVIDAD_RE = re.compile(r"识别文本|语音生成成功|大模型收到用户消息")
CONEXION_ABRE_RE = re.compile(r"conn - Headers")
CONEXION_CIERRA_RE = re.compile(r"客户端断开连接")
# [9] el dispositivo pregunta a la OTA al arrancar y abre el websocket al hablar: cualquiera de las dos = «se conectó»
ROBOT_CONECTA_RE = re.compile(r"OTA请求设备ID|conn - Headers")
VENTANA_CONEXION_S = 7 * 86400
LIBRE_S = 60  # s sin actividad ni desconexion para poder borrar la memoria
MEM_DESTINO = "/opt/xiaozhi-esp32-server/core/providers/memory/mem_local_short/mem_local_short.py"
MUSICA_DESTINO = "/opt/xiaozhi-esp32-server/plugins_func/functions/musica_foco.py"  # plugin [focus]
TTS_DESTINO = "/opt/xiaozhi-esp32-server/core/providers/tts/base.py"              # parche [ttsfix]+[focus]
BAK_PANEL_RE = re.compile(r"^\.config\.yaml\.bak_panel_\d{8}-\d{6}$")
# [12] copias donde se tacha una clave quitada: las del Historial y las de setup.sh (nunca otras)
BAK_TACHAR_RE = re.compile(r"^\.config\.yaml\.bak_(panel|setup)_\d{8}-\d{6}$")
SIN_CEREBRO_DESTINO = "/opt/xiaozhi-esp32-server/core/providers/llm/sin_cerebro"  # proveedor [sin_cerebro]
CONSERVAR_BAK = 10        # copias .bak_panel_* que se conservan
TIEMPO_VERIFICACION = 60  # s maximos para que arranque sano
MARGEN_TRAS_LISTO = 4     # s extra tras «listo» para que aflore cualquier error

HOST_DEV = Path(os.environ.get("LATIDDO_HOST_DEV", "/host-dev"))

_cerrojo = threading.Lock()


def detectar_gpu() -> dict:
    if not HOST_DEV.is_dir():
        return {"gpu": None, "detalle": "no se puede comprobar (/dev del host no montado)"}
    nv = sorted(p.name for p in HOST_DEV.glob("nvidia*"))
    if any(re.fullmatch(r"nvidia\d+", n) for n in nv):
        return {"gpu": True, "detalle": "GPU NVIDIA detectada (" + ", ".join(n for n in nv if re.fullmatch(r"nvidia\d+", n)) + ")"}
    return {"gpu": False, "detalle": "no hay GPU NVIDIA (sin /dev/nvidia*)"}
app = FastAPI(title="Latiddo aplicador", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def _peticion_invalida(request: Request, exc: RequestValidationError):
    # La respuesta 422 por defecto de FastAPI REPITE lo enviado (podria ser una clave): no se devuelve nada de eso.
    return JSONResponse({"ok": False, "error": "Petición no válida."}, status_code=422)


# --------------------------------------------------------------------------- Docker (3 llamadas)

def _docker() -> httpx.Client:
    return httpx.Client(transport=httpx.HTTPTransport(uds=_DOCKER_SOCKET), base_url="http://docker", timeout=40)


def docker_estado() -> dict:
    with _docker() as c:
        r = c.get(_RUTA_JSON)
        r.raise_for_status()
        s = r.json()["State"]
        return {"estado": s.get("Status"), "corriendo": bool(s.get("Running")),
                "iniciado": s.get("StartedAt"), "reinicios": r.json().get("RestartCount", 0)}


def docker_montajes() -> list:
    """Destinos de los montajes del contenedor (misma llamada GET json que docker_estado)."""
    with _docker() as c:
        r = c.get(_RUTA_JSON)
        r.raise_for_status()
        return [str(m.get("Destination", "")) for m in (r.json().get("Mounts") or [])]


def docker_reiniciar() -> None:
    with _docker() as c:
        r = c.post(_RUTA_RESTART, params={"t": 10})
        if r.status_code != 204:
            raise RuntimeError(f"Docker respondio {r.status_code} al reiniciar")


def docker_log(desde_unix: float) -> list:
    """Lineas de log (stdout+stderr) desde un instante. Demultiplexa (Tty=false)."""
    with _docker() as c:
        r = c.get(_RUTA_LOGS, params={"stdout": 1, "stderr": 1, "since": int(desde_unix), "timestamps": 1})
        r.raise_for_status()
        raw = r.content
    out, i = [], 0
    while i + 8 <= len(raw):
        _, n = struct.unpack(">B3xI", raw[i:i + 8])
        out.append(raw[i + 8:i + 8 + n].decode("utf-8", "replace"))
        i += 8 + n
    return "".join(out).splitlines()


def _ts_linea(linea: str):
    try:
        ts = linea.split(" ", 1)[0]
        return datetime.datetime.fromisoformat(ts[:26].rstrip("Z") + "+00:00").timestamp()
    except ValueError:
        return None


def segundos_desde_actividad(ventana=600):
    ultimo = None
    for l in docker_log(time.time() - ventana):
        if ACTIVIDAD_RE.search(l):
            ultimo = _ts_linea(l) or ultimo
    return None if ultimo is None else int(time.time() - ultimo)


def estado_conexion(ventana=3 * 86400) -> dict:
    """¿Hay una conversacion abierta? Lo dice el log del arranque ACTUAL (apertura vs desconexion)."""
    st = docker_estado()
    inicio = _ts_linea((st.get("iniciado") or "") + " ") or (time.time() - ventana)
    ahora = time.time()
    abre = cierra = actividad = None
    for l in docker_log(max(inicio, ahora - ventana)):
        ts = _ts_linea(l)
        if ts is None:
            continue
        if CONEXION_ABRE_RE.search(l):
            abre = ts
        if CONEXION_CIERRA_RE.search(l):
            cierra = ts
        if ACTIVIDAD_RE.search(l) or CONEXION_ABRE_RE.search(l) or CONEXION_CIERRA_RE.search(l):
            actividad = ts
    abierta = abre is not None and (cierra is None or abre > cierra)
    quieto = None if actividad is None else int(ahora - actividad)
    return {"abierta": abierta, "segundos_quieto": quieto,
            "libre": (not abierta) and (quieto is None or quieto >= LIBRE_S)}


def ultima_conexion(lineas=None, ahora=None) -> dict:
    """[9] ¿Se ha conectado algún robot? Del log del robot (7 días como mucho) SOLO se usan las horas: nunca el
    identificador del dispositivo. {"conectado_ahora", "segundos" desde la última conexión o None, "ventana_dias"}."""
    ahora = time.time() if ahora is None else ahora
    if lineas is None:
        lineas = docker_log(ahora - VENTANA_CONEXION_S)
    ultima = abre = cierra = None
    for l in lineas:
        ts = _ts_linea(l)
        if ts is None:
            continue
        if ROBOT_CONECTA_RE.search(l):
            ultima = ts
        if CONEXION_ABRE_RE.search(l):
            abre = ts
        if CONEXION_CIERRA_RE.search(l):
            cierra = ts
    return {"conectado_ahora": abre is not None and (cierra is None or abre > cierra),
            "segundos": None if ultima is None else max(0, int(ahora - ultima)),
            "ventana_dias": VENTANA_CONEXION_S // 86400}


def borrar_memoria() -> dict:
    """Borra data/.memory.yaml (y nada mas). Sin backup: borrar es borrar. Solo con el robot libre."""
    if not _cerrojo.acquire(blocking=False):
        return {"ok": False, "detalle": "hay un guardado en curso; inténtalo en un momento"}
    try:
        archivo = DATA / memoria.ARCHIVO_MEMORIA  # ruta FIJA: no viene de la peticion
        try:
            ec = estado_conexion()
        except Exception as exc:
            return {"ok": False, "detalle": f"no se puede comprobar si el robot está libre ({type(exc).__name__}); no se borra"}
        if ec["abierta"]:
            return {"ok": False, "detalle": "hay una conversación abierta: al cerrarla el robot reescribiría la memoria. "
                                            "Espera a que termine (y 60 s más) y vuelve a intentarlo."}
        if not ec["libre"]:
            return {"ok": False, "detalle": f"el robot ha tenido actividad hace {ec['segundos_quieto']} s; "
                                            f"espera a {LIBRE_S} s sin actividad (puede estar guardando la memoria)."}
        if not archivo.exists():
            return {"ok": True, "detalle": "no había memoria guardada"}
        archivo.unlink()
        return {"ok": True, "detalle": f"memoria local borrada ({memoria.ARCHIVO_MEMORIA}); la próxima conversación empieza sin recuerdos"}
    finally:
        _cerrojo.release()


# --------------------------------------------------------------------------- pipeline

def rotar_backups(nuevo: Path | None = None, conservar: int = CONSERVAR_BAK) -> dict:
    """Deja en 600 las `conservar` copias .bak_panel_* mas recientes (y sus metadatos) y borra las demas con su
    metadato; tambien los metadatos huerfanos. `nuevo` nunca se borra."""
    copias = sorted((p for p in DATA.iterdir() if BAK_PANEL_RE.match(p.name) and not p.is_symlink() and p.is_file()),
                    key=lambda p: p.name, reverse=True)  # el sello AAAAMMDD-HHMMSS ordena por fecha
    quedan = set(copias[:conservar]) | ({nuevo} if nuevo else set())
    borradas = []
    for p in copias:
        meta = historial.ruta_meta(p)
        if p in quedan:
            os.chmod(p, 0o600)
            if meta.is_file() and not meta.is_symlink():
                os.chmod(meta, 0o600)
        else:
            p.unlink()
            borradas.append(p.name)
            if meta.is_file() and not meta.is_symlink():
                meta.unlink()
    vivas = {p.name for p in quedan}
    huerfanos = 0
    for m in DATA.iterdir():
        if historial.META_RE.match(m.name) and m.is_file() and not m.is_symlink() and m.name[:-5] not in vivas:
            m.unlink()
            huerfanos += 1
    return {"conservadas": len([p for p in copias if p in quedan]), "borradas": borradas, "metadatos_huerfanos": huerfanos}


def _escribir_atomico(destino: Path, texto: str) -> None:
    modo = destino.stat().st_mode & 0o777
    tmp = destino.with_name(destino.name + ".tmp_panel")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(texto)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, modo)
    os.replace(tmp, destino)


def verificar(iniciado_antes: str, t0: float) -> dict:
    """Espera a que el contenedor arranque sano tras el reinicio."""
    limite = time.time() + TIEMPO_VERIFICACION
    listo_en = None
    while time.time() < limite:
        time.sleep(2)
        st = docker_estado()
        if not st["corriendo"] or st["iniciado"] == iniciado_antes:
            continue
        # solo lineas del arranque NUEVO (no las del apagado anterior)
        arranque = _ts_linea(st["iniciado"] + " ") or t0
        lineas = [l for l in docker_log(t0 - 1) if (_ts_linea(l) or 0) >= arranque - 0.5]
        errores = [l for l in lineas if ERROR_RE.search(l)]
        if errores:
            return {"ok": False, "detalle": f"{len(errores)} linea(s) de error en el log", "errores": errores[-3:], "estado": st}
        if any(LISTO_RE.search(l) for l in lineas):
            if listo_en is None:
                listo_en = time.time()
            elif time.time() - listo_en >= MARGEN_TRAS_LISTO:
                return {"ok": True, "detalle": "arrancado, websocket listo y 0 errores en el log", "estado": st}
    return {"ok": False, "detalle": f"no arranco sano en {TIEMPO_VERIFICACION} s", "estado": docker_estado()}


def aplicar(prompt, ciudad, velocidad, motor, voz, simular_fallo_verificacion=False) -> dict:
    """Personalidad, ciudad y voz (pieza 2-4)."""
    return _pipeline(lambda viejo: preparar(viejo, prompt, ciudad, velocidad, motor, voz),
                     simular_fallo_verificacion=simular_fallo_verificacion, tarjeta="Personalidad y voz")


def aplicar_cerebro(proveedor, modelo, clave=None, simular_fallo_verificacion=False, url=None) -> dict:
    """Cerebro (LLM). La clave (si viene) nunca aparece en la respuesta: todo pasa por tapar().
    [8] proveedor "ollama": sin clave; `url` (de casa, la valida ollama.normalizar_url) y el modelo."""
    if proveedor == "ollama":
        try:
            todas = list(historial.secretos(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}).values())
        except Exception:
            todas = []
        res = _pipeline(lambda v: ollama.preparar(v, url, modelo), simular_fallo_verificacion=simular_fallo_verificacion,
                        tarjeta="Cerebro")
        return _tapar_todo(res, *todas)
    try:
        viejo = CONFIG.read_text(encoding="utf-8")
        anterior = cerebro.clave_guardada(yaml.safe_load(viejo) or {}, str(proveedor)) if isinstance(proveedor, str) else None
    except Exception:
        anterior = None
    res = _pipeline(lambda v: cerebro.preparar(v, proveedor, modelo, clave),
                    simular_fallo_verificacion=simular_fallo_verificacion, tarjeta="Cerebro")
    return _tapar_todo(res, clave, anterior)


def aplicar_memoria(modo, clave=None, simular_fallo_verificacion=False) -> dict:
    """Memoria (Off/Local/Nube). La clave de Mem0 (si viene) nunca aparece en la respuesta."""
    try:
        anterior = memoria.clave_guardada(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {})
    except Exception:
        anterior = None
    res = _pipeline(lambda v: memoria.preparar(v, modo, clave), simular_fallo_verificacion=simular_fallo_verificacion,
                    tarjeta="Memoria")
    return _tapar_todo(res, clave, anterior)


def aplicar_vad(perfil, simular_fallo_verificacion=False) -> dict:
    """Escucha (VAD): uno de los 3 perfiles de la lista blanca. Tras verificar, relee los 3 valores del archivo."""
    res = _pipeline(lambda v: vad.preparar(v, perfil), simular_fallo_verificacion=simular_fallo_verificacion,
                    tarjeta="Escucha")
    if res.get("ok"):
        try:
            leido = vad.leer_vad(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {})
            ok = leido["perfil"] == vad.normalizar(perfil)
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": ok,
                                 "detalle": f"en el archivo: {leido['texto']}" + ("" if ok else " (no coinciden con el perfil)")})
            res["ok"] = ok
        except Exception as exc:
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": False, "detalle": f"no se pudo releer ({type(exc).__name__})"})
            res["ok"] = False
    return res


def aplicar_musica(encendida, estilo, max_minutos, emisoras=None, simular_fallo_verificacion=False) -> dict:
    """Musica (Focus): interruptor, estilo por defecto, corte y (si se piden) las emisoras, una URL por estilo.
    Tras verificar, relee los valores del archivo."""
    res = _pipeline(lambda v: musica.preparar(v, encendida, estilo, max_minutos, emisoras),
                    simular_fallo_verificacion=simular_fallo_verificacion, tarjeta="Música")
    if res.get("ok"):
        try:
            pedido = musica.normalizar(encendida, estilo, max_minutos)
            cfg_leido = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
            leido = musica.leer_musica(cfg_leido)
            ok = (leido["encendida"], leido["estilo"], leido["max_minutos"]) == pedido and not leido["parcial"]
            n_emi = len(leido["emisoras"])
            if emisoras is not None:
                ok = ok and musica.emisoras_iguales(cfg_leido, musica.normalizar_emisoras(emisoras))
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": ok, "detalle":
                                 f"en el archivo: {'encendida' if leido['encendida'] else 'apagada'}, {leido['estilo']}, "
                                 f"{leido['max_minutos']} min, {n_emi} {'estilo' if n_emi == 1 else 'estilos'} con emisora"
                                 + ("" if ok else " (no coinciden con lo pedido)")})
            res["ok"] = ok
        except Exception as exc:
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": False, "detalle": f"no se pudo releer ({type(exc).__name__})"})
            res["ok"] = False
    return res


def aplicar_oido(modo, proveedor=None, modelo=None, clave=None, misma_clave=False, simular_fallo_verificacion=False,
                 caida_vosk=True) -> dict:
    """Oido (ASR): Local (Vosk) o Nube. Nube solo con lo que necesita su proveedor montado (parche [oido]; Gemini,
    ademas, [oido-gemini]). La clave nunca sale."""
    try:
        cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
        claves = [oido.clave_guardada(cfg, p) for p in oido.PROVEEDORES] + [oido.clave_cerebro(cfg, p) for p in oido.PROVEEDORES]
    except Exception:
        claves = []
    claves = [clave] + [c for c in claves if c]
    if modo == "nube":
        paso = "0. Proveedor [oido-gemini]" if proveedor in oido.PROVEEDORES and oido.tipo_de(proveedor) == "gemini" else "0. Parche [oido]"
        try:
            montado = proveedor not in oido.PROVEEDORES or oido.montado(proveedor, docker_montajes())
        except Exception as exc:
            return _tapar_todo({"ok": False, "pasos": [{"paso": paso, "ok": False,
                                "detalle": f"no se ha podido comprobar si está montado ({type(exc).__name__}); no se ha guardado nada"}]}, *claves)
        if not montado:
            return _tapar_todo({"ok": False, "pasos": [{"paso": paso, "ok": False, "detalle":
                                oido.falta_montaje(proveedor) + ". No se ha guardado nada"}]}, *claves)
    res = _pipeline(lambda v: oido.preparar(v, modo, proveedor, modelo, clave, misma_clave, caida_vosk),
                    simular_fallo_verificacion=simular_fallo_verificacion, tarjeta="Oído")
    if res.get("ok"):
        try:
            leido = oido.leer_oido(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {})
            ok = leido["modo"] == modo and (modo == "local" or (leido["proveedor"], leido["modelo"]) == (proveedor, modelo))
            if modo == "nube":
                ok = (ok and leido["proveedores"][proveedor]["idioma"] == oido.IDIOMA
                      and leido["proveedores"][proveedor]["caida_vosk"] is caida_vosk)
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": ok, "detalle": f"en el archivo: {oido.nombre(leido)}"
                                 + (f", idioma {oido.IDIOMA}, caída a Vosk {'sí' if caida_vosk else 'no'}" if modo == "nube" else "")
                                 + ("" if ok else " (no coincide con lo pedido)")})
            res["ok"] = ok
        except Exception as exc:
            res["pasos"].append({"paso": "6. Comprobar valores", "ok": False, "detalle": f"no se pudo releer ({type(exc).__name__})"})
            res["ok"] = False
    return _tapar_todo(res, *claves)


def robot_libre() -> tuple[bool, str]:
    """Misma regla que /memoria/borrar: sin conversacion abierta y >= LIBRE_S s sin actividad."""
    try:
        ec = estado_conexion()
    except Exception as exc:
        return False, f"no se puede comprobar si el robot está libre ({type(exc).__name__})"
    if ec["abierta"]:
        return False, "hay una conversación abierta con el robot: espera a que termine (y 60 s más)"
    if not ec["libre"]:
        return False, f"el robot ha tenido actividad hace {ec['segundos_quieto']} s: espera a {LIBRE_S} s sin actividad"
    return True, "el robot está libre"


def restaurar(nombre, confirmar_claves=False) -> dict:
    """Vuelve a la version guardada en la copia `nombre` (solo el NOMBRE: nunca una ruta)."""
    pasos = []

    def no(paso_, detalle, **extra):
        pasos.append({"paso": paso_, "ok": False, "detalle": detalle})
        pasos.append({"paso": "Resultado", "ok": False, "detalle": "no se ha cambiado nada; el robot sigue como estaba"})
        return {"ok": False, "pasos": pasos, **extra}

    if not isinstance(nombre, str) or not BAK_PANEL_RE.match(nombre):
        return no("0. Copia", "nombre de copia no válido")
    copia = DATA / nombre
    if copia.is_symlink() or not copia.is_file() or copia.parent != DATA:
        return no("0. Copia", "esa copia ya no existe (puede haberla borrado la rotación)")
    try:
        texto = copia.read_text(encoding="utf-8")
        actual = CONFIG.read_text(encoding="utf-8")
    except OSError as exc:
        return no("0. Copia", f"no se puede leer ({type(exc).__name__})")
    cfg_c, cfg_a = historial._cargar(texto), historial._cargar(actual) or {}
    claves = list(historial.secretos(cfg_c or {}).values()) + list(historial.secretos(cfg_a).values())
    if cfg_c is not None and quitar_clave.marcadores(cfg_c):  # [12] copia con claves quitadas
        try:
            texto, faltan = quitar_clave.rellenar_marcadores(texto, cfg_a)
        except ErrorEdicion as exc:
            return historial.tapar_todo(no("0. Claves quitadas", str(exc)), *claves)
        if faltan:
            return historial.tapar_todo(no("0. Claves quitadas", "esa versión usaba una clave que se quitó: vuelve a ponerla en "
                                           + ", ".join(faltan) + " y restaura después", faltan_claves=faltan), *claves)
        cfg_c = historial._cargar(texto)

    def t(res):
        return historial.tapar_todo(res, *claves)

    if cfg_c is None or not isinstance(cfg_c.get("selected_module"), dict) or not isinstance(cfg_c.get("LLM"), dict):
        return t(no("0. Copia", "la copia no es una configuración válida del robot (YAML o secciones básicas)"))
    pasos.append({"paso": "0. Copia", "ok": True, "detalle": f"{nombre}: YAML válido"})
    if texto == actual:
        pasos.append({"paso": "0. Comparar", "ok": True, "detalle": "es igual que la configuración actual; no se guarda ni se reinicia"})
        return t({"ok": False, "sin_cambios": True, "pasos": pasos})
    libre, por_que = robot_libre()
    if not libre:
        return t(no("0. Robot libre", por_que, robot_ocupado=True))
    pasos.append({"paso": "0. Robot libre", "ok": True, "detalle": por_que})
    try:
        if musica.leer_musica(cfg_c)["encendida"] and MUSICA_DESTINO not in docker_montajes():
            return t(no("0. Música", "la copia enciende la música, pero el plugin musica_foco no está montado en el robot"))
    except Exception as exc:
        return t(no("0. Música", f"no se ha podido comprobar el plugin de música ({type(exc).__name__})"))
    try:
        llm_c = ((cfg_c.get("LLM") or {}).get((cfg_c.get("selected_module") or {}).get("LLM")) or {})
        if isinstance(llm_c, dict) and llm_c.get("type") == "sin_cerebro" and SIN_CEREBRO_DESTINO not in docker_montajes():
            return t(no("0. Cerebro", "la copia no tiene cerebro elegido, pero el proveedor sin_cerebro no está montado en el robot"))
    except Exception as exc:
        return t(no("0. Cerebro", f"no se ha podido comprobar el proveedor sin_cerebro ({type(exc).__name__})"))
    try:
        lo = oido.leer_oido(cfg_c)
        if lo["modo"] == "nube" and not oido.montado(lo["proveedor"], docker_montajes()):
            return t(no("0. Oído", "la copia usa el oído en la nube, pero " + ("el proveedor [oido-gemini] o el parche [oido]"
                        if oido.tipo_de(lo["proveedor"]) == "gemini" else "el parche [oido]") + " no está montado en el robot"))
    except Exception as exc:
        return t(no("0. Oído", f"no se ha podido comprobar el parche del oído ({type(exc).__name__})"))
    distintas = historial.claves_distintas(cfg_a, cfg_c)
    if distintas and not confirmar_claves:
        pasos.append({"paso": "0. Claves", "ok": False, "detalle": "la copia trae una clave de API distinta de la actual en: "
                      + ", ".join(distintas) + ". Confirma para seguir"})
        return t({"ok": False, "necesita_confirmacion": True, "claves": distintas, "pasos": pasos})
    if distintas:
        pasos.append({"paso": "0. Claves", "ok": True, "detalle": "confirmado: se recupera la clave guardada en la copia para " + ", ".join(distintas)})
    res = _pipeline(lambda viejo: texto, tarjeta="Historial", restaurada_de=nombre)
    res["pasos"] = pasos + (res.get("pasos") or [])
    return t(res)


def tachar_copias(clave: str) -> dict:
    """[12] Sustituye `clave` por el marcador en las copias .bak_panel_* y .bak_setup_* (modo 600, escritura atómica).
    Devuelve solo cuentas y nombres de copias: nunca la clave."""
    tachadas, fallidas = 0, []
    for p in sorted(DATA.iterdir()):
        if not BAK_TACHAR_RE.match(p.name) or p.is_symlink() or not p.is_file():
            continue
        try:
            texto = p.read_text(encoding="utf-8")
            if clave not in texto:
                continue
            nuevo, _ = quitar_clave.tachar(texto, clave)
            _escribir_atomico(p, nuevo)
            os.chmod(p, 0o600)
            tachadas += 1
        except Exception:
            fallidas.append(p.name)
    return {"tachadas": tachadas, "fallidas": fallidas}


def aplicar_quitar_clave(tarjeta, proveedor=None, simular_fallo_verificacion=False) -> dict:
    """[12] Quita la clave de un proveedor (Cerebro, Oído o Mem0). Si estaba en uso: Cerebro -> sin elegir,
    Oído -> Vosk, Memoria -> Off. Tras aplicarse, la tacha en las copias del Historial. Nunca devuelve la clave."""
    nombres = {"cerebro": "Cerebro", "oido": "Oído", "memoria": "Memoria"}
    if tarjeta not in nombres:
        return {"ok": False, "pasos": [{"paso": "1. Validar", "ok": False, "detalle": "esa tarjeta no tiene claves que quitar"}]}
    try:
        viejo = CONFIG.read_text(encoding="utf-8")
        cfg = yaml.safe_load(viejo) or {}
        ob = quitar_clave.objetivo(cfg, tarjeta, proveedor)
        clave = str(historial.secretos(cfg).get(ob["ruta_clave"]) or "").strip()
    except ErrorEdicion as exc:
        return {"ok": False, "pasos": [{"paso": "1. Validar", "ok": False, "detalle": str(exc)}]}
    except Exception as exc:
        return {"ok": False, "pasos": [{"paso": "1. Validar", "ok": False, "detalle": f"no se puede leer la configuración ({type(exc).__name__})"}]}
    todas = list(historial.secretos(cfg).values())
    if tarjeta == "cerebro" and ob["en_uso"]:
        try:
            montado = SIN_CEREBRO_DESTINO in docker_montajes()
        except Exception as exc:
            return _tapar_todo({"ok": False, "pasos": [{"paso": "1. Validar", "ok": False,
                                "detalle": f"no se ha podido comprobar el proveedor sin_cerebro ({type(exc).__name__})"}]}, *todas)
        if not montado:
            return _tapar_todo({"ok": False, "pasos": [{"paso": "1. Validar", "ok": False, "detalle":
                                "es el cerebro en uso y el robot no tiene montado el proveedor sin_cerebro: elige antes otro cerebro"}]}, *todas)
    res = _pipeline(lambda v: quitar_clave.preparar(v, tarjeta, proveedor)[0],
                    simular_fallo_verificacion=simular_fallo_verificacion, tarjeta=nombres[tarjeta])
    if res.get("ok") and clave:
        t = tachar_copias(clave)
        detalle = (f"clave sustituida por el marcador en {t['tachadas']} copia{'s' if t['tachadas'] != 1 else ''}; "
                   "restaurar una versión que la usaba pedirá volver a ponerla")
        if t["fallidas"]:
            detalle += "; no se ha podido tachar en: " + ", ".join(t["fallidas"])
        res["pasos"].append({"paso": "6. Copias del Historial", "ok": not t["fallidas"], "detalle": detalle})
        try:
            sigue = [historial._nombre_ruta(r) for r, v in historial.secretos(yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}).items()
                     if str(v).strip() == clave]
        except Exception:
            sigue = []
        if sigue:
            res["pasos"].append({"paso": "Aviso", "ok": True, "detalle": "esa misma clave sigue puesta en: " + ", ".join(sigue)
                                 + ". Quítala también allí si quieres que desaparezca"})
    res["en_uso"] = ob["en_uso"]
    return _tapar_todo(res, clave, *todas)


def _tapar_todo(obj, *claves):
    if isinstance(obj, dict):
        return {k: _tapar_todo(v, *claves) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_tapar_todo(v, *claves) for v in obj]
    if isinstance(obj, str):
        return cerebro.tapar(obj, *claves)
    return obj


def _pipeline(preparar_texto, simular_fallo_verificacion=False, tarjeta="", restaurada_de="") -> dict:
    """validar -> backup (+ metadato) -> escribir -> reiniciar -> verificar -> (rollback). Comun a todas las ediciones."""
    pasos = []
    meta = {}

    def fin(res, resultado):
        """Anota el resultado en el metadato (si se llego a escribir). Un fallo aqui nunca cambia el guardado."""
        if meta:
            try:
                meta["resultado"] = resultado
                historial.escribir_meta(meta["_backup"], meta)
            except Exception:
                pass
        return res

    def paso(nombre, ok, detalle):
        pasos.append({"paso": nombre, "ok": ok, "detalle": detalle})
        return ok

    if not _cerrojo.acquire(blocking=False):
        return {"ok": False, "pasos": [{"paso": "inicio", "ok": False, "detalle": "ya hay un guardado en curso"}]}
    try:
        # 1) validar
        try:
            viejo = CONFIG.read_text(encoding="utf-8")
            nuevo = preparar_texto(viejo)
        except ErrorEdicion as exc:
            paso("1. Validar", False, str(exc))
            return {"ok": False, "pasos": pasos}
        if nuevo == viejo:
            paso("1. Validar", True, "YAML valido; no hay cambios respecto a la config actual")
        else:
            paso("1. Validar", True, "YAML valido y solo cambian las claves permitidas")

        # 2) backup
        sello = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = DATA / f".config.yaml.bak_panel_{sello}"
        shutil.copy2(CONFIG, backup)
        os.chmod(backup, 0o600)  # lleva claves
        try:
            rot = rotar_backups(backup)
            nota = f"; se conservan {rot['conservadas']} copias" + (f", borradas {len(rot['borradas'])} antiguas" if rot["borradas"] else "")
        except Exception as exc:  # la rotacion nunca impide guardar
            nota = f"; no se pudo rotar ({type(exc).__name__})"
        try:  # metadato del historial: sin claves; nunca impide guardar
            meta.update({"version": 1, "_backup": backup, "fecha": datetime.datetime.now().isoformat(timespec="seconds"),
                         "tarjeta": tarjeta, "resumen": historial.resumir(viejo, nuevo), "resultado": "en_curso",
                         **({"restaurada_de": restaurada_de} if restaurada_de else {})})
            historial.escribir_meta(backup, meta)
        except Exception as exc:
            meta.clear()
            nota += f"; sin metadato del historial ({type(exc).__name__})"
        paso("2. Backup", True, backup.name + " (600" + nota + ")")

        # 3) escribir
        _escribir_atomico(CONFIG, nuevo)
        paso("3. Escribir", True, ".config.yaml actualizado")

        # 4) reiniciar SOLO el contenedor fijo
        antes = docker_estado()["iniciado"]
        t0 = time.time()
        docker_reiniciar()
        paso("4. Reiniciar", True, f"restart de {CONTENEDOR}")

        # 5) verificar
        v = verificar(antes, t0)
        if simular_fallo_verificacion:  # solo desde la linea de comandos (prueba de rollback)
            v = {"ok": False, "detalle": "FALLO SIMULADO para probar el rollback", "estado": v.get("estado")}
        if paso("5. Verificar", v["ok"], v["detalle"]):
            return fin({"ok": True, "pasos": pasos, "backup": backup.name, "estado": v["estado"]}, "aplicado")

        # rollback
        _escribir_atomico(CONFIG, backup.read_text(encoding="utf-8"))
        paso("Rollback: restaurar", True, f".config.yaml restaurado desde {backup.name}")
        antes = docker_estado()["iniciado"]
        t1 = time.time()
        docker_reiniciar()
        v2 = verificar(antes, t1)
        paso("Rollback: reiniciar y verificar", v2["ok"], v2["detalle"])
        return fin({"ok": False, "rollback": True, "pasos": pasos, "backup": backup.name,
                    "estado": v2["estado"], "errores": v.get("errores", [])}, "vuelta_atras")
    except Exception as exc:  # fallo inesperado: informar sin seguir
        paso("error", False, f"{type(exc).__name__}: {exc}")
        return fin({"ok": False, "pasos": pasos}, "error")
    finally:
        _cerrojo.release()


# --------------------------------------------------------------------------- HTTP interno

class Peticion(BaseModel):
    prompt: str
    ciudad: str
    velocidad: float
    motor: str
    voz: str


class PeticionCerebro(BaseModel):
    proveedor: str
    modelo: str
    clave: str | None = None  # None = mantener la guardada
    url: str | None = None    # [8] solo Ollama: dirección de casa (la valida app/ollama.py)


class PeticionMemoria(BaseModel):
    modo: str
    clave: str | None = None  # None = mantener la guardada (solo Nube)


class PeticionVad(BaseModel):
    perfil: str  # SOLO el nombre del perfil (lista blanca en app/vad.py); nunca numeros


class PeticionRestaurar(BaseModel):
    copia: str                     # SOLO el nombre exacto de una copia .bak_panel_*
    confirmar_claves: bool = False


class PeticionOido(BaseModel):
    modo: str                      # local | nube (lista blanca en app/oido.py)
    proveedor: str | None = None
    modelo: str | None = None
    clave: str | None = None       # None = mantener la guardada
    misma_clave: bool = False      # copiar la del Cerebro del mismo proveedor (aqui, sin que viaje)
    caida_vosk: bool = True        # si la nube falla, el parche [oido] transcribe esa frase con Vosk local


class PeticionQuitarClave(BaseModel):
    tarjeta: str                   # cerebro | oido | memoria (lista blanca en app/quitar_clave.py)
    proveedor: str | None = None   # id del proveedor (Cerebro/Oído); Mem0 no lo necesita


class PeticionClavePanel(BaseModel):
    huella: str  # pbkdf2_sha256:iter:sal:hash (clave_panel.huella_valida)


_cerrojo_clave = threading.Lock()


def cambiar_clave_panel(huella: str) -> dict:
    """Escribe la huella en data/.clave_panel (640, atómico) y anota el evento. Nunca devuelve ni registra la huella."""
    if not clave_panel.huella_valida(huella):
        return {"ok": False, "error": "huella no válida: no se ha cambiado nada"}
    destino = DATA / clave_panel.ARCHIVO
    with _cerrojo_clave:
        if destino.is_symlink() or (destino.exists() and not destino.is_file()):
            return {"ok": False, "error": f"{clave_panel.ARCHIVO} no es un archivo normal: no se ha cambiado nada"}
        tmp = destino.with_name(destino.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(huella + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, destino)
        try:
            historial.escribir_evento(DATA, "clave_panel")
            anotado = True
        except Exception:
            anotado = False  # la contraseña ya está cambiada: no se deshace por no poder anotarlo
    return {"ok": True, "historial": anotado,
            "detalle": "contraseña del panel cambiada" + ("" if anotado else " (no se pudo anotar en el historial)")}


class PeticionMusica(BaseModel):
    encendida: bool
    estilo: str        # lista blanca en app/musica.py
    max_minutos: int   # 5-120 (lo comprueba musica.normalizar)
    emisoras: dict[str, str] | None = None  # {estilo: url | ""}; None = no tocar las URL (musica.normalizar_emisoras)


def _autorizar(token):
    if not TOKEN or not token or not hmac.compare_digest(token, TOKEN):
        raise HTTPException(status_code=403, detail="prohibido")


@app.get("/salud")
def salud():
    return {"ok": True}


@app.get("/estado")
def estado(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    try:
        return {**docker_estado(), "segundos_desde_actividad": segundos_desde_actividad()}
    except Exception as exc:
        return {"estado": "desconocido", "error": type(exc).__name__}


@app.post("/aplicar")
def aplicar_http(p: Peticion, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar(p.prompt, p.ciudad, p.velocidad, p.motor, p.voz)


@app.post("/aplicar-cerebro")
def aplicar_cerebro_http(p: PeticionCerebro, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_cerebro(p.proveedor, p.modelo, p.clave, url=p.url)


@app.post("/aplicar-memoria")
def aplicar_memoria_http(p: PeticionMemoria, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_memoria(p.modo, p.clave)


@app.post("/aplicar-vad")
def aplicar_vad_http(p: PeticionVad, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_vad(p.perfil)


@app.post("/aplicar-musica")
def aplicar_musica_http(p: PeticionMusica, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_musica(p.encendida, p.estilo, p.max_minutos, p.emisoras)


@app.get("/historial")
def historial_http(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    try:
        return {"ok": True, "conservar": CONSERVAR_BAK, "entradas": historial.listar(DATA, CONFIG)}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "entradas": []}


@app.post("/clave-panel")
def clave_panel_http(p: PeticionClavePanel, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return cambiar_clave_panel(p.huella)


@app.post("/restaurar")
def restaurar_http(p: PeticionRestaurar, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return restaurar(p.copia, p.confirmar_claves)


@app.post("/quitar-clave")
def quitar_clave_http(p: PeticionQuitarClave, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_quitar_clave(p.tarjeta, p.proveedor)


@app.post("/aplicar-oido")
def aplicar_oido_http(p: PeticionOido, x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return aplicar_oido(p.modo, p.proveedor, p.modelo, p.clave, p.misma_clave, caida_vosk=p.caida_vosk)


_CAIDA_RE = re.compile(oido.CAIDA_RE)
_ZONA = ZoneInfo(os.environ.get("TZ") or "Europe/Madrid")


def caidas_hoy(lineas=None) -> dict:
    """Caídas a Vosk de HOY (hora de Madrid) según el log del robot: {"hoy", "ultima" HH:MM, "motivo"}.
    Solo cuenta lo que hay en el log del contenedor actual (recrear el robot lo vacía)."""
    if lineas is None:
        medianoche = datetime.datetime.now(_ZONA).replace(hour=0, minute=0, second=0, microsecond=0)
        lineas = docker_log(medianoche.timestamp())
    n, ultima, motivo = 0, None, None
    for ln in lineas:
        m = _CAIDA_RE.search(ln)
        if not m:
            continue
        n += 1
        ts = _ts_linea(ln)
        ultima = datetime.datetime.fromtimestamp(ts, _ZONA).strftime("%H:%M") if ts else None
        motivo = m.group(1).strip()[:80]
    return {"hoy": n, "ultima": ultima, "motivo": motivo}


@app.get("/oido/estado")
def oido_estado(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    out = {}
    try:
        m = docker_montajes()
        out["parche_montado"] = oido.ASR_DESTINO in m
        out["montados"] = {pid: oido.montado(pid, m) for pid in oido.PROVEEDORES}
    except Exception as exc:
        return {"parche_montado": None, "montados": None, "caidas": None, "error": type(exc).__name__}
    try:
        out["caidas"] = caidas_hoy()
    except Exception as exc:
        out["caidas"] = None
        out["error_caidas"] = type(exc).__name__
    return out


@app.get("/robot/conexion")
def robot_conexion(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    try:
        return ultima_conexion()
    except Exception as exc:
        return {"conectado_ahora": None, "segundos": None, "error": type(exc).__name__}


@app.get("/musica/estado")
def musica_estado(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    try:
        m = docker_montajes()
        return {"plugin_montado": MUSICA_DESTINO in m, "tts_montado": TTS_DESTINO in m}
    except Exception as exc:
        return {"plugin_montado": None, "tts_montado": None, "error": type(exc).__name__}


@app.get("/memoria/estado")
def memoria_estado(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    out = {}
    try:
        out["parche_montado"] = MEM_DESTINO in docker_montajes()
    except Exception as exc:
        out["parche_montado"] = None
        out["error"] = type(exc).__name__
    try:
        out["conexion"] = estado_conexion()
    except Exception:
        out["conexion"] = None
    return out


@app.post("/memoria/borrar")
def memoria_borrar(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return borrar_memoria()


@app.get("/hardware")
def hardware(x_latiddo_token: str = Header(default="")):
    _autorizar(x_latiddo_token)
    return detectar_gpu()


# --------------------------------------------------------------------------- CLI (pruebas)

if __name__ == "__main__":
    import json

    ap = argparse.ArgumentParser(description="Prueba del pipeline desde dentro del contenedor")
    ap.add_argument("--velocidad", type=float, required=True)
    ap.add_argument("--simular-fallo-verificacion", action="store_true")
    a = ap.parse_args()
    from app.edicion import leer_campos
    actual = leer_campos(yaml.safe_load(CONFIG.read_text(encoding="utf-8")))
    res = aplicar(actual["prompt"], actual["ciudad"], a.velocidad, actual["motor"], actual["voz"], a.simular_fallo_verificacion)
    print(json.dumps(res, ensure_ascii=False, indent=2))
