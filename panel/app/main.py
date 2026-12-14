"""Panel Latiddo — vista de la config del servidor Xiaozhi + edicion acotada (voz, personalidad, cerebro).

Este contenedor (la WEB, publicada en la LAN) NO tiene socket de Docker ni escritura:
lee .config.yaml desde un montaje :ro y, para guardar, delega en el contenedor
interno «latiddo-aplicador» (token compartido). Protegido con HTTP Basic.
Nunca devuelve una clave completa. Las claves de LLM y de Mem0 son de SOLO ESCRITURA: el navegador
puede enviar una nueva, pero jamas recibe ninguna (solo «configurada», ultimos 4 y longitud).
La memoria LOCAL guardada (data/.memory.yaml, datos personales) solo se envia al pulsar «Ver».
Escucha (VAD): el navegador solo elige uno de 3 perfiles (lista blanca en app/vad.py), nunca numeros.
Musica (Focus): el navegador envia {encendida, estilo, max_minutos} y, solo si cambian, {emisoras: {estilo: url}}
(http/https, validadas en app/musica.py). Paso 0 = lectura REAL de 2 s con ffmpeg de cada emisora nueva antes de
escribir nada (si la emisora rechaza la comprobación con 403, se puede guardar con aviso).
Oido (ASR): Local (Vosk) o Nube (lista blanca en app/oidos.json); clave de SOLO ESCRITURA o «la misma que el Cerebro»;
  casilla «Si la nube falla, usar Vosk local» (caida_vosk, parche [oido]) y caídas de hoy (log del robot, vía aplicador)
(se copia en el aplicador: nunca viaja al navegador). Paso 0 = transcripcion real de un audio de prueba en español.
"""

import asyncio
import base64
import copy
import datetime
import json
import hashlib
import hmac
import html
import ipaddress
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
import yaml
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app import acerca as ac
from app import clave_panel as cp
from app import cerebro as cb
from app import equipo as eqp
from app import memoria as mm
from app import musica as mu
from app import oido as od
from app import ollama as ol
from app import vad as vd
from app import validacion_asr
from app import validacion_llm
from app import validacion_ollama
from app import validacion_memoria
from app.edicion import (CATALOGO, ErrorEdicion, FUNCIONALES, MODULO_A_MOTOR, MOTORES, NO_DESCARGABLES, VELOCIDAD_MAX,
                         VELOCIDAD_MIN, VOCES_POR_MOTOR, leer_campos)

CONFIG_PATH = Path(os.environ.get("LATIDDO_CONFIG", "/srv/xiaozhi-data/.config.yaml"))
DATA_DIR = CONFIG_PATH.parent  # data/ de produccion (montado :ro en la web)
TZ = ZoneInfo(os.environ.get("TZ", "Europe/Madrid"))

SECRET_KEY_RE = re.compile(r"(api_?key|secret|token|password|passwd|access_key|signature_key)", re.I)
PIPER_VOICE_RE = re.compile(r"^[a-z]{2,3}_[A-Z]{2}-.+-(x_low|low|medium|high)$")
LOCAL_TYPES = {"silero", "vosk", "fun_local", "sherpa_onnx_local", "mem_local_short"}
KNOWN_CLOUD = {
    "api.anthropic.com": "Anthropic",
    "api.openai.com": "OpenAI",
    "open.bigmodel.cn": "Zhipu (ChatGLM, China)",
    "generativelanguage.googleapis.com": "Google",
    "api.deepseek.com": "DeepSeek (China)",
    "api.groq.com": "Groq",
}

app = FastAPI(title="Panel Latiddo", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def _peticion_invalida(request: Request, exc: RequestValidationError):
    # la respuesta 422 por defecto REPITE lo enviado (podria ser una clave): no se devuelve
    return JSONResponse({"ok": False, "error": "Petición no válida."}, status_code=422)

USUARIO = os.environ.get("LATIDDO_USUARIO", "")
CLAVE_HASH = os.environ.get("LATIDDO_CLAVE_HASH", "")  # pbkdf2_sha256:iter:salt_hex:hash_hex
APLICADOR = os.environ.get("LATIDDO_APLICADOR_URL", "http://latiddo-aplicador:8091")
TOKEN_APLICADOR = os.environ.get("LATIDDO_TOKEN_APLICADOR", "")
# Iconos (el corazón del portal del robot, copiado tal cual): imágenes de marca públicas, sin datos. Sin contraseña porque
# iOS no la envía al pedir el apple-touch-icon; con caché de un día (el resto de rutas sigue con no-store).
ESTATICOS = Path(__file__).with_name("estaticos")
ICONOS_WEB = {"/favicon.svg": ("favicon.svg", "image/svg+xml"), "/favicon.ico": ("favicon.ico", "image/x-icon"),
              "/favicon-32.png": ("favicon-32.png", "image/png"), "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png")}
_ICONOS_BYTES = {ruta: (ESTATICOS / f).read_bytes() for ruta, (f, _) in ICONOS_WEB.items()}
RUTAS_SIN_AUTH = {"/salud", *ICONOS_WEB}


_huella_archivo = {"firma": None, "huella": None}


def _hash_vigente() -> str:
    """La huella que manda: la de data/.clave_panel si existe y es válida (contraseña cambiada desde el panel, la
    escribe el aplicador); si no, la de .env (LATIDDO_CLAVE_HASH, la de setup.sh). Se relee solo si el archivo cambia."""
    ruta = DATA_DIR / cp.ARCHIVO
    try:
        st = os.lstat(ruta)
    except OSError:
        return CLAVE_HASH
    firma = (st.st_ino, st.st_mtime_ns, st.st_size)
    if firma != _huella_archivo["firma"]:
        h = None
        try:
            if ruta.is_file() and not ruta.is_symlink() and st.st_size <= cp.MAX_ARCHIVO:
                h = ruta.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            h = None
        _huella_archivo.update(firma=firma, huella=h if cp.huella_valida(h) else None)
    return _huella_archivo["huella"] or CLAVE_HASH


def _clave_ok(usuario: str, clave: str) -> bool:
    h = _hash_vigente()
    try:
        alg, it, salt, esperado = h.split(":")
        assert alg == "pbkdf2_sha256" and USUARIO
    except (ValueError, AssertionError):
        return False  # sin credenciales configuradas => nadie entra
    calc = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(salt), int(it)).hex()
    return hmac.compare_digest(usuario, USUARIO) & hmac.compare_digest(calc, esperado)


