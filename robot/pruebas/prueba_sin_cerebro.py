"""Prueba del proveedor [sin_cerebro] con la imagen del robot (contenedor DESECHABLE, --network none).
Montajes: robot/proveedores/sin_cerebro en core/providers/llm/sin_cerebro y la plantilla rellenada en
data/.config.yaml. Lo lanza robot/pruebas/correr.sh."""
import asyncio
import os
import sys

os.chdir("/opt/xiaozhi-esp32-server")
sys.path.insert(0, "/opt/xiaozhi-esp32-server")

from config.config_loader import load_config  # noqa: E402
from core.utils import llm as fabrica  # noqa: E402

FRASE = "Todavía no tengo cerebro. Abre el panel de Latiddo para elegirlo."
N, MAL = 0, []


def caso(n, c, d=""):
    global N
    N += 1
    if not c:
        MAL.append(n)
    print(("  ok   " if c else "  FALLO ") + n + (f" — {d}" if d and not c else ""))


cfg = asyncio.run(load_config())
sel = cfg["selected_module"]["LLM"]
caso("Config de una instalación nueva: selected_module.LLM = SinCerebroLLM", sel == "SinCerebroLLM", sel)
bloque = cfg["LLM"][sel]
caso("…con type sin_cerebro y la frase acordada", bloque.get("type") == "sin_cerebro" and bloque.get("frase") == FRASE)
caso("…oído local (VoskASR) y sin memoria (nomem)", cfg["selected_module"]["ASR"] == "VoskASR" and cfg["selected_module"]["Memory"] == "nomem")

p = fabrica.create_instance(bloque["type"], bloque)  # igual que core/utils/modules_initialize.py
caso("La fábrica de LLM del robot lo carga (core/providers/llm/sin_cerebro)", type(p).__module__ == "core.providers.llm.sin_cerebro.sin_cerebro")
dialogo = [{"role": "system", "content": "x"}, {"role": "user", "content": "¿qué tiempo hace?"}]
caso("response(): contesta la frase, en un trozo", list(p.response("s", dialogo)) == [FRASE])
caso("response_with_functions(): (frase, None), sin llamar a herramientas",
     list(p.response_with_functions("s", dialogo, functions=[{"type": "function"}])) == [(FRASE, None)])
caso("response_no_stream() (la usan resúmenes e intenciones): la frase", p.response_no_stream("sys", "hola") == FRASE)
otra = fabrica.create_instance("sin_cerebro", {"type": "sin_cerebro", "frase": "Otra frase."})
caso("La frase sale del config", list(otra.response("s", dialogo)) == ["Otra frase."])
caso("Sin frase (o vacía) en el config: la de serie", list(fabrica.create_instance("sin_cerebro", {"type": "sin_cerebro", "frase": "  "}).response("s", [])) == [FRASE])

print()
print(f"RESULTADO: {N - len(MAL)}/{N} ok" + (f" · FALLOS: {MAL}" if MAL else ""))
sys.exit(1 if MAL else 0)
