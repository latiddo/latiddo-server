"""Oído (ASR): edicion ACOTADA del .config.yaml (funciones puras, sin red). Mismo patron que el Cerebro.

Solo se tocan, a nivel de texto (conservando comentarios y formato):
  - selected_module.ASR          -> VoskASR (Local) o el bloque del proveedor de nube (lista blanca: oidos.json)
  - ASR.<bloque>.model_name      -> modelo de la lista del catalogo (no se admite «otro»)
  - ASR.<bloque>.api_key         -> SOLO si hay clave nueva: tecleada o «la misma que el Cerebro» (la copia el
                                    aplicador desde LLM.<bloque del cerebro>; la clave nunca viaja al navegador)
  - ASR.<bloque>.language        -> SIEMPRE «es» (se añade la linea si no existe). La envia el parche [oido].
  - ASR.<bloque>.caida_vosk      -> true/false: si la nube falla, el parche [oido] transcribe esa frase con Vosk
                                    local (sin la linea: encendida). Se escribe siempre al guardar Nube.

La URL del bloque es FIJA (catalogo): si un bloque apunta a otra, se rechaza. Los bloques GroqASR y OpenaiASR
vienen en el config de serie; si faltan, el panel no los crea (se dice). GeminiASR (14/12/2026) no es de serie: si
falta, se añade la PLANTILLA fija del catalogo al guardarlo (como hace el Cerebro) y se valida que sea exactamente esa.
Cada proveedor dice que montajes necesita en el robot («montajes»; por defecto el parche [oido]): Gemini, ademas, su
proveedor [oido-gemini] (data/asr_gemini.py -> core/providers/asr/gemini.py). LA CLAVE NUNCA SALE EN MENSAJES.
"""

import copy
import json
import os
import re
from pathlib import Path

import yaml

from app import cerebro as cb
from app.cerebro import CLAVE_RE, _escalar, es_clave_real, info_clave
from app.edicion import ErrorEdicion, _bloque, _buscar_unica, _get, _linea_hija, _quitar, _sustituir_valor

CATALOGO = json.loads((Path(__file__).with_name("oidos.json")).read_text(encoding="utf-8"))
IDIOMA = CATALOGO["idioma"]
PISTA = CATALOGO["pista"]  # nombre del robot: prompt (Whisper / GPT Transcribe) o vocabulario (Gemini); lo envia el robot
LOCAL = CATALOGO["local"]
PROVEEDORES = {p["id"]: p for p in CATALOGO["proveedores"]}
BLOQUE_A_PROVEEDOR = {p["bloque"]: pid for pid, p in PROVEEDORES.items()}
MODOS = ("local", "nube")
ASR_DESTINO = "/opt/xiaozhi-esp32-server/core/providers/asr/openai.py"  # parche [oido] (data/asr_openai.py)
TEXTO_PARCHE = "Parche [oido] del robot (idioma español fijo, tiempo máximo de espera y caída a Vosk)"
TIPOS = {"openai": "/audio/transcriptions", "gemini": None}  # tipo del bloque -> como acaba su URL (gemini: URL exacta)
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_DESTINO = "/opt/xiaozhi-esp32-server/core/providers/asr/gemini.py"  # proveedor [oido-gemini] (data/asr_gemini.py)
CAIDA_RE = r"\[oido\] caida a Vosk: (.+)$"  # linea de log del parche (la cuenta el aplicador)


def caida_de(bloque) -> bool:
    """«caida_vosk» del bloque, con la MISMA regla que el parche: sin valor = encendida."""
    v = (bloque or {}).get("caida_vosk")
    if v is None:
        return True
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("false", "no", "0", "off", "")


