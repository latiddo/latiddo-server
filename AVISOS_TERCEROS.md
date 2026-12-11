# Avisos de terceros

Latiddo usa programas, modelos y servicios de otros. Cada uno conserva **su** licencia; la PolyForm
Noncommercial de este repositorio no se aplica a ellos. Ninguno se redistribuye dentro del repositorio salvo
donde se indica: las imágenes de Docker se descargan de sus registros y los modelos y voces se descargan al
instalar.

## Robot

- **xiaozhi-esp32-server** — MIT, Copyright (c) 2025 xinnan-tech.
  https://github.com/xinnan-tech/xiaozhi-esp32-server
  Imagen `ghcr.io/xinnan-tech/xiaozhi-esp32-server` sin modificar, fijada por digest. Los archivos de
  `robot/parches/` y `robot/plantillas/config.yaml.plantilla` derivan de los suyos (aviso MIT en
  `robot/parches/LICENSE`). Su README advierte que no ha pasado una evaluación de seguridad y no recomienda
  usarlo en producción: ver «Seguridad» en el README.
- **Vosk** (reconocimiento de voz local) — Apache-2.0. https://github.com/alphacep/vosk-api
  Viene dentro de la imagen del robot.
- **Modelo `vosk-model-small-es-0.42`** — Apache 2.0. https://alphacephei.com/vosk/models
  Lo descarga `setup.sh` (huella sha256 comprobada). No está en el repositorio.

## Voz local

- **Piper** (`piper-tts` 1.3.0) — GPL-3.0-or-later. https://github.com/OHF-Voice/piper1-gpl
- **piper-tts-http-server** (imagen `kamilkrawiec/piper-openai-tts`, servidor HTTP alrededor de Piper) — MIT,
  Kamil Krawiec. https://github.com/Kamil-Krawiec/piper-tts-http-server
  Se usa la imagen publicada, sin modificar y fijada por digest, como un programa aparte al que el robot y el
  panel llaman por HTTP.
- **Voz `es_ES-sharvard-medium`** — CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/).
  Voz Piper es_ES-sharvard-medium, entrenada con el corpus Sharvard: Aubanel, Vincent; García Lecumberri,
  María Luisa; Cooke, Martin (2014). Sharvard_IJA [sonido]. LISTA Consortium. https://doi.org/10.7488/ds/75.
  Licencia CC BY 3.0. Corpus descrito en https://doi.org/10.3109/14992027.2014.907507. Afinada a partir del
  modelo base hifi_tts_92 (Hi-Fi TTS, Bakhturina et al. 2021, https://arxiv.org/abs/2104.01497, CC BY 4.0).
  La descarga el servidor de Piper al instalar.
- **Voz `es_ES-sharvard-medium-voz2`** — la misma voz, la misma licencia (CC BY 3.0) y la misma atribución,
  **modificada por Latiddo: hablante fijo** (el hablante 1, la voz femenina «F», como constante en el grafo
  ONNX; su .onnx.json pasa a un solo hablante). La genera `setup.sh` en tu equipo con
  `herramientas/piper_voz2.sh`; no se distribuye. Los autores no respaldan esta modificación.
- **Resto de voces del catálogo del panel** (tarjeta Voz): no vienen instaladas ni en el repositorio; el
  servidor de Piper las descarga de Hugging Face (https://huggingface.co/rhasspy/piper-voices) cuando las
  eliges. Licencias según su MODEL_CARD oficial (revisadas el 11/12/2026):

  | Voz | Datos | Modelo base | Uso |
  |---|---|---|---|
  | `es_ES-davefx-medium` | CC0 (OHF-Voice/voice-datasets) | rdh, CC0 | libre |
  | `es_ES-carlfm-x_low` | dominio público (carlfm01/my-speech-datasets) | entrenada desde cero | libre |
  | `es_MX-ald-medium` | Unlicense (rmcpantoja/Ald_Mexican_Spanish_speech_dataset) | rdh, CC0 | libre |
  | `es_ES-mls_10246-low` | MLS, OpenSLR 94, CC BY 4.0 | Ryan, **CC BY-NC-SA 4.0** | solo no comercial |
  | `es_ES-mls_9972-low` | MLS, OpenSLR 94, CC BY 4.0 | Ryan, **CC BY-NC-SA 4.0** | solo no comercial |

  Fuera del catálogo publicado: `es_MX-claude-high` (su MODEL_CARD no enlaza un conjunto de datos sino una
  demo, así que el origen de las grabaciones no está documentado) y `es_AR-daniela-high` (afinada sobre la voz
  lessac, cuyos datos tienen una licencia de investigación que solo cubre a quien la firma).
- **Voz `es_ES-davefx-medium`** — CC0. La frase de prueba `panel/app/prueba_oido.wav` (incluida en el
  repositorio) está sintetizada con esta voz.

## Panel

- **edge-tts** — LGPLv3 (salvo un archivo MIT). https://github.com/rany2/edge-tts
  Se instala con pip al construir la imagen del panel, sin modificar. Solo se usa si eliges la voz «EdgeTTS»
  (desactivada por defecto): ver el aviso en el README.
- **FFmpeg 7.1.5** — LGPL-3.0-or-later. https://ffmpeg.org/
  Se compila al construir la imagen del panel (`panel/Dockerfile`, tarball oficial con su sha256 fijada), sin
  modificar y en versión mínima: solo red y audio, con OpenSSL (Apache-2.0) para https. Lo usa el panel para
  comprobar 2 s la emisora de la música antes de guardarla.
- **FastAPI** (MIT), **Uvicorn** (BSD-3-Clause), **PyYAML** (MIT), **HTTPX** (BSD-3-Clause), **tzdata**
  (Apache-2.0): se instalan con pip al construir el panel (`panel/requirements.txt`).
- Imagen base **python:3.12-slim** (Python: PSF License; Debian: licencias de cada paquete).

## Servicios en línea

- **Open-Meteo** (el tiempo, sin clave). Datos con licencia CC BY 4.0: «Weather data by Open-Meteo.com»
  (https://open-meteo.com/). Su API gratuita es para uso no comercial.
- **Cerebro y oído en la nube** (Claude, OpenAI, Gemini, DeepSeek, Groq): solo si los eliges en el panel y con
  tu propia cuenta y clave; se aplican las condiciones de cada proveedor.
- **Microsoft Edge (EdgeTTS)**: solo si lo activas; ver el aviso del README.
- **Música de concentración**: el repositorio no trae ninguna emisora. Si añades la tuya, respeta sus condiciones.

## Herramientas de desarrollo

- **gitleaks** — MIT. https://github.com/gitleaks/gitleaks
  Lo usa el hook `.githooks/pre-commit` (binario instalado o su imagen de Docker fijada por digest).
