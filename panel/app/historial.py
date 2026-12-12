"""Historial de cambios (11/12/2026): funciones puras, sin red ni Docker. Las usa el aplicador.

- Cada guardado del panel deja .config.yaml.bak_panel_<sello> (la configuración de ANTES del guardado)
  y, desde hoy, un metadato .config.yaml.bak_panel_<sello>.json (600) con la fecha, la tarjeta, el
  resultado y un resumen en español de lo que cambió ese guardado. El metadato NUNCA lleva claves: como
  mucho «clave nueva de X» (y todo texto pasa además por cerebro.tapar() con las claves de ambos lados).
- Copias antiguas sin metadato: el resumen se DEDUCE comparando la copia con la siguiente (la más
  reciente, con el config actual) y se marca como deducido.
- Restaurar una copia = «volver a la versión de antes de ese guardado». Antes de escribir se avisa si
  la copia trae claves de API distintas de las actuales (solo DÓNDE, nunca el valor).
- Eventos (12/12/2026): cambios que no tocan .config.yaml, como «Contraseña del panel cambiada». Son
  .panel_evento_<sello>.json (600) sin copia: salen en la lista con su fecha, sin botón para volver (no hay
  nada que restaurar) y NUNCA llevan la contraseña ni su huella. Se conservan los CONSERVAR_EVENTOS últimos.
"""

import datetime
import json
import os
import re
from pathlib import Path

import yaml

from app import cerebro, memoria, musica, oido, vad
from app.edicion import MOTORES, leer_campos

BAK_PANEL_RE = re.compile(r"^\.config\.yaml\.bak_panel_(\d{8}-\d{6})$")
META_RE = re.compile(r"^\.config\.yaml\.bak_panel_\d{8}-\d{6}\.json$")
SECRETO_RE = re.compile(r"(^|_)(api_?key|secret|token|password|passwd|access_key|signature_key|secret_key)$", re.I)
MAX_RESUMEN = 8
MAX_META = 20_000
RESULTADOS = {"en_curso": "guardando…", "aplicado": "aplicado", "vuelta_atras": "no se aplicó (vuelta atrás automática)",
              "error": "no se completó"}
DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
EVENTO_RE = re.compile(r"^\.panel_evento_(\d{8}-\d{6})(?:-(\d{1,3}))?\.json$")
EVENTOS = {"clave_panel": "Contraseña del panel cambiada"}  # tipo -> texto (lista cerrada: nada libre)
CONSERVAR_EVENTOS = 10


def ruta_meta(backup: Path) -> Path:
    return backup.with_name(backup.name + ".json")


# --------------------------------------------------------------------------- secretos

def secretos(cfg, ruta=()) -> dict:
    """{ruta(tupla): valor} de todos los campos con nombre de secreto (api_key, token, ...)."""
    out = {}
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            r = ruta + (str(k),)
            if isinstance(v, (dict, list)):
                out.update(secretos(v, r))
            elif SECRETO_RE.search(str(k)) and v not in (None, ""):
                out[r] = str(v)
    elif isinstance(cfg, list):
        for i, v in enumerate(cfg):
            out.update(secretos(v, ruta + (str(i),)))
    return out


def _nombre_ruta(ruta: tuple) -> str:
    if len(ruta) >= 2 and ruta[0] == "LLM":
        pid = cerebro.BLOQUE_A_PROVEEDOR.get(ruta[1])
        return f"cerebro {cerebro.FUNCIONALES[pid]['nombre']}" if pid else f"cerebro {ruta[1]}"
    if len(ruta) >= 2 and ruta[0] == "ASR":
        pid = oido.BLOQUE_A_PROVEEDOR.get(ruta[1])
        return f"oído en la nube ({oido.PROVEEDORES[pid]['nombre']})" if pid else f"oído {ruta[1]}"
    if len(ruta) >= 2 and ruta[0] == "Memory" and ruta[1] == "mem0ai":
        return "memoria en la nube (Mem0)"
    return " › ".join(ruta[:-1]) or ruta[-1]


