"""Pruebas de la pieza Cerebro-Local (solo catalogo + deteccion + UI). Contenedor desechable, sin red."""

import base64
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path

sal = "00" * 16
os.environ.update({"LATIDDO_USUARIO": "u", "LATIDDO_CLAVE_HASH": f"pbkdf2_sha256:1000:{sal}:"
                   + hashlib.pbkdf2_hmac("sha256", b"p", bytes.fromhex(sal), 1000).hex()})

from app import equipo as eqp  # noqa: E402

FALLOS, N = [], 0


def tapar_detalle(detalle):
    """Las líneas de FALLO nunca imprimen una clave (ni real ni de prueba): solo su prefijo."""
    import re as _re
    return _re.sub(r"\b(gsk_|sk-|xai-)[A-Za-z0-9_\-]{6,}", r"\1<clave>", str(detalle))


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {tapar_detalle(detalle)}" if detalle and not cond else ""))


def fichero(texto):
    f = tempfile.NamedTemporaryFile("w", delete=False)
    f.write(texto)
    f.close()
    return f.name


print("1. Lectura de /proc (ejemplos)")
ivy = fichero("processor\t: 0\nmodel name\t: Intel(R) Core(TM) i5-3470T CPU @ 2.90GHz\nflags\t\t: fpu sse4_2 avx f16c\n\nprocessor\t: 1\n")
has = fichero("processor\t: 0\nmodel name\t: Intel(R) Core(TM) i7-4770\nflags\t\t: fpu avx avx2 fma\n")
caso("Ivy Bridge: AVX sí, AVX2 no", eqp.leer_cpu(ivy) == {"modelo": "Intel(R) Core(TM) i5-3470T CPU @ 2.90GHz", "avx": True, "avx2": False})
caso("Haswell: AVX2 sí", eqp.leer_cpu(has)["avx2"] is True)
caso("cpuinfo ilegible => None (no inventa)", eqp.leer_cpu("/no/existe") == {"modelo": None, "avx": None, "avx2": None})
caso("meminfo: 16157696 kB => 15,4 GB", eqp.leer_ram_gb(fichero("MemTotal:       16157696 kB\nMemFree: 1 kB\n")) == 15.4)
caso("meminfo ilegible => None", eqp.leer_ram_gb("/no/existe") is None)

print("2. Compatibilidad")
M = {m["id"]: m for m in eqp.MODELOS_LOCAL}
caso("catálogo: 10 modelos con IDs de Ollama", len(M) == 10 and {"qwen2.5:0.5b", "qwen2.5:3b", "qwen2.5:7b", "llama3.2:3b"} <= set(M))
sin_avx2 = {"ram_gb": 15.4, "gpu": False, "avx": True, "avx2": False}
r = [eqp.compatibilidad(m, sin_avx2) for m in eqp.MODELOS_LOCAL]
caso("Equipo sin GPU ni AVX2: TODOS «no» por AVX2", all(c["estado"] == "no" and "AVX2" in c["motivos"][0] for c in r))
avx2 = {"ram_gb": 16, "gpu": False, "avx2": True}
caso("AVX2 sin GPU: pequeños «sí»", eqp.compatibilidad(M["qwen2.5:3b"], avx2)["estado"] == "si")
caso("AVX2 sin GPU: 7B/8B «sí, pero lento»", eqp.compatibilidad(M["qwen2.5:7b"], avx2)["estado"] == "lento"
     and eqp.compatibilidad(M["qwen3:8b"], avx2)["estado"] == "lento")
caso("GPU sin AVX2: compatibles (la GPU hace el trabajo)", all(eqp.compatibilidad(m, {"ram_gb": 16, "gpu": True, "avx2": False})["estado"] == "si"
                                                              for m in eqp.MODELOS_LOCAL))
c = eqp.compatibilidad(M["qwen2.5:7b"], {"ram_gb": 4, "gpu": True, "avx2": True})
caso("RAM insuficiente => «no» con el motivo", c["estado"] == "no" and "RAM" in c["motivos"][0])
caso("Sin datos => «?» (no dice sí ni no)", eqp.compatibilidad(M["qwen2.5:0.5b"], {"ram_gb": None, "gpu": None, "avx2": None})["estado"] == "?")

print("3. Página (lee el /proc REAL de este servidor; GPU simulada = no, como detecta el aplicador)")
from fastapi.testclient import TestClient  # noqa: E402

import app.main as web  # noqa: E402

web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "no hay GPU NVIDIA (sin /dev/nvidia*)"}
html = TestClient(web.app).get("/", headers={"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}).text
real = eqp.equipo(False)
print(f"     detectado: RAM {real['ram_gb']} GB · AVX {real['avx']} · AVX2 {real['avx2']} · CPU {real['modelo']}")
linea = re.search(r'<p class="equipo">(.*?)</p>', html)
caso("Línea «Tu equipo: RAM X GB · GPU … · AVX2 …»", linea is not None and re.fullmatch(r"Tu equipo: RAM [\d,]+ GB · GPU no · AVX2 (sí|no)", linea.group(1)),
     linea.group(1) if linea else "no está")
sec = html[html.index('id="local"'):]
caso("10 botones «Instalar», todos deshabilitados", len(re.findall(r"<button[^>]*class='sec inst' disabled[^>]*>Instalar</button>", sec)) == 10
     and "class='sec inst'>" not in sec)
caso("Mensaje honesto: instalar + hardware + en desarrollo", "instalar (descargar) el modelo" in sec and "en desarrollo" in sec)
if real["avx2"] is False:
    caso("En este servidor: 10 «NO» y se sugiere un cerebro de nube", sec.count("class='badge no'>NO<") == 10 and "cerebro de nube" in sec)

print("4. Seguridad: ni rutas de Docker nuevas ni escritura")
codigo = "".join(p.read_text(encoding="utf-8") for p in Path("/app/app").glob("*.py"))
caso("Sin pull/create en el código (el panel nunca descarga modelos ni crea contenedores)",
     not re.search(r"/images/create|containers/create|/pull\b|/api/(pull|create|delete|copy|push)\b", codigo))
caso("El puerto de Ollama solo aparece en su módulo [8] (usa un Ollama que ya tienes)",
     all("11434" not in p.read_text(encoding="utf-8") for p in Path("/app/app").glob("*.py") if p.name not in ("ollama.py", "validacion_ollama.py", "main.py")))
ap = Path("/app/app/aplicador.py").read_text(encoding="utf-8")
caso("El aplicador sigue con sus 3 rutas de Docker", sorted(re.findall(r'^_RUTA_\w+ = ', ap, re.M)) == ["_RUTA_JSON = ", "_RUTA_LOGS = ", "_RUTA_RESTART = "])
caso("equipo.py solo lee /proc (sin open en escritura)", not re.search(r"write|open\(", Path("/app/app/equipo.py").read_text(encoding="utf-8")))

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
