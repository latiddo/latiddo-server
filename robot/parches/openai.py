# [limite] Panel Latiddo 11/12/2026: aviso hablado cuando el proveedor devuelve 429 (límite de uso).
#   - 429 de cupo DIARIO  -> el robot dice MENSAJE_LIMITE_DIA
#   - 429 POR MINUTO      -> el robot dice MENSAJE_LIMITE_MINUTO
#   - otro 429 o cualquier otro error -> como siempre (se propaga y el robot dice system_error_response)
#   - un 429 se reintenta UNA vez como mucho, y solo si el proveedor pide esperar <= 10 s (el resto de
#     errores conserva los reintentos de serie del SDK). El resumen de memoria (response_no_stream)
#     nunca recibe el aviso: ahí el 429 se propaga como antes.
# [sin-da] Panel Latiddo 16/12/2026: el servidor añade a cada petición con herramientas la herramienta virtual
#   «direct_answer» (pensada para modelos pequeños) y unos ejemplos temporales (ids «fewshot_*», entre ellos
#   «给我讲个故事吧»). Con Claude salían respuestas DOBLES: texto normal + la misma respuesta dentro de direct_answer,
#   que además llega con palabras pegadas (connection.py recorta cada trozo con rstrip). Aquí, antes de llamar al
#   modelo, se quitan direct_answer y esos ejemplos: el modelo contesta en texto normal (el camino que el servidor
#   ya usa tras ejecutar una herramienta). «direct_answer: true» en el bloque del LLM lo deja como de serie.
# Original intacto al lado: openai.py.orig. Vuelta atrás: quitar el montaje en docker-compose.yml y recrear.
import json
import re

import httpx
import openai
from openai.types import CompletionUsage
from config.logger import setup_logging
from core.utils.util import check_model_key
from core.providers.llm.base import LLMProviderBase
from urllib.parse import urlparse

TAG = __name__
logger = setup_logging()

# 需要禁用思考模式的平台域名及其对应参数（默认关闭思考模式）
THINKING_DISABLED_DOMAINS = {
    "aliyuncs.com": {"enable_thinking": False},
    "deepseek.com": {"thinking": {"type": "disabled"}},
    "bigmodel.cn": {"thinking": {"type": "disabled"}},
    "moonshot.cn": {"thinking": {"type": "disabled"}},
    "volces.com": {"thinking": {"type": "disabled"}},
    "modelarts-maas.com": {"thinking": {"type": "disabled"}},
}

# 域名规则的模型名豁免表: 强制思考模型不接受该参数注入(如 MaaS glm-5.3 传 thinking 必 400)
THINKING_DISABLED_MODEL_EXCLUSIONS = {
    "modelarts-maas.com": ("glm-5.3",),
}


MENSAJE_LIMITE_DIA = "He llegado al límite gratis de hoy, prueba más tarde."  # [limite]
MENSAJE_LIMITE_MINUTO = "Espera un minuto y vuelve a preguntarme."  # [limite]
ESPERA_MAX_REINTENTO_429 = 10  # [limite] segundos
DIRECT_ANSWER = "direct_answer"  # [sin-da]
PREFIJO_FEWSHOT = "fewshot_"  # [sin-da] ids de las llamadas de ejemplo que mete connection.py


def _si(v) -> bool:  # [sin-da] true/yes/sí/1 del YAML
    return v is True or str(v).strip().lower() in ("true", "yes", "si", "sí", "1", "on")


def _id_llamada(tc):  # [sin-da]
    return tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)


def _textos_llamada(tc) -> set:  # [sin-da] valores de texto de los argumentos (p. ej. say_goodbye)
    fn = tc.get("function") if isinstance(tc, dict) else getattr(tc, "function", None)
    args = fn.get("arguments") if isinstance(fn, dict) else getattr(fn, "arguments", None)
    try:
        datos = json.loads(args or "{}")
    except (TypeError, ValueError):
        return set()
    return {v for v in datos.values() if isinstance(v, str)} if isinstance(datos, dict) else set()


