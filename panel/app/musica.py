"""Música de concentración (plugin [focus] del robot). Edición ACOTADA del .config.yaml (funciones puras, sin red).

Solo se tocan, a nivel de texto (conservando comentarios y formato):
  - Intent.function_call.functions: entran o salen SOLO poner_musica_concentracion y parar_musica (interruptor).
    Apagada = sin esas dos funciones y con musica_apagada (el robot dice que está apagada y dónde activarla);
    el bloque plugins.musica_foco se queda. Una config antigua sin musica_apagada también cuenta como apagada.
  - plugins.musica_foco.estilo_defecto   (tranquila / espacial / con_ritmo)
  - plugins.musica_foco.max_minutos      (corte automático, 5–120)
  - plugins.musica_foco.urls y .estilos  SOLO si se piden emisoras nuevas (una URL http/https por estilo): la lista
    blanca que lee el parche [focus] pasa a ser exactamente las URL de los estilos. Si las emisoras pedidas son las
    que ya hay, esas líneas no se tocan (ni sus comentarios). La lectura real de 2 s la hace la web (paso 0).
Para ENCENDERLA, el estilo por defecto tiene que tener emisora. Valores por defecto del plugin (claves ausentes):
tranquila y 30 min.
"""

import copy
import re

import yaml

from app.edicion import ErrorEdicion, _bloque, _buscar_unica, _get, _quitar, _sustituir_valor

FUNCIONES = ("poner_musica_concentracion", "parar_musica")
APAGADA = "musica_apagada"  # función del plugin para la música apagada (frase fija)
MAX_URL = 500
# URL de emisora: http/https, servidor por nombre o IPv4 (sin usuario:contraseña), puerto opcional y ruta/consulta
# sin espacios, comillas, «#» ni «\\» (así se escribe tal cual en el YAML, sin comillas ni escapes).
_URL_OK = re.compile(r"^https?://[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?(?::\d{1,5})?"
                     r"(?:/[A-Za-z0-9\-._~!$&()*+,;=:@%/]*)?(?:\?[A-Za-z0-9\-._~!$&()*+,;=:@%/?]*)?$")
BLOQUE = "musica_foco"
MIN_MINUTOS, MAX_MINUTOS = 5, 120
DEFECTOS = {"encendida": True, "estilo": "tranquila", "max_minutos": 30}
RUTAS = (("plugins", BLOQUE, "estilo_defecto"), ("plugins", BLOQUE, "max_minutos"))
RUTAS_URL = (("plugins", BLOQUE, "urls"), ("plugins", BLOQUE, "estilos"))
ESTILOS = {
    "tranquila": {"nombre": "Tranquila", "descripcion": "ambiental suave, sin batería"},
    "espacial": {"nombre": "Espacial", "descripcion": "ambiental electrónica profunda"},
    "con_ritmo": {"nombre": "Con ritmo", "descripcion": "ambiental con ritmo suave"},
}
# Nombre que se muestra de cada emisora: el servidor de su URL (la URL manda y sale del config)


def nombre_emisora(url: str) -> str:
    m = re.match(r"^https?://([A-Za-z0-9.\-]+)(?::\d+)?(?:[/?]|$)", str(url or ""))
    return m.group(1) if m else "otra emisora"


# --------------------------------------------------------------------------- lectura

def _intent_functions(cfg):
    """La lista Intent.function_call.functions si el Intent activo es function_call; si no, None."""
    if not isinstance(cfg, dict) or (cfg.get("selected_module") or {}).get("Intent") != "function_call":
        return None
    f = ((cfg.get("Intent") or {}).get("function_call") or {}).get("functions")
    return f if isinstance(f, list) else None


def _bloque_cfg(cfg):
    b = ((cfg.get("plugins") or {}).get(BLOQUE)) if isinstance(cfg, dict) else None
    return b if isinstance(b, dict) else None


def emisoras_por_estilo(cfg) -> dict:
    """{estilo: url} SOLO de los estilos conocidos cuya URL está en la lista blanca (urls)."""
    b = _bloque_cfg(cfg) or {}
    urls = [str(u).strip() for u in (b.get("urls") or []) if str(u).strip()]
    est = b.get("estilos") if isinstance(b.get("estilos"), dict) else {}
    return {e: str(est[e]).strip() for e in ESTILOS if str(est.get(e) or "").strip() in urls}


