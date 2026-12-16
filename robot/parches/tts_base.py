import os
import re
import math
import uuid
import queue
import asyncio
import threading
import traceback
import time  # [focus]
import select  # [focus]
import shutil  # [focus]
import subprocess  # [focus]

import opuslib_next  # [focus]
from opuslib_next import constants as opus_constants  # [focus]

from core.utils import p3
from datetime import datetime
from core.utils import textUtils
from typing import Callable, Any, Optional
from abc import ABC, abstractmethod
from config.logger import setup_logging
from core.utils import opus_encoder_utils
from core.utils.tts import MarkdownCleaner, convert_percentage_to_range
from core.utils.output_counter import add_device_output
from core.handle.reportHandle import enqueue_tts_report
from core.handle.sendAudioHandle import sendAudioMessage
from core.utils.util import audio_bytes_to_data_stream, audio_to_data_stream
from core.providers.tts.dto.dto import (
    TTSMessageDTO,
    SentenceType,
    ContentType,
    InterfaceType,
)

TAG = __name__
logger = setup_logging()

# [placa] Panel Latiddo 16/12/2026: el texto que se ENSEÑA en la placa (y de ahí en Telegram y en el portal) iba tal
# cual lo escribe el modelo: con saltos de línea (la placa los quita sin dejar espacio: «catetos.Con») y con markdown
# (**negrita**). Aquí solo se limpia ese texto de pantalla; lo que se HABLA sigue pasando por MarkdownCleaner como de
# serie. Cada salto de línea (o varios) pasa a ser un espacio; fuera **, *, #, ` (los títulos «# », los «* » de
# lista pasan a «- »). Un * suelto solo se quita si toca texto por UN lado (marca de cursiva: «*hola*»); con texto o
# espacio a los DOS lados se conserva: a*b, 3*4, a * b, 5 * a (16/12/2026).
_PLACA_CODIGO = re.compile(r"```[A-Za-z0-9_+-]*")  # [placa] la valla ``` y su etiqueta (```python)
_PLACA_TITULO = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.MULTILINE)  # [placa] «## Título» al principio de línea
_PLACA_VINETA = re.compile(r"^([ \t]*)\*[ \t]+", re.MULTILINE)  # [placa] «* elemento» -> «- elemento»
_PLACA_NEGRITA = re.compile(r"\*{2,}")  # [placa] ** / *** (negrita), aunque el par quede partido entre trozos
_PLACA_POR = re.compile(r"(?<=[\w²³)])\*(?=[\w(])")  # [placa] a*b, 3*4, x²*y: texto a los dos lados, se conserva
_PLACA_CURSIVA = re.compile(  # [placa] * que toca texto por un solo lado: «*hola», «adiós*» (cursiva, aunque quede partida)
    r"(?:(?<=^)|(?<=[\s(«\"'¿¡]))\*(?=\S)|(?<=\S)\*(?=$|[\s.,;:!?)»\"'])")
_PLACA_SALTOS = re.compile(r"[ \t]*(?:\r\n|\r|\n)[ \t\r\n]*")  # [placa] salto(s) de línea con sus espacios
_PLACA_ESPACIOS = re.compile(r"[ \t]{2,}")  # [placa]


def texto_placa(texto):  # [placa]
    """El texto para la pantalla de la placa: sin saltos de línea ni markdown (**, *, #, `)."""
    if not texto or not isinstance(texto, str):
        return texto
    t = _PLACA_CODIGO.sub("", texto).replace("`", "")
    t = _PLACA_TITULO.sub("", t)
    t = _PLACA_VINETA.sub(r"\1- ", t)
    t = _PLACA_NEGRITA.sub("", t)
    t = _PLACA_POR.sub("\x00", t)  # [placa] se aparta mientras se quitan las cursivas
    t = _PLACA_CURSIVA.sub("", t).replace("\x00", "*")
    t = _PLACA_SALTOS.sub(" ", t)
    t = _PLACA_ESPACIOS.sub(" ", t)
    return t.strip()

# [focus] Musica de concentracion: radio en directo por la rama "stream:<url>" de ContentType.FILE.
# La URL solo se acepta si esta en plugins.musica_foco.urls (lista blanca del .config.yaml).
FOCUS_STREAM_PREFIX = "stream:"
FOCUS_FRAME_MS = 60  # [focus] = AUDIO_FRAME_DURATION de sendAudioHandle (el robot espera tramas de 60 ms)
FOCUS_BITRATE = 32000  # [focus] Opus propio para musica (el de voz es 24 kbps y SIGNAL_VOICE)
FOCUS_ADELANTO_MAX = 1.0  # [focus] s que el productor puede ir por delante del tiempo real
FOCUS_SIN_DATOS_MAX = 20.0  # [focus] s sin un solo byte de ffmpeg => se da por perdida la emisora
FOCUS_MAX_MINUTOS_DEF = 30  # [focus] plugins.musica_foco.max_minutos por defecto
FOCUS_ESPERA_SALIDA = 1.0  # [focus] s de gracia tras terminate antes del kill


