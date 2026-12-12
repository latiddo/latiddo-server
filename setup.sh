#!/usr/bin/env bash
# Latiddo · instalación del servidor (Ubuntu y derivados, p. ej. Linux Mint).
#
# Uso:  bash setup.sh                     instala o completa lo que falte (se puede repetir sin miedo)
#       bash setup.sh --nueva-clave-panel genera otra contraseña del panel (y reinicia el panel); también deja sin
#                                         efecto la que se cambió desde el panel (datos/robot/.clave_panel)
#
# Puertos e IP: se guardan en .env. Para cambiarlos, edita .env o pásalos al ejecutar, y repite setup.sh:
#       LATIDDO_PUERTO_PANEL (8090)  LATIDDO_PUERTO_OTA (8003)  LATIDDO_PUERTO_WS (8000)  LATIDDO_IP (la del equipo)
#       p. ej.  LATIDDO_PUERTO_PANEL=8091 bash setup.sh
#
# Qué hace: comprueba el equipo (no instala Docker: si falta, te da los comandos), descarga el oído local (Vosk),
# genera .env con claves aleatorias, crea datos/robot/.config.yaml desde la plantilla, instala los parches,
# construye el panel EN LOCAL, arranca los 4 contenedores y prepara la voz.
# Qué NO hace nunca: sustituir un .env o un .config.yaml que ya existan (solo añade a .env las variables nuevas y
# ajusta en .config.yaml las direcciones que el robot da al dispositivo y la de la voz, con copia antes), ni subir
# nada a ningún sitio.
set -euo pipefail

RAIZ=$(cd "$(dirname "$0")" && pwd)
cd "$RAIZ"

VOSK_ZIP_URL="https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
VOSK_ZIP_SHA256="09b239888f633ef2f0b4e09736e3d9936acfd810bc65d53fad45261762c6511f"
VOSK_DIR="datos/modelos/vosk/vosk-model-small-es-0.42"
DEF_PUERTO_WS=8000; DEF_PUERTO_OTA=8003; DEF_PUERTO_PANEL=8090
PIPER_URL="http://piper-tts:5000/v1/audio/speech"   # por la red «voz» de Docker: Piper no publica ningún puerto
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

de_env() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 || true; }