def urls_cfg(cfg) -> list:
    b = _bloque_cfg(cfg) or {}
    return [str(u).strip() for u in (b.get("urls") or []) if str(u).strip()] if isinstance(b.get("urls"), (list, type(None))) else []


def bloque_ok(cfg) -> bool:
    """Hay bloque plugins.musica_foco (urls, si está, es una lista), el Intent activo es function_call y su lista
    es editable. Sin emisoras también vale: se escriben desde la tarjeta (instalación nueva = urls: [])."""
    b = _bloque_cfg(cfg)
    return bool(b is not None and isinstance(b.get("urls", []), (list, type(None)))
                and isinstance(b.get("estilos", {}), (dict, type(None))) and _intent_functions(cfg) is not None)


def _minutos(v):
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else f


def leer_musica(cfg: dict) -> dict:
    """Estado para la web (aquí no hay secretos)."""
    b = _bloque_cfg(cfg) or {}
    fx = _intent_functions(cfg) or []
    n = sum(1 for f in FUNCIONES if f in fx)
    estilo = b.get("estilo_defecto")
    estilo = estilo if estilo in ESTILOS else DEFECTOS["estilo"]
    mins = _minutos(b.get("max_minutos"))
    if mins is None or mins <= 0:  # igual que el plugin: ausente o inválido => 30
        mins = DEFECTOS["max_minutos"]
    emis = emisoras_por_estilo(cfg)
    return {
        "ok": bloque_ok(cfg),
        "instalada": bool(_bloque_cfg(cfg)),
        "encendida": n == len(FUNCIONES),
        "parcial": 0 < n < len(FUNCIONES),
        "estilo": estilo,
        "max_minutos": mins,
        "emisoras": {e: {"url": u, "nombre": nombre_emisora(u)} for e, u in emis.items()},
    }


def normalizar_emisoras(emisoras) -> dict:
    """{estilo: url | ""} con los 3 estilos. "" = estilo sin emisora. Lanza ErrorEdicion si algo no vale."""
    if not isinstance(emisoras, dict) or set(emisoras) != set(ESTILOS):
        raise ErrorEdicion("Las emisoras tienen que venir con los 3 estilos (tranquila, espacial y con ritmo).")
    out = {}
    for e in ESTILOS:
        u = emisoras[e]
        if not isinstance(u, str):
            raise ErrorEdicion(f"La URL de «{ESTILOS[e]['nombre']}» tiene que ser texto.")
        u = u.strip()
        if u and (len(u) > MAX_URL or not _URL_OK.match(u)):
            raise ErrorEdicion(f"La URL de «{ESTILOS[e]['nombre']}» no vale: tiene que ser http:// o https://, sin "
                               f"usuario ni contraseña, sin espacios ni comillas y de {MAX_URL} caracteres como mucho.")
        out[e] = u
    return out


def lista_blanca(emisoras: dict) -> list:
    """Las URL de los estilos, sin repetir y en el orden de ESTILOS."""
    return list(dict.fromkeys(u for u in (emisoras[e] for e in ESTILOS) if u))


def emisoras_iguales(cfg, emisoras: dict) -> bool:
    """¿Las emisoras pedidas son exactamente las que ya hay (mismo estilo -> misma URL de la lista blanca)?"""
    actuales = emisoras_por_estilo(cfg)
    return {e: u for e, u in emisoras.items() if u} == actuales


# --------------------------------------------------------------------------- normalizacion

def normalizar(encendida, estilo, max_minutos):
    if not isinstance(encendida, bool):
        raise ErrorEdicion("El interruptor de la música tiene que ser encendido o apagado.")
    if not isinstance(estilo, str) or estilo.strip() not in ESTILOS:
        raise ErrorEdicion("Ese estilo no existe (tranquila, espacial o con ritmo).")
    if isinstance(max_minutos, bool) or not isinstance(max_minutos, (int, float, str)):
        raise ErrorEdicion(f"El corte automático tiene que ser un número entero de {MIN_MINUTOS} a {MAX_MINUTOS} minutos.")
    try:
        m = float(str(max_minutos).strip())
    except ValueError:
        m = None
    if m is None or m != int(m) or not MIN_MINUTOS <= m <= MAX_MINUTOS:
        raise ErrorEdicion(f"El corte automático tiene que ser un número entero de {MIN_MINUTOS} a {MAX_MINUTOS} minutos.")
    return encendida, estilo.strip(), int(m)


# --------------------------------------------------------------------------- texto

