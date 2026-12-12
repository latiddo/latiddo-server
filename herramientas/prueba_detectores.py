#!/usr/bin/env python3
"""Prueba de los detectores de secretos del pre-commit, CADA PASADA POR SU CUENTA, y el hook entero
(.githooks/pre-commit) en un commit de verdad. Las pasadas: gitleaks con SOLO las reglas de serie (config
temporal «[extend] useDefault = true», sin cargar .gitleaks.toml), gitleaks con las reglas propias
(.gitleaks.toml) y comprobar_secretos.

En un repositorio git temporal (copia del hook, de .gitleaks.toml y del comprobador) prepara para commit un
archivo con una clave y comprueba que:
  · gitleaks con reglas propias la para, · comprobar_secretos la para, · `git commit` queda bloqueado
  · y gitleaks con SOLO reglas de serie la para en los formatos que tienen regla de serie (SERIE_DETECTA): así se
    sabe que esa pasada usa de verdad las reglas de serie y que nada la calla.
Las claves son FALSAS, generadas al azar en cada ejecución con el formato real de cada proveedor (Anthropic
—api03, admin01 y el formato «sk-ant-…» de otras claves—, OpenAI, Groq y Tavily), en tres contextos (YAML, .env y
suelta). Nunca se guardan en el repositorio ni se imprimen. También comprueba lo contrario: los textos de las
pruebas del repositorio (CLAVE_FALSA_DE_PRUEBA_…) y un texto normal no los para NINGUNA pasada.

  --reales-de ARCHIVO...  además, las claves REALES de proveedor que haya en esos archivos (p. ej. tu
                          datos/robot/.config.yaml): mismas comprobaciones, sin imprimirlas nunca.

gitleaks: el binario si está instalado; si no, la imagen de Docker fijada en el hook. Sale con 1 si algo falla.
"""
import argparse
import importlib.util
import os
import random
import re
import shutil
import string
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
HOOK = RAIZ / ".githooks" / "pre-commit"
IMG = re.search(r'GITLEAKS_IMG="([^"]+)"', HOOK.read_text()).group(1)

_r = random.SystemRandom()
AN = string.ascii_letters + string.digits
AN_ = AN + "_-"


def g(n, c=AN):
    return "".join(_r.choice(c) for _ in range(n))


def falsas():
    """Claves falsas con el formato real de cada proveedor (nuevas en cada ejecución)."""
    return {
        "Anthropic api03": "sk-ant-api03-" + g(93, AN_) + "AA",
        "Anthropic admin01": "sk-ant-admin01-" + g(93, AN_) + "AA",
        "Anthropic otro formato sk-ant-…": "sk-ant-usr-" + g(1) + "-" + g(39) + "_" + g(5) + "-" + g(32) + "-" + g(14),
        "OpenAI proyecto": "sk-proj-" + g(74, AN_) + "T3BlbkFJ" + g(74, AN_),
        "OpenAI cuenta de servicio": "sk-svcacct-" + g(58, AN_) + "T3BlbkFJ" + g(58, AN_),
        "OpenAI clásica": "sk-" + g(48),
        "Groq": "gsk_" + g(52),
        "Tavily": "tvly-" + g(32),
        "Tavily dev": "tvly-dev-" + g(32),
    }


# Formatos que las reglas de SERIE de gitleaks v8.30 reconocen por sí solas (en los tres contextos). Groq, Tavily,
# la clásica de OpenAI y otros formatos «sk-ant-…» no tienen regla de serie: para eso están las propias.
SERIE_DETECTA = {"Anthropic api03", "Anthropic admin01", "OpenAI proyecto", "OpenAI cuenta de servicio"}

CONTEXTOS = {
    "YAML": "LLM:\n  Proveedor:\n    api_key: {}\n",
    ".env": "CLAVE={}\n",
    "suelta": "{}\n",
}
# Deben PASAR todas las pasadas: los textos de las pruebas del repositorio y texto normal (sin excepciones).
INOCENTES = {
    "clave de prueba del repo (Claude)": "    api_key: CLAVE_FALSA_DE_PRUEBA_CLAUDE\n",
    "clave de prueba del repo (Groq)": "    api_key: CLAVE_FALSA_DE_PRUEBA_GROQ\n",
    "texto normal": "El robot contesta en voz alta. sk-ant- es el prefijo de Anthropic.\n",
}


def gitleaks_cmd(repo, config):
    """gitleaks sobre lo preparado para commit, con ESE archivo de config (nunca el que encuentre solo)."""
    base = ["git", "--pre-commit", "--staged", "--redact", "--no-banner"]
    if shutil.which("gitleaks"):
        return ["gitleaks"] + base + ["--config", str(config), str(repo)]
    return ["docker", "run", "--rm", "--network", "none", "-u", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
            "-v", f"{repo}:/repo", "-v", f"{config}:/config.toml:ro", IMG] + base + ["--config", "/config.toml", "/repo"]


