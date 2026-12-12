"""Pruebas de «Cambiar contraseña» del panel (mejora 20, 12/12/2026). Contenedor DESECHABLE con la imagen nueva:
  - carpeta de datos TEMPORAL (no se toca la de producción ni el config real, que solo se copia)
  - la web habla con el aplicador en memoria (ASGI); Docker no se usa
Comprueba además que ni la contraseña ni su huella salen en ninguna respuesta ni en el historial.
"""

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import httpx

REAL = Path("/srv/xiaozhi-data/.config.yaml")
TMP = Path(tempfile.mkdtemp())
CONF = TMP / ".config.yaml"
shutil.copy2(REAL, CONF)
os.chmod(CONF, 0o640)
ACTUAL = "clave-de-env-1"  # la de .env (setup.sh); 1000 iteraciones para ir rápido
sal = "11" * 16
os.environ.update({"LATIDDO_DATA": str(TMP), "LATIDDO_CONFIG": str(CONF), "LATIDDO_TOKEN_APLICADOR": "tok-prueba",
                   "LATIDDO_USUARIO": "latiddo", "LATIDDO_APLICADOR_URL": "http://aplicador",
                   "LATIDDO_CLAVE_HASH": f"pbkdf2_sha256:1000:{sal}:" + hashlib.pbkdf2_hmac("sha256", ACTUAL.encode(), bytes.fromhex(sal), 1000).hex()})

from app import clave_panel as cp  # noqa: E402
from app import historial as hi  # noqa: E402

FALLOS, N = [], 0
SECRETOS = []  # contraseñas y huellas usadas: nunca deben salir


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    d = str(detalle)
    for x in SECRETOS:
        d = d.replace(x, "<secreto>")
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {d[:300]}" if detalle and not cond else ""))


def limpio(texto):
    return not any(x in texto for x in SECRETOS)


def modo(p):
    return p.stat().st_mode & 0o777


# =========================================================================== A. funciones puras
print("A. Validación, aviso de común y huella (puras)")
caso("No coinciden", "no coinciden" in (cp.validar("abcdefghijk1", "abcdefghijk2", "x") or ""))
caso("Menos de 10 caracteres", "al menos 10" in (cp.validar("abc123xyz", "abc123xyz", "x") or ""))
caso("Exactamente 10 vale", cp.validar("k7#pq2vz9m", "k7#pq2vz9m", "x") is None)
caso("Más de 128 no", "como mucho 128" in (cp.validar("a" * 129, "a" * 129, "x") or ""))
caso("Con «ñ» o tilde no (los navegadores la envían mal)", "tildes" in (cp.validar("montañaazul7", "montañaazul7", "x") or "")
     and "tildes" in (cp.validar("camión-azul-7", "camión-azul-7", "x") or ""))
caso("Espacio al principio o al final no; en medio sí", "espacio" in (cp.validar(" caballo-azul7", " caballo-azul7", "x") or "")
     and cp.validar("caballo azul siete", "caballo azul siete", "x") is None)
caso("Igual que la actual no", "igual que la actual" in (cp.validar("misma-clave-77", "misma-clave-77", "misma-clave-77") or ""))
caso("Tipos raros => mal formada", cp.validar(None, "a", "b") == "Petición mal formada.")
caso("El mensaje nunca repite la contraseña", all("zz-secreta-99" not in (cp.validar(n, r, a) or "") for n, r, a in
                                                  [("zz-secreta-99", "zz-secreta-98", "x"), ("zz-secreta-99", "zz-secreta-99", "zz-secreta-99")]))
comunes = ["1234567890", "qwertyuiop", "Password123", "Latiddo2026!", "latiddo1234", "Contrasena123", "contraseña-1",
           "aaaaaaaaaaaa", "ababababab", "abcdefghijk", "9876543210", "1q2w3e4r5t6y", "latiddolatiddo", "Pepito2026!!"]