def claves_distintas(cfg_actual: dict, cfg_copia: dict) -> list:
    """Dónde la copia trae una clave distinta de la actual (sin valores). Solo claves reales en algún lado."""
    a, c = secretos(cfg_actual), secretos(cfg_copia)
    out = []
    for r in sorted(set(a) | set(c)):
        va, vc = a.get(r), c.get(r)
        if va != vc and (cerebro.es_clave_real(va) or cerebro.es_clave_real(vc)):
            n = _nombre_ruta(r)
            if n not in out:
                out.append(n)
    return out


def tapar_todo(obj, *claves):
    if isinstance(obj, dict):
        return {k: tapar_todo(v, *claves) for k, v in obj.items()}
    if isinstance(obj, list):
        return [tapar_todo(v, *claves) for v in obj]
    if isinstance(obj, str):
        return cerebro.tapar(obj, *claves)
    return obj


# --------------------------------------------------------------------------- resumen en español

def _cargar(texto):
    try:
        d = yaml.safe_load(texto)
        return d if isinstance(d, dict) else None
    except yaml.YAMLError:
        return None


def _seguro(f, *a):
    try:
        return f(*a)
    except Exception:  # un lector que falla no impide resumir el resto
        return None


def _flecha(a, b):
    return f"«{a or '—'}» → «{b or '—'}»"


def _nombre_cerebro(est):
    if not est:
        return "—"
    if est.get("modulo") == "SinCerebroLLM":  # [12] sin cerebro elegido (bloque type sin_cerebro)
        return "sin elegir"
    pid = est.get("proveedor")
    if pid == "ollama":  # [8]
        return f"Ollama · {est.get('modelo') or '—'}"
    nombre = cerebro.FUNCIONALES[pid]["nombre"] if pid in cerebro.FUNCIONALES else (est.get("modulo") or "—")
    return f"{nombre} · {est.get('modelo') or '—'}"