def _comprobar_catalogo():
    assert IDIOMA == "es"
    assert re.fullmatch(r"[A-Za-z0-9_]+", LOCAL["bloque"]) and LOCAL["type"] == "vosk"
    for pid, p in PROVEEDORES.items():
        assert re.fullmatch(r"[A-Za-z0-9_]+", p["bloque"]) and p["bloque"] != LOCAL["bloque"], pid
        assert tipo_de(pid) in TIPOS, pid
        assert p["url"].startswith("https://") and (p["url"].endswith(TIPOS[tipo_de(pid)]) if TIPOS[tipo_de(pid)]
                                                    else p["url"] == URL_GEMINI), pid
        assert ASR_DESTINO in montajes_de(pid) and all(m.startswith("/opt/xiaozhi-esp32-server/core/providers/asr/")
                                                       for m in montajes_de(pid)), pid
        assert tipo_de(pid) != "gemini" or GEMINI_DESTINO in montajes_de(pid), pid
        if p.get("plantilla"):
            assert p["plantilla"][0] == f"  {p['bloque']}:", pid
            assert plantilla_de(pid, p["modelo_defecto"], "") == yaml.safe_load(
                "ASR:\n" + "\n".join(p["plantilla"]))["ASR"][p["bloque"]], pid
        assert p["modelos"] and all(cb.MODELO_RE.fullmatch(m) for m, _ in p["modelos"]), pid
        assert p["modelo_defecto"] in [m for m, _ in p["modelos"]], pid
        assert p.get("cerebro") in (None, *cb.FUNCIONALES), pid
        assert isinstance(p.get("plan_gratis", False), bool), pid
        assert isinstance(p.get("aviso", ""), str) and len(p.get("aviso", "")) <= 200, pid
    assert isinstance(PISTA, str) and 0 < len(PISTA) <= 200 and "\n" not in PISTA


def tipo_de(proveedor: str) -> str:
    return PROVEEDORES[proveedor].get("tipo", "openai")


def montajes_de(proveedor: str) -> list:
    """Lo que tiene que estar montado en el robot para usar ese proveedor (rutas dentro del contenedor)."""
    return list(PROVEEDORES[proveedor].get("montajes") or [ASR_DESTINO])


def montado(proveedor: str, montajes) -> bool:
    return all(m in montajes for m in montajes_de(proveedor))


def falta_montaje(proveedor: str) -> str:
    """Por qué no se puede guardar Nube con ese proveedor si falta algo montado (texto para la persona)."""
    if tipo_de(proveedor) == "gemini":
        return ("el robot aún no tiene montado el proveedor de Gemini (data/asr_gemini.py, junto al parche [oido] "
                "data/asr_openai.py): recrea el robot con el compose actualizado")
    return ("el robot aún no tiene montado el parche que fija el español (data/asr_openai.py): sin él "
            "la nube adivinaría el idioma")


def plantilla_de(proveedor: str, modelo, clave) -> dict:
    """El bloque que añade la plantilla del catalogo, como diccionario (para validar)."""
    return {"type": tipo_de(proveedor), "base_url": PROVEEDORES[proveedor]["url"], "model_name": modelo,
            "api_key": clave, "output_dir": "tmp/"}


_comprobar_catalogo()


# --------------------------------------------------------------------------- lectura

def _asr(cfg) -> dict:
    a = cfg.get("ASR") if isinstance(cfg, dict) else None
    return a if isinstance(a, dict) else {}


def bloque_de(cfg: dict, proveedor: str):
    b = _asr(cfg).get(PROVEEDORES[proveedor]["bloque"]) if proveedor in PROVEEDORES else None
    return b if isinstance(b, dict) else None


def url_ok(bloque, proveedor: str) -> bool:
    u = (bloque or {}).get("base_url")
    return (isinstance(u, str) and u.strip().rstrip("/") == PROVEEDORES[proveedor]["url"].rstrip("/")
            and (bloque or {}).get("type") == tipo_de(proveedor))


def vosk_ok(cfg: dict) -> bool:
    b = _asr(cfg).get(LOCAL["bloque"])
    return isinstance(b, dict) and b.get("type") == "vosk" and isinstance(b.get("model_path"), str) and bool(b["model_path"].strip())


def clave_guardada(cfg: dict, proveedor: str):
    """Clave del oido ya guardada (SOLO uso interno del servidor) o None."""
    v = (bloque_de(cfg, proveedor) or {}).get("api_key")
    return v.strip() if es_clave_real(v) else None


def clave_cerebro(cfg: dict, proveedor: str):
    """Clave del MISMO proveedor en la tarjeta Cerebro (LLM), si su bloque es el oficial. SOLO uso interno."""
    cpid = PROVEEDORES[proveedor].get("cerebro")
    if cpid not in cb.FUNCIONALES:
        return None
    b = cb.bloque_de(cfg, cpid)
    return cb.clave_guardada(cfg, cpid) if b is not None and cb.url_ok(b, cpid) else None


