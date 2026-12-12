"""Base de las pruebas del panel: una COPIA del config (el de tu instalación o la plantilla) con lo mínimo para
poder probar todas las tarjetas, sin depender de lo que tengas guardado. Nunca toca el original.

  - Cerebro: si no hay uno con clave (instalación nueva: «sin cerebro»), Claude con una clave de PRUEBA.
  - Música: si no hay emisoras, un bloque de prueba (URLs inventadas) y sus 2 funciones en function_call.
  - Voz: si es la voz 2 de Sharvard, davefx (las pruebas comprueban el cambio a voz 1 y voz 2).
Lo lanza panel/tests/correr_todas.sh dentro de la imagen del panel:  python base_prueba.py <origen> <destino>"""
import re
import sys

import yaml

from app import cerebro as cb
from app import musica as mu
from app.edicion import aplicar_cambios as _no_usado  # noqa: F401  (asegura que app.edicion carga)

CLAVE_PRUEBA = "CLAVE_FALSA_DE_PRUEBA_CLAUDE"  # inventada: no sirve en ningún proveedor
URLS = ("https://tranquila.radio.example/stream", "https://espacial.radio.example/stream", "https://ritmo.radio.example/stream")


def con_cerebro(t, hechos):
    est = cb.leer_cerebro(yaml.safe_load(t))
    if est["proveedor"] and est["proveedores"][est["proveedor"]]["clave"]["configurada"]:
        return t
    hechos.append("cerebro Claude con clave de prueba")
    return cb.preparar(t, "claude", "claude-haiku-5-5", CLAVE_PRUEBA)


def con_musica(t, hechos):
    if mu.leer_musica(yaml.safe_load(t)).get("emisoras"):
        return t
    u1, u2, u3 = URLS
    bloque = (f"    urls:\n      - {u1}    # tranquila\n      - {u2}    # espacial\n      - {u3}    # con_ritmo\n"
              f"    estilos:\n      tranquila: {u1}\n      espacial: {u2}\n      con_ritmo: {u3}\n"
              "    estilo_defecto: tranquila\n    max_minutos: 30\n")
    t2 = re.sub(r"(\n  musica_foco:\n)(?:    [^\n]*\n)+", lambda m: m.group(1) + bloque, t, count=1)
    i = t2.index("\n  function_call:\n")
    if "      - poner_musica_concentracion\n" not in t2[i:]:
        j = t2.index("      - get_weather\n", i) + len("      - get_weather\n")
        t2 = t2[:j] + "      - poner_musica_concentracion\n      - parar_musica\n" + t2[j:]
    t2 = t2[:i] + t2[i:].replace("      - musica_apagada\n", "", 1)  # encendida: sin la función de «apagada»
    hechos.append("bloque de música de prueba")
    return t2


def con_voz(t, hechos):
    if (yaml.safe_load(t).get("TTS", {}).get("OpenAITTS") or {}).get("voice") != "es_ES-sharvard-medium-voz2":
        return t
    hechos.append("voz davefx")
    return re.sub(r"(\n  OpenAITTS:\n(?:    [^\n]*\n)*?    voice: )es_ES-sharvard-medium-voz2", r"\1es_ES-davefx-medium", t, count=1)


if __name__ == "__main__":
    origen, destino = sys.argv[1:3]
    texto, hechos = open(origen, encoding="utf-8").read(), []
    for f in (con_cerebro, con_musica, con_voz):
        texto = f(texto, hechos)
    yaml.safe_load(texto)
    open(destino, "w", encoding="utf-8").write(texto)
    print("(base de pruebas: " + (", ".join(hechos) or "tu config tal cual") + ")")
