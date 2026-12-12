"""Paso 0 de la memoria: comprobar que el modo elegido FUNCIONA antes de escribir nada.

Lo ejecuta la WEB (el aplicador no tiene internet).
  Local: el parche [memfix] esta en data/ (y montado en el robot, lo dice el aplicador) y el
         CEREBRO ACTIVO hace un resumen REAL igual que el robot al cerrar una conversacion:
         POST <url>/chat/completions, stream, max_tokens=2000, SIN temperature, con el prompt
         del propio parche (leido con ast, sin ejecutar nada) y una conversacion de prueba.
         Tiene que devolver un JSON valido (mismo criterio que extract_json_data del robot).
  Nube:  «ping» de la clave contra Mem0 (GET https://api.mem0.ai/v1/ping/, lo mismo que hace
         MemoryClient del robot al arrancar).
Las URL salen SOLO del catalogo / constantes (nunca de la peticion). Ninguna clave sale en lo
que se devuelve: todo pasa por cerebro.tapar().
"""

import ast
import datetime
import json
import time
from pathlib import Path

import httpx

from app import cerebro as cb
from app import validacion_llm as vl

MEM0_PING = "https://api.mem0.ai/v1/ping/"
TIEMPO_PING = httpx.Timeout(15.0, connect=5.0)
TIEMPO_RESUMEN = httpx.Timeout(60.0, connect=5.0)
NOMBRE_PRUEBA = "Prueba"


def conversacion_prueba(ahora=None) -> str:
    """Mismo formato que arma mem_local_short (con el parche) al cerrar una conversacion."""
    ahora = ahora or datetime.datetime.now()
    return (f"User: Hola, me llamo {NOMBRE_PRUEBA} y me encanta el café con leche por las mañanas.\n"
            f"Assistant: Encantado, {NOMBRE_PRUEBA}. Me lo apunto.\n"
            f"User: El sábado es el cumpleaños de mi hermana Lucía.\n"
            f"Assistant: ¡Qué bien! ¿Quieres que te lo recuerde?\n"
            f"\nFecha y hora actual: {ahora.strftime('%Y-%m-%d %H:%M:%S')}")


# --------------------------------------------------------------------------- parche

def leer_parche(data_dir: Path):
    """(ok, detalle, prompt) del parche data/mem_local_short.py. No ejecuta el archivo: lo analiza con ast."""
    p = Path(data_dir) / "mem_local_short.py"
    if not p.is_file():
        return False, "falta data/mem_local_short.py (el parche [memfix])", ""
    try:
        src = p.read_text(encoding="utf-8")
        arbol = ast.parse(src)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return False, f"no se puede leer el parche ({type(exc).__name__})", ""
    if "[memfix]" not in src:
        return False, "data/mem_local_short.py no es el parche [memfix]", ""
    if any(isinstance(n, ast.keyword) and n.arg == "temperature" for n in ast.walk(arbol)):
        return False, "el parche aún pasa temperature (Claude 5.5 la rechaza)", ""
    prompt = ""
    for nodo in arbol.body:
        if (isinstance(nodo, ast.Assign) and len(nodo.targets) == 1 and isinstance(nodo.targets[0], ast.Name)
                and nodo.targets[0].id == "short_term_memory_prompt" and isinstance(nodo.value, ast.Constant)
                and isinstance(nodo.value.value, str)):
            prompt = nodo.value.value
    if not prompt:
        return False, "no encuentro el prompt del resumen en el parche", ""
    return True, "parche [memfix] presente (sin temperature, prompt en español)", prompt


# --------------------------------------------------------------------------- cerebro activo

