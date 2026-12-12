"""[8] Cerebro con «un Ollama que ya tengo» (este equipo u otro de casa): edición ACOTADA del .config.yaml (sin red).

El robot habla con Ollama por su API compatible con OpenAI (proveedor openai del robot, con sus parches [limite]):
    LLM.OllamaOpenAILLM: {type: openai, model_name: <modelo>, base_url: http://IP:11434/v1, api_key: ollama}
Ollama no pide clave: «ollama» es un relleno (no es una clave real; el panel no lo trata como secreto).

Solo se tocan, a nivel de texto: selected_module.LLM, y model_name + base_url del bloque; si el bloque no existe, se
añade la plantilla fija. La dirección solo puede ser de la red de casa (IPv4 privada o un nombre de equipo): nunca
localhost (dentro de Docker sería el propio contenedor) ni una dirección de internet.
"""

import copy
import ipaddress
import re
from urllib.parse import urlparse

import yaml

from app.cerebro import MODELO_RE, OLLAMA_BLOQUE as BLOQUE, _escalar
from app.edicion import ErrorEdicion, _bloque, _buscar_unica, _get, _linea_hija, _quitar, _sustituir_valor

ID = "ollama"
NOMBRE = "Ollama (tu equipo)"
PUERTO = 11434
RELLENO_CLAVE = "ollama"
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*$")
_DOMINIOS_CASA = (".local", ".lan", ".home", ".internal", ".home.arpa")
LOCALHOST = ("Dentro de Docker, «localhost» es el propio contenedor del panel, no tu equipo. Usa la IP de tu equipo en la red "
             "de casa (p. ej. http://192.168.0.50:11434) y arranca Ollama con OLLAMA_HOST=0.0.0.0.")
EJEMPLO = "p. ej. http://192.168.0.50:11434"
# Para que Ollama (Linux, servicio systemd) escuche en la red de casa y use el contexto que necesita el robot. Van en un
# archivo PROPIO (latiddo.conf) de ollama.service.d: systemd lee todos los .conf de esa carpeta, así que hace lo mismo
# que override.conf sin pisar lo que ya tengas en él (p. ej. OLLAMA_MODELS). Primero «sudo -v» a solas.
CONTEXTO = 16384
ARCHIVO_RED = "/etc/systemd/system/ollama.service.d/latiddo.conf"
COMANDOS_RED = (
    "sudo mkdir -p /etc/systemd/system/ollama.service.d",
    "printf '[Service]\\nEnvironment=\"OLLAMA_HOST=0.0.0.0\"\\nEnvironment=\"OLLAMA_CONTEXT_LENGTH=" + str(CONTEXTO) + "\"\\n' "
    "| sudo tee " + ARCHIVO_RED,
    "sudo systemctl daemon-reload",
    "sudo systemctl restart ollama",
)
# Deshacerlo (mejora 21): Ollama vuelve a escuchar solo en su equipo y con su contexto de serie. Una sola línea.
COMANDO_DESHACER = f"sudo rm -f {ARCHIVO_RED} && sudo systemctl daemon-reload && sudo systemctl restart ollama"


def normalizar_url(u) -> str:
    """'http://host:puerto' (sin barra ni /v1) o ErrorEdicion con un motivo apto para mostrar."""
    if not isinstance(u, str) or not u.strip():
        raise ErrorEdicion(f"Escribe la dirección de tu Ollama ({EJEMPLO}).")
    u = u.strip()
    if len(u) > 200 or any(c.isspace() for c in u):
        raise ErrorEdicion(f"La dirección de Ollama no es válida ({EJEMPLO}).")
    if "://" not in u:
        u = "http://" + u
    try:
        p = urlparse(u)
        puerto = p.port or PUERTO
    except ValueError:
        raise ErrorEdicion(f"El puerto de la dirección de Ollama no es válido ({EJEMPLO}).")
    if p.scheme not in ("http", "https") or p.username or p.password or p.query or p.fragment or p.params:
        raise ErrorEdicion(f"La dirección de Ollama no es válida: solo http://equipo:puerto ({EJEMPLO}).")
    if p.path.rstrip("/") not in ("", "/v1"):
        raise ErrorEdicion(f"La dirección de Ollama no lleva ruta: solo http://equipo:puerto ({EJEMPLO}).")
    host = (p.hostname or "").lower()
    if not host:
        raise ErrorEdicion(f"Falta el equipo en la dirección de Ollama ({EJEMPLO}).")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version != 4:
            raise ErrorEdicion(f"Usa la dirección IPv4 del equipo con Ollama ({EJEMPLO}).")
        if ip.is_loopback or ip.is_unspecified:
            raise ErrorEdicion(LOCALHOST)
        if not ip.is_private or ip.is_link_local:
            raise ErrorEdicion("Solo un Ollama de tu red de casa (192.168.x.x, 10.x.x.x o 172.16–31.x.x).")
    else:
        if host == "localhost" or host.endswith(".localhost"):
            raise ErrorEdicion(LOCALHOST)
        if not _HOST_RE.match(host) or len(host) > 100:
            raise ErrorEdicion(f"El nombre del equipo con Ollama no es válido ({EJEMPLO}).")
        if "." in host and not host.endswith(_DOMINIOS_CASA):
            raise ErrorEdicion("Solo un Ollama de tu red de casa: usa su IP (p. ej. 192.168.0.50) o el nombre del equipo.")
    if not 1 <= puerto <= 65535:
        raise ErrorEdicion(f"El puerto de la dirección de Ollama no es válido ({EJEMPLO}).")
    return f"{p.scheme}://{host}:{puerto}"