def config_serie(tmp):
    p = Path(tmp) / "serie.toml"
    p.write_text("[extend]\nuseDefault = true\n")
    return p


def git(repo, *a, entrada=None):
    return subprocess.run(["git", "-c", "user.name=prueba", "-c", "user.email=prueba@example.invalid", *a],
                          cwd=repo, capture_output=True, text=True, input=entrada)


def nuevo_repo(tmp, fuentes):
    repo = Path(tempfile.mkdtemp(dir=tmp))
    (repo / ".githooks").mkdir()
    (repo / "herramientas").mkdir()
    shutil.copy2(HOOK, repo / ".githooks" / "pre-commit")
    shutil.copy2(RAIZ / ".gitleaks.toml", repo / ".gitleaks.toml")
    shutil.copy2(RAIZ / "herramientas" / "comprobar_secretos.py", repo / "herramientas" / "comprobar_secretos.py")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", "base")
    git(repo, "config", "core.hooksPath", ".githooks")
    for f in fuentes:
        git(repo, "config", "--add", "latiddo.fuente", f)
    return repo


def caso(tmp, nombre, contenido, debe_parar, fuentes, serie_debe=None):
    """serie_debe: si la pasada de SOLO reglas de serie debe pararla (None = no se exige nada)."""
    repo = nuevo_repo(tmp, fuentes)
    (repo / "prueba.txt").write_text(contenido)
    git(repo, "add", "prueba.txt")
    gs = subprocess.run(gitleaks_cmd(repo, config_serie(tmp)), capture_output=True, text=True).returncode != 0
    gl = subprocess.run(gitleaks_cmd(repo, repo / ".gitleaks.toml"), capture_output=True, text=True).returncode != 0
    args = ["python3", str(repo / "herramientas" / "comprobar_secretos.py"), "--staged"]
    if fuentes:
        args += ["--fuentes", *fuentes]
    cs = subprocess.run(args, cwd=repo, capture_output=True, text=True).returncode != 0
    hook = git(repo, "commit", "-q", "-m", "prueba").returncode != 0
    shutil.rmtree(repo, ignore_errors=True)
    ok = (gl, cs, hook) == ((True,) * 3 if debe_parar else (False,) * 3)
    if not debe_parar:
        ok = ok and not gs
    elif serie_debe is not None:
        ok = ok and gs == serie_debe
    marca = lambda b: "PARA" if b else "pasa"
    print(f"  {'✔' if ok else '✘'} {nombre:<48} serie {marca(gs)} · propias {marca(gl)} · comprobador {marca(cs)} · "
          f"commit {'bloqueado' if hook else 'hecho'}")
    return ok


def reales(archivos):
    """Claves reales con formato de proveedor de esos archivos: [(descripción sin el valor, valor)]."""
    spec = importlib.util.spec_from_file_location("cs", RAIZ / "herramientas" / "comprobar_secretos.py")
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)
    out = []
    for v, desc in cs.cargar_fuentes(archivos):
        for forma, rx in cs.FORMAS.items():
            if rx.fullmatch(v):
                out.append((f"REAL {forma} ({Path(desc.split(' · ')[0]).name} · {desc.split(' · ')[-1]})", v))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reales-de", nargs="+", default=[])
    a = ap.parse_args()
    fallos = total = 0
    with tempfile.TemporaryDirectory() as tmp:
        print(f"gitleaks: {'binario' if shutil.which('gitleaks') else 'Docker ' + IMG.split('@')[1][:19] + '…'}")
        print("Claves FALSAS con formato real (deben PARAR las reglas propias, el comprobador y el commit; y las de "
              "SERIE, en " + ", ".join(sorted(SERIE_DETECTA)) + "):")
        for prov, clave in falsas().items():
            for ctx, plantilla in CONTEXTOS.items():
                total += 1
                fallos += not caso(tmp, f"{prov} · {ctx}", plantilla.format(clave), True, [],
                                   serie_debe=True if prov in SERIE_DETECTA else None)
        print("Textos de prueba del repositorio y texto normal (no los debe parar NINGUNA pasada):")
        for nombre, contenido in INOCENTES.items():
            total += 1
            fallos += not caso(tmp, nombre, contenido, False, [])
        if a.reales_de:
            lista = reales([os.path.abspath(f) for f in a.reales_de])
            print(f"Claves REALES de proveedor en las fuentes dadas: {len(lista)} (nunca se imprimen)")
            fuentes = [os.path.abspath(f) for f in a.reales_de]
            for desc, v in lista:
                for ctx, plantilla in CONTEXTOS.items():
                    total += 1
                    fallos += not caso(tmp, f"{desc} · {ctx}", plantilla.format(v), True, fuentes)
    print(f"prueba_detectores: {total - fallos}/{total} {'OK' if not fallos else 'CON FALLOS'}")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
