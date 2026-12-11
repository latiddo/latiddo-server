#!/usr/bin/env bash
# Latiddo · instalación del servidor (Ubuntu y derivados, p. ej. Linux Mint).
#
# Uso:  bash setup.sh                     instala o completa lo que falte (se puede repetir sin miedo)
#       bash setup.sh --nueva-clave-panel genera otra contraseña del panel (y reinicia el panel)
#
# Qué hace: comprueba el equipo (no instala Docker: si falta, explica cómo), descarga el oído local (Vosk),
# genera .env con claves aleatorias, crea datos/robot/.config.yaml desde la plantilla, instala los parches,
# construye el panel EN LOCAL, arranca los 4 contenedores y prepara la voz.
# Qué NO hace nunca: sobrescribir un .env o un .config.yaml que ya existan, ni subir nada a ningún sitio.
set -euo pipefail

RAIZ=$(cd "$(dirname "$0")" && pwd)
cd "$RAIZ"

VOSK_ZIP_URL="https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
VOSK_ZIP_SHA256="09b239888f633ef2f0b4e09736e3d9936acfd810bc65d53fad45261762c6511f"
VOSK_DIR="datos/modelos/vosk/vosk-model-small-es-0.42"
PUERTOS="8000 8001 8003 8090"
DISCO_MIN_MB=2048

ok()    { printf '  \033[32m✔\033[0m %s\n' "$*"; }
info()  { printf '  · %s\n' "$*"; }
aviso() { printf '  \033[33m!\033[0m %s\n' "$*"; }
para()  { printf '\n  \033[31m✘ %s\033[0m\n' "$1"; shift; for l in "$@"; do printf '    %s\n' "$l"; done; echo; exit 1; }
paso()  { printf '\n\033[1m%s\033[0m\n' "$*"; }

aleatorio() { python3 -I -c "import secrets; print(secrets.token_hex($1))"; }

hash_clave() {  # pbkdf2_sha256:iteraciones:sal_hex:hash_hex (lo que espera el panel); la clave llega por stdin
  python3 -I -c '
import hashlib, secrets, sys
clave = sys.stdin.readline().rstrip("\n").encode()
sal, it = secrets.token_bytes(16), 300000
print(f"pbkdf2_sha256:{it}:{sal.hex()}:" + hashlib.pbkdf2_hmac("sha256", clave, sal, it).hex())'
}

nueva_clave_panel() {
  local clave
  clave=$(python3 -I -c "import secrets; print(secrets.token_urlsafe(12))")
  printf '%s\n' "$clave" | hash_clave
  printf '%s\n' "$clave" >&3
}

# --------------------------------------------------------------------------------------------- 0. opción suelta
if [ "${1:-}" = "--nueva-clave-panel" ]; then
  [ -f .env ] || para "No hay .env: ejecuta primero  bash setup.sh"
  exec 3>"$RAIZ/.clave-panel.tmp"; chmod 600 "$RAIZ/.clave-panel.tmp"
  H=$(nueva_clave_panel); exec 3>&-
  python3 -I - "$H" <<'PY'
import sys, pathlib
p = pathlib.Path(".env"); h = sys.argv[1]
lineas = [("LATIDDO_CLAVE_HASH=" + h) if l.startswith("LATIDDO_CLAVE_HASH=") else l for l in p.read_text().splitlines()]
p.write_text("\n".join(lineas) + "\n")
PY
  docker compose up -d --no-deps --force-recreate latiddo-panel >/dev/null
  echo; echo "Nueva contraseña del panel (usuario: $(sed -n 's/^LATIDDO_USUARIO=//p' .env)):"
  echo "    $(cat "$RAIZ/.clave-panel.tmp")"; rm -f "$RAIZ/.clave-panel.tmp"
  echo "Apúntala: no se guarda en ningún sitio (solo su huella en .env)."; exit 0
fi

# --------------------------------------------------------------------------------------------- 1. comprobaciones
paso "1/8 Comprobando el equipo"
if [ -r /etc/os-release ]; then
  . /etc/os-release
  if [ "${ID:-}" = ubuntu ] || echo " ${ID_LIKE:-} " | grep -q " ubuntu "; then ok "Sistema: ${PRETTY_NAME:-$ID}"
  else aviso "Sistema: ${PRETTY_NAME:-desconocido}. Solo se ha probado en Ubuntu y derivados (Linux Mint); sigo igualmente."; fi
