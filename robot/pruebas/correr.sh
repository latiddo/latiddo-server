#!/usr/bin/env bash
# Pruebas del lado del robot, en contenedores DESECHABLES con la imagen fijada en compose.yml. No tocan el robot.
#   sin_cerebro  proveedor de una instalación nueva                     (--network none)
#   limite       parche [limite] de openai.py (aviso ante un 429)       (--network none, proveedor simulado)
#   ota_musica   parche [ota-es] (GET de la URL OTA en español) y música apagada (musica_apagada)  (--network none)
#   sin_da       parches [sin-da] de openai.py (sin direct_answer ni ejemplos temporales) y [memfix] (la memoria no
#                guarda los ejemplos temporales)                       (--network none, proveedor simulado)
#   placa        parche [placa] de tts/base.py (texto de pantalla sin saltos ni markdown; la voz no cambia) y
#                mensajes de la placa con y sin «source»                (--network none)
#   oido         parche [oido] de asr/openai.py (idioma, tiempo máximo, caída a Vosk); necesita el modelo
#                Vosk (datos/modelos/vosk, lo descarga setup.sh, u otra carpeta con VOSK_DIR=...)
#   gemini       proveedor [oido-gemini] (asr/gemini.py, sobre el parche [oido]); servidor de Google falso; también Vosk
# Config: la plantilla rellenada con valores de prueba (nunca la de la instalación).
# Uso: bash robot/pruebas/correr.sh
set -u
T=$(cd "$(dirname "$0")" && pwd); R=$(cd "$T/../.." && pwd)
IMG=$(sed -n 's/^ *image: *\(ghcr\.io\/xinnan-tech\/[^ ]*\).*$/\1/p' "$R/compose.yml" | head -1)
O=/opt/xiaozhi-esp32-server
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
python3 -I - "$R/robot/plantillas/config.yaml.plantilla" "$TMP/config.yaml" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read()
t = t.replace("{{IP}}", "10.11.12.13").replace("{{TZ_OFFSET}}", "1").replace("{{PIPER_API_KEY}}", "prueba0piper0clave0de0ejemplo0000000")
t = t.replace("{{PUERTO_WS}}", "8000").replace("{{PUERTO_OTA}}", "8003")
assert "{{" not in t, "quedan marcadores sin rellenar en la plantilla"
open(sys.argv[2], "w", encoding="utf-8").write(t)
PY
chmod 644 "$TMP/config.yaml"
# originales de la imagen, para comparar con los parches
docker run --rm --entrypoint cat "$IMG" $O/core/providers/llm/openai/openai.py > "$TMP/openai.orig.py"
docker run --rm --entrypoint cat "$IMG" $O/core/providers/asr/openai.py > "$TMP/asr_openai.orig.py"
docker run --rm --entrypoint cat "$IMG" $O/core/api/ota_handler.py > "$TMP/ota_handler.orig.py"
docker run --rm --entrypoint cat "$IMG" $O/core/providers/tts/base.py > "$TMP/tts_base.orig.py"
mal=0
correr() {  # nombre, argumentos de docker run…, script
  local n=$1; shift
  local rc=0
  out=$(docker run --rm -w $O --entrypoint python "$@" 2>&1) || rc=1
  out=$(echo "$out" | sed -E 's/\b(gsk_|sk-|xai-)[A-Za-z0-9_-]{6,}/\1<clave>/g')
  echo "== $n: $(echo "$out" | tail -1)"; echo "$out" | grep -E '^ *FALLO' | head -5
  # las trazas del servidor HTTP falso (respuestas que el parche ya no espera) son normales: solo si falla
  [ $rc = 0 ] || { mal=1; echo "$out" | grep -A3 Traceback | tail -8; }
}
correr sin_cerebro --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" \
  -v "$R/robot/proveedores/sin_cerebro:$O/core/providers/llm/sin_cerebro:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_sin_cerebro.py
correr limite --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" \
  -v "$R/robot/parches/openai.py:/x/openai.py:ro" -v "$TMP/openai.orig.py:/x/openai.py.orig:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_limite.py
correr ota_musica --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" \
  -v "$R/robot/parches/ota_handler.py:$O/core/api/ota_handler.py:ro" -v "$TMP/ota_handler.orig.py:/x/ota_handler.py.orig:ro" \
  -v "$R/robot/plugins/musica_foco.py:$O/plugins_func/functions/musica_foco.py:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_ota_musica.py
correr sin_da --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" \
  -v "$R/robot/parches/openai.py:$O/core/providers/llm/openai/openai.py:ro" -v "$TMP/openai.orig.py:/x/openai.py.orig:ro" \
  -v "$R/robot/parches/mem_local_short.py:$O/core/providers/memory/mem_local_short/mem_local_short.py:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_sin_da.py
correr placa --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" \
  -v "$R/robot/parches/tts_base.py:$O/core/providers/tts/base.py:ro" -v "$TMP/tts_base.orig.py:/x/tts_base_antes.py:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_placa.py
V=${VOSK_DIR:-$R/datos/modelos/vosk}
if [ -d "$V/vosk-model-small-es-0.42" ]; then
  correr oido --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" -v "$V:$O/models/vosk:ro" -v "$R/panel/app/prueba_oido.wav:/frase.wav:ro" \
    -v "$R/robot/parches/asr_openai.py:/parche.py:ro" -v "$TMP/asr_openai.orig.py:/orig.py:ro" -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_oido.py
  correr gemini --network none -v "$TMP/config.yaml:$O/data/.config.yaml:ro" -v "$V:$O/models/vosk:ro" -v "$R/panel/app/prueba_oido.wav:/frase.wav:ro" \
    -v "$R/robot/parches/asr_openai.py:$O/core/providers/asr/openai.py:ro" -v "$R/robot/parches/asr_gemini.py:$O/core/providers/asr/gemini.py:ro" \
    -v "$T:/t:ro" "$IMG" -W ignore /t/prueba_gemini.py
else
  echo "== oido y gemini: SALTADAS (falta el modelo Vosk en $V; lo descarga setup.sh)"; mal=1
fi
exit $mal
