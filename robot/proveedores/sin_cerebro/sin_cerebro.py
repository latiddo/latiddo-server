"""[sin_cerebro] Proveedor de LLM para una instalación nueva, cuando todavía no se ha elegido cerebro.

No llama a ningún servicio: a cualquier cosa que se le diga contesta, en voz, una frase fija
(LLM.SinCerebroLLM.frase del .config.yaml). Así el robot no se queda callado ni da un error.
Se monta como carpeta en core/providers/llm/sin_cerebro (compose.yml) y se elige con
selected_module.LLM: SinCerebroLLM (type: sin_cerebro). Al elegir un cerebro en el panel deja de usarse.
"""
from config.logger import setup_logging
from core.providers.llm.base import LLMProviderBase

TAG = __name__
logger = setup_logging()

FRASE = "Todavía no tengo cerebro. Abre el panel de Latiddo para elegirlo."


class LLMProvider(LLMProviderBase):
    def __init__(self, config=None):
        frase = (config or {}).get("frase") if isinstance(config, dict) else None
        self.frase = str(frase).strip() if isinstance(frase, str) and frase.strip() else FRASE
        logger.bind(tag=TAG).warning("[sin_cerebro] No hay cerebro elegido: el robot contestará «%s»" % self.frase)

    def response(self, session_id, dialogue, **kwargs):
        yield self.frase

    def response_with_functions(self, session_id, dialogue, functions=None, **kwargs):
        yield self.frase, None
