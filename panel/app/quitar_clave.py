"""[12] Quitar una clave de API (Cerebro, Oído o Mem0): funciones puras, sin red. Las usa el aplicador.

Qué cambia, a nivel de texto (conservando comentarios y formato), y NADA más (lo comprueba validar()):
  - Cerebro:  LLM.<bloque>.api_key -> ""   y, si ese proveedor estaba en uso, selected_module.LLM -> SinCerebroLLM
              (el robot contesta «Todavía no tengo cerebro…»; si el bloque SinCerebroLLM no existe, se añade).
  - Oído:     ASR.<bloque>.api_key -> ""   y, si estaba en uso, selected_module.ASR -> VoskASR (oído local).
  - Mem0:     Memory.mem0ai.api_key -> ""  y, si estaba en uso, selected_module.Memory -> nomem (memoria Off).

Copias del Historial: la clave quitada se sustituye por MARCADOR en todas las copias (.bak_panel_* y .bak_setup_*).
Al restaurar una copia con el marcador: si ahora hay clave de ese proveedor se usa esa; si no la hay y la copia la
usaba, se pide volver a ponerla antes; si la copia no la usaba, queda vacía. Nunca se devuelve una clave.
"""

import copy
import re

import yaml

from app import cerebro as cb
from app import memoria as me
from app import oido as od
from app.edicion import ErrorEdicion, _buscar_unica, _get, _linea_hija, _quitar, _sustituir_valor

MARCADOR = "«clave quitada»"           # no pasa por clave real (CLAVE_RE): ni el panel ni el robot la usan
MARCADOR_YAML = '"«clave quitada»"'
SIN_CEREBRO = "SinCerebroLLM"
FRASE_SIN_CEREBRO = "Todavía no tengo cerebro. Abre el panel de Latiddo para elegirlo."
BLOQUE_SIN_CEREBRO = [
    "  # [sin_cerebro] Sin cerebro elegido (se quitó la clave del que estaba en uso). El robot contesta esta frase en",
    "  # voz (proveedor robot/proveedores/sin_cerebro). Elige el cerebro en el panel (tarjeta Cerebro).",
    f"  {SIN_CEREBRO}:",
    "    type: sin_cerebro",
    f'    frase: "{FRASE_SIN_CEREBRO}"',
]
TARJETAS = ("cerebro", "oido", "memoria")


def _cargar(texto):
    try:
        d = yaml.safe_load(texto)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML no es válido: {type(exc).__name__}.")
    if not isinstance(d, dict):
        raise ErrorEdicion("El YAML no es un diccionario.")
    return d


def _poner(lineas, padre, hijo, nieto, valor):
    i = _linea_hija(lineas, rf"^{padre}:\s*(#.*)?$", padre, hijo, nieto)
    lineas[i] = _sustituir_valor(lineas[i], valor, ".".join(x for x in (padre, hijo, nieto) if x))


def objetivo(cfg: dict, tarjeta: str, proveedor=None) -> dict:
    """{ruta_clave, seccion, bloque, nombre, en_uso, destino} de lo que se quitaría. ErrorEdicion si no hay clave."""
    sel = cfg.get("selected_module") or {}
    if tarjeta == "cerebro":
        if proveedor not in cb.FUNCIONALES:
            raise ErrorEdicion("Ese proveedor no está disponible.")
        bloque, nombre, seccion, destino = cb.FUNCIONALES[proveedor]["bloque"], cb.FUNCIONALES[proveedor]["nombre"], "LLM", SIN_CEREBRO
        guardada = cb.clave_guardada(cfg, proveedor)
    elif tarjeta == "oido":
        if proveedor not in od.PROVEEDORES:
            raise ErrorEdicion("Ese proveedor del oído no existe.")
        bloque, nombre, seccion, destino = od.PROVEEDORES[proveedor]["bloque"], od.PROVEEDORES[proveedor]["nombre"], "ASR", od.LOCAL["bloque"]
        guardada = od.clave_guardada(cfg, proveedor)
    elif tarjeta == "memoria":
        bloque, nombre, seccion, destino = "mem0ai", "Mem0", "Memory", me.MODOS["off"]["bloque"]
        guardada = me.clave_guardada(cfg)
    else:
        raise ErrorEdicion("Esa tarjeta no tiene claves que quitar.")
    if guardada is None:
        raise ErrorEdicion(f"No hay ninguna clave de {nombre} guardada.")
    return {"ruta_clave": (seccion, bloque, "api_key"), "seccion": seccion, "bloque": bloque, "nombre": nombre,
            "en_uso": sel.get(seccion) == bloque, "destino": destino}


def aplicar_cambios(texto: str, ob: dict) -> str:
    lineas = texto.split("\n")
    _poner(lineas, ob["seccion"], ob["bloque"], "api_key", '""')
    if ob["en_uso"]:
        if ob["seccion"] == "LLM" and not any(re.match(rf"^  {SIN_CEREBRO}:\s*(#.*)?$", l) for l in lineas):
            i_llm = _buscar_unica(lineas, r"^LLM:\s*(#.*)?$", que="LLM")
            lineas[i_llm + 1:i_llm + 1] = BLOQUE_SIN_CEREBRO
        _poner(lineas, "selected_module", ob["seccion"], None, ob["destino"])
    return "\n".join(lineas)