def resumir(texto_viejo: str, texto_nuevo: str) -> list:
    """Frases cortas en español con lo que cambia de texto_viejo a texto_nuevo. Nunca con claves."""
    if texto_viejo == texto_nuevo:
        return ["sin cambios en la configuración"]
    v, n = _cargar(texto_viejo), _cargar(texto_nuevo)
    if v is None or n is None:
        return ["cambios en el archivo (no se puede leer como YAML)"]
    frases = []
    # Cerebro
    cv, cn = _seguro(cerebro.leer_cerebro, v), _seguro(cerebro.leer_cerebro, n)
    if cv and cn and (cv.get("proveedor"), cv.get("modelo"), cv.get("modulo")) != (cn.get("proveedor"), cn.get("modelo"), cn.get("modulo")):
        frases.append(f"Cerebro: {_flecha(_nombre_cerebro(cv), _nombre_cerebro(cn))}")
    # Oído
    ov, on = _seguro(oido.leer_oido, v), _seguro(oido.leer_oido, n)
    if ov and on and ((ov["modo"], ov["proveedor"], ov["modelo"], ov["modulo"], ov.get("caida_vosk"))
                      != (on["modo"], on["proveedor"], on["modelo"], on["modulo"], on.get("caida_vosk"))):
        frases.append(f"Oído: {_flecha(oido.nombre(ov), oido.nombre(on))}")
    # Personalidad, ciudad y voz
    fv, fn = _seguro(leer_campos, v), _seguro(leer_campos, n)
    if fv and fn:
        if fv["prompt"] != fn["prompt"]:
            frases.append("Personalidad: texto cambiado")
        if fv["ciudad"] != fn["ciudad"]:
            frases.append(f"Ciudad del tiempo: {_flecha(fv['ciudad'], fn['ciudad'])}")
        if fv["motor"] != fn["motor"]:
            nm = lambda m: MOTORES.get(m, {}).get("nombre", m or "—")  # noqa: E731
            frases.append(f"Motor de voz: {_flecha(nm(fv['motor']), nm(fn['motor']))}")
        if fv["voz"] != fn["voz"]:
            frases.append(f"Voz: {_flecha(fv['voz'], fn['voz'])}")
        if fv["velocidad"] != fn["velocidad"]:
            frases.append(f"Velocidad de la voz: {_flecha(fv['velocidad'], fn['velocidad'])}")
    # Memoria
    mv, mn = _seguro(memoria.leer_memoria, v), _seguro(memoria.leer_memoria, n)
    if mv and mn and mv.get("modo") != mn.get("modo"):
        nm = lambda m: memoria.MODOS.get(m, {}).get("nombre", m or "—")  # noqa: E731
        frases.append(f"Memoria: {_flecha(nm(mv.get('modo')), nm(mn.get('modo')))}")
    # Escucha (VAD)
    vv, vn = _seguro(vad.leer_vad, v), _seguro(vad.leer_vad, n)
    if vv and vn and vv.get("valores") != vn.get("valores"):
        nm = lambda e: vad.PERFILES[e["perfil"]]["nombre"] if e.get("perfil") in vad.PERFILES else f"personalizado ({e.get('texto')})"  # noqa: E731
        frases.append(f"Escucha: {_flecha(nm(vv), nm(vn))}")
    # Música
    uv, un = _seguro(musica.leer_musica, v), _seguro(musica.leer_musica, n)
    if uv and un:
        if (uv["encendida"], uv["parcial"]) != (un["encendida"], un["parcial"]):
            est = lambda e: "encendida" if e["encendida"] else ("a medias" if e["parcial"] else "apagada")  # noqa: E731
            frases.append(f"Música: {_flecha(est(uv), est(un))}")
        if uv["estilo"] != un["estilo"]:
            nm = lambda s: musica.ESTILOS.get(s, {}).get("nombre", s)  # noqa: E731
            frases.append(f"Música, estilo por defecto: {_flecha(nm(uv['estilo']), nm(un['estilo']))}")
        if uv["max_minutos"] != un["max_minutos"]:
            frases.append(f"Música, corte: {_flecha(str(uv['max_minutos']) + ' min', str(un['max_minutos']) + ' min')}")
    # Claves (solo dónde): «quitada» si antes había una real y ahora no (botón Quitar clave)
    sv, sn = secretos(v), secretos(n)
    for donde in claves_distintas(v, n):
        quitada = any(_nombre_ruta(r) == donde and cerebro.es_clave_real(sv.get(r)) and not cerebro.es_clave_real(sn.get(r))
                      for r in sv)
        frases.append(f"{'Clave quitada' if quitada else 'Clave nueva'}: {donde}")
    if not frases:
        import difflib
        nl = sum(1 for l in difflib.unified_diff(texto_viejo.split("\n"), texto_nuevo.split("\n"), lineterm="", n=0)
                 if l[:1] in "+-" and not l.startswith(("+++", "---")))
        frases.append(f"otros cambios en el archivo ({nl} línea{'s' if nl != 1 else ''})")
    claves = list(secretos(v).values()) + list(secretos(n).values())
    frases = [cerebro.tapar(f, *claves) for f in frases]
    return frases[:MAX_RESUMEN] + ([f"y {len(frases) - MAX_RESUMEN} cambios más"] if len(frases) > MAX_RESUMEN else [])


# --------------------------------------------------------------------------- metadatos

def escribir_meta(backup: Path, datos: dict) -> None:
    """Escribe (o reescribe) el metadato en 600, de forma atómica. Solo campos conocidos."""
    limpio = {k: datos[k] for k in ("version", "fecha", "tarjeta", "resultado", "resumen", "restaurada_de") if k in datos}
    destino = ruta_meta(backup)
    tmp = destino.with_name(destino.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(limpio, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, destino)


def leer_meta(backup: Path):
    p = ruta_meta(backup)
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_META:
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("resumen"), list):
        return None
    return {"tarjeta": str(d.get("tarjeta") or "")[:40], "resultado": d.get("resultado") if d.get("resultado") in RESULTADOS else "",
            "resumen": [str(x)[:200] for x in d["resumen"][:MAX_RESUMEN + 1]],
            "restaurada_de": str(d.get("restaurada_de") or "")[:60] if d.get("restaurada_de") else ""}


# --------------------------------------------------------------------------- eventos (sin copia)

