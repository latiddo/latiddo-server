# [memfix] Parche del Panel Latiddo (10/12/2026) sobre core/providers/memory/mem_local_short/mem_local_short.py
# Montado desde data/mem_local_short.py (docker-compose.yml). Original intacto en data/mem_local_short.py.orig.
# Cambios marcados con [memfix]: prompt del resumen en espanol, sin temperature, carga desde cero por dispositivo.
from ..base import MemoryProviderBase, logger
import time
import json
import os
import yaml
from config.config_loader import get_project_dir
from config.manage_api_client import generate_and_save_chat_summary
import asyncio
from core.utils.util import check_model_key


# [memfix] Prompt del resumen en espanol (Panel Latiddo). Original en mem_local_short.py.orig
# [memfix] 10/12/2026: el resumen NO registra idiomas (el robot responde siempre en espanol)
short_term_memory_prompt = """
# Memoria del usuario

Eres el encargado de la memoria de un asistente de voz doméstico. Con la conversación y la memoria anterior (si la hay), escribe la memoria ACTUALIZADA del usuario para usarla en futuras conversaciones.

## Reglas
- Guarda solo lo útil y duradero que el usuario haya dicho: su nombre y cómo quiere que le llamen, gustos, personas y mascotas cercanas, planes y fechas, cosas pendientes y cómo prefiere que le respondan (salvo el idioma).
- Usa solo información de la conversación o de la memoria anterior. No inventes nada y no copies los ejemplos de este formato.
- Si un dato cambia, quédate con el nuevo. Conserva lo importante de la memoria anterior y quita lo caducado o irrelevante.
- No guardes contraseñas, claves, PIN ni datos bancarios.
- NUNCA guardes nada sobre idiomas: ni qué lenguas habla o entiende el usuario, ni en qué idioma ha hablado, ni en qué idioma responde o debe responder el asistente. El asistente responde SIEMPRE en español y eso no es un dato de la memoria. Si la memoria anterior menciona idiomas, quítalo.
- Sé breve: frases cortas, máximo unos 900 caracteres en total.
- Escribe todo en español.

## Formato
Responde SOLO con un JSON válido, sin explicaciones ni comentarios, con esta estructura (deja vacío lo que no sepas):
```json
{
  "perfil": {
    "nombre": "",
    "como_llamarle": "",
    "datos": []
  },
  "gustos": [],
  "personas": [],
  "eventos": [
    {"que": "", "cuando": ""}
  ],
  "pendientes": [],
  "preferencias": []
}
```
"""


def extract_json_data(json_code):
    start = json_code.find("```json")
    # 从start开始找到下一个```结束
    end = json_code.find("```", start + 1)
    # print("start:", start, "end:", end)
    if start == -1 or end == -1:
        try:
            jsonData = json.loads(json_code)
            return json_code
        except Exception as e:
            print("Error:", e)
        return ""
    jsonData = json_code[start + 7 : end]
    return jsonData


TAG = __name__


