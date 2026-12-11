#!/bin/sh
# Instala (o regenera) las dos voces sharvard del panel en el VOLUMEN de voces de piper-tts:
#   es_ES-sharvard-medium       = «Sharvard · voz 1 · hombre» (hablante 0; Piper la descarga sola)
#   es_ES-sharvard-medium-voz2  = «Sharvard · voz 2 · mujer»  (hablante 1; NO se descarga: la crea este script)
#
# Las voces viven en ../piper/voces (montado en /data de piper-tts por compose.yml), así que
# sobreviven a recrear o actualizar el contenedor. Este script solo hace falta si se borra esa carpeta, si se
# monta otra nueva o para rehacer la voz 2.
#
# No reinicia nada (Piper lee los ficheros en cada petición) y no toca el robot ni el panel.
# Necesita internet en el host si falta la voz base (Hugging Face) y para instalar `onnx` (PyPI) en un
# contenedor desechable. Uso:  sh herramientas/piper_voz2.sh            (si ya está instalada, solo la comprueba)
#                              sh herramientas/piper_voz2.sh --forzar   (la vuelve a generar)
set -eu

C=piper-tts
IMG=kamilkrawiec/piper-openai-tts@sha256:f9d00223572bee9569fb90a327b98863263cdb09a8d2438048a9184ed3113637
BASE=es_ES-sharvard-medium
ALIAS=es_ES-sharvard-medium-voz2
HABLANTE=1
ONNX_VER=1.23.2
DIR=$(cd "$(dirname "$0")" && pwd)
VOCES=$(cd "$DIR/../piper/voces" && pwd)
FORZAR=0
[ "${1:-}" = "--forzar" ] && FORZAR=1

# El contenedor en marcha debe tener ESTA carpeta en /data (si no, se escribiría donde no la ve Piper).
MONTADO=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$C")
if [ "$MONTADO" != "$VOCES" ]; then
  echo "piper-tts no tiene $VOCES montado en /data (tiene: '${MONTADO:-nada}'). Arráncalo con: docker compose up -d piper-tts" >&2
  exit 1
fi

comprobar() {
  # Sintetiza por la API de Piper DENTRO del contenedor (la clave no sale de él), como lo haría el
  # robot (solo `voice`), y mide el tono: hablante 1 = mujer (~215 Hz), hablante 0 = hombre (~130 Hz).
  docker exec -i "$C" python -I - "$ALIAS" <<'PY'
import io, os, sys, wave, requests, numpy as np
voz = sys.argv[1]
cab = {"Authorization": "Bearer " + os.environ["API_KEY"]}
v = requests.get("http://127.0.0.1:5000/v1/audio/voices", headers=cab, timeout=10).json()
if voz not in {x["id"] for x in v["voices"]}:
    sys.exit(f"{voz} no aparece en /v1/audio/voices")
r = requests.post("http://127.0.0.1:5000/v1/audio/speech", headers=cab, timeout=120, json={
    "model": "tts-1", "voice": voz, "response_format": "wav", "speed": 1.0,
    "input": "Hola, soy Latido. ¿Te gusta cómo sueno con esta voz?"})
if r.status_code != 200:
    sys.exit(f"Piper respondió {r.status_code}")
w = wave.open(io.BytesIO(r.content)); sr = w.getframerate()
x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float)
n, f0 = int(0.04 * sr), []
for i in range(0, len(x) - n, int(0.01 * sr)):
    fr = x[i:i + n] * np.hanning(n)
    if np.sqrt(np.mean(fr ** 2)) < 500: continue
    ac = np.correlate(fr, fr, "full")[n - 1:]; lo, hi = sr // 400, sr // 70
    k = lo + int(np.argmax(ac[lo:hi]))
    if ac[k] > 0.4 * ac[0]: f0.append(sr / k)
tono = float(np.median(f0))
print(f"{voz}: {len(x) / sr:.1f} s de audio, tono medio {tono:.0f} Hz")
if tono < 165:
    sys.exit("El tono es de voz masculina: el alias no ha fijado el hablante 1.")
PY
}

if [ "$FORZAR" = 0 ] && docker exec "$C" test -f "/data/$ALIAS.onnx" -a -f "/data/$ALIAS.onnx.json"; then
  echo "La voz 2 ya está instalada en $VOCES; compruebo que funciona (--forzar para regenerarla)."
  comprobar
  exit 0
fi

echo "1/3 Voz base $BASE en el volumen (Piper la descarga si falta)…"
docker exec "$C" python -c "import server, sys; sys.exit(0 if server.download_voice_if_missing('$BASE') else 1)"

echo "2/3 Creando el alias (hablante $HABLANTE fijo) en un contenedor desechable, sobre el volumen…"
# Se genera en la subcarpeta .tmp-voz2 (Piper solo mira *.onnx de /data, no subcarpetas) y se publica con
# mv dentro del mismo disco: primero el .json, luego el .onnx (Piper solo lista voces con los dos).
docker run --rm -v "$VOCES:/v" -v "$DIR/alias_hablante.py:/s/alias_hablante.py:ro" --entrypoint sh "$IMG" -c "
  set -e
  mkdir -p /v/.tmp-voz2
  limpiar() { rm -f /v/.tmp-voz2/$ALIAS.onnx /v/.tmp-voz2/$ALIAS.onnx.json; rmdir /v/.tmp-voz2 2>/dev/null || true; }
  trap limpiar EXIT
  pip install -q --no-cache-dir --disable-pip-version-check --root-user-action=ignore onnx==$ONNX_VER
  python -I /s/alias_hablante.py /v/$BASE /v/.tmp-voz2/$ALIAS $HABLANTE
  chown 0:0 /v/.tmp-voz2/$ALIAS.onnx /v/.tmp-voz2/$ALIAS.onnx.json
  chmod 600 /v/.tmp-voz2/$ALIAS.onnx /v/.tmp-voz2/$ALIAS.onnx.json
  mv -f /v/.tmp-voz2/$ALIAS.onnx.json /v/$ALIAS.onnx.json
  mv -f /v/.tmp-voz2/$ALIAS.onnx /v/$ALIAS.onnx
"

echo "3/3 Comprobando por la API de Piper (sin reiniciar)…"
comprobar
echo "Listo: $ALIAS instalada en $VOCES."
