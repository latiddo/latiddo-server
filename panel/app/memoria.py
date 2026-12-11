"""Memoria de conversacion: edicion ACOTADA del .config.yaml (funciones puras, sin red).

Solo se tocan, a nivel de texto (conservando comentarios y formato):
  - selected_module.Memory        -> nomem | mem_local_short | mem0ai (lista blanca MODOS)
  - Memory.mem_local_short.llm    -> SIEMPRE "" (el resumen lo hace el cerebro activo)
  - Memory.mem0ai.api_key         -> SOLO si se ha tecleado una clave nueva (modo Nube)

La clave de Mem0 es de SOLO ESCRITURA, como las del cerebro: nunca sale en mensajes
(los ErrorEdicion no la incluyen y todo texto de respuesta pasa por cerebro.tapar()).

Tambien: lectura de la memoria LOCAL guardada (data/.memory.yaml) para mostrarla en la web.
"""

import copy
import json
from pathlib import Path

import yaml

from app.cerebro import CLAVE_RE, _escalar, es_clave_real, info_clave
from app.edicion import ErrorEdicion, _get, _linea_hija, _quitar, _sustituir_valor

MODOS = {
    "off": {"bloque": "nomem", "nombre": "Off · sin memoria"},
    "local": {"bloque": "mem_local_short", "nombre": "Local · resumen en este servidor"},
    "nube": {"bloque": "mem0ai", "nombre": "Nube · Mem0"},
}
BLOQUE_A_MODO = {m["bloque"]: k for k, m in MODOS.items()}
RUTAS = (("selected_module", "Memory"), ("Memory", "mem_local_short", "llm"), ("Memory", "mem0ai", "api_key"))
ARCHIVO_MEMORIA = ".memory.yaml"        # data/.memory.yaml (lo escribe mem_local_short del robot)
PARCHE = "mem_local_short.py"            # data/mem_local_short.py (parche [memfix], montado en el robot)
MAX_ARCHIVO = 1_000_000                  # no se muestra una memoria de mas de 1 MB


# --------------------------------------------------------------------------- lectura

def _bloques(cfg: dict) -> dict:
    return (cfg.get("Memory") or {}) if isinstance(cfg, dict) else {}


def bloque_ok(cfg: dict, modo: str) -> bool:
    b = _bloques(cfg).get(MODOS[modo]["bloque"])
    return isinstance(b, dict) and b.get("type") == MODOS[modo]["bloque"]


def clave_guardada(cfg: dict):
    """Clave de Mem0 ya guardada (SOLO uso interno del servidor) o None."""
    v = (_bloques(cfg).get("mem0ai") or {}).get("api_key")
    return v.strip() if es_clave_real(v) else None


def leer_memoria(cfg: dict) -> dict:
    """Estado de la memoria SIN claves: apto para enviarse al navegador."""
    sel = str(((cfg.get("selected_module") or {}).get("Memory")) or "")
    local = _bloques(cfg).get("mem_local_short") or {}
    return {
        "modulo": sel,
        "modo": BLOQUE_A_MODO.get(sel, ""),
        "bloques_ok": {m: bloque_ok(cfg, m) for m in MODOS},
        "llm_local": "" if local.get("llm") in (None, "") else str(local.get("llm")),
        "clave_mem0": info_clave((_bloques(cfg).get("mem0ai") or {}).get("api_key")),
    }


def leer_archivo(data_dir: Path) -> dict:
    """Memoria LOCAL guardada (data/.memory.yaml), una entrada por dispositivo. Solo lectura."""
    p = Path(data_dir) / ARCHIVO_MEMORIA
    if not p.is_file():
        return {"existe": False, "entradas": []}
    st = p.stat()
    if st.st_size > MAX_ARCHIVO:
        return {"existe": True, "tam": st.st_size, "mtime": st.st_mtime, "entradas": [],
                "error": "El archivo es demasiado grande para mostrarlo aquí."}
    try:
        datos = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        return {"existe": True, "tam": st.st_size, "mtime": st.st_mtime, "entradas": [],
                "error": f"No se puede leer ({type(exc).__name__})."}
    if not isinstance(datos, dict):
        datos = {"?": datos}
    entradas = []
    for dispositivo, mem in datos.items():
        texto = "" if mem is None else str(mem)
        try:  # el robot guarda un JSON en texto: se muestra con sangria
            texto = json.dumps(json.loads(texto), ensure_ascii=False, indent=2)
        except (ValueError, TypeError):
            pass
        entradas.append({"dispositivo": str(dispositivo), "memoria": texto.strip(), "caracteres": len(texto.strip())})
    return {"existe": True, "tam": st.st_size, "mtime": st.st_mtime, "entradas": entradas}