def sin_direct_answer(functions):  # [sin-da]
    """Las herramientas sin direct_answer; None si no queda ninguna."""
    if not functions:
        return functions
    quedan = [f for f in functions if ((f or {}).get("function") or {}).get("name") != DIRECT_ANSWER]
    return quedan or None


def sin_fewshot(dialogue):  # [sin-da]
    """El diálogo sin los ejemplos temporales del servidor: la llamada de ejemplo (id fewshot_*), su respuesta de
    herramienta, el mensaje de usuario justo anterior y, si la sigue, la frase del asistente que repite su argumento
    («再见，下次再聊~»). Todo lo demás, igual y en el mismo orden."""
    quitar = set()
    for i, m in enumerate(dialogue):
        if m.get("role") != "assistant" or not m.get("tool_calls"):
            continue
        ids = [_id_llamada(tc) for tc in m["tool_calls"]]
        if not ids or not all(isinstance(x, str) and x.startswith(PREFIJO_FEWSHOT) for x in ids):
            continue
        quitar.add(i)
        if i > 0 and dialogue[i - 1].get("role") == "user":
            quitar.add(i - 1)
        textos = set().union(*(_textos_llamada(tc) for tc in m["tool_calls"]))
        j = i + 1
        while j < len(dialogue) and dialogue[j].get("role") == "tool" and str(dialogue[j].get("tool_call_id", "")) in ids:
            quitar.add(j)
            j += 1
        if j < len(dialogue) and dialogue[j].get("role") == "assistant" and not dialogue[j].get("tool_calls") \
                and dialogue[j].get("content") in textos:
            quitar.add(j)
    # respuestas de herramienta de ejemplo sueltas (por si el orden cambia)
    for i, m in enumerate(dialogue):
        if m.get("role") == "tool" and str(m.get("tool_call_id", "")).startswith(PREFIJO_FEWSHOT):
            quitar.add(i)
    return [m for i, m in enumerate(dialogue) if i not in quitar]


def _normalizar(texto: str) -> str:  # [limite]
    return re.sub(r"[\s_\-]+", "", texto.lower())


def tipo_limite(exc) -> str | None:  # [limite]
    """'dia' | 'minuto' | None, a partir del texto del error 429 del proveedor."""
    partes = [str(getattr(exc, "message", "") or "")]
    try:
        partes.append(json.dumps(getattr(exc, "body", None), ensure_ascii=False))
    except (TypeError, ValueError):
        pass
    t = _normalizar(" ".join(partes))
    # Groq «tokens per day (TPD)» / «requests per day (RPD)»; Gemini «...PerDay...»; OpenAI «per day»
    if "perday" in t or "(tpd)" in t or "(rpd)" in t or "daily" in t:
        return "dia"
    # Groq «(TPM)/(RPM)»; OpenAI «per min»; Anthropic «per-minute»; Gemini «...PerMinute...»
    if "permin" in t or "(tpm)" in t or "(rpm)" in t or "(itpm)" in t or "(otpm)" in t:
        return "minuto"
    return None


class _ClienteLatiddo(openai.OpenAI):  # [limite]
    """Igual que openai.OpenAI, pero un 429 solo se reintenta una vez y si la espera pedida es corta."""

    def _should_retry(self, response: httpx.Response) -> bool:
        if response.status_code == 429:
            if response.headers.get("x-should-retry") == "false":
                return False
            if response.request is not None and response.request.headers.get("x-stainless-retry-count", "0") != "0":
                return False
            espera = self._parse_retry_after_header(response.headers)
            return espera is None or espera <= ESPERA_MAX_REINTENTO_429
        return super()._should_retry(response)