caso("Comunes => aviso", all(cp.es_comun(c, "pepito") for c in comunes), [c for c in comunes if not cp.es_comun(c, "pepito")])
buenas = ["caballo azul bateria grapa", "k7#pq2vz9m", "Tren-Lento-Bajo-Lluvia", "mi robot canta 3 tangos"]
caso("Buenas => sin aviso", not any(cp.es_comun(c, "pepito") for c in buenas), [c for c in buenas if cp.es_comun(c, "pepito")])
caso("El usuario solo cuenta si tiene 3 letras o más", not cp.es_comun("ab12345678x", "ab"))
h = cp.huella("k7#pq2vz9m", sal=bytes(range(16)))
# lo mismo que hash_clave() de setup.sh, con la sal fija
ref = "pbkdf2_sha256:300000:" + bytes(range(16)).hex() + ":" + hashlib.pbkdf2_hmac("sha256", b"k7#pq2vz9m", bytes(range(16)), 300000).hex()
caso("Huella idéntica a la de setup.sh (pbkdf2_sha256:300000:sal16:hash)", h == ref)
caso("Sal aleatoria de 16 bytes en cada huella", cp.huella("x") != cp.huella("x") and len(cp.huella("x").split(":")[2]) == 32)
caso("huella_valida: la nuestra sí", cp.huella_valida(h))
caso("huella_valida: rechaza 1000 iteraciones, mayúsculas, campos de más y basura",
     not any(cp.huella_valida(x) for x in [os.environ["LATIDDO_CLAVE_HASH"], h.upper(), h + ":x", "hola", None, 5, h.replace("pbkdf2", "md5")]))
caso("comprobar(): buena sí, mala no, huella rota no", cp.comprobar("k7#pq2vz9m", h) and not cp.comprobar("otra", h) and not cp.comprobar("x", "roto"))

# =========================================================================== B. aplicador
print("B. Aplicador: archivo .clave_panel y evento del historial")
import app.aplicador as ap  # noqa: E402

archivo = TMP / cp.ARCHIVO
r = ap.cambiar_clave_panel("no-es-una-huella")
caso("Huella no válida => no escribe nada", not r["ok"] and not archivo.exists() and not hi.eventos(TMP))
h1 = cp.huella("primera-nueva-77")
SECRETOS += ["primera-nueva-77", h1, h1.split(":")[3]]
r = ap.cambiar_clave_panel(h1)
caso("Huella válida => ok", r["ok"] and r["historial"], r)
caso("…archivo .clave_panel con la huella, 640", archivo.read_text().strip() == h1 and modo(archivo) == 0o640)
caso("…sin restos .tmp", not any(p.name.endswith(".tmp") for p in TMP.iterdir()))
ev = hi.eventos(TMP)
caso("…un evento «clave_panel», 600", len(ev) == 1 and ev[0]["tipo"] == "clave_panel" and modo(ev[0]["ruta"]) == 0o600)
caso("…el evento no lleva la huella", limpio(ev[0]["ruta"].read_text()))
caso("…la respuesta tampoco", limpio(json.dumps(r)))
caso("….config.yaml intacto", CONF.read_text() == REAL.read_text())
enlace = TMP / "otro"
enlace.write_text("x")
archivo.unlink()
archivo.symlink_to(enlace)
r = ap.cambiar_clave_panel(cp.huella("x"))
caso("Si .clave_panel es un enlace => no escribe", not r["ok"] and enlace.read_text() == "x")
archivo.unlink()
enlace.unlink()
for f in TMP.glob(".panel_evento_*"):
    f.unlink()
base = datetime.datetime(2026, 12, 1, 9, 0, 0)
for i in range(12):
    hi.escribir_evento(TMP, "clave_panel", ahora=base + datetime.timedelta(hours=i))
hi.escribir_evento(TMP, "clave_panel", ahora=base + datetime.timedelta(hours=11))  # mismo segundo que el último
ev = hi.eventos(TMP)
caso("Rotación: se quedan los 10 eventos más recientes", len(ev) == 10 and ev[0]["fecha"] == base + datetime.timedelta(hours=11) and ev[0]["n"] == 2
     and ev[-1]["fecha"] == base + datetime.timedelta(hours=3), [(e["fecha"], e["n"]) for e in ev])
try:
    hi.escribir_evento(TMP, "texto libre")
    caso("Tipo de evento fuera de la lista => error", False)
except ValueError:
    caso("Tipo de evento fuera de la lista => error", True)
(TMP / ".panel_evento_20261201-080000.json").write_text('{"tipo": "otro"}')
(TMP / ".panel_evento_20261201-070000.json").write_text("roto")
caso("Eventos con tipo desconocido o rotos se ignoran", len(hi.eventos(TMP)) == 10)
time.sleep(1.05)
copia = TMP / f".config.yaml.bak_panel_{datetime.datetime.now():%Y%m%d-%H%M%S}"
shutil.copy2(CONF, copia)
lista = hi.listar(TMP, CONF, ahora=datetime.datetime(2026, 12, 12, 12, 0))
caso("listar(): copia + eventos, del más reciente al más antiguo", [e["evento"] for e in lista[:2]] == [False, True]
     and [e["fecha_iso"] for e in lista] == sorted((e["fecha_iso"] for e in lista), reverse=True), [(e["fecha_iso"], e["evento"]) for e in lista[:3]])
