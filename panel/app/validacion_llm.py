"""Paso 0 del cerebro: validar clave + modelo contra el proveedor REAL antes de escribir nada.

Lo ejecuta la WEB (el aplicador no tiene internet). Dos comprobaciones:
  A) lista de modelos de la cuenta (gratis): la clave es valida y, de paso, rellena el desplegable
  B) una llamada real IGUAL que la del robot (core/providers/llm/openai/openai.py ->
     response_with_functions): POST <url>/chat/completions con stream=true, tools y el
     extra_body que el robot anade para ese dominio. Mide la latencia hasta el primer trozo.
  C) solo si el catalogo marca "prueba_herramienta" (Groq): una llamada en streaming en la que el
     modelo TIENE que pedir una herramienta (como el robot, sin tool_choice) y sus argumentos se
     reconstruyen trozo a trozo hasta ser JSON valido. De las cabeceras x-ratelimit-* de esa
     respuesta saca los limites REALES de la cuenta: si el limite por minuto (TPM) no llega a lo que
     envia una frase del robot (TOKENS_FRASE), falla: el proveedor rechazaria todas las peticiones.
Si B o C fallan, no se guarda nada. Las URL salen SOLO del catalogo (nunca de la peticion).
La clave nunca aparece en lo que se devuelve: todo pasa por cerebro.tapar().
"""

import json
import time

import httpx

from app import cerebro

TIEMPO_LISTA = httpx.Timeout(10.0, connect=5.0)
TIEMPO_LLAMADA = httpx.Timeout(45.0, connect=5.0)
MAX_MODELOS = 300

# Herramienta de prueba (inofensiva): comprueba que el modelo acepta «tools» como las del robot.
HERRAMIENTA = [{"type": "function", "function": {
    "name": "comprobar_conexion",
    "description": "Herramienta de prueba del Panel Latiddo. No la uses salvo que se pida expresamente.",
    "parameters": {"type": "object", "properties": {}, "required": []}}}]
MENSAJES = [{"role": "system", "content": "Eres una prueba de conexión. Responde solo con la palabra: hola."},
            {"role": "user", "content": "Di hola."}]

# Prueba C: el modelo tiene que pedir esta herramienta (con un argumento) en streaming.
HERRAMIENTA_REAL = [{"type": "function", "function": {
    "name": "hora_de_prueba",
    "description": "Dice la hora actual en una ciudad. Úsala siempre que pregunten la hora.",
    "parameters": {"type": "object", "properties": {"ciudad": {"type": "string", "description": "Nombre de la ciudad"}},
                   "required": ["ciudad"]}}}]
MENSAJES_HERRAMIENTA = [{"role": "system", "content": "Eres un asistente de voz. Usa las herramientas cuando sirvan."},
                        {"role": "user", "content": "¿Qué hora es en Madrid? Usa la herramienta."}]

# Tokens que envia el robot en CADA llamada al cerebro, medido el 11/12/2026 con su config real
# (tokenizador o200k): instrucciones ~690 + memoria ~110 + 35 herramientas ~7.950 (6 del servidor y
# 28 del dispositivo + direct_answer) + historial corto. Una frase con herramienta hace DOS llamadas.
TOKENS_FRASE = 9000

# Familias que no son de chat: no se ofrecen en el desplegable «de tu cuenta»
NO_CHAT = ("embed", "tts", "whisper", "dall-e", "image", "moderation", "transcribe", "realtime",
           "audio", "sora", "veo", "imagen", "aqa", "live", "search", "guard", "orpheus")


