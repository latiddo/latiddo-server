"""Cerebro (LLM): edicion ACOTADA del .config.yaml (funciones puras, sin red).

Solo se tocan, a nivel de texto (conservando comentarios y formato):
  - selected_module.LLM          -> bloque del proveedor elegido (lista blanca: proveedores.json)
  - LLM.<bloque>.model_name      -> modelo (formato restringido; la validacion real la hace la web)
  - LLM.<bloque>.api_key         -> SOLO si se ha tecleado una clave nueva
  - LLM.<bloque> completo        -> SOLO si no existia: se anade la plantilla fija del catalogo

La URL del bloque es FIJA (catalogo). Si un bloque existente apunta a otra URL, se rechaza:
asi una clave guardada nunca puede acabar enviada a un servidor que no sea el del proveedor.

LA CLAVE NUNCA SALE EN MENSAJES: los ErrorEdicion no la incluyen y `tapar()` la sustituye
en cualquier texto que vaya a devolverse.
"""

import copy
import json
import re
from pathlib import Path

import yaml

from app.edicion import ErrorEdicion, _bloque, _buscar_unica, _get, _linea_hija, _quitar, _sustituir_valor

# Tokens que envía el robot en CADA llamada al cerebro. FUENTE ÚNICA: el paso 0 (Groq, Ollama), las notas del catálogo
# («{tokens_frase}» en proveedores.json) y el README, que el exportador comprueba que coincida.
# Medida real del 11/12/2026 con la config del robot: ~12.965 prompt_tokens según Claude, ya con el recorte de
# herramientas del servidor (con el tokenizador de OpenAI, o200k, salían ~9.000). Se usa la mayor: la que cobra y
# limita un proveedor de verdad. Una frase con herramienta hace DOS llamadas.
TOKENS_FRASE = 13000
TOKENS_FRASE_TXT = f"{TOKENS_FRASE:,}".replace(",", ".")  # «13.000»
CATALOGO = json.loads((Path(__file__).with_name("proveedores.json")).read_text(encoding="utf-8")
                      .replace("{tokens_frase}", TOKENS_FRASE_TXT))
PROVEEDORES = {p["id"]: p for p in CATALOGO["proveedores"]}
FUNCIONALES = {pid: p for pid, p in PROVEEDORES.items() if p.get("funcional") and p.get("bloque")}
BLOQUE_A_PROVEEDOR = {p["bloque"]: pid for pid, p in FUNCIONALES.items()}

OLLAMA_BLOQUE = "OllamaOpenAILLM"  # [8] «Un Ollama que ya tengo»: lo edita app/ollama.py (sin clave, URL de casa)

CLAVE_RE = re.compile(r"[A-Za-z0-9._\-]{8,300}")
MODELO_RE = re.compile(r"[A-Za-z0-9._:/@\-]{1,100}")
TAPADO = "«clave»"


def _comprobar_catalogo():
    for pid, p in FUNCIONALES.items():
        assert re.fullmatch(r"[A-Za-z0-9_]+", p["bloque"]), f"bloque no seguro: {pid}"
        assert p["campo_url"] in ("url", "base_url"), pid
        assert p["url"].startswith("https://"), pid
        assert MODELO_RE.fullmatch(p["modelo_defecto"]), pid
        assert all(MODELO_RE.fullmatch(m) for m, _ in p["modelos"]), pid
        assert p["lista_modelos"]["auth"] in ("anthropic", "bearer"), pid
        assert p["lista_modelos"]["url"].startswith("https://"), pid
        assert isinstance(p.get("plan_gratis", False), bool), pid
        assert isinstance(p.get("aviso", ""), str) and len(p.get("aviso", "")) <= 200, pid
        assert isinstance(p.get("prueba_herramienta", False), bool), pid
        if p.get("plantilla"):
            esperado = {"type": "openai", "model_name": "", p["campo_url"]: p["url"], "api_key": ""}
            assert p["plantilla"][0] == f"  {p['bloque']}:", pid
            assert yaml.safe_load("LLM:\n" + "\n".join(p["plantilla"]))["LLM"][p["bloque"]] == esperado, pid


_comprobar_catalogo()


# --------------------------------------------------------------------------- claves

def es_clave_real(v) -> bool:
    """False para vacias o marcadores de ejemplo (p. ej. «你的deepseek web key»)."""
    return isinstance(v, str) and bool(CLAVE_RE.fullmatch(v.strip()))


def info_clave(v) -> dict:
    """Lo UNICO que se cuenta de una clave fuera del servidor: si existe, ultimos 4 y longitud."""
    if not es_clave_real(v):
        return {"configurada": False, "ultimos4": "", "longitud": 0}
    v = v.strip()
    return {"configurada": True, "ultimos4": v[-4:] if len(v) >= 12 else "", "longitud": len(v)}