def escribir_evento(data: Path, tipo: str, ahora=None, conservar: int = CONSERVAR_EVENTOS) -> Path:
    """Anota un evento de la lista cerrada EVENTOS (600, atómico) y deja solo los `conservar` más recientes."""
    if tipo not in EVENTOS:
        raise ValueError("tipo de evento desconocido")
    ahora = ahora or datetime.datetime.now()
    sello = ahora.strftime("%Y%m%d-%H%M%S")
    destino, n = data / f".panel_evento_{sello}.json", 1
    while destino.exists() or destino.is_symlink():  # dos en el mismo segundo
        n += 1
        destino = data / f".panel_evento_{sello}-{n}.json"
    tmp = destino.with_name(destino.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "tipo": tipo, "fecha": ahora.isoformat(timespec="seconds")}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, destino)
    for viejo in eventos(data)[conservar:]:
        viejo["ruta"].unlink(missing_ok=True)
    return destino


def eventos(data: Path) -> list:
    """[{ruta, fecha, tipo}] de los eventos válidos, del más reciente al más antiguo."""
    out = []
    for p in data.iterdir():
        m = EVENTO_RE.match(p.name)
        if not m or p.is_symlink() or not p.is_file() or p.stat().st_size > 1000:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            tipo = d.get("tipo") if isinstance(d, dict) else None
        except (OSError, ValueError):
            continue
        if tipo in EVENTOS:
            out.append({"ruta": p, "fecha": datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S"), "n": int(m.group(2) or 1),
                        "tipo": tipo})
    return sorted(out, key=lambda e: (e["fecha"], e["n"]), reverse=True)


# --------------------------------------------------------------------------- lista

def fecha_de(nombre: str):
    m = BAK_PANEL_RE.match(nombre)
    return datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S") if m else None


def fecha_legible(f: datetime.datetime, ahora: datetime.datetime) -> str:
    hora = f.strftime("%H:%M")
    dias = (ahora.date() - f.date()).days
    if dias == 0:
        return f"hoy {hora}"
    if dias == 1:
        return f"ayer {hora}"
    if 1 < dias < 7:
        return f"el {DIAS[f.weekday()]} {hora}"
    return f.strftime("%d/%m/%Y ") + hora


def copias(data: Path) -> list:
    """Copias .bak_panel_* (nombre exacto, fichero normal), de la más reciente a la más antigua."""
    return sorted((p for p in data.iterdir() if BAK_PANEL_RE.match(p.name) and not p.is_symlink() and p.is_file()),
                  key=lambda p: p.name, reverse=True)


def listar(data: Path, config: Path, ahora=None) -> list:
    """Entradas para la web, SIN claves. Cada copia = la versión de antes de un guardado."""
    ahora = ahora or datetime.datetime.now()
    actual = config.read_text(encoding="utf-8")
    cs = copias(data)
    textos = {}

    def texto(p):
        if p not in textos:
            textos[p] = p.read_text(encoding="utf-8")
        return textos[p]

    claves = list(secretos(_cargar(actual) or {}).values())
    out = []
    for i, p in enumerate(cs):
        f = fecha_de(p.name)
        meta = leer_meta(p)
        if meta:
            resumen, deducido = meta["resumen"], False
        else:
            siguiente = texto(cs[i - 1]) if i > 0 else actual
            resumen, deducido = resumir(texto(p), siguiente), True
        t = texto(p)
        claves += list(secretos(_cargar(t) or {}).values())
        out.append({"copia": p.name, "fecha": fecha_legible(f, ahora), "fecha_iso": f.isoformat(),
                    "tarjeta": (meta or {}).get("tarjeta", ""), "resultado": (meta or {}).get("resultado", ""),
                    "resultado_texto": RESULTADOS.get((meta or {}).get("resultado", ""), ""),
                    "restaurada_de": (meta or {}).get("restaurada_de", ""),
                    "resumen": resumen, "deducido": deducido, "es_actual": t == actual, "evento": False})
    for e in eventos(data):
        texto_ev = EVENTOS[e["tipo"]]
        out.append({"copia": "", "fecha": fecha_legible(e["fecha"], ahora), "fecha_iso": e["fecha"].isoformat(),
                    "tarjeta": texto_ev, "resultado": "aplicado", "resultado_texto": RESULTADOS["aplicado"],
                    "restaurada_de": "", "resumen": [texto_ev], "deducido": False, "es_actual": False, "evento": True,
                    "_orden": e["n"]})
    out.sort(key=lambda x: (x["fecha_iso"], x.pop("_orden", 0)), reverse=True)  # mismo segundo: el evento antes
    return tapar_todo(out, *claves)
