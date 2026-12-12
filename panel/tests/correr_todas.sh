#!/usr/bin/env bash
# Todas las baterías del panel en contenedores DESECHABLES (--network none). No tocan el robot ni nada en marcha.
# Config: una COPIA de la de tu instalación (datos/robot/.config.yaml) o, si aún no hay instalación (o con
# LATIDDO_PRUEBAS_PLANTILLA=1), de la plantilla rellenada con valores de prueba; base_prueba.py le añade lo mínimo
# para probar todas las tarjetas (cerebro con clave de prueba, música de prueba). Tu config no se toca.
# Uso: bash panel/tests/correr_todas.sh [imagen]   (por defecto latiddo-panel:local: docker compose build latiddo-panel)
set -u
IMG=${1:-latiddo-panel:local}
T=$(cd "$(dirname "$0")" && pwd); R=$(cd "$T/../.." && pwd)
D="$R/datos/robot"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
if [ "${LATIDDO_PRUEBAS_PLANTILLA:-}" = 1 ] || [ ! -f "$D/.config.yaml" ]; then
  python3 -I - "$R/robot/plantillas/config.yaml.plantilla" "$TMP/.config.yaml" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read()
t = t.replace("{{IP}}", "10.11.12.13").replace("{{TZ_OFFSET}}", "1").replace("{{PIPER_API_KEY}}", "prueba0piper0clave0de0ejemplo0000000")
t = t.replace("{{PUERTO_WS}}", "8000").replace("{{PUERTO_OTA}}", "8003")
assert "{{" not in t, "quedan marcadores sin rellenar en la plantilla"
open(sys.argv[2], "w", encoding="utf-8").write(t)
PY
  cp "$R/robot/parches/mem_local_short.py" "$TMP/"
  chmod 644 "$TMP/.config.yaml" "$TMP/mem_local_short.py"
  D=$TMP; echo "(config: plantilla con valores de prueba)"
else
  echo "(config: $D/.config.yaml, solo lectura)"
fi
# base de pruebas: copia con lo mínimo para probar todas las tarjetas (ver base_prueba.py); el original no se toca
mkdir -p "$TMP/base" && cp "$D/mem_local_short.py" "$TMP/base/" 2>/dev/null || cp "$R/robot/parches/mem_local_short.py" "$TMP/base/"
cp "$D/.config.yaml" "$TMP/base/origen.yaml"; chmod 755 "$TMP/base"; chmod 644 "$TMP/base/"*
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$TMP/base:/b" -v "$T:/tests:ro" -e PYTHONPATH=/app "$IMG" \
  python -W ignore /tests/base_prueba.py /b/origen.yaml /b/.config.yaml || { echo "✘ no se pudo preparar la base de pruebas"; exit 1; }
chmod 644 "$TMP/base/.config.yaml"; rm -f "$TMP/base/origen.yaml"; D=$TMP/base
GRUPO=$(stat -c %g "$D/.config.yaml")
mal=0
for t in prueba_cerebro prueba_local prueba_extensions prueba_memoria prueba_rediseno prueba_vad prueba_sharvard prueba_musica prueba_rotacion prueba_groq prueba_historial prueba_oido prueba_acerca prueba_quitar_clave prueba_conectar prueba_ollama prueba_clave_panel; do
  extra=""; [ $t = prueba_memoria ] && extra="-v $D/mem_local_short.py:/srv/xiaozhi-data/mem_local_short.py:ro"
  out=$(docker run --rm --network none --group-add "$GRUPO" -v "$D/.config.yaml:/srv/xiaozhi-data/.config.yaml:ro" $extra \
        -v "$T:/tests:ro" -e PYTHONPATH=/app "$IMG" python -W ignore /tests/$t.py 2>&1) || mal=1
  out=$(echo "$out" | sed -E 's/\b(gsk_|sk-|xai-|m0-)[A-Za-z0-9_-]{6,}/\1<clave>/g')  # nunca una clave en pantalla
  echo "== $t: $(echo "$out" | tail -1)"; echo "$out" | grep -E '^ *FALLO|Traceback' | head -5
done
exit $mal
