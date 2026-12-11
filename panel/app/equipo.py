"""Hardware del equipo y compatibilidad con modelos LOCALES (solo lectura, sin red, sin Docker).

- CPU (modelo, AVX, AVX2): /proc/cpuinfo. No esta aislado por contenedor: son los datos del HOST.
- RAM total: /proc/meminfo (MemTotal del host; un limite de memoria del contenedor no lo cambia).
- GPU: la detecta el aplicador (/dev/nvidia* del host montado :ro); aqui solo se recibe el resultado.

Regla de compatibilidad (criterio del PANEL, ver modelos_local.json):
  - RAM total >= RAM minima estimada del modelo, y
  - GPU NVIDIA, o CPU con AVX2 (Ollama no publica un minimo; el panel exige AVX2 para conversar).
  - Con AVX2 pero sin GPU, los modelos marcados «gpu_recomendada» salen como «SI, pero lento».
"""

import json
import re
from pathlib import Path

LOCAL = json.loads((Path(__file__).with_name("modelos_local.json")).read_text(encoding="utf-8"))
MODELOS_LOCAL = LOCAL["modelos"]

for _m in MODELOS_LOCAL:  # catalogo coherente (se comprueba al importar)
    assert re.fullmatch(r"[a-z0-9.\-]+:[a-z0-9.\-]+", _m["id"]), _m["id"]
    assert _m["requisito"] in ("AVX2", "GPU") and _m["ram_min_gb"] > 0 and _m["descarga_mb"] > 0, _m["id"]


def leer_cpu(ruta="/proc/cpuinfo") -> dict:
    try:
        texto = Path(ruta).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"modelo": None, "avx": None, "avx2": None}
    modelo = re.search(r"^model name\s*:\s*(.+)$", texto, re.M)
    flags = re.search(r"^flags\s*:\s*(.+)$", texto, re.M)
    f = set(flags.group(1).split()) if flags else None
    return {"modelo": " ".join(modelo.group(1).split()) if modelo else None,
            "avx": ("avx" in f) if f is not None else None,
            "avx2": ("avx2" in f) if f is not None else None}


def leer_ram_gb(ruta="/proc/meminfo"):
    try:
        m = re.search(r"^MemTotal:\s*(\d+)\s*kB", Path(ruta).read_text(encoding="utf-8"), re.M)
    except OSError:
        return None
    return round(int(m.group(1)) / 1024 / 1024, 1) if m else None


def equipo(gpu) -> dict:
    """gpu: True/False/None (del aplicador)."""
    return {**leer_cpu(), "ram_gb": leer_ram_gb(), "gpu": gpu}


def compatibilidad(modelo: dict, eq: dict) -> dict:
    """{"estado": "si"|"lento"|"no"|"?", "motivos": [..]} con motivos en espanol."""
    motivos, dudas = [], []
    ram = eq.get("ram_gb")
    if ram is None:
        dudas.append("no se ha podido leer la RAM")
    elif ram < modelo["ram_min_gb"]:
        motivos.append(f"necesita ~{modelo['ram_min_gb']:g} GB de RAM y el equipo tiene {ram:g} GB")
    gpu, avx2 = eq.get("gpu"), eq.get("avx2")
    if modelo["requisito"] == "GPU":
        if gpu is False:
            motivos.append("necesita GPU NVIDIA y no hay")
        elif gpu is None:
            dudas.append("no se ha podido comprobar la GPU")
    elif not gpu:
        if avx2 is False:
            motivos.append("sin GPU y la CPU no tiene AVX2 (mínimo del panel para conversar)")
        elif avx2 is None:
            dudas.append("no se ha podido comprobar AVX2")
    if motivos:
        return {"estado": "no", "motivos": motivos}
    if dudas:
        return {"estado": "?", "motivos": dudas}
    if modelo.get("gpu_recomendada") and not gpu:
        return {"estado": "lento", "motivos": ["funcionaría en CPU, pero lento para conversar (GPU recomendada)"]}
    return {"estado": "si", "motivos": []}