def tapar(texto, *claves) -> str:
    """Sustituye cualquier clave (y restos con pinta de token largo) en un texto que va a mostrarse."""
    s = "" if texto is None else str(texto)
    for c in claves:
        if c and isinstance(c, str) and len(c) >= 8:
            s = s.replace(c, TAPADO)
    # por si un proveedor devuelve la clave parcialmente (p. ej. «sk-abc***xyz»)
    return re.sub(r"\b(sk|AIza|key|ant|m0)[A-Za-z0-9_\-*]{12,}", TAPADO, s)  # m0-: Mem0


# --------------------------------------------------------------------------- lectura

def bloque_de(cfg: dict, proveedor: str):
    return ((cfg.get("LLM") or {}).get(FUNCIONALES[proveedor]["bloque"])) if proveedor in FUNCIONALES else None


def url_ok(bloque: dict, proveedor: str) -> bool:
    p = FUNCIONALES[proveedor]
    u = (bloque or {}).get(p["campo_url"])
    return isinstance(u, str) and u.strip().rstrip("/") == p["url"].rstrip("/") and (bloque or {}).get("type") == "openai"


def clave_guardada(cfg: dict, proveedor: str):
    """La clave ya guardada del proveedor (SOLO para uso interno del servidor) o None."""
    b = bloque_de(cfg, proveedor)
    v = (b or {}).get("api_key")
    return v.strip() if es_clave_real(v) else None


def leer_cerebro(cfg: dict) -> dict:
    """Estado del cerebro SIN claves: apto para enviarse al navegador."""
    sel = str(((cfg.get("selected_module") or {}).get("LLM")) or "")
    proveedores = {}
    for pid, p in FUNCIONALES.items():
        b = bloque_de(cfg, pid)
        clave = info_clave((b or {}).get("api_key"))
        modelo = str((b or {}).get("model_name") or "")
        proveedores[pid] = {
            "existe": b is not None,
            "url_ok": b is None or url_ok(b, pid),
            "clave": clave,
            # solo se preselecciona el modelo de un bloque que de verdad se haya configurado (con clave real)
            "modelo_configurado": modelo if clave["configurada"] else "",
        }
    # [8] Ollama: sin clave; su dirección (de casa) y su modelo se pueden mostrar
    bo = (cfg.get("LLM") or {}).get(OLLAMA_BLOQUE)
    from app import ollama  # aquí: ollama importa de este módulo
    est_o = ollama.leer(cfg)
    proveedores["ollama"] = {"existe": isinstance(bo, dict), "url_ok": bo is None or ollama._bloque_ok(bo),
                             "clave": info_clave(None), "url": est_o["url"],
                             "modelo_configurado": est_o["modelo"] if est_o["url"] else ""}
    actual = "ollama" if sel == OLLAMA_BLOQUE else BLOQUE_A_PROVEEDOR.get(sel, "")
    return {"modulo": sel, "proveedor": actual,
            "modelo": proveedores[actual]["modelo_configurado"] if actual else "",
            "proveedores": proveedores}


# --------------------------------------------------------------------------- normalizacion

def normalizar(proveedor, modelo, clave):
    if not isinstance(proveedor, str) or proveedor.strip() not in FUNCIONALES:
        raise ErrorEdicion("Ese proveedor no está disponible.")
    proveedor = proveedor.strip()
    if not isinstance(modelo, str) or not MODELO_RE.fullmatch(modelo.strip()):
        raise ErrorEdicion("El modelo no es válido (solo letras, números y . _ : / @ -; máximo 100).")
    modelo = modelo.strip()
    if clave is not None and not isinstance(clave, str):
        raise ErrorEdicion("La clave debe ser texto.")
    clave = (clave or "").strip() or None
    if clave is not None and not CLAVE_RE.fullmatch(clave):
        raise ErrorEdicion("La clave no tiene un formato válido (8–300 caracteres: letras, números, . _ -; sin espacios).")
    return proveedor, modelo, clave


# --------------------------------------------------------------------------- texto

def _escalar(v: str) -> str:
    """Escalar YAML: sin comillas si se relee identico (como estan escritos hoy), si no entre comillas JSON."""
    try:
        if yaml.safe_load(f"k: {v}") == {"k": v}:
            return v
    except yaml.YAMLError:
        pass
    return json.dumps(v)


