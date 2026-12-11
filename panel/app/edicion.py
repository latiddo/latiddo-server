"""Edicion ACOTADA del .config.yaml de produccion (funciones puras, sin E/S salvo leer motores.json).

Solo se tocan estas claves, a nivel de texto, para conservar comentarios y formato:
  - prompt                               (bloque literal «prompt: |» de nivel superior)
  - plugins.get_weather.default_location (una linea)
  - TTS.OpenAITTS.speed                  (una linea; la velocidad solo aplica a Piper)
  - selected_module.TTS                  (una linea; solo modulos de motores FUNCIONALES)
  - TTS.<modulo del motor elegido>.voice (una linea; solo voces de ESE motor)

La lista blanca de motores y voces es app/motores.json (catalogo de Latiddo).
`validar` garantiza que el YAML resultante parsea igual que lo hace el servidor
(config_loader.read_config == yaml.safe_load) y que, comparado con el original,
SOLO difieren esas rutas y con exactamente los valores pedidos.
"""

import copy
import json
import re
from pathlib import Path

import yaml

VELOCIDAD_MIN = 0.8
VELOCIDAD_MAX = 1.3
PROMPT_MAX = 8000
CIUDAD_MAX = 80

# --------------------------------------------------------------------------- catalogo
CATALOGO = json.loads((Path(__file__).with_name("motores.json")).read_text(encoding="utf-8"))
MOTORES = {m["id"]: m for m in CATALOGO["motores"]}
# Solo los funcionales se pueden elegir; su «modulo» es la clave de selected_module.TTS
FUNCIONALES = {mid: m for mid, m in MOTORES.items() if m.get("funcional") and m.get("modulo")}
MODULO_A_MOTOR = {m["modulo"]: mid for mid, m in FUNCIONALES.items()}
VOCES_POR_MOTOR = {mid: {v["id"]: v["nombre"] for v in m["voces"]} for mid, m in FUNCIONALES.items()}
VOCES = VOCES_POR_MOTOR["piper"]  # compatibilidad: voces de Piper
# Voces que Piper NO puede bajar de internet (alias locales, p. ej. sharvard voz 2): solo se pueden
# elegir si ya estan instaladas en piper-tts (lo comprueba la web, que es quien habla con Piper).
NO_DESCARGABLES = {mid: {v["id"] for v in m["voces"] if v.get("descargable") is False} for mid, m in FUNCIONALES.items()}

for _mid, _vs in VOCES_POR_MOTOR.items():  # ids de voz usados tal cual como escalar YAML plano
    assert all(re.fullmatch(r"[A-Za-z0-9_\-]+", v) for v in _vs), f"id de voz no seguro en {_mid}"
for _mod in MODULO_A_MOTOR:
    assert re.fullmatch(r"[A-Za-z0-9_]+", _mod), "modulo no seguro"

RUTAS_FIJAS = (
    ("prompt",),
    ("plugins", "get_weather", "default_location"),
    ("TTS", "OpenAITTS", "speed"),
    ("selected_module", "TTS"),
)


def rutas_para(modulo: str):
    return RUTAS_FIJAS + (("TTS", modulo, "voice"),)


class ErrorEdicion(ValueError):
    """Error con mensaje en espanol apto para mostrar al usuario."""


# --------------------------------------------------------------------------- campos

def normalizar_motor_voz(motor, voz):
    if not isinstance(motor, str) or motor.strip() not in FUNCIONALES:
        raise ErrorEdicion("El motor TTS no esta disponible (solo se pueden elegir motores funcionales).")
    motor = motor.strip()
    if not isinstance(voz, str) or voz.strip() not in VOCES_POR_MOTOR[motor]:
        raise ErrorEdicion(f"La voz no esta en la lista de voces permitidas para {MOTORES[motor]['nombre']}.")
    return motor, voz.strip()


