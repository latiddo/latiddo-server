"""[8] Paso 0 del cerebro con «un Ollama que ya tengo»: comprobar ANTES de escribir nada. Lo ejecuta la WEB.

  0a. Conexión: GET /api/version (si no responde, explica OLLAMA_HOST=0.0.0.0)
  0b. Modelo:   GET /api/tags (debe estar descargado; si no, «ollama pull …»)
  0c. Llamada real como la del robot: POST /v1/chat/completions en streaming con «tools» (mide el tiempo; la primera
      incluye cargar el modelo en memoria). «does not support tools» => falla: el robot las necesita.
  0d. Herramienta en streaming (como el robot): si el modelo no la pide => AVISO, no fallo (funcionará a medias).
  0e. Dónde corre: GET /api/ps (size_vram 0 => CPU) y contexto cargado (context_length) frente a lo que envía el robot.
  0f. Velocidad para conversar: si la primera respuesta (0c) o la de la herramienta (0d) pasan de UMBRAL_LENTO_S,
      «lento» => la web avisa fuerte y solo guarda tras confirmarlo (prueba en un Mint sin AVX2: 65-180 s).
No se bloquea por hardware: solo se avisa («sin AVX2/GPU irá lento y puede fallar con herramientas»).
La dirección sale SIEMPRE de ollama.normalizar_url (red de casa); nunca se envía una clave (Ollama no la pide).
"""

import time

import httpx

from app import ollama
from app import validacion_llm as vl

TIEMPO_INFO = httpx.Timeout(6.0, connect=4.0)
TIEMPO_CHAT = httpx.Timeout(240.0, connect=5.0)  # en CPU, cargar el modelo y contestar puede tardar minutos
CABECERAS = {"Authorization": f"Bearer {ollama.RELLENO_CLAVE}"}
MAX_MODELOS = 200
AYUDA_HOST = ("¿Está encendido? Ollama solo escucha en su propio equipo salvo que lo arranques con OLLAMA_HOST=0.0.0.0 "
              "(en la tarjeta Cerebro tienes los comandos listos para copiar). "
              "Mira también el cortafuegos (puerto 11434).")
UMBRAL_LENTO_S = 30
AVISO_LENTO = "Con este equipo el robot tardará demasiado en contestar: no es usable para conversar"


def tiene_avx2() -> bool | None:
    """CPU de ESTE equipo (el contenedor comparte el núcleo del host). None si no se puede leer."""
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            return " avx2" in fh.read()
    except OSError:
        return None


def _gb(n) -> str:
    try:
        return f"{int(n) / 1e9:.1f} GB"
    except (TypeError, ValueError):
        return "?"


async def modelos(base: str, transport=None):
    """(ok, detalle, version, [{nombre, tam}]). Solo lectura: /api/version y /api/tags."""
    try:
        async with httpx.AsyncClient(timeout=TIEMPO_INFO, transport=transport) as c:
            rv = await c.get(f"{base}/api/version")
            if rv.status_code != 200:
                return False, f"en {base} responde algo que no es Ollama (HTTP {rv.status_code})", "", []
            version = str((rv.json() or {}).get("version") or "")[:20]
            rt = await c.get(f"{base}/api/tags")
            rt.raise_for_status()
            lista = (rt.json() or {}).get("models") or []
    except httpx.TimeoutException:
        return False, f"{base} no contesta (tiempo agotado). {AYUDA_HOST}", "", []
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        return False, f"no puedo conectar con {base} ({type(exc).__name__}). {AYUDA_HOST}", "", []
    out = []
    for m in lista if isinstance(lista, list) else []:
        nombre = str((m or {}).get("name") or (m or {}).get("model") or "")
        if nombre and ollama.MODELO_RE.fullmatch(nombre) and not any(x in nombre.lower() for x in ("embed", "bge-", "minilm")):
            out.append({"nombre": nombre, "tam": _gb((m or {}).get("size"))})
    out = sorted(out, key=lambda m: m["nombre"])[:MAX_MODELOS]
    det = f"Ollama {version or '(versión desconocida)'} en {base}: {len(out)} modelo{'s' if len(out) != 1 else ''} de chat"
    return True, det, version, out


async def donde_corre(base: str, modelo: str, transport=None):
    """(gpu: bool|None, contexto: int|None) del modelo ya cargado (GET /api/ps)."""
    try:
        async with httpx.AsyncClient(timeout=TIEMPO_INFO, transport=transport) as c:
            r = await c.get(f"{base}/api/ps")
            r.raise_for_status()
            for m in (r.json() or {}).get("models") or []:
                if str(m.get("name") or m.get("model")) == modelo:
                    vram = m.get("size_vram")
                    ctx = m.get("context_length")
                    return (None if vram is None else int(vram) > 0), (int(ctx) if isinstance(ctx, int) else None)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        pass
    return None, None


