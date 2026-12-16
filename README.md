# Latiddo · servidor

![versión 0.1.0](https://img.shields.io/badge/versi%C3%B3n-0.1.0-blue)
[![licencia PolyForm NC 1.0.0](https://img.shields.io/badge/licencia-PolyForm%20NC%201.0.0-orange)](LICENSE)
[![Ubuntu | Linux Mint](https://img.shields.io/badge/sistema-Ubuntu%20%7C%20Linux%20Mint-E95420)](#requisitos)
[![gitleaks](https://img.shields.io/badge/secretos-gitleaks-2ea44f)](.github/workflows/gitleaks.yml)

Servidor en español para robots de voz **Xiaozhi ESP32**, basado en
[xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server). Es el servidor de **Latiddo**, un robot
de escritorio que conversa por voz, y sirve para cualquier robot con el firmware oficial de xiaozhi (ver
[Qué robot sirve](#qué-robot-sirve)). Corre en un ordenador de tu casa (Ubuntu o Linux Mint) en lugar de la nube de
xiaozhi.me:

- **tú eliges el cerebro** (Claude, OpenAI, Gemini, DeepSeek…) con tu propia clave, o un **Ollama** que ya
  tengas en casa;
- **la memoria se queda en tu casa** y, con la voz y el oído locales, lo que dices no sale de ella salvo hacia el
  cerebro;
- **todo en español**: la voz, el oído, el panel y las respuestas;
- **no dependes del servicio de otro**: si xiaozhi.me cambia o cierra, tu robot sigue funcionando.

> No es un proyecto oficial de Xiaozhi: es independiente y usa el código abierto (MIT) de xiaozhi-esp32-server.
> *Spanish self-hosted server for Xiaozhi ESP32 voice robots. Not an official Xiaozhi project.*

**Índice:** [Qué robot sirve](#qué-robot-sirve) · [Requisitos](#requisitos) · [Instalación](#instalación) ·
[Conectar el robot](#conectar-el-robot) · [Primer uso](#primer-uso-elegir-el-cerebro) ·
[Qué sale de tu casa](#qué-sale-de-tu-casa) · [La voz](#la-voz) · [Música](#música-de-concentración) ·
[Problemas frecuentes](#problemas-frecuentes) · [Seguridad](#seguridad) · [Licencia](#licencia)

![El panel de Latiddo: avisos, resumen de Cerebro, Voz, Oído y Memoria, y la tarjeta «Conectar tu robot» con la dirección OTA](docs/panel.png)

Trae:

- **el robot**: [xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server) con unos parches
  propios (`robot/parches/`), en español;
- **voz local** con Piper: el robot habla sin mandar el texto a ningún sitio;
- **oído local** con Vosk: entiende lo que dices sin internet;
- **un panel web** en tu red local para elegir el cerebro, la voz, el oído, la memoria y la personalidad sin
  tocar archivos.

```mermaid
flowchart LR
    R["Robot<br/>(firmware de xiaozhi)"] --> W["Wifi de casa"]
    W --> S
    subgraph S["Servidor Latiddo · tu equipo"]
        P["Panel web"]
        X["Robot<br/>xiaozhi-esp32-server"]
        V["Voz<br/>Piper"]
        O["Oído<br/>Vosk"]
    end
    S -. "solo lo que elijas" .-> N["Nube<br/>el cerebro y el oído que elijas"]
```

Lo que sale de casa, parte por parte (también la voz EdgeTTS, la memoria Mem0, la música y el tiempo), está en
[Qué sale de tu casa](#qué-sale-de-tu-casa).

Recién instalado, el robot **todavía no tiene cerebro**. Si le hablas, contesta «Todavía no tengo cerebro.
Abre el panel de Latiddo para elegirlo.». Lo eliges en el panel (ver «Primer uso»).

## Qué robot sirve

**Cualquier dispositivo con el firmware oficial de xiaozhi** ([78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32))
que se configure por wifi desde el navegador. No hace falta el firmware de Latiddo.

Con el [firmware de Latiddo](https://github.com/latiddo/latiddo-asistente-ia): requiere placa ESP32-S3 con PSRAM
(8 MB), como la Waveshare ESP32-S3-LCD-1.54 (chip ESP32-S3R8) o la DIY con ESP32-S3 N16R8. Ojo: la Waveshare
ESP32-C6-LCD-1.54, casi igual por fuera, no sirve. Sin PSRAM, ese firmware no arranca.

Lo que hace falta es el campo **«URL OTA personalizada»** del portal wifi del robot. Según el código oficial:

- existe desde la versión **1.6.2** (mayo de 2025);
- la **2.4.0** lo escondía; volvió en la **2.4.2**;
- en la **2.6.0** está en **Avanzado › OTA**.

Recomendado: la última versión oficial. Este servidor está probado con un firmware basado en la 2.6.0; con versiones anteriores a la 2.0
no está probado.

No sirven tal cual las placas que no tienen ese portal (las que solo tienen 4G o se configuran por Bluetooth): en
ellas hay que compilar el firmware con tu dirección en `CONFIG_OTA_URL`.

## Requisitos

| | Qué hace falta |
|---|---|
| **Sistema** | Ubuntu 22.04 o posterior, o un derivado como Linux Mint 21 o posterior. En otro sistema (Debian puro, por ejemplo), `setup.sh` se para |
| **Docker** | **Docker Engine con Compose v2**. `setup.sh` comprueba que estén, pero no los instala (ver abajo) |
| **Programas** | `python3` y `curl`, que vienen de serie en Ubuntu y Mint |
| **Disco y memoria** | Unos 2 GB libres en disco y 2 GB de RAM o más |
| **Puertos** | Libres el 8000 (websocket del robot), el 8003 (OTA) y el 8090 (panel). Si alguno está ocupado, `setup.sh` te dice qué programa lo usa y cómo elegir otro (ver [Cambiar de puerto](#cambiar-de-puerto)) |
| **Internet** | Durante la instalación, para descargar las imágenes, el modelo de Vosk y la voz |
| **IP fija** | **Reserva la IP del equipo en tu router** (DHCP estático o «reserva de dirección»). Si cambia, el robot no lo encuentra |
| **Procesador** | Sin AVX2 la voz local puede tardar algo más en equipos antiguos. Si la notas lenta, prueba EdgeTTS (tarjeta **Voz**, ver [La voz](#la-voz)). Para saber si el tuyo tiene AVX2: `grep -c avx2 /proc/cpuinfo` (0 = no lo tiene) |

> [!NOTE]
> **Windows y macOS no están soportados por ahora.** Windows con WSL2 está previsto.

**Si falta Docker**, `setup.sh` te muestra estas mismas líneas ya rellenadas con los datos de tu sistema. Son las
de la [guía oficial](https://docs.docker.com/engine/install/ubuntu/); en Linux Mint, la línea `Suites` usa el
código de la versión de Ubuntu en que se basa (`UBUNTU_CODENAME`). Primero, esta línea sola:

```bash
sudo -v
```

Escribe tu contraseña una vez; después puedes pegar el bloque entero:

```bash
sudo apt update
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
```

Después **cierra la sesión o reinicia el equipo**. En Linux Mint, cerrar la sesión no basta: reinicia.

## Instalación

```bash
git clone https://github.com/latiddo/latiddo-server.git latiddo
cd latiddo
bash setup.sh
```

La instalación tarda **unos 15 minutos**, según tu conexión: la mayor parte es descargar la imagen del robot y
construir el panel.

`setup.sh` hace esto:

1. Comprueba el equipo. Si falta algo, te dice cómo arreglarlo y se para.
2. Descarga el modelo de Vosk y comprueba su huella (sha256).
3. Crea `.env` con claves aleatorias, con permisos 600:
   - la contraseña del panel, que solo se muestra una vez;
   - el token interno del panel;
   - la clave de la voz local.
4. Crea `datos/robot/.config.yaml` a partir de `robot/plantillas/config.yaml.plantilla`, con la IP de tu equipo
   y los puertos.
5. Construye el panel en tu equipo y arranca los cuatro contenedores. La primera vez tarda unos minutos más
   porque compila un ffmpeg mínimo para comprobar emisoras.
6. Prepara la voz.

Al terminar muestra la dirección del panel, el usuario, la contraseña y la **dirección OTA** del robot.

> [!IMPORTANT]
> **Apunta la contraseña**: no se guarda en ningún sitio. Puedes cambiarla por una tuya desde el panel (ver
> [Cambiar la contraseña del panel](#cambiar-la-contraseña-del-panel)).

Puedes repetir `bash setup.sh` cuando quieras. Nunca sobrescribe un `.env` o un `.config.yaml` que ya existan:
solo pone al día en el `.config.yaml` la IP y los puertos (con una copia antes). Tus datos viven en `datos/` y
`piper/voces/`; git no los sigue.

### Cambiar la contraseña del panel

En el panel, **Avanzado › Cambiar contraseña**:

1. Escribe la contraseña actual y la nueva dos veces. La nueva tiene que tener **al menos 10 caracteres**: letras
   sin tildes ni «ñ», números, espacios o símbolos. Si es muy común o fácil de adivinar, el panel te avisa y te
   pregunta si quieres usarla igualmente.
2. Pulsa **Cambiar contraseña**. El navegador te pedirá entrar otra vez: usa la nueva. El usuario no cambia
   (`latiddo`).

No se reinicia nada. Solo se guarda la huella de la contraseña (PBKDF2, la misma que usa `setup.sh`), en
`datos/robot/.clave_panel`, y el **Historial de cambios** anota «Contraseña del panel cambiada», sin mostrarla.
Volver a una versión anterior del historial no cambia la contraseña.

> [!TIP]
> **¿La has olvidado?** En el equipo, desde la carpeta `latiddo`, ejecuta `bash setup.sh --nueva-clave-panel`.
> Genera otra contraseña, la muestra una vez y deja de valer la que pusiste desde el panel.

### Cambiar de puerto

Los puertos se guardan en `.env`. Para cambiar uno, pásalo al ejecutar `setup.sh`:

| Puerto de serie | Para qué | Para cambiarlo (ejemplo) |
|---|---|---|
| 8090 | Panel | `LATIDDO_PUERTO_PANEL=8091 bash setup.sh` |
| 8003 | Dirección OTA | `LATIDDO_PUERTO_OTA=8013 bash setup.sh` |
| 8000 | Websocket del robot | `LATIDDO_PUERTO_WS=8010 bash setup.sh` |
| ninguno | Voz (Piper) | No usa ningún puerto de tu equipo: el robot y el panel la ven por la red interna de Docker |

Si cambias el de la OTA o el del websocket con el robot ya conectado, vuelve a ponerle su dirección OTA (ver
[Conectar el robot](#conectar-el-robot)). Todos son solo para tu red local (ver [Seguridad](#seguridad)).

## Conectar el robot

Necesitas la dirección OTA que te mostró `setup.sh`. También la tienes en el panel, en la tarjeta **Conectar tu
robot**, con un botón «Copiar», los pasos y si ya se ha conectado algún robot:

    http://<IP de tu equipo>:8003/xiaozhi/ota/

(8003, o el puerto OTA que hayas elegido.) **Con la barra final**: sin ella, el servidor contesta «no encontrado»
(404).

1. **Pon el robot en modo configuración wifi.** Si es nuevo o no encuentra su wifi, entra solo. Si no:
   - **placas DIY** (por ejemplo, la de protoboard): pulsa **BOOT** mientras arranca, antes de que se conecte;
   - **Waveshare**: en la mayoría, también **BOOT** al arrancar. En la ESP32-S3-LCD-0.85 y en la
     ESP32-S3-Touch-LCD-1.54, **3 pulsaciones seguidas de PWR**;
   - **otras placas**: mira su carpeta en `main/boards/` del firmware oficial.

   El robot avisa con un sonido, crea su propia red wifi y, si tiene pantalla, muestra el nombre de esa red
   y la dirección `http://192.168.4.1`.
2. **Conéctate a la red que crea el robot** (`Xiaozhi-XXXX` con el firmware oficial, `Latiddo-XXXX` con el
   firmware de Latiddo; el nombre puede variar según el firmware) con el móvil o el ordenador y abre
   `http://192.168.4.1`.
3. **Pon la dirección OTA.** En la pestaña **Avanzado**, campo **URL OTA personalizada** (en la 2.6.0, dentro del
   grupo **OTA**), escribe la dirección OTA y pulsa **Guardar**.
4. **Vuelve a tu wifi.** En la pestaña **Configuración Wi-Fi**, elige tu red y pulsa **Conectar**. Al
   conectarse, el robot sale del modo configuración y pregunta a tu servidor. **Guardar no reinicia el robot**:
   si no pulsas Conectar, apágalo y vuelve a encenderlo. (En versiones anteriores a la 2.1.0, el robot se
   reinicia solo después de conectar.)
5. **Compruébalo**: háblale. Si todavía no has elegido cerebro, contesta «Todavía no tengo cerebro…».

El robot y el equipo tienen que estar **en la misma red**. La mayoría de las placas solo usan wifi de 2,4 GHz.

### Volver a la nube de xiaozhi.me

Entra en el portal igual que antes, **vacía** el campo **URL OTA personalizada**, pulsa Guardar y conecta. Con
el campo vacío, el firmware usa su dirección de fábrica (`https://api.tenclass.net/xiaozhi/ota/`).

En las versiones 1.x el portal no deja el campo vacío: escribe esa dirección de fábrica.

## Primer uso: elegir el cerebro

Abre el panel en `http://<IP>:8090`. En la tarjeta **Cerebro**:

1. elige el proveedor;
2. elige el modelo;
3. pega tu clave de API;
4. pulsa «Guardar y aplicar».

El panel prueba la clave antes de guardarla. Al aplicar, reinicia el robot (tarda unos segundos), así que hazlo
cuando no estés hablando con él.

Dónde crear la clave, en la web oficial de cada proveedor:

| Proveedor | Clave |
|---|---|
| Anthropic (Claude) | <https://platform.claude.com/keys/api-keys> |
| OpenAI | <https://platform.openai.com/api-keys> |
| Google (Gemini) | <https://aistudio.google.com/apikey> |
| DeepSeek | <https://platform.deepseek.com/api_keys> |
| Groq | <https://console.groq.com/keys> |

> **Coste:** cada frase envía unos **13.000 tokens**, porque incluye la descripción de las herramientas que manda
> el firmware del robot. Revisa los precios de tu proveedor antes de elegir modelo.

- **Claude, OpenAI y DeepSeek**: de pago, con tu cuenta. Para conversar por voz conviene un modelo
  rápido (por ejemplo, Claude Haiku).
- **Gemini**: de pago o con plan gratis (con límites), con tu cuenta. En el plan gratis, Google usa las
  conversaciones para mejorar sus productos y pueden leerlas revisores humanos, **salvo en el Espacio Económico
  Europeo (España incluida), Suiza y el Reino Unido**: allí el plan gratis tiene las mismas condiciones que el de
  pago y no se usan para eso. En el de pago, Google solo las guarda un tiempo limitado para detectar abusos.
  Fuente: [condiciones de la API de Gemini](https://ai.google.dev/gemini-api/terms) (vigentes desde el 23/03/2026).
- **Ollama (tu equipo)**: un Ollama que ya tengas, en este equipo o en otro de casa (ver abajo). Sin clave y
  sin coste por uso.
- **Groq, plan gratis, para el cerebro: hoy no cabe**. Admite entre 8.000 y 12.000 tokens por minuto, según el modelo, menos de lo que
  ocupa una sola frase. Será viable cuando el firmware recorte sus herramientas.

> [!TIP]
> **Groq, plan gratis, para el oído**: recomendado y funciona hoy. Elige Groq en la tarjeta **Oído**. Si Groq
> falla o se pasa del límite, esa frase la entiende Vosk en local.

En la tarjeta **Oído** también están **OpenAI** (de pago) y **Gemini** (Google):

- **Gemini**: puede usar **la misma clave que el Cerebro** (casilla «Usar la misma clave que el Cerebro»). En el
  plan gratis da unas **300 frases al día**; al pasarte, esa frase la oye Vosk. Google usa el audio para mejorar
  sus productos y pueden revisarlo personas, **salvo en el EEE (España incluida), Suiza y el Reino Unido**, como
  en el Cerebro. Medido el 14/12/2026: unos **0,66 s** por frase, frente a 0,38 s de Groq. El panel crea su
  bloque en el config la primera vez que lo eliges.
- **El nombre del robot**: el oído en la nube recibe la pista «Latiddo» (el `prompt` de Whisper en Groq y
  OpenAI, el vocabulario propio en Gemini) para escribir bien su nombre. Si alguna vez aparece «Latiddo» en una
  frase que no dijiste (puede pasar con ruido), pon `pista: ""` en el bloque del oído para quitarla.

### Un Ollama que ya tienes

En la tarjeta **Cerebro**, elige **Ollama (tu equipo)**:

1. escribe su dirección, `http://<IP>:11434` (el panel te propone la de este equipo). **No uses `localhost`**:
   dentro de Docker es el propio panel;
2. pulsa «Ver modelos» y elige uno de los que ya tienes descargados (el panel no descarga modelos: en ese equipo,
   `ollama pull <modelo>`);
3. pulsa «Probar modelo» y, si te convence, «Guardar y aplicar».

Ollama solo atiende a su propio equipo salvo que lo arranques con `OLLAMA_HOST=0.0.0.0`. Además, el robot necesita
`OLLAMA_CONTEXT_LENGTH=16384`: cada frase envía unos 13.000 tokens y, con un contexto más corto, Ollama recorta las
instrucciones y las herramientas. En Linux, con el servicio de Ollama, en ese equipo (los mismos comandos están en la
tarjeta, con un botón «Copiar»). Primero, esta línea sola:

```bash
sudo -v
```

Escribe tu contraseña una vez; después puedes pegar el bloque entero:

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
printf '[Service]\nEnvironment="OLLAMA_HOST=0.0.0.0"\nEnvironment="OLLAMA_CONTEXT_LENGTH=16384"\n' | sudo tee /etc/systemd/system/ollama.service.d/latiddo.conf
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

Van en un archivo propio (`latiddo.conf`), así no se pisa un `override.conf` que ya tengas.

> [!WARNING]
> **Mientras exista `/etc/systemd/system/ollama.service.d/latiddo.conf`**, Ollama queda accesible **sin contraseña**
> para cualquier equipo de la red de casa. No abras el puerto 11434 en el router; en el cortafuegos de ese equipo,
> ábrelo solo para tu red.

**Para deshacerlo** (Ollama vuelve a escuchar solo en su equipo y con su contexto de serie), en ese equipo:

```bash
sudo rm -f /etc/systemd/system/ollama.service.d/latiddo.conf && sudo systemctl daemon-reload && sudo systemctl restart ollama
```

Después el robot ya no podrá usar ese Ollama: antes, elige otro cerebro en el panel. El comando también está en la
tarjeta **Cerebro**, con su botón «Copiar».

«Probar modelo» mide el tiempo de respuesta, comprueba que el modelo usa las herramientas (el robot las necesita para el
tiempo, la música, el volumen…) y te dice si corre en GPU o en CPU. El panel **no te impide** usar un equipo
modesto, pero avisa: **sin GPU (o sin AVX2) irá lento y puede fallar con las herramientas**. Si la primera respuesta
tarda más de 30 s, avisa de que el robot tardará demasiado en contestar y no es usable para conversar, y solo lo
guarda si lo confirmas. Si el modelo no admite herramientas, no se guarda.

> [!NOTE]
> El robot no usa la herramienta interna `direct_answer` del servidor original (parche `[sin-da]`, ver
> `robot/parches/PARCHES.md`): con modelos grandes, la respuesta salía dos veces y con palabras pegadas. Esa
> herramienta se pensó para modelos pequeños que lanzan herramientas sin que se lo pidas. Si te pasa con tu
> modelo de Ollama (pone música o cambia el volumen sin motivo), puedes devolverla: añade `direct_answer: true` al
> bloque `OllamaOpenAILLM` de `datos/robot/.config.yaml` y reinicia el robot. El panel conserva esa línea. Con ella
> vuelve el fallo del original: a veces salen palabras pegadas.

### Quitar una clave

En las tarjetas **Cerebro**, **Oído** y **Memoria** (Mem0), «Quitar clave» borra la clave guardada, después de
confirmarlo. Si era el proveedor en uso, el Cerebro pasa a «sin elegir» (el robot contesta «Todavía no tengo
cerebro…»), el Oído vuelve a Vosk y la Memoria pasa a Off. Queda en el **Historial**. La clave también se borra
de las copias del Historial: en su lugar queda la marca «clave quitada». Si restauras una versión que usaba esa
clave, el panel te pedirá que la pongas antes otra vez.

## Qué sale de tu casa

🏠 se hace en tu equipo · ☁️ sale a internet

| Parte | Dónde se hace | Qué sale de tu casa |
|---|---|---|
| **Cerebro** | ☁️ En el proveedor que elijas · 🏠 o en tu Ollama | Cada frase que dices (ya en texto), la conversación y la personalidad. Con Ollama, nada |
| **Oído** | 🏠 En tu equipo con Vosk (por defecto) · ☁️ o en Groq, OpenAI o Gemini si lo eliges | Con la nube, el audio de cada frase |
| **Voz** | 🏠 En tu equipo con Piper (por defecto) · ☁️ o en Microsoft si eliges EdgeTTS | Con EdgeTTS, el texto de cada respuesta |
| **Memoria** | 🏠 En tu equipo (`datos/robot/`). Viene apagada | Nada más: el resumen lo hace el cerebro que ya elegiste. Solo sale a Mem0 si eliges el modo «Nube» |
| **Música** | ☁️ La emisora que tú pongas | La petición del audio a esa emisora |
| **Tiempo** | ☁️ Open-Meteo | El nombre de la ciudad, solo cuando preguntas por el tiempo |
| **Búsqueda web** | ☁️ Solo si pones una clave de Tavily o Firecrawl en el portal del robot | La búsqueda, que hace el propio robot, no este servidor |

## La voz

Por defecto el robot habla con **Piper**, en tu equipo, con la voz «Sharvard · voz 2». En la tarjeta **Voz**
puedes cambiar de voz, de velocidad y de motor. Cada voz de Piper tiene su licencia: están todas en
[AVISOS_TERCEROS.md](AVISOS_TERCEROS.md) y en el panel, en **Avanzado › Acerca de**, con la atribución que pide
la voz Sharvard.

> [!CAUTION]
> **EdgeTTS**: usa el servicio en línea de voz de Microsoft Edge a través de un acceso no documentado ni
> ofrecido por Microsoft para terceros. Puede dejar de funcionar sin aviso y tu texto se envía a Microsoft.
> Viene desactivado; por defecto el robot habla con Piper, en local.

## Música de concentración

Viene **apagada** y sin ninguna emisora. Para usarla, en la tarjeta **Música** del panel:

1. escribe la URL de la emisora en el estilo que quieras («Tranquila», «Espacial» o «Con ritmo»). Tiene que ser
   la dirección directa del stream de audio (`http://` o `https://`), no la de su página web ni una lista
   `.m3u` o `.pls`;
2. marca «Encendida» y elige el estilo por defecto;
3. pulsa «Guardar y aplicar».

Antes de escribir nada, el panel **escucha 2 segundos de verdad** cada emisora nueva con ffmpeg, con la misma
orden con la que la reproduce el robot: si no contesta, no es audio o se acaba enseguida, no guarda nada y te
dice por qué. Si la emisora rechaza la comprobación (HTTP 403), se puede guardar igualmente, con el aviso «La
emisora rechazó la comprobación; puede que no suene en el robot».

**Respeta las condiciones de la emisora**: algunas no permiten este uso o piden que se las cite.

Con la música apagada, si le pides música el robot contesta «La música de concentración está apagada. Puedes
activarla en el panel de Latiddo.».

## Problemas frecuentes

| Síntoma | Solución |
|---|---|
| **El robot no se conecta** | **Mismo wifi**: el robot y el equipo tienen que estar en la misma red, no en la de invitados.<br><br>**La IP**: comprueba la del equipo con `hostname -I` y que coincide con la de la dirección OTA. Si ha cambiado, reserva la IP en el router (ver [Requisitos](#requisitos)).<br><br>**La dirección OTA, con la barra final**: ábrela desde el navegador del móvil, en la misma red. Si está bien, contesta «La dirección OTA funciona. El robot recibirá esta dirección de websocket: ws://&lt;IP&gt;:8000/xiaozhi/v1/». Si da 404, falta la barra.<br><br>**El cortafuegos**: los puertos **8000** y **8003** (o los que hayas elegido) tienen que llegar desde tu red. Con ufw, ábrelos solo para la red local, por ejemplo `sudo ufw allow from 192.168.0.0/16 to any port 8000,8003 proto tcp` (ajústalo a tu red). Docker suele publicar sus puertos por delante de ufw, así que normalmente ufw no es el problema. |
| **No te entiende bien** | En la tarjeta **Oído**, elige **Groq** (plan gratis, con tu clave) o **Gemini** (con la misma clave que el Cerebro). El audio de cada frase irá a ese proveedor. |
| **La voz tarda en salir** | En la tarjeta **Voz**, elige **EdgeTTS** (el texto irá a Microsoft), o usa un equipo con AVX2 (ver [Requisitos](#requisitos)). |
| **Quieres deshacer un cambio** | En el panel, **Avanzado › Historial de cambios**: «Volver a esta versión» deshace ese guardado y los posteriores. Solo funciona con el robot libre (sin conversación y 60 s sin actividad). |
| **Has perdido la contraseña del panel** | `bash setup.sh --nueva-clave-panel`: genera otra, la muestra una vez y deja de valer la que pusiste desde el panel. Ver [Cambiar la contraseña del panel](#cambiar-la-contraseña-del-panel). |

**Ver los registros:**

```bash
docker compose logs -f xiaozhi-esp32-server   # el robot
docker compose logs -f latiddo-panel          # el panel
docker compose logs --tail 50 piper-tts       # la voz
```

## Seguridad

Antes de instalarlo, ten en cuenta esto:

> [!WARNING]
> **Solo para tu red local.** El panel (8090) y el robot (8000 y 8003) usan HTTP sin cifrar. **No abras esos
> puertos en el router** ni los publiques en internet. La voz (Piper) no publica ningún puerto.

- **El componente «aplicador» tiene acceso al socket de Docker**, que equivale a ser root en el equipo:
  - está en una red interna sin puertos;
  - solo atiende al panel, con un token;
  - su código (`panel/app/aplicador.py`) solo consulta el estado, reinicia y lee los registros del contenedor
    del robot.
- **El proyecto del robot avisa** de que no ha pasado una evaluación de seguridad y de que no recomienda usarlo
  en producción. Úsalo como un proyecto personal.
- **Claves:**
  - las de tus proveedores van en `datos/robot/.config.yaml` (permisos 640) y nunca vuelven al navegador;
  - el panel muestra solo sus 4 últimos caracteres;
  - antes de cada cambio guarda una copia en `datos/robot/`, con permisos 600;
  - «Quitar clave» la borra también de esas copias.
- **La contraseña del panel** no se guarda en ningún sitio: solo su huella (PBKDF2-SHA256 con 300.000 vueltas),
  en `.env` y, si la cambias desde el panel, en `datos/robot/.clave_panel` (permisos 640).

## Uso diario

```bash
docker compose ps                             # estado
docker compose logs -f xiaozhi-esp32-server   # registros del robot
docker compose restart xiaozhi-esp32-server   # reiniciar el robot
bash setup.sh                                 # tras actualizar el repositorio (git pull)
```

<details>
<summary><b>Desinstalar</b></summary>

> ⚠️ **Esto borra tus claves de API, la memoria del robot, el historial de cambios y la contraseña del panel.** No
> se puede deshacer. Antes, si quieres, devuelve el robot a la nube (ver «Volver a la nube de xiaozhi.me»).

Desde la carpeta `latiddo`:

```bash
docker compose down
sudo rm -rf datos piper/voces .env
```

Hace falta `sudo` porque el robot crea algunos archivos como root. Para liberar también el espacio de las
imágenes, usa `docker compose down --rmi all` en lugar de `docker compose down`. Después ya puedes borrar la
carpeta `latiddo`.

**Si pusiste Ollama a escuchar en la red** (ver «Un Ollama que ya tienes»), deshazlo en el equipo de Ollama:

```bash
sudo rm -f /etc/systemd/system/ollama.service.d/latiddo.conf && sudo systemctl daemon-reload && sudo systemctl restart ollama
```

> ⚠️ Mientras exista ese archivo, Ollama queda accesible **sin contraseña** desde la red de casa, aunque ya no uses
> Latiddo. Desinstalar Latiddo no lo quita: está en el equipo de Ollama, fuera de la carpeta `latiddo`.

</details>

<details>
<summary><b>Pruebas</b></summary>

```bash
docker compose build latiddo-panel
bash panel/tests/correr_todas.sh          # panel: 17 baterías en contenedores desechables y sin red
bash robot/pruebas/correr.sh              # robot: sin_cerebro, [limite], [sin-da], [memfix], [placa], [oido], [oido-gemini], OTA en español y música apagada
python3 herramientas/prueba_detectores.py # detectores de secretos del pre-commit: gitleaks (reglas de serie y propias) y comprobador
```

Las pruebas no tocan nada de lo que está en marcha:

- el panel usa tu `.config.yaml` en solo lectura o, si todavía no has instalado, la plantilla rellenada con
  valores de prueba;
- el robot siempre usa la plantilla.

</details>

<details>
<summary><b>Estructura del repositorio</b></summary>

    compose.yml            los 4 servicios (imágenes de terceros fijadas por digest; el panel se construye aquí)
    setup.sh               instalación (se puede repetir)
    robot/parches/         archivos que sustituyen a los del robot (MIT) · PARCHES.md explica cada uno
    robot/plugins/         música de concentración
    robot/proveedores/     «sin cerebro» (instalación nueva)
    robot/plantillas/      plantilla del .config.yaml y del prompt base
    robot/pruebas/         pruebas del lado del robot
    panel/                 el panel web (FastAPI) y sus pruebas
    herramientas/          voz 2 de Piper, comprobador de secretos y prueba de los detectores
    docs/                  imágenes del README
    datos/, piper/voces/   tu instalación (no van al repositorio)

</details>

## Licencia

[PolyForm Noncommercial 1.0.0](LICENSE): puedes usarlo, estudiarlo y modificarlo con fines **no comerciales**.
No es una licencia de código abierto. Las excepciones son:

- `robot/parches/` es MIT;
- los componentes de terceros conservan sus licencias, recogidas en [AVISOS_TERCEROS.md](AVISOS_TERCEROS.md) y
  en el panel (**Avanzado › Acerca de**, con la versión).

<details>
<summary><b>Licencias de terceros (resumen)</b></summary>

| Componente | Para qué | Licencia |
|---|---|---|
| xiaozhi-esp32-server | el robot | MIT |
| Vosk y el modelo `vosk-model-small-es-0.42` | oído local | Apache-2.0 |
| Piper (`piper-tts` 1.3.0) | voz local | GPL-3.0-or-later |
| piper-tts-http-server | servidor HTTP de la voz | MIT |
| Voz `es_ES-sharvard-medium` (y su voz 2) | voz por defecto | CC BY 3.0, con atribución |
| Resto de voces del catálogo | otras voces | la de cada una (algunas, solo no comercial) |
| edge-tts | voz EdgeTTS (desactivada) | LGPLv3 (salvo un archivo MIT) |
| FFmpeg 7.1.5 | comprobar emisoras | LGPL-3.0-or-later |
| FastAPI, Uvicorn, PyYAML, HTTPX, tzdata | el panel | MIT, BSD-3-Clause, MIT, BSD-3-Clause, Apache-2.0 |
| Imagen base python:3.12-slim | el panel | PSF License; Debian: licencias de cada paquete |
| Open-Meteo | el tiempo | datos CC BY 4.0; su API gratuita es para uso no comercial |
| gitleaks | hook pre-commit | MIT |

El detalle (atribuciones completas, voces del catálogo y servicios en línea) está en
[AVISOS_TERCEROS.md](AVISOS_TERCEROS.md).

</details>

Required Notice: Latiddo (hola@latiddo.com)

Por ahora no se aceptan contribuciones.
