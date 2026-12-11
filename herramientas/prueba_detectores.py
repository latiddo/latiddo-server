#!/usr/bin/env python3
"""Prueba de los detectores de secretos del pre-commit: gitleaks y comprobar_secretos, CADA UNO POR SU CUENTA,
y el hook entero (.githooks/pre-commit) en un commit de verdad.

En un repositorio git temporal (copia del hook, de .gitleaks.toml y del comprobador) prepara para commit un
archivo con una clave y comprueba que:
  · gitleaks solo la para, · comprobar_secretos solo la para, · y `git commit` queda bloqueado.
Las claves son FALSAS, generadas al azar en cada ejecución con el formato real de cada proveedor (Anthropic
—api03, admin01 y el formato «sk-ant-…» de otras claves—, OpenAI, Groq y Tavily), en tres contextos (YAML, .env y
suelta). Nunca se guardan en el repositorio ni se imprimen. También comprueba lo contrario: las claves falsas de
las pruebas del repositorio y un texto normal NO bloquean.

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


CONTEXTOS = {
    "YAML": "LLM:\n  Proveedor:\n    api_key: {}\n",
    ".env": "CLAVE={}\n",
    "suelta": "{}\n",
}
# Deben PASAR: claves falsas de las pruebas del repositorio (allowlist) y texto normal.
INOCENTES = {
    "clave de prueba del repo (Claude)": "    api_key: CLAVE_FALSA_DE_PRUEBA_CLAUDE\n",
    "clave de prueba del repo (Groq)": "    api_key: gsk_oido_" + "x" * 40 + "\n",
    "texto normal": "El robot contesta en voz alta. sk-ant- es el prefijo de Anthropic.\n",
}


def gitleaks_cmd(repo):
    base = ["git", "--pre-commit", "--staged", "--redact", "--no-banner"]
    if shutil.which("gitleaks"):
        return ["gitleaks"] + base + ["--config", str(repo / ".gitleaks.toml"), str(repo)]
    return ["docker", "run", "--rm", "--network", "none", "-u", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
            "-v", f"{repo}:/repo", IMG] + base + ["--config", "/repo/.gitleaks.toml", "/repo"]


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


def caso(tmp, nombre, contenido, debe_parar, fuentes):
    repo = nuevo_repo(tmp, fuentes)
    (repo / "prueba.txt").write_text(contenido)
    git(repo, "add", "prueba.txt")
    gl = subprocess.run(gitleaks_cmd(repo), capture_output=True, text=True).returncode != 0
    args = ["python3", str(repo / "herramientas" / "comprobar_secretos.py"), "--staged"]
    if fuentes:
        args += ["--fuentes", *fuentes]
    cs = subprocess.run(args, cwd=repo, capture_output=True, text=True).returncode != 0
    hook = git(repo, "commit", "-q", "-m", "prueba").returncode != 0
    shutil.rmtree(repo, ignore_errors=True)
    ok = (gl, cs, hook) == ((True,) * 3 if debe_parar else (False,) * 3)
    marca = lambda b: "PARA" if b else "pasa"
    print(f"  {'✔' if ok else '✘'} {nombre:<48} gitleaks {marca(gl)} · comprobador {marca(cs)} · commit "
          f"{'bloqueado' if hook else 'hecho'}")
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
        print("Claves FALSAS con formato real (deben PARAR los dos detectores y el commit):")
        for prov, clave in falsas().items():
            for ctx, plantilla in CONTEXTOS.items():
                total += 1
                fallos += not caso(tmp, f"{prov} · {ctx}", plantilla.format(clave), True, [])
        print("Claves de prueba del repositorio y texto normal (deben PASAR):")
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