async def validar(url, modelo: str, host_local: str = "", transport=None) -> dict:
    """{ok, pasos[], modelos[], latencia_s, respuesta, version}. host_local: IP de este equipo (para el aviso de AVX2)."""
    pasos = []
    try:
        base, modelo = ollama.normalizar(url, modelo)
    except Exception as exc:  # ErrorEdicion: motivo apto para mostrar
        return {"ok": False, "pasos": [{"paso": "0a. Dirección de Ollama", "ok": False, "detalle": str(exc)}], "modelos": []}
    ok, det, version, lista = await modelos(base, transport)
    pasos.append({"paso": "0a. Conexión con Ollama", "ok": ok, "detalle": det})
    if not ok:
        return {"ok": False, "pasos": pasos, "modelos": []}
    nombres = [m["nombre"] for m in lista]
    if modelo not in nombres:
        pasos.append({"paso": "0b. Modelo", "ok": False,
                      "detalle": f"«{modelo}» no está descargado en ese Ollama: en ese equipo, «ollama pull {modelo}»"})
        return {"ok": False, "pasos": pasos, "modelos": lista, "version": version}
    pasos.append({"paso": "0b. Modelo", "ok": True, "detalle": f"«{modelo}» está descargado"})

    t0 = time.monotonic()
    ok_r, det_r, lat, resp = await vl.llamada_real("ollama", modelo, "", transport, url=f"{base}/v1/chat/completions",
                                                   cabeceras=CABECERAS, tiempo=TIEMPO_CHAT)
    total = time.monotonic() - t0
    if not ok_r and "support tools" in det_r.lower():
        det_r = ("este modelo no admite herramientas y el robot las necesita (tiempo, música, volumen…). "
                 "Prueba uno que sí, p. ej. qwen3 o llama3.1")
    elif ok_r:
        det_r += f"; respuesta completa en {total:.1f} s (la primera vez incluye cargar el modelo)"
    pasos.append({"paso": "0c. Llamada real como la del robot", "ok": ok_r, "detalle": det_r})
    if not ok_r:
        return {"ok": False, "pasos": pasos, "modelos": lista, "version": version}

    t1 = time.monotonic()
    ok_h, det_h, lat_h, _ = await vl.llamada_herramienta("ollama", modelo, "", transport, url=f"{base}/v1/chat/completions",
                                                         cabeceras=CABECERAS, tiempo=TIEMPO_CHAT)
    total_h = time.monotonic() - t1
    pasos.append({"paso": "0d. Uso de herramientas", "ok": True,
                  "detalle": det_h if ok_h else f"⚠ AVISO: {det_h}. Se puede guardar, pero el robot fallará a menudo con "
                                                "las herramientas (tiempo, música, volumen…): mejor un modelo más grande"})

    gpu, ctx = await donde_corre(base, modelo, transport)
    avisos = []
    if gpu is False:
        avisos.append("el modelo corre en CPU (sin GPU): irá lento y puede fallar con herramientas")
    elif gpu is True:
        avisos.append("el modelo corre en GPU")
    if base.split("://", 1)[1].split(":", 1)[0] == host_local and tiene_avx2() is False:
        avisos.append("⚠ este equipo no tiene AVX2: en CPU irá muy lento")
    if ctx is not None and ctx < vl.TOKENS_FRASE:
        avisos.append(f"⚠ contexto de {ctx} tokens y el robot envía unos {vl.cerebro.TOKENS_FRASE_TXT} por frase: arranca "
                      f"Ollama con OLLAMA_CONTEXT_LENGTH={ollama.CONTEXTO} (está en los comandos de la tarjeta; si no, recorta "
                      "instrucciones y herramientas)")
    elif ctx is not None:
        avisos.append(f"contexto de {ctx} tokens")
    pasos.append({"paso": "0e. Dónde corre", "ok": True, "detalle": "; ".join(avisos) if avisos else "no lo he podido saber (/api/ps)"})
    tiempos = f"primera respuesta en {total:.0f} s; con herramienta, {total_h:.0f} s"
    lento = max(total, total_h) > UMBRAL_LENTO_S
    pasos.append({"paso": "0f. Velocidad para conversar", "ok": True,
                  "detalle": (f"⚠ AVISO: {AVISO_LENTO} ({tiempos}). Se puede guardar igualmente, tras confirmarlo"
                              if lento else tiempos)})
    return {"ok": True, "pasos": pasos, "modelos": lista, "latencia_s": lat, "respuesta": resp, "version": version,
            "lento": lento, "aviso_lento": f"{AVISO_LENTO} ({tiempos})." if lento else ""}