class TTSProviderBase(ABC):
    def __init__(self, config, delete_audio_file):
        self.interface_type = InterfaceType.NON_STREAM
        self.conn = None
        self.delete_audio_file = delete_audio_file
        self.audio_file_type = "wav"
        self.output_file = config.get("output_dir", "tmp/")
        self.tts_timeout = float(config.get("tts_timeout", 15))
        if not math.isfinite(self.tts_timeout) or self.tts_timeout <= 0:
            raise ValueError("tts_timeout must be a positive finite number")
        self.tts_text_queue = queue.Queue()
        self.tts_audio_queue = queue.Queue()
        self.tts_audio_first_sentence = True
        self.before_stop_play_files = []
        self.report_on_last = False
        # sentence_id 到文本的映射，用于流式TTS获取正确的字幕文本
        self._sentence_text_map = {}
        # 加载替换词，用于一次性正则替换
        raw_words = config.get("correct_words", [])
        self.correct_words = {}
        for item in raw_words:
            parts = item.split("|", 1)
            if len(parts) == 2:
                self.correct_words[parts[0]] = parts[1]
        # 构建正则表达式，使用最长匹配优先（排序后转义拼接）
        if self.correct_words:
            # 按key长度降序排列，长的先匹配，避免短词部分干扰
            sorted_keys = sorted(self.correct_words.keys(), key=len, reverse=True)
            pattern_str = "|".join(re.escape(k) for k in sorted_keys)
            self._correct_words_pattern = re.compile(pattern_str)
            # 构建反向替换正则，用于将TTS服务返回的替换后文本还原为原始文本（字幕显示）
            reverse_map = {v: k for k, v in self.correct_words.items()}
            sorted_reverse_keys = sorted(reverse_map.keys(), key=len, reverse=True)
            reverse_pattern_str = "|".join(re.escape(k) for k in sorted_reverse_keys)
            self._reverse_words_pattern = re.compile(reverse_pattern_str)
            self._reverse_words_map = reverse_map
            # 流式滑动窗口：按首字分组的替换词字典，用于快速查找
            self._words_by_first_char = {}
            for key in sorted_keys:  # 使用已按长度降序排列的keys，确保长词优先匹配
                first_char = key[0] if key else ""
                if first_char not in self._words_by_first_char:
                    self._words_by_first_char[first_char] = []
                self._words_by_first_char[first_char].append(key)
        else:
            self._correct_words_pattern = None
            self._reverse_words_pattern = None
            self._reverse_words_map = None

        # 流式滑动窗口：待匹配的缓存文本
        self._pending_prefix = ""
        self.tts_text_buff = []
        self.punctuations = (
            "。",
            "？",
            "?",
            "！",
            "!",
            "；",
            ";",
            "：",
        )
        self.first_sentence_punctuations = (
            "，",
            "~",
            "、",
            ",",
            "。",
            "？",
            "?",
            "！",
            "!",
            "；",
            ";",
            "：",
        )
        self.tts_stop_request = False
        self.processed_chars = 0
        self.is_first_sentence = True

    def generate_filename(self, extension=".wav"):
        return os.path.join(
            self.output_file,
            f"tts-{datetime.now().date()}@{uuid.uuid4().hex}{extension}",
        )

    def handle_opus(self, opus_data: bytes):
        logger.bind(tag=TAG).debug(f"推送数据到队列里面帧数～～ {len(opus_data)}")
        self.tts_audio_queue.put((SentenceType.MIDDLE, opus_data, None, getattr(self, 'current_sentence_id', None)))

    def handle_audio_file(self, file_audio: bytes, text):
        self.before_stop_play_files.append((file_audio, text))

    def to_tts_stream(self, text, opus_handler: Callable[[bytes], None] = None) -> None:
        # 保留原始文本用于显示/上报
        original_text = texto_placa(text)  # [placa] lo que se enseña, limpio
        text = MarkdownCleaner.clean_markdown(text)
        # 使用正则一次性替换，避免重复遍历和部分匹配问题
        if self._correct_words_pattern:
            text = self._correct_words_pattern.sub(lambda m: self.correct_words[m.group(0)], text)
        max_repeat_time = 5
        if self.delete_audio_file:
            # 需要删除文件的直接转为音频数据
            while max_repeat_time > 0:
                try:
                    audio_bytes = asyncio.run(self.text_to_speak(text, None))
                    if audio_bytes:
                        # 使用原始文本用于显示/上报
                        self.tts_audio_queue.put((SentenceType.FIRST, None, original_text, getattr(self, 'current_sentence_id', None)))
                        audio_bytes_to_data_stream(
                            audio_bytes,
                            file_type=self.audio_file_type,
                            is_opus=True,
                            callback=opus_handler,
                            sample_rate=self.conn.sample_rate,
                            opus_encoder=self.opus_encoder,
                        )
                        break
                    else:
                        max_repeat_time -= 1
                except Exception as e:
                    logger.bind(tag=TAG).warning(
                        f"语音生成失败{5 - max_repeat_time + 1}次: {original_text}，错误: {e}"
                    )
                    max_repeat_time -= 1
            if max_repeat_time > 0:
                logger.bind(tag=TAG).info(
                    f"语音生成成功: {original_text}，重试{5 - max_repeat_time}次"
                )
            else:
                logger.bind(tag=TAG).error(
                    f"语音生成失败: {original_text}，请检查网络或服务是否正常"
                )
            return None
        else:
            tmp_file = self.generate_filename()
            try:
                while not os.path.exists(tmp_file) and max_repeat_time > 0:
                    try:
                        asyncio.run(self.text_to_speak(text, tmp_file))
                    except Exception as e:
                        logger.bind(tag=TAG).warning(
                            f"语音生成失败{5 - max_repeat_time + 1}次: {original_text}，错误: {e}"
                        )
                        # 未执行成功，删除文件
                        if os.path.exists(tmp_file):
                            os.remove(tmp_file)
                        max_repeat_time -= 1

                if max_repeat_time > 0:
                    logger.bind(tag=TAG).info(
                        f"语音生成成功: {original_text}:{tmp_file}，重试{5 - max_repeat_time}次"
                    )
                else:
                    logger.bind(tag=TAG).error(
                        f"语音生成失败: {original_text}，请检查网络或服务是否正常"
                    )
                self.tts_audio_queue.put((SentenceType.FIRST, None, original_text, getattr(self, 'current_sentence_id', None)))
                self._process_audio_file_stream(tmp_file, callback=opus_handler)
            except Exception as e:
                logger.bind(tag=TAG).error(f"Failed to generate TTS file: {e}")
                return None
    
    def to_tts(self, text):
        # 保留原始文本用于日志/显示
        original_text = texto_placa(text)  # [placa] lo que se enseña, limpio
        text = MarkdownCleaner.clean_markdown(text)
        if self._correct_words_pattern:
            text = self._correct_words_pattern.sub(lambda m: self.correct_words[m.group(0)], text)
        max_repeat_time = 5
        if self.delete_audio_file:
            # 需要删除文件的直接转为音频数据
            while max_repeat_time > 0:
                try:
                    audio_bytes = asyncio.run(self.text_to_speak(text, None))
                    if audio_bytes:
                        audio_datas = []
                        audio_bytes_to_data_stream(
                            audio_bytes,
                            file_type=self.audio_file_type,
                            is_opus=True,
                            callback=lambda data: audio_datas.append(data),
                            sample_rate=self.conn.sample_rate,
                        )
                        return audio_datas
                    else:
                        max_repeat_time -= 1
                except Exception as e:
                    logger.bind(tag=TAG).warning(
                        f"语音生成失败{5 - max_repeat_time + 1}次: {original_text}，错误: {e}"
                    )
                    max_repeat_time -= 1
            if max_repeat_time > 0:
                logger.bind(tag=TAG).info(
                    f"语音生成成功: {original_text}，重试{5 - max_repeat_time}次"
                )
            else:
                logger.bind(tag=TAG).error(
                    f"语音生成失败: {original_text}，请检查网络或服务是否正常"
                )
            return None
        else:
            tmp_file = self.generate_filename()
            try:
                while not os.path.exists(tmp_file) and max_repeat_time > 0:
                    try:
                        asyncio.run(self.text_to_speak(text, tmp_file))
                    except Exception as e:
                        logger.bind(tag=TAG).warning(
                            f"语音生成失败{5 - max_repeat_time + 1}次: {original_text}，错误: {e}"
                        )
                        # 未执行成功，删除文件
                        if os.path.exists(tmp_file):
                            os.remove(tmp_file)
                        max_repeat_time -= 1

                if max_repeat_time > 0:
                    logger.bind(tag=TAG).info(
                        f"语音生成成功: {original_text}:{tmp_file}，重试{5 - max_repeat_time}次"
                    )
                else:
                    logger.bind(tag=TAG).error(
                        f"语音生成失败: {original_text}，请检查网络或服务是否正常"
                    )

                return tmp_file
            except Exception as e:
                logger.bind(tag=TAG).error(f"Failed to generate TTS file: {e}")
                return None

    @abstractmethod
    async def text_to_speak(self, text, output_file):
        pass

    def audio_to_pcm_data_stream(
        self, audio_file_path, callback: Callable[[Any], Any] = None
    ):
        """音频文件转换为PCM编码"""
        return audio_to_data_stream(audio_file_path, is_opus=False, callback=callback, sample_rate=self.conn.sample_rate, opus_encoder=None)

    def audio_to_opus_data_stream(
        self, audio_file_path, callback: Callable[[Any], Any] = None
    ):
        """音频文件转换为Opus编码"""
        return audio_to_data_stream(audio_file_path, is_opus=True, callback=callback, sample_rate=self.conn.sample_rate, opus_encoder=self.opus_encoder)

    def tts_one_sentence(
        self,
        conn,
        content_type,
        content_detail=None,
        content_file=None,
        sentence_id=None,
    ):
        """发送一句话"""
        if not sentence_id:
            if conn.sentence_id:
                sentence_id = conn.sentence_id
            else:
                sentence_id = str(uuid.uuid4().hex)
                conn.sentence_id = sentence_id
        # 对于单句的文本，进行分段处理
        segments = re.split(r"([。！？!?；;\n])", content_detail)
        for seg in segments:
            self.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=sentence_id,
                    sentence_type=SentenceType.MIDDLE,
                    content_type=content_type,
                    content_detail=seg,
                    content_file=content_file,
                )
            )

    async def open_audio_channels(self, conn):
        self.conn = conn

        # 根据conn的sample_rate创建编码器，如果子类已经创建则不覆盖（IndexTTS接口返回为24kHZ-待重采样处理）
        if not hasattr(self, 'opus_encoder') or self.opus_encoder is None:
            self.opus_encoder = opus_encoder_utils.OpusEncoderUtils(
                sample_rate=conn.sample_rate, channels=1, frame_size_ms=60
            )

        # tts 消化线程
        self.tts_priority_thread = threading.Thread(
            target=self.tts_text_priority_thread, daemon=True
        )
        self.tts_priority_thread.start()

        # 音频播放 消化线程
        self.audio_play_priority_thread = threading.Thread(
            target=self._audio_play_priority_thread, daemon=True
        )
        self.audio_play_priority_thread.start()

    def store_tts_text(self, sentence_id, text):
        """存储指定 sentence_id 对应的文本，用于流式TTS获取正确的字幕文本

        Args:
            sentence_id: 会话ID
            text: 要存储的文本
        """
        if sentence_id and text:
            self._sentence_text_map[sentence_id] = text
            # 只保留最近 5 个，防止内存泄漏
            if len(self._sentence_text_map) > 5:
                oldest = next(iter(self._sentence_text_map))
                del self._sentence_text_map[oldest]

    def get_tts_text(self, sentence_id):
        """获取指定 sentence_id 对应的文本

        Args:
            sentence_id: 会话ID

        Returns:
            str: 对应的文本，如果不存在返回 None
        """
        return self._sentence_text_map.get(sentence_id)

    def clear_tts_text(self, sentence_id):
        """清除指定 sentence_id 的文本

        Args:
            sentence_id: 会话ID
        """
        if sentence_id in self._sentence_text_map:
            del self._sentence_text_map[sentence_id]

    def _restore_original_text(self, text):
        if not self._reverse_words_pattern or not text:
            return text
        return self._reverse_words_pattern.sub(
            lambda m: self._reverse_words_map[m.group(0)], text
        )

    # 这里默认是非流式的处理方式
    # 流式处理方式请在子类中重写
    def tts_text_priority_thread(self):
        while not self.conn.stop_event.is_set():
            try:
                message = self.tts_text_queue.get(timeout=1)
                if self.conn.client_abort:
                    logger.bind(tag=TAG).info("收到打断信息，终止TTS文本处理线程")
                    continue
                # 过滤旧消息：检查sentence_id是否匹配
                if message.sentence_id != self.conn.sentence_id:
                    continue
                if message.sentence_type == SentenceType.FIRST:
                    self.current_sentence_id = message.sentence_id
                    self.tts_stop_request = False
                    self.processed_chars = 0
                    self.tts_text_buff = []
                    self.is_first_sentence = True
                    self.tts_audio_first_sentence = True
                elif ContentType.TEXT == message.content_type:
                    self.tts_text_buff.append(message.content_detail)
                    segment_text = self._get_segment_text()
                    if segment_text:
                        self.to_tts_stream(segment_text, opus_handler=self.handle_opus)
                elif ContentType.FILE == message.content_type:
                    self._process_remaining_text_stream(opus_handler=self.handle_opus)
                    tts_file = message.content_file
                    # [focus] "stream:<url>": radio en directo; bloquea este hilo hasta que algo la pare,
                    # asi el LAST del turno (y el "tts stop") llega cuando acaba la musica, como con play_music.
                    if tts_file and tts_file.startswith(FOCUS_STREAM_PREFIX):
                        self._process_live_stream(
                            tts_file[len(FOCUS_STREAM_PREFIX):], callback=self.handle_opus
                        )
                    elif tts_file and os.path.exists(tts_file):
                        self._process_audio_file_stream(
                            tts_file, callback=self.handle_opus
                        )
                if message.sentence_type == SentenceType.LAST:
                    self._process_remaining_text_stream(opus_handler=self.handle_opus)
                    self.tts_audio_queue.put(
                        (message.sentence_type, [], message.content_detail, message.sentence_id)
                    )

            except queue.Empty:
                continue
            except Exception as e:
                logger.bind(tag=TAG).error(
                    f"处理TTS文本失败: {str(e)}, 类型: {type(e).__name__}, 堆栈: {traceback.format_exc()}"
                )
                continue

    def _audio_play_priority_thread(self):
        # 需要上报的文本和音频列表
        enqueue_text = None
        enqueue_audio = []
        while not self.conn.stop_event.is_set():
            text = None
            try:
                try:
                    item = self.tts_audio_queue.get(timeout=0.1)
                    if len(item) == 4:
                        sentence_type, audio_datas, text, sentence_id = item
                    else:
                        sentence_type, audio_datas, text = item
                        sentence_id = None
                except queue.Empty:
                    if self.conn.stop_event.is_set():
                        break
                    continue

                if self.conn.client_abort:
                    logger.bind(tag=TAG).debug("收到打断信号，跳过当前音频数据")
                    enqueue_text, enqueue_audio = None, []
                    continue

                # 收到下一个文本开始或会话结束时进行上报
                if sentence_type is not SentenceType.MIDDLE:
                    if self.report_on_last:
                        # 累积模式：适用于全程只有一个语音流的TTS（如seed-tts-2.0）
                        # FIRST时只记录文本，音频持续累积，仅在LAST时统一上报
                        if text:
                            enqueue_text = text
                        if sentence_type == SentenceType.LAST:
                            enqueue_tts_report(self.conn, enqueue_text, enqueue_audio)
                            enqueue_audio = []
                            enqueue_text = None
                    else:
                        # 非累积模式：每个句子分别上报
                        if enqueue_text is not None:
                            enqueue_tts_report(self.conn, enqueue_text, enqueue_audio)
                        enqueue_audio = []
                        enqueue_text = text

                # 收集上报音频数据
                if isinstance(audio_datas, bytes):
                    enqueue_audio.append(audio_datas)

                # 发送音频
                future = asyncio.run_coroutine_threadsafe(
                    sendAudioMessage(self.conn, sentence_type, audio_datas, text, sentence_id),
                    self.conn.loop,
                )
                future.result()

                # 记录输出和报告
                if self.conn.max_output_size > 0 and text:
                    add_device_output(self.conn.headers.get("device-id"), len(text))

            except Exception as e:
                logger.bind(tag=TAG).error(f"audio_play_priority_thread: {text} {e}")

    async def start_session(self, session_id):
        pass

    async def finish_session(self, session_id):
        pass

    async def close(self):
        """资源清理方法"""
        self._sentence_text_map.clear()
        if hasattr(self, "ws") and self.ws:
            await self.ws.close()

    # 右引号/右括号，以及它们对应的左侧符号
    _QUOTE_PAIRS = (
        ("「", "」"),
        ("『", "』"),
        ("“", "”"),
        ('"', '"'),
        ("（", "）"),
        ("《", "》"),
        ("«", "»"),
        ("„", "“"),
        ("【", "】"),
        ("〈", "〉"),
        ("［", "］"),
        ("[", "]"),
    )
    # 注意：“（U+201C）有双重语义：中文里是开引号（对应 ”），
    # 德语 „…“ 里是闭引号；二者冲突时计数法无法兼顾，
    # 德语句子的切分只能靠“不平衡就顺延”保守处理（最终由 flush 兜底）。
    _CLOSERS = '」』”》）"»“】〉］]'
    _QUOTE_CHARS = "".join(ch for pair in _QUOTE_PAIRS for ch in pair)

    # [ttsfix] Primer trozo: no cortar antes de este numero de caracteres.
    _FIRST_SEGMENT_MIN_CHARS = 30
    # [ttsfix] Signos finales que se conservan al limpiar cada trozo (entonacion).
    _KEEP_END_PUNCT = "?!？！"

    # [ttsfix] Portado del repo mas nuevo (+ punto y ":" ASCII):
    # separadores dentro de un numero no son punto de corte: 7,7 / 1.280 / 15:30.
    _NUMERIC_COMMAS = frozenset(",，.")
    _NUMERIC_COLONS = frozenset("：:")

    @classmethod
    def _is_numeric_separator(cls, text: str, index: int) -> bool:
        """Coma/punto/dos puntos entre digitos no es fin de frase.

        Si el separador va justo tras un digito y aun no ha llegado el
        siguiente caracter, tampoco se corta (streaming): se espera a ver
        si sigue un digito.
        """
        if index <= 0 or not text[index - 1].isdigit():
            return False
        ch = text[index]
        if ch not in cls._NUMERIC_COMMAS and ch not in cls._NUMERIC_COLONS:
            return False
        return index + 1 >= len(text) or text[index + 1].isdigit()

    @classmethod
    def _clean_segment(cls, raw: str) -> str:
        """[ttsfix] Como get_string_no_punctuation_or_emoji, pero conserva
        un ? o ! final para que el TTS entone pregunta/exclamacion."""
        cleaned = textUtils.get_string_no_punctuation_or_emoji(raw)
        if not cleaned or cleaned[-1] in cls._KEEP_END_PUNCT:
            return cleaned
        end = len(raw)
        while end > 0 and textUtils.is_punctuation_or_emoji(raw[end - 1]):
            end -= 1
        for ch in raw[end:]:
            if ch in cls._KEEP_END_PUNCT:
                return cleaned + ch
        return cleaned

    @classmethod
    def _quote_safe_cut(cls, text: str, pos: int, punctuations) -> int:
        """避免在引号内切分（如 「わぁ！」って / “好！”他说）。

        候选位置之后紧跟的右引号和句末标点一并带走；若候选位于未闭合的引号内，
        或右引号后句子还在继续，则顺延到下一个标点；都不安全时返回 -1，等待更多文本。
        """
        if not any(ch in cls._QUOTE_CHARS for ch in text):
            # 全文不含引号/括号：不存在未闭合引号，右引号也无需携带，候选位置必然安全
            return pos
        candidates = [pos] + [
            i
            for i, ch in enumerate(text)
            if i > pos and ch in punctuations and not cls._is_numeric_separator(text, i)
        ]
        for candidate in candidates:
            end = candidate + 1
            carried_closer = False
            while end < len(text) and (
                text[end] in cls._CLOSERS or text[end] in punctuations
            ):
                if text[end] in cls._CLOSERS:
                    carried_closer = True
                end += 1
            segment = text[:end]
            # 前后配对的引号（「」等）用计数差检测；前后同符的引号（"）用奇偶检测
            balanced = True
            for opener, closer in cls._QUOTE_PAIRS:
                n_open = segment.count(opener)
                if opener == closer:
                    if n_open % 2:
                        balanced = False
                        break
                elif n_open > segment.count(closer):
                    balanced = False
                    break
            if not balanced:
                continue
            if carried_closer and (end == len(text) or not text[end].isspace()):
                # 右引号之后句子还在继续（「…」って、“…”他说），或暂时看不到后文
                continue
            return end - 1
        return -1

    def _get_segment_text(self) -> Optional[str]:
        # 合并当前全部文本并处理未分割部分
        full_text = "".join(self.tts_text_buff)
        current_text = full_text[self.processed_chars :]  # 从未处理的位置开始
        last_punct_pos = -1

        # 根据是否是第一句话选择不同的标点符号集合
        punctuations_to_use = (
            self.first_sentence_punctuations
            if self.is_first_sentence
            else self.punctuations
        )

        # 取每种标点最后出现位置的最早者作为切分点（与逐个 rfind 再取最小值等价）
        # [ttsfix] primer trozo: ignorar signos antes de _FIRST_SEGMENT_MIN_CHARS
        min_pos = self._FIRST_SEGMENT_MIN_CHARS - 1 if self.is_first_sentence else 0
        last_seen = {}
        for i, ch in enumerate(current_text):
            if (
                i >= min_pos
                and ch in punctuations_to_use
                and not self._is_numeric_separator(current_text, i)
            ):
                last_seen[ch] = i
        last_punct_pos = min(last_seen.values(), default=-1)

        cut_pos = -1
        if last_punct_pos != -1:
            cut_pos = self._quote_safe_cut(
                current_text, last_punct_pos, punctuations_to_use
            )
        if cut_pos != -1:
            segment_text_raw = current_text[: cut_pos + 1]
            segment_text = self._clean_segment(segment_text_raw)
            self.processed_chars += len(segment_text_raw)  # 更新已处理字符位置

            # 如果是第一句话，在找到第一个逗号后，将标志设置为False
            if self.is_first_sentence:
                self.is_first_sentence = False

            return segment_text
        elif self.tts_stop_request and current_text:
            segment_text = current_text
            self.is_first_sentence = True  # 重置标志
            return segment_text
        else:
            return None

    def _process_audio_file_stream(
        self, tts_file, callback: Callable[[Any], Any]
    ) -> None:
        """处理音频文件并转换为指定格式

        Args:
            tts_file: 音频文件路径
            callback: 文件处理函数
        """
        if tts_file.endswith(".p3"):
            p3.decode_opus_from_file_stream(tts_file, callback=callback)
        elif self.conn.audio_format == "pcm":
            self.audio_to_pcm_data_stream(tts_file, callback=callback)
        else:
            self.audio_to_opus_data_stream(tts_file, callback=callback)

        if (
            self.delete_audio_file
            and tts_file is not None
            and os.path.exists(tts_file)
            and tts_file.startswith(self.output_file)
        ):
            os.remove(tts_file)

    # [focus] ------------------------------------------------------------------------------------------
    # Musica de concentracion. Probado antes en un prototipo (herramientas/musica-prototipo del panel):
    #  - ffmpeg con -reconnect lee la emisora -> PCM mono s16le a conn.sample_rate -> tramas de 60 ms;
    #  - Opus PROPIO (32 kbps, SIGNAL_MUSIC), independiente del codificador de voz (que guarda estado);
    #  - ritmo por reloj: como mucho FOCUS_ADELANTO_MAX s por delante (la emisora llega a rafagas);
    #  - la parada se comprueba EN CADA TRAMA (y cada 0,1 s mientras se esperan datos);
    #  - al parar: primero se cierra nuestra tuberia (si no, ffmpeg bloqueado escribiendo no atiende
    #    SIGTERM), luego terminate y kill de respaldo (en plena reconexion tampoco atiende SIGTERM).
    def _focus_config(self):
        """[focus] (lista blanca de URLs, duracion maxima en s) de plugins.musica_foco del config."""
        cfg = (((self.conn.config or {}).get("plugins") or {}).get("musica_foco")) or {}
        urls = [str(u).strip() for u in (cfg.get("urls") or []) if str(u).strip()]
        try:
            max_min = float(cfg.get("max_minutos", FOCUS_MAX_MINUTOS_DEF))
        except (TypeError, ValueError):
            max_min = FOCUS_MAX_MINUTOS_DEF
        if not math.isfinite(max_min) or max_min <= 0:
            max_min = FOCUS_MAX_MINUTOS_DEF
        return urls, max_min * 60

    def _process_live_stream(self, url: str, callback: Callable[[Any], Any]) -> str:
        """[focus] Reproduce una emisora en directo hasta que algo la pare. Devuelve el motivo del fin:
        url_no_permitida, sin_ffmpeg, ffmpeg_no_arranca, conexion_cerrada, abort, nueva_frase,
        parar_musica, duracion_maxima, sin_datos, fin_stream o error:<tipo>."""
        conn = self.conn
        url = (url or "").strip()
        urls, max_s = self._focus_config()
        if url not in urls:
            logger.bind(tag=TAG).warning(
                f"[focus] URL fuera de la lista blanca (plugins.musica_foco.urls): {url!r}"
            )
            return "url_no_permitida"
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            logger.bind(tag=TAG).error("[focus] ffmpeg no esta instalado")
            return "sin_ffmpeg"

        sid = conn.sentence_id
        parar = threading.Event()
        estado = {"parar": parar, "url": url, "sentence_id": sid, "inicio": time.time()}
        conn.musica_foco = estado  # parar_musica: conn.musica_foco["parar"].set()

        sr = int(conn.sample_rate)
        muestras = sr * FOCUS_FRAME_MS // 1000
        bytes_trama = muestras * 2
        es_pcm = getattr(conn, "audio_format", "opus") == "pcm"
        enc = None
        if not es_pcm:
            enc = opuslib_next.Encoder(sr, 1, opus_constants.APPLICATION_AUDIO)
            enc.bitrate = FOCUS_BITRATE
            enc.complexity = 10
            enc.signal = opus_constants.SIGNAL_MUSIC

        cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "warning",
               "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
               "-reconnect_delay_max", "5", "-rw_timeout", "10000000",
               "-i", url, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1"]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
        except OSError as e:
            logger.bind(tag=TAG).error(f"[focus] ffmpeg no arranca: {e}")
            if getattr(conn, "musica_foco", None) is estado:
                conn.musica_foco = None
            return "ffmpeg_no_arranca"
        cerrando = threading.Event()
        hilo_err = threading.Thread(target=self._focus_leer_stderr, args=(proc, cerrando), daemon=True)
        hilo_err.start()
        logger.bind(tag=TAG).info(
            f"[focus] musica: {url} · max {max_s / 60:g} min · {sr} Hz · "
            f"{'PCM' if es_pcm else f'Opus {FOCUS_BITRATE // 1000} kbps'} · ffmpeg pid {proc.pid}"
        )

        t_ini = time.monotonic()

        def motivo_parada():
            if conn.stop_event.is_set():
                return "conexion_cerrada"
            if conn.client_abort:
                return "abort"
            if conn.sentence_id != sid:
                return "nueva_frase"
            if parar.is_set():
                return "parar_musica"
            if time.monotonic() - t_ini >= max_s:
                return "duracion_maxima"
            return None

        motivo, n, t_ancla, reanclajes = None, 0, None, 0
        ultimo_dato = t_ini
        buf = bytearray()
        fd = proc.stdout.fileno()
        try:
            while True:
                motivo = motivo_parada()
                if motivo:
                    break
                if len(buf) < bytes_trama:
                    listo, _, _ = select.select([fd], [], [], 0.1)
                    if not listo:
                        if time.monotonic() - ultimo_dato > FOCUS_SIN_DATOS_MAX:
                            motivo = "sin_datos"
                            break
                        continue
                    trozo = os.read(fd, 16384)
                    if not trozo:
                        motivo = "fin_stream"
                        break
                    ultimo_dato = time.monotonic()
                    buf += trozo
                    continue
                trama = bytes(buf[:bytes_trama])
                del buf[:bytes_trama]
                ahora = time.monotonic()
                if t_ancla is None:
                    t_ancla = ahora
                debida = t_ancla + n * FOCUS_FRAME_MS / 1000
                if ahora - debida > FOCUS_ADELANTO_MAX:  # venimos de un hueco (red): re-anclar el reloj
                    t_ancla = ahora - n * FOCUS_FRAME_MS / 1000
                    reanclajes += 1
                    debida = ahora
                espera = debida - ahora - FOCUS_ADELANTO_MAX
                if espera > 0:
                    time.sleep(espera)
                    motivo = motivo_parada()
                    if motivo:
                        break
                callback(trama if es_pcm else enc.encode(trama, muestras))
                n += 1
        except Exception as e:
            motivo = f"error:{type(e).__name__}"
            logger.bind(tag=TAG).error(f"[focus] error en la musica: {e}\n{traceback.format_exc()}")
        finally:
            cerrando.set()
            rc, forma, vivo = self._focus_cerrar_ffmpeg(proc)
            hilo_err.join(timeout=2)
            if getattr(conn, "musica_foco", None) is estado:
                conn.musica_foco = None
            resumen = (f"[focus] fin de la musica: {motivo} · {n} tramas ({n * FOCUS_FRAME_MS / 1000:.1f} s de audio "
                       f"en {time.monotonic() - t_ini:.1f} s) · reanclajes {reanclajes} · ffmpeg {forma}, rc={rc}")
            if vivo:
                logger.bind(tag=TAG).error(resumen + f" · ffmpeg SIGUE VIVO (pid {proc.pid})")
            else:
                logger.bind(tag=TAG).info(resumen)
        return motivo

    @staticmethod
    def _focus_cerrar_ffmpeg(proc):
        """[focus] Cierra ffmpeg: tuberia -> terminate -> kill. Devuelve (rc, forma, sigue_vivo)."""
        try:
            proc.stdout.close()
        except Exception:
            pass
        forma = "ya_habia_terminado"
        if proc.poll() is None:
            forma = "terminate"
            proc.terminate()
            try:
                proc.wait(timeout=FOCUS_ESPERA_SALIDA)
            except subprocess.TimeoutExpired:
                forma = "kill"
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        return proc.returncode, forma, proc.poll() is None

    @staticmethod
    def _focus_leer_stderr(proc, cerrando):
        """[focus] Avisos de ffmpeg al log. Los del cierre normal ("Broken pipe" al cortarle la tuberia)
        van como info; el resto (reconexiones, red) como warning."""
        try:
            for linea in proc.stderr:
                texto = linea.decode(errors="replace").rstrip()
                if not texto:
                    continue
                if cerrando.is_set() or "Broken pipe" in texto:
                    logger.bind(tag=TAG).info(f"[focus] ffmpeg (cierre): {texto}")
                else:
                    logger.bind(tag=TAG).warning(f"[focus] ffmpeg: {texto}")
        except Exception:
            pass
        finally:
            try:
                proc.stderr.close()
            except Exception:
                pass

    def _process_before_stop_play_files(self):
        for audio_datas, text in self.before_stop_play_files:
            self.tts_audio_queue.put((SentenceType.MIDDLE, audio_datas, text, getattr(self, 'current_sentence_id', None)))
        self.before_stop_play_files.clear()
        self.tts_audio_queue.put((SentenceType.LAST, [], None, getattr(self, 'current_sentence_id', None)))

    def _process_remaining_text_stream(
        self, opus_handler: Callable[[bytes], None] = None
    ):
        """处理剩余的文本并生成语音

        Returns:
            bool: 是否成功处理了文本
        """
        full_text = "".join(self.tts_text_buff)
        remaining_text = full_text[self.processed_chars :]
        if remaining_text:
            segment_text = self._clean_segment(remaining_text)
            if segment_text:
                self.to_tts_stream(segment_text, opus_handler=opus_handler)
                self.processed_chars += len(full_text)
                return True
        return False

    def _apply_percentage_params(self, config):
        """根据子类定义的 TTS_PARAM_CONFIG 批量应用百分比参数"""
        for config_key, attr_name, min_val, max_val, base_val, transform in self.TTS_PARAM_CONFIG:
            if config_key in config:
                val = convert_percentage_to_range(config[config_key], min_val, max_val, base_val)
                setattr(self, attr_name, transform(val) if transform else val)

    def _match_stream_text(self, text):
        """流式文本滑动窗口匹配，用于处理跨分片的替换词

        Args:
            text: 输入的文本片段

        Returns:
            tuple: (确定的文本列表, 剩余待匹配的前缀)
        """
        if not self.correct_words or not text:
            return [text] if text else [], ""

        result = []
        pending = self._pending_prefix
        i = 0

        while i < len(text):
            char = text[i]

            # 尝试：pending + 当前字符 是否能匹配替换词
            test_text = pending + char

            matched = False
            # 遍历可能匹配的替换词
            candidates = self._words_by_first_char.get(pending[0], []) if pending else self._words_by_first_char.get(char, [])
            for key in candidates:
                if test_text == key:
                    # 完整匹配，替换后发送
                    result.append(self.correct_words[key])
                    pending = ""
                    matched = True
                    break
                elif key.startswith(test_text):
                    # 是替换词的前缀，继续等待
                    pending = test_text
                    matched = True
                    break

            if matched:
                i += 1
                continue

            # 没有匹配到更长的词，pending 的内容确定可以发送
            if pending:
                result.append(pending)
                pending = ""

            # 检查当前字符是否是某个替换词的开头
            if char in self._words_by_first_char:
                pending = char
            else:
                result.append(char)

            i += 1

        return result, pending

    def reset_stream_state(self):
        """重置流式处理状态，用于会话开始时清理残留状态"""
        self._pending_prefix = ""