@app.middleware("http")
async def auth_basic(request: Request, call_next):
    if request.url.path not in RUTAS_SIN_AUTH:
        cab = request.headers.get("authorization", "")
        ok = False
        if cab.lower().startswith("basic "):
            try:
                u, _, c = base64.b64decode(cab[6:]).decode("utf-8").partition(":")
                ok = _clave_ok(u, c)
            except Exception:
                ok = False
        if not ok:
            return Response("Acceso restringido", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="Panel Latiddo", charset="UTF-8"'})
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "public, max-age=86400" if request.url.path in ICONOS_WEB else "no-store"
    return resp


# --------------------------------------------------------------------------- utilidades

def mask_secret(value) -> str:
    """Nunca devuelve una clave entera: '****' + ultimos 4 (o menos si es corta)."""
    s = "" if value is None else str(value).strip()
    if not s:
        return "(vacía)"
    if not s.isascii():  # p. ej. el marcador de ejemplo «你的api_key»
        return "(sin configurar)"
    if len(s) < 12:
        return "****"
    return "****" + s[-4:]


def secret_fields(cfg: dict) -> list:
    if not isinstance(cfg, dict):
        return []
    return [(k, mask_secret(v)) for k, v in cfg.items()
            if SECRET_KEY_RE.search(str(k)) and not isinstance(v, (dict, list))]


def first_url(cfg: dict):
    if not isinstance(cfg, dict):
        return None
    for k in ("url", "api_url", "base_url", "host"):
        v = cfg.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def locality(cfg: dict):
    """('local'|'nube'|'off', detalle) segun URL o tipo del modulo."""
    if not isinstance(cfg, dict):
        return ("off", "sin configurar")
    url = first_url(cfg)
    if url:
        p = urlparse(url if "://" in url else "http://" + url)
        host = p.hostname or ""
        where = host + (f":{p.port}" if p.port else "")
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback:
                return ("local", f"red local · {where}")
        except ValueError:
            if host == "localhost" or host.endswith(".local"):
                return ("local", f"red local · {where}")
            if host and "." not in host:  # [5] servicio de la red interna de Docker (p. ej. piper-tts): en este equipo
                return ("local", f"este equipo · {where}")
        return ("nube", where)
    t = str(cfg.get("type", ""))
    if t in ("nomem", "nointent"):
        return ("off", "desactivado")
    if t == "sin_cerebro":  # instalación nueva: proveedor SinCerebroLLM (contesta una frase fija en voz)
        return ("off", "sin elegir")
    if t in LOCAL_TYPES or "model_dir" in cfg or "model_path" in cfg:
        return ("local", "en el propio servidor")
    return ("off", "—")


def provider_name(cfg: dict) -> str:
    url = first_url(cfg) or ""
    host = urlparse(url).hostname or ""
    return KNOWN_CLOUD.get(host, host or "—")


def has_cjk(s) -> bool:
    return isinstance(s, str) and re.search(r"[㐀-鿿]", s) is not None


def load_config():
    st = CONFIG_PATH.stat()
    with CONFIG_PATH.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    mtime = datetime.datetime.fromtimestamp(st.st_mtime, TZ)
    return cfg, mtime


# --------------------------------------------------------------------------- resumen

_URL_VISION_RE = re.compile(r"^http://(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})/mcp/vision/explain$")


def url_ota(cfg: dict) -> str:
    """[9] Dirección OTA para el portal wifi del robot. Sale de server.vision_explain (http://IP:puerto_OTA/...), que
    setup.sh mantiene con la IP y el puerto OTA de .env. "" si no tiene esa forma."""
    m = _URL_VISION_RE.match(str(((cfg.get("server") or {}).get("vision_explain")) or "").strip())
    return f"http://{m.group(1)}:{m.group(2)}/xiaozhi/ota/" if m else ""


def build_summary(cfg: dict) -> dict:
    sel = cfg.get("selected_module", {}) or {}

    def mod(section):
        name = sel.get(section)
        return name, (cfg.get(section, {}) or {}).get(name) or {}

    llm_name, llm = mod("LLM")
    sin_cerebro = str(llm.get("type", "")) == "sin_cerebro"
    tts_name, tts = mod("TTS")
    asr_name, asr = mod("ASR")
    vad_name, vad = mod("VAD")
    vllm_name, vllm = mod("VLLM")
    mem_name, mem = mod("Memory")
    intent_name, intent = mod("Intent")

    voice = str(tts.get("voice", "") or "")
    motor_cat = MOTORES.get(MODULO_A_MOTOR.get(str(tts_name), ""), {})
    tts_engine = motor_cat.get("nombre") or ("Piper" if PIPER_VOICE_RE.match(voice) else (provider_name(tts) or "—"))
    asr_model = os.path.basename(str(asr.get("model_path") or asr.get("model_dir") or asr.get("model_name") or "—"))

    plugins = cfg.get("plugins", {}) or {}
    weather = plugins.get("get_weather", {}) or {}
    city = weather.get("default_location") or "Madrid"

    functions = list((intent or {}).get("functions", []) or [])
    web = plugins.get("web_search", {}) or {}

    # Donde corre la voz: manda el catalogo de motores (EdgeTTS no tiene URL: sin esto salia «—»)
    tts_loc = locality(tts)
    if motor_cat.get("tipo") == "nube":
        tts_loc = ("nube", "Microsoft")
    elif motor_cat.get("tipo") == "local" and tts_loc[0] == "off":
        tts_loc = ("local", "en el propio servidor")

    vllm_loc = locality(vllm)
    vllm_keys = secret_fields(vllm)
    if any(v == "(sin configurar)" for _, v in vllm_keys):
        vllm_loc = ("off", f"sin configurar · {provider_name(vllm)}")

    stack = [
        {"funcion": "Detección de voz (VAD)", "modulo": vad_name, "detalle": vad.get("type", "—"), "donde": locality(vad)},
        {"funcion": "Oído (ASR)", "modulo": asr_name, "detalle": asr_model, "donde": locality(asr)},
        {"funcion": "Cerebro (LLM)", "modulo": llm_name, "detalle": "sin elegir" if sin_cerebro else llm.get("model_name", "—"),
         "donde": locality(llm)},
        {"funcion": "Voz (TTS)", "modulo": tts_name, "detalle": f"{tts_engine} · {voice or '—'}", "donde": tts_loc},
        {"funcion": "Visión (VLLM)", "modulo": vllm_name, "detalle": vllm.get("model_name", "—"), "donde": vllm_loc},
        {"funcion": "Memoria", "modulo": mem_name, "detalle": mem.get("type", "—"),
         "donde": ("nube", "Mem0 · api.mem0.ai") if mem.get("type") == "mem0ai" else locality(mem)},
        {"funcion": "Herramientas", "modulo": intent_name,
         "detalle": "las decide el cerebro (function call)" if intent.get("type") == "function_call" else intent.get("type", "—"),
         "donde": ("nube", "usa el LLM") if intent.get("type") in ("function_call", "intent_llm") else locality(intent)},
    ]

    avisos = []
    if sin_cerebro:
        avisos.append(f"Todavía no hay cerebro elegido: el robot contesta «{llm.get('frase') or 'Todavía no tengo cerebro'}». "
                      "Elígelo en la tarjeta Cerebro.")
    if has_cjk(city):
        avisos.append(
            f"La ciudad por defecto del tiempo es «{city}» (valor de ejemplo heredado). "
            "get_weather.py solo usa Madrid si esta clave no existe; hoy funciona porque "
            "la descripción de la herramienta le dice al cerebro que pase Madrid."
        )
    if has_cjk(cfg.get("system_error_response")):
        avisos.append("El mensaje de error del sistema (system_error_response) sigue en chino.")
    end_prompt = (cfg.get("end_prompt") or {})
    if end_prompt.get("enable") and has_cjk(end_prompt.get("prompt")):
        avisos.append("El prompt de despedida (end_prompt) está activo y escrito en chino.")
    if vllm_loc[0] == "off" and vllm_name:
        avisos.append(f"Visión ({vllm_name}) está seleccionada pero sin clave configurada.")

    return {
        "cerebro": {"modulo": llm_name, "proveedor": "ninguno" if sin_cerebro else (
                        f"Ollama ({provider_name(llm)})" if llm_name == cb.OLLAMA_BLOQUE else provider_name(llm)),
                    "modelo": "sin elegir" if sin_cerebro else llm.get("model_name", "—"),
                    "via": llm.get("type", "—"), "donde": locality(llm), "claves": secret_fields(llm)},
        "voz": {"modulo": tts_name, "motor": tts_engine, "voz": voice or "—",
                "nombre": VOCES_POR_MOTOR.get(MODULO_A_MOTOR.get(str(tts_name), ""), {}).get(voice, ""),  # p. ej. «Sharvard · voz 2 · mujer»
                "velocidad": ((cfg.get("TTS", {}) or {}).get("OpenAITTS") or {}).get("speed", "—"),
                "donde": tts_loc, "claves": secret_fields(tts), "es_piper": MODULO_A_MOTOR.get(str(tts_name)) == "piper"},
        "oido": {"modulo": asr_name, "modelo": asr_model, "donde": locality(asr), "tipo": asr.get("type", "—"),
                 "vad": vad_name or "—", "vad_tipo": vad.get("type", "—")},
        "personalidad": {"prompt": str(cfg.get("prompt", "") or "").strip(),
                         "plantilla": cfg.get("prompt_template", "—")},
        "tiempo": {"ciudad": city, "claves": secret_fields(weather)},
        "herramientas": functions,
        "busqueda_web": {"proveedor": web.get("provider", "—"), "claves": secret_fields(web)} if "web_search" in functions else None,
        "pila": stack,
        "avisos": avisos,
        "url_ota": url_ota(cfg),
    }


# --------------------------------------------------------------------------- HTML

E = html.escape

CSS = """
/* Tema OSCURO por defecto; [data-tema=claro] lo cambia. Contrastes verificados WCAG AA (texto >= 4,5:1).
   Cada tarjeta tiene su color (--c): borde completo de 1 px y titulo/icono. El coral de Latiddo es SOLO
   para los botones «Guardar y aplicar». La marca de la cabecera es el corazón (/favicon.svg) y «Latiddo.» con la
   doble «dd» y el punto en ámbar de marca (--ambar, el mismo color del contorno del corazón: #E69500 en oscuro;
   en claro, el mismo tono más oscuro #B87700, 3,7:1 sobre la cabecera blanca, para pasar de 3:1 como texto grande). */
:root{color-scheme:dark;--bg:#0e0e10;--card:#17171b;--card-hover:#1d1d23;--campo:#0f0f12;--ink:#ececef;--muted:#a6a6b0;--line:#2a2a31;
--coral-btn:#c93d52;--coral-hover:#b3344a;--ambar:#E69500;
--c-pers:#b0a9ec;--c-tiempo:#5dcaa5;--c-voz:#ef9f27;--c-cerebro:#85b7eb;--c-mem:#97c459;--c-musica:#ed93b1;--c-oido:#d9c24a;--c-gris:#9aa0ad;
--local:#6ee7a0;--local-bg:#123323;--nube:#a9c1ff;--nube-bg:#18254a;--off:#b4b4bd;--off-bg:#26262c;
--warn-bg:#2a2212;--warn-line:#6b5520;--mal:#ff8f9d;--err-bg:#2b1418;--err-line:#6e2a35}
:root[data-tema=claro]{color-scheme:light;--bg:#f6f4f1;--card:#fff;--card-hover:#faf8f5;--campo:#faf8f5;--ink:#1f1d1b;--muted:#6b665f;--line:#e7e2db;
--ambar:#B87700;
--c-pers:#5b4fc0;--c-tiempo:#0d7356;--c-voz:#8f5200;--c-cerebro:#245f9e;--c-mem:#3d6b12;--c-musica:#ba2c5b;--c-oido:#735f00;--c-gris:#5b616c;
--local:#1f7a4d;--local-bg:#e6f4ec;--nube:#2f5fb3;--nube-bg:#e8eefa;--off:#6b665f;--off-bg:#efece8;
--warn-bg:#fff6e0;--warn-line:#f0d58a;--mal:#b4233a;--err-bg:#fdecee;--err-line:#f3b6be}
.k-pers{--c:var(--c-pers)}.k-tiempo{--c:var(--c-tiempo)}.k-voz{--c:var(--c-voz)}.k-cerebro{--c:var(--c-cerebro)}.k-mem{--c:var(--c-mem)}.k-musica{--c:var(--c-musica)}.k-oido{--c:var(--c-oido)}.k-gris{--c:var(--c-gris)}
*{box-sizing:border-box}
[hidden]{display:none!important}  /* «hidden» gana siempre (label.modo y otros llevan display propio) */
@media (prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line)}
.wrap{max-width:1040px;margin:0 auto;padding:0 20px}
header .wrap{display:flex;align-items:center;gap:12px;height:64px}
.logo{width:34px;height:34px;flex:none;display:block}
header h1{font-size:19px;margin:0;font-weight:650;letter-spacing:-.01em;white-space:nowrap}
.marca .amb{color:var(--ambar)}.marca .sub{color:var(--muted);font-weight:400}
header .ro,#tema{white-space:nowrap;flex:none}
@media (max-width:440px){header .wrap{gap:8px}header h1{font-size:17px}.logo{width:30px;height:30px}}
@media (max-width:360px){header .ro{display:none}#tema{margin-left:auto}}
header .ro{margin-left:auto;font-size:12.5px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:3px 10px}
#tema{background:transparent;color:var(--muted);border:1px solid var(--line);font-size:12.5px;padding:4px 10px;border-radius:999px}
#tema:hover{color:var(--ink)}
main{padding:24px 0 40px}
section[id],div[id=local]{scroll-margin-top:14px}
.ico{width:16px;height:16px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.card{background:var(--card);border:1px solid var(--c,var(--line));border-radius:12px;padding:18px 20px;min-width:0}
.card h2{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--c,var(--muted));margin:0 0 10px;font-weight:650}
.card h2 .sub{color:var(--muted);text-transform:none;letter-spacing:0;font-weight:500;font-size:13px}
/* ARRIBA: resumen tecnico, una fila de 4 (2x2 en estrecho). Cada tarjeta es un enlace a su tarjeta editable. */
.resumen{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:0 0 20px}
a.res{display:flex;flex-direction:column;gap:2px;min-width:0;text-decoration:none;color:var(--ink);background:var(--card);border:1px solid var(--c);border-radius:12px;padding:12px 14px}
a.res:hover{background:var(--card-hover)}
a.res .et{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:650;text-transform:uppercase;letter-spacing:.06em;color:var(--c)}
a.res .et .badge{margin-left:auto;text-transform:none;letter-spacing:0}
a.res .val{font-size:16px;font-weight:650;margin:6px 0 4px;letter-spacing:-.01em}
a.res .val,a.res .dato{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
a.res .dato{font-size:12.5px;color:var(--muted)}
/* MEDIO: tarjetas editables */
.editables{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:16px}
.editables>.ancho{grid-column:1/-1}
/* ABAJO: Avanzado, plegable y cerrado por defecto */
details.avanzado{margin-top:20px;background:var(--card);border:1px solid var(--c);border-radius:12px}
details.avanzado>summary{display:flex;align-items:center;gap:8px;cursor:pointer;list-style:none;padding:14px 20px;color:var(--c);font-size:13px;font-weight:650;text-transform:uppercase;letter-spacing:.06em;border-radius:12px}
details.avanzado>summary::-webkit-details-marker{display:none}
details.avanzado>summary .sub{color:var(--muted);text-transform:none;letter-spacing:0;font-weight:500}
details.avanzado>summary .flecha{margin-left:auto;transition:transform .15s}
details.avanzado[open]>summary .flecha{transform:rotate(180deg)}
.av-cuerpo{display:grid;gap:16px;padding:0 16px 16px}
.av-cuerpo .card{background:var(--bg)}
.big{font-size:20px;font-weight:650;margin:0 0 6px;letter-spacing:-.01em}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:8px 0 0;font-size:14px}
dt{color:var(--muted)}dd{margin:0;word-break:break-word}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px}
.badge{display:inline-block;font-size:12px;font-weight:600;border-radius:999px;padding:2px 9px;white-space:nowrap}
.local{color:var(--local);background:var(--local-bg)}.nube{color:var(--nube);background:var(--nube-bg)}.off{color:var(--off);background:var(--off-bg)}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:var(--muted);font-weight:600;font-size:12.5px;text-transform:uppercase;letter-spacing:.05em;padding:6px 8px;border-bottom:1px solid var(--line)}
td{padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}
.tabla{overflow-x:auto}
.sum{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 12px}
.avisos{background:var(--warn-bg);border:1px solid var(--warn-line);border-radius:12px;padding:14px 20px;margin-bottom:16px}
.avisos h2{margin:0 0 6px;font-size:14px;color:var(--ink);text-transform:none;letter-spacing:0}.avisos ul{margin:0;padding-left:18px}
footer{color:var(--muted);font-size:12.5px;text-align:center;padding:10px 0 30px}
.err{background:var(--err-bg);border:1px solid var(--err-line);border-radius:12px;padding:18px 20px}
label{display:block;font-size:13px;color:var(--muted);font-weight:600;margin:12px 0 5px}
.card>label:first-of-type,.card form>label:first-child{margin-top:4px}
textarea,input[type=text],input[type=number],input[type=password],input[type=url],select{width:100%;font:14px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--campo);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
textarea{min-height:170px;resize:vertical}
:focus-visible{outline:2px solid var(--c,var(--ink));outline-offset:2px}
.fila{display:grid;grid-template-columns:2fr 1fr;gap:14px}
.ayuda{font-size:12.5px;color:var(--muted);margin-top:4px}
.fila-copiar{display:flex;gap:8px;align-items:center}
/* Música: cada URL ocupa todo el ancho de su columna (en móvil, de la tarjeta); title = URL entera */
.k-musica fieldset.modos{min-width:0}.mu-url{display:block;margin:0 0 12px;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;text-overflow:ellipsis}.fila-copiar input{flex:1;min-width:0}
ol.pasos{margin:8px 0 0;padding-left:20px}ol.pasos li{margin:3px 0}
.aviso-plan{font-size:12.5px;color:var(--ink);background:var(--warn-bg);border:1px solid var(--warn-line);border-radius:8px;padding:6px 10px;margin-top:6px}
.h-lista{list-style:none;margin:0;padding:0}.h-item{display:flex;gap:14px;align-items:flex-start;justify-content:space-between;border-top:1px solid var(--line);padding:10px 0}.h-item:first-child{border-top:0}.h-item .h-txt{min-width:0;flex:1}.h-item button{flex:none}@media (max-width:600px){.h-item{flex-direction:column}.h-item button{align-self:flex-start}}
.aviso-plan .badge{margin-right:6px;background:var(--warn-line);color:var(--ink)}
.acciones{display:flex;align-items:center;gap:14px;margin-top:16px;flex-wrap:wrap}
button{background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:9px 14px;font:600 14px system-ui,sans-serif;cursor:pointer}
button:hover{border-color:var(--c,var(--muted))}
button.aplicar{background:var(--coral-btn);border-color:var(--coral-btn);color:#fff;padding:10px 18px}
button.aplicar:hover{background:var(--coral-hover);border-color:var(--coral-hover)}
button:disabled{opacity:.55;cursor:wait}
.resultado,#prueba{margin-top:10px;font-size:14px}
.resultado ol{margin:8px 0 0;padding-left:20px}
.bien{color:var(--local);font-weight:650}.mal{color:var(--mal);font-weight:650}
.fila2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.local-sec{margin-top:22px;padding-top:16px;border-top:1px solid var(--line)}
.local-sec.primera{margin-top:0;padding-top:0;border-top:0}
.local-sec h3{font-size:15px;margin:0 0 6px}.local-sec .equipo{font-size:15px;font-weight:600;margin:6px 0 10px}
.si{color:var(--local);background:var(--local-bg)}.lento{color:var(--ink);background:var(--warn-bg);border:1px solid var(--warn-line)}
.no{color:var(--mal);background:var(--err-bg);border:1px solid var(--err-line)}
.tabla-local{overflow-x:auto}.tabla-local td .ayuda{margin-top:3px}
button.inst:disabled{cursor:not-allowed}
#c-prueba ol,#c-resultado ol{margin:8px 0 0;padding-left:20px}#c-prueba,#c-resultado{margin-top:10px;font-size:14px}
fieldset.modos{border:0;padding:0;margin:4px 0 0}fieldset.modos legend{font-size:13px;color:var(--muted);font-weight:600;padding:0;margin-bottom:4px}
label.modo{display:flex;align-items:center;gap:9px;color:var(--ink);font-weight:400;font-size:14.5px;margin:7px 0;cursor:pointer}
label.modo input{width:17px;height:17px;accent-color:var(--c);margin:0}
.info-modo{background:var(--campo);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-top:10px;font-size:14px}
.info-modo ul{margin:4px 0 0;padding-left:18px}.info-modo li{margin:2px 0}
pre.cmd{background:var(--campo);border:1px solid var(--line);border-radius:8px;padding:10px 12px;white-space:pre-wrap;word-break:break-all;font-size:12.5px;margin:6px 0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.bloque-cmd{display:flex;gap:8px;align-items:flex-start}.bloque-cmd pre{flex:1;min-width:0}@media (max-width:640px){.bloque-cmd{flex-direction:column;align-items:stretch}.bloque-cmd button{align-self:flex-start}}
pre.mem{background:var(--campo);border:1px solid var(--line);border-radius:8px;padding:10px 12px;white-space:pre-wrap;word-break:break-word;font-size:12.5px;max-height:360px;overflow:auto;margin:6px 0 10px}
#m-prueba ol,#m-resultado ol{margin:8px 0 0;padding-left:20px}#m-prueba,#m-resultado,#m-ver,#m-borrado{margin-top:10px;font-size:14px}
button.peligro{color:var(--mal);border-color:var(--err-line)}
.fila-quitar{margin-top:8px}.fila-quitar button{padding:4px 10px;font-size:.85em}
.perfil-desc{margin:-4px 0 10px 26px}
label.modo input:disabled+b{color:var(--muted)}
a.ir{color:var(--c-musica);font-weight:600;text-underline-offset:2px}
@media (max-width:820px){.resumen{grid-template-columns:repeat(2,minmax(0,1fr))}.editables{grid-template-columns:minmax(0,1fr)}}
@media (max-width:640px){.fila,.fila2{grid-template-columns:1fr}}
"""


def badge(loc) -> str:
    kind, detail = loc
    label = {"local": "Local", "nube": "Nube", "off": "—"}[kind]
    tail = f" <span class='mono' style='color:var(--muted)'>{E(detail)}</span>" if detail else ""
    return f"<span class='badge {kind}'>{label}</span>{tail}"


# Iconos propios (trazo, color = currentColor = el de la tarjeta)
ICONOS = {
    "musica": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "cerebro": '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 1v4M15 1v4M9 19v4M15 19v4M1 9h4M1 15h4M19 9h4M19 15h4"/>',
    "voz": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
    "oido": '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8"/>',
    "memoria": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "personalidad": '<circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01"/>',
    "tiempo": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "avanzado": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "extensions": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M17.5 14v7M14 17.5h7"/>',
    "hardware": '<rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01"/>',
    "estado": '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    "historial": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
    "acerca": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-5M12 8h.01"/>',
    "candado": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4M12 15v2"/>',
    "conectar": '<path d="M2 9a15 15 0 0 1 20 0M5.5 12.5a10 10 0 0 1 13 0M9 16a5 5 0 0 1 6 0"/><circle cx="12" cy="19.5" r="1"/>',
}


def ico(nombre: str) -> str:
    return f'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">{ICONOS[nombre]}</svg>'


def titulo(icono: str, texto: str, sub: str = "") -> str:
    """Titulo de tarjeta: icono + texto en el color de la tarjeta; subtitulo en gris."""
    return f"<h2>{ico(icono)}<span>{E(texto)}</span>" + (f"<span class='sub'>· {E(sub)}</span>" if sub else "") + "</h2>"


def badge_res(loc) -> str:
    kind = loc[0] if loc else "off"
    return f"<span class='badge {kind}'>{ {'local': 'Local', 'nube': 'Nube'}.get(kind, 'Off') }</span>"


def keys_rows(keys) -> str:
    return "".join(f"<dt>{E(k)}</dt><dd class='mono'>{E(v)}</dd>" for k, v in keys)


def page(body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Panel Latiddo</title>
<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">
<link rel="icon" href="/favicon-32.png" type="image/png" sizes="32x32">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<script>try{{if(localStorage.getItem('latiddo-tema')==='claro')document.documentElement.dataset.tema='claro'}}catch(e){{}}</script>
<style>{CSS}</style></head>
<body><header><div class="wrap"><img class="logo" src="/favicon.svg" alt="" width="34" height="34"><h1 class="marca">Lati<span class="amb">dd</span>o<span class="amb">.</span> <span class="sub">· Panel</span></h1>
<span class="ro">Editable</span><button type="button" id="tema" aria-label="Cambiar entre modo claro y oscuro">Modo claro</button></div></header>
<main><div class="wrap">{body}</div></main></body></html>"""


def etiqueta_motor(m: dict, gpu) -> str:
    partes = [m["tipo"]]
    if m["estado"] == "instalado":
        partes.append("instalado")
    elif m["estado"] == "instalable":
        partes.append("se instalará")
    if m["requisito"] == "GPU":
        partes.append("pide GPU" + (" (no detectada)" if gpu is False else " (detectada)" if gpu else ""))
    if not (m.get("funcional") and m.get("modulo")):
        partes.append("próximamente")
    return f"{m['nombre']} — " + " · ".join(partes)


def opciones_motor(actual: str, gpu) -> str:
    out = []
    for mid, m in MOTORES.items():
        ok = mid in FUNCIONALES
        attrs = (" selected" if mid == actual else "") + ("" if ok else " disabled")
        out.append(f'<option value="{E(mid)}"{attrs}>{E(etiqueta_motor(m, gpu))}</option>')
    return "".join(out)


def etiqueta_voz(motor: str, vid: str, nombre: str, instaladas) -> str:
    estado = ""
    if motor == "piper" and instaladas is not None:
        if vid in NO_DESCARGABLES.get(motor, ()):  # alias local: Piper no puede bajarla
            estado = " · instalada" if vid in instaladas else " · no instalada (no se puede descargar)"
        else:
            estado = " · descargada" if vid in instaladas else " · se descargará al usarla"
    return f"{vid} — {nombre}{estado}"


def voz_bloqueada(motor: str, vid: str, instaladas) -> bool:
    """Voz no descargable que Piper confirma que NO tiene: no se puede elegir (el robot se quedaria mudo)."""
    return vid in NO_DESCARGABLES.get(motor, ()) and instaladas is not None and vid not in instaladas


AVISO_NO_INSTALADA = ("no está instalada en Piper y no se puede descargar: hay que crearla en el servidor con "
                      "herramientas/piper_voz2.sh (carpeta del panel)")


def opciones_voz(motor: str, actual: str, instaladas) -> str:
    voces = dict(VOCES_POR_MOTOR.get(motor, {}))
    if actual and actual not in voces:  # la actual no esta en la lista blanca: se muestra pero no se puede elegir
        voces = {actual: "(actual, fuera de la lista permitida)", **voces}
    out = []
    for vid, nombre in voces.items():
        elegible = vid in VOCES_POR_MOTOR.get(motor, {}) and not voz_bloqueada(motor, vid, instaladas)
        attrs = (" selected" if vid == actual else "") + ("" if elegible else " disabled")
        out.append(f'<option value="{E(vid)}"{attrs}>{E(etiqueta_voz(motor, vid, nombre, instaladas))}</option>')
    return "".join(out)


def datos_js(campos: dict, instaladas) -> str:
    """Datos para el JS del formulario. JSON seguro dentro de <script> (sin '<')."""
    d = {"motores": {mid: {"voces": [[v["id"], etiqueta_voz(mid, v["id"], v["nombre"], instaladas),
                                      voz_bloqueada(mid, v["id"], instaladas)] for v in m["voces"]],
                           "tipo": m["tipo"]}
                     for mid, m in FUNCIONALES.items()},
         "configuradas": campos["voces_configuradas"]}
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


def opciones_proveedor(cer: dict) -> str:
    out = []
    for pid, p in cb.PROVEEDORES.items():
        info = cer["proveedores"].get(pid)
        ok = info is not None and info["url_ok"]
        etiqueta = p["nombre"]
        if pid == cer["proveedor"]:
            etiqueta += " — actual"
        if p.get("plan_gratis"):
            etiqueta += " — Plan gratis"
        if not p.get("funcional"):
            etiqueta += " — " + p.get("nota", "no disponible")
        elif info and not info["url_ok"]:
            etiqueta += " — bloque con URL modificada a mano: no se usa"
        attrs = (" selected" if pid == cer["proveedor"] else "") + ("" if ok else " disabled")
        out.append(f'<option value="{E(pid)}"{attrs}>{E(etiqueta)}</option>')
    return "".join(out)


def datos_cerebro_js(cer: dict, url_ota_txt: str = "") -> str:
    """Datos para el JS de la tarjeta Cerebro. SIN claves: solo configurada/ultimos4/longitud."""
    d = {"actual": cer["proveedor"],
         "proveedores": {pid: {"nombre": p["nombre"], "nota": p.get("nota", ""), "modelos": p["modelos"],
                               "plan_gratis": bool(p.get("plan_gratis")), "aviso": p.get("aviso", ""),
                               "defecto": p["modelo_defecto"], **cer["proveedores"][pid]}
                         for pid, p in cb.FUNCIONALES.items()}}
    if "ollama" in cer["proveedores"] and "ollama" in cb.PROVEEDORES:  # [8] sin clave: dirección de casa + modelos de tu Ollama
        ip = urlparse(url_ota_txt).hostname or ""
        d["proveedores"]["ollama"] = {"nombre": cb.PROVEEDORES["ollama"]["nombre"], "nota": cb.PROVEEDORES["ollama"].get("nota", ""),
                                      "modelos": [], "plan_gratis": False, "aviso": "", "defecto": "", "ollama": True,
                                      **cer["proveedores"]["ollama"]}
        d["ollama_sugerida"] = f"http://{ip}:{ol.PUERTO}" if ip else ""
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


def _gb(x) -> str:
    return f"{x:g}".replace(".", ",")


def _descarga(mb: int) -> str:
    return f"{mb} MB" if mb < 1000 else f"{_gb(round(mb / 1000, 1))} GB"


def _si_no(v) -> str:
    return "sí" if v else ("no" if v is False else "?")


def seccion_local(eq: dict) -> str:
    """Modelos locales (Ollama): catalogo + compatibilidad con ESTE equipo. Instalar: deshabilitado (en desarrollo)."""
    filas, n_ok, motivos_no = [], 0, []
    etiqueta = {"si": ("si", "SÍ"), "lento": ("lento", "SÍ, pero lento"), "no": ("no", "NO"), "?": ("off", "?")}
    for m in eqp.MODELOS_LOCAL:
        c = eqp.compatibilidad(m, eq)
        n_ok += c["estado"] in ("si", "lento")
        motivos_no += c["motivos"] if c["estado"] == "no" else []
        cls, txt = etiqueta[c["estado"]]
        motivo = f"<div class='ayuda'>{E('; '.join(c['motivos']))}</div>" if c["motivos"] else ""
        req = m["requisito"] + (" · GPU recomendada" if m.get("gpu_recomendada") else "")
        filas.append(
            f"<tr><td><b>{E(m['nombre'])}</b><div class='mono ayuda'>{E(m['id'])}</div>"
            f"<div class='ayuda'>{E(m['calidad'])} Licencia: {E(m['licencia'])}.</div></td>"
            f"<td>{E(_descarga(m['descarga_mb']))}</td><td>~{E(_gb(m['ram_min_gb']))} GB</td><td>{E(req)}</td>"
            f"<td><span class='badge {cls}'>{txt}</span>{motivo}</td>"
            f"<td><button type='button' class='sec inst' disabled title='Instalación de modelos locales en desarrollo'>Instalar</button></td></tr>")
    ram = f"{_gb(eq['ram_gb'])} GB" if eq.get("ram_gb") is not None else "?"
    cpu = E(eq.get("modelo") or "CPU desconocida") + f" · AVX {_si_no(eq.get('avx'))}"
    if n_ok == 0:
        comunes = sorted(set(motivos_no), key=motivos_no.index)
        veredicto = ("<b>Tu equipo no da para un cerebro local</b>: " + E("; ".join(comunes)) + ". "
                     "Usa un cerebro de nube (arriba): para voz, el recomendado es Claude · Haiku 5.5.")
    else:
        veredicto = (f"<b>{n_ok} de {len(eqp.MODELOS_LOCAL)} modelos son compatibles con tu equipo.</b> "
                     "Cuando la instalación esté lista se podrán instalar desde aquí.")
    return f"""
    <div class="local-sec primera" id="local">
      <p class="equipo">Tu equipo: RAM {E(ram)} · GPU {_si_no(eq.get('gpu'))} · AVX2 {_si_no(eq.get('avx2'))}</p>
      <div class="ayuda">CPU: {cpu}. Leído de /proc/cpuinfo y /proc/meminfo del servidor; la GPU, de /dev/nvidia*.</div>
      <div class="avisos" style="margin:12px 0">
        <div>Para usar un cerebro local hay que <b>instalar (descargar) el modelo</b> en este servidor y tener
        <b>hardware compatible</b>. La instalación de modelos locales <b>está en desarrollo</b>: el botón «Instalar» aún no funciona.
        Si <b>ya tienes Ollama</b> (en este equipo o en otro de casa), elígelo arriba: tarjeta Cerebro → «Ollama (tu equipo)».</div>
        <div style="margin-top:6px">{veredicto}</div></div>
      <div class="tabla-local"><table>
        <thead><tr><th>Modelo (Ollama)</th><th>Descarga</th><th>RAM mín.</th><th>Requisito</th><th>¿Compatible con tu equipo?</th><th></th></tr></thead>
        <tbody>{"".join(filas)}</tbody></table></div>
      <div class="ayuda">IDs y tamaños de descarga: ollama.com (10/12/2026). RAM mínima: estimación del panel (descarga + ~1 GB).
        {E(eqp.LOCAL["criterio"]["explicacion"])}</div>
    </div>"""


def _fila_musica(mus: dict | None):
    """(nombre, estado, la_pone, detalle) de la fila Música (Focus): solo remite a su tarjeta."""
    if not mus or not mus.get("instalada"):
        est = "<span class='badge off'>no instalada</span>"
    elif not mus["ok"]:
        est = "<span class='badge off'>no editable</span>"
    else:
        est = ("<span class='badge si'>encendida</span>" if mus["encendida"] else
               "<span class='badge lento'>a medias</span>" if mus["parcial"] else "<span class='badge off'>apagada</span>")
    return ("Música (Focus)", est, "Servidor", "→ <a class='ir' href='#sec-musica'>ver tarjeta Música</a>")


def datos_musica_js(mus: dict) -> str:
    d = {"actual": {"encendida": mus["encendida"], "estilo": mus["estilo"], "max_minutos": mus["max_minutos"]},
         "parcial": mus["parcial"], "estilos": {e: v["nombre"] for e, v in mu.ESTILOS.items()},
         "urls": {e: (mus["emisoras"].get(e) or {}).get("url", "") for e in mu.ESTILOS},
         "min": mu.MIN_MINUTOS, "max": mu.MAX_MINUTOS, "max_url": mu.MAX_URL}
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


AYUDA_MUSICA = "Pídela por voz: «pon música para concentrarme». Para cortarla, llámame o pulsa el botón."
NOTA_EMISORAS = ("Emisoras: la URL directa del stream de audio (http:// o https://), no la de su página web ni una "
                 "lista .m3u o .pls. Al guardar una nueva, el panel la escucha 2 s de verdad antes de escribir nada. "
                 "Respeta las condiciones de la emisora.")


def texto_musica(mus: dict) -> str:
    est = "encendida" if mus["encendida"] else ("a medias" if mus["parcial"] else "apagada")
    return f"{est} · {mu.ESTILOS[mus['estilo']]['nombre']} · corte a los {mus['max_minutos']:g} min"


def tarjeta_musica(mus: dict) -> str:
    """Música (concentración): interruptor, estilo por defecto y corte. Mismo pipeline que el resto."""
    cab = titulo("musica", "Música", "concentración · se aplica al robot")
    if not mus.get("ok"):
        motivo = ("Falta el bloque <span class='mono'>plugins.musica_foco</span> en el config: el panel no lo crea."
                  if not mus.get("instalada") else
                  "Hay bloque <span class='mono'>plugins.musica_foco</span>, pero su formato no es el esperado o el robot no usa "
                  "<span class='mono'>function_call</span>: el panel no la cambia.")
        return f"""
  <section class="card k-musica ancho" id="sec-musica">{cab}
    <div class="avisos" style="margin:4px 0 0">{motivo}</div></section>"""
    radios = []
    for e, v in mu.ESTILOS.items():
        emi = mus["emisoras"].get(e)
        marca = " checked" if e == mus["estilo"] else ""
        radios.append(
            f"<label class='modo'><input type='radio' name='estilo' value='{e}'{marca}><b>{E(v['nombre'])}</b>"
            f"<span class='ayuda mu-act' data-e='{e}'{'' if e == mus['estilo'] else ' hidden'}>— por defecto ahora</span></label>"
            f"<div class='ayuda perfil-desc'>{E(emi['nombre'] if emi else 'sin emisora')} · {E(v['descripcion'])}</div>"
            f"<input type='url' class='mu-url' id='mu-url-{e}' data-e='{e}' maxlength='{mu.MAX_URL}' spellcheck='false' "
            f"placeholder='https://tu-emisora.example/stream' aria-label='URL de la emisora del estilo {E(v['nombre'])}' "
            f"value='{E(emi['url'] if emi else '')}' title='{E(emi['url'] if emi else '')}'>")
    m = mus["max_minutos"]
    valor_m = str(int(m)) if m == int(m) else str(mu.DEFECTOS["max_minutos"])
    return f"""
  <section class="card k-musica ancho" id="sec-musica">{cab}
    <div id="mu-actual">Actual: <b>{E(texto_musica(mus))}</b></div>
    <form id="musica" autocomplete="off">
      <div class="fila2">
        <div>
          <fieldset class="modos" style="margin-top:10px"><legend>Interruptor</legend>
            <label class="modo"><input type="checkbox" id="mu-encendida" name="encendida"{' checked' if mus['encendida'] else ''}>
              <span><b>Encendida</b> · el cerebro puede poner y parar la música</span></label></fieldset>
          <div class="ayuda perfil-desc">Apagada: el robot deja de ofrecerla (quita sus dos funciones); los ajustes y las emisoras se quedan.</div>
          <label for="mu-max">Corte automático (minutos)</label>
          <input type="number" id="mu-max" name="max_minutos" min="{mu.MIN_MINUTOS}" max="{mu.MAX_MINUTOS}" step="1" required value="{E(valor_m)}">
          <div class="ayuda">De {mu.MIN_MINUTOS} a {mu.MAX_MINUTOS}; por defecto {mu.DEFECTOS['max_minutos']}.</div>
        </div>
        <fieldset class="modos" style="margin-top:10px"><legend>Estilo por defecto</legend>{"".join(radios)}
          <div class="ayuda">Suena si no pides uno; también puedes pedirlo: «pon música espacial», «con ritmo».</div></fieldset>
      </div>
      <div class="info-modo">{E(AYUDA_MUSICA)}</div>
      <div class="ayuda" style="margin-top:8px" id="mu-nota-emisoras">{E(NOTA_EMISORAS)}</div>
      <script type="application/json" id="datos-musica">{datos_musica_js(mus)}</script>
      <div class="acciones"><button type="submit" class="aplicar" id="mu-guardar">Guardar y aplicar</button>
        <span class="ayuda">Copia de seguridad, escribe solo esto, reinicia el robot y verifica (vuelta atrás automática).</span></div>
      <div class="resultado" id="mu-resultado" aria-live="polite"></div>
    </form></section>"""


def tarjeta_extensions(s: dict, mus: dict | None = None) -> str:
    """Quien pone cada extension (servidor o robot). Solo lectura: la Música (Focus) tiene su tarjeta. El estado se lee del .config.yaml."""
    fx = set(s["herramientas"])
    sobra = [f for f in ("web_search", "play_music", "get_news_from_newsnow") if f in fx]

    def estado(ok: bool, si: str, no: str) -> str:
        return f"<span class='badge {'si' if ok else 'off'}'>{E(si if ok else no)}</span>"

    filas = [
        ("Tiempo", estado("get_weather" in fx, "activo", "no activo"), "Servidor",
         f"Plugin <span class='mono'>get_weather</span> con Open-Meteo, en el lado del servidor. "
         f"Ciudad por defecto: {E(str(s['tiempo']['ciudad']))}."),
        ("Búsqueda web", "<span class='badge nube'>en el robot</span>", "Robot",
         "La pone el ROBOT: <span class='mono'>self.web.search</span> con Tavily, configurado en el portal del robot. "
         "El servidor NO la provee" + (" (aún queda su <span class='mono'>web_search</span> de serie —metaso, sin clave—: se quitará)."
                                       if "web_search" in fx else ".")),
        ("Home Assistant", "<span class='badge nube'>en el robot</span>", "Robot",
         "Es <span class='mono'>self.home</span> del ROBOT. El servidor no necesita MCP para esto."),
        _fila_musica(mus),
    ]
    cuerpo = "".join(f"<tr><td><b>{E(n)}</b></td><td>{b}</td><td>{E(q)}</td><td>{t}</td></tr>" for n, b, q, t in filas)
    nota = (f"<div class='ayuda'>Restos de serie aún activos en el servidor: <span class='mono'>{E(', '.join(sobra))}</span>.</div>"
            if sobra else "<div class='ayuda'>Funciones del servidor activas: <span class='mono'>"
            + E(", ".join(s["herramientas"]) or "—") + "</span> (más las fijas del sistema).</div>")
    return f"""
  <section class="card k-gris" id="sec-extensions">{titulo("extensions", "Extensions", "quién pone cada cosa (solo información)")}
    <div class="tabla"><table><thead><tr><th>Extensión</th><th>Estado</th><th>La pone</th><th>Detalle</th></tr></thead>
    <tbody>{cuerpo}</tbody></table></div>{nota}</section>"""


def tarjeta_cerebro(cer: dict, url_ota_txt: str = "") -> str:
    return f"""
  <section class="card k-cerebro ancho" id="sec-cerebro">{titulo("cerebro", "Cerebro", "proveedor y modelo · se aplica al robot")}
    <form id="cerebro" autocomplete="off">
      <div class="fila2">
        <div><label for="c-proveedor">Proveedor</label>
          <select id="c-proveedor" name="proveedor" required>{opciones_proveedor(cer)}</select>
          <div class="ayuda" id="c-nota"></div>
          <div class="aviso-plan" id="c-aviso" hidden><span class="badge">Plan gratis</span><span id="c-aviso-txt"></span></div></div>
        <div><label for="c-modelo">Modelo</label>
          <select id="c-modelo" name="modelo" required></select>
          <input type="text" id="c-otro" name="otro" maxlength="100" spellcheck="false" placeholder="ID exacto del modelo" hidden style="margin-top:8px">
          <div class="ayuda" id="c-modelo-ayuda">Sugeridos del catálogo; con «Probar» se añaden los de tu cuenta.</div></div>
      </div>
      <div id="c-ollama" hidden>
        <label for="c-ollama-url">Dirección de tu Ollama</label>
        <div class="fila-copiar"><input type="text" id="c-ollama-url" name="ollama_url" class="mono" maxlength="200" spellcheck="false"
          placeholder="http://192.168.0.50:11434"><button type="button" class="sec" id="c-ollama-ver">Ver modelos</button></div>
        <div class="ayuda">Este equipo u otro de casa: <span class="mono">http://IP:11434</span> (no <span class="mono">localhost</span>:
          dentro de Docker es el propio panel). Sin GPU (o sin AVX2) irá lento y puede fallar con las herramientas:
          «Probar modelo» mide el tiempo y si el modelo las usa.</div>
        <div id="c-ollama-res" aria-live="polite"></div>
        <details class="cmd-ollama"><summary>Que Ollama escuche en la red de casa (Linux)</summary>
          <div class="ayuda">Ollama solo escucha en su propio equipo salvo que lo arranques con <span class="mono">OLLAMA_HOST=0.0.0.0</span>.
            Además, el robot necesita <span class="mono">OLLAMA_CONTEXT_LENGTH={ol.CONTEXTO}</span>: cada frase envía unos
            {cb.TOKENS_FRASE_TXT} tokens y, con menos contexto, Ollama recorta las instrucciones y las herramientas.
            En el equipo de Ollama, primero esta línea sola:</div>
          <pre class="cmd">sudo -v</pre>
          <div class="ayuda">Escribe tu contraseña una vez; después puedes pegar el bloque entero:</div>
          <div class="bloque-cmd"><pre class="cmd" id="c-ollama-cmd">{E(chr(10).join(ol.COMANDOS_RED))}</pre><button type="button" class="sec" id="c-ollama-copiar" data-copiar="c-ollama-cmd">Copiar</button></div>
          <div class="ayuda">⚠ Mientras exista <span class="mono" style="overflow-wrap:anywhere">{E(ol.ARCHIVO_RED)}</span>, Ollama queda accesible <b>sin contraseña</b>
            para cualquier equipo de la red de casa. No abras el puerto {ol.PUERTO} en el router; en el cortafuegos de ese equipo,
            ábrelo solo para tu red.</div>
          <div class="ayuda" style="margin-top:10px"><b>Para deshacerlo</b> (Ollama vuelve a escuchar solo en su equipo y con su
            contexto de serie; el robot dejará de poder usarlo, así que antes elige otro cerebro):</div>
          <div class="bloque-cmd"><pre class="cmd" id="c-ollama-deshacer">{E(ol.COMANDO_DESHACER)}</pre><button type="button" class="sec" id="c-ollama-deshacer-copiar" data-copiar="c-ollama-deshacer">Copiar</button></div></details>
      </div>
      <div id="c-clave-bloque">
      <label for="c-clave">Clave de API</label>
      <input type="password" id="c-clave" name="clave" maxlength="300" autocomplete="new-password" spellcheck="false">
      <div class="ayuda" id="c-clave-nota">La clave es de solo escritura: el panel nunca la muestra ni la devuelve.</div>
      <div class="fila-quitar" id="c-quitar-fila" hidden><button type="button" class="peligro" id="c-quitar">Quitar clave</button> <span class="ayuda">La borra del robot y la tacha en las copias del Historial.</span><div id="c-quitar-res" aria-live="polite"></div></div>
      </div>
      <script type="application/json" id="datos-cerebro">{datos_cerebro_js(cer, url_ota_txt)}</script>
      <div class="acciones"><button type="button" class="sec" id="c-probar">Probar clave y modelo</button>
        <span class="ayuda" id="c-probar-ayuda">Lista de modelos (gratis) + 1 llamada mínima como la del robot (fracción de céntimo; en Groq, otra más que pide una herramienta y lee los límites de tu cuenta). No guarda ni reinicia.</span></div>
      <div id="c-prueba" aria-live="polite"></div>
      <div class="acciones"><button type="submit" class="aplicar" id="c-guardar">Guardar y aplicar</button>
        <span class="ayuda">Vuelve a validar; si pasa: copia de seguridad, escribe, reinicia el robot y verifica (vuelta atrás automática).</span></div>
      <div id="c-resultado" aria-live="polite"></div>
    </form></section>"""


def datos_oido_js(oid: dict) -> str:
    """Datos para el JS de la tarjeta Oído. SIN claves: solo configurada/ultimos4/longitud."""
    est = oid["estado"]
    mont = oid.get("montados") or {}
    d = {"actual": est["modo"], "proveedor": est["proveedor"], "parche": oid.get("parche"),
         "proveedores": {pid: {"nombre": p["nombre"], "modelos": p["modelos"], "defecto": p["modelo_defecto"],
                               "montado": mont.get(pid), "tipo": od.tipo_de(pid),
                               "plan_gratis": bool(p.get("plan_gratis")), "aviso": p.get("aviso", ""), "pais": p.get("pais", ""),
                               "nota": p.get("nota", ""),
                               "cerebro_nombre": cb.FUNCIONALES[p["cerebro"]]["nombre"] if p.get("cerebro") in cb.FUNCIONALES else "",
                               **est["proveedores"][pid]}
                         for pid, p in od.PROVEEDORES.items()}}
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


def tarjeta_oido(oid: dict) -> str:
    """Oído (ASR): Local (Vosk) / Nube (Groq, OpenAI, Gemini). Mismo patrón seguro que Cerebro."""
    est, parche, caidas, mont = oid["estado"], oid.get("parche"), oid.get("caidas"), (oid.get("montados") or {})
    actual = est["modo"]
    parche_txt = {True: "<span class='bien'>montado en el robot ✔</span>",
                  False: "<span class='mal'>NO montado en el robot ✘ — Nube no se puede guardar hasta montarlo (Local sí)</span>"}.get(
        parche, "no se ha podido comprobar")
    gemini_txt = {True: "<span class='bien'>montado en el robot ✔</span>",
                  False: "<span class='mal'>NO montado en el robot ✘ — Gemini no se puede guardar hasta montarlo</span>"}.get(
        mont.get("gemini"), "no se ha podido comprobar")
    opciones = []
    for pid, p in od.PROVEEDORES.items():
        info = est["proveedores"][pid]
        et = p["nombre"] + (" — actual" if pid == est["proveedor"] else "") + (" — Plan gratis" if p.get("plan_gratis") else " — de pago")
        if not info["existe"] and not info.get("se_crea"):
            et += " — falta su bloque en el config"
        elif not info["url_ok"]:
            et += " — bloque con URL modificada a mano: no se usa"
        elif mont.get(pid) is False and od.tipo_de(pid) != "openai":
            et += " — falta montar su proveedor en el robot"
        attrs = (" selected" if pid == (est["proveedor"] or "groq") else "") + ("" if info["url_ok"] else " disabled")
        opciones.append(f'<option value="{E(pid)}"{attrs}>{E(et)}</option>')

    def radio(m, txt):
        act = " <span class='ayuda'>— actual</span>" if m == actual else ""
        return (f"<label class='modo'><input type='radio' name='modo' value='{m}'{' checked' if m == actual else ''}"
                f"{'' if m != 'local' or est['vosk']['ok'] else ' disabled'}><span>{txt}{act}</span></label>")
    otro = (f"<div class='avisos' style='margin:8px 0 0'>Ahora el robot usa «{E(est['modulo'] or '—')}», que no es ninguna de "
            "estas opciones: elegir una lo sustituye.</div>") if actual == "otro" else ""
    return f"""
  <section class="card k-oido ancho" id="sec-oido">{titulo("oido", "Oído", "reconocimiento de voz (ASR) · se aplica al robot")}
    <form id="oido" autocomplete="off">
      <fieldset class="modos"><legend>Dónde se pasa tu voz a texto</legend>
        {radio("local", f"<b>Local</b>&nbsp;· Vosk pequeño en este servidor <span class='mono'>({E(est['vosk']['modelo'])})</span> <span class='badge si'>por defecto</span>")}
        {radio("nube", "<b>Nube</b>&nbsp;· Groq, OpenAI o Gemini (Whisper / GPT Transcribe / Gemini Transcribe)")}
      </fieldset>{otro}
      <div class="info-modo" data-modo="local"><b>Local.</b> Sin internet: tu voz no sale de casa y no gasta cupo.
        <span class="ayuda">{E(od.LOCAL["referencia"])}</span></div>
      <div id="o-nube" hidden>
        <div class="fila2">
          <div><label for="o-proveedor">Proveedor</label>
            <select id="o-proveedor" name="proveedor">{"".join(opciones)}</select>
            <div class="ayuda" id="o-nota"></div>
            <div class="aviso-plan" id="o-aviso" hidden><span class="badge">Plan gratis</span><span id="o-aviso-txt"></span></div></div>
          <div><label for="o-modelo">Modelo</label>
            <select id="o-modelo" name="modelo"></select>
            <div class="ayuda">Idioma: <b>español, fijo</b> (<span class="mono">language: es</span>; en Gemini, <span class="mono">es-ES</span>): no intenta adivinar otro.
              Pista: «{E(od.PISTA)}», para que escriba bien el nombre del robot.</div></div>
        </div>
        <div class="avisos" style="margin:12px 0 0"><h2>Aviso de privacidad</h2><div id="o-privacidad"></div></div>
        <label for="o-clave">Clave de API</label>
        <input type="password" id="o-clave" name="clave" maxlength="300" autocomplete="new-password" spellcheck="false">
        <div class="ayuda" id="o-clave-estado"></div>
        <label class="modo" id="o-misma-l" hidden><input type="checkbox" id="o-misma" name="misma"><span id="o-misma-txt"></span></label>
        <div class="ayuda">La clave es de solo escritura: el panel nunca la muestra ni la devuelve.</div>
        <div class="fila-quitar" id="o-quitar-fila" hidden><button type="button" class="peligro" id="o-quitar">Quitar clave</button> <span class="ayuda">La borra del robot y la tacha en las copias del Historial.</span><div id="o-quitar-res" aria-live="polite"></div></div>
        <label class="modo" style="margin-top:14px"><input type="checkbox" id="o-caida" name="caida" checked><span>Si la nube falla, usar Vosk local</span></label>
        <div class="ayuda">Sin internet, tiempo máximo, límite de uso (429), clave rechazada o fallo del proveedor: esa misma frase la
          transcribe Vosk en el robot (≈0,8 s) y la conversación sigue. Vosk queda cargado en memoria (≈100 MB de RAM).
          Caídas a Vosk: <b id="o-caidas">{E(texto_caidas(caidas))}</b>.</div>
        <div class="ayuda" style="margin-top:8px">{E(od.TEXTO_PARCHE)}: {parche_txt}</div>
        <div class="ayuda">Proveedor [oido-gemini] del robot (solo para Gemini): {gemini_txt}</div>
        <script type="application/json" id="datos-oido">{datos_oido_js(oid)}</script>
        <div class="acciones"><button type="button" class="sec" id="o-probar">Probar oído</button>
          <span class="ayuda">Transcribe de verdad una frase grabada con Piper («{E(validacion_asr.TEXTO_ESPERADO)}»), la compara y mide
            cuánto tarda. En Groq gasta 10 s de audio de tu cupo; en Gemini gratis, 1 de tus 300 frases del día. No guarda ni reinicia.</span></div>
        <div id="o-prueba" aria-live="polite"></div>
      </div>
      <div class="acciones"><button type="submit" class="aplicar" id="o-guardar">Guardar y aplicar</button>
        <span class="ayuda">Nube: vuelve a probar; si pasa, copia de seguridad, escribe, reinicia el robot y verifica (vuelta atrás automática).</span></div>
      <div id="o-resultado" aria-live="polite"></div>
    </form></section>"""


def _fecha(ts) -> str:
    return datetime.datetime.fromtimestamp(ts, TZ).strftime("%d/%m/%Y %H:%M") if ts else "—"


def datos_memoria_js(mem: dict, arch: dict) -> str:
    """Datos para el JS de la tarjeta Memoria. SIN la clave de Mem0 y SIN el contenido de la memoria."""
    d = {"actual": mem["modo"], "clave_mem0": mem["clave_mem0"],
         "archivo": {"existe": arch.get("existe", False), "tam": arch.get("tam", 0),
                     "fecha": _fecha(arch.get("mtime")), "entradas": len(arch.get("entradas", []))}}
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


def tarjeta_memoria(mem: dict, est: dict, arch: dict, cer: dict) -> str:
    """Memoria de conversacion: Off / Local / Nube (Mem0). Mismo patron seguro que Cerebro."""
    pid = (cer or {}).get("proveedor") or ""
    cerebro_txt = (f"{cb.FUNCIONALES[pid]['nombre']} · {(cer or {}).get('modelo') or '—'}" if pid in cb.FUNCIONALES
                   else f"Ollama · {(cer or {}).get('modelo') or '—'}" if pid == "ollama"
                   else "el cerebro activo (no es del catálogo del panel)")
    parche = est.get("parche_montado")
    parche_txt = {True: "<span class='bien'>montado en el robot ✔</span>",
                  False: "<span class='mal'>NO montado en el robot ✘ (Local no funcionaría)</span>"}.get(
        parche, "no se ha podido comprobar")
    actual = mem["modo"]

    def radio(m, titulo, extra=""):
        marca = " checked" if m == actual else ""
        ok = mem["bloques_ok"].get(m)
        act = " <span class='ayuda'>— actual</span>" if m == actual else ""
        AUSENTE = " <span class='ayuda'>(bloque ausente en el config)</span>"
        return (f"<label class='modo'><input type='radio' name='modo' value='{m}'{marca}{'' if ok else ' disabled'}>"
                f"{titulo}{extra}{act}{'' if ok else AUSENTE}</label>")

    info_off = """<div class="info-modo" data-modo="off"><b>Off.</b> El robot no recuerda nada de una conversación a otra.
      No se guarda nada nuevo. <span class="ayuda">La memoria local que ya hubiera guardada no se borra: para eso, «Borrar» abajo.</span></div>"""
    info_local = f"""<div class="info-modo" data-modo="local" hidden><b>Local.</b>
      <ul><li>Al terminar cada conversación, el cerebro activo (ahora <b>{E(cerebro_txt)}</b>) resume lo importante y el robot lo guarda
        en un archivo de este servidor (<span class="mono">data/.memory.yaml</span>), uno por dispositivo.</li>
      <li>Nada sale de casa salvo el propio resumen, que lo hace tu cerebro de nube (el mismo proveedor que ya oye tus conversaciones).</li>
      <li>Un resumen por conversación, en segundo plano al cerrarla: <b>no añade espera</b>.</li>
      <li>El resumen (≈900 caracteres) va dentro del prompt de cada turno: unos cientos de tokens más por turno
        (cuesta más con Sonnet que con Haiku).</li>
      <li>Parche <span class="mono">[memfix]</span> (sin <span class="mono">temperature</span>, prompt en español): {parche_txt}</li></ul></div>"""
    info_nube = """<div class="info-modo" data-modo="nube" hidden><b>Nube (Mem0).</b>
      <ul><li><b>Tus conversaciones</b> (lo que dices y lo que responde el robot) se envían a Mem0 (<span class="mono">api.mem0.ai</span>) y se guardan allí, fuera de casa.</li>
      <li><b>Antes de CADA respuesta</b> el robot consulta Mem0: una llamada de red más por turno, es decir, <b>más espera</b>.</li>
      <li>El comentario del config habla de un plan gratuito de 1.000 llamadas al mes (no verificado): con una búsqueda por turno se agota rápido.</li>
      <li>La librería de Mem0 del robot envía además telemetría de uso (PostHog) salvo que se desactive.</li>
      <li>Si Mem0 no responde al arrancar, el robot registra un error: el panel lo detecta y vuelve atrás solo.</li>
      <li>Ver o borrar lo guardado en Mem0 desde aquí: fase 2 (de momento, en app.mem0.ai).</li></ul></div>"""
    k = mem["clave_mem0"]
    n = len(arch.get("entradas", []))
    estado_arch = (f"Hay memoria guardada: {n} dispositivo(s), {arch.get('tam', 0)} bytes, actualizada el {E(_fecha(arch.get('mtime')))}."
                   if arch.get("existe") else "No hay memoria local guardada.")
    return f"""
  <section class="card k-mem ancho" id="sec-memoria">{titulo("memoria", "Memoria", "recuerda entre conversaciones · se aplica al robot")}
    <form id="memoria" autocomplete="off">
      <fieldset class="modos"><legend>Modo</legend>
        {radio("off", "<b>Off</b>&nbsp;· sin memoria")}
        {radio("local", "<b>Local</b>&nbsp;· resumen en este servidor", " <span class='badge si'>recomendado</span>")}
        {radio("nube", "<b>Nube</b>&nbsp;· Mem0")}
      </fieldset>
      {info_off}{info_local}{info_nube}
      <div id="m-clave-bloque" hidden>
        <label for="m-clave">Clave de API de Mem0</label>
        <input type="password" id="m-clave" name="clave" maxlength="300" autocomplete="new-password" spellcheck="false">
        <div class="ayuda">Solo escritura: el panel nunca la muestra ni la devuelve{E(f" (guardada: ••••{k['ultimos4']}, {k['longitud']} caracteres)") if k['configurada'] else ''}.</div>
      </div>
      <div class="fila-quitar" id="m-quitar-fila" hidden><button type="button" class="peligro" id="m-quitar">Quitar clave</button> <span class="ayuda">La borra del robot y la tacha en las copias del Historial.</span><div id="m-quitar-res" aria-live="polite"></div></div>
      <script type="application/json" id="datos-memoria">{datos_memoria_js(mem, arch)}</script>
      <div class="acciones"><button type="button" class="sec" id="m-probar">Probar</button>
        <span class="ayuda">Local: 1 resumen real con el cerebro activo (fracción de céntimo). Nube: comprobar la clave (gratis). No guarda ni reinicia.</span></div>
      <div id="m-prueba" aria-live="polite"></div>
      <div class="acciones"><button type="submit" class="aplicar" id="m-guardar">Guardar y aplicar</button>
        <span class="ayuda">Vuelve a comprobar; si pasa: copia de seguridad, escribe, reinicia el robot y verifica (vuelta atrás automática).</span></div>
      <div id="m-resultado" aria-live="polite"></div>
    </form>
    <div class="local-sec"><h3>Memoria local guardada</h3>
      <div class="avisos" style="margin:6px 0 10px"><b>Datos personales.</b> Es lo que el robot ha apuntado de las personas que hablan con él.
        Solo se muestra al pulsar «Ver» y no se guarda en el navegador.</div>
      <div id="m-archivo">{estado_arch}</div>
      <div class="acciones"><button type="button" class="sec" id="m-ver-btn">Ver memoria guardada</button>
        <button type="button" class="peligro" id="m-borrar">Borrar memoria guardada</button>
        <span class="ayuda">Borra solo <span class="mono">data/.memory.yaml</span>, sin copia de seguridad y sin reiniciar. Solo con el robot libre (sin conversación y 60 s sin actividad).</span></div>
      <div id="m-ver" aria-live="polite"></div><div id="m-borrado" aria-live="polite"></div>
    </div></section>"""


def tarjeta_conectar(url: str) -> str:
    """[9] Conectar tu robot: la dirección OTA con botón Copiar, los pasos y si se ha conectado algún robot."""
    caja = (f'<div class="fila-copiar"><input type="text" id="ota-url" class="mono" value="{E(url)}" readonly '
            f'aria-label="Dirección OTA"><button type="button" class="sec" id="ota-copiar">Copiar</button></div>'
            if url else "<div class='avisos'>No encuentro la dirección OTA en el config (server.vision_explain). "
                        "Repite <span class='mono'>bash setup.sh</span>.</div>")
    return f"""
  <section class="card k-gris ancho" id="sec-conectar">{titulo("conectar", "Conectar tu robot", "dirección OTA para su portal wifi")}
    {caja}
    <p id="ota-estado" class="ayuda" aria-live="polite">Comprobando si se ha conectado algún robot…</p>
    <ol class="pasos ayuda">
      <li>Pon el robot en modo configuración wifi: pulsa <b>BOOT</b> mientras arranca (en algunas Waveshare, <b>3 veces PWR</b>).</li>
      <li>Conéctate a la red que crea el robot (<span class="mono">Xiaozhi-XXXX</span> con el firmware oficial, <span class="mono">Latiddo-XXXX</span> con el firmware de Latiddo; el nombre puede variar según el firmware) y abre <span class="mono">http://192.168.4.1</span>.</li>
      <li>En <b>Avanzado</b>, pega esta dirección en <b>URL OTA personalizada</b> (con la barra final) y pulsa <b>Guardar</b>.</li>
      <li>En <b>Configuración Wi-Fi</b>, elige tu red y pulsa <b>Conectar</b> (o apaga y enciende el robot).</li>
    </ol>
  </section>"""


def fila_resumen(s: dict, mem, vad=None) -> str:
    """ARRIBA: 4 tarjetas compactas de solo lectura. Cada una es un enlace a su tarjeta editable."""
    c, v, o = s["cerebro"], s["voz"], s["oido"]

    def tarjeta(icono, color, destino, etiqueta, valor, donde, l1, l2):
        valor, l1, l2 = str(valor), str(l1), str(l2)
        return (f'<a class="res k-{color}" href="#{destino}" title="Ir a {E(etiqueta)}">'
                f'<span class="et">{ico(icono)}{E(etiqueta)}{badge_res(donde)}</span>'
                f'<span class="val" title="{E(valor)}">{E(valor)}</span>'
                f'<span class="dato mono" title="{E(l1)}">{E(l1)}</span>'
                f'<span class="dato mono" title="{E(l2)}">{E(l2)}</span></a>')

    if vad and vad.get("ok"):
        l2_oido = f"VAD: {o['vad']} · perfil " + (vd.PERFILES[vad["perfil"]]["nombre"] if vad["perfil"] else "personalizado")
    else:
        l2_oido = f"detección de voz: {o['vad']} ({o['vad_tipo']})"
    clave_c = " · ".join(f"{k} {val}" for k, val in c["claves"][:1]) or f"conexión {c['via']}"
    motor = str(v["motor"])  # «EdgeTTS (Microsoft)» -> «EdgeTTS · Microsoft» (sin repetir el modulo)
    l1_voz = (motor.replace(" (", " · ").rstrip(")") if motor.startswith(str(v["modulo"]))
              else f"{v['modulo']} · {motor}")
    if v.get("es_piper"):
        l2_voz = f"velocidad {v['velocidad']} · {v['donde'][1]}"
    else:
        claves_v = " · ".join(f"{k} {val}" for k, val in v["claves"][:1])
        l2_voz = (claves_v or "sin clave") + (" · necesita internet" if v["donde"][0] == "nube" else "")

    if mem:
        est, arch = mem["estado"], mem["archivo"]
        modo = est.get("modo") or ""
        valor_m = {"off": "Off · sin memoria", "local": "Local · resumen", "nube": "Nube · Mem0"}.get(modo, "—")
        if modo == "local":
            n = len(arch.get("entradas", []))
            l2_m = "resume el cerebro activo · " + (f"{n} dispositivo(s)" if arch.get("existe") else "nada guardado aún")
        elif modo == "nube":
            k = est.get("clave_mem0") or {}
            l2_m = f"api_key ••••{k.get('ultimos4', '')}" if k.get("configurada") else "api_key sin configurar"
        else:
            l2_m = "no guarda nada entre conversaciones"
        donde_m = (modo if modo in ("local", "nube") else "off", "")
        l1_m = f"módulo {est.get('modulo') or '—'}"
    else:
        valor_m, donde_m, l1_m, l2_m = "—", ("off", ""), "no se ha podido leer", ""

    return f"""
<nav class="resumen" aria-label="Resumen técnico">
  {tarjeta("cerebro", "cerebro", "sec-cerebro", "Cerebro", c["modelo"], c["donde"], f"{c['modulo']} · {c['proveedor']}", clave_c)}
  {tarjeta("voz", "voz", "sec-voz", "Voz", v.get("nombre") or v["voz"], v["donde"], l1_voz, l2_voz)}
  {tarjeta("oido", "oido", "sec-oido", "Oído", o["modelo"], o["donde"], f"{o['modulo']} · {o['tipo']}", l2_oido)}
  {tarjeta("memoria", "mem", "sec-memoria", "Memoria", valor_m, donde_m, l1_m, l2_m)}
</nav>"""


AYUDA_GUARDAR = ("Valida, hace copia de seguridad, escribe y reinicia el robot. Si no arranca sano, vuelve atrás solo. "
                 "Personalidad, Tiempo y Voz se guardan juntas: si hay cambios sin aplicar en otra de ellas, te lo dirá antes.")


def _guardar(tarjeta: str) -> str:
    return (f'<div class="acciones"><button type="button" class="aplicar" data-guardar="{tarjeta}">Guardar y aplicar</button>'
            f'<span class="ayuda">{E(AYUDA_GUARDAR)}</span></div>'
            f'<div class="resultado" id="r-{tarjeta}" aria-live="polite"></div>')


def tarjeta_personalidad(p: dict) -> str:
    return f"""
  <section class="card k-pers ancho" id="sec-personalidad">{titulo("personalidad", "Personalidad", "prompt del agente · se aplica al robot")}
    <label for="prompt">Prompt del agente</label>
    <textarea id="prompt" name="prompt" form="editar" maxlength="8000" required>{E(p['prompt'])}</textarea>
    <div class="ayuda">Plantilla que lo envuelve: <span class="mono">{E(str(p['plantilla']))}</span> (no editable aquí).</div>
    {_guardar("personalidad")}
  </section>"""


def tarjeta_tiempo(t: dict) -> str:
    return f"""
  <section class="card k-tiempo" id="sec-tiempo">{titulo("tiempo", "Tiempo", "se aplica al robot")}
    <label for="ciudad">Ciudad por defecto</label>
    <input type="text" id="ciudad" name="ciudad" form="editar" maxlength="80" required value="{E(str(t['ciudad']))}">
    <div class="ayuda">La usa el plugin <span class="mono">get_weather</span> (Open-Meteo, en el servidor) cuando no se dice otra ciudad.</div>
    {_guardar("tiempo")}
  </section>"""


def tarjeta_voz(campos: dict, instaladas, hw: dict, nota_voces: str) -> str:
    motor_act = campos["motor"] or "piper"
    edge = MOTORES["edge"]
    return f"""
  <section class="card k-voz" id="sec-voz">{titulo("voz", "Voz", "motor y voz · se aplica al robot")}
    <label for="motor">Motor TTS</label>
    <select id="motor" name="motor" form="editar" required>{opciones_motor(motor_act, hw.get('gpu'))}</select>
    <div class="ayuda">Kokoro y XTTS: próximamente. Hardware del servidor: en «Avanzado».</div>
    <div class="avisos" id="aviso-edge"{'' if motor_act == 'edge' else ' hidden'} style="margin:12px 0 0">
      <h2>Aviso de privacidad · {E(edge['nombre'])}</h2><div>{E(edge.get('privacidad', ''))}</div></div>
    <div class="fila">
      <div><label for="voz">Voz del motor</label>
        <select id="voz" name="voz" form="editar" required>{opciones_voz(motor_act, campos['voz'], instaladas)}</select>
        <div class="ayuda" id="nota-voz">{E(nota_voces) if motor_act == 'piper' else 'Voces neuronales de Microsoft (necesita internet).'}</div></div>
      <div><label for="velocidad">Velocidad</label>
        <input type="number" id="velocidad" name="velocidad" form="editar" min="0.8" max="1.3" step="0.05" required value="{E(str(campos['velocidad']))}"{'' if motor_act == 'piper' else ' disabled'}>
        <div class="ayuda" id="nota-vel">{'De 0.8 a 1.3 (1 = normal)' if motor_act == 'piper' else 'La velocidad solo se aplica a Piper.'}</div></div>
    </div>
    <script type="application/json" id="datos-motores">{datos_js(campos, instaladas)}</script>
    <div hidden id="nota-piper">{E(nota_voces)}</div>
    <div class="acciones"><button type="button" class="sec" id="probar">▶ Probar voz</button>
      <span class="ayuda">Lee una frase con la voz y velocidad elegidas, sin guardar ni reiniciar.</span></div>
    <div id="prueba" aria-live="polite"></div>
    {_guardar("voz")}
  </section>"""


def datos_vad_js(est: dict) -> str:
    d = {"actual": est["perfil"], "perfiles": {pid: {"nombre": p["nombre"], "texto": vd.texto_valores(vd.valores_de(pid))}
                                               for pid, p in vd.PERFILES.items()}}
    return json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")


def tarjeta_vad(est: dict) -> str:
    """Escucha (VAD): 3 perfiles de SileroVAD. Mismo pipeline que el resto (backup, validar, reiniciar, verificar)."""
    actual = est["perfil"]
    if actual:
        txt_actual = f"<b>{E(vd.PERFILES[actual]['nombre'])}</b> · <span class='mono'>{E(est['texto'])}</span>"
    else:
        txt_actual = (f"<b>Personalizado</b> · <span class='mono'>{E(est['texto'])}</span> "
                      "(no coincide con ningún perfil: elegir uno lo sustituye)")
    cabecera = f"""{titulo("oido", "Escucha (VAD)", "cuándo empieza y acaba una frase · se aplica al robot")}
    <div class="ayuda" style="margin:0 0 8px">El detector de voz (SileroVAD) decide en el servidor cuándo empiezas a hablar
      y cuándo has terminado. Valores: <span class="mono">threshold / threshold_low / min_silence_duration_ms</span>.</div>
    <div id="v-actual">Actual: {txt_actual}</div>"""
    if not est["ok"]:
        return f"""
  <section class="card k-gris" id="sec-vad">{cabecera}
    <div class="avisos" style="margin:12px 0 0">El robot no usa SileroVAD (usa «{E(est['modulo'] or '—')}») o su bloque no tiene
      las tres claves: el panel no lo cambia.</div></section>"""
    opciones = []
    for pid, p in vd.PERFILES.items():
        marca = " checked" if pid == actual else ""
        opciones.append(
            f"<label class='modo'><input type='radio' name='perfil' value='{pid}'{marca}>"
            f"<b>{E(p['nombre'])}</b>&nbsp;· <span class='mono'>{E(vd.texto_valores(vd.valores_de(pid)))}</span>"
            f"<span class='ayuda v-act' data-p='{pid}'{'' if pid == actual else ' hidden'}>— actual</span></label>"
            f"<div class='ayuda perfil-desc'>{E(p['descripcion'])} <i>({E(p['espera'])})</i></div>")
    return f"""
  <section class="card k-gris" id="sec-vad">{cabecera}
    <form id="vad" autocomplete="off">
      <fieldset class="modos" style="margin-top:10px"><legend>Perfil</legend>{"".join(opciones)}</fieldset>
      <div class="avisos" style="margin:8px 0 0"><b>Tele y voces de fondo.</b> {E(vd.AVISO_TELE)}</div>
      <script type="application/json" id="datos-vad">{datos_vad_js(est)}</script>
      <div class="acciones"><button type="submit" class="aplicar" id="v-guardar">Guardar y aplicar</button>
        <span class="ayuda">Copia de seguridad, escribe solo esos 3 valores, reinicia el robot y verifica (vuelta atrás automática).</span></div>
      <div class="resultado" id="v-resultado" aria-live="polite"></div>
    </form></section>"""


def tarjeta_historial() -> str:
    """Historial de cambios: la lista y los botones los pinta el JS al abrir «Avanzado» (GET /api/historial)."""
    return f"""
  <section class="card k-gris" id="sec-historial">{titulo("historial", "Historial de cambios", "últimos guardados · se aplica al robot")}
    <div class="ayuda" style="margin:0 0 8px">Cada guardado del panel deja una copia de cómo estaba todo <b>justo antes</b>.
      «Volver a esta versión» deshace ese guardado y los posteriores: hace su propia copia (también se puede deshacer),
      escribe, reinicia el robot y verifica. Solo con el robot libre (sin conversación y 60 s sin actividad).</div>
    <div id="h-lista" aria-live="polite">Se carga al abrir «Avanzado».</div>
    <div class="resultado" id="h-resultado" aria-live="polite"></div>
  </section>"""


def tarjeta_clave() -> str:
    """Cambiar la contraseña del panel (mejora 20): la web comprueba y calcula la huella; el aplicador la escribe."""
    return f"""
  <section class="card k-gris" id="sec-clave">{titulo("candado", "Cambiar contraseña", "del panel · el usuario sigue siendo el mismo")}
    <div class="ayuda" style="margin:0 0 4px">Usuario: <b class="mono">{E(USUARIO)}</b> (no cambia). Mínimo {cp.MIN_LARGO} caracteres:
      letras sin tildes ni «ñ», números, espacios o símbolos. Se guarda solo su huella (como hace <span class="mono">setup.sh</span>),
      sin reiniciar el robot. Al cambiarla, el navegador te pedirá entrar de nuevo con la nueva.</div>
    <form id="clave-form" autocomplete="on">
      <input type="text" name="username" autocomplete="username" value="{E(USUARIO)}" hidden readonly>
      <label for="cl-actual">Contraseña actual</label>
      <input type="password" id="cl-actual" autocomplete="current-password" maxlength="{cp.MAX_LARGO}" required>
      <label for="cl-nueva">Nueva contraseña</label>
      <input type="password" id="cl-nueva" autocomplete="new-password" minlength="{cp.MIN_LARGO}" maxlength="{cp.MAX_LARGO}" required>
      <label for="cl-repetir">Repite la nueva</label>
      <input type="password" id="cl-repetir" autocomplete="new-password" minlength="{cp.MIN_LARGO}" maxlength="{cp.MAX_LARGO}" required>
      <div class="acciones" style="margin-top:12px"><button type="submit" id="cl-cambiar">Cambiar contraseña</button></div>
      <div class="resultado" id="cl-resultado" aria-live="polite"></div>
    </form>
    <div class="ayuda" style="margin:10px 0 0">¿La has olvidado? En el equipo del servidor, en la carpeta de Latiddo:
      <span class="mono">bash setup.sh --nueva-clave-panel</span> genera otra y deja de valer la de aquí.
      «Volver a esta versión» del historial no cambia la contraseña.</div>
  </section>"""


def tarjeta_local_hw(eq: dict, hw: dict) -> str:
    return f"""
  <section class="card k-gris" id="sec-local">{titulo("hardware", "Local (Ollama) y hardware", "en desarrollo")}
    <div class="ayuda" style="margin:0 0 6px">GPU según el aplicador: {E(hw.get('detalle', '—'))}.</div>
    {seccion_local(eq)}
  </section>"""


def tarjeta_estado(s: dict, oid=None) -> str:
    pila = s["pila"]
    caidas = ""
    if oid and (oid["estado"]["modo"] == "nube" or (oid.get("caidas") or {}).get("hoy")):
        on = oid["estado"]["modo"] == "nube" and oid["estado"].get("caida_vosk", True)
        caidas = (f"<div class='ayuda' id='estado-caidas' style='margin:0 0 12px'>Oído: caídas a Vosk "
                  f"<b>{E(texto_caidas(oid.get('caidas')))}</b>" + ("" if on else " · la caída a Vosk está apagada") + ".</div>")
    n_local = sum(1 for r in pila if r["donde"][0] == "local")
    n_nube = sum(1 for r in pila if r["donde"][0] == "nube")
    filas = "".join(
        f"<tr><td>{E(r['funcion'])}</td><td class='mono'>{E(str(r['modulo'] or '—'))}</td>"
        f"<td>{E(str(r['detalle']))}</td><td>{badge(r['donde'])}</td></tr>" for r in pila)
    return f"""
  <section class="card k-gris" id="sec-estado">{titulo("estado", "Estado", "robot y pila local frente a nube")}
    <div id="estado-robot" class="ayuda" style="margin:0 0 12px" aria-live="polite">Estado del robot: se consulta al abrir «Avanzado».</div>{caidas}
    <div class="sum"><span class="badge local">{n_local} en local</span>
    <span class="badge nube">{n_nube} en la nube</span><span class="badge off">{len(pila) - n_local - n_nube} desactivados o sin configurar</span></div>
    <div class="tabla"><table><thead><tr><th>Función</th><th>Módulo</th><th>Detalle</th><th>Dónde corre</th></tr></thead>
    <tbody>{filas}</tbody></table></div></section>"""


def tarjeta_acerca() -> str:
    """Acerca de: versión, licencias y atribuciones (app/acerca.py + licencias de las voces de app/motores.json)."""
    enlace = lambda u: f"<a href='{E(u)}' target='_blank' rel='noopener noreferrer'>{E(u)}</a>"
    comp = "".join(f"<tr><td>{E(n)}</td><td>{E(para)}</td><td>{E(lic)}</td><td>{enlace(u)}</td></tr>"
                   for n, para, lic, u in ac.COMPONENTES)
    voces = "".join(f"<tr><td>{E(m)}</td><td>{E(nombre)} <span class='mono'>{E(vid)}</span></td><td>{E(lic)}</td></tr>"
                    for m, vid, nombre, lic in ac.voces_catalogo(CATALOGO["motores"]))
    sharvard = "".join(f"<p class='ayuda' style='margin:0 0 6px'>{E(x)}</p>" for x in ac.SHARVARD)
    otras = "".join(f"<li>{E(x)}</li>" for x in ac.OTRAS_ATRIBUCIONES)
    return f"""
  <section class="card k-gris" id="sec-acerca">{titulo("acerca", "Acerca de", "versión, licencias y atribuciones")}
    <div style="margin:0 0 8px">Latiddo server <b id="acerca-version">{E(ac.VERSION)}</b></div>
    <div class="ayuda" style="margin:0 0 12px">{E(ac.LICENCIA_LATIDDO)}</div>
    <h3 style="margin:12px 0 6px;font-size:14px">Componentes de terceros</h3>
    <div class="tabla"><table><thead><tr><th>Componente</th><th>Para qué</th><th>Licencia</th><th>Dónde</th></tr></thead>
    <tbody>{comp}</tbody></table></div>
    <h3 style="margin:16px 0 6px;font-size:14px">Voz Sharvard (atribución)</h3>
    <div id="acerca-sharvard">{sharvard}</div>
    <h3 style="margin:16px 0 6px;font-size:14px">Voces del catálogo</h3>
    <ul class="ayuda" style="margin:0 0 8px">{otras}</ul>
    <div class="tabla"><table><thead><tr><th>Motor</th><th>Voz</th><th>Licencia</th></tr></thead>
    <tbody>{voces}</tbody></table></div>
  </section>"""


def render(s: dict, mtime, instaladas=None, campos=None, hw=None, cer=None, mem=None, vad=None, mus=None, oid=None) -> str:
    nota_voces = ("No se ha podido consultar Piper: no sé qué voces están descargadas." if instaladas is None
                  else f"Piper: {len(instaladas)} voces descargadas; las demás se bajan la primera vez (puede tardar).")
    hw = hw or {"gpu": None, "detalle": "no se ha podido comprobar"}

    avisos = ""
    if s["avisos"]:
        items = "".join(f"<li>{E(a)}</li>" for a in s["avisos"])
        avisos = f"<section class='avisos'><h2>Avisos de configuración</h2><ul>{items}</ul></section>"

    body = f"""
{avisos}
{fila_resumen(s, mem, vad)}
<div class="editables">
  <form id="editar" autocomplete="off" hidden></form>
{tarjeta_conectar(s.get("url_ota", ""))}
{tarjeta_personalidad(s["personalidad"])}
{tarjeta_tiempo(s["tiempo"])}
{tarjeta_voz(campos, instaladas, hw, nota_voces)}
{tarjeta_cerebro(cer, s.get("url_ota", "")) if cer else ""}
{tarjeta_oido(oid) if oid else ""}
{tarjeta_memoria(mem["estado"], mem["aplicador"], mem["archivo"], cer) if mem else ""}
{tarjeta_musica(mus) if mus else ""}
</div>

<details class="avanzado k-gris" id="avanzado">
  <summary>{ico("avanzado")}<span>Avanzado</span><span class="sub">· extensions, escucha, historial, contraseña, local y hardware, estado, acerca de</span><span class="flecha" aria-hidden="true">▾</span></summary>
  <div class="av-cuerpo">
{tarjeta_extensions(s, mus)}
{tarjeta_vad(vad) if vad else ""}
{tarjeta_historial()}
{tarjeta_clave()}
{tarjeta_local_hw(eqp.equipo(hw.get('gpu')), hw)}
{tarjeta_estado(s, oid)}
{tarjeta_acerca()}
  </div>
</details>"""
    body += (f"<footer>Leído de <span class='mono'>.config.yaml</span> · última modificación "
             f"{E(mtime.strftime('%d/%m/%Y %H:%M'))} · las claves se muestran enmascaradas</footer>")
    return page(body + JS)


# r"""...""": cadena raw para que los \n lleguen al navegador como escapes de JS
# (sin la r, Python los convertia en saltos reales y el <script> no compilaba).
JS = r"""<script>
// ---------------------------------------------------------------- Personalidad, Tiempo y Voz
// Los campos viven en tres tarjetas pero son UN formulario (atributo form="editar") y UN endpoint
// (/api/aplicar, con los 5 valores). Cada «Guardar y aplicar» valida, avisa de qué cambios se aplicarán
// (también los pendientes de las otras dos tarjetas) y envía.
const f = document.getElementById('editar');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// [12] «Quitar clave» (Cerebro, Oído y Mem0): confirmación, POST /api/claves/quitar y recarga. Nunca envía ni recibe la clave.
window.latiddoQuitar = (pre, info, cambian) => {
  const fila = document.getElementById(pre + '-quitar-fila'), btn = document.getElementById(pre + '-quitar'),
        res = document.getElementById(pre + '-quitar-res');
  if (!fila || !btn || !res) return;
  const pintar = () => { fila.hidden = !info().mostrar; res.textContent = ''; };
  for (const el of cambian) el.addEventListener('change', pintar);
  pintar();
  btn.addEventListener('click', async () => {
    const i = info(); if (!i.mostrar) return;
    if (!confirm('Quitar la clave de ' + i.nombre + '.\n\n' + (i.uso ? i.uso + '\n\n' : '') +
        'Se borra del robot y se sustituye por un marcador en las copias del Historial: restaurar una versión que la usaba ' +
        'pedirá volver a ponerla.\n\nEl robot se reiniciará (unos segundos). ¿Seguir?')) return;
    btn.disabled = true; res.innerHTML = '<span class="ayuda">Quitando la clave y reiniciando el robot…</span>';
    try {
      const r = await fetch('/api/claves/quitar', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                   body: JSON.stringify({tarjeta: i.tarjeta, proveedor: i.proveedor})});
      const d = await r.json();
      res.innerHTML = (d.ok ? '<b class="bien">Clave quitada.</b> <span class="ayuda">Recargando…</span>'
                            : '<b class="mal">' + esc(d.error || 'No se ha quitado la clave.') + '</b>') +
        '<ol>' + (d.pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('') + '</ol>';
      if (d.ok) setTimeout(() => location.reload(), 4000);
    } catch (e) { res.innerHTML = '<b class="mal">No se ha podido contactar con el panel.</b>'; }
    finally { btn.disabled = false; }
  });
};
const GRUPOS = {personalidad: ['prompt'], tiempo: ['ciudad'], voz: ['motor', 'voz', 'velocidad']};
const NOMBRE_GRUPO = {personalidad: 'Personalidad', tiempo: 'Tiempo', voz: 'Voz'};
const valores = () => ({prompt: f.elements.prompt.value, ciudad: f.elements.ciudad.value, motor: f.elements.motor.value,
                        voz: f.elements.voz.value, velocidad: parseFloat(f.elements.velocidad.value)});
let guardado = valores();
const cambiados = (v) => Object.keys(GRUPOS).filter(g => GRUPOS[g].some(k => v[k] !== guardado[k]));
const lista = (gs) => gs.map(g => NOMBRE_GRUPO[g]).join(gs.length > 1 ? ' y ' : '');
f.addEventListener('submit', (ev) => ev.preventDefault());  // nunca se envia de forma nativa

for (const btn of document.querySelectorAll('button[data-guardar]')) {
  const grupo = btn.dataset.guardar, out = document.getElementById('r-' + grupo);
  btn.addEventListener('click', async () => {
    if (!f.reportValidity()) return;
    const v = valores(), cg = cambiados(v);
    if (!cg.includes(grupo)) {
      const otros = cg.length ? ' Hay cambios sin aplicar en ' + lista(cg) + ': usa su botón.' : '';
      out.innerHTML = '<span class="ayuda">No hay cambios en ' + NOMBRE_GRUPO[grupo] + '.' + esc(otros) + '</span>';
      return;
    }
    let aviso = 'Se aplicarán los cambios de: ' + lista(cg) + '.';
    if (cg.length > 1) aviso += '\n(Incluye cambios sin aplicar de otra tarjeta.)';
    aviso += '\n\nEsto reinicia el robot unos segundos.';
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    const botones = document.querySelectorAll('button[data-guardar]');
    for (const b of botones) b.disabled = true;
    for (const g of Object.keys(GRUPOS)) document.getElementById('r-' + g).textContent = '';
    out.innerHTML = 'Aplicando… (puede tardar hasta un minuto)';
    try {
      const r = await fetch('/api/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({prompt: v.prompt, ciudad: v.ciudad, velocidad: v.velocidad, motor: v.motor, voz: v.voz})});
      const d = await r.json();
      const pasos = (d.pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('');
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: ' + esc(lista(cg)) + '.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      out.innerHTML = titulo + '<ol>' + pasos + '</ol>' + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
      if (d.ok) guardado = v;
    } catch (e) {
      out.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { for (const b of botones) b.disabled = false; }
  });
}

// Probar voz: sintetiza con el motor elegido y reproduce aqui. No guarda ni reinicia nada.
const probar = document.getElementById('probar'), prueba = document.getElementById('prueba');
let audioUrl = null;
probar.addEventListener('click', async () => {
  probar.disabled = true;
  prueba.textContent = selMotor.value === 'piper' ? 'Sintetizando… (si la voz no está descargada, la primera vez puede tardar un minuto)'
                                                   : 'Sintetizando con Microsoft…';
  try {
    const r = await fetch('/api/probar-voz', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({motor: f.elements.motor.value, voz: f.elements.voz.value,
                            velocidad: parseFloat(f.elements.velocidad.value)})});
    if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.error || ('HTTP ' + r.status)); }
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    audioUrl = URL.createObjectURL(await r.blob());
    await new Audio(audioUrl).play();
    prueba.innerHTML = '<span class="bien">Reproduciendo ' + esc(f.elements.voz.value) + '.</span> No se ha guardado nada.';
  } catch (e) {
    prueba.innerHTML = '<span class="mal">No se ha podido probar la voz: ' + esc(e.message) + '</span>';
  } finally { probar.disabled = false; }
});

// Motor TTS: al cambiarlo, la lista de voces pasa a las de ESE motor (preseleccionando la que ya tenga
// configurada), se muestra el aviso de privacidad de Edge y la velocidad solo queda activa con Piper.
const datos = JSON.parse(document.getElementById('datos-motores').textContent);
const selMotor = f.elements.motor, selVoz = f.elements.voz;
selMotor.addEventListener('change', () => {
  const m = selMotor.value, info = datos.motores[m];
  if (!info) return;
  selVoz.innerHTML = '';
  for (const [id, txt, bloqueada] of info.voces) {
    const o = document.createElement('option'); o.value = id; o.textContent = txt; o.disabled = !!bloqueada;
    if (id === datos.configuradas[m]) o.selected = true;
    selVoz.appendChild(o);
  }
  const esPiper = m === 'piper';
  document.getElementById('aviso-edge').hidden = m !== 'edge';
  f.elements.velocidad.disabled = !esPiper;
  document.getElementById('nota-vel').textContent = esPiper ? 'De 0.8 a 1.3 (1 = normal)' : 'La velocidad solo se aplica a Piper.';
  document.getElementById('nota-voz').textContent = esPiper ? document.getElementById('nota-piper').textContent
    : 'Voces neuronales de Microsoft (necesita internet).';
  prueba.textContent = '';
});

// ---------------------------------------------------------------- Avanzado (plegable, cerrado por defecto)
// Si un enlace (p. ej. a Escucha o Estado) apunta dentro de Avanzado, se abre antes de bajar.
// Al abrirlo por primera vez se consulta el estado del robot (solo lectura).
const av = document.getElementById('avanzado');
const abrirSiDentro = (hash) => { const t = hash && hash.length > 1 && document.getElementById(decodeURIComponent(hash.slice(1)));
  if (t && av.contains(t) && !av.open) av.open = true; };
for (const a of document.querySelectorAll('a.res')) a.addEventListener('click', () => abrirSiDentro(a.getAttribute('href')));
window.addEventListener('hashchange', () => abrirSiDentro(location.hash));
abrirSiDentro(location.hash);
let estadoPedido = false;
av.addEventListener('toggle', async () => {
  if (!av.open || estadoPedido) return;
  estadoPedido = true;
  const el = document.getElementById('estado-robot');
  el.textContent = 'Consultando el estado del robot…';
  try {
    const e = await (await fetch('/api/estado')).json();
    const act = e.segundos_desde_actividad == null ? 'sin actividad reciente en el log'
      : 'última actividad hace ' + e.segundos_desde_actividad + ' s';
    el.innerHTML = 'Robot (<span class="mono">xiaozhi-esp32-server</span>): <b>' + esc(e.estado || 'desconocido') + '</b>' +
      (e.iniciado ? ' · arrancado ' + esc(e.iniciado) : '') + ' · ' + esc(act) + '.';
  } catch (_) { el.textContent = 'No se ha podido consultar el estado del robot.'; estadoPedido = false; }
});

// ---------------------------------------------------------------- Historial de cambios
const hLista = document.getElementById('h-lista'), hRes = document.getElementById('h-resultado');
const hPasos = (pasos) => '<ol>' + (pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('') + '</ol>';
async function cargarHistorial() {
  if (!hLista) return;
  hLista.textContent = 'Cargando el historial…';
  try {
    const d = await (await fetch('/api/historial')).json();
    if (!d.ok) { hLista.textContent = 'No se ha podido leer el historial' + (d.error ? ' (' + d.error + ')' : '') + '.'; return; }
    if (!d.entradas.length) { hLista.textContent = 'Aún no hay guardados del panel.'; return; }
    hLista.innerHTML = '<ul class="h-lista">' + d.entradas.map((e, i) => e.evento
      ? '<li class="h-item"><div class="h-txt"><b>' + esc(e.fecha) + '</b> · ' + esc(e.tarjeta) +
        '<div class="ayuda">Solo se anota que se cambió: la contraseña no se guarda ni se muestra. No hay versión a la que volver.</div></div></li>'
      : '<li class="h-item"><div class="h-txt"><b>' + esc(e.fecha) + '</b>' + (e.tarjeta ? ' · ' + esc(e.tarjeta) : '') +
      (e.resultado && e.resultado !== 'aplicado' ? ' <span class="badge lento">' + esc(e.resultado_texto) + '</span>' : '') +
      '<div class="ayuda">Ese guardado cambió: ' + esc((e.resumen || []).join(' · ')) + (e.deducido ? ' <i>(deducido comparando copias)</i>' : '') + '</div></div>' +
      (e.es_actual ? '<button type="button" class="sec" disabled>Es la versión actual</button>'
                   : '<button type="button" class="sec h-volver" data-i="' + i + '">Volver a esta versión</button>') + '</li>').join('') + '</ul>';
    for (const b of hLista.querySelectorAll('.h-volver')) b.addEventListener('click', () => volverA(d.entradas[+b.dataset.i], b));
  } catch (_) { hLista.textContent = 'No se ha podido leer el historial.'; }
}
async function volverA(e, boton, confirmarClaves = false) {
  if (!confirmarClaves && !confirm('¿Volver a la versión de antes del guardado de ' + e.fecha + '?\nSe deshace ese guardado y los posteriores. El robot se reiniciará.')) return;
  for (const b of hLista.querySelectorAll('button')) b.disabled = true;
  hRes.innerHTML = 'Volviendo a la versión de antes de ' + esc(e.fecha) + '… (copia, escribir, reiniciar y verificar: hasta 1 minuto)';
  let d;
  try {
    const r = await fetch('/api/historial/restaurar', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                       body: JSON.stringify({copia: e.copia, confirmar_claves: confirmarClaves})});
    d = await r.json();
  } catch (_) { hRes.innerHTML = '<span class="mal">No se ha podido contactar con el panel.</span>'; await cargarHistorial(); return; }
  if (d.necesita_confirmacion) {
    if (confirm('Esa versión usa una clave de API distinta de la actual en: ' + (d.claves || []).join(', ') +
                '.\nSi sigues, el robot volverá a usar la clave guardada en esa versión (no se muestra).\n¿Seguir?')) return volverA(e, boton, true);
    hRes.innerHTML = '<span class="ayuda">Cancelado: no se ha cambiado nada.</span>'; await cargarHistorial(); return;
  }
  const titulo = d.ok ? '<span class="bien">Hecho: el robot usa ya la versión de antes de ' + esc(e.fecha) + '.</span>'
    : d.sin_cambios ? '<span class="ayuda">Esa versión es igual que la actual: no se ha cambiado nada.</span>'
    : d.rollback ? '<span class="mal">El robot no arrancó bien con esa versión: se ha vuelto a la de antes.</span>'
    : '<span class="mal">No se ha cambiado nada.</span>';
  hRes.innerHTML = titulo + hPasos(d.pasos) + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
  await cargarHistorial();
}
// ---------------------------------------------------------------- Cambiar contraseña del panel
const clForm = document.getElementById('clave-form');
if (clForm) {
  const clRes = document.getElementById('cl-resultado'), clBtn = document.getElementById('cl-cambiar');
  const clCampo = (id) => document.getElementById(id);
  const MIN_CLAVE = clCampo('cl-nueva').minLength || 10;
  async function cambiarClave(confirmarComun) {
    const actual = clCampo('cl-actual').value, nueva = clCampo('cl-nueva').value, repetir = clCampo('cl-repetir').value;
    if (nueva !== repetir) { clRes.innerHTML = '<span class="mal">Las dos contraseñas nuevas no coinciden.</span>'; return; }
    if (nueva.length < MIN_CLAVE) { clRes.innerHTML = '<span class="mal">La nueva contraseña debe tener al menos ' + MIN_CLAVE + ' caracteres.</span>'; return; }
    clBtn.disabled = true; clRes.textContent = 'Comprobando y guardando…';
    let d;
    try {
      const r = await fetch('/api/clave-panel', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                 body: JSON.stringify({actual, nueva, repetir, confirmar_comun: confirmarComun})});
      d = await r.json();
    } catch (_) { clBtn.disabled = false; clRes.innerHTML = '<span class="mal">No se ha podido contactar con el panel: no se ha cambiado nada.</span>'; return; }
    clBtn.disabled = false;
    if (d.comun && !confirmarComun) {
      if (confirm(d.aviso + '\n\n¿Usarla de todas formas?')) return cambiarClave(true);
      clRes.innerHTML = '<span class="ayuda">Cancelado: no se ha cambiado nada. Prueba con una más larga o menos previsible.</span>'; return;
    }
    if (!d.ok) {
      if (d.campo === 'actual') { clCampo('cl-actual').value = ''; clCampo('cl-actual').focus(); }
      clRes.innerHTML = '<span class="mal">' + esc(d.error || 'No se ha cambiado nada.') + '</span>'; return;
    }
    for (const id of ['cl-actual', 'cl-nueva', 'cl-repetir']) clCampo(id).value = '';
    clBtn.disabled = true;
    clRes.innerHTML = '<span class="bien">Contraseña cambiada.</span> El navegador te pedirá entrar de nuevo: usa la nueva.';
    setTimeout(() => location.reload(), 2500);
  }
  clForm.addEventListener('submit', (ev) => { ev.preventDefault(); cambiarClave(false); });
}

