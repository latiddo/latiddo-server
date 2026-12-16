# Parches del robot

El robot es [xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server) (MIT, de xinnan-tech).
Se usa su imagen **sin modificar** y **fijada por digest** (ver `compose.yml`). Estos archivos sustituyen a
algunos de los suyos dentro del contenedor, montados uno a uno. Licencia de esta carpeta: MIT (`LICENSE`).

`setup.sh` copia esta carpeta y `robot/plugins/` a `datos/robot/`, y `compose.yml` monta cada archivo desde allí
(el panel lee algunos para comprobar que el robot los tiene). Tras actualizar el repositorio, vuelve a ejecutar
`bash setup.sh`: solo copia lo que haya cambiado.

| Archivo | Sustituye a (dentro de la imagen) | Marca | Qué cambia |
|---|---|---|---|
| `asr_openai.py` | `core/providers/asr/openai.py` | `[oido]` | Oído en la nube (Groq, OpenAI): idioma fijo, tiempo máximo (8 s por defecto, `tiempo_maximo_s` entre 2 y 30) y, si la nube falla, esa misma frase la transcribe Vosk en local (`caida_vosk`). Manda la pista «Latiddo» (`prompt` de Whisper) para que escriba bien el nombre del robot; `pista: ""` la quita. |
| `asr_gemini.py` | — (nuevo: `core/providers/asr/gemini.py`, `type: gemini`) | `[oido-gemini]` | Oído con Gemini (`gemini-transcribe-1`, modo VERBATIM, audio en línea, idioma `es-ES`, vocabulario propio con la pista). Hereda del parche `[oido]`: mismo tiempo máximo y misma caída a Vosk, también ante clave rechazada, límite de uso (429) o respuesta vacía o bloqueada. |
| `openai.py` | `core/providers/llm/openai/openai.py` | `[limite]` `[sin-da]` | Si el cerebro responde 429 (límite de uso), el robot lo dice en voz en vez de quedarse callado. `[sin-da]`: quita la herramienta virtual `direct_answer` y los ejemplos temporales (ids `fewshot_*`) que el servidor añade a cada petición; con modelos grandes como Claude provocaban respuestas dobles, la segunda con palabras pegadas. `direct_answer: true` en el bloque del cerebro lo deja como de serie. |
| `plugin_executor.py` | `core/providers/tools/server_plugins/plugin_executor.py` | `[recorte]` | Sin funciones forzadas (calendario lunar y salida por intención): menos texto en cada petición al cerebro. |
| `tts_base.py` | `core/providers/tts/base.py` | `[focus]` `[placa]` | Reproduce una emisora continua (`stream:<url>`) para la música de concentración, solo si la URL está en la lista blanca del config. `[placa]`: el texto que se enseña en la pantalla del robot va sin saltos de línea (cada uno pasa a ser un espacio) ni markdown (`**`, `*`, `#`, `` ` ``); lo que se habla no cambia. |
| `mem_local_short.py` | `core/providers/memory/mem_local_short/mem_local_short.py` | `[memfix]` | Memoria local corta: resumen en español, sin `temperature` y carga desde cero por dispositivo. Sin cerebro elegido (`sin_cerebro`), no guarda nada: así la frase «Todavía no tengo cerebro…» nunca acaba en la memoria. El resumen solo lee la conversación real: ni los ejemplos temporales del servidor (`is_temporary`, como «给我讲个故事吧», que hacía creer que se había pedido un cuento) ni las llamadas a herramientas sin texto. |
| `get_weather.py` | `plugins_func/functions/get_weather.py` | — | El tiempo con Open-Meteo (sin clave), en español. |
| `ota_handler.py` | `core/api/ota_handler.py` | `[ota-es]` | Lo que ves al abrir la URL OTA en el navegador sale en español (solo esos 2 textos). |

Fuera de esta carpeta, y con la licencia del resto del repositorio:

- `robot/plugins/musica_foco.py` (plugin nuevo, `plugins_func/functions/musica_foco.py`): música de concentración.
  Con la música apagada, el panel deja solo su función `musica_apagada`, que contesta «La música de concentración
  está apagada. Puedes activarla en el panel de Latiddo.».
- `robot/proveedores/sin_cerebro/` (proveedor nuevo, `core/providers/llm/sin_cerebro`): instalación sin cerebro elegido.

## Diferencias con el original

`diffs/` tiene, para cada parche salvo `get_weather.py` (reescrito entero) y `asr_gemini.py` (nuevo), la diferencia con el archivo
original de la imagen fijada (generada al exportar). Para regenerar una a mano:

    IMG=$(sed -n 's/^ *image: *\(ghcr\.io\/xinnan-tech\/[^ ]*\).*$/\1/p' compose.yml)
    docker run --rm --entrypoint cat "$IMG" /opt/xiaozhi-esp32-server/core/providers/asr/openai.py | diff -u - robot/parches/asr_openai.py

## Pruebas

    bash robot/pruebas/correr.sh     # sin_cerebro, [limite], [sin-da], [memfix], [placa], [ota-es] y música apagada, [oido] y [oido-gemini], en contenedores desechables