e = next(x for x in lista if x["evento"])
caso("…evento: «Contraseña del panel cambiada», sin copia ni versión actual", e["tarjeta"] == "Contraseña del panel cambiada" and e["copia"] == ""
     and not e["es_actual"] and e["resumen"] == ["Contraseña del panel cambiada"])
caso("…mismas claves en copias y eventos", all(set(x) == set(lista[0]) for x in lista))
copia.unlink()
for f in TMP.glob(".panel_evento_*"):
    f.unlink()
caso("La rotación de copias del aplicador no borra eventos", (hi.escribir_evento(TMP, "clave_panel"), ap.rotar_backups(), len(hi.eventos(TMP)))[2] == 1)
for f in TMP.glob(".panel_evento_*"):
    f.unlink()

# =========================================================================== C. web
print("C. Web: /api/clave-panel de punta a punta (aplicador en memoria)")
from fastapi.testclient import TestClient  # noqa: E402
import app.main as web  # noqa: E402

web.piper_voces_instaladas = lambda cfg, timeout=3: set()
web.hardware = lambda: {"gpu": False, "detalle": "prueba"}
web.estado_aplicador_memoria = lambda timeout=3: {"parche_montado": True, "conexion": None}
web.estado_aplicador_musica = lambda timeout=3: {"plugin_montado": True, "tts_montado": True}
_orig = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.ASGITransport(app=ap.app), **kw)
cw = TestClient(web.app)


def aut(clave, usuario="latiddo"):
    return {"Authorization": "Basic " + base64.b64encode(f"{usuario}:{clave}".encode()).decode()}


def post(cuerpo, clave=ACTUAL, **cab):
    return cw.post("/api/clave-panel", headers={**aut(clave), "Content-Type": "application/json", **cab}, content=json.dumps(cuerpo))


html = cw.get("/", headers=aut(ACTUAL)).text
ini = html.index('<details class="avanzado')
av = html[ini:html.index("</details>", ini)]
caso("Tarjeta «Cambiar contraseña» en Avanzado, tras el historial", re.findall(r'id="(sec-[a-z]+)"', av)[2:4] == ["sec-historial", "sec-clave"])
sec = av[av.index('id="sec-clave"'):av.index('id="sec-local"')]
caso("…pide la actual y la nueva dos veces (autocomplete correcto)", 'id="cl-actual" autocomplete="current-password"' in sec
     and sec.count('autocomplete="new-password"') == 2 and 'minlength="10"' in sec)
caso("…muestra el usuario, que no cambia", '<b class="mono">latiddo</b> (no cambia)' in sec)
caso("…explica el plan B setup.sh --nueva-clave-panel", "bash setup.sh --nueva-clave-panel" in sec)
caso("…botón normal, no coral (el coral es solo «Guardar y aplicar»)", 'class="aplicar"' not in sec and 'id="cl-cambiar"' in sec)
caso("…el HTML no lleva ninguna huella", "pbkdf2_sha256" not in html)
caso("JS: confirmación si es común y recarga para volver a entrar", "confirmar_comun" in html and "location.reload()" in html)
caso("Resumen de Avanzado nombra la contraseña", "historial, contraseña, local" in av)

caso("Sin autenticar => 401", cw.post("/api/clave-panel", headers={"Content-Type": "application/json"}, content="{}").status_code == 401)
caso("CSRF: Origin ajeno => 403", post({"actual": ACTUAL, "nueva": "x" * 12, "repetir": "x" * 12}, Origin="http://evil.example").status_code == 403)
caso("Sin JSON => 415", cw.post("/api/clave-panel", headers={**aut(ACTUAL), "Content-Type": "text/plain"}, content="x").status_code == 415)
for malo in [[], {"actual": 1, "nueva": "a", "repetir": "a"}, {"actual": "a", "nueva": "a" * 2000, "repetir": "a"},
             {"actual": "a", "nueva": "b", "repetir": "b", "confirmar_comun": "si"}]:
    caso(f"Mal formada {str(malo)[:40]} => 400", post(malo).status_code == 400)
t0 = time.monotonic()
r = post({"actual": "no-es-esta", "nueva": "caballo azul bateria", "repetir": "caballo azul bateria"})
caso("Actual incorrecta => no cambia, campo «actual», con freno de 1 s", r.status_code == 200 and not r.json()["ok"]
     and r.json()["campo"] == "actual" and not archivo.exists() and time.monotonic() - t0 >= 1)
