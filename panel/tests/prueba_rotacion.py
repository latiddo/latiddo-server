"""Rotación de las copias .config.yaml.bak_panel_* del aplicador. Contenedor DESECHABLE, --network none, config real
:ro (se trabaja sobre una carpeta temporal). Docker SIMULADO: no se reinicia nada."""

import datetime
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

import yaml

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TEXTO = REAL.read_text(encoding="utf-8")
TMP = Path(tempfile.mkdtemp())
FUERA = Path(tempfile.mkdtemp()) / "fuera.txt"
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_TOKEN_APLICADOR": "tok-prueba"})

import app.aplicador as ap  # noqa: E402
from app import vad  # noqa: E402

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


def modo(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def bak(sello, m=0o664):
    p = TMP / f".config.yaml.bak_panel_{sello}"
    p.write_text("copia " + sello, encoding="utf-8")
    os.chmod(p, m)
    return p


def copias():
    return sorted(p.name for p in TMP.iterdir() if ap.BAK_PANEL_RE.match(p.name))


def preparar_carpeta(n=13):
    for p in TMP.iterdir():
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    (TMP / ".config.yaml").write_text(TEXTO, encoding="utf-8")
    os.chmod(TMP / ".config.yaml", 0o640)
    base = datetime.datetime(2026, 12, 1, 10, 0, 0)
    sellos = [(base + datetime.timedelta(hours=i)).strftime("%Y%m%d-%H%M%S") for i in range(n)]
    for s in sellos:
        bak(s)
    # vecinos que NO se tocan nunca
    for nombre in (".config.yaml.bak_estilos_20261211-085955", ".config.yaml.bak2", "tts_base.py.orig",
                   ".config.yaml.bak_panel_x", ".config.yaml.bak_panel_20261201-1000", ".config.yaml.bak_panel_20261201-100000.meta",
                   "otro.bak_panel_20261201-100000", ".config.yaml.bak_panel_20261201-100000~"):
        (TMP / nombre).write_text("no tocar", encoding="utf-8")
        os.chmod(TMP / nombre, 0o664)
    (TMP / ".config.yaml.bak_panel_20261130-000000").mkdir()  # carpeta con nombre de copia
    FUERA.write_text("fuera", encoding="utf-8")
    os.chmod(FUERA, 0o644)
    (TMP / ".config.yaml.bak_panel_20261130-000001").symlink_to(FUERA)  # enlace con nombre de copia
    return sellos


VECINOS = {".config.yaml.bak_estilos_20261211-085955", ".config.yaml.bak2", "tts_base.py.orig", ".config.yaml.bak_panel_x",
           ".config.yaml.bak_panel_20261201-1000", ".config.yaml.bak_panel_20261201-100000.meta", "otro.bak_panel_20261201-100000",
           ".config.yaml.bak_panel_20261201-100000~", ".config.yaml.bak_panel_20261130-000000", ".config.yaml.bak_panel_20261130-000001"}

# =========================================================================== A. rotar_backups
print("A. rotar_backups (carpeta temporal)")
caso("Patrón de nombre exacto", ap.BAK_PANEL_RE.match(".config.yaml.bak_panel_20261211-103022") and not any(
    ap.BAK_PANEL_RE.match(x) for x in (".config.yaml.bak_panel_x", ".config.yaml.bak_panel_20261211-103022.meta",
                                       ".config.yaml.bak_panel_20261211-1030", "a.config.yaml.bak_panel_20261211-103022")))
caso("Se conservan 10", ap.CONSERVAR_BAK == 10)
sellos = preparar_carpeta(13)
r = ap.rotar_backups()
quedan = [n for n in copias() if (TMP / n).is_file() and not (TMP / n).is_symlink()]
caso("13 copias => quedan las 10 más recientes", quedan == sorted(f".config.yaml.bak_panel_{s}" for s in sellos[-10:]), str(quedan))
caso("…y se borran las 3 más antiguas", sorted(r["borradas"]) == sorted(f".config.yaml.bak_panel_{s}" for s in sellos[:3]) and r["conservadas"] == 10)
caso("Las 10 que quedan, en 600", all(modo(TMP / n) == 0o600 for n in quedan))
caso("Vecinos intactos (otros .bak, .orig, nombres parecidos, .meta, carpeta, enlace)", all((TMP / v).exists() or (TMP / v).is_symlink() for v in VECINOS)
     and all(modo(TMP / v) == 0o664 for v in VECINOS if (TMP / v).is_file() and not (TMP / v).is_symlink()))
caso("El enlace no se sigue: su destino fuera de data/ sigue igual (644, contenido)", modo(FUERA) == 0o644 and FUERA.read_text() == "fuera")
caso("El config no se toca (640)", modo(TMP / ".config.yaml") == 0o640 and (TMP / ".config.yaml").read_text(encoding="utf-8") == TEXTO)
r2 = ap.rotar_backups()
caso("Repetir no borra nada más", r2["borradas"] == [] and len(quedan) == 10)
preparar_carpeta(4)
r = ap.rotar_backups()
caso("Con 4 copias no se borra ninguna y quedan en 600", r["borradas"] == [] and all(modo(TMP / n) == 0o600 for n in copias() if (TMP / n).is_file() and not (TMP / n).is_symlink()))
preparar_carpeta(0)
futuras = [bak(f"20991231-0000{i:02d}") for i in range(12)]
nueva = bak("20261211-120000")
r = ap.rotar_backups(nueva)
caso("La recién creada NUNCA se borra (aunque haya 12 «del futuro» más nuevas por nombre)", nueva.exists() and modo(nueva) == 0o600
     and len([n for n in copias() if n.startswith(".config.yaml.bak_panel_2099")]) == 10, str(r))

# =========================================================================== B. pipeline (Docker simulado)
print("B. Pipeline del aplicador con Docker SIMULADO")
REINICIOS = []
ap.docker_estado = lambda: {"estado": "running", "corriendo": True, "iniciado": f"t{len(REINICIOS)}", "reinicios": 0}
ap.docker_reiniciar = lambda: REINICIOS.append(1)
ap.verificar = lambda antes, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
sellos = preparar_carpeta(13)
otro = next(p for p in vad.PERFILES if p != (vad.leer_vad(yaml.safe_load(TEXTO))["perfil"] or "normal"))
res = ap.aplicar_vad(otro)
nueva = TMP / res.get("backup", "-")
caso("Guardado OK con 13 copias previas", res["ok"] and nueva.exists(), str(res)[:300])
caso("La copia nueva es 600 e igual al config anterior", modo(nueva) == 0o600 and nueva.read_text(encoding="utf-8") == TEXTO)
reales = [n for n in copias() if (TMP / n).is_file() and not (TMP / n).is_symlink()]
caso("Quedan 10 copias (la nueva + las 9 más recientes)", len(reales) == 10 and nueva.name in reales
     and sorted(reales)[0] == f".config.yaml.bak_panel_{sellos[4]}", str(reales))
caso("El paso 2 lo cuenta (600, 10 conservadas, 4 borradas)", "(600; se conservan 10 copias, borradas 4 antiguas)" in res["pasos"][1]["detalle"], res["pasos"][1]["detalle"])
caso("El config escrito conserva su modo 640", modo(TMP / ".config.yaml") == 0o640)
caso("Vecinos intactos tras el guardado", all((TMP / v).exists() or (TMP / v).is_symlink() for v in VECINOS))
antes = (TMP / ".config.yaml").read_text(encoding="utf-8")
ap.verificar = lambda a, t0: {"ok": False, "detalle": "no arrancó (simulado)", "errores": ["x"], "estado": ap.docker_estado()}
res = ap.aplicar_vad("normal" if otro != "normal" else "ruido")
caso("Fallo de verificación => rollback byte a byte desde la copia recién creada, que se conserva",
     res.get("rollback") and (TMP / ".config.yaml").read_text(encoding="utf-8") == antes and (TMP / res["backup"]).exists()
     and modo(TMP / res["backup"]) == 0o600)
caso("…y siguen siendo 10 copias", len([n for n in copias() if (TMP / n).is_file() and not (TMP / n).is_symlink()]) == 10)
ap.verificar = lambda a, t0: {"ok": True, "detalle": "arrancado (simulado)", "estado": ap.docker_estado()}
_rot = ap.rotar_backups
ap.rotar_backups = lambda *a, **k: (_ for _ in ()).throw(PermissionError("simulado"))
res = ap.aplicar_vad(otro)
caso("Si rotar falla, el guardado sigue y lo avisa", res["ok"] and "no se pudo rotar (PermissionError)" in res["pasos"][1]["detalle"]
     and modo(TMP / res["backup"]) == 0o600)
ap.rotar_backups = _rot
codigo = Path("/app/app/aplicador.py").read_text(encoding="utf-8")
caso("El aplicador solo borra copias y metadatos con el patrón exacto (3 unlink en rotar_backups + el de la memoria)",
     len(re.findall(r"\.unlink\(", codigo)) == 4 and "BAK_PANEL_RE.match(p.name)" in codigo and "historial.META_RE.match(m.name)" in codigo)
caso("Ningún reinicio real: todos simulados", len(REINICIOS) >= 3)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
