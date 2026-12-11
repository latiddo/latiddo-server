"""«Acerca de» (en Avanzado): versión, licencias y atribuciones. Texto fijo más las licencias de las voces del
catálogo (app/motores.json, campo «licencia» de cada voz). No consulta nada fuera ni lee el config.
"""

VERSION = "0.1.0"
REQUIRED_NOTICE = "Latiddo (hola@latiddo.com)"

LICENCIA_LATIDDO = (
    "Panel, instalador, plantillas y herramientas de Latiddo: PolyForm Noncommercial 1.0.0 "
    "(solo uso no comercial). Required Notice: " + REQUIRED_NOTICE + ". Los parches del servidor del robot "
    "(robot/parches/) son MIT, como el proyecto original."
)

# (componente, para qué, licencia, dónde)
COMPONENTES = [
    ("xiaozhi-esp32-server 0.9.8 (xinnan-tech)", "servidor del robot; Latiddo le aplica parches", "MIT",
     "https://github.com/xinnan-tech/xiaozhi-esp32-server"),
    ("Piper (piper-tts 1.3.0)", "voz local (texto a voz)", "GPL-3.0-or-later",
     "https://github.com/OHF-Voice/piper1-gpl"),
    ("piper-tts-http-server (Kamil Krawiec)", "servidor HTTP de Piper (imagen kamilkrawiec/piper-openai-tts)", "MIT",
     "https://github.com/Kamil-Krawiec/piper-tts-http-server"),
    ("FFmpeg 7.1.5 (mínimo: red y audio)", "comprobar 2 s la emisora de la Música, como la lee el robot; "
     "compilado en la imagen del panel con OpenSSL (Apache-2.0)", "LGPL-3.0-or-later", "https://ffmpeg.org/"),
    ("Vosk (Alpha Cephei)", "oído local (voz a texto)", "Apache-2.0", "https://alphacephei.com/vosk/"),
    ("Modelo vosk-model-small-es-0.42", "modelo de español de Vosk", "Apache-2.0",
     "https://alphacephei.com/vosk/models"),
    ("edge-tts", "voz en la nube de Microsoft (solo si eliges EdgeTTS)", "LGPL-3.0",
     "https://github.com/rany2/edge-tts"),
    ("Open-Meteo", "datos del tiempo (Weather data by Open-Meteo.com)", "CC BY 4.0", "https://open-meteo.com/"),
]

# Atribución EXACTA que piden CC BY 3.0 (corpus) y CC BY 4.0 (modelo base); la voz 2 es una modificación nuestra.
SHARVARD = [
    "«Sharvard · voz 1» (es_ES-sharvard-medium) es una voz de Piper (rhasspy/piper-voices, es/es_ES/sharvard/medium) "
    "entrenada con el corpus Sharvard: Aubanel, Vincent; García Lecumberri, María Luisa; Cooke, Martin (2014). "
    "Sharvard_IJA [sonido]. LISTA Consortium. https://doi.org/10.7488/ds/75. Licencia: Creative Commons "
    "Reconocimiento 3.0 (CC BY 3.0), https://creativecommons.org/licenses/by/3.0/.",
    "El corpus se describe en: Aubanel, V., García Lecumberri, M. L. y Cooke, M. (2014). «The Sharvard Corpus: "
    "A phonemically-balanced Spanish sentence resource for audiology». International Journal of Audiology. "
    "https://doi.org/10.3109/14992027.2014.907507.",
    "El modelo se afinó a partir del modelo base hifi_tts_92, entrenado con Hi-Fi TTS (Bakhturina, E., Lavrukhin, V., "
    "Ginsburg, B. y Zhang, Y., 2021, https://arxiv.org/abs/2104.01497), licencia CC BY 4.0, "
    "https://creativecommons.org/licenses/by/4.0/.",
    "«Sharvard · voz 2» (es_ES-sharvard-medium-voz2) es una MODIFICACIÓN hecha por Latiddo de ese modelo: se fija el "
    "hablante 1 (la voz femenina del corpus, «F») sustituyendo la entrada de hablante del grafo ONNX por una "
    "constante y dejando su .onnx.json en un solo hablante (herramientas/alias_hablante.py). Misma licencia "
    "(CC BY 3.0) y misma atribución. Los autores del corpus y del modelo no respaldan esta modificación ni Latiddo.",
]

OTRAS_ATRIBUCIONES = [
    "El audio de prueba del Oído (prueba_oido.wav) se generó con la voz de Piper es_ES-davefx-medium (datos CC0).",
    "Cada voz de Piper tiene su propia licencia (su MODEL_CARD en rhasspy/piper-voices): la de cada voz del catálogo "
    "está en la tabla de abajo.",
]


def voces_catalogo(motores: list) -> list:
    """[(motor, id, nombre, licencia)] de las voces del catálogo que traen licencia anotada."""
    out = []
    for m in motores or []:
        for v in m.get("voces") or []:
            if v.get("licencia"):
                out.append((m.get("nombre", m.get("id", "")), v["id"], v.get("nombre", v["id"]), v["licencia"]))
    return out