def aplicar_cambios(texto: str, proveedor: str, modelo: str, clave) -> str:
    p = FUNCIONALES[proveedor]
    bloque = p["bloque"]
    lineas = texto.split("\n")

    i_llm = _buscar_unica(lineas, r"^LLM:\s*(#.*)?$", que="LLM")
    f_llm = _bloque(lineas, i_llm, 2)
    existe = any(re.match(rf"^  {re.escape(bloque)}:\s*(#.*)?$", lineas[i]) for i in range(i_llm + 1, f_llm))
    if not existe:
        if not p.get("plantilla"):
            raise ErrorEdicion(f"El bloque LLM.{bloque} no existe y no hay plantilla para crearlo.")
        if clave is None:
            raise ErrorEdicion("Este proveedor aún no tiene clave: hay que escribirla.")
        ultimo = f_llm - 1
        while ultimo > i_llm and not lineas[ultimo].strip():
            ultimo -= 1  # la plantilla va tras la ultima linea con contenido de LLM
        lineas[ultimo + 1:ultimo + 1] = list(p["plantilla"])

    i = _linea_hija(lineas, r"^selected_module:\s*(#.*)?$", "selected_module", "LLM")
    lineas[i] = _sustituir_valor(lineas[i], bloque, "selected_module.LLM")

    i = _linea_hija(lineas, r"^LLM:\s*(#.*)?$", "LLM", bloque, "model_name")
    lineas[i] = _sustituir_valor(lineas[i], _escalar(modelo), f"LLM.{bloque}.model_name")

    if clave is not None:
        i = _linea_hija(lineas, r"^LLM:\s*(#.*)?$", "LLM", bloque, "api_key")
        lineas[i] = _sustituir_valor(lineas[i], _escalar(clave), f"LLM.{bloque}.api_key")
    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def validar(texto_viejo: str, texto_nuevo: str, proveedor: str, modelo: str, clave) -> None:
    p = FUNCIONALES[proveedor]
    bloque = p["bloque"]
    try:
        viejo = yaml.safe_load(texto_viejo)
        nuevo = yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    try:
        sel = _get(nuevo, ("selected_module", "LLM"))
        b_nuevo = _get(nuevo, ("LLM", bloque))
    except (KeyError, TypeError):
        raise ErrorEdicion("Falta selected_module.LLM o el bloque del proveedor en el resultado.")
    b_viejo = (viejo.get("LLM") or {}).get(bloque)

    if sel != bloque:
        raise ErrorEdicion("El proveedor no se ha escrito exactamente como se pidió.")
    if b_nuevo.get("model_name") != modelo:
        raise ErrorEdicion("El modelo no se ha escrito exactamente como se pidió.")
    if not url_ok(b_nuevo, proveedor):
        raise ErrorEdicion(f"El bloque LLM.{bloque} no apunta a la URL oficial del catálogo. No se escribe.")
    if clave is not None:
        if b_nuevo.get("api_key") != clave:
            raise ErrorEdicion("La clave no se ha escrito exactamente como se pidió.")
    else:
        if b_viejo is None or b_nuevo.get("api_key") != b_viejo.get("api_key") or not es_clave_real(b_nuevo.get("api_key")):
            raise ErrorEdicion("Este proveedor no tiene una clave guardada: hay que escribirla.")

    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    if b_viejo is None:
        # bloque nuevo: debe ser EXACTAMENTE la plantilla con el modelo y la clave pedidos
        esperado = {"type": "openai", "model_name": modelo, p["campo_url"]: p["url"], "api_key": clave}
        if b_nuevo != esperado:
            raise ErrorEdicion("El bloque añadido no coincide con la plantilla del catálogo. No se escribe.")
        _quitar(b, ("LLM", bloque))
    else:
        for r in (("LLM", bloque, "model_name"), ("LLM", bloque, "api_key")):
            _quitar(a, r)
            _quitar(b, r)
    _quitar(a, ("selected_module", "LLM"))
    _quitar(b, ("selected_module", "LLM"))
    if a != b:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, proveedor, modelo, clave) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion (sin la clave)."""
    proveedor, modelo, clave = normalizar(proveedor, modelo, clave)
    b = bloque_de(yaml.safe_load(texto_viejo) or {}, proveedor)
    if b is not None and not url_ok(b, proveedor):
        raise ErrorEdicion(f"El bloque LLM.{FUNCIONALES[proveedor]['bloque']} apunta a una URL distinta "
                           "de la oficial (¿editado a mano?). Por seguridad el panel no lo usa.")
    texto_nuevo = aplicar_cambios(texto_viejo, proveedor, modelo, clave)
    validar(texto_viejo, texto_nuevo, proveedor, modelo, clave)
    return texto_nuevo