poner_env() {  # añade la variable a .env o cambia su valor; el resto de .env no se toca
  local actual; actual=$(de_env "$1")
  if ! grep -q "^$1=" .env; then
    printf '%s=%s\n' "$1" "$2" >> .env; info ".env: añadido $1=$2"
  elif [ "$actual" != "$2" ]; then
    python3 -I -c '
import pathlib, sys
k, v = sys.argv[1:3]; p = pathlib.Path(".env")
p.write_text("\n".join((f"{k}={v}" if l.startswith(k + "=") else l) for l in p.read_text().splitlines()) + "\n")' "$1" "$2"
    info ".env: $1 cambia de $actual a $2"
  fi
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
  rm -f datos/robot/.clave_panel  # la cambiada desde el panel (Avanzado › Cambiar contraseña) deja de valer
  docker compose up -d --no-deps --force-recreate latiddo-panel >/dev/null
  echo; echo "Nueva contraseña del panel (usuario: $(sed -n 's/^LATIDDO_USUARIO=//p' .env)):"
  echo "    $(cat "$RAIZ/.clave-panel.tmp")"; rm -f "$RAIZ/.clave-panel.tmp"
  echo "Apúntala: no se guarda en ningún sitio (solo su huella en .env)."; exit 0
fi

# --------------------------------------------------------------------------------------------- 1. comprobaciones
paso "1/8 Comprobando el equipo"
# Solo Ubuntu 22.04+ y derivados (Linux Mint 21+…): los comandos de Docker y todo lo demás usan el repositorio de
# Ubuntu, con el código de la Ubuntu en que se basa (UBUNTU_CODENAME). En otro sistema (Debian puro, Fedora…) se para.
UBUNTU_ANTIGUAS=(trusty utopic vivid wily xenial yakkety zesty artful bionic cosmic disco eoan focal groovy hirsute impish)
ID=""; ID_LIKE=""; UBUNTU_CODENAME=""; VERSION_CODENAME=""; PRETTY_NAME=""
if [ -r /etc/os-release ]; then
  # shellcheck source=/dev/null
  . /etc/os-release
fi
CODIGO_UBUNTU="${UBUNTU_CODENAME:-}"
if [ -z "$CODIGO_UBUNTU" ] && [ "${ID:-}" = ubuntu ]; then CODIGO_UBUNTU="${VERSION_CODENAME:-}"; fi
if { [ "${ID:-}" = ubuntu ] || [[ " ${ID_LIKE:-} " == *" ubuntu "* ]]; } && [ -n "$CODIGO_UBUNTU" ] \
   && [[ " ${UBUNTU_ANTIGUAS[*]} " != *" $CODIGO_UBUNTU "* ]]; then
  ok "Sistema: ${PRETTY_NAME:-$ID} (base Ubuntu: $CODIGO_UBUNTU)"
else
  para "Sistema no soportado: Latiddo funciona en Ubuntu 22.04+ y derivados como Linux Mint 21+." \
    "Este equipo: ${PRETTY_NAME:-sin /etc/os-release}${CODIGO_UBUNTU:+ (base Ubuntu: $CODIGO_UBUNTU)}." \
    "No sigo: la instalación (también los comandos de Docker) es para Ubuntu y sus derivados."
fi
[ "$(id -u)" -ne 0 ] || para "No ejecutes setup.sh como root (ni con sudo)." "Hazlo con tu usuario normal, que debe estar en el grupo docker."
command -v python3 >/dev/null || para "Falta python3." "Instálalo con:  sudo apt install python3"
command -v curl >/dev/null || para "Falta curl." "Instálalo con:  sudo apt install curl"

comandos_docker() {  # los de la guía oficial (docs.docker.com/engine/install/ubuntu), ya con los datos de ESTE equipo
  local arq; arq=$(dpkg --print-architecture 2>/dev/null || echo amd64)
  printf '%s\n' \
    "Instálalo desde el repositorio oficial de Docker. Primero, en una terminal, esta línea sola:" "" \
    "  sudo -v" "" \
    "Escribe tu contraseña una vez; después puedes pegar el bloque entero:" "" \
    "  sudo apt update" \
    "  sudo apt install -y ca-certificates curl" \
    "  sudo install -m 0755 -d /etc/apt/keyrings" \
    "  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc" \
    "  sudo chmod a+r /etc/apt/keyrings/docker.asc" \
    "  printf 'Types: deb\\nURIs: https://download.docker.com/linux/ubuntu\\nSuites: $CODIGO_UBUNTU\\nComponents: stable\\nArchitectures: $arq\\nSigned-By: /etc/apt/keyrings/docker.asc\\n' | sudo tee /etc/apt/sources.list.d/docker.sources" \
    "  sudo apt update" \
    "  sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin" \
    "  sudo usermod -aG docker \$USER" "" \
    "Después REINICIA el equipo (en Linux Mint no basta con cerrar la sesión) y vuelve a ejecutar:  bash setup.sh"
}
if ! command -v docker >/dev/null; then
  mapfile -t LINEAS < <(comandos_docker); para "Docker no está instalado." "${LINEAS[@]}"
fi
if ! docker compose version >/dev/null 2>&1; then
  mapfile -t LINEAS < <(comandos_docker); para "Falta Docker Compose v2 (el comando «docker compose»)." "${LINEAS[@]}"
fi
docker info >/dev/null 2>&1 || para "Tu usuario no puede usar Docker." \
  "Añádelo al grupo docker:  sudo usermod -aG docker \$USER" \
  "y REINICIA el equipo (en Linux Mint no basta con cerrar la sesión). Luego:  bash setup.sh"
ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null) y $(docker compose version --short 2>/dev/null | sed 's/^/Compose /')"