def nombre(est: dict) -> str:
    """«Vosk (local)» o «Groq · whisper-large-v3-turbo» (para el historial y los mensajes)."""
    if not est:
        return "—"
    if est.get("modo") == "local":
        return LOCAL["nombre"]
    if est.get("modo") == "nube":
        return (f"{PROVEEDORES[est['proveedor']]['nombre']} · {est.get('modelo') or '—'}"
                + ("" if est.get("caida_vosk", True) else " · sin caída a Vosk"))
    return est.get("modulo") or "—"


def leer_oido(cfg: dict) -> dict:
    """Estado del oido SIN claves (solo configurada/ultimos4/longitud): apto para el navegador."""
    sel = str(((cfg.get("selected_module") or {}).get("ASR")) or "")
    modo = "local" if sel == LOCAL["bloque"] else ("nube" if sel in BLOQUE_A_PROVEEDOR else "otro")
    proveedores = {}
    for pid, p in PROVEEDORES.items():
        b = bloque_de(cfg, pid)
        guardada, del_cerebro = clave_guardada(cfg, pid), clave_cerebro(cfg, pid)
        modelo = str((b or {}).get("model_name") or "")
        proveedores[pid] = {
            "existe": b is not None,
            "se_crea": b is None and bool(p.get("plantilla")),   # falta, pero el panel lo añade al guardar
            "url_ok": (b is not None and url_ok(b, pid)) or (b is None and bool(p.get("plantilla"))),
            "clave": info_clave(guardada),
            "modelo_configurado": modelo if modelo in dict(p["modelos"]) and guardada else "",
            "idioma": str((b or {}).get("language") or ""),
            "clave_cerebro": info_clave(del_cerebro),           # existe la del Cerebro (sin valor)
            "misma_que_cerebro": bool(guardada and guardada == del_cerebro),
            "caida_vosk": caida_de(b),                           # si la nube falla, Vosk local
        }
    vb = _asr(cfg).get(LOCAL["bloque"]) or {}
    actual = BLOQUE_A_PROVEEDOR.get(sel, "")
    return {"modulo": sel, "modo": modo, "proveedor": actual,
            "modelo": proveedores[actual]["modelo_configurado"] if actual else "",
            "caida_vosk": proveedores[actual]["caida_vosk"] if actual else True,
            "vosk": {"ok": vosk_ok(cfg), "modelo": os.path.basename(str(vb.get("model_path") or "")) or "—"},
            "proveedores": proveedores}


# --------------------------------------------------------------------------- normalizacion

def normalizar(modo, proveedor=None, modelo=None, clave=None, misma_clave=False):
    """(modo, proveedor, modelo, clave_tecleada|None, misma_clave) o ErrorEdicion (sin la clave)."""
    if modo not in MODOS:
        raise ErrorEdicion("Modo no válido: Local o Nube.")
    if modo == "local":
        return "local", None, None, None, False
    if not isinstance(proveedor, str) or proveedor.strip() not in PROVEEDORES:
        raise ErrorEdicion("Ese proveedor de oído no está disponible.")
    proveedor = proveedor.strip()
    if not isinstance(modelo, str) or modelo.strip() not in dict(PROVEEDORES[proveedor]["modelos"]):
        raise ErrorEdicion("Ese modelo no está en la lista del panel.")
    modelo = modelo.strip()
    if clave is not None and not isinstance(clave, str):
        raise ErrorEdicion("La clave debe ser texto.")
    clave = (clave or "").strip() or None
    if clave is not None and not CLAVE_RE.fullmatch(clave):
        raise ErrorEdicion("La clave no tiene un formato válido (8–300 caracteres: letras, números, . _ -; sin espacios).")
    if not isinstance(misma_clave, bool):
        raise ErrorEdicion("«Usar la misma clave» debe ser sí o no.")
    if clave and misma_clave:
        raise ErrorEdicion("Elige una: clave nueva o la misma que el Cerebro.")
    return "nube", proveedor, modelo, clave, misma_clave


def clave_a_usar(cfg: dict, proveedor: str, tecleada, misma_clave: bool):
    """La clave con la que se probará/guardará (SOLO uso interno) o ErrorEdicion."""
    if tecleada:
        return tecleada
    nom = PROVEEDORES[proveedor]["nombre"]
    if misma_clave:
        c = clave_cerebro(cfg, proveedor)
        if not c:
            raise ErrorEdicion(f"El Cerebro no tiene guardada una clave de {nom}: escríbela aquí.")
        return c
    c = clave_guardada(cfg, proveedor)
    if not c:
        raise ErrorEdicion(f"El oído de {nom} aún no tiene clave: escríbela o usa la del Cerebro.")
    return c