def _localizar_bloque(lineas):
    """(i, fin) de «  musica_foco:» dentro de «plugins:»."""
    i_p = _buscar_unica(lineas, r"^plugins:\s*(#.*)?$", que="plugins")
    f_p = _bloque(lineas, i_p, 2)
    i_b = _buscar_unica(lineas, rf"^  {BLOQUE}:\s*(#.*)?$", i_p + 1, f_p, f"plugins.{BLOQUE}")
    return i_b, _bloque(lineas, i_b, 4)


def _poner_clave(lineas, clave, valor):
    i_b, f_b = _localizar_bloque(lineas)
    hits = [i for i in range(i_b + 1, f_b) if re.match(rf"^    {clave}:", lineas[i])]
    if len(hits) > 1:
        raise ErrorEdicion(f"plugins.{BLOQUE}.{clave} aparece varias veces.")
    if hits:
        lineas[hits[0]] = _sustituir_valor(lineas[hits[0]], valor, f"plugins.{BLOQUE}.{clave}")
        return
    ultima = max([i for i in range(i_b + 1, f_b) if lineas[i].strip()] or [i_b])
    lineas.insert(ultima + 1, f"    {clave}: {valor}")


def _reemplazar_clave(lineas, clave, nuevas):
    """Sustituye «    clave: …» y su contenido (líneas más sangradas o «    - x») por `nuevas`; si no está, la añade
    al final del bloque. Conserva el comentario de la línea de la clave."""
    i_b, f_b = _localizar_bloque(lineas)
    hits = [i for i in range(i_b + 1, f_b) if re.match(rf"^    {clave}:", lineas[i])]
    if len(hits) > 1:
        raise ErrorEdicion(f"plugins.{BLOQUE}.{clave} aparece varias veces.")
    if not hits:
        ultima = max([i for i in range(i_b + 1, f_b) if lineas[i].strip()] or [i_b])
        lineas[ultima + 1:ultima + 1] = nuevas
        return
    i = hits[0]
    m = re.match(rf"^    {clave}:(.*?)(\s+#.*)?$", lineas[i])
    if m and m.group(2) and not m.group(1).strip():
        nuevas = [nuevas[0] + m.group(2)] + nuevas[1:]
    fin = i + 1
    while fin < f_b and (re.match(r"^     ", lineas[fin]) or re.match(r"^    - ", lineas[fin])):
        fin += 1
    lineas[i:fin] = nuevas


def _lineas_emisoras(emisoras):
    urls = lista_blanca(emisoras)
    if not urls:
        return ["    urls: []"], ["    estilos: {}"]
    lu = ["    urls:"]
    for u in urls:
        de = ", ".join(e for e in ESTILOS if emisoras[e] == u)
        lu.append(f"      - {u}   # {de}")
    le = ["    estilos:"] + [f"      {e}: {emisoras[e]}" for e in ESTILOS if emisoras[e]]
    return lu, le


def _localizar_functions(lineas):
    """(i_functions, [indices de elementos activos «      - x»], fin) de Intent.function_call.functions."""
    i_i = _buscar_unica(lineas, r"^Intent:\s*(#.*)?$", que="Intent")
    f_i = _bloque(lineas, i_i, 2)
    i_fc = _buscar_unica(lineas, r"^  function_call:\s*(#.*)?$", i_i + 1, f_i, "Intent.function_call")
    f_fc = _bloque(lineas, i_fc, 4)
    i_f = _buscar_unica(lineas, r"^    functions:", i_fc + 1, f_fc, "Intent.function_call.functions")
    if not re.match(r"^    functions:\s*(#.*)?$", lineas[i_f]):
        raise ErrorEdicion("Intent.function_call.functions no es una lista en bloque: el panel no la cambia.")
    f_f = _bloque(lineas, i_f, 6)
    items = [i for i in range(i_f + 1, f_f) if re.match(r"^      - ", lineas[i])]
    raros = [i for i in range(i_f + 1, f_f) if lineas[i].strip() and not lineas[i].lstrip().startswith("#")
             and i not in items]
    if raros:
        raise ErrorEdicion("Formato inesperado en Intent.function_call.functions: el panel no la cambia.")
    return i_f, items, f_f