def validar(texto_viejo: str, texto_nuevo: str, ob: dict) -> None:
    viejo, nuevo = _cargar(texto_viejo), _cargar(texto_nuevo)
    try:
        if _get(nuevo, ob["ruta_clave"]) != "":
            raise ErrorEdicion("La clave no ha quedado vacía. No se escribe.")
        sel = _get(nuevo, ("selected_module", ob["seccion"]))
    except (KeyError, TypeError):
        raise ErrorEdicion("Falta el bloque o selected_module en el resultado. No se escribe.")
    if ob["en_uso"]:
        if sel != ob["destino"]:
            raise ErrorEdicion("El módulo en uso no ha cambiado como se pidió. No se escribe.")
        b = (nuevo.get(ob["seccion"]) or {}).get(ob["destino"])
        if ob["seccion"] == "LLM" and not (isinstance(b, dict) and b.get("type") == "sin_cerebro"):
            raise ErrorEdicion("Falta el bloque SinCerebroLLM. No se escribe.")
        if ob["seccion"] == "ASR" and not od.vosk_ok(nuevo):
            raise ErrorEdicion("No se puede volver al oído local: falta el bloque de Vosk. No se escribe.")
        if ob["seccion"] == "Memory" and not me.bloque_ok(nuevo, "off"):
            raise ErrorEdicion("No se puede pasar la memoria a Off: falta el bloque nomem. No se escribe.")
    elif sel != _get(viejo, ("selected_module", ob["seccion"])):
        raise ErrorEdicion("El módulo en uso no debía cambiar. No se escribe.")
    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    for d in (a, b):
        _quitar(d, ob["ruta_clave"])
        _quitar(d, ("selected_module", ob["seccion"]))
    if ob["en_uso"] and ob["seccion"] == "LLM" and SIN_CEREBRO not in (viejo.get("LLM") or {}):
        _quitar(b, ("LLM", SIN_CEREBRO))
    if a != b:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, tarjeta, proveedor=None) -> tuple[str, dict]:
    """(texto nuevo, objetivo). Lanza ErrorEdicion (sin la clave) si no se puede."""
    ob = objetivo(_cargar(texto_viejo), tarjeta, proveedor)
    nuevo = aplicar_cambios(texto_viejo, ob)
    validar(texto_viejo, nuevo, ob)
    return nuevo, ob


# --------------------------------------------------------------------------- copias del Historial

def _patron_valor(clave: str):
    """`clave` como VALOR completo de una línea «clave: valor» (con o sin comillas, con comentario opcional)."""
    return re.compile(r"^(?P<cab>\s*[A-Za-z_][\w\-]*:\s*)(?P<q>[\"']?)" + re.escape(clave) + r"(?P=q)(?P<com>\s+#.*)?\s*$")


def tachar(texto: str, clave: str) -> tuple[str, int]:
    """Sustituye `clave` (valor entero de una línea) por el marcador. (texto, nº de líneas cambiadas). Si la clave
    aparece de otra forma (dentro de otro texto), lanza ErrorEdicion: no se toca a ciegas."""
    pat = _patron_valor(clave)
    lineas, n = texto.split("\n"), 0
    for i, l in enumerate(lineas):
        m = pat.match(l)
        if m:
            lineas[i] = m.group("cab") + MARCADOR_YAML + (m.group("com") or "")
            n += 1
    nuevo = "\n".join(lineas)
    if clave in nuevo:
        raise ErrorEdicion("La clave aparece en la copia de una forma que el panel no sabe tachar.")
    if n:
        _cargar(nuevo)
    return nuevo, n


def marcadores(cfg: dict, ruta=()) -> list:
    """Rutas (tuplas) cuyo valor es el marcador de clave quitada."""
    out = []
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            out += marcadores(v, ruta + (str(k),))
    elif cfg == MARCADOR:
        out.append(ruta)
    return out


def _nombre_ruta(ruta) -> str:
    if len(ruta) >= 2 and ruta[0] == "LLM" and ruta[1] in cb.BLOQUE_A_PROVEEDOR:
        return f"Cerebro ({cb.FUNCIONALES[cb.BLOQUE_A_PROVEEDOR[ruta[1]]]['nombre']})"
    if len(ruta) >= 2 and ruta[0] == "ASR" and ruta[1] in od.BLOQUE_A_PROVEEDOR:
        return f"Oído ({od.PROVEEDORES[od.BLOQUE_A_PROVEEDOR[ruta[1]]]['nombre']})"
    if ruta[:2] == ("Memory", "mem0ai"):
        return "Memoria (Mem0)"
    return " › ".join(ruta)


def rellenar_marcadores(texto_copia: str, cfg_actual: dict) -> tuple[str, list]:
    """Prepara una copia con marcadores para restaurarla: (texto, faltan[]). Cada marcador se sustituye por la clave
    ACTUAL de esa ruta si la hay; si no, por "" cuando la copia no usaba ese bloque; si la copia lo usaba, se anota en
    `faltan` (hay que volver a poner la clave en su tarjeta antes de restaurar)."""
    cfg_c = _cargar(texto_copia)
    sel = cfg_c.get("selected_module") or {}
    lineas, faltan = texto_copia.split("\n"), []
    for ruta in marcadores(cfg_c):
        try:
            actual = _get(cfg_actual, ruta)
        except (KeyError, TypeError):
            actual = None
        if cb.es_clave_real(actual):
            valor = cb._escalar(str(actual).strip())
        elif len(ruta) >= 2 and sel.get(ruta[0]) == ruta[1]:
            faltan.append(_nombre_ruta(ruta))
            continue
        else:
            valor = '""'
        i = _linea_hija(lineas, rf"^{ruta[0]}:\s*(#.*)?$", ruta[0], *ruta[1:3]) if len(ruta) == 3 else None
        if i is None or MARCADOR not in lineas[i]:
            raise ErrorEdicion("La copia tiene un marcador de clave quitada en un sitio inesperado.")
        lineas[i] = _sustituir_valor(lineas[i], valor, ".".join(ruta))
    return "\n".join(lineas), faltan