# --------------------------------------------------------------------------- texto

def aplicar_cambios(texto: str, modo: str, proveedor, modelo, clave, caida: bool = True) -> str:
    """clave = la que hay que ESCRIBIR (nueva o copiada del Cerebro) o None para mantener la guardada."""
    lineas = texto.split("\n")
    bloque = LOCAL["bloque"] if modo == "local" else PROVEEDORES[proveedor]["bloque"]
    if modo != "local":
        i_asr = _buscar_unica(lineas, r"^ASR:\s*(#.*)?$", que="ASR")
        f_asr = _bloque(lineas, i_asr, 2)
        if not any(re.match(rf"^  {re.escape(bloque)}:\s*(#.*)?$", lineas[i]) for i in range(i_asr + 1, f_asr)):
            if not PROVEEDORES[proveedor].get("plantilla"):
                raise ErrorEdicion(f"No existe el bloque ASR.{bloque} en el config; el panel no lo crea.")
            if clave is None:
                raise ErrorEdicion("Este proveedor aún no tiene clave: hay que escribirla.")
            ultimo = f_asr - 1
            while ultimo > i_asr and not lineas[ultimo].strip():
                ultimo -= 1  # la plantilla va tras la ultima linea con contenido de ASR
            lineas[ultimo + 1:ultimo + 1] = list(PROVEEDORES[proveedor]["plantilla"])
    i = _linea_hija(lineas, r"^selected_module:\s*(#.*)?$", "selected_module", "ASR")
    lineas[i] = _sustituir_valor(lineas[i], bloque, "selected_module.ASR")
    if modo == "local":
        return "\n".join(lineas)

    i = _linea_hija(lineas, r"^ASR:\s*(#.*)?$", "ASR", bloque, "model_name")
    lineas[i] = _sustituir_valor(lineas[i], _escalar(modelo), f"ASR.{bloque}.model_name")
    if clave is not None:
        i = _linea_hija(lineas, r"^ASR:\s*(#.*)?$", "ASR", bloque, "api_key")
        lineas[i] = _sustituir_valor(lineas[i], _escalar(clave), f"ASR.{bloque}.api_key")
    # language: se sustituye si existe; si no, se añade justo bajo model_name
    i_asr = _buscar_unica(lineas, r"^ASR:\s*(#.*)?$", que="ASR")
    i_b = _buscar_unica(lineas, rf"^  {re.escape(bloque)}:\s*(#.*)?$", i_asr + 1, _bloque(lineas, i_asr, 2), f"ASR.{bloque}")
    f_b = _bloque(lineas, i_b, 4)
    hay = [j for j in range(i_b + 1, f_b) if re.match(r"^    language:", lineas[j])]
    if len(hay) > 1:
        raise ErrorEdicion(f"ASR.{bloque}.language aparece más de una vez.")
    if hay:
        lineas[hay[0]] = _sustituir_valor(lineas[hay[0]], IDIOMA, f"ASR.{bloque}.language")
    else:
        j = _buscar_unica(lineas, r"^    model_name:", i_b + 1, f_b, f"ASR.{bloque}.model_name")
        lineas.insert(j + 1, f"    language: {IDIOMA}  # [oido] idioma fijo (Panel Latiddo)")
    # caida_vosk: se sustituye si existe; si no, se añade justo bajo language
    valor = "true" if caida else "false"
    f_b = _bloque(lineas, i_b, 4)
    hay = [j for j in range(i_b + 1, f_b) if re.match(r"^    caida_vosk:", lineas[j])]
    if len(hay) > 1:
        raise ErrorEdicion(f"ASR.{bloque}.caida_vosk aparece más de una vez.")
    if hay:
        lineas[hay[0]] = _sustituir_valor(lineas[hay[0]], valor, f"ASR.{bloque}.caida_vosk")
    else:
        j = _buscar_unica(lineas, r"^    language:", i_b + 1, f_b, f"ASR.{bloque}.language")
        lineas.insert(j + 1, f"    caida_vosk: {valor}  # [oido] si la nube falla, Vosk local (Panel Latiddo)")
    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def validar(texto_viejo: str, texto_nuevo: str, modo: str, proveedor, modelo, clave, caida: bool = True) -> None:
    try:
        viejo, nuevo = yaml.safe_load(texto_viejo), yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    bloque = LOCAL["bloque"] if modo == "local" else PROVEEDORES[proveedor]["bloque"]
    try:
        sel = _get(nuevo, ("selected_module", "ASR"))
        b_nuevo = _get(nuevo, ("ASR", bloque))
    except (KeyError, TypeError):
        raise ErrorEdicion("Falta selected_module.ASR o el bloque del oído en el resultado.")
    if sel != bloque:
        raise ErrorEdicion("El oído no se ha escrito exactamente como se pidió.")
    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    if modo == "local":
        if not vosk_ok(nuevo):
            raise ErrorEdicion("El bloque VoskASR no está completo (type vosk y model_path).")
    else:
        b_viejo = (viejo.get("ASR") or {}).get(bloque) if isinstance(viejo.get("ASR"), dict) else None
        if b_nuevo.get("model_name") != modelo:
            raise ErrorEdicion("El modelo no se ha escrito exactamente como se pidió.")
        if b_nuevo.get("language") != IDIOMA:
            raise ErrorEdicion("El idioma no ha quedado fijado en español.")
        if not url_ok(b_nuevo, proveedor):
            raise ErrorEdicion(f"El bloque ASR.{bloque} no apunta a la URL oficial del catálogo. No se escribe.")
        if b_nuevo.get("caida_vosk") is not caida:
            raise ErrorEdicion("«Si la nube falla, usar Vosk local» no se ha escrito exactamente como se pidió.")
        if clave is not None:
            if b_nuevo.get("api_key") != clave:
                raise ErrorEdicion("La clave no se ha escrito exactamente como se pidió.")
        elif b_viejo is None or b_nuevo.get("api_key") != b_viejo.get("api_key") or not es_clave_real(b_nuevo.get("api_key")):
            raise ErrorEdicion("Este proveedor no tiene una clave guardada: hay que escribirla.")
        if b_viejo is None:
            # bloque nuevo: debe ser EXACTAMENTE la plantilla con el modelo, la clave, el idioma y la caída pedidos
            if not PROVEEDORES[proveedor].get("plantilla") or b_nuevo != {**plantilla_de(proveedor, modelo, clave),
                                                                            "language": IDIOMA, "caida_vosk": caida}:
                raise ErrorEdicion("El bloque añadido no coincide con la plantilla del catálogo. No se escribe.")
            _quitar(b, ("ASR", bloque))
        else:
            for r in (("ASR", bloque, "model_name"), ("ASR", bloque, "api_key"), ("ASR", bloque, "language"), ("ASR", bloque, "caida_vosk")):
                _quitar(a, r)
                _quitar(b, r)
    _quitar(a, ("selected_module", "ASR"))
    _quitar(b, ("selected_module", "ASR"))
    if a != b:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, modo, proveedor=None, modelo=None, clave=None, misma_clave=False, caida=True) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion (sin la clave)."""
    modo, proveedor, modelo, tecleada, misma = normalizar(modo, proveedor, modelo, clave, misma_clave)
    if not isinstance(caida, bool):
        raise ErrorEdicion("«Si la nube falla, usar Vosk local» debe ser sí o no.")
    cfg = yaml.safe_load(texto_viejo) or {}
    escribir = None
    if modo == "local":
        if not vosk_ok(cfg):
            raise ErrorEdicion("El bloque VoskASR del config no está completo: el panel no lo usa.")
    else:
        b = bloque_de(cfg, proveedor)
        if b is None and not PROVEEDORES[proveedor].get("plantilla"):
            raise ErrorEdicion(f"No existe el bloque ASR.{PROVEEDORES[proveedor]['bloque']} en el config; el panel no lo crea.")
        if b is not None and not url_ok(b, proveedor):
            raise ErrorEdicion(f"El bloque ASR.{PROVEEDORES[proveedor]['bloque']} apunta a una URL distinta de la oficial "
                               "(¿editado a mano?). Por seguridad el panel no lo usa.")
        usar = clave_a_usar(cfg, proveedor, tecleada, misma)
        escribir = None if usar == clave_guardada(cfg, proveedor) else usar
    texto_nuevo = aplicar_cambios(texto_viejo, modo, proveedor, modelo, escribir, caida)
    validar(texto_viejo, texto_nuevo, modo, proveedor, modelo, escribir, caida)
    return texto_nuevo