def cerebro_activo(cfg: dict):
    """(proveedor, modelo, clave) del LLM activo, o lanza ValueError con un motivo apto para mostrar."""
    sel = str(((cfg.get("selected_module") or {}).get("LLM")) or "")
    pid = cb.BLOQUE_A_PROVEEDOR.get(sel)
    if not pid:
        raise ValueError(f"el cerebro activo ({sel or '—'}) no es del catálogo del panel: no puedo comprobarlo")
    b = cb.bloque_de(cfg, pid) or {}
    if not cb.url_ok(b, pid):
        raise ValueError("el bloque del cerebro activo apunta a una URL distinta de la oficial")
    clave = cb.clave_guardada(cfg, pid)
    modelo = str(b.get("model_name") or "")
    if not clave or not cb.MODELO_RE.fullmatch(modelo):
        raise ValueError("el cerebro activo no tiene clave o modelo válidos")
    return pid, modelo, clave


def extraer_json(texto: str) -> str:
    """Igual que extract_json_data() del robot: bloque ```json ...``` o el texto entero si ya es JSON."""
    ini = texto.find("```json")
    fin = texto.find("```", ini + 1)
    if ini == -1 or fin == -1:
        try:
            json.loads(texto)
            return texto
        except ValueError:
            return ""
    return texto[ini + 7:fin]


async def resumen_real(proveedor: str, modelo: str, clave: str, prompt: str, transport=None):
    """(ok, detalle, latencia_s, resumen_dict) — una llamada de resumen como la del robot."""
    p = cb.FUNCIONALES[proveedor]
    cuerpo = {"model": modelo, "stream": True, "max_tokens": 2000,
              "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": conversacion_prueba()}]}
    cuerpo.update(p.get("extra_body") or {})  # p. ej. DeepSeek: thinking disabled, igual que el robot
    t0 = time.monotonic()
    texto, activo = "", True
    try:
        async with httpx.AsyncClient(timeout=TIEMPO_RESUMEN, transport=transport) as c:
            async with c.stream("POST", vl._url_chat(proveedor), json=cuerpo,
                                headers=vl._cabeceras(proveedor, clave, False)) as r:
                if r.status_code != 200:
                    return False, vl._motivo(r.status_code, (await r.aread()).decode("utf-8", "replace"), clave), None, None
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
                        return False, vl._motivo(400, json.dumps(trozo), clave), None, None
                    for ch in (trozo.get("choices") or []) if isinstance(trozo, dict) else []:
                        parte = (ch.get("delta") or {}).get("content") or ""
                        if "<think>" in parte:  # el robot descarta el razonamiento entre <think></think>
                            activo, parte = False, parte.split("<think>")[0]
                        if "</think>" in parte:
                            activo, parte = True, parte.split("</think>")[-1]
                        if activo:
                            texto += parte
    except httpx.TimeoutException:
        return False, "el proveedor no responde (tiempo agotado)", None, None
    except httpx.HTTPError as exc:
        return False, f"no se puede conectar con el proveedor ({type(exc).__name__})", None, None
    lat = round(time.monotonic() - t0, 2)
    js = extraer_json(texto)
    try:
        datos = json.loads(js)
        assert isinstance(datos, dict)
    except (ValueError, AssertionError):
        return False, f"la respuesta no es un JSON válido: el robot no guardaría la memoria ({len(texto)} caracteres recibidos)", lat, None
    recuerda = NOMBRE_PRUEBA in json.dumps(datos, ensure_ascii=False)
    return (True, f"resumen JSON válido en {lat:.1f} s ({len(js.strip())} caracteres)"
                  + ("; ha apuntado el nombre de la conversación de prueba" if recuerda else ""), lat, datos)


# --------------------------------------------------------------------------- Mem0

