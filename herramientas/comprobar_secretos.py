#!/usr/bin/env python3
"""Comprobador de SECRETOS: dos capas, independientes de gitleaks (cada una para un commit por su cuenta).

  1. Secretos REALES: busca, letra a letra, las claves de TU instalación en los archivos que se van a versionar.
  2. Formatos de clave de los proveedores que usa Latiddo (Anthropic —cualquier «sk-ant-…»—, OpenAI, Groq,
     Tavily), aunque no sean tuyas. Las claves FALSAS de las pruebas (lista FALSAS, la misma que el allowlist
     de .gitleaks.toml) no cuentan.

  Secretos («fuentes»): por defecto los de esta instalación —datos/robot/.config.yaml y sus copias
  (.config.yaml.bak*), .env y piper/.env y sus copias—. Con --fuentes se dan otros archivos.
  De un YAML/JSON se toman los valores de claves con nombre de secreto (api_key, token, secret, password…);
  de un .env, todos los valores de 12 o más caracteres. Los valores que ya trae la plantilla
  (robot/plantillas/config.yaml.plantilla) son públicos y no cuentan.

  Dónde buscar: --staged (lo preparado para el commit; lo usa .githooks/pre-commit), --arbol DIR (todo DIR
  salvo .git) o, sin nada, los archivos que git versiona más los nuevos no ignorados.

Nunca imprime un secreto: solo archivo:línea, el número del secreto y de dónde viene (o el formato).
Sale con 1 si encuentra alguno. Uso: python3 herramientas/comprobar_secretos.py [--staged | --arbol DIR] [--fuentes F...]
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
NOMBRE_SECRETO = re.compile(r"(api_key|apikey|token|secret|password|passwd|access_key|private_key|clave)", re.I)
MIN_LARGO = 8
MIN_LARGO_ENV = 12
# Formatos de clave (capa 2). Más amplios que las reglas de serie de gitleaks a propósito: p. ej. Anthropic
# no siempre emite «sk-ant-api03-…AA», y Groq y Tavily no tienen regla propia en gitleaks.
_ANTES = r"(?<![A-Za-z0-9_\-])"
FORMAS = {
    "Anthropic": re.compile(_ANTES + r"sk-ant-[A-Za-z0-9_\-]{32,}"),
    "OpenAI": re.compile(_ANTES + r"sk-(?:(?:proj|svcacct|admin|None)-[A-Za-z0-9_\-]{40,}"
                         r"|[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}|[A-Za-z0-9]{48}(?![A-Za-z0-9]))"),
    "Groq": re.compile(_ANTES + r"gsk_[A-Za-z0-9]{40,}"),
    "Tavily": re.compile(_ANTES + r"tvly-(?:dev-|prod-)?[A-Za-z0-9]{24,}"),
}
# Claves FALSAS de las pruebas (no funcionan en ningún proveedor). Igual que el allowlist de .gitleaks.toml.
FALSAS = [re.compile(x) for x in (r"gsk_(oido|cerebro|FALSA_prueba|prueba)[A-Za-z0-9_]*",
                                  r"sk-(ant-prueba|oaiprueba|prueba|otra)[A-Za-z0-9_-]*",
                                  r"prueba0piper0clave0de0ejemplo0+")]
FUENTES_DEF = ["datos/robot/.config.yaml", "datos/robot/.config.yaml.bak*", ".env", ".env.bak*", ".env.*.bak*",
               "piper/.env", "piper/.env.bak*"]


def hojas(d, ruta=()):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from hojas(v, ruta + (str(k),))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            yield from hojas(v, ruta + (str(i),))
    else:
        yield ruta, d


def publicos(p=None):
    """Valores de serie (públicos). Por defecto los de la plantilla del repositorio; con --publicos-de, los de
    otro archivo (p. ej. el config.yaml ORIGINAL del robot, para no fiarse de la propia plantilla)."""
    p = Path(p) if p else RAIZ / "robot" / "plantillas" / "config.yaml.plantilla"
    if not p.exists():
        return set()
    try:
        import yaml
        t = p.read_text(encoding="utf-8").replace("{{", "x").replace("}}", "x")
        return {v for _, v in hojas(yaml.safe_load(t)) if isinstance(v, str)}
    except Exception:
        return set()


def secretos_de(ruta: Path):
    """[(valor, descripción sin el valor)]"""
    try:
        texto = ruta.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    nombre = ruta.name
    if nombre.startswith(".env") or nombre.endswith(".env"):
        for n, ln in enumerate(texto.splitlines(), 1):
            m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", ln)
            if m:
                v = m.group(2).strip("'\"")
                if len(v) >= MIN_LARGO_ENV:
                    out.append((v, f"{ruta} · {m.group(1)}"))
        return out
    datos = None
    try:
        datos = json.loads(texto) if nombre.endswith(".json") else None
    except ValueError:
        pass
    if datos is None:
        try:
            import yaml
            datos = yaml.safe_load(texto)
        except Exception:
            datos = None
    if datos is None:  # sin PyYAML o archivo ilegible como YAML: línea a línea («clave: valor»)
        for n, ln in enumerate(texto.splitlines(), 1):
            m = re.match(r"""^\s*-?\s*([A-Za-z0-9_\-]+)\s*:\s*["']?([^"'#\s]+)""", ln)
            if m and NOMBRE_SECRETO.search(m.group(1)) and len(m.group(2)) >= MIN_LARGO:
                out.append((m.group(2), f"{ruta}:{n} · {m.group(1)}"))
        return out
    for r, v in hojas(datos):
        if r and NOMBRE_SECRETO.search(r[-1]) and isinstance(v, str) and len(v.strip()) >= MIN_LARGO:
            out.append((v.strip(), f"{ruta} · {'.'.join(r)}"))
    return out


def cargar_fuentes(patrones, publicos_de=None):
    vistos, lista = set(), []
    pub = publicos(publicos_de)
    for pat in patrones:
        base = pat if os.path.isabs(pat) else str(RAIZ / pat)
        for f in sorted(glob.glob(base)):
            p = Path(f)
            if not p.is_file():
                continue
            for v, desc in secretos_de(p):
                if v in pub or v in vistos or "{{" in v:
                    continue
                vistos.add(v)
                lista.append((v, desc))
    return lista


def objetivos(args):
    """[(nombre, contenido_bytes)]"""
    if args.staged:
        nombres = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], cwd=RAIZ,
                                 capture_output=True, check=True).stdout.decode().split("\0")
        for n in filter(None, nombres):
            yield n, subprocess.run(["git", "show", f":{n}"], cwd=RAIZ, capture_output=True, check=True).stdout
        return
    if args.arbol:
        base = Path(args.arbol).resolve()
        for dirpath, dirnames, ficheros in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for f in ficheros:
                p = Path(dirpath) / f
                if p.is_file() and not p.is_symlink():
                    yield str(p.relative_to(base)), p.read_bytes()
        return
    nombres = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=RAIZ,
                             capture_output=True, check=True).stdout.decode().split("\0")
    for n in filter(None, nombres):
        p = RAIZ / n
        if p.is_file():
            yield n, p.read_bytes()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--staged", action="store_true")
    g.add_argument("--arbol")
    ap.add_argument("--fuentes", nargs="+", default=FUENTES_DEF)
    ap.add_argument("--publicos-de", help="archivo YAML cuyos valores son públicos (por defecto, la plantilla)")
    args = ap.parse_args()

    secretos = cargar_fuentes(args.fuentes, args.publicos_de)
    hallazgos, n_arch = [], 0
    for nombre, contenido in objetivos(args):
        n_arch += 1
        texto = contenido.decode("utf-8", errors="replace")
        lineas = texto.splitlines()
        for i, (v, desc) in enumerate(secretos, 1):
            if v in texto:
                for n, ln in enumerate(lineas, 1):
                    if v in ln:
                        hallazgos.append(f"  ✘ {nombre}:{n} contiene el secreto real nº {i} ({desc})")
        for n, ln in enumerate(lineas, 1):
            for forma, rx in FORMAS.items():
                for m in rx.finditer(ln):
                    if not any(f.search(m.group(0)) for f in FALSAS):
                        hallazgos.append(f"  ✘ {nombre}:{n} tiene una clave con formato de {forma}")
    if hallazgos:
        print(f"comprobar_secretos: {len(hallazgos)} hallazgos. NO se puede versionar:")
        print("\n".join(hallazgos))
        return 1
    reales = (f"{len(secretos)} secretos reales" if secretos
              else "0 secretos reales cargados (¿instalación sin claves todavía?)")
    print(f"comprobar_secretos: OK · {reales} y {len(FORMAS)} formatos de clave buscados en {n_arch} archivos · "
          "0 apariciones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
