"""Crea una voz Piper de UN hablante a partir de un modelo multihablante.

Uso (lo llama piper_voz2.sh dentro de un contenedor desechable con onnx instalado):
    python -I alias_hablante.py <base sin .onnx> <alias sin .onnx> <id de hablante>

El robot (OpenAITTS de xiaozhi) solo envia `voice` a Piper, nunca `speaker`, y Piper usa el
hablante 0 si no se indica. Para poder elegir otro hablante por nombre de voz, la entrada `sid`
del grafo ONNX se sustituye por una constante y el .onnx.json pasa a num_speakers=1 (asi piper
no envia `sid`). El resultado suena igual que `--speaker <id>` con el modelo original.
"""
import json
import sys

import onnx
import onnxruntime
from onnx import TensorProto, helper

base, alias, hablante = sys.argv[1], sys.argv[2], int(sys.argv[3])

cfg = json.load(open(base + ".onnx.json", encoding="utf-8"))
if cfg.get("num_speakers", 1) <= hablante:
    sys.exit(f"El modelo tiene {cfg.get('num_speakers')} hablantes: no existe el {hablante}.")

m = onnx.load(base + ".onnx")
g = m.graph
if [i.name for i in g.input if i.name == "sid"] != ["sid"]:
    sys.exit("El modelo no tiene la entrada 'sid': no es multihablante.")
resto = [i for i in g.input if i.name != "sid"]
del g.input[:]
g.input.extend(resto)
g.initializer.append(helper.make_tensor("sid", TensorProto.INT64, [1], [hablante]))
onnx.checker.check_model(m)
onnx.save(m, alias + ".onnx")

entradas = [i.name for i in onnxruntime.InferenceSession(alias + ".onnx").get_inputs()]
if "sid" in entradas:
    sys.exit("El alias aun pide 'sid'.")

cfg["num_speakers"] = 1
cfg["speaker_id_map"] = {}
with open(alias + ".onnx.json", "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
print(f"ok: {alias} (hablante {hablante} fijo; entradas {entradas})")