class LLMProvider(LLMProviderBase):
    def __init__(self, config):
        self.model_name = config.get("model_name")
        # 可选实例级思考强度: off/disabled/none/disable | low/medium/high | 空/其他=按域名默认
        self.thinking_mode = str(config.get("thinking") or "").strip().lower()
        self.api_key = config.get("api_key")
        self.quitar_direct_answer = not _si(config.get("direct_answer"))  # [sin-da]
        if "base_url" in config:
            self.base_url = config.get("base_url")
        else:
            self.base_url = config.get("url")
        
        timeout_config = config.get("timeout")
        if isinstance(timeout_config, dict):
            # 细粒度超时配置
            custom_timeout = httpx.Timeout(
                pool=timeout_config.get("pool", 2.0),
                connect=timeout_config.get("connect", 3.0),
                write=timeout_config.get("write", 5.0),
                read=timeout_config.get("read", 60.0)
            )
        elif isinstance(timeout_config, (int, float)) and timeout_config > 0:
            # 兼容旧的单一超时配置（整数或浮点数）
            custom_timeout = httpx.Timeout(timeout_config)
        else:
            # 未配置或配置无效，使用默认值
            custom_timeout = httpx.Timeout(300)

        param_defaults = {
            "max_tokens": int,
            "temperature": lambda x: round(float(x), 1),
            "top_p": lambda x: round(float(x), 1),
            "frequency_penalty": lambda x: round(float(x), 1),
        }

        for param, converter in param_defaults.items():
            value = config.get(param)
            try:
                setattr(
                    self,
                    param,
                    converter(value) if value not in (None, "") else None,
                )
            except (ValueError, TypeError):
                setattr(self, param, None)

        logger.debug(
            f"意图识别参数初始化: {self.temperature}, {self.max_tokens}, {self.top_p}, {self.frequency_penalty}"
        )

        model_key_msg = check_model_key("LLM", self.api_key)
        if model_key_msg:
            logger.bind(tag=TAG).error(model_key_msg)
        self.client = _ClienteLatiddo(api_key=self.api_key, base_url=self.base_url, timeout=custom_timeout)  # [limite]

    @staticmethod
    def normalize_dialogue(dialogue):
        """自动修复 dialogue 中缺失 content 的消息"""
        for msg in dialogue:
            if "role" in msg and "content" not in msg:
                msg["content"] = ""
        return dialogue

    def _apply_thinking_disabled(self, request_params: dict):
        """思考模式控制: 实例配置(thinking)优先, 否则按域名默认表"""
        mode = getattr(self, "thinking_mode", "")
        if mode in ("keep", "passthrough", "default"):
            # 不干预: 既不发 thinking 参数也不查域名表(适用于强制思考/拒绝该参数的模型, 如 MaaS glm-5.3)
            return
        if mode in ("off", "disabled", "none", "disable"):
            request_params.setdefault("extra_body", {}).update({"thinking": {"type": "disabled"}})
            logger.bind(tag=TAG).info("思考强度=off: 已禁用思考模式(实例配置)")
            return
        if mode in ("low", "medium", "high"):
            request_params.setdefault("extra_body", {}).update(
                {"reasoning_effort": mode, "thinking": {"type": "enabled"}})
            logger.bind(tag=TAG).info(f"思考强度={mode}: reasoning_effort 已设置(实例配置)")
            return
        parsed_url = urlparse(self.base_url)
        domain = parsed_url.netloc
        model_name = (self.model_name or "").lower()
        for disabled_domain, params in THINKING_DISABLED_DOMAINS.items():
            if disabled_domain not in domain:
                continue
            exclusions = THINKING_DISABLED_MODEL_EXCLUSIONS.get(disabled_domain, ())
            if any(ex in model_name for ex in exclusions):
                logger.bind(tag=TAG).info(
                    f"域名 {domain} 命中禁思考规则, 但模型 {self.model_name} 强制思考且拒绝该参数, 跳过注入")
                break
            request_params.setdefault("extra_body", {}).update(params)
            logger.bind(tag=TAG).info(f"为域名 {domain} 禁用思考模式，参数: {params}")
            break

    def _aviso_limite(self, exc):  # [limite]
        tipo = tipo_limite(exc)
        if tipo is None:
            return None
        logger.bind(tag=TAG).warning(f"[limite] el proveedor devolvió 429 ({'cupo diario' if tipo == 'dia' else 'por minuto'}): se avisa por voz")
        return MENSAJE_LIMITE_DIA if tipo == "dia" else MENSAJE_LIMITE_MINUTO

    def response_no_stream(self, system_prompt, user_prompt, **kwargs):  # [limite] sin aviso hablado
        kwargs["_aviso_limite"] = False
        return super().response_no_stream(system_prompt, user_prompt, **kwargs)

    def response(self, session_id, dialogue, **kwargs):
        hablar_limite = kwargs.pop("_aviso_limite", True)  # [limite]
        dialogue = self.normalize_dialogue(dialogue)

        request_params = {
            "model": self.model_name,
            "messages": dialogue,
            "stream": True,
        }

        # 添加可选参数,只有当参数不为None时才添加
        optional_params = {
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
            "temperature": kwargs.get("temperature", self.temperature),
            "top_p": kwargs.get("top_p", self.top_p),
            "frequency_penalty": kwargs.get("frequency_penalty", self.frequency_penalty),
        }

        for key, value in optional_params.items():
            if value is not None:
                request_params[key] = value

        # 禁用思考模式
        self._apply_thinking_disabled(request_params)

        try:  # [limite]
            responses = self.client.chat.completions.create(**request_params)
        except openai.RateLimitError as exc:
            aviso = self._aviso_limite(exc) if hablar_limite else None
            if aviso is None:
                raise
            yield aviso
            return

        is_active = True
        try:            
            for chunk in responses:
                try:
                    delta = chunk.choices[0].delta if getattr(chunk, "choices", None) else None
                    content = getattr(delta, "content", "") if delta else ""
                except IndexError:
                    content = ""
                if content:
                    if "<think>" in content:
                        is_active = False
                        content = content.split("<think>")[0]
                    if "</think>" in content:
                        is_active = True
                        content = content.split("</think>")[-1]
                    if is_active:
                        yield content
        finally:
            responses.close()

    def response_with_functions(self, session_id, dialogue, functions=None, **kwargs):
        dialogue = self.normalize_dialogue(dialogue)
        if getattr(self, "quitar_direct_answer", True):  # [sin-da]
            functions = sin_direct_answer(functions)
            dialogue = sin_fewshot(dialogue)

        request_params = {
            "model": self.model_name,
            "messages": dialogue,
            "stream": True,
        }
        if functions:  # [sin-da] sin herramientas, ni la clave (como en response)
            request_params["tools"] = functions

        optional_params = {
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
            "temperature": kwargs.get("temperature", self.temperature),
            "top_p": kwargs.get("top_p", self.top_p),
            "frequency_penalty": kwargs.get("frequency_penalty", self.frequency_penalty),
        }

        for key, value in optional_params.items():
            if value is not None:
                request_params[key] = value

        # 禁用思考模式
        self._apply_thinking_disabled(request_params)

        try:  # [limite]
            stream = self.client.chat.completions.create(**request_params)
        except openai.RateLimitError as exc:
            aviso = self._aviso_limite(exc)
            if aviso is None:
                raise
            yield aviso, None
            return

        try:
            for chunk in stream:
                if getattr(chunk, "choices", None):
                    delta = chunk.choices[0].delta
                    content = getattr(delta, "content", "")
                    tool_calls = getattr(delta, "tool_calls", None)
                    yield content, tool_calls
                elif isinstance(getattr(chunk, "usage", None), CompletionUsage):
                    usage_info = getattr(chunk, "usage", None)
                    logger.bind(tag=TAG).info(
                        f"Token 消耗：输入 {getattr(usage_info, 'prompt_tokens', '未知')}，"
                        f"输出 {getattr(usage_info, 'completion_tokens', '未知')}，"
                        f"共计 {getattr(usage_info, 'total_tokens', '未知')}"
                    )
        finally:
            stream.close()
