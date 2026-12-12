"""Prueba del parche [ota-es] (respuesta GET de la URL OTA en español) y de la música apagada (musica_apagada),
con la imagen del robot (contenedor DESECHABLE, --network none). Montajes: robot/parches/ota_handler.py en
core/api/ota_handler.py, el original de la imagen en /x/ota_handler.py.orig, robot/plugins/musica_foco.py en
plugins_func/functions/musica_foco.py y la plantilla rellenada en data/.config.yaml. Lo lanza robot/pruebas/correr.sh."""
import asyncio
import difflib
import os
import sys

os.chdir("/opt/xiaozhi-esp32-server")
sys.path.insert(0, "/opt/xiaozhi-esp32-server")

from config.config_loader import load_config  # noqa: E402

MENSAJE_APAGADA = "La música de concentración está apagada. Puedes activarla en el panel de Latiddo."
N, MAL = 0, []


def caso(n, c, d=""):
    global N
    N += 1
    if not c:
        MAL.append(n)
    print(("  ok   " if c else "  FALLO ") + n + (f" — {d}" if d and not c else ""))


cfg = asyncio.run(load_config())
if not cfg["server"].get("auth_key"):  # el app.py del robot la genera al arrancar si falta (aquí no se arranca)
    cfg["server"]["auth_key"] = "clave-de-prueba-del-handler"

# ---------------------------------------------------------------- [ota-es]
from core.api.ota_handler import OTAHandler  # noqa: E402

h = OTAHandler(cfg)
r = asyncio.run(h.handle_get(None))
caso("GET de la URL OTA: 200 y texto plano", r.status == 200 and r.content_type == "text/plain")
caso("…en español, con la dirección de websocket de la plantilla",
     r.text == "La dirección OTA funciona. El robot recibirá esta dirección de websocket: ws://10.11.12.13:8000/xiaozhi/v1/", r.text)
caso("…sin texto en chino", not any("一" <= ch <= "鿿" for ch in r.text))
orig = open("/x/ota_handler.py.orig", encoding="utf-8").read().splitlines()
parche = open("/opt/xiaozhi-esp32-server/core/api/ota_handler.py", encoding="utf-8").read().splitlines()
cambios = [l for l in difflib.unified_diff(orig, parche, lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---")]
caso("Parche mínimo: solo cambian las 2 líneas de texto del GET (+ 2 comentarios [ota-es])",
     len([l for l in cambios if l.startswith("-")]) == 2 and len([l for l in cambios if l.startswith("+")]) == 4
     and all("[ota-es]" in l or "La dirección OTA" in l for l in cambios if l.startswith("+")), "\n".join(cambios))

# ---------------------------------------------------------------- música apagada
from plugins_func.register import Action, all_function_registry  # noqa: E402
import plugins_func.functions.musica_foco as mf  # noqa: E402

caso("El plugin registra musica_apagada (además de poner y parar)",
     all(f in all_function_registry for f in ("musica_apagada", "poner_musica_concentracion", "parar_musica")))
res = asyncio.run(mf.musica_apagada(None))
caso("musica_apagada dice la frase acordada, tal cual (Action.RESPONSE)",
     res.action == Action.RESPONSE and res.response == MENSAJE_APAGADA, str(res.response))
fx = cfg["Intent"]["function_call"]["functions"]
caso("Plantilla (música apagada): musica_apagada en la lista, sin poner ni parar",
     fx.count("musica_apagada") == 1 and "poner_musica_concentracion" not in fx and "parar_musica" not in fx, str(fx))
desc = all_function_registry["musica_apagada"].description["function"]["description"]
caso("Su descripción es corta (cuesta tokens en cada frase)", len(desc) <= 120, str(len(desc)))

print()
print(f"RESULTADO: {N - len(MAL)}/{N} ok" + (f" · FALLOS: {MAL}" if MAL else ""))
sys.exit(1 if MAL else 0)
