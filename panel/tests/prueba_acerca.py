"""«Acerca de» (en Avanzado): versión, licencias y atribuciones. Solo lectura y texto fijo (app/acerca.py) más la
licencia de cada voz del catálogo (app/motores.json). Contenedor DESECHABLE, --network none, config real :ro."""
import base64
import hashlib
import os
import re
import sys

sal = "00" * 16
os.environ.update({"LATIDDO_USUARIO": "u", "LATIDDO_TOKEN_APLICADOR": "tok-prueba", "LATIDDO_APLICADOR_URL": "http://127.0.0.1:9",
                   "LATIDDO_CLAVE_HASH": f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()})
from fastapi.testclient import TestClient  # noqa: E402

import app.acerca as ac  # noqa: E402
import app.main as web  # noqa: E402
from app.edicion import CATALOGO  # noqa: E402

FALLOS, N = [], 0


def caso(n, c, detalle=""):
    global N
    N += 1
    if not c:
        FALLOS.append(n)
    print(("  ok   " if c else "  FALLO ") + n + (f" — {detalle}" if detalle and not c else ""))


web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
AUT = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
html = TestClient(web.app).get("/", headers=AUT).text
ini = html.index('<details class="avanzado')
av = html[ini:html.index("</details>", ini)]
print("A. Dónde está")
caso("«Acerca de» está dentro de Avanzado (plegable), justo después de Estado",
     re.findall(r'<section class="card [^"]*" id="(sec-[a-z]+)"', av)[-2:] == ["sec-estado", "sec-acerca"])
caso("…y fuera de Avanzado no aparece", 'id="sec-acerca"' not in html[:ini])
caso("El resumen de Avanzado lo nombra", "estado, acerca de</span>" in av)
sec = av[av.index('id="sec-acerca"'):]
sec = sec[:sec.index("</section>")]
caso("Título con icono propio", re.search(r'<h2><svg class="ico"[^>]*>.*?</svg><span>Acerca de</span>', sec, re.S) is not None)

print("B. Versión y licencia de Latiddo")
caso(f"Versión {ac.VERSION} visible", f'Latiddo server <b id="acerca-version">{ac.VERSION}</b>' in sec)
caso("Versión con formato X.Y.Z", re.fullmatch(r"\d+\.\d+\.\d+", ac.VERSION) is not None)
caso("PolyForm Noncommercial 1.0.0 y Required Notice exacto",
     "PolyForm Noncommercial 1.0.0" in sec and "Required Notice: Latiddo (hola@latiddo.com)" in sec)
caso("Parches del robot: MIT", "(robot/parches/) son MIT" in sec)

print("C. Componentes de terceros")
filas = re.findall(r"<tr><td>([^<]*)</td><td>([^<]*)</td><td>([^<]*)</td><td><a href='([^']*)'", sec)
por = {f[0]: f for f in filas}
for nombre, lic in (("xiaozhi-esp32-server 0.9.8 (xinnan-tech)", "MIT"), ("Piper (piper-tts 1.3.0)", "GPL-3.0-or-later"),
                    ("Vosk (Alpha Cephei)", "Apache-2.0"), ("Modelo vosk-model-small-es-0.42", "Apache-2.0"),
                    ("Open-Meteo", "CC BY 4.0"), ("edge-tts", "LGPL-3.0"), ("FFmpeg 7.1.5 (mínimo: red y audio)", "LGPL-3.0-or-later")):
    caso(f"{nombre}: {lic}", nombre in por and por[nombre][2] == lic, str(por.get(nombre)))
caso("Cada componente con su enlace https, en pestaña nueva y sin «opener»",
     len(filas) == len(ac.COMPONENTES) and all(f[3].startswith("https://") for f in filas)
     and sec.count("target='_blank' rel='noopener noreferrer'") == len(ac.COMPONENTES))

print("D. Atribución de Sharvard")
sh = sec[sec.index('id="acerca-sharvard"'):]
for t in ("es_ES-sharvard-medium", "Aubanel, Vincent; García Lecumberri, María Luisa; Cooke, Martin (2014)", "Sharvard_IJA [sonido]",
          "LISTA Consortium", "https://doi.org/10.7488/ds/75", "CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/",
          "https://doi.org/10.3109/14992027.2014.907507", "hifi_tts_92", "Hi-Fi TTS", "CC BY 4.0"):
    caso(f"Sharvard: «{t}»", t in sh)
caso("Voz 2: se dice que es una MODIFICACIÓN de Latiddo, cuál (hablante 1 fijo) y que sigue CC BY 3.0",
     "«Sharvard · voz 2» (es_ES-sharvard-medium-voz2) es una MODIFICACIÓN hecha por Latiddo" in sh
     and "se fija el hablante 1" in sh and "Misma licencia (CC BY 3.0)" in sh)
caso("…y que los autores no respaldan la modificación", "no respaldan esta modificación" in sh)

print("E. Voces del catálogo")
piper = next(m for m in CATALOGO["motores"] if m["id"] == "piper")
caso("Todas las voces de Piper del catálogo tienen la licencia anotada", all(v.get("licencia") for v in piper["voces"]),
     str([v["id"] for v in piper["voces"] if not v.get("licencia")]))
filas_v = re.findall(r"<tr><td>([^<]*)</td><td>[^<]*<span class='mono'>([^<]*)</span></td><td>([^<]*)</td></tr>", sec)
caso("Tabla de voces = las del catálogo con licencia, en orden", [(f[1], f[2]) for f in filas_v] ==
     [(vid, web.E(lic)) for _, vid, _, lic in ac.voces_catalogo(CATALOGO["motores"])], str(filas_v[:3]))
caso("Voz 1 y voz 2 de Sharvard con CC BY 3.0", all("CC BY 3.0" in lic for vid, lic in ((f[1], f[2]) for f in filas_v) if "sharvard" in vid))
caso("Voces solo de uso no comercial, marcadas así", all("solo uso no comercial" in f[2] for f in filas_v if "mls_" in f[1]))
caso("davefx (audio de prueba del Oído) CC0", any(f[1] == "es_ES-davefx-medium" and f[2].startswith("CC0") for f in filas_v)
     and "prueba_oido.wav" in sec)

print("F. Sin nada que cargar de fuera ni datos de la instalación")
caso("Ni imágenes, ni scripts, ni iframes", not re.search(r"<(img|script|iframe)\b", sec))
caso("No muestra nada del config (ni claves ni rutas)", not re.search(r"(?<![A-Za-z0-9])(sk-|gsk_)|/srv/|\.config\.yaml|xiaozhi-data|api_key", sec))

print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