def aplicar_cambios(texto: str, encendida: bool, estilo: str, max_minutos: int, emisoras: dict | None = None) -> str:
    lineas = texto.split("\n")
    if emisoras is not None:
        lu, le = _lineas_emisoras(emisoras)
        _reemplazar_clave(lineas, "urls", lu)
        _reemplazar_clave(lineas, "estilos", le)
    _poner_clave(lineas, "estilo_defecto", estilo)
    _poner_clave(lineas, "max_minutos", str(int(max_minutos)))
    i_f, items, _ = _localizar_functions(lineas)
    nombre = lambda i: re.match(r"^      - ([^#\s]+)", lineas[i]).group(1) if re.match(r"^      - ([^#\s]+)", lineas[i]) else None
    sobran = FUNCIONES if not encendida else (APAGADA,)
    faltan = (APAGADA,) if not encendida else FUNCIONES
    presentes = {nombre(i) for i in items}
    nuevas = [f"      - {f}" for f in faltan if f not in presentes]
    pos = (items[-1] if items else i_f) + 1
    lineas[pos:pos] = nuevas
    for i in reversed([i for i in items if nombre(i) in sobran]):
        del lineas[i]
    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def _sin_musica(cfg, con_urls=False):
    c = copy.deepcopy(cfg)
    for r in RUTAS + (RUTAS_URL if con_urls else ()):
        _quitar(c, r)
    fc = ((c.get("Intent") or {}).get("function_call") or {})
    if isinstance(fc.get("functions"), list):
        fc["functions"] = [f for f in fc["functions"] if f not in FUNCIONES + (APAGADA,)]
    return c


def validar(texto_viejo: str, texto_nuevo: str, encendida: bool, estilo: str, max_minutos: int,
            emisoras: dict | None = None) -> None:
    try:
        viejo = yaml.safe_load(texto_viejo)
        nuevo = yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    if not bloque_ok(nuevo):
        raise ErrorEdicion(f"Falta plugins.{BLOQUE} o el Intent activo no es function_call. No se escribe.")
    if emisoras is not None:
        if urls_cfg(nuevo) != lista_blanca(emisoras) or not emisoras_iguales(nuevo, emisoras):
            raise ErrorEdicion("Las emisoras no se han escrito exactamente como se pidió.")
    if encendida and estilo not in emisoras_por_estilo(nuevo):
        raise ErrorEdicion("La música quedaría encendida con un estilo por defecto sin emisora. No se escribe.")
    fx = _intent_functions(nuevo)
    if any(fx.count(f) != (1 if encendida else 0) for f in FUNCIONES) or fx.count(APAGADA) != (0 if encendida else 1):
        raise ErrorEdicion("Las funciones de la música no han quedado como se pidió.")
    if _get(nuevo, RUTAS[0]) != estilo:
        raise ErrorEdicion("El estilo por defecto no se ha escrito exactamente como se pidió.")
    m = _get(nuevo, RUTAS[1])
    if isinstance(m, bool) or not isinstance(m, int) or m != max_minutos:
        raise ErrorEdicion("El corte automático no se ha escrito exactamente como se pidió.")
    if _sin_musica(viejo, emisoras is not None) != _sin_musica(nuevo, emisoras is not None):
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, encendida, estilo, max_minutos, emisoras=None) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion.
    emisoras: None = no tocar las URL; {estilo: url | ""} = escribir esas (si no son ya las que hay)."""
    encendida, estilo, max_minutos = normalizar(encendida, estilo, max_minutos)
    if emisoras is not None:
        emisoras = normalizar_emisoras(emisoras)
    cfg = yaml.safe_load(texto_viejo) or {}
    if not bloque_ok(cfg):
        raise ErrorEdicion(f"No hay bloque plugins.{BLOQUE} o el robot no usa function_call: el panel no instala "
                           "la música.")
    if emisoras is not None and emisoras_iguales(cfg, emisoras) and urls_cfg(cfg) == lista_blanca(emisoras):
        emisoras = None  # son las mismas: no se toca ni una línea de las URL
    resultantes = ({e: u for e, u in emisoras.items() if u} if emisoras is not None else emisoras_por_estilo(cfg))
    if encendida and estilo not in resultantes:
        raise ErrorEdicion(f"El estilo «{ESTILOS[estilo]['nombre']}» no tiene emisora: escribe su URL para "
                           "poder encender la música con ese estilo.")
    texto_nuevo = aplicar_cambios(texto_viejo, encendida, estilo, max_minutos, emisoras)
    validar(texto_viejo, texto_nuevo, encendida, estilo, max_minutos, emisoras)
    return texto_nuevo
