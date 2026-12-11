# Latiddo · servidor

El servidor de **Latiddo**, un robot de escritorio que conversa por voz. Corre en un ordenador de tu casa
(Ubuntu o Linux Mint) y trae:

- **el robot**: [xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server) con unos parches
  propios (`robot/parches/`), en español;
- **voz local** con Piper: el robot habla sin mandar el texto a ningún sitio;
- **oído local** con Vosk: entiende lo que dices sin internet;
- **un panel web** en tu red local para elegir el cerebro, la voz, el oído, la memoria y la personalidad sin
  tocar archivos.

Recién instalado, el robot **todavía no tiene cerebro**. Si le hablas, contesta «Todavía no tengo cerebro.
Abre el panel de Latiddo para elegirlo.». Lo eliges en el panel (ver «Primer uso»).

## Requisitos

- Ubuntu 22.04 o posterior, o un derivado como Linux Mint 21 o posterior.
- **Docker Engine con Compose v2**: `setup.sh` comprueba que estén, pero no los instala. Sigue la
  [guía oficial](https://docs.docker.com/engine/install/ubuntu/); en Linux Mint usa el código de la versión de
  Ubuntu en que se basa (`UBUNTU_CODENAME` en `/etc/os-release`). Después añade tu usuario al grupo docker con
  `sudo usermod -aG docker $USER` y vuelve a iniciar sesión.
- `python3` y `curl`, que vienen de serie en Ubuntu y Mint.
- Unos 2 GB libres en disco y 2 GB de RAM o más.
- Libres los puertos 8000 (robot), 8001 (voz), 8003 (OTA) y 8090 (panel).
- Internet durante la instalación, para descargar las imágenes, el modelo de Vosk y la voz.

## Instalación

    git clone <este repositorio> latiddo
    cd latiddo
    bash setup.sh

`setup.sh` hace esto:

1. Comprueba el equipo. Si falta algo, te dice cómo arreglarlo y se para.
2. Descarga el modelo de Vosk y comprueba su huella (sha256).
3. Crea `.env` con claves aleatorias, con permisos 600:
   - la contraseña del panel, que solo se muestra una vez;
   - el token interno del panel;
   - la clave de la voz local.
4. Crea `datos/robot/.config.yaml` a partir de `robot/plantillas/config.yaml.plantilla`, con la IP de tu equipo.
5. Construye el panel en tu equipo y arranca los cuatro contenedores. La primera vez tarda unos minutos más
   porque compila un ffmpeg mínimo para comprobar emisoras.
6. Prepara la voz.

Al terminar muestra la dirección del panel, el usuario y la contraseña. **Apunta la contraseña**: no se guarda
en ningún sitio. Para generar otra: `bash setup.sh --nueva-clave-panel`.

Puedes repetir `bash setup.sh` cuando quieras. Nunca sobrescribe un `.env` o un `.config.yaml` que ya existan.
Tus datos viven en `datos/` y `piper/voces/`; git no los sigue.

## Conectar el robot

En la configuración wifi del dispositivo (firmware xiaozhi), pon como dirección OTA:

    http://<IP de tu equipo>:8003/xiaozhi/ota/

`setup.sh` te muestra al final la dirección exacta. El robot recibe de ahí el websocket
`ws://<IP>:8000/xiaozhi/v1/`.

## Primer uso: elegir el cerebro

Abre el panel en `http://<IP>:8090`. En la tarjeta **Cerebro**:

1. elige el proveedor;
2. elige el modelo;
3. pega tu clave de API;
4. pulsa «Guardar y aplicar».

El panel prueba la clave antes de guardarla. Al aplicar, reinicia el robot (tarda unos segundos), así que hazlo cuando no estés hablando con él.

- **Claude, OpenAI, Gemini y DeepSeek**: de pago, con tu cuenta. Para conversar por voz conviene un modelo
  rápido (por ejemplo, Claude Haiku).
- **Groq, plan gratis**:
  - **Para el oído**, recomendado y funciona hoy: elige Groq en la tarjeta **Oído**. Si Groq falla o se pasa
    del límite, esa frase la entiende Vosk en local.
  - **Para el cerebro, hoy no cabe en el plan gratis.** Cada frase manda unos 13.000 tokens, porque incluye la
    descripción de las herramientas que envía el firmware del dispositivo, y el plan gratis admite unos 8.000
    por minuto. Será viable cuando el firmware recorte sus herramientas.

## La voz

Por defecto el robot habla con **Piper**, en tu equipo, con la voz «Sharvard · voz 2». En la tarjeta **Voz**
puedes cambiar de voz, de velocidad y de motor. Cada voz de Piper tiene su licencia: están todas en
[AVISOS_TERCEROS.md](AVISOS_TERCEROS.md) y en el panel, en **Avanzado › Acerca de**, con la atribución que pide
la voz Sharvard.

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

## Seguridad

Antes de instalarlo, ten en cuenta esto:

- **Solo para tu red local.** El panel (8090), el robot (8000 y 8003) y la voz (8001) usan HTTP sin cifrar. No
  abras esos puertos en el router ni los publiques en internet.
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
  - antes de cada cambio guarda una copia en `datos/robot/`, con permisos 600.

## Uso diario

    docker compose ps                         # estado
    docker compose logs -f xiaozhi-esp32-server   # registros del robot
    docker compose restart xiaozhi-esp32-server   # reiniciar el robot
    bash setup.sh                             # tras actualizar el repositorio (git pull)

## Pruebas

    docker compose build latiddo-panel
    bash panel/tests/correr_todas.sh          # panel: 13 baterías en contenedores desechables y sin red
    bash robot/pruebas/correr.sh              # robot: sin_cerebro, [limite] y [oido]
    python3 herramientas/prueba_detectores.py # detectores de secretos del pre-commit (gitleaks y comprobador)

Las pruebas no tocan nada de lo que está en marcha:

- el panel usa tu `.config.yaml` en solo lectura o, si todavía no has instalado, la plantilla rellenada con
  valores de prueba;
- el robot siempre usa la plantilla.

## Estructura

    compose.yml            los 4 servicios (imágenes de terceros fijadas por digest; el panel se construye aquí)
    setup.sh               instalación (se puede repetir)
    robot/parches/         archivos que sustituyen a los del robot (MIT) · PARCHES.md explica cada uno
    robot/plugins/         música de concentración
    robot/proveedores/     «sin cerebro» (instalación nueva)
    robot/plantillas/      plantilla del .config.yaml y del prompt base
    robot/pruebas/         pruebas del lado del robot
    panel/                 el panel web (FastAPI) y sus pruebas
    herramientas/          voz 2 de Piper, comprobador de secretos y prueba de los detectores
    datos/, piper/voces/   tu instalación (no van al repositorio)

## Licencia

[PolyForm Noncommercial 1.0.0](LICENSE): puedes usarlo, estudiarlo y modificarlo con fines **no comerciales**.
No es una licencia de código abierto. Las excepciones son:

- `robot/parches/` es MIT;
- los componentes de terceros conservan sus licencias, recogidas en [AVISOS_TERCEROS.md](AVISOS_TERCEROS.md) y
  en el panel (**Avanzado › Acerca de**, con la versión).

Required Notice: Latiddo (hola@latiddo.com)

Por ahora no se aceptan contribuciones.