def normalizar_campos(prompt, ciudad, velocidad, motor, voz):
    if not isinstance(prompt, str) or not isinstance(ciudad, str):
        raise ErrorEdicion("Personalidad y ciudad deben ser texto.")
    prompt = prompt.replace("\r\n", "\n").replace("\r", "\n")
    prompt = "\n".join(linea.rstrip() for linea in prompt.split("\n")).strip()
    if not prompt:
        raise ErrorEdicion("La personalidad no puede estar vacia.")
    if len(prompt) > PROMPT_MAX:
        raise ErrorEdicion(f"La personalidad supera {PROMPT_MAX} caracteres.")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", prompt):
        raise ErrorEdicion("La personalidad contiene caracteres de control no permitidos.")

    ciudad = ciudad.strip()
    if not ciudad:
        raise ErrorEdicion("La ciudad no puede estar vacia.")
    if len(ciudad) > CIUDAD_MAX or re.search(r"[\x00-\x1f\x7f]", ciudad):
        raise ErrorEdicion("La ciudad no es valida (maximo 80 caracteres, una sola linea).")

    if isinstance(velocidad, bool):
        raise ErrorEdicion("La velocidad debe ser un numero.")
    try:
        velocidad = round(float(velocidad), 2)
    except (TypeError, ValueError):
        raise ErrorEdicion("La velocidad debe ser un numero.")
    if not (VELOCIDAD_MIN <= velocidad <= VELOCIDAD_MAX):
        raise ErrorEdicion(f"La velocidad debe estar entre {VELOCIDAD_MIN} y {VELOCIDAD_MAX}.")
    motor, voz = normalizar_motor_voz(motor, voz)
    return prompt, ciudad, velocidad, motor, voz


def formatear_velocidad(v: float) -> str:
    return f"{v:.1f}" if v == round(v, 1) else f"{v:.2f}"


# --------------------------------------------------------------------------- texto

_VALOR_LINEA = re.compile(
    r"^(?P<cab>\s*[A-Za-z_]+:[ \t]*)"
    r"(?P<val>\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^#\n]*?)"
    r"(?P<com>[ \t]+#.*)?$"
)


def _bloque(lineas, inicio, indent_hijos):
    """Indices [inicio+1, fin) de las lineas hijas de la clave en `inicio`."""
    fin = inicio + 1
    while fin < len(lineas):
        l = lineas[fin]
        if l.strip() and not l.startswith(" " * indent_hijos):
            break
        fin += 1
    return fin


def _buscar_unica(lineas, patron, desde=0, hasta=None, que=""):
    hasta = len(lineas) if hasta is None else hasta
    hits = [i for i in range(desde, hasta) if re.match(patron, lineas[i])]
    if len(hits) != 1:
        raise ErrorEdicion(f"No se encuentra de forma unica «{que}» en el .config.yaml ({len(hits)} coincidencias).")
    return hits[0]


def _sustituir_valor(linea, nuevo_valor, que):
    m = _VALOR_LINEA.match(linea)
    if not m:
        raise ErrorEdicion(f"Formato inesperado en la linea de «{que}».")
    return m.group("cab") + nuevo_valor + (m.group("com") or "")


def _linea_hija(lineas, padre_re, padre_que, hijo, nieto=None):
    """Localiza de forma unica padre (col 0) -> hijo (2 esp.) [-> nieto (4 esp.)]."""
    i_p = _buscar_unica(lineas, padre_re, que=padre_que)
    f_p = _bloque(lineas, i_p, 2)
    if nieto is None:
        return _buscar_unica(lineas, rf"^  {re.escape(hijo)}:", i_p + 1, f_p, f"{padre_que}.{hijo}")
    i_h = _buscar_unica(lineas, rf"^  {re.escape(hijo)}:\s*(#.*)?$", i_p + 1, f_p, f"{padre_que}.{hijo}")
    f_h = _bloque(lineas, i_h, 4)
    return _buscar_unica(lineas, rf"^    {re.escape(nieto)}:", i_h + 1, f_h, f"{padre_que}.{hijo}.{nieto}")