class MemoryProvider(MemoryProviderBase):
    def __init__(self, config, summary_memory):
        super().__init__(config)
        self.short_memory = ""
        self.save_to_file = True
        self.memory_path = get_project_dir() + "data/.memory.yaml"
        self.load_memory(summary_memory)

    def init_memory(
        self, role_id, llm, summary_memory=None, save_to_file=True, **kwargs
    ):
        super().init_memory(role_id, llm, **kwargs)
        self.save_to_file = save_to_file
        self.load_memory(summary_memory)

    def load_memory(self, summary_memory):
        # api获取到总结记忆后直接返回
        if summary_memory or not self.save_to_file:
            self.short_memory = summary_memory
            return

        # [memfix] partir de vacio: si se borra .memory.yaml (Panel Latiddo), no se arrastra la memoria anterior en RAM
        self.short_memory = ""
        all_memory = {}
        if os.path.exists(self.memory_path):
            with open(self.memory_path, "r", encoding="utf-8") as f:
                all_memory = yaml.safe_load(f) or {}
        if self.role_id in all_memory:
            self.short_memory = all_memory[self.role_id]

    def save_memory_to_file(self):
        all_memory = {}
        if os.path.exists(self.memory_path):
            with open(self.memory_path, "r", encoding="utf-8") as f:
                all_memory = yaml.safe_load(f) or {}
        all_memory[self.role_id] = self.short_memory
        with open(self.memory_path, "w", encoding="utf-8") as f:
            yaml.dump(all_memory, f, allow_unicode=True)

    async def save_memory(self, msgs, session_id=None):
        # 打印使用的模型信息
        model_info = getattr(self.llm, "model_name", str(self.llm.__class__.__name__))
        logger.bind(tag=TAG).debug(f"使用记忆保存模型: {model_info}")
        api_key = getattr(self.llm, "api_key", None)
        memory_key_msg = check_model_key("记忆总结专用LLM", api_key)
        if memory_key_msg:
            logger.bind(tag=TAG).error(memory_key_msg)
        if self.llm is None:
            logger.bind(tag=TAG).error("LLM is not set for memory provider")
            return None
        # [memfix] 12/12/2026: sin cerebro elegido (proveedor sin_cerebro) no se resume: su «resumen» sería la frase
        # «Todavía no tengo cerebro…» y sustituiría la memoria guardada.
        if type(self.llm).__module__.endswith("sin_cerebro"):
            logger.bind(tag=TAG).info("[memfix] sin cerebro elegido: no se guarda memoria")
            return None

        # [memfix] 16/12/2026: fuera los ejemplos temporales que mete el servidor (is_temporary: «给我讲个故事吧»…)
        # y los mensajes sin texto (llamadas a herramientas, respuestas de herramienta): el resumen solo ve la
        # conversación real. Antes, cada conexión guardaba «el usuario pidió un cuento».
        msgs = [m for m in msgs if not getattr(m, "is_temporary", False)
                and getattr(m, "role", None) in ("user", "assistant") and getattr(m, "content", None)]
        if len(msgs) < 2 or not any(m.role == "user" for m in msgs):
            return None

        msgStr = ""
        for msg in msgs:
            content = msg.content

            # Extract content from JSON format if present (for ASR with emotion/language tags)
            try:
                if content and content.strip().startswith("{") and content.strip().endswith("}"):
                    data = json.loads(content)
                    if "content" in data:
                        content = data["content"]
            except (json.JSONDecodeError, KeyError, TypeError):
                # If parsing fails, use original content
                pass

            if msg.role == "user":
                msgStr += f"User: {content}\n"
            elif msg.role == "assistant":
                msgStr += f"Assistant: {content}\n"
        if self.short_memory and len(self.short_memory) > 0:
            msgStr += "Memoria anterior:\n"  # [memfix]
            msgStr += self.short_memory

        # 当前时间
        time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        msgStr += f"\nFecha y hora actual: {time_str}"  # [memfix]

        if self.save_to_file:
            try:
                result = self.llm.response_no_stream(
                    short_term_memory_prompt,
                    msgStr,
                    max_tokens=2000,
                    # [memfix] sin temperature=0.2: Claude 5.5 la rechaza («temperature is deprecated»)
                )
                json_str = extract_json_data(result)
                json.loads(json_str)  # 检查json格式是否正确
                self.short_memory = json_str
                self.save_memory_to_file()
            except Exception as e:
                logger.bind(tag=TAG).error(f"Error in saving memory: {e}")
        else:
            # 当save_to_file为False时，调用Java端的聊天记录总结接口
            summary_id = session_id if session_id else self.role_id
            await generate_and_save_chat_summary(summary_id)
        logger.bind(tag=TAG).info(
            f"Save memory successful - Role: {self.role_id}, Session: {session_id}"
        )

        return self.short_memory

    async def query_memory(self, query: str) -> str:
        return self.short_memory