fi
[ "$(id -u)" -ne 0 ] || para "No ejecutes setup.sh como root (ni con sudo)." "Hazlo con tu usuario normal, que debe estar en el grupo docker."
command -v python3 >/dev/null || para "Falta python3." "Instálalo con:  sudo apt install python3"
command -v curl >/dev/null || para "Falta curl." "Instálalo con:  sudo apt install curl"
command -v docker >/dev/null || para "Docker no está instalado." \
  "Instálalo siguiendo la guía oficial (Docker Engine para Ubuntu):" \
  "  https://docs.docker.com/engine/install/ubuntu/" \
  "En Linux Mint usa el código de Ubuntu en que se basa (UBUNTU_CODENAME de /etc/os-release)." \
  "Después:  sudo usermod -aG docker \$USER   y cierra la sesión y vuelve a entrar."
docker compose version >/dev/null 2>&1 || para "Falta Docker Compose v2 (el comando «docker compose»)." \
  "Se instala con el paquete docker-compose-plugin de la guía oficial de Docker."
docker info >/dev/null 2>&1 || para "Tu usuario no puede usar Docker." \
  "Añádelo al grupo docker:  sudo usermod -aG docker \$USER" "y cierra la sesión y vuelve a entrar (o reinicia)."
ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null) y $(docker compose version --short 2>/dev/null | sed 's/^/Compose /')"

NUESTROS=$(docker ps --format '{{.Names}}' | grep -xE 'xiaozhi-esp32-server|piper-tts|latiddo-panel|latiddo-aplicador' || true)
for p in $PUERTOS; do
  if ss -ltnH "( sport = :$p )" 2>/dev/null | grep -q .; then
    [ -n "$NUESTROS" ] || para "El puerto $p ya está en uso por otro programa." "Latiddo necesita libres: $PUERTOS" \
      "Mira cuál es con:  sudo ss -ltnp 'sport = :$p'"
  fi
done
ok "Puertos $PUERTOS libres (o ya son de Latiddo)"
LIBRE_MB=$(df -Pm "$RAIZ" | awk 'NR==2{print $4}')
[ "$LIBRE_MB" -ge "$DISCO_MIN_MB" ] || para "Poco disco: ${LIBRE_MB} MB libres y hacen falta unos ${DISCO_MIN_MB} MB."
ok "Disco: ${LIBRE_MB} MB libres"

# --------------------------------------------------------------------------------------------- 2. datos del equipo
paso "2/8 Datos del equipo"
IP=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
[ -n "$IP" ] || para "No encuentro la IP de este equipo en la red local." "¿Está conectado a la red?"
ok "IP en la red local: $IP"
TZ_NOMBRE=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo Europe/Madrid)
TZ_OFFSET=$(python3 -I -c "import time; o=-(time.altzone if time.daylight and time.localtime().tm_isdst else time.timezone)//3600; print(o)")
SIGNO=""; [ "$TZ_OFFSET" -ge 0 ] && SIGNO="+"
ok "Zona horaria: $TZ_NOMBRE (UTC$SIGNO$TZ_OFFSET)"
RAM_MB=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
NUCLEOS=$(nproc)
AVX2=$(grep -qw avx2 /proc/cpuinfo && echo sí || echo no)
GPU=$(ls /dev/nvidia0 >/dev/null 2>&1 && echo sí || echo no)
ok "Equipo: ${NUCLEOS} núcleos, ${RAM_MB} MB de RAM, AVX2: $AVX2, GPU NVIDIA: $GPU"
[ "$RAM_MB" -ge 2000 ] || aviso "Con menos de 2 GB de RAM el robot puede ir justo."

# --------------------------------------------------------------------------------------------- 3. Vosk
paso "3/8 Oído local (Vosk, modelo pequeño en español)"
if [ -f "$VOSK_DIR/am/final.mdl" ]; then ok "Ya estaba en $VOSK_DIR"
else
  mkdir -p datos/modelos/vosk
  TMPZIP=$(mktemp -d)
  info "Descargando (unos 40 MB)…"
  curl -fL --retry 3 -o "$TMPZIP/vosk.zip" "$VOSK_ZIP_URL" || para "No se pudo descargar el modelo de Vosk." "Comprueba la conexión a internet."
  echo "$VOSK_ZIP_SHA256  $TMPZIP/vosk.zip" | sha256sum -c --status || { rm -rf "$TMPZIP"; para "La descarga de Vosk no coincide con la huella esperada (sha256)." "No se usa. Vuelve a intentarlo más tarde."; }
  python3 -I -m zipfile -e "$TMPZIP/vosk.zip" datos/modelos/vosk/
  rm -rf "$TMPZIP"
  [ -f "$VOSK_DIR/am/final.mdl" ] || para "El modelo de Vosk no tiene la forma esperada."
  ok "Instalado en $VOSK_DIR (huella comprobada)"
fi