def aplicar_cambios(texto: str, prompt: str, ciudad: str, velocidad: float, motor: str, voz: str) -> str:
    lineas = texto.split("\n")
    modulo = FUNCIONALES[motor]["modulo"]

    # 1) TTS.OpenAITTS.speed (la velocidad solo aplica a Piper)
    i = _linea_hija(lineas, r"^TTS:\s*(#.*)?$", "TTS", "OpenAITTS", "speed")
    lineas[i] = _sustituir_valor(lineas[i], formatear_velocidad(velocidad), "speed")

    # 2) selected_module.TTS -> modulo del motor elegido (lista blanca, escalar plano)
    i = _linea_hija(lineas, r"^selected_module:\s*(#.*)?$", "selected_module", "TTS")
    lineas[i] = _sustituir_valor(lineas[i], modulo, "selected_module.TTS")

    # 3) TTS.<modulo>.voice (solo la voz del motor elegido; la del otro motor no se toca)
    i = _linea_hija(lineas, r"^TTS:\s*(#.*)?$", "TTS", modulo, "voice")
    lineas[i] = _sustituir_valor(lineas[i], voz, f"TTS.{modulo}.voice")

    # 4) plugins.get_weather.default_location (json.dumps produce un escalar YAML valido)
    i = _linea_hija(lineas, r"^plugins:\s*(#.*)?$", "plugins", "get_weather", "default_location")
    lineas[i] = _sustituir_valor(lineas[i], json.dumps(ciudad, ensure_ascii=False), "default_location")

    # 5) prompt de nivel superior (bloque literal). Se reemplazan solo sus lineas con
    #    contenido; las lineas en blanco/comentarios que lo siguen se conservan.
    i_pr = _buscar_unica(lineas, r"^prompt:\s*\|[-+]?\s*$", que="prompt: |")
    fin = i_pr + 1
    ultimo = i_pr
    while fin < len(lineas):
        l = lineas[fin]
        if l.strip() and not l.startswith(" "):
            break
        if l.strip():
            ultimo = fin
        fin += 1
    nuevo = ["prompt: |"] + [("  " + l) if l else "" for l in prompt.split("\n")]
    lineas[i_pr:ultimo + 1] = nuevo

    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def _get(d, ruta):
    for k in ruta:
        d = d[k]
    return d


def _quitar(d, ruta):
    for k in ruta[:-1]:
        d = d[k]
    d.pop(ruta[-1], None)


def leer_campos(cfg: dict) -> dict:
    modulo = str(_get(cfg, ("selected_module", "TTS")) or "")
    motor = MODULO_A_MOTOR.get(modulo, "")
    tts = cfg.get("TTS", {}) or {}
    return {
        "prompt": str(_get(cfg, ("prompt",)) or "").strip(),
        "ciudad": str(_get(cfg, ("plugins", "get_weather", "default_location")) or ""),
        "velocidad": float(_get(cfg, ("TTS", "OpenAITTS", "speed")) or 1.0),
        "modulo": modulo,
        "motor": motor,
        "voz": str((tts.get(modulo) or {}).get("voice") or ""),
        # voz configurada en cada motor funcional (para preseleccionar al cambiar de motor)
        "voces_configuradas": {mid: str((tts.get(m["modulo"]) or {}).get("voice") or "")
                               for mid, m in FUNCIONALES.items()},
    }


def validar(texto_viejo, texto_nuevo, prompt, ciudad, velocidad, motor, voz) -> None:
    try:
        viejo = yaml.safe_load(texto_viejo)
        nuevo = yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es valido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    try:
        got = leer_campos(nuevo)
    except (KeyError, TypeError, AttributeError):
        raise ErrorEdicion("Falta alguna de las claves editables en el resultado.")
    if _get(nuevo, ("prompt",)).rstrip("\n") != prompt:
        raise ErrorEdicion("La personalidad no se ha escrito exactamente como se pidio.")
    if got["ciudad"] != ciudad:
        raise ErrorEdicion("La ciudad no se ha escrito exactamente como se pidio.")
    if abs(got["velocidad"] - velocidad) > 1e-9:
        raise ErrorEdicion("La velocidad no se ha escrito exactamente como se pidio.")
    if got["motor"] != motor or got["modulo"] != FUNCIONALES[motor]["modulo"]:
        raise ErrorEdicion("El motor TTS no se ha escrito exactamente como se pidio.")
    if got["voz"] != voz:
        raise ErrorEdicion("La voz no se ha escrito exactamente como se pidio.")
    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    for r in rutas_para(FUNCIONALES[motor]["modulo"]):
        _quitar(a, r)
        _quitar(b, r)
    if a != b:
        raise ErrorEdicion("La edicion cambiaria otras claves ademas de las permitidas. No se escribe.")


def preparar(texto_viejo: str, prompt, ciudad, velocidad, motor, voz) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion."""
    prompt, ciudad, velocidad, motor, voz = normalizar_campos(prompt, ciudad, velocidad, motor, voz)
    texto_nuevo = aplicar_cambios(texto_viejo, prompt, ciudad, velocidad, motor, voz)
    validar(texto_viejo, texto_nuevo, prompt, ciudad, velocidad, motor, voz)
    return texto_nuevo