async def ping_mem0(clave: str, transport=None):
    """(ok, detalle) — la misma comprobacion que hace MemoryClient del robot al arrancar."""
    try:
        async with httpx.AsyncClient(timeout=TIEMPO_PING, transport=transport) as c:
            r = await c.get(MEM0_PING, headers={"Authorization": f"Token {clave}"})
    except httpx.TimeoutException:
        return False, "Mem0 no responde (tiempo agotado)"
    except httpx.HTTPError as exc:
        return False, f"no se puede conectar con Mem0 ({type(exc).__name__})"
    if r.status_code == 200:
        try:
            ok = isinstance(r.json(), dict)
        except ValueError:
            ok = False
        return (True, "Mem0 acepta la clave") if ok else (False, "Mem0 respondió algo inesperado")
    base = {401: "clave no válida", 403: "la clave no tiene permiso", 429: "límite de uso de Mem0 alcanzado"}.get(
        r.status_code, f"Mem0 respondió {r.status_code}")
    msg = ""
    try:
        d = r.json()
        msg = str(d.get("detail") or d.get("error") or "") if isinstance(d, dict) else ""
    except ValueError:
        pass
    msg = cb.tapar(" ".join(msg.split())[:200], clave)
    return False, base + (f" — «{msg}»" if msg else "")


# --------------------------------------------------------------------------- paso 0 completo

async def validar(modo: str, cfg: dict, data_dir: Path, clave_mem0=None, parche_montado=None, transport=None) -> dict:
    """{ok, pasos[], resumen?}. `parche_montado` lo informa el aplicador (True/False/None = no se sabe)."""
    pasos = []
    if modo == "off":
        pasos.append({"paso": "0. Comprobar", "ok": True, "detalle": "sin memoria: no hay nada que comprobar"})
        return {"ok": True, "pasos": pasos}

    if modo == "local":
        ok, det, prompt = leer_parche(data_dir)
        if ok and parche_montado is False:
            ok, det = False, "el parche está en data/ pero NO montado en el robot (falta el volumen en docker-compose.yml)"
        elif ok and parche_montado is None:
            ok, det = False, "no he podido comprobar que el parche esté montado en el robot (aplicador no disponible)"
        elif ok:
            det += " y montado en el robot"
        pasos.append({"paso": "0a. Parche [memfix]", "ok": ok, "detalle": det})
        if not ok:
            return {"ok": False, "pasos": pasos}
        sel_llm = str(((cfg.get("selected_module") or {}).get("LLM")) or "")
        if sel_llm == cb.OLLAMA_BLOQUE:  # [8] tu Ollama: sin clave y quizá en CPU; no se gasta su tiempo aquí
            m = str(((cfg.get("LLM") or {}).get(sel_llm) or {}).get("model_name") or "—")
            pasos.append({"paso": "0b. Cerebro activo", "ok": True, "detalle": f"Ollama · {m} hará los resúmenes en tu equipo "
                          "(no se prueba aquí: en CPU puede tardar; si falla, el robot simplemente no guarda ese resumen)"})
            return {"ok": True, "pasos": pasos}
        try:
            pid, modelo, clave = cerebro_activo(cfg)
        except ValueError as exc:
            pasos.append({"paso": "0b. Cerebro activo", "ok": False, "detalle": str(exc)})
            return {"ok": False, "pasos": pasos}
        pasos.append({"paso": "0b. Cerebro activo", "ok": True,
                      "detalle": f"{cb.FUNCIONALES[pid]['nombre']} · {modelo} hará los resúmenes"})
        ok, det, _lat, datos = await resumen_real(pid, modelo, clave, prompt, transport)
        pasos.append({"paso": "0c. Resumen real (como el robot al terminar una conversación)", "ok": ok, "detalle": cb.tapar(det, clave)})
        res = {"ok": ok, "pasos": pasos}
        if ok:
            res["resumen"] = json.loads(cb.tapar(json.dumps(datos, ensure_ascii=False), clave))
        return res

    if modo == "nube":
        if not clave_mem0:
            pasos.append({"paso": "0. Clave de Mem0", "ok": False, "detalle": "no hay clave: escríbela"})
            return {"ok": False, "pasos": pasos}
        ok, det = await ping_mem0(clave_mem0, transport)
        pasos.append({"paso": "0. Clave de Mem0 (ping, gratis)", "ok": ok, "detalle": det})
        return {"ok": ok, "pasos": pasos}

    return {"ok": False, "pasos": [{"paso": "0. Comprobar", "ok": False, "detalle": "modo desconocido"}]}