# Puertos: el que pases al ejecutar (LATIDDO_PUERTO_PANEL=8091 bash setup.sh) > el de .env > el de serie
elegir() { local v="${!1:-}"; [ -n "$v" ] || v=$(de_env "$1"); echo "${v:-$2}"; }
PUERTO_WS=$(elegir LATIDDO_PUERTO_WS $DEF_PUERTO_WS)
PUERTO_OTA=$(elegir LATIDDO_PUERTO_OTA $DEF_PUERTO_OTA)
PUERTO_PANEL=$(elegir LATIDDO_PUERTO_PANEL $DEF_PUERTO_PANEL)
for v in "WS=$PUERTO_WS" "OTA=$PUERTO_OTA" "PANEL=$PUERTO_PANEL"; do
  n=${v#*=}
  [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1024 ] && [ "$n" -le 65535 ] || \
    para "LATIDDO_PUERTO_$v no vale: tiene que ser un número de 1024 a 65535."
done
[ "$(printf '%s\n' "$PUERTO_WS" "$PUERTO_OTA" "$PUERTO_PANEL" | sort -u | wc -l)" = 3 ] || \
  para "Los puertos del panel, de la OTA y del websocket tienen que ser distintos ($PUERTO_PANEL, $PUERTO_OTA, $PUERTO_WS)."
ocupado() { [ -n "$(ss -ltnH "( sport = :$1 )" 2>/dev/null)" ]; }
quien_usa() {  # qué escucha en el puerto: un contenedor de Docker o un programa (si se puede ver sin sudo)
  local c pr
  c=$(docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | awk -v p=":$1->" 'index($0, p) {print $1; exit}')
  if [ -n "$c" ]; then echo "el contenedor $c"; return; fi
  pr=$(ss -ltnpH "( sport = :$1 )" 2>/dev/null | grep -o 'users:(("[^"]*"' | head -1 | sed 's/users:(("//; s/"$//')
  if [ -n "$pr" ]; then echo "el programa «$pr»"; else echo "otro programa (para verlo:  sudo ss -ltnp 'sport = :$1')"; fi
}
for v in "PANEL:$PUERTO_PANEL:el panel:latiddo-panel" "OTA:$PUERTO_OTA:la dirección OTA:xiaozhi-esp32-server" \
         "WS:$PUERTO_WS:el websocket del robot:xiaozhi-esp32-server"; do
  IFS=: read -r nombre n que nuestro <<< "$v"
  ocupado "$n" || continue
  u=$(quien_usa "$n")
  [ "$u" = "el contenedor $nuestro" ] && continue   # ya es de Latiddo
  libre=$((n + 1)); while ocupado "$libre"; do libre=$((libre + 1)); done
  para "El puerto $n ($que) ya lo usa $u." \
    "Elige otro para Latiddo, por ejemplo el $libre:" \
    "    LATIDDO_PUERTO_$nombre=$libre bash setup.sh" \
    "Se guarda en .env. Si el robot ya estaba conectado y cambias OTA o websocket, vuelve a poner su dirección OTA."
done
ok "Puertos: panel $PUERTO_PANEL, OTA $PUERTO_OTA, websocket $PUERTO_WS (libres o ya de Latiddo)"
LIBRE_MB=$(df -Pm "$RAIZ" | awk 'NR==2{print $4}')
[ "$LIBRE_MB" -ge "$DISCO_MIN_MB" ] || para "Poco disco: ${LIBRE_MB} MB libres y hacen falta unos ${DISCO_MIN_MB} MB."
ok "Disco: ${LIBRE_MB} MB libres"

# --------------------------------------------------------------------------------------------- 2. datos del equipo
paso "2/8 Datos del equipo"
IP_VISTA=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
IP_ENV=$(de_env LATIDDO_IP)
IP=${LATIDDO_IP:-${IP_ENV:-$IP_VISTA}}   # la que pases al ejecutar > la de .env > la que se ve ahora
[ -n "$IP" ] || para "No encuentro la IP de este equipo en la red local." "¿Está conectado a la red?"
[[ "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || para "LATIDDO_IP=$IP no es una dirección IPv4 válida."
ok "IP en la red local: $IP"
if [ -z "${LATIDDO_IP:-}" ] && [ -n "$IP_ENV" ] && [ -n "$IP_VISTA" ] && [ "$IP_ENV" != "$IP_VISTA" ]; then
  aviso "La IP de este equipo parece haber cambiado: .env tiene $IP_ENV y ahora se ve $IP_VISTA. Sigo con $IP_ENV."
  aviso "Si la buena es la nueva:  LATIDDO_IP=$IP_VISTA bash setup.sh   y cambia la dirección OTA en el robot."
  aviso "Para que no vuelva a pasar, reserva la IP del equipo en tu router."
fi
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
[ "$AVX2" = sí ] || aviso "Sin AVX2 la voz local puede tardar algo más en equipos antiguos. Si la notas lenta, prueba EdgeTTS (tarjeta Voz)."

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
if [ -f .env ]; then ok ".env ya existe: solo se le añade lo que falte"
else
  exec 3>"$RAIZ/.clave-panel.tmp"
  H=$(nueva_clave_panel); exec 3>&-
  CLAVE_NUEVA=$(cat "$RAIZ/.clave-panel.tmp"); rm -f "$RAIZ/.clave-panel.tmp"
  rm -f datos/robot/.clave_panel  # .env nuevo: ninguna contraseña de una instalación anterior sigue valiendo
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
  ok ".env creado (600) con claves aleatorias"
fi
poner_env LATIDDO_IP "$IP"
poner_env LATIDDO_PUERTO_PANEL "$PUERTO_PANEL"
poner_env LATIDDO_PUERTO_OTA "$PUERTO_OTA"
poner_env LATIDDO_PUERTO_WS "$PUERTO_WS"
chmod 600 .env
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
if [ -f datos/robot/.config.yaml ]; then ok ".config.yaml ya existe: no se sustituye"
else
  PLANT=robot/plantillas/config.yaml.plantilla
  PIPER_API_KEY="$PIPER_API_KEY" python3 -I - "$PLANT" datos/robot/.config.yaml "$IP" "$TZ_OFFSET" "$PUERTO_WS" "$PUERTO_OTA" <<'PY'
import os, sys
plant, dest, ip, tz, ws, ota = sys.argv[1:7]
t = open(plant, encoding="utf-8").read()
t = t.replace("{{IP}}", ip).replace("{{TZ_OFFSET}}", tz).replace("{{PIPER_API_KEY}}", os.environ["PIPER_API_KEY"])
t = t.replace("{{PUERTO_WS}}", ws).replace("{{PUERTO_OTA}}", ota)
assert "{{" not in t, "quedan marcadores sin rellenar"
fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(t)
PY
  chmod 640 datos/robot/.config.yaml
  ok ".config.yaml creado (640) para $IP"
fi
# Direcciones que el robot da al dispositivo (IP y puertos de .env) y la de la voz (Piper, por la red de Docker; en
# versiones anteriores era http://<IP>:8001). Solo esas 3 líneas, a nivel de texto y con copia antes.
CONFIG_CAMBIADA=0
SALIDA=$(python3 -I - datos/robot/.config.yaml "ws://$IP:$PUERTO_WS/xiaozhi/v1/" \
           "http://$IP:$PUERTO_OTA/mcp/vision/explain" "$PIPER_URL" <<'PY'
import os, re, shutil, sys, time
ruta, ws, vision, piper = sys.argv[1:5]
lineas = open(ruta, encoding="utf-8").read().split("\n")


def cambiar(seccion, sangria, clave, nuevo, solo_si=None):
    """Cambia «<sangria>clave: valor» dentro de la sección (hasta la siguiente clave de su nivel o menos)."""
    nivel = len(seccion) - len(seccion.lstrip(" "))
    i = next((n for n, l in enumerate(lineas) if re.match(rf"^{re.escape(seccion)}\s*(#.*)?$", l)), None)
    if i is None:
        return None
    for j in range(i + 1, len(lineas)):
        l = lineas[j]
        if l.strip() and not l.lstrip().startswith("#") and len(l) - len(l.lstrip(" ")) <= nivel:
            return None
        m = re.match(rf"^({sangria}{clave}:\s*)(\S+)(.*)$", l)
        if m:
            if m.group(2) == nuevo or (solo_si and not re.fullmatch(solo_si, m.group(2))):
                return None
            lineas[j] = m.group(1) + nuevo + m.group(3)
            return f"{clave}: {m.group(2)} → {nuevo}"
    return None


hechos = [h for h in (
    cambiar("server:", "  ", "websocket", ws),
    cambiar("server:", "  ", "vision_explain", vision),
    cambiar("  OpenAITTS:", "    ", "api_url", piper, solo_si=r"http://[0-9.]+:8001/v1/audio/speech"),
) if h]
if hechos:
    copia = ruta + time.strftime(".bak_setup_%Y%m%d-%H%M%S")
    shutil.copyfile(ruta, copia)
    os.chmod(copia, 0o600)
    with open(ruta, "r+", encoding="utf-8") as f:   # el mismo archivo: permisos y dueño intactos
        f.seek(0)
        f.write("\n".join(lineas))
        f.truncate()
    print("\n".join(hechos))
PY
)
if [ -n "$SALIDA" ]; then
  CONFIG_CAMBIADA=1
  while IFS= read -r l; do info ".config.yaml: $l"; done <<< "$SALIDA"
  ok ".config.yaml ajustado (copia antes en datos/robot/.config.yaml.bak_setup_*)"
fi
ok "Parches del robot al día"

# --------------------------------------------------------------------------------------------- 6. construir y arrancar
paso "6/8 Construyendo el panel (en local) y arrancando"
docker compose build latiddo-panel
docker compose up -d --no-build xiaozhi-esp32-server piper-tts latiddo-panel latiddo-aplicador
if [ "$CONFIG_CAMBIADA" = 1 ]; then docker compose restart xiaozhi-esp32-server >/dev/null; fi   # lee las direcciones nuevas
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
echo "  Panel:           http://$IP:$PUERTO_PANEL   (usuario: $(sed -n 's/^LATIDDO_USUARIO=//p' .env))"
if [ -n "$CLAVE_NUEVA" ]; then
  echo "  Contraseña:      $CLAVE_NUEVA"
  echo "                   Apúntala ahora: no se guarda en ningún sitio. Otra nueva: bash setup.sh --nueva-clave-panel"
fi
echo "  OTA del robot:   http://$IP:$PUERTO_OTA/xiaozhi/ota/   (con la barra final; también en el panel: «Conectar tu robot»)"
echo "  Websocket:       ws://$IP:$PUERTO_WS/xiaozhi/v1/"
echo
echo "El robot todavía no tiene cerebro: si le hablas, te lo dirá. Elígelo en el panel (tarjeta Cerebro)."