# --------------------------------------------------------------------------------------------- 4. .env
paso "4/8 Claves locales (.env)"
umask 077
CLAVE_NUEVA=""
if [ -f .env ]; then ok ".env ya existe: no se toca"
else
  exec 3>"$RAIZ/.clave-panel.tmp"
  H=$(nueva_clave_panel); exec 3>&-
  CLAVE_NUEVA=$(cat "$RAIZ/.clave-panel.tmp"); rm -f "$RAIZ/.clave-panel.tmp"
  DOCKER_GID=$(getent group docker | cut -d: -f3)
  [ -n "$DOCKER_GID" ] || para "No existe el grupo docker en este equipo."
  cat > .env <<EOF
# Latiddo: secretos locales (generados por setup.sh). Permisos 600. NUNCA lo subas a ningún sitio.
LATIDDO_USUARIO=latiddo
LATIDDO_CLAVE_HASH=$H
LATIDDO_TOKEN_APLICADOR=$(aleatorio 24)
PIPER_API_KEY=$(aleatorio 24)
LATIDDO_UID=$(id -u)
LATIDDO_GID=$(id -g)
DOCKER_GID=$DOCKER_GID
TZ=$TZ_NOMBRE
EOF
  chmod 600 .env
  ok ".env creado (600) con claves aleatorias"
fi
umask 022
PIPER_API_KEY=$(sed -n 's/^PIPER_API_KEY=//p' .env)
[ -n "$PIPER_API_KEY" ] || para ".env no tiene PIPER_API_KEY."

# --------------------------------------------------------------------------------------------- 5. robot
paso "5/8 Configuración y parches del robot (datos/robot)"
mkdir -p datos/robot piper/voces
for f in robot/parches/*.py robot/plugins/*.py; do
  d="datos/robot/$(basename "$f")"
  if ! cmp -s "$f" "$d"; then install -m 644 "$f" "$d"; info "instalado $(basename "$f")"; fi
done
[ -f datos/robot/agent-base-prompt.txt ] || install -m 644 robot/plantillas/agent-base-prompt.txt datos/robot/agent-base-prompt.txt
if [ -f datos/robot/.config.yaml ]; then ok ".config.yaml ya existe: no se toca"
else
  PLANT=robot/plantillas/config.yaml.plantilla
  PIPER_API_KEY="$PIPER_API_KEY" python3 -I - "$PLANT" datos/robot/.config.yaml "$IP" "$TZ_OFFSET" <<'PY'
import os, sys
plant, dest, ip, tz = sys.argv[1:5]
t = open(plant, encoding="utf-8").read()
t = t.replace("{{IP}}", ip).replace("{{TZ_OFFSET}}", tz).replace("{{PIPER_API_KEY}}", os.environ["PIPER_API_KEY"])
assert "{{" not in t, "quedan marcadores sin rellenar"
fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(t)
PY
  chmod 640 datos/robot/.config.yaml
  ok ".config.yaml creado (640) para $IP"
fi
ok "Parches del robot al día"

# --------------------------------------------------------------------------------------------- 6. construir y arrancar
paso "6/8 Construyendo el panel (en local) y arrancando"
docker compose build latiddo-panel
docker compose up -d --no-build xiaozhi-esp32-server piper-tts latiddo-panel latiddo-aplicador
ok "Contenedores en marcha"

# --------------------------------------------------------------------------------------------- 7. voz
paso "7/8 Voz local (Piper: voz «Sharvard · voz 2»)"
for i in $(seq 1 30); do
  docker exec piper-tts python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/v1/audio/voices')" >/dev/null 2>&1 && break
  sleep 2
done
sh herramientas/piper_voz2.sh || aviso "La voz 2 no se ha podido preparar; repite  sh herramientas/piper_voz2.sh  (necesita internet)."

# --------------------------------------------------------------------------------------------- 8. listo
paso "8/8 Comprobando"
for i in $(seq 1 30); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' latiddo-panel 2>/dev/null)" = healthy ] && break
  sleep 2
done
docker compose ps --format 'table {{.Name}}\t{{.Status}}'
echo
echo "Listo."
echo "  Panel:           http://$IP:8090   (usuario: $(sed -n 's/^LATIDDO_USUARIO=//p' .env))"
if [ -n "$CLAVE_NUEVA" ]; then
  echo "  Contraseña:      $CLAVE_NUEVA"
  echo "                   Apúntala ahora: no se guarda en ningún sitio. Otra nueva: bash setup.sh --nueva-clave-panel"
fi
echo "  OTA del robot:   http://$IP:8003/xiaozhi/ota/"
echo "  Websocket:       ws://$IP:8000/xiaozhi/v1/"
echo
echo "El robot todavía no tiene cerebro: si le hablas, te lo dirá. Elígelo en el panel (tarjeta Cerebro)."