def normalizar(url, modelo):
    base = normalizar_url(url)
    if not isinstance(modelo, str) or not MODELO_RE.fullmatch(modelo.strip()):
        raise ErrorEdicion("Elige un modelo de tu Ollama (pulsa «Ver modelos»).")
    return base, modelo.strip()


def plantilla(base: str, modelo: str) -> list:
    return ["  # [ollama] Un Ollama que ya tienes (este equipo u otro de casa), por su API compatible con OpenAI.",
            "  # Lo escribe el panel (tarjeta Cerebro). Ollama no pide clave: «ollama» es solo un relleno.",
            f"  {BLOQUE}:",
            "    type: openai",
            f"    model_name: {_escalar(modelo)}",
            f"    base_url: {base}/v1",
            f"    api_key: {RELLENO_CLAVE}"]


def leer(cfg: dict) -> dict:
    """{existe, url (sin /v1, "" si no hay o no es válida), modelo, en_uso}. Sin secretos (Ollama no tiene)."""
    b = ((cfg.get("LLM") or {}).get(BLOQUE))
    url = ""
    if isinstance(b, dict):
        try:
            url = normalizar_url(str(b.get("base_url") or ""))
        except ErrorEdicion:
            url = ""
    return {"existe": isinstance(b, dict), "url": url, "modelo": str((b or {}).get("model_name") or "") if isinstance(b, dict) else "",
            "en_uso": str(((cfg.get("selected_module") or {}).get("LLM")) or "") == BLOQUE}


def _bloque_ok(b) -> bool:
    return isinstance(b, dict) and b.get("type") == "openai" and str(b.get("api_key")) == RELLENO_CLAVE


def aplicar_cambios(texto: str, base: str, modelo: str) -> str:
    lineas = texto.split("\n")
    i_llm = _buscar_unica(lineas, r"^LLM:\s*(#.*)?$", que="LLM")
    f_llm = _bloque(lineas, i_llm, 2)
    existe = any(re.match(rf"^  {BLOQUE}:\s*(#.*)?$", lineas[i]) for i in range(i_llm + 1, f_llm))
    if not existe:
        ultimo = f_llm - 1
        while ultimo > i_llm and not lineas[ultimo].strip():
            ultimo -= 1
        lineas[ultimo + 1:ultimo + 1] = plantilla(base, modelo)
    i = _linea_hija(lineas, r"^selected_module:\s*(#.*)?$", "selected_module", "LLM")
    lineas[i] = _sustituir_valor(lineas[i], BLOQUE, "selected_module.LLM")
    if existe:
        i = _linea_hija(lineas, r"^LLM:\s*(#.*)?$", "LLM", BLOQUE, "model_name")
        lineas[i] = _sustituir_valor(lineas[i], _escalar(modelo), f"LLM.{BLOQUE}.model_name")
        i = _linea_hija(lineas, r"^LLM:\s*(#.*)?$", "LLM", BLOQUE, "base_url")
        lineas[i] = _sustituir_valor(lineas[i], f"{base}/v1", f"LLM.{BLOQUE}.base_url")
    return "\n".join(lineas)


def validar(texto_viejo: str, texto_nuevo: str, base: str, modelo: str) -> None:
    try:
        viejo, nuevo = yaml.safe_load(texto_viejo), yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(viejo, dict) or not isinstance(nuevo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    try:
        sel, b = _get(nuevo, ("selected_module", "LLM")), _get(nuevo, ("LLM", BLOQUE))
    except (KeyError, TypeError):
        raise ErrorEdicion("Falta selected_module.LLM o el bloque de Ollama en el resultado.")
    if sel != BLOQUE or not _bloque_ok(b) or b.get("model_name") != modelo or b.get("base_url") != f"{base}/v1":
        raise ErrorEdicion("El bloque de Ollama no se ha escrito exactamente como se pidió. No se escribe.")
    b_viejo = (viejo.get("LLM") or {}).get(BLOQUE)
    a, n = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    if b_viejo is None:
        if set(b) != {"type", "model_name", "base_url", "api_key"}:
            raise ErrorEdicion("El bloque añadido no coincide con la plantilla. No se escribe.")
        _quitar(n, ("LLM", BLOQUE))
    else:
        for r in (("LLM", BLOQUE, "model_name"), ("LLM", BLOQUE, "base_url")):
            _quitar(a, r)
            _quitar(n, r)
    _quitar(a, ("selected_module", "LLM"))
    _quitar(n, ("selected_module", "LLM"))
    if a != n:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, url, modelo) -> str:
    base, modelo = normalizar(url, modelo)
    b = ((yaml.safe_load(texto_viejo) or {}).get("LLM") or {}).get(BLOQUE)
    if b is not None and not _bloque_ok(b):
        raise ErrorEdicion(f"El bloque LLM.{BLOQUE} se ha editado a mano (tipo o clave distintos). Por seguridad el panel no lo usa.")
    nuevo = aplicar_cambios(texto_viejo, base, modelo)
    validar(texto_viejo, nuevo, base, modelo)
    return nuevo