r = post({"actual": ACTUAL, "nueva": "caballo azul bateria", "repetir": "caballo azul baterIa"})
caso("No coinciden => no cambia", not r.json()["ok"] and "no coinciden" in r.json()["error"] and not archivo.exists())
r = post({"actual": ACTUAL, "nueva": "corta-123", "repetir": "corta-123"})
caso("Corta => no cambia", not r.json()["ok"] and "al menos 10" in r.json()["error"] and not archivo.exists())
r = post({"actual": ACTUAL, "nueva": "Latiddo2026!", "repetir": "Latiddo2026!"})
caso("Común sin confirmar => aviso y no cambia", not r.json()["ok"] and r.json()["comun"] and "común" in r.json()["aviso"] and not archivo.exists())
NUEVA = "caballo azul bateria"
SECRETOS += [ACTUAL, NUEVA, "Latiddo2026!"]
r = post({"actual": ACTUAL, "nueva": NUEVA, "repetir": NUEVA})
caso("Correcta => ok", r.status_code == 200 and r.json()["ok"] and r.json()["historial"], r.text)
caso("…respuesta sin la contraseña ni la huella", limpio(r.text) and "pbkdf2" not in r.text)
h = archivo.read_text().strip()
SECRETOS += [h, h.split(":")[3]]
caso("….clave_panel 640 con una huella de 300000 iteraciones que vale para la nueva", modo(archivo) == 0o640 and cp.huella_valida(h)
     and h.split(":")[1] == "300000" and cp.comprobar(NUEVA, h))
caso("…la vieja ya no entra (401)", cw.get("/", headers=aut(ACTUAL)).status_code == 401)
caso("…la nueva entra (200), sin reiniciar nada", cw.get("/", headers=aut(NUEVA)).status_code == 200)
caso("…el usuario sigue siendo el mismo", cw.get("/", headers=aut(NUEVA, "otro")).status_code == 401)
d = cw.get("/api/historial", headers=aut(NUEVA)).json()
ev = [e for e in d["entradas"] if e.get("evento")]
caso("…historial: «Contraseña del panel cambiada», sin botón (sin copia)", len(ev) == 1 and ev[0]["tarjeta"] == "Contraseña del panel cambiada"
     and ev[0]["copia"] == "" and d["entradas"][0]["evento"])
caso("…historial sin la contraseña ni la huella", limpio(json.dumps(d, ensure_ascii=False)))
caso("…el aplicador no ha tocado .config.yaml", CONF.read_text() == REAL.read_text())
r = post({"actual": NUEVA, "nueva": "Latiddo2026!", "repetir": "Latiddo2026!", "confirmar_comun": True}, clave=NUEVA)
caso("Común confirmada => ok", r.json()["ok"] and cp.comprobar("Latiddo2026!", archivo.read_text().strip()))
caso("Dos cambios => dos eventos", len(hi.eventos(TMP)) == 2)
archivo.write_text("basura\n")
caso("Archivo roto => vuelve a valer la de .env (nadie se queda fuera)", cw.get("/", headers=aut(ACTUAL)).status_code == 200
     and cw.get("/", headers=aut("Latiddo2026!")).status_code == 401)
archivo.write_text(cp.huella(NUEVA) + "\n")
caso("Archivo válido otra vez => manda él", cw.get("/", headers=aut(NUEVA)).status_code == 200 and cw.get("/", headers=aut(ACTUAL)).status_code == 401)
archivo.unlink()
caso("Sin archivo (lo que hace setup.sh --nueva-clave-panel) => la de .env", cw.get("/", headers=aut(ACTUAL)).status_code == 200
     and cw.get("/", headers=aut(NUEVA)).status_code == 401)
cap = TestClient(ap.app)
caso("Aplicador sin token => 403", cap.post("/clave-panel", json={"huella": cp.huella("zz-sin-token")}).status_code == 403 and not archivo.exists())
r = cap.post("/clave-panel", headers={"X-Latiddo-Token": "tok-prueba"}, json={"huella": 5, "zz": "eco-secreto-1234"})
caso("Aplicador: petición inválida => 422 sin repetir lo enviado", r.status_code == 422 and "eco-secreto-1234" not in r.text)
httpx.AsyncClient = lambda **kw: _orig(transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("x"))), **kw)
r = post({"actual": ACTUAL, "nueva": "otra-buena-de-verdad", "repetir": "otra-buena-de-verdad"})
caso("Aplicador caído => 503 y no cambia", r.status_code == 503 and not r.json()["ok"] and not archivo.exists())
httpx.AsyncClient = _orig

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
