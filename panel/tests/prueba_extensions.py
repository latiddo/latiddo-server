"""Tarjeta Extensions: solo lectura, estado leido del config (actual y simulado tras la limpieza). La Musica (Focus)
tiene su propia tarjeta (prueba_musica.py); aqui solo una fila que la enlaza."""
import copy, os, re, sys, yaml
os.environ.setdefault("LATIDDO_USUARIO", "u")
import app.main as web

CFG = yaml.safe_load(open("/srv/xiaozhi-data/.config.yaml", encoding="utf-8"))
FALLOS, N = [], 0
def caso(n, c):
    global N; N += 1
    if not c: FALLOS.append(n)
    print(("  ok   " if c else "  FALLO ") + n)

import app.musica as mu
act = web.tarjeta_extensions(web.build_summary(CFG), mu.leer_musica(CFG))
for t in ("Tiempo", "Búsqueda web", "Home Assistant", "Música (Focus)", "Open-Meteo", "self.web.search", "self.home", "Tavily", "ver tarjeta Música", "#sec-musica"):
    caso(f"contiene «{t}»", t in act)
caso("sin toggles ni formularios", "<input" not in act and "<button" not in act and "<form" not in act and "<select" not in act)
caso("sin la música (None): fila «no instalada» que sigue enlazando", "no instalada" in web.tarjeta_extensions(web.build_summary(CFG))
     and "#sec-musica" in web.tarjeta_extensions(web.build_summary(CFG)))
limpio = copy.deepcopy(CFG)
fc = limpio["Intent"]["function_call"]
fc["functions"] = [f for f in fc["functions"] if f not in ("web_search", "play_music", "get_news_from_newsnow")]
for b in ("web_search", "play_music", "get_news_from_newsnow"):
    limpio["plugins"].pop(b, None)
desp = web.tarjeta_extensions(web.build_summary(limpio))
caso("tras limpiar: sin «Restos de serie»", "Restos de serie" not in desp and "se quitará" not in desp)
caso("tras limpiar: lista las funciones que quedan", ", ".join(fc["functions"]) in desp)
caso("tras limpiar: el resumen no falla sin plugins.web_search", web.build_summary(limpio)["busqueda_web"] is None)
print(f"RESULTADO: {N-len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else "")); sys.exit(1 if FALLOS else 0)