if (hLista) {
  let hPedido = false;
  av.addEventListener('toggle', () => { if (av.open && !hPedido) { hPedido = true; cargarHistorial(); } });
  if (av.open) { hPedido = true; cargarHistorial(); }
}

// ---------------------------------------------------------------- Cerebro (LLM)
// La clave es de SOLO ESCRITURA: el servidor nunca la envia; aqui solo se teclea una nueva.
const dc = JSON.parse(document.getElementById('datos-cerebro')?.textContent || 'null');
if (dc) {
  const fc = document.getElementById('cerebro'), cProv = fc.elements.proveedor, cMod = fc.elements.modelo,
        cOtro = fc.elements.otro, cClave = fc.elements.clave, cPrueba = document.getElementById('c-prueba'),
        cRes = document.getElementById('c-resultado'), cProbar = document.getElementById('c-probar'),
        cGuardar = document.getElementById('c-guardar');
  const cuenta = {};  // modelos de la cuenta, por proveedor (tras «Probar»)
  const opt = (padre, v, t) => { const o = document.createElement('option'); o.value = v; o.textContent = t; padre.appendChild(o); return o; };
  const grupo = (t) => { const g = document.createElement('optgroup'); g.label = t; cMod.appendChild(g); return g; };
  const modeloElegido = () => cMod.value === '__otro__' ? cOtro.value.trim() : cMod.value;

  function rellenarModelos(pid, preferido) {
    const p = dc.proveedores[pid]; if (!p) return;
    cMod.innerHTML = '';
    const ya = new Set();
    if (p.modelos.length) { const g1 = grupo('Sugeridos'); for (const [id, txt] of p.modelos) { opt(g1, id, txt + '  ·  ' + id); ya.add(id); } }
    if (p.modelo_configurado && !ya.has(p.modelo_configurado)) {
      opt(grupo('Configurado ahora'), p.modelo_configurado, p.modelo_configurado); ya.add(p.modelo_configurado); }
    const resto = (cuenta[pid] || []).filter(m => !ya.has(m));
    if (resto.length) { const g = grupo('De tu cuenta'); for (const m of resto) { opt(g, m, m); ya.add(m); } }
    // [8] Ollama sin modelos todavía: una opción vacía que lo explica (no un título «Sugeridos» vacío)
    if (pid === 'ollama' && !ya.size) { const o = opt(cMod, '', 'Pulsa «Ver modelos»'); o.disabled = true; o.selected = true; }
    opt(grupo('Otro'), '__otro__', 'Otro… (escribir el ID exacto)');
    // preseleccion: el pedido > el configurado (si el bloque tiene clave real) > el por defecto del catalogo
    const elegir = [preferido, p.modelo_configurado, p.defecto].find(m => m && ya.has(m));
    cMod.value = elegir || p.defecto || (pid === 'ollama' && !ya.size ? '' : cMod.value);
    cOtro.hidden = cMod.value !== '__otro__';
  }
  const cOl = document.getElementById('c-ollama'), cOlUrl = document.getElementById('c-ollama-url'),
        cOlVer = document.getElementById('c-ollama-ver'), cOlRes = document.getElementById('c-ollama-res'),
        cClaveB = document.getElementById('c-clave-bloque');
  const esOllama = () => cProv.value === 'ollama';
  const AYUDA_PROBAR = document.getElementById('c-probar-ayuda').textContent,
        AYUDA_MODELO = document.getElementById('c-modelo-ayuda').textContent,
        AYUDA_PROBAR_OLLAMA = 'Carga el modelo y hace una llamada como la del robot. Gratis. No guarda ni reinicia.';
  let ollamaLento = null;  // {url, modelo, aviso} de la última «Probar modelo» que salió lenta
  for (const cOlCopiar of document.querySelectorAll('.cmd-ollama button[data-copiar]')) cOlCopiar.addEventListener('click', async () => {
    const txt = document.getElementById(cOlCopiar.dataset.copiar).textContent;
    try { await navigator.clipboard.writeText(txt); }
    catch (_) {  // http en la red de casa: sin portapapeles «seguro»
      const t = document.createElement('textarea'); t.value = txt; document.body.appendChild(t); t.select(); document.execCommand('copy'); t.remove(); }
    cOlCopiar.textContent = 'Copiado'; setTimeout(() => { cOlCopiar.textContent = 'Copiar'; }, 2000);
  });
  function pintarProveedor(pid) {
    const p = dc.proveedores[pid]; if (!p) return;
    const k = p.clave;
    const o = pid === 'ollama';
    cOl.hidden = !o; cClaveB.hidden = o;
    cProbar.textContent = o ? 'Probar modelo' : 'Probar clave y modelo';
    document.getElementById('c-probar-ayuda').textContent = o ? AYUDA_PROBAR_OLLAMA : AYUDA_PROBAR;
    document.getElementById('c-modelo-ayuda').textContent = o ? 'Los modelos descargados en tu Ollama: pulsa «Ver modelos».' : AYUDA_MODELO;
    if (o && !cOlUrl.value) cOlUrl.value = p.url || dc.ollama_sugerida || '';
    cClave.value = '';
    cClave.required = !o && !k.configurada;
    cClave.placeholder = k.configurada ? ('Guardada: ••••' + (k.ultimos4 || '') + ' (' + k.longitud + ' caracteres). Déjalo vacío para mantenerla')
                                       : 'Obligatoria: este proveedor aún no tiene clave guardada';
    document.getElementById('c-nota').textContent = p.nota || '';
    const cAviso = document.getElementById('c-aviso');
    cAviso.hidden = !p.plan_gratis;
    document.getElementById('c-aviso-txt').textContent = p.plan_gratis ? (p.aviso || 'Plan gratis con límites de uso.') : '';
    rellenarModelos(pid);
    cPrueba.textContent = ''; cRes.textContent = '';
  }
  const pasosHtml = (pasos) => '<ol>' + (pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('') + '</ol>';
  const cuerpo = (extra) => JSON.stringify(esOllama() ? {proveedor: 'ollama', modelo: modeloElegido(), url: cOlUrl.value.trim(), ...(extra || {})}
                                                      : {proveedor: cProv.value, modelo: modeloElegido(), clave: cClave.value.trim() || null});
  const avisoLento = (txt) => '<div class="mal aviso-lento"><b>⚠ ' + esc(txt) + '</b></div>';
  // [8] «Ver modelos» de tu Ollama (solo lectura: /api/version y /api/tags)
  cOlVer.addEventListener('click', async () => {
    cOlVer.disabled = true; cOlRes.textContent = 'Preguntando a tu Ollama…';
    try {
      const r = await fetch('/api/cerebro/ollama/modelos', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                            body: JSON.stringify({url: cOlUrl.value.trim()})});
      const d = await r.json();
      if (!d.ok) { cOlRes.innerHTML = '<span class="mal">' + esc(d.error || d.detalle || 'No responde.') + '</span>'; return; }
      if (d.url) cOlUrl.value = d.url;
      cuenta.ollama = (d.modelos || []).map(m => m.nombre);
      const antes = modeloElegido(); rellenarModelos('ollama', antes);
      cOlRes.innerHTML = '<span class="bien">' + esc(d.detalle) + '</span>' + (d.modelos && d.modelos.length
        ? '<div class="ayuda">' + d.modelos.map(m => esc(m.nombre) + ' (' + esc(m.tam) + ')').join(' · ') + '</div>'
        : '<div class="ayuda">No tiene modelos de chat: en ese equipo, <span class="mono">ollama pull qwen3:4b</span> (o el que quieras).</div>')
        + (d.aviso ? '<div class="ayuda">' + esc(d.aviso) + '</div>' : '');
    } catch (e) { cOlRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>'; }
    finally { cOlVer.disabled = false; }
  });
  const comprobarModelo = () => { if (!modeloElegido()) { cPrueba.innerHTML = '<span class="mal">' + (esOllama() && cMod.value !== '__otro__'
    ? 'Elige un modelo de tu Ollama (pulsa «Ver modelos»).' : 'Escribe el ID del modelo.') + '</span>'; return false; } return true; };

  cProv.addEventListener('change', () => pintarProveedor(cProv.value));
  window.latiddoQuitar('c', () => {
    const p = dc.proveedores[cProv.value] || {};
    return {mostrar: !!(p.clave && p.clave.configurada), tarjeta: 'cerebro', proveedor: cProv.value, nombre: p.nombre,
            uso: cProv.value === dc.actual ? 'Es el cerebro en uso: el robot se quedará SIN CEREBRO (contestará «Todavía no tengo cerebro…») hasta que elijas otro.' : ''};
  }, [cProv]);
  cMod.addEventListener('change', () => { cOtro.hidden = cMod.value !== '__otro__'; if (!cOtro.hidden) cOtro.focus(); });

  cProbar.addEventListener('click', async () => {
    if (!comprobarModelo()) return;
    cProbar.disabled = true; cPrueba.textContent = 'Probando con ' + dc.proveedores[cProv.value].nombre
      + (esOllama() ? '… (en CPU puede tardar un par de minutos)' : '…');
    try {
      const r = await fetch('/api/cerebro/probar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: cuerpo()});
      const d = await r.json();
      if (d.error) throw new Error(d.error);
      if (d.modelos_cuenta && d.modelos_cuenta.length) { const m = modeloElegido(); cuenta[cProv.value] = d.modelos_cuenta;
        rellenarModelos(cProv.value, m); if (cMod.value !== m) { cMod.value = '__otro__'; cOtro.hidden = false; cOtro.value = m; } }
      ollamaLento = esOllama() && d.ok && d.lento ? {url: cOlUrl.value.trim(), modelo: modeloElegido(), aviso: d.aviso_lento} : null;
      cPrueba.innerHTML = (d.ok ? '<span class="bien">' + (esOllama() ? 'Ollama y modelo OK.' : 'Clave y modelo OK.') + '</span>' + (d.respuesta ? ' Respuesta: «' + esc(d.respuesta) + '»' : '')
                                : '<span class="mal">No vale: no se guardaría.</span>') + (ollamaLento ? avisoLento(d.aviso_lento) : '')
                         + pasosHtml(d.pasos) + '<div class="ayuda">No se ha guardado nada.</div>';
    } catch (e) {
      cPrueba.innerHTML = '<span class="mal">' + esc(e.message || 'Error de comunicación con el panel.') + '</span>';
    } finally { cProbar.disabled = false; }
  });

  fc.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!comprobarModelo()) return;
    const nombre = dc.proveedores[cProv.value].nombre;
    let aviso = 'Cambiar el cerebro a ' + nombre + ' · ' + modeloElegido() + '.\n\n' + (esOllama()
      ? 'Primero se prueba tu Ollama con llamadas reales (en CPU puede tardar minutos); si pasa, se reinicia el robot unos segundos.'
      : 'Primero se valida la clave con una llamada real; si pasa, se reinicia el robot unos segundos.');
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    // [8] Ollama lento (> 30 s): si «Probar modelo» ya lo dijo para esta dirección y modelo, el aviso fuerte va aquí
    const yaLento = esOllama() && ollamaLento && ollamaLento.url === cOlUrl.value.trim() && ollamaLento.modelo === modeloElegido();
    if (yaLento) aviso = '⚠ ' + ollamaLento.aviso + '\n\nSe guardará igualmente si lo confirmas.\n\n' + aviso;
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    cGuardar.disabled = true; cProbar.disabled = true; cRes.textContent = 'Validando y aplicando… (puede tardar hasta un minuto)';
    let datosEnvio = cuerpo(yaLento ? {confirmar_lento: true} : null);
    cClave.value = '';  // la clave no se queda en el formulario
    try {
      let r = await fetch('/api/cerebro/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: datosEnvio});
      let d = await r.json();
      if (d.lento && !d.ok) {  // el servidor no guarda un Ollama lento sin confirmación
        cRes.innerHTML = avisoLento(d.aviso_lento) + pasosHtml(d.pasos);
        if (!confirm('⚠ ' + d.aviso_lento + '\n\n¿Guardarlo igualmente? (se reinicia el robot unos segundos)')) {
          cRes.innerHTML += '<div class="ayuda">No se ha guardado nada.</div>'; return; }
        cRes.textContent = 'Aplicando…';
        r = await fetch('/api/cerebro/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: cuerpo({confirmar_lento: true})});
        d = await r.json();
      }
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: el robot usa ' + esc(nombre) + '.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      cRes.innerHTML = titulo + pasosHtml(d.pasos) + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
      if (d.cerebro) {  // estado nuevo (sin claves)
        for (const [pid, info] of Object.entries(d.cerebro.proveedores)) Object.assign(dc.proveedores[pid], info);
        dc.actual = d.cerebro.proveedor;
        const m = modeloElegido(); const pid = cProv.value; pintarProveedor(pid); rellenarModelos(pid, m);
        cRes.innerHTML = titulo + pasosHtml(d.pasos) + est;
      }
    } catch (e) {
      cRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { cGuardar.disabled = false; cProbar.disabled = false; }
  });
  pintarProveedor(cProv.value);
}

// ---------------------------------------------------------------- Oído (ASR)
// Local (Vosk) / Nube. La clave es de SOLO ESCRITURA; «la misma que el Cerebro» la copia el servidor (nunca llega aquí).
const dO = JSON.parse(document.getElementById('datos-oido')?.textContent || 'null');
if (dO) {
  const fo = document.getElementById('oido'), oProv = document.getElementById('o-proveedor'), oMod = document.getElementById('o-modelo'),
        oClave = document.getElementById('o-clave'), oMisma = document.getElementById('o-misma'), oMismaL = document.getElementById('o-misma-l'),
        oNube = document.getElementById('o-nube'), oPrueba = document.getElementById('o-prueba'), oRes = document.getElementById('o-resultado'),
        oProbar = document.getElementById('o-probar'), oGuardar = document.getElementById('o-guardar'),
        oCaida = document.getElementById('o-caida'), oClaveEst = document.getElementById('o-clave-estado');
  const modoO = () => (fo.querySelector('input[name=modo]:checked') || {}).value;
  const pasosO = (pasos) => '<ol>' + (pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('') + '</ol>';
  const cuerpoO = () => JSON.stringify(modoO() === 'nube'
    ? {modo: 'nube', proveedor: oProv.value, modelo: oMod.value, clave: oMisma.checked ? null : (oClave.value.trim() || null), misma_clave: oMisma.checked,
       caida_vosk: oCaida.checked}
    : {modo: modoO()});
  function pintarClave() {
    const p = dO.proveedores[oProv.value]; if (!p) return;
    const k = p.clave;
    oClave.disabled = oMisma.checked;
    oClave.required = !oMisma.checked && !k.configurada && modoO() === 'nube';
    oClave.placeholder = oMisma.checked ? 'Se usará la del Cerebro (no se muestra)'
      : (k.configurada ? ('Guardada: ••••' + (k.ultimos4 || '') + ' (' + k.longitud + ' caracteres). Déjalo vacío para mantenerla')
                       : 'Obligatoria: este proveedor aún no tiene clave para el oído');
    // visible siempre (el placeholder se ve poco): al volver de Local a Nube, la clave sigue guardada
    oClaveEst.textContent = oMisma.checked ? 'Se usará la clave del Cerebro (no se muestra).'
      : (k.configurada ? '✔ Clave guardada para ' + p.nombre + ' (••••' + (k.ultimos4 || '') + '): no hace falta volver a pegarla.'
                       : 'Sin clave guardada para ' + p.nombre + ': escríbela' + (p.clave_cerebro.configurada ? ' o usa la del Cerebro.' : '.'));
    oClaveEst.className = 'ayuda' + (k.configurada && !oMisma.checked ? ' bien' : '');
  }
  window.latiddoQuitar('o', () => {
    const p = dO.proveedores[oProv.value] || {};
    return {mostrar: !!(p.clave && p.clave.configurada), tarjeta: 'oido', proveedor: oProv.value, nombre: p.nombre,
            uso: dO.actual === 'nube' && dO.proveedor === oProv.value ? 'Es el oído en uso: el robot volverá al oído local (Vosk).' : ''};
  }, [oProv]);
  function pintarProveedorO() {
    const p = dO.proveedores[oProv.value]; if (!p) return;
    oMod.innerHTML = '';
    for (const [id, txt] of p.modelos) { const o = document.createElement('option'); o.value = id; o.textContent = txt + '  ·  ' + id; oMod.appendChild(o); }
    oMod.value = p.modelo_configurado || p.defecto;
    document.getElementById('o-nota').textContent = p.nota || '';
    document.getElementById('o-aviso').hidden = !p.plan_gratis;
    document.getElementById('o-aviso-txt').textContent = p.plan_gratis ? p.aviso : '';
    document.getElementById('o-privacidad').textContent = 'Con Nube, tu voz se envía a ' + p.nombre + ' (' + p.pais + ') para transcribirla: '
      + 'cada frase que oiga el robot, también las que no van dirigidas a él si el detector de voz las deja pasar.';
    const kc = p.clave_cerebro;
    oMismaL.hidden = !kc.configurada;
    oMisma.checked = kc.configurada && (p.misma_que_cerebro || !p.clave.configurada);
    oCaida.checked = p.caida_vosk !== false;
    document.getElementById('o-misma-txt').textContent = kc.configurada
      ? 'Usar la misma clave que el Cerebro (' + p.cerebro_nombre + ' ••••' + (kc.ultimos4 || '') + ')' + (p.misma_que_cerebro ? ' — ya es la misma' : '') : '';
    oClave.value = '';
    pintarClave();
    oPrueba.textContent = ''; oRes.textContent = '';
  }
  function pintarModoO() {
    const m = modoO();
    for (const d of fo.querySelectorAll('.info-modo')) d.hidden = d.dataset.modo !== m;
    oNube.hidden = m !== 'nube';
    pintarClave();
    oPrueba.textContent = ''; oRes.textContent = '';
  }
  for (const r of fo.querySelectorAll('input[name=modo]')) r.addEventListener('change', pintarModoO);
  oProv.addEventListener('change', pintarProveedorO);
  oMisma.addEventListener('change', () => { oClave.value = ''; pintarClave(); });

  oProbar.addEventListener('click', async () => {
    if (modoO() !== 'nube') return;
    if (!fo.reportValidity()) return;
    oProbar.disabled = true; oPrueba.textContent = 'Transcribiendo la frase de prueba con ' + dO.proveedores[oProv.value].nombre + '…';
    try {
      const r = await fetch('/api/oido/probar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: cuerpoO()});
      const d = await r.json();
      if (d.error) throw new Error(d.error);
      oPrueba.innerHTML = (d.ok ? '<span class="bien">Oye bien' + (d.latencia != null ? ' (' + esc(String(d.latencia).replace('.', ',')) + ' s)' : '') + '.</span>'
                                : '<span class="mal">No vale: no se guardaría.</span>') + pasosO(d.pasos) + '<div class="ayuda">No se ha guardado nada.</div>';
    } catch (e) {
      oPrueba.innerHTML = '<span class="mal">' + esc(e.message || 'Error de comunicación con el panel.') + '</span>';
    } finally { oProbar.disabled = false; }
  });

  fo.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const m = modoO(); if (!m) return;
    if (!fo.reportValidity()) return;
    const p = dO.proveedores[oProv.value];
    const igual = m === dO.actual && (m === 'local' || (dO.proveedor === oProv.value && oMod.value === p.modelo_configurado
                  && !oClave.value.trim() && (!oMisma.checked || p.misma_que_cerebro) && oCaida.checked === (p.caida_vosk !== false)));
    if (igual) { oRes.innerHTML = '<span class="ayuda">No hay cambios en el oído: no se reinicia nada.</span>'; return; }
    let aviso = m === 'nube'
      ? 'Cambiar el oído a Nube: ' + p.nombre + ' · ' + oMod.value + '.\n\nTu voz se enviará a ' + p.nombre + ' para transcribirla.\n\nPrimero se prueba con una transcripción real; si pasa, se reinicia el robot unos segundos.'
      : 'Cambiar el oído a Local (Vosk, en este servidor).\n\nSe reinicia el robot unos segundos.';
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    oGuardar.disabled = true; oProbar.disabled = true; oRes.textContent = (m === 'nube' ? 'Probando y aplicando…' : 'Aplicando…') + ' (puede tardar hasta un minuto)';
    const envio = cuerpoO();
    oClave.value = '';  // la clave no se queda en el formulario
    try {
      const r = await fetch('/api/oido/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: envio});
      const d = await r.json();
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: el robot oye con ' + esc(m === 'nube' ? p.nombre : 'Vosk (local)') + '.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      if (d.oido) {
        for (const [pid, info] of Object.entries(d.oido.proveedores)) Object.assign(dO.proveedores[pid], info);
        dO.actual = d.oido.modo; dO.proveedor = d.oido.proveedor;
        const mod = oMod.value; pintarProveedorO(); if ([...oMod.options].some(o => o.value === mod)) oMod.value = mod;
      }
      oRes.innerHTML = titulo + pasosO(d.pasos) + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
    } catch (e) {
      oRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { oGuardar.disabled = false; oProbar.disabled = false; }
  });
  pintarProveedorO(); pintarModoO();
}

// ---------------------------------------------------------------- Memoria
// La clave de Mem0 es de SOLO ESCRITURA. La memoria guardada solo se pide al pulsar «Ver».
const dm = JSON.parse(document.getElementById('datos-memoria')?.textContent || 'null');
if (dm) {
  const fm = document.getElementById('memoria'), mClave = document.getElementById('m-clave'),
        mClaveB = document.getElementById('m-clave-bloque'), mPrueba = document.getElementById('m-prueba'),
        mRes = document.getElementById('m-resultado'), mProbar = document.getElementById('m-probar'),
        mGuardar = document.getElementById('m-guardar'), mVerBtn = document.getElementById('m-ver-btn'),
        mVer = document.getElementById('m-ver'), mBorrar = document.getElementById('m-borrar'),
        mBorrado = document.getElementById('m-borrado'), mArchivo = document.getElementById('m-archivo');
  const NOMBRES = {off: 'Off (sin memoria)', local: 'Local', nube: 'Nube (Mem0)'};
  const modo = () => (fm.querySelector('input[name=modo]:checked') || {}).value;
  const pasosM = (pasos) => '<ol>' + (pasos || []).map(p => '<li>' + (p.ok ? '✔ ' : '✘ ') + esc(p.paso) + ': ' + esc(p.detalle) + '</li>').join('') + '</ol>';
  const cuerpoM = () => JSON.stringify({modo: modo(), clave: modo() === 'nube' ? (mClave.value.trim() || null) : null});
  function pintarModo() {
    const m = modo();
    for (const d of fm.querySelectorAll('.info-modo')) d.hidden = d.dataset.modo !== m;
    mClaveB.hidden = m !== 'nube';
    const k = dm.clave_mem0;
    mClave.value = '';
    mClave.required = m === 'nube' && !k.configurada;
    mClave.placeholder = k.configurada ? ('Guardada: ••••' + (k.ultimos4 || '') + ' (' + k.longitud + ' caracteres). Déjalo vacío para mantenerla')
                                       : 'Obligatoria: Mem0 aún no tiene clave guardada';
    mPrueba.textContent = ''; mRes.textContent = '';
  }
  for (const r of fm.querySelectorAll('input[name=modo]')) r.addEventListener('change', pintarModo);
  window.latiddoQuitar('m', () => ({mostrar: !!(dm.clave_mem0 && dm.clave_mem0.configurada), tarjeta: 'memoria', proveedor: null, nombre: 'Mem0',
    uso: dm.actual === 'nube' ? 'Es la memoria en uso: la memoria pasará a Off.' : ''}), []);

  mProbar.addEventListener('click', async () => {
    if (!modo()) return;
    mProbar.disabled = true;
    mPrueba.textContent = modo() === 'local' ? 'Pidiendo un resumen de prueba al cerebro activo… (unos segundos)' : 'Comprobando…';
    try {
      const r = await fetch('/api/memoria/probar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: cuerpoM()});
      const d = await r.json();
      if (d.error) throw new Error(d.error);
      const ejemplo = d.resumen ? '<div class="ayuda">Así quedaría la memoria de la conversación de prueba:</div><pre class="mem">'
                                  + esc(JSON.stringify(d.resumen, null, 2)) + '</pre>' : '';
      mPrueba.innerHTML = (d.ok ? '<span class="bien">Funciona.</span>' : '<span class="mal">No funciona: no se guardaría.</span>')
                          + pasosM(d.pasos) + ejemplo + '<div class="ayuda">No se ha guardado nada.</div>';
    } catch (e) {
      mPrueba.innerHTML = '<span class="mal">' + esc(e.message || 'Error de comunicación con el panel.') + '</span>';
    } finally { mProbar.disabled = false; }
  });

  fm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const m = modo(); if (!m) return;
    let aviso = 'Cambiar la memoria a: ' + NOMBRES[m] + '.\n\n' +
      (m === 'off' ? '' : 'Primero se comprueba que funciona; si pasa, ') + 'se reinicia el robot unos segundos.';
    if (m === 'nube') aviso += '\n\nTus conversaciones se enviarán a Mem0 y se guardarán allí.';
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    mGuardar.disabled = true; mProbar.disabled = true; mRes.textContent = 'Comprobando y aplicando… (puede tardar hasta un minuto)';
    const envio = cuerpoM();
    mClave.value = '';  // la clave no se queda en el formulario
    try {
      const r = await fetch('/api/memoria/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: envio});
      const d = await r.json();
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: memoria ' + esc(NOMBRES[m]) + '.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      if (d.memoria) { dm.clave_mem0 = d.memoria.clave_mem0; dm.actual = d.memoria.modo; pintarModo(); }
      mRes.innerHTML = titulo + pasosM(d.pasos) + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
    } catch (e) {
      mRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { mGuardar.disabled = false; mProbar.disabled = false; }
  });

  mVerBtn.addEventListener('click', async () => {
    if (!mVer.hidden && mVer.innerHTML) { mVer.innerHTML = ''; mVerBtn.textContent = 'Ver memoria guardada'; return; }
    mVerBtn.disabled = true; mVer.textContent = 'Leyendo…';
    try {
      const r = await fetch('/api/memoria/ver', {cache: 'no-store'});
      const d = await r.json();
      if (d.error && !(d.entradas || []).length) throw new Error(d.error);
      if (!d.existe || !(d.entradas || []).length) { mVer.innerHTML = '<div class="ayuda">No hay memoria local guardada.</div>'; return; }
      mVer.innerHTML = '<div class="ayuda">Actualizada el ' + esc(d.fecha) + ' · ' + esc(d.tam) + ' bytes. Solo lectura.</div>' +
        d.entradas.map(e => '<div><b>Dispositivo</b> <span class="mono">' + esc(e.dispositivo) + '</span> · ' + esc(e.caracteres) +
                            ' caracteres</div><pre class="mem">' + esc(e.memoria || '(vacía)') + '</pre>').join('');
      mVerBtn.textContent = 'Ocultar memoria';
    } catch (e) {
      mVer.innerHTML = '<span class="mal">' + esc(e.message || 'Error de comunicación con el panel.') + '</span>';
    } finally { mVerBtn.disabled = false; }
  });

  mBorrar.addEventListener('click', async () => {
    if (!confirm('Borrar la memoria local guardada (data/.memory.yaml) de todos los dispositivos.\n\nNo hay copia de seguridad: NO se puede deshacer. ' +
                 'No reinicia el robot. Solo se hace si el robot está libre (sin conversación y 60 s sin actividad).\n\n¿Borrar?')) return;
    mBorrar.disabled = true; mBorrado.textContent = 'Comprobando que el robot está libre…';
    try {
      const r = await fetch('/api/memoria/borrar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
      const d = await r.json();
      mBorrado.innerHTML = (d.ok ? '<span class="bien">Hecho:</span> ' : '<span class="mal">No se ha borrado:</span> ') + esc(d.detalle || '');
      if (d.ok) { mVer.innerHTML = ''; mVerBtn.textContent = 'Ver memoria guardada'; mArchivo.textContent = 'No hay memoria local guardada.'; }
    } catch (e) {
      mBorrado.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { mBorrar.disabled = false; }
  });
  pintarModo();
}

// ---------------------------------------------------------------- Escucha (VAD)
// Solo se envia el NOMBRE del perfil; el servidor tiene la lista blanca con los valores.
const dv = JSON.parse(document.getElementById('datos-vad')?.textContent || 'null');
if (dv) {
  const fv = document.getElementById('vad'), vRes = document.getElementById('v-resultado'), vGuardar = document.getElementById('v-guardar');
  const elegido = () => (fv.querySelector('input[name=perfil]:checked') || {}).value;
  fv.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const p = elegido();
    if (!p) { vRes.innerHTML = '<span class="mal">Elige un perfil.</span>'; return; }
    if (p === dv.actual) { vRes.innerHTML = '<span class="ayuda">Ya es el perfil actual: no hay nada que aplicar.</span>'; return; }
    let aviso = 'Cambiar la escucha a: ' + dv.perfiles[p].nombre + ' (' + dv.perfiles[p].texto + ').\n\nSe reinicia el robot unos segundos.';
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    vGuardar.disabled = true; vRes.textContent = 'Aplicando… (puede tardar hasta un minuto)';
    try {
      const r = await fetch('/api/vad/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({perfil: p})});
      const d = await r.json();
      const pasos = '<ol>' + (d.pasos || []).map(x => '<li>' + (x.ok ? '✔ ' : '✘ ') + esc(x.paso) + ': ' + esc(x.detalle) + '</li>').join('') + '</ol>';
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: escucha ' + esc(dv.perfiles[p].nombre) + '.</span>'
        : d.sin_cambios ? '<span class="ayuda">Ya era el perfil actual.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      vRes.innerHTML = titulo + pasos + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
      if (d.vad) {
        dv.actual = d.vad.perfil;
        for (const s of fv.querySelectorAll('.v-act')) s.hidden = s.dataset.p !== dv.actual;
        const a = dv.perfiles[dv.actual];
        document.getElementById('v-actual').innerHTML = 'Actual: ' + (a ? '<b>' + esc(a.nombre) + '</b> · <span class="mono">' + esc(a.texto) + '</span>'
                                                                   : '<b>Personalizado</b> · <span class="mono">' + esc(d.vad.texto) + '</span>');
      }
    } catch (e) {
      vRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { vGuardar.disabled = false; }
  });
}

// ---------------------------------------------------------------- Música (Focus)
// Se envian {encendida, estilo, max_minutos} y, SOLO si algun campo de URL cambia, emisoras: {estilo: url | ""}.
const dmu = JSON.parse(document.getElementById('datos-musica')?.textContent || 'null');
if (dmu) {
  const fm = document.getElementById('musica'), muRes = document.getElementById('mu-resultado'), muGuardar = document.getElementById('mu-guardar');
  const muEnc = document.getElementById('mu-encendida'), muMax = document.getElementById('mu-max');
  const muEst = () => (fm.querySelector('input[name=estilo]:checked') || {}).value;
  const muUrls = () => Object.fromEntries([...fm.querySelectorAll('.mu-url')].map(i => [i.dataset.e, i.value.trim()]));
  const texto = v => (v.encendida ? 'encendida' : 'apagada') + ' · ' + dmu.estilos[v.estilo] + ' · corte a los ' + v.max_minutos + ' min';
  // title = URL entera (tooltip), también mientras se escribe
  for (const i of fm.querySelectorAll('.mu-url')) i.addEventListener('input', () => { i.title = i.value; });
  fm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const m = Number(muMax.value);
    if (!Number.isInteger(m) || m < dmu.min || m > dmu.max) { muRes.innerHTML = '<span class="mal">El corte tiene que ser un número entero de ' + dmu.min + ' a ' + dmu.max + ' minutos.</span>'; return; }
    if (!muEst()) { muRes.innerHTML = '<span class="mal">Elige un estilo.</span>'; return; }
    const u = muUrls();
    for (const [e, x] of Object.entries(u)) {
      if (x && (!/^https?:\/\/[^\s"'#\\]+$/i.test(x) || x.length > dmu.max_url)) {
        muRes.innerHTML = '<span class="mal">La URL de «' + esc(dmu.estilos[e]) + '» tiene que empezar por http:// o https:// y no llevar espacios, comillas ni #.</span>'; return; }
    }
    const urlsCambian = Object.keys(dmu.urls).some(e => (u[e] || '') !== (dmu.urls[e] || ''));
    const v = {encendida: muEnc.checked, estilo: muEst(), max_minutos: m};
    if (urlsCambian) v.emisoras = u;
    if (v.encendida && !u[v.estilo]) { muRes.innerHTML = '<span class="mal">Para encenderla, el estilo por defecto («' + esc(dmu.estilos[v.estilo]) + '») necesita la URL de su emisora.</span>'; return; }
    const a = dmu.actual;
    if (!urlsCambian && !dmu.parcial && v.encendida === a.encendida && v.estilo === a.estilo && v.max_minutos === a.max_minutos) {
      muRes.innerHTML = '<span class="ayuda">Ya es la configuración actual: no hay nada que aplicar.</span>'; return; }
    let aviso = 'Música (Focus): ' + texto(v) + '.' + (urlsCambian ? '\n\nEmisoras nuevas: el panel las escucha 2 s antes de guardar. Respeta las condiciones de la emisora.' : '') + '\n\nSe reinicia el robot unos segundos.';
    try {
      const e = await (await fetch('/api/estado')).json();
      if (e.segundos_desde_actividad != null && e.segundos_desde_actividad < 60)
        aviso += '\n\nOJO: el robot ha hablado hace ' + e.segundos_desde_actividad + ' s; puede que haya una conversación en curso.';
    } catch (_) {}
    if (!confirm(aviso + '\n\n¿Continuar?')) return;
    muGuardar.disabled = true; muRes.textContent = 'Aplicando… (puede tardar hasta un minuto)';
    try {
      const r = await fetch('/api/musica/aplicar', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(v)});
      const d = await r.json();
      const pasos = '<ol>' + (d.pasos || []).map(x => '<li>' + (x.aviso ? '⚠ ' : x.ok ? '✔ ' : '✘ ') + esc(x.paso) + ': ' + esc(x.detalle) + '</li>').join('') + '</ol>'
        + (d.avisos || []).map(a => '<div class="mal">⚠ ' + esc(a) + '</div>').join('');
      const est = d.estado ? '<div class="ayuda">Contenedor del robot: ' + esc(d.estado.estado) + ' · arrancado ' + esc(d.estado.iniciado) + '</div>' : '';
      const titulo = d.ok ? '<span class="bien">Guardado y aplicado: música ' + esc(texto(v)) + '.</span>'
        : d.sin_cambios ? '<span class="ayuda">Ya era la configuración actual.</span>'
        : (d.rollback ? '<span class="mal">No arrancó sano: se ha vuelto a la configuración anterior.</span>' : '<span class="mal">No se ha aplicado.</span>');
      muRes.innerHTML = titulo + pasos + est + (d.error ? '<div class="mal">' + esc(d.error) + '</div>' : '');
      if (d.musica) {
        dmu.actual = {encendida: d.musica.encendida, estilo: d.musica.estilo, max_minutos: d.musica.max_minutos}; dmu.parcial = d.musica.parcial;
        dmu.urls = Object.fromEntries(Object.keys(dmu.estilos).map(e => [e, ((d.musica.emisoras || {})[e] || {}).url || '']));
        for (const i of fm.querySelectorAll('.mu-url')) i.title = i.value = dmu.urls[i.dataset.e] || '';
        for (const s of fm.querySelectorAll('.mu-act')) s.hidden = s.dataset.e !== dmu.actual.estilo;
        document.getElementById('mu-actual').innerHTML = 'Actual: <b>' + esc(dmu.parcial ? 'a medias · ' + dmu.estilos[dmu.actual.estilo] + ' · corte a los ' + dmu.actual.max_minutos + ' min' : texto(dmu.actual)) + '</b>';
      }
    } catch (e) {
      muRes.innerHTML = '<span class="mal">Error de comunicación con el panel.</span>';
    } finally { muGuardar.disabled = false; }
  });
}

// Tema claro/oscuro (oscuro por defecto; se recuerda en este navegador)
const temaBtn = document.getElementById('tema');
const pintarTema = () => { const claro = document.documentElement.dataset.tema === 'claro';
  temaBtn.textContent = claro ? 'Modo oscuro' : 'Modo claro'; temaBtn.setAttribute('aria-pressed', String(!claro)); };
temaBtn.addEventListener('click', () => {
  const claro = document.documentElement.dataset.tema !== 'claro';
  if (claro) document.documentElement.dataset.tema = 'claro'; else delete document.documentElement.dataset.tema;
  try { localStorage.setItem('latiddo-tema', claro ? 'claro' : 'oscuro'); } catch (_) {}
  pintarTema();
});
pintarTema();

// ---------------------------------------------------------------- [9] Conectar tu robot
(() => {
  const url = document.getElementById('ota-url'), btn = document.getElementById('ota-copiar'), est = document.getElementById('ota-estado');
  if (btn) btn.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(url.value); }
    catch (_) { url.select(); document.execCommand('copy'); }  // http en la red de casa: sin portapapeles «seguro»
    btn.textContent = 'Copiada'; setTimeout(() => { btn.textContent = 'Copiar'; }, 2000);
  });
  const hace = s => s < 90 ? 'hace unos segundos' : s < 5400 ? 'hace ' + Math.round(s / 60) + ' min'
    : s < 172800 ? 'hace ' + Math.round(s / 3600) + ' h' : 'hace ' + Math.round(s / 86400) + ' días';
  async function estado() {
    if (!est) return;
    try {
      const d = await (await fetch('/api/robot/conexion')).json();
      if (d.conectado_ahora) est.innerHTML = '<span class="badge si">conectado</span> Hay un robot conectado ahora.';
      else if (d.segundos != null) est.innerHTML = '<span class="badge off">última conexión</span> Ahora no hay ningún robot conectado; el último se conectó '
        + esc(hace(d.segundos)) + '.';  // verde solo si hay uno conectado AHORA
      else if (d.conectado_ahora === false) est.innerHTML = '<span class="badge off">sin conectar</span> Aún no se ha conectado ningún robot'
        + ' (en los últimos ' + esc(d.ventana_dias || 7) + ' días). Sigue los pasos de abajo.';
      else est.textContent = 'No se ha podido comprobar si se ha conectado algún robot.';
    } catch (_) { est.textContent = 'No se ha podido comprobar si se ha conectado algún robot.'; }
  }
  estado(); setInterval(estado, 30000);
})();
</script>"""


# --------------------------------------------------------------------------- rutas

def _servir_icono(ruta: str):
    """Ruta GET sin parámetros que devuelve ese icono (bytes leídos al arrancar)."""
    cuerpo, tipo = _ICONOS_BYTES[ruta], ICONOS_WEB[ruta][1]

    def icono() -> Response:
        return Response(cuerpo, media_type=tipo)
    return icono


for _ruta in ICONOS_WEB:
    app.add_api_route(_ruta, _servir_icono(_ruta), methods=["GET"], include_in_schema=False)


@app.get("/", response_class=HTMLResponse)
def index():
    try:
        cfg, mtime = load_config()
        return HTMLResponse(render(build_summary(cfg), mtime, piper_voces_instaladas(cfg), leer_campos(cfg), hardware(),
                                   cb.leer_cerebro(cfg), datos_memoria(cfg), vd.leer_vad(cfg), mu.leer_musica(cfg),
                                   datos_oido(cfg)))
    except Exception as exc:  # nunca volcar el YAML: solo el tipo de error
        msg = f"No se ha podido leer la configuración ({type(exc).__name__})."
        return HTMLResponse(page(f"<div class='err'>{E(msg)}</div>"), status_code=503)


@app.get("/api/resumen")
def api_resumen():
    try:
        cfg, mtime = load_config()
        data = build_summary(cfg)
        data["leido"] = mtime.isoformat()
        return JSONResponse(data)
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


# --------------------------------------------------------------------------- Piper (solo lectura/sintesis)
# La web habla con Piper con la misma URL y clave que usa el robot (TTS.OpenAITTS en .config.yaml).
# Nunca guarda nada ni reinicia: solo lista voces y sintetiza frases de prueba.
FRASE_PRUEBA = "Hola, soy Latido. ¿Te gusta cómo sueno con esta voz?"


def _piper_cfg(cfg):
    t = cfg["TTS"]["OpenAITTS"]
    return str(t["api_url"]), {"Authorization": f"Bearer {t.get('api_key', '')}"}


def piper_voces_instaladas(cfg, timeout=3):
    try:
        url, cab = _piper_cfg(cfg)
        r = httpx.get(url.replace("/audio/speech", "/audio/voices"), headers=cab, timeout=timeout)
        r.raise_for_status()
        return {v["id"] for v in r.json().get("voices", [])}
    except Exception:
        return None


async def piper_sintetizar(cfg, voz: str, velocidad: float, timeout=180) -> bytes:
    url, cab = _piper_cfg(cfg)
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(url, headers=cab, json={"model": "tts-1", "voice": voz, "input": FRASE_PRUEBA,
                                                 "speed": velocidad, "response_format": "wav"})
    if r.status_code != 200 or not r.content:
        raise RuntimeError(f"Piper respondio {r.status_code}")
    return r.content


async def edge_sintetizar(voz: str, timeout=30) -> bytes:
    """Sintesis de prueba con EdgeTTS (nube Microsoft, endpoint no oficial). Devuelve mp3."""
    import edge_tts
    buf = bytearray()

    async def _run():
        async for ch in edge_tts.Communicate(FRASE_PRUEBA, voz).stream():
            if ch.get("type") == "audio":
                buf.extend(ch["data"])
    await asyncio.wait_for(_run(), timeout)
    if not buf:
        raise RuntimeError("EdgeTTS no devolvio audio")
    return bytes(buf)


async def sintetizar_prueba(cfg, motor: str, voz: str, velocidad: float):
    """(audio, media_type) con el motor elegido. Lanza excepcion si falla."""
    if motor == "piper":
        return await piper_sintetizar(cfg, voz, velocidad), "audio/wav"
    if motor == "edge":
        return await edge_sintetizar(voz), "audio/mpeg"
    raise ValueError("motor no soportado")


def hardware() -> dict:
    try:
        with _aplicador() as c:
            c.timeout = 3
            return c.get("/hardware").json()
    except Exception:
        return {"gpu": None, "detalle": "no se ha podido comprobar"}


def _check_json_origen(request: Request):
    """anti-CSRF: solo JSON y, si el navegador manda Origin, que sea este mismo host"""
    if not request.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"ok": False, "error": "Se esperaba JSON."}, status_code=415)
    origen = request.headers.get("origin")
    if origen and urlparse(origen).netloc != request.headers.get("host"):
        return JSONResponse({"ok": False, "error": "Origen no permitido."}, status_code=403)
    return None


@app.post("/api/probar-voz")
async def api_probar_voz(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        d = await request.json()
        motor, voz, vel = str(d.get("motor", "piper")), str(d["voz"]), round(float(d["velocidad"]), 2)
    except Exception:
        return JSONResponse({"ok": False, "error": "Peticion mal formada."}, status_code=400)
    if motor not in FUNCIONALES:
        return JSONResponse({"ok": False, "error": "Motor no disponible."}, status_code=400)
    if voz not in VOCES_POR_MOTOR[motor]:
        return JSONResponse({"ok": False, "error": "Voz no permitida para ese motor."}, status_code=400)
    if not (VELOCIDAD_MIN <= vel <= VELOCIDAD_MAX):
        return JSONResponse({"ok": False, "error": f"La velocidad debe estar entre {VELOCIDAD_MIN} y {VELOCIDAD_MAX}."}, status_code=400)
    try:
        cfg, _ = load_config()
        if voz in NO_DESCARGABLES.get(motor, ()) and voz_bloqueada(motor, voz, piper_voces_instaladas(cfg)):
            return JSONResponse({"ok": False, "error": f"{voz} {AVISO_NO_INSTALADA}."}, status_code=409)
        audio, tipo = await sintetizar_prueba(cfg, motor, voz, vel)
    except Exception as exc:
        quien = MOTORES[motor]["nombre"]
        return JSONResponse({"ok": False, "error": f"{quien} no ha podido sintetizar ({type(exc).__name__})."}, status_code=502)
    return Response(audio, media_type=tipo)


def _aplicador() -> httpx.Client:
    return httpx.Client(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180)


@app.get("/api/robot/conexion")
def api_robot_conexion():
    """[9] {conectado_ahora, segundos, ventana_dias} del aplicador (solo horas del log, nunca el dispositivo)."""
    try:
        with _aplicador() as c:
            c.timeout = 10
            d = c.get("/robot/conexion").json()
        return JSONResponse({k: d.get(k) for k in ("conectado_ahora", "segundos", "ventana_dias")})
    except Exception as exc:
        return JSONResponse({"conectado_ahora": None, "segundos": None, "error": type(exc).__name__}, status_code=503)


@app.get("/api/estado")
def api_estado():
    try:
        with _aplicador() as c:
            return JSONResponse(c.get("/estado").json())
    except Exception as exc:
        return JSONResponse({"estado": "desconocido", "error": type(exc).__name__}, status_code=503)


@app.post("/api/aplicar")
async def api_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        datos = await request.json()
        cuerpo = {"prompt": datos["prompt"], "ciudad": datos["ciudad"], "velocidad": datos["velocidad"],
                  "motor": datos["motor"], "voz": datos["voz"]}
    except Exception:
        return JSONResponse({"ok": False, "error": "Peticion mal formada."}, status_code=400)
    # Paso 0 (en la web, sin tocar nada): comprobar que el motor/voz elegidos funcionan ANTES de escribir.
    #  - Piper: si la voz no esta descargada, se prepara ahora (sintesis de prueba).
    #  - Edge: sintesis de prueba contra Microsoft (si no responde, el robot se quedaria mudo).
    # Si falla, NO se llama al aplicador y no se escribe nada. Valores fuera de lista: los rechaza el aplicador.
    previo = []
    motor, voz = str(cuerpo["motor"]), str(cuerpo["voz"])
    try:
        cfg, _ = load_config()
        if motor == "piper" and voz in VOCES_POR_MOTOR["piper"]:
            instaladas = piper_voces_instaladas(cfg)
            if voz in NO_DESCARGABLES["piper"] and (instaladas is None or voz not in instaladas):
                # Alias local: Piper no puede bajarla. Sin confirmar que existe, no se guarda (el robot quedaria mudo).
                motivo = AVISO_NO_INSTALADA if instaladas is not None else "no se ha podido comprobar en Piper si está instalada"
                return JSONResponse({"ok": False, "pasos": [{"paso": "0. Preparar voz en Piper", "ok": False,
                                     "detalle": f"{voz} {motivo}; no se ha guardado nada"}]})
            if instaladas is None or voz not in instaladas:
                await piper_sintetizar(cfg, voz, 1.0)
                previo.append({"paso": "0. Preparar voz en Piper", "ok": True, "detalle": f"{voz} lista"})
        elif motor == "edge" and voz in VOCES_POR_MOTOR["edge"]:
            await edge_sintetizar(voz)
            previo.append({"paso": "0. Comprobar EdgeTTS", "ok": True, "detalle": f"Microsoft responde con {voz}"})
    except Exception as exc:
        nombre = "0. Comprobar EdgeTTS" if motor == "edge" else "0. Preparar voz en Piper"
        return JSONResponse({"ok": False, "pasos": [{"paso": nombre, "ok": False,
                             "detalle": f"{voz} no funciona ahora ({type(exc).__name__}); no se ha guardado nada"}]})
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar", json=cuerpo)
            res = r.json()
            if isinstance(res, dict) and previo:
                res["pasos"] = previo + res.get("pasos", [])
            return JSONResponse(res, status_code=200 if r.status_code == 200 else 502)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)


# --------------------------------------------------------------------------- cerebro (LLM)
# Claves de SOLO ESCRITURA: entran (si el usuario teclea una nueva) pero nunca salen.
# Paso 0 aqui, en la web (el aplicador no tiene internet): lista de modelos + llamada real.
_validando = asyncio.Lock()  # una validacion a la vez (cada una cuesta una fraccion de centimo)
_CAMPOS_APLICADOR = ("ok", "pasos", "rollback", "backup", "estado", "errores", "error")


def _tapar(obj, *claves):
    if isinstance(obj, dict):
        return {k: _tapar(v, *claves) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_tapar(v, *claves) for v in obj]
    return cb.tapar(obj, *claves) if isinstance(obj, str) else obj


async def _peticion_cerebro(request: Request):
    """(proveedor, modelo, clave_tecleada|None, clave_a_usar, cfg) o lanza ErrorEdicion (sin la clave)."""
    try:
        d = await request.json()
        assert isinstance(d, dict)
    except Exception:
        raise ErrorEdicion("Petición mal formada.")
    proveedor, modelo, tecleada = cb.normalizar(d.get("proveedor"), d.get("modelo"), d.get("clave"))
    cfg, _ = load_config()
    b = cb.bloque_de(cfg, proveedor)
    if b is not None and not cb.url_ok(b, proveedor):
        raise ErrorEdicion("El bloque de ese proveedor apunta a una URL distinta de la oficial; el panel no lo usa.")
    usar = tecleada or cb.clave_guardada(cfg, proveedor)
    if not usar:
        raise ErrorEdicion(f"{cb.FUNCIONALES[proveedor]['nombre']} no tiene clave guardada: escríbela.")
    return proveedor, modelo, tecleada, usar, cfg


@app.get("/api/cerebro")
def api_cerebro():
    try:
        cfg, _ = load_config()
        return JSONResponse(cb.leer_cerebro(cfg))
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


async def _peticion_ollama(request: Request):
    """[8] (base, modelo|None, cfg) de una petición de Ollama, o ErrorEdicion. Nunca hay clave."""
    try:
        d = await request.json()
        assert isinstance(d, dict)
    except Exception:
        raise ErrorEdicion("Petición mal formada.")
    base = ol.normalizar_url(d.get("url"))
    modelo = d.get("modelo")
    if modelo is not None:
        base, modelo = ol.normalizar(base, modelo)
    cfg, _ = load_config()
    b = (cfg.get("LLM") or {}).get(ol.BLOQUE)
    if b is not None and not ol._bloque_ok(b):
        raise ErrorEdicion(f"El bloque LLM.{ol.BLOQUE} se ha editado a mano; el panel no lo usa.")
    return base, modelo, cfg


def _aviso_hardware_ollama(base: str, cfg: dict) -> str:
    """Aviso (no bloquea) si Ollama está en ESTE equipo y la CPU no tiene AVX2 o no hay GPU."""
    if base.split("://", 1)[1].split(":", 1)[0] != (urlparse(url_ota(cfg)).hostname or "-"):
        return "Ollama está en otro equipo: «Probar» dirá si corre en GPU o en CPU."
    falta = [x for x, hay in (("AVX2", validacion_ollama.tiene_avx2()), ("GPU", (hardware() or {}).get("gpu"))) if hay is False]
    return (f"Este equipo no tiene {' ni '.join(falta)}: irá lento y puede fallar con herramientas." if falta
            else "Ollama está en este equipo.")


@app.post("/api/cerebro/ollama/modelos")
async def api_cerebro_ollama_modelos(request: Request):
    """[8] Modelos de tu Ollama (solo lectura: /api/version y /api/tags). No guarda nada."""
    if (err := _check_json_origen(request)):
        return err
    try:
        base, _m, cfg = await _peticion_ollama(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    ok, det, version, lista = await validacion_ollama.modelos(base)
    return JSONResponse({"ok": ok, "detalle": det, "version": version, "modelos": lista, "url": base,
                         "aviso": _aviso_hardware_ollama(base, cfg) if ok else ""})


# [8] Última prueba BUENA de Ollama: si salió lenta y el usuario confirma guardarla, se reutiliza (otra prueba en CPU
# serían minutos). Solo la misma dirección y modelo, y solo durante REUSO_OLLAMA_S.
REUSO_OLLAMA_S = 600
_ultima_ollama: dict = {}


async def _validar_ollama(request: Request, reutilizar: bool = False):
    """(base, modelo, resultado del paso 0) o JSONResponse de error."""
    try:
        base, modelo, cfg = await _peticion_ollama(request)
        if modelo is None:
            raise ErrorEdicion("Elige un modelo de tu Ollama (pulsa «Ver modelos»).")
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    previa = _ultima_ollama if _ultima_ollama.get("clave") == (base, modelo) else {}
    edad = time.monotonic() - previa.get("t", 0)
    if reutilizar and previa and edad < REUSO_OLLAMA_S:
        res = copy.deepcopy(previa["res"])
        res["pasos"] = [{"paso": "0. Prueba", "ok": True, "detalle": f"reutilizo la de hace {edad:.0f} s (mismo Ollama y modelo)"}] + res["pasos"]
        return base, modelo, res
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    async with _validando:
        try:
            res = await validacion_ollama.validar(base, modelo, urlparse(url_ota(cfg)).hostname or "")
        except Exception as exc:
            res = {"ok": False, "pasos": [{"paso": "0. Validar", "ok": False, "detalle": f"fallo inesperado ({type(exc).__name__})"}]}
    res["modelos_cuenta"] = [m["nombre"] for m in res.pop("modelos", []) or []]
    if res.get("ok"):
        _ultima_ollama.clear(); _ultima_ollama.update(clave=(base, modelo), t=time.monotonic(), res=copy.deepcopy(res))
    return base, modelo, res


@app.post("/api/cerebro/probar")
async def api_cerebro_probar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    if await _es_ollama(request):
        r = await _validar_ollama(request)
        return r if isinstance(r, JSONResponse) else JSONResponse(r[2])
    try:
        proveedor, modelo, tecleada, usar, _ = await _peticion_cerebro(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:  # p. ej. no se puede leer la config: solo el tipo de error
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    async with _validando:
        try:
            res = await validacion_llm.validar(proveedor, modelo, usar)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Fallo inesperado al validar ({type(exc).__name__})."}, status_code=502)
    return JSONResponse(_tapar(res, usar))


async def _es_ollama(request: Request) -> bool:
    try:
        d = await request.json()
        return isinstance(d, dict) and d.get("proveedor") == "ollama"
    except Exception:
        return False


@app.post("/api/cerebro/aplicar")
async def api_cerebro_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    if await _es_ollama(request):  # [8] mismo camino, sin clave: paso 0 contra TU Ollama y el aplicador escribe el bloque
        try:
            confirmado = (await request.json()).get("confirmar_lento") is True
        except Exception:
            confirmado = False
        r = await _validar_ollama(request, reutilizar=confirmado)
        if isinstance(r, JSONResponse):
            return r
        base, modelo, val = r
        if not val["ok"]:
            val["pasos"].append({"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"})
            return JSONResponse({"ok": False, "pasos": val["pasos"]})
        if val.get("lento") and not confirmado:  # [8] > UMBRAL_LENTO_S: solo se guarda si lo confirmas
            val["pasos"].append({"paso": "Resultado", "ok": False,
                                 "detalle": "no se ha guardado nada: es demasiado lento para conversar; confirma si lo quieres igualmente"})
            return JSONResponse({"ok": False, "lento": True, "aviso_lento": val.get("aviso_lento", ""), "pasos": val["pasos"]})
        try:
            async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
                r2 = await c.post("/aplicar-cerebro", json={"proveedor": "ollama", "modelo": modelo, "url": base})
                res = r2.json() if r2.headers.get("content-type", "").startswith("application/json") else {}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
        res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
        res["pasos"] = val["pasos"] + (res.get("pasos") or [])
        res.setdefault("ok", False)
        try:
            cfg, _ = load_config()
            res["cerebro"] = cb.leer_cerebro(cfg)
        except Exception:
            pass
        return JSONResponse(res, status_code=200 if r2.status_code == 200 else 502)
    try:
        proveedor, modelo, tecleada, usar, _ = await _peticion_cerebro(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:  # p. ej. no se puede leer la config: solo el tipo de error
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    # Paso 0: validar contra el proveedor real. Si falla, NO se llama al aplicador (no se escribe nada).
    async with _validando:
        try:
            val = await validacion_llm.validar(proveedor, modelo, usar)
        except Exception as exc:
            val = {"ok": False, "pasos": [{"paso": "0. Validar", "ok": False, "detalle": f"fallo inesperado ({type(exc).__name__})"}]}
    if not val["ok"]:
        val["pasos"].append({"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"})
        return JSONResponse(_tapar({"ok": False, "pasos": val["pasos"]}, usar))
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar-cerebro", json={"proveedor": proveedor, "modelo": modelo, "clave": tecleada})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
    res["pasos"] = val["pasos"] + (res.get("pasos") or [])
    res.setdefault("ok", False)
    try:
        cfg, _ = load_config()
        res["cerebro"] = cb.leer_cerebro(cfg)  # estado nuevo, sin claves
    except Exception:
        pass
    return JSONResponse(_tapar(res, usar), status_code=200 if r.status_code == 200 else 502)


# --------------------------------------------------------------------------- oido (ASR)
# Local (Vosk) / Nube (Groq, OpenAI). Clave de SOLO ESCRITURA o «la misma que el Cerebro» (la copia el aplicador).
# Paso 0 aqui, en la web: transcripcion real del audio de prueba. Nube exige el parche [oido] montado.

def estado_aplicador_oido(timeout=3) -> dict:
    try:
        with _aplicador() as c:
            c.timeout = timeout
            d = c.get("/oido/estado").json()
            ca = d.get("caidas")
            ok = (isinstance(ca, dict) and isinstance(ca.get("hoy"), int)
                  and all(ca.get(k) is None or isinstance(ca.get(k), str) for k in ("ultima", "motivo")))
            mo = d.get("montados")
            mo = {pid: mo[pid] for pid in od.PROVEEDORES if isinstance(mo, dict) and isinstance(mo.get(pid), bool)}
            return {"parche_montado": d.get("parche_montado"), "montados": mo,
                    "caidas": {"hoy": ca["hoy"], "ultima": ca.get("ultima"), "motivo": (ca.get("motivo") or "")[:80] or None} if ok else None}
    except Exception:
        return {"parche_montado": None, "montados": {}, "caidas": None}


def texto_caidas(ca) -> str:
    """«2 hoy (última 14:09 · sin conexión)» / «ninguna hoy» / «no se ha podido consultar»."""
    if not ca:
        return "no se ha podido consultar"
    if not ca["hoy"]:
        return "ninguna hoy"
    det = " · ".join(x for x in (f"última {ca['ultima']}" if ca.get("ultima") else "", ca.get("motivo") or "") if x)
    return f"{ca['hoy']} hoy" + (f" ({det})" if det else "")


def datos_oido(cfg: dict) -> dict:
    ea = estado_aplicador_oido()
    return {"estado": od.leer_oido(cfg), "parche": ea.get("parche_montado"), "caidas": ea.get("caidas"), "montados": ea.get("montados") or {}}


def _claves_oido(cfg) -> list:
    return [c for c in [od.clave_guardada(cfg, p) for p in od.PROVEEDORES] + [od.clave_cerebro(cfg, p) for p in od.PROVEEDORES] if c]


async def _peticion_oido(request: Request):
    """(modo, proveedor, modelo, tecleada|None, misma, clave_a_usar|None, cfg, caida) o ErrorEdicion (sin la clave)."""
    try:
        d = await request.json()
        assert isinstance(d, dict)
    except Exception:
        raise ErrorEdicion("Petición mal formada.")
    modo, proveedor, modelo, tecleada, misma = od.normalizar(d.get("modo"), d.get("proveedor"), d.get("modelo"),
                                                             d.get("clave"), d.get("misma_clave", False))
    caida = d.get("caida_vosk", True)
    if not isinstance(caida, bool):
        raise ErrorEdicion("«Si la nube falla, usar Vosk local» debe ser sí o no.")
    cfg, _ = load_config()
    usar = None
    if modo == "nube":
        b = od.bloque_de(cfg, proveedor)
        if (b is None and not od.PROVEEDORES[proveedor].get("plantilla")) or (b is not None and not od.url_ok(b, proveedor)):
            raise ErrorEdicion("El bloque de ese proveedor falta o apunta a una URL distinta de la oficial; el panel no lo usa.")
        usar = od.clave_a_usar(cfg, proveedor, tecleada, misma)
    elif not od.vosk_ok(cfg):
        raise ErrorEdicion("El bloque VoskASR del config no está completo: el panel no lo usa.")
    return modo, proveedor, modelo, tecleada, misma, usar, cfg, caida


async def _paso0_oido(proveedor, modelo, usar, cfg) -> dict:
    try:
        res = await validacion_asr.validar(proveedor, modelo, usar)
    except Exception as exc:
        res = {"ok": False, "pasos": [{"paso": "0. Probar oído", "ok": False, "detalle": f"fallo inesperado ({type(exc).__name__})"}]}
    return _tapar(res, usar, *_claves_oido(cfg))


@app.get("/api/oido")
def api_oido():
    try:
        cfg, _ = load_config()
        return JSONResponse(datos_oido(cfg))
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


@app.post("/api/oido/probar")
async def api_oido_probar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        modo, proveedor, modelo, tecleada, misma, usar, cfg, caida = await _peticion_oido(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if modo != "nube":
        return JSONResponse({"ok": False, "error": "Local (Vosk) no necesita prueba: funciona sin red en el propio robot."}, status_code=400)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    async with _validando:
        res = await _paso0_oido(proveedor, modelo, usar, cfg)
    return JSONResponse(res)


@app.post("/api/oido/aplicar")
async def api_oido_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        modo, proveedor, modelo, tecleada, misma, usar, cfg, caida = await _peticion_oido(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    pasos = []
    if modo == "nube":
        # antes de gastar una prueba: sin lo que necesita el proveedor montado, el aplicador lo rechazaria igualmente
        ea = await asyncio.to_thread(estado_aplicador_oido)
        if ea["parche_montado"] is False or (ea.get("montados") or {}).get(proveedor) is False:
            return JSONResponse({"ok": False, "pasos": [
                {"paso": "0. Proveedor [oido-gemini]" if od.tipo_de(proveedor) == "gemini" else "0. Parche [oido]", "ok": False,
                 "detalle": od.falta_montaje(proveedor)},
                {"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"}]})
        # Paso 0: si falla, NO se llama al aplicador (no se escribe nada)
        async with _validando:
            val = await _paso0_oido(proveedor, modelo, usar, cfg)
        if not val["ok"]:
            val["pasos"].append({"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"})
            return JSONResponse({"ok": False, "pasos": val["pasos"]})
        pasos = val["pasos"]
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar-oido", json={"modo": modo, "proveedor": proveedor, "modelo": modelo,
                                                     "clave": tecleada, "misma_clave": misma, "caida_vosk": caida})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
    res["pasos"] = pasos + (res.get("pasos") or [])
    res.setdefault("ok", False)
    try:
        cfg2, _ = load_config()
        res["oido"] = od.leer_oido(cfg2)  # estado nuevo, sin claves
    except Exception:
        cfg2 = {}
    return JSONResponse(_tapar(res, usar, *_claves_oido(cfg), *_claves_oido(cfg2)), status_code=200 if r.status_code == 200 else 502)


# --------------------------------------------------------------------------- memoria
# Off / Local (mem_local_short + parche [memfix]) / Nube (Mem0). Clave de Mem0 de SOLO ESCRITURA.
# Paso 0 aqui, en la web: Local = resumen real con el cerebro activo; Nube = ping de la clave.
_CAMPOS_BORRAR = ("ok", "detalle")


def estado_aplicador_memoria(timeout=3) -> dict:
    """{parche_montado: bool|None, conexion: {...}|None} desde el aplicador (sin claves)."""
    try:
        with _aplicador() as c:
            c.timeout = timeout
            d = c.get("/memoria/estado").json()
            return {"parche_montado": d.get("parche_montado"), "conexion": d.get("conexion")}
    except Exception:
        return {"parche_montado": None, "conexion": None}


def datos_memoria(cfg: dict) -> dict:
    return {"estado": mm.leer_memoria(cfg), "aplicador": estado_aplicador_memoria(), "archivo": mm.leer_archivo(DATA_DIR)}


async def _peticion_memoria(request: Request):
    """(modo, clave_tecleada|None, clave_a_usar|None, cfg) o lanza ErrorEdicion (sin la clave)."""
    try:
        d = await request.json()
        assert isinstance(d, dict)
    except Exception:
        raise ErrorEdicion("Petición mal formada.")
    modo, tecleada = mm.normalizar(d.get("modo"), d.get("clave"))
    cfg, _ = load_config()
    if not mm.bloque_ok(cfg, modo):
        raise ErrorEdicion("Ese modo no tiene su bloque en el config; el panel no lo usa.")
    usar = (tecleada or mm.clave_guardada(cfg)) if modo == "nube" else None
    if modo == "nube" and not usar:
        raise ErrorEdicion("Mem0 no tiene clave guardada: escríbela.")
    return modo, tecleada, usar, cfg


async def _paso0_memoria(modo, cfg, usar) -> dict:
    parche = (await asyncio.to_thread(estado_aplicador_memoria))["parche_montado"] if modo == "local" else None
    claves = [usar] + ([c for c in [cb.clave_guardada(cfg, p) for p in cb.FUNCIONALES] if c])
    try:
        res = await validacion_memoria.validar(modo, cfg, DATA_DIR, usar, parche)
    except Exception as exc:
        res = {"ok": False, "pasos": [{"paso": "0. Comprobar", "ok": False, "detalle": f"fallo inesperado ({type(exc).__name__})"}]}
    return _tapar(res, *claves)


@app.get("/api/memoria")
def api_memoria():
    try:
        cfg, _ = load_config()
        return JSONResponse({**mm.leer_memoria(cfg), **estado_aplicador_memoria()})
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


@app.post("/api/memoria/probar")
async def api_memoria_probar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        modo, tecleada, usar, cfg = await _peticion_memoria(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    async with _validando:
        res = await _paso0_memoria(modo, cfg, usar)
    return JSONResponse(res)


@app.post("/api/memoria/aplicar")
async def api_memoria_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        modo, tecleada, usar, cfg = await _peticion_memoria(request)
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Ya hay una prueba en curso."}, status_code=409)
    # Paso 0: si falla, NO se llama al aplicador (no se escribe nada).
    async with _validando:
        val = await _paso0_memoria(modo, cfg, usar)
    if not val["ok"]:
        val["pasos"].append({"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"})
        return JSONResponse({"ok": False, "pasos": val["pasos"]})
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar-memoria", json={"modo": modo, "clave": tecleada})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
    res["pasos"] = val["pasos"] + (res.get("pasos") or [])
    res.setdefault("ok", False)
    try:
        cfg2, _ = load_config()
        res["memoria"] = mm.leer_memoria(cfg2)  # estado nuevo, sin claves
    except Exception:
        pass
    return JSONResponse(_tapar(res, usar), status_code=200 if r.status_code == 200 else 502)


_TARJETAS_CLAVE = ("cerebro", "oido", "memoria")


@app.post("/api/claves/quitar")
async def api_claves_quitar(request: Request):
    """[12] Quitar la clave de un proveedor. Solo viajan la tarjeta y el id del proveedor; nunca la clave."""
    if (err := _check_json_origen(request)):
        return err
    try:
        body = await request.json()
        tarjeta, proveedor = body.get("tarjeta"), body.get("proveedor")
    except Exception:
        return JSONResponse({"ok": False, "error": "Petición no válida."}, status_code=400)
    if tarjeta not in _TARJETAS_CLAVE or not (proveedor is None or (isinstance(proveedor, str) and len(proveedor) <= 40)):
        return JSONResponse({"ok": False, "error": "Petición no válida."}, status_code=400)
    try:
        cfg, _ = load_config()
        claves = [c for c in [cb.clave_guardada(cfg, x) for x in cb.FUNCIONALES] + _claves_oido(cfg) + [mm.clave_guardada(cfg)] if c]
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    if _validando.locked():
        return JSONResponse({"ok": False, "error": "Hay una prueba en curso: espera a que termine."}, status_code=409)
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/quitar-clave", json={"tarjeta": tarjeta, "proveedor": proveedor})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR + ("en_uso",)}
    res.setdefault("ok", False)
    return JSONResponse(_tapar(res, *claves), status_code=200 if r.status_code == 200 else 502)


@app.get("/api/memoria/ver")
def api_memoria_ver():
    """Memoria LOCAL guardada (datos personales): solo bajo demanda y sin cache."""
    try:
        arch = mm.leer_archivo(DATA_DIR)
    except Exception as exc:
        return JSONResponse({"error": f"No se puede leer la memoria ({type(exc).__name__})."}, status_code=503)
    arch["fecha"] = _fecha(arch.pop("mtime", None))
    return JSONResponse(arch, headers={"Cache-Control": "no-store"})


@app.post("/api/memoria/borrar")
async def api_memoria_borrar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=60) as c:
            r = await c.post("/memoria/borrar")
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "detalle": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_BORRAR}
    res.setdefault("ok", False)
    return JSONResponse(res)


# --------------------------------------------------------------------------- escucha (VAD)
# Solo el NOMBRE de un perfil (lista blanca). Sin paso 0 externo: no hay nada que probar fuera.

@app.get("/api/vad")
def api_vad():
    try:
        cfg, _ = load_config()
        return JSONResponse(vd.leer_vad(cfg))
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


@app.post("/api/vad/aplicar")
async def api_vad_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        d = await request.json()
        assert isinstance(d, dict)
        perfil = vd.normalizar(d.get("perfil"))
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception:
        return JSONResponse({"ok": False, "error": "Petición mal formada."}, status_code=400)
    try:
        cfg, _ = load_config()
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    est = vd.leer_vad(cfg)
    if not est["ok"]:
        return JSONResponse({"ok": False, "error": "El robot no usa SileroVAD o su bloque está incompleto: el panel no lo cambia."}, status_code=400)
    if est["perfil"] == perfil:
        return JSONResponse({"ok": False, "sin_cambios": True, "pasos": [
            {"paso": "0. Comprobar", "ok": True, "detalle": "ya es el perfil actual; no se guarda ni se reinicia"}]})
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar-vad", json={"perfil": perfil})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
    res.setdefault("ok", False)
    try:
        cfg2, _ = load_config()
        res["vad"] = vd.leer_vad(cfg2)  # estado nuevo
    except Exception:
        pass
    return JSONResponse(res, status_code=200 if r.status_code == 200 else 502)


# --------------------------------------------------------------------------- historial de cambios
# La web solo pasa el NOMBRE de la copia (comprobado aquí y otra vez en el aplicador). Nada de claves.

HIST_COPIA_RE = re.compile(r"^\.config\.yaml\.bak_panel_\d{8}-\d{6}$")
_CAMPOS_HIST = ("copia", "fecha", "fecha_iso", "tarjeta", "resultado", "resultado_texto", "restaurada_de", "resumen", "deducido", "es_actual",
                "evento")
_CAMPOS_RESTAURAR = _CAMPOS_APLICADOR + ("sin_cambios", "necesita_confirmacion", "claves", "robot_ocupado")


@app.get("/api/historial")
async def api_historial():
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=20) as c:
            d = (await c.get("/historial")).json()
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"aplicador no disponible ({type(exc).__name__})", "entradas": []}, status_code=503)
    entradas = [{k: e.get(k) for k in _CAMPOS_HIST} for e in (d.get("entradas") or []) if isinstance(e, dict)]
    return JSONResponse({"ok": bool(d.get("ok")), "error": d.get("error"), "entradas": entradas}, headers={"Cache-Control": "no-store"})


@app.post("/api/historial/restaurar")
async def api_historial_restaurar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        d = await request.json()
        assert isinstance(d, dict)
        copia, confirmar = d.get("copia"), d.get("confirmar_claves", False)
        assert isinstance(copia, str) and HIST_COPIA_RE.match(copia) and isinstance(confirmar, bool)
    except Exception:
        return JSONResponse({"ok": False, "error": "Petición mal formada."}, status_code=400)
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/restaurar", json={"copia": copia, "confirmar_claves": confirmar})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_RESTAURAR}
    res.setdefault("ok", False)
    return JSONResponse(res, status_code=200 if r.status_code == 200 else 502)


# --------------------------------------------------------------------------- contraseña del panel (mejora 20)
# La web comprueba la actual, valida la nueva y calcula la huella (la de setup.sh); al aplicador solo viaja la HUELLA,
# que escribe en data/.clave_panel. La web la usa desde la siguiente petición (_hash_vigente). Nunca se registra.

@app.post("/api/clave-panel")
async def api_clave_panel(request: Request):
    if (err := _check_json_origen(request)):
        return err
    try:
        d = await request.json()
        assert isinstance(d, dict)
        actual, nueva, repetir, confirmar = d.get("actual"), d.get("nueva"), d.get("repetir"), d.get("confirmar_comun", False)
        assert all(isinstance(x, str) and len(x) <= 1024 for x in (actual, nueva, repetir)) and isinstance(confirmar, bool)
    except Exception:
        return JSONResponse({"ok": False, "error": "Petición mal formada."}, status_code=400)
    if not await asyncio.to_thread(_clave_ok, USUARIO, actual):
        await asyncio.sleep(1)  # frena las pruebas a ciegas desde una sesión abierta
        return JSONResponse({"ok": False, "campo": "actual", "error": "La contraseña actual no es correcta: no se ha cambiado nada."})
    if (error := cp.validar(nueva, repetir, actual)):
        return JSONResponse({"ok": False, "campo": "nueva", "error": error})
    if cp.es_comun(nueva, USUARIO) and not confirmar:
        return JSONResponse({"ok": False, "comun": True, "aviso": cp.AVISO_COMUN})
    huella = await asyncio.to_thread(cp.huella, nueva)
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=20) as c:
            r = await c.post("/clave-panel", json={"huella": huella})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__}): no se ha cambiado nada."}, status_code=503)
    res = res if isinstance(res, dict) else {}
    if r.status_code != 200 or not res.get("ok"):
        return JSONResponse({"ok": False, "error": "El aplicador no la ha guardado: sigue valiendo la actual."
                             + (f" ({str(res.get('error'))[:120]})" if res.get("error") else "")}, status_code=502)
    return JSONResponse({"ok": True, "historial": bool(res.get("historial")), "detalle": str(res.get("detalle") or "")[:200]})


# --------------------------------------------------------------------------- música (Focus)
# {encendida, estilo, max_minutos} y, si cambian, {emisoras}. Paso 0 aquí (la web tiene internet; el aplicador no):
# lectura REAL de 2 s de cada emisora nueva con ffmpeg (la misma orden que usa el robot; 403 = se guarda con aviso); para encender, emisora del estilo por defecto y plugin y parche [focus]
# montados en el robot (según el aplicador). Si algo falla, no se llama al aplicador (no se escribe nada).

SEG_LECTURA_EMISORA = 2.0
ESPERA_MAX_EMISORA = 8.0   # s como mucho hasta que llega el primer audio (conexión, TLS, redirecciones)
SR_PRUEBA = 16000          # PCM mono s16le, como lo pide el robot ([focus] en tts_base.py)
MIN_AUDIO_S = 1.0          # en los 2 s de lectura tiene que llegar al menos 1 s de audio
AVISO_403 = "La emisora rechazó la comprobación; puede que no suene en el robot"


def cmd_ffmpeg(ffmpeg: str, url: str) -> list:
    """La MISMA orden con la que el robot reproduce la emisora (parche [focus] de tts_base.py), sin tocar el
    User-Agent (el suyo de ffmpeg), más una lista blanca de protocolos: solo red, nunca archivos locales."""
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "warning",
            "-protocol_whitelist", "http,https,tcp,tls,httpproxy,crypto",
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
            "-reconnect_delay_max", "5", "-rw_timeout", "10000000",
            "-i", url, "-vn", "-ac", "1", "-ar", str(SR_PRUEBA), "-f", "s16le", "pipe:1"]


def _motivo_ffmpeg(err: str) -> dict:
    """Traduce el error de ffmpeg (sin audio) a {ok, detalle[, aviso]}."""
    m = re.search(r"Server returned (\d{3})", err)
    if m and m.group(1) == "403":
        return {"ok": True, "aviso": True, "detalle": AVISO_403}
    if m:
        return {"ok": False, "detalle": f"la emisora responde HTTP {m.group(1)}"}
    if "Invalid data found" in err or "could not find codec" in err.lower() or "Decoder" in err:
        return {"ok": False, "detalle": "no es audio que se pueda reproducir: pon la URL directa del stream, no la de "
                                        "su página ni una lista .m3u o .pls"}
    if re.search(r"Connection refused|resolve|timed out|Network is unreachable|No route|Connection reset", err, re.I):
        return {"ok": False, "detalle": "no se puede conectar con la emisora"}
    ultima = (err.strip().splitlines() or ["sin detalle"])[-1][:160]
    return {"ok": False, "detalle": f"ffmpeg no ha podido leerla ({ultima})"}


async def probar_emisora(url: str, segundos: float = SEG_LECTURA_EMISORA, espera_max: float = ESPERA_MAX_EMISORA) -> dict:
    """Paso 0 de la Música: ffmpeg (el del panel, misma versión que el del robot) lee DE VERDAD la emisora
    `segundos` desde que llega el primer audio. {ok, detalle[, aviso]}. No guarda ni reproduce nada.
    Si la emisora contesta 403 a la comprobación: ok con aviso (se puede guardar; puede que no suene)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "detalle": "falta ffmpeg en la imagen del panel: no se puede comprobar la emisora"}
    try:
        proc = await asyncio.create_subprocess_exec(*cmd_ffmpeg(ffmpeg, url), stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as exc:
        return {"ok": False, "detalle": f"ffmpeg no arranca ({type(exc).__name__})"}
    bucle = asyncio.get_running_loop()
    t0, t_audio, n, acabada = bucle.time(), None, 0, False
    try:
        while True:
            limite = (t_audio + segundos) if t_audio is not None else (t0 + espera_max)
            queda = limite - bucle.time()
            if queda <= 0:
                break
            try:
                trozo = await asyncio.wait_for(proc.stdout.read(65536), queda)
            except asyncio.TimeoutError:
                break
            if not trozo:
                acabada = True
                break
            if t_audio is None:
                t_audio = bucle.time()
            n += len(trozo)
    finally:
        if proc.returncode is None:
            proc.kill()
        try:
            err = (await asyncio.wait_for(proc.stderr.read(), 3)).decode("utf-8", "replace")
            await asyncio.wait_for(proc.wait(), 3)
        except Exception:
            err = ""
    audio_s = n / (SR_PRUEBA * 2)
    if t_audio is None:
        return _motivo_ffmpeg(err) if acabada else {"ok": False, "detalle": f"en {espera_max:g} s no ha llegado audio de la emisora"}
    if acabada and bucle.time() - t_audio < segundos and audio_s < segundos:
        return {"ok": False, "detalle": f"el audio se acabó a los {audio_s:.1f} s: no es una emisora continua"}
    if audio_s < MIN_AUDIO_S:
        return {"ok": False, "detalle": f"en {segundos:g} s solo llegaron {audio_s:.1f} s de audio: la emisora va cortada"}
    return {"ok": True, "detalle": f"escuchada {segundos:g} s con ffmpeg: {audio_s:.1f} s de audio"}


def estado_aplicador_musica(timeout=3) -> dict:
    """{plugin_montado, tts_montado}: bool o None (no se pudo comprobar)."""
    try:
        with _aplicador() as c:
            c.timeout = timeout
            d = c.get("/musica/estado").json()
            return {"plugin_montado": d.get("plugin_montado"), "tts_montado": d.get("tts_montado")}
    except Exception:
        return {"plugin_montado": None, "tts_montado": None}


@app.get("/api/musica")
def api_musica():
    try:
        cfg, _ = load_config()
        return JSONResponse(mu.leer_musica(cfg))
    except Exception as exc:
        return JSONResponse({"error": type(exc).__name__}, status_code=503)


@app.post("/api/musica/aplicar")
async def api_musica_aplicar(request: Request):
    if (err := _check_json_origen(request)):
        return err
    emisoras = None
    try:
        d = await request.json()
        assert isinstance(d, dict)
        encendida, estilo, max_minutos = mu.normalizar(d.get("encendida"), d.get("estilo"), d.get("max_minutos"))
        if d.get("emisoras") is not None:
            emisoras = mu.normalizar_emisoras(d.get("emisoras"))
    except ErrorEdicion as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception:
        return JSONResponse({"ok": False, "error": "Petición mal formada."}, status_code=400)
    try:
        cfg, _ = load_config()
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"No se ha podido leer la configuración ({type(exc).__name__})."}, status_code=503)
    est = mu.leer_musica(cfg)
    if not est["ok"]:
        return JSONResponse({"ok": False, "error": "No hay bloque plugins.musica_foco o el robot no usa function_call: "
                                                   "el panel no lo cambia."}, status_code=400)
    if emisoras is not None and mu.emisoras_iguales(cfg, emisoras) and mu.urls_cfg(cfg) == mu.lista_blanca(emisoras):
        emisoras = None  # son las que ya hay: no se tocan
    if (emisoras is None and (encendida, estilo, max_minutos) == (est["encendida"], est["estilo"], est["max_minutos"])
            and not est["parcial"]):
        return JSONResponse({"ok": False, "sin_cambios": True, "pasos": [
            {"paso": "0. Comprobar", "ok": True, "detalle": "ya es la configuración actual; no se guarda ni se reinicia"}]})
    # Paso 0 (sin tocar nada)
    pasos, avisos = [], []
    actuales = {e: v["url"] for e, v in est["emisoras"].items()}
    resultantes = {e: u for e, u in emisoras.items() if u} if emisoras is not None else actuales
    if emisoras is not None:
        en_lista = set(mu.urls_cfg(cfg))
        nuevas = list(dict.fromkeys(u for u in resultantes.values() if u not in en_lista))
        lecturas = dict(zip(nuevas, await asyncio.gather(*(probar_emisora(u) for u in nuevas))))
        for e, v in mu.ESTILOS.items():
            u = emisoras[e]
            if u in lecturas:
                pasos.append({"paso": f"0. Emisora «{v['nombre']}»", "ok": lecturas[u]["ok"],
                              "detalle": f"{mu.nombre_emisora(u)}: {lecturas[u]['detalle']}",
                              **({"aviso": True} if lecturas[u].get("aviso") else {})})
                if lecturas[u].get("aviso"):
                    avisos.append(f"«{v['nombre']}» ({mu.nombre_emisora(u)}): {lecturas[u]['detalle']}.")
            elif u:
                pasos.append({"paso": f"0. Emisora «{v['nombre']}»", "ok": True,
                              "detalle": f"{mu.nombre_emisora(u)}: ya estaba en la lista blanca"})
            elif e in actuales:
                pasos.append({"paso": f"0. Emisora «{v['nombre']}»", "ok": True, "detalle": "se quita: el estilo se queda sin emisora"})
    emi = resultantes.get(estilo)
    nombre_est = mu.ESTILOS[estilo]["nombre"]
    pasos.append({"paso": "0. Emisora", "ok": bool(emi) or not encendida, "detalle": (
        f"{nombre_est}: {mu.nombre_emisora(emi)}, en la lista blanca" if emi else
        f"{nombre_est} no tiene emisora: escribe su URL para encender la música" if encendida else
        f"{nombre_est} sin emisora (la música queda apagada)")})
    if encendida:
        mon = await asyncio.to_thread(estado_aplicador_musica)
        ok = mon["plugin_montado"] is True and mon["tts_montado"] is True
        pasos.append({"paso": "0. Plugin en el robot", "ok": ok, "detalle": "plugin musica_foco y parche [focus] montados" if ok else
                      ("no se ha podido comprobar en el robot" if None in mon.values() else
                       "falta el montaje del plugin musica_foco.py o del parche tts_base.py en el robot")})
    if not all(p["ok"] for p in pasos):
        pasos.append({"paso": "Resultado", "ok": False, "detalle": "no se ha guardado nada; el robot sigue como estaba"})
        return JSONResponse({"ok": False, "pasos": pasos, **({"avisos": avisos} if avisos else {})})
    try:
        async with httpx.AsyncClient(base_url=APLICADOR, headers={"X-Latiddo-Token": TOKEN_APLICADOR}, timeout=180) as c:
            r = await c.post("/aplicar-musica", json={"encendida": encendida, "estilo": estilo, "max_minutos": max_minutos,
                                                      **({"emisoras": emisoras} if emisoras is not None else {})})
            res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Aplicador no disponible ({type(exc).__name__})."}, status_code=503)
    res = {k: v for k, v in (res if isinstance(res, dict) else {}).items() if k in _CAMPOS_APLICADOR}
    res["pasos"] = pasos + (res.get("pasos") or [])
    res.setdefault("ok", False)
    if avisos:
        res["avisos"] = avisos
    try:
        cfg2, _ = load_config()
        res["musica"] = mu.leer_musica(cfg2)  # estado nuevo
    except Exception:
        pass
    return JSONResponse(res, status_code=200 if r.status_code == 200 else 502)


@app.get("/salud")
def salud():
    return {"ok": CONFIG_PATH.is_file()}