# --------------------------------------------------------------------------- normalizacion

def normalizar(modo, clave):
    if not isinstance(modo, str) or modo.strip() not in MODOS:
        raise ErrorEdicion("Ese modo de memoria no existe (Off, Local o Nube).")
    modo = modo.strip()
    if clave is not None and not isinstance(clave, str):
        raise ErrorEdicion("La clave debe ser texto.")
    clave = (clave or "").strip() or None
    if clave is not None and modo != "nube":
        raise ErrorEdicion("La clave de Mem0 solo se envía con el modo Nube.")
    if clave is not None and not CLAVE_RE.fullmatch(clave):
        raise ErrorEdicion("La clave no tiene un formato válido (8–300 caracteres: letras, números, . _ -; sin espacios).")
    return modo, clave


# --------------------------------------------------------------------------- texto

def aplicar_cambios(texto: str, modo: str, clave) -> str:
    lineas = texto.split("\n")
    i = _linea_hija(lineas, r"^selected_module:\s*(#.*)?$", "selected_module", "Memory")
    lineas[i] = _sustituir_valor(lineas[i], MODOS[modo]["bloque"], "selected_module.Memory")

    i = _linea_hija(lineas, r"^Memory:\s*(#.*)?$", "Memory", "mem_local_short", "llm")
    lineas[i] = _sustituir_valor(lineas[i], '""', "Memory.mem_local_short.llm")

    if clave is not None:
        i = _linea_hija(lineas, r"^Memory:\s*(#.*)?$", "Memory", "mem0ai", "api_key")
        lineas[i] = _sustituir_valor(lineas[i], _escalar(clave), "Memory.mem0ai.api_key")
    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def validar(texto_viejo: str, texto_nuevo: str, modo: str, clave) -> None:
    try:
        viejo = yaml.safe_load(texto_viejo)
        nuevo = yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    try:
        sel = _get(nuevo, ("selected_module", "Memory"))
        llm = _get(nuevo, ("Memory", "mem_local_short", "llm"))
    except (KeyError, TypeError):
        raise ErrorEdicion("Falta selected_module.Memory o Memory.mem_local_short.llm en el resultado.")
    if sel != MODOS[modo]["bloque"]:
        raise ErrorEdicion("El modo no se ha escrito exactamente como se pidió.")
    if llm != "":
        raise ErrorEdicion("Memory.mem_local_short.llm debe quedar vacío (cerebro activo).")
    if not bloque_ok(nuevo, modo):
        raise ErrorEdicion(f"El bloque Memory.{MODOS[modo]['bloque']} no existe o no es del tipo esperado. No se escribe.")
    if modo == "nube":
        guardada = (_bloques(nuevo).get("mem0ai") or {}).get("api_key")
        if clave is not None and guardada != clave:
            raise ErrorEdicion("La clave no se ha escrito exactamente como se pidió.")
        if clave is None and not es_clave_real(guardada):
            raise ErrorEdicion("Mem0 no tiene una clave guardada: hay que escribirla.")

    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    # la clave de Mem0 solo puede cambiar si se ha tecleado una; si no, cuenta para la invariante
    for r in RUTAS if clave is not None else RUTAS[:2]:
        _quitar(a, r)
        _quitar(b, r)
    if a != b:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, modo, clave) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion (sin la clave)."""
    modo, clave = normalizar(modo, clave)
    if not bloque_ok(yaml.safe_load(texto_viejo) or {}, modo):
        raise ErrorEdicion(f"El bloque Memory.{MODOS[modo]['bloque']} no existe o no es del tipo esperado.")
    texto_nuevo = aplicar_cambios(texto_viejo, modo, clave)
    validar(texto_viejo, texto_nuevo, modo, clave)
    return texto_nuevo
