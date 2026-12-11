"""Escucha (VAD): perfiles de SileroVAD. Edicion ACOTADA del .config.yaml (funciones puras, sin red).

Solo se tocan, a nivel de texto (conservando comentarios y formato), tres lineas de VAD.SileroVAD:
  - threshold                 (probabilidad >= -> la trama de 32 ms cuenta como voz)
  - threshold_low             (probabilidad <= -> silencio; entre los dos, histeresis: sigue como estaba)
  - min_silence_duration_ms   (pausa que da la frase por terminada y la manda al reconocedor)
El navegador solo envia el NOMBRE de un perfil de la lista blanca, nunca numeros.

Medido el 10/12/2026 con el modelo ONNX del robot (0.9.8) y una simulacion de is_vad + receive_audio:
la voz pasa en los 3 perfiles; ningun perfil evita la tele o voces de fondo (Silero detecta cualquier
habla aunque suene baja). Filtro por volumen: fase 2 (no construido).
"""

import copy

import yaml

from app.edicion import ErrorEdicion, _get, _linea_hija, _quitar, _sustituir_valor

MODULO = "SileroVAD"
TIPO = "silero"
CLAVES = ("threshold", "threshold_low", "min_silence_duration_ms")
RUTAS = tuple(("VAD", MODULO, k) for k in CLAVES)

PERFILES = {
    "normal": {
        "nombre": "Normal",
        "threshold": 0.5, "threshold_low": 0.3, "min_silence_duration_ms": 200,
        "descripcion": ("El más rápido: da la frase por terminada unos 0,3 s después de que dejas de hablar. "
                        "Corta las pausas de unos 0,3 s a mitad de frase y puede tomar el zumbido de algún "
                        "electrodoméstico por voz."),
        "espera": "cierra la frase a ~0,35 s",
    },
    "ruido": {
        "nombre": "Casa con ruido",
        "threshold": 0.6, "threshold_low": 0.4, "min_silence_duration_ms": 400,
        "descripcion": ("Exige más seguridad para tomar un sonido por voz: en la prueba filtró la mitad de los "
                        "falsos disparos de un electrodoméstico. Responde unos 0,2 s más tarde."),
        "espera": "cierra la frase a ~0,5 s (+0,2 s)",
    },
    "muy_ruidoso": {
        "nombre": "Muy ruidoso",
        "threshold": 0.8, "threshold_low": 0.6, "min_silence_duration_ms": 600,
        "descripcion": ("Filtra los zumbidos de electrodomésticos y aguanta pausas de hasta ~0,5 s a mitad de "
                        "frase (útil si hablas pausado). Responde unos 0,35 s más tarde y, si alguien habla muy "
                        "bajo o lejos, puede no oírle."),
        "espera": "cierra la frase a ~0,7 s (+0,35 s)",
    },
}
AVISO_TELE = ("Ningún perfil arregla la tele, la radio o las voces de fondo: el detector reconoce cualquier voz "
              "aunque suene baja, así que la escucha sigue abierta mientras hablen. Soluciones: pulsar para "
              "hablar o bajar la tele.")


def valores_de(perfil: str) -> dict:
    p = PERFILES[perfil]
    return {k: p[k] for k in CLAVES}


def texto_valores(v: dict) -> str:
    return f"{v['threshold']:g} / {v['threshold_low']:g} / {int(v['min_silence_duration_ms'])} ms"


# --------------------------------------------------------------------------- lectura

def bloque_ok(cfg: dict) -> bool:
    """El robot usa SileroVAD y el bloque existe, es de tipo silero y tiene las 3 claves."""
    if not isinstance(cfg, dict):
        return False
    sel = (cfg.get("selected_module") or {}).get("VAD")
    b = (cfg.get("VAD") or {}).get(MODULO)
    return sel == MODULO and isinstance(b, dict) and b.get("type") == TIPO and all(k in b for k in CLAVES)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def leer_vad(cfg: dict) -> dict:
    """Estado del VAD (sin secretos: aqui no los hay) para la web."""
    sel = str(((cfg.get("selected_module") or {}).get("VAD")) or "") if isinstance(cfg, dict) else ""
    b = ((cfg.get("VAD") or {}).get(MODULO) or {}) if isinstance(cfg, dict) else {}
    valores = {k: _num(b.get(k)) for k in CLAVES}
    perfil = ""
    if all(v is not None for v in valores.values()):
        for pid in PERFILES:
            if all(abs(valores[k] - PERFILES[pid][k]) < 1e-9 for k in CLAVES):
                perfil = pid
    return {"modulo": sel, "ok": bloque_ok(cfg), "valores": valores, "perfil": perfil,
            "texto": texto_valores(valores) if perfil or all(v is not None for v in valores.values()) else "—"}


# --------------------------------------------------------------------------- normalizacion

def normalizar(perfil) -> str:
    if not isinstance(perfil, str) or perfil.strip() not in PERFILES:
        raise ErrorEdicion("Ese perfil de escucha no existe (Normal, Casa con ruido o Muy ruidoso).")
    return perfil.strip()


# --------------------------------------------------------------------------- texto

def _formato(clave: str, valor) -> str:
    return str(int(valor)) if clave == "min_silence_duration_ms" else f"{valor:g}"


def aplicar_cambios(texto: str, perfil: str) -> str:
    lineas = texto.split("\n")
    for k in CLAVES:
        i = _linea_hija(lineas, r"^VAD:\s*(#.*)?$", "VAD", MODULO, k)
        lineas[i] = _sustituir_valor(lineas[i], _formato(k, PERFILES[perfil][k]), f"VAD.{MODULO}.{k}")
    return "\n".join(lineas)


# --------------------------------------------------------------------------- validacion

def validar(texto_viejo: str, texto_nuevo: str, perfil: str) -> None:
    try:
        viejo = yaml.safe_load(texto_viejo)
        nuevo = yaml.safe_load(texto_nuevo)
    except yaml.YAMLError as exc:
        raise ErrorEdicion(f"El YAML resultante no es válido: {type(exc).__name__}.")
    if not isinstance(nuevo, dict) or not isinstance(viejo, dict):
        raise ErrorEdicion("El YAML resultante no es un diccionario.")
    if not bloque_ok(nuevo):
        raise ErrorEdicion("El bloque VAD.SileroVAD no existe, no es de tipo silero o no es el VAD activo. No se escribe.")
    for k, r in zip(CLAVES, RUTAS):
        v = _get(nuevo, r)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or abs(float(v) - PERFILES[perfil][k]) > 1e-9:
            raise ErrorEdicion(f"VAD.{MODULO}.{k} no se ha escrito exactamente como se pidió.")
    a, b = copy.deepcopy(viejo), copy.deepcopy(nuevo)
    for r in RUTAS:
        _quitar(a, r)
        _quitar(b, r)
    if a != b:
        raise ErrorEdicion("La edición cambiaría otras claves además de las permitidas. No se escribe.")


def preparar(texto_viejo: str, perfil) -> str:
    """Normaliza, edita y valida. Devuelve el texto nuevo o lanza ErrorEdicion."""
    perfil = normalizar(perfil)
    if not bloque_ok(yaml.safe_load(texto_viejo) or {}):
        raise ErrorEdicion("El robot no usa SileroVAD o su bloque no tiene threshold, threshold_low y min_silence_duration_ms.")
    texto_nuevo = aplicar_cambios(texto_viejo, perfil)
    validar(texto_viejo, texto_nuevo, perfil)
    return texto_nuevo