def _cabeceras(proveedor: str, clave: str, para_lista: bool) -> dict:
    p = cerebro.FUNCIONALES[proveedor]
    if para_lista and p["lista_modelos"]["auth"] == "anthropic":
        return {"x-api-key": clave, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {clave}"}


def _url_chat(proveedor: str) -> str:
    # el SDK de OpenAI del robot hace base_url + "/chat/completions"
    return cerebro.FUNCIONALES[proveedor]["url"].rstrip("/") + "/chat/completions"


def _motivo(status: int, cuerpo: str, clave: str) -> str:
    base = {401: "clave no válida", 403: "la clave no tiene permiso", 404: "el modelo no existe para esta cuenta",
            429: "límite de uso o saldo agotado", 400: "el proveedor rechaza la petición",
            402: "sin saldo en la cuenta", 413: "la petición supera el límite de tu plan"}.get(status, f"el proveedor respondió {status}")
    msg = ""
    try:
        d = json.loads(cuerpo)
        e = d.get("error") if isinstance(d, dict) else None
        if isinstance(e, dict):
            msg = str(e.get("message") or "")
        elif isinstance(e, str):
            msg = e
        elif isinstance(d, list) and d and isinstance(d[0], dict):  # Gemini a veces devuelve [{"error":{...}}]
            msg = str((d[0].get("error") or {}).get("message") or "")
    except (ValueError, AttributeError):
        pass
    msg = cerebro.tapar(" ".join(msg.split())[:220], clave)
    if status in (400, 403) and "api key" in msg.lower():  # Gemini responde 400 a una clave mala
        base = "clave no válida"
    return f"{base}" + (f" — «{msg}»" if msg else "")


async def listar_modelos(proveedor: str, clave: str, transport=None):
    """(ok, detalle, modelos[]) — gratis."""
    lm = cerebro.FUNCIONALES[proveedor]["lista_modelos"]
    try:
        async with httpx.AsyncClient(timeout=TIEMPO_LISTA, transport=transport) as c:
            r = await c.get(lm["url"], headers=_cabeceras(proveedor, clave, True))
    except httpx.TimeoutException:
        return False, "el proveedor no responde (tiempo agotado)", []
    except httpx.HTTPError as exc:
        return False, f"no se puede conectar con el proveedor ({type(exc).__name__})", []
    if r.status_code != 200:
        return False, _motivo(r.status_code, r.text, clave), []
    try:
        datos = r.json().get("data") or []
        ids = [str(m.get("id", "")) for m in datos if isinstance(m, dict)]
    except (ValueError, AttributeError):
        ids = []
    ids = [i.removeprefix("models/") for i in ids if i]
    ids = sorted({i for i in ids if cerebro.MODELO_RE.fullmatch(i) and not any(n in i.lower() for n in NO_CHAT)})
    return True, f"clave aceptada ({len(ids)} modelos de chat en tu cuenta)", ids[:MAX_MODELOS]


async def llamada_real(proveedor: str, modelo: str, clave: str, transport=None, *, url=None, cabeceras=None, tiempo=None):
    """(ok, detalle, latencia_s, respuesta) — una peticion como la del robot (cuesta una fraccion de centimo).
    url/cabeceras/tiempo: solo para Ollama (app/validacion_ollama.py); si no, salen del catalogo."""
    p = cerebro.FUNCIONALES.get(proveedor) or {}
    cuerpo = {"model": modelo, "messages": MENSAJES, "stream": True, "tools": HERRAMIENTA}
    cuerpo.update(p.get("extra_body") or {})
    t0 = time.monotonic()
    primero, texto, trozos, herramienta = None, "", 0, False
    try:
        async with httpx.AsyncClient(timeout=tiempo or TIEMPO_LLAMADA, transport=transport) as c:
            async with c.stream("POST", url or _url_chat(proveedor), json=cuerpo,
                                headers=cabeceras if cabeceras is not None else _cabeceras(proveedor, clave, False)) as r:
                if r.status_code != 200:
                    return False, _motivo(r.status_code, (await r.aread()).decode("utf-8", "replace"), clave), None, ""
                async for linea in r.aiter_lines():
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        break
                    try:
                        trozo = json.loads(dato)
                    except ValueError:
                        continue
                    if isinstance(trozo, dict) and trozo.get("error"):
                        return False, _motivo(400, json.dumps(trozo), clave), None, ""
                    for ch in (trozo.get("choices") or []) if isinstance(trozo, dict) else []:
                        delta = ch.get("delta") or {}
                        if primero is None and (delta.get("content") or delta.get("tool_calls")):
                            primero = time.monotonic() - t0
                        texto += delta.get("content") or ""
                        herramienta = herramienta or bool(delta.get("tool_calls"))
                        trozos += 1
    except httpx.TimeoutException:
        return False, "el proveedor no responde (tiempo agotado)", None, ""
    except httpx.HTTPError as exc:
        return False, f"no se puede conectar con el proveedor ({type(exc).__name__})", None, ""
    if trozos == 0:
        return False, "el proveedor no devolvió respuesta en streaming", None, ""
    lat = round(primero if primero is not None else time.monotonic() - t0, 2)
    resp = cerebro.tapar(" ".join(texto.split())[:60], clave)
    extra = " (pidió la herramienta de prueba: también vale)" if herramienta else ""
    return True, f"responde en streaming con herramientas; primera respuesta en {lat:.2f} s{extra}", lat, resp


def _entero(v) -> int | None:
    try:
        n = int(str(v).strip())
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None


def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def limites_cuenta(cabeceras) -> tuple[bool, str] | None:
    """(ok, detalle) a partir de x-ratelimit-* (Groq: requests = por DIA, tokens = por MINUTO), o None si no vienen."""
    rpd, tpm = _entero(cabeceras.get("x-ratelimit-limit-requests")), _entero(cabeceras.get("x-ratelimit-limit-tokens"))
    if tpm is None and rpd is None:
        return None
    partes = []
    if rpd is not None:
        partes.append(f"{_miles(rpd)} peticiones al día")
    if tpm is not None:
        partes.append(f"{_miles(tpm)} tokens por minuto")
    base = "límites de tu cuenta: " + ", ".join(partes)
    if tpm is not None and tpm < TOKENS_FRASE:
        return False, (f"{base}. Cada frase del robot envía unos {_miles(TOKENS_FRASE)} tokens (sus 35 herramientas): "
                       "el proveedor rechazaría todas. Elige otro modelo o plan")
    extra = ""
    if tpm is not None:
        n = tpm // TOKENS_FRASE
        extra = (f" → caben unas {n} llamadas por minuto (una frase con herramienta, p. ej. el tiempo, usa dos)"
                 if n > 1 else " → cabe UNA llamada por minuto: una frase con herramienta (p. ej. el tiempo) puede quedarse sin respuesta")
    return True, base + extra


async def llamada_herramienta(proveedor: str, modelo: str, clave: str, transport=None, *, url=None, cabeceras=None, tiempo=None):
    """(ok, detalle, latencia_s, limites|None) — el modelo debe pedir HERRAMIENTA_REAL en streaming con argumentos JSON."""
    p = cerebro.FUNCIONALES.get(proveedor) or {}
    cuerpo = {"model": modelo, "messages": MENSAJES_HERRAMIENTA, "stream": True, "tools": HERRAMIENTA_REAL}
    cuerpo.update(p.get("extra_body") or {})
    t0 = time.monotonic()
    primero, llamadas, texto, trozos, limites = None, {}, "", 0, None
    try:
        async with httpx.AsyncClient(timeout=tiempo or TIEMPO_LLAMADA, transport=transport) as c:
            async with c.stream("POST", url or _url_chat(proveedor), json=cuerpo,
                                headers=cabeceras if cabeceras is not None else _cabeceras(proveedor, clave, False)) as r:
                limites = limites_cuenta(r.headers)
                if r.status_code != 200:
                    return False, _motivo(r.status_code, (await r.aread()).decode("utf-8", "replace"), clave), None, limites
                async for linea in r.aiter_lines():
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        break
                    try:
                        trozo = json.loads(dato)
                    except ValueError:
                        continue
                    if isinstance(trozo, dict) and trozo.get("error"):
                        return False, _motivo(400, json.dumps(trozo), clave), None, limites
                    for ch in (trozo.get("choices") or []) if isinstance(trozo, dict) else []:
                        delta = ch.get("delta") or {}
                        trozos += 1
                        texto += delta.get("content") or ""
                        for tc in delta.get("tool_calls") or []:
                            if primero is None:
                                primero = time.monotonic() - t0
                            ll = llamadas.setdefault(tc.get("index", 0), {"nombre": "", "args": ""})
                            f = tc.get("function") or {}
                            ll["nombre"] += f.get("name") or ""
                            ll["args"] += f.get("arguments") or ""
    except httpx.TimeoutException:
        return False, "el proveedor no responde (tiempo agotado)", None, limites
    except httpx.HTTPError as exc:
        return False, f"no se puede conectar con el proveedor ({type(exc).__name__})", None, limites
    if trozos == 0:
        return False, "el proveedor no devolvió respuesta en streaming", None, limites
    if not llamadas:
        dijo = cerebro.tapar(" ".join(texto.split())[:60], clave)
        return False, "el modelo no pidió la herramienta (el robot la necesita para casi todo)" + (f"; respondió «{dijo}»" if dijo else ""), None, limites
    ll = llamadas[min(llamadas)]
    try:
        args = json.loads(ll["args"] or "{}")
    except ValueError:
        args = None
    if ll["nombre"] != "hora_de_prueba" or not isinstance(args, dict) or not str(args.get("ciudad", "")).strip():
        return False, "el modelo pidió la herramienta con un formato que el robot no entendería", None, limites
    lat = round(primero, 2)
    return True, f"pide herramientas en streaming (hora_de_prueba, ciudad «{cerebro.tapar(str(args['ciudad'])[:30], clave)}»); en {lat:.2f} s", lat, limites


async def validar(proveedor: str, modelo: str, clave: str, transport=None) -> dict:
    """Paso 0 completo. {ok, pasos[], latencia_s, modelos_cuenta[], respuesta}."""
    pasos = []
    ok_l, det_l, modelos = await listar_modelos(proveedor, clave, transport)
    pasos.append({"paso": "0a. Clave (lista de modelos, gratis)", "ok": ok_l, "detalle": det_l})
    if not ok_l:
        return {"ok": False, "pasos": pasos, "modelos_cuenta": []}
    if modelos and modelo not in modelos:
        pasos.append({"paso": "0b. Modelo", "ok": True,
                      "detalle": f"«{modelo}» no aparece en la lista de tu cuenta; lo decide la llamada real"})
    else:
        pasos.append({"paso": "0b. Modelo", "ok": True, "detalle": f"«{modelo}» está en tu cuenta"})
    ok_r, det_r, lat, resp = await llamada_real(proveedor, modelo, clave, transport)
    pasos.append({"paso": "0c. Llamada real como la del robot", "ok": ok_r, "detalle": det_r})
    ok = ok_r
    if ok_r and cerebro.FUNCIONALES[proveedor].get("prueba_herramienta"):
        ok_h, det_h, _lat_h, limites = await llamada_herramienta(proveedor, modelo, clave, transport)
        pasos.append({"paso": "0d. Llamada a herramienta en streaming", "ok": ok_h, "detalle": det_h})
        ok = ok_h
        if limites is not None:
            pasos.append({"paso": "0e. Límites de tu cuenta", "ok": limites[0], "detalle": limites[1]})
            ok = ok and limites[0]
    return {"ok": ok, "pasos": pasos, "latencia_s": lat, "modelos_cuenta": modelos, "respuesta": resp if ok else ""}
