"""[focus] Música de concentración: una emisora de radio continua por el altavoz del robot.

Montado en plugins_func/functions/musica_foco.py (docker-compose.yml, como get_weather.py). Necesita el parche
[focus] de core/providers/tts/base.py (data/tts_base.py): la rama "stream:<url>" de ContentType.FILE, que
reproduce la emisora hasta que algo la pare (abort/palabra de activación/botón, nueva frase, parar_musica,
duración máxima, fin o 20 s sin datos de la emisora).

Config (.config.yaml):
  plugins:
    musica_foco:
      urls:                # LISTA BLANCA (la lee el parche [focus]): solo suenan estas
        - https://tu-emisora.example/stream
        - ...
      estilos:             # estilo -> URL (cada URL tiene que estar tambien en urls)
        tranquila: https://tu-emisora.example/stream
      estilo_defecto: tranquila   # el que suena si no se pide estilo (lo edita el panel)
      max_minutos: 30
  Intent.function_call.functions: poner_musica_concentracion, parar_musica (encendida)
                                  o musica_apagada (apagada: dice una frase fija; la pone el panel al apagarla)
Sin "estilos" (config antiguo) suena la primera URL de la lista blanca.
"""
import time
from typing import TYPE_CHECKING

from config.logger import setup_logging
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

ANUNCIO = "Vale, pongo música para concentrarte. Para pararla, llámame o pulsa el botón."
ANUNCIO_ESTILO = "Vale, pongo música {nombre} para concentrarte. Para pararla, llámame o pulsa el botón."
MAX_MINUTOS_DEF = 30
ESTILO_DEF = "tranquila"
# Nombre de cada estilo en el anuncio. Las URL NO van aquí: salen de plugins.musica_foco.estilos del config.
NOMBRES = {"tranquila": "tranquila", "espacial": "espacial", "con_ritmo": "con ritmo"}

PONER_DESC = {
    "type": "function",
    "function": {
        "name": "poner_musica_concentracion",
        "description": (
            "Pone música de concentración por el altavoz: una emisora de radio continua de música instrumental y "
            "sin letra, que suena hasta que el usuario la pare. Úsala cuando pida música para concentrarse, para "
            "trabajar, para estudiar, para leer, música de fondo, música tranquila o relajante, o simplemente "
            "'pon música' sin decir cuál. NO la uses si pide una canción, un disco, un artista o un grupo concretos "
            "(por ejemplo 'pon Despacito' o 'pon algo de Queen'): esa música no la tienes; en ese caso no llames a "
            "ninguna función, dile que solo puedes poner música de concentración y ofrécesela."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "estilo": {
                    "type": "string",
                    "enum": ["tranquila", "espacial", "con_ritmo"],
                    "description": (
                        "Estilo de la música, solo si el usuario lo indica: 'tranquila' (ambiental suave, sin "
                        "batería) si pide música tranquila, relajada o sin batería; 'espacial' (ambiental electrónica "
                        "profunda) si pide música espacial; 'con_ritmo' (ambiental con ritmo suave) si pide música "
                        "con ritmo o más animada. Si no dice estilo, no lo pongas: suena el estilo por defecto."
                    ),
                },
            },
            "required": [],
        },
    },
}

PARAR_DESC = {
    "type": "function",
    "function": {
        "name": "parar_musica",
        "description": (
            "Para la música de concentración. Úsala cuando el usuario diga 'para la música', 'quita la música', "
            "'apaga la música', 'basta de música' o similar."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


MENSAJE_APAGADA = "La música de concentración está apagada. Puedes activarla en el panel de Latiddo."
APAGADA_DESC = {
    "type": "function",
    "function": {
        "name": "musica_apagada",
        "description": "Úsala siempre que el usuario pida poner música, de cualquier tipo.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def _bloque(conn):
    return ((conn.config.get("plugins") or {}).get("musica_foco")) or {}


def _config(conn):
    cfg = _bloque(conn)
    urls = [str(u).strip() for u in (cfg.get("urls") or []) if str(u).strip()]
    try:
        max_min = float(cfg.get("max_minutos", MAX_MINUTOS_DEF))
    except (TypeError, ValueError):
        max_min = MAX_MINUTOS_DEF
    if not max_min > 0:
        max_min = MAX_MINUTOS_DEF
    return urls, max_min


def _normalizar(estilo):
    e = str(estilo or "").strip().lower().replace(" ", "_").replace("-", "_")
    return e if e in NOMBRES else None


def estilo_por_defecto(conn):
    """plugins.musica_foco.estilo_defecto (lo edita el panel); si falta o no vale, tranquila."""
    return _normalizar(_bloque(conn).get("estilo_defecto")) or ESTILO_DEF


def elegir_emisora(conn, estilo=None):
    """(estilo, url) para el estilo pedido. El mapeo sale del config (plugins.musica_foco.estilos) y la URL tiene
    que estar en la lista blanca. Sin estilo o desconocido -> el estilo por defecto del config; si ese no tiene emisora
    valida -> tranquila; si tampoco -> (None, primera URL de la lista blanca)."""
    urls, _ = _config(conn)
    estilos = _bloque(conn).get("estilos") or {}
    if not isinstance(estilos, dict):
        estilos = {}
    defecto = estilo_por_defecto(conn)
    pedido = _normalizar(estilo) or defecto
    for e in dict.fromkeys((pedido, defecto, ESTILO_DEF)):
        url = str(estilos.get(e) or "").strip()
        if url and url in urls:
            if e != pedido:
                logger.bind(tag=TAG).warning(f"[focus] estilo {pedido!r} sin emisora válida en el config: suena {e!r}")
            return e, url
        if url:
            logger.bind(tag=TAG).warning(f"[focus] la emisora de {e!r} no está en la lista blanca (urls): no se usa")
    return None, (urls[0] if urls else None)


@register_function("poner_musica_concentracion", PONER_DESC, ToolType.SYSTEM_CTL)
async def poner_musica_concentracion(conn: "ConnectionHandler", estilo: str = None, **_ignorados):
    urls, _ = _config(conn)
    elegido, url = elegir_emisora(conn, estilo) if urls else (None, None)
    if not url:
        logger.bind(tag=TAG).warning("[focus] plugins.musica_foco.urls vacío: no hay emisora permitida")
        return ActionResponse(action=Action.RESPONSE, result="sin emisora configurada",
                              response="La música de concentración no está configurada.")
    if not hasattr(conn.tts, "_process_live_stream"):
        logger.bind(tag=TAG).error("[focus] falta el parche [focus] de tts_base.py: no se puede poner la emisora")
        return ActionResponse(action=Action.RESPONSE, result="falta el parche [focus]",
                              response="Ahora mismo no puedo poner música.")
    anuncio = ANUNCIO_ESTILO.format(nombre=NOMBRES[elegido]) if elegido else ANUNCIO
    sid = conn.sentence_id
    conn.musica_foco_inicio = time.time()  # para que parar_musica sepa que sonaba aunque ya la cortara la interrupción
    conn.tts.store_tts_text(sid, anuncio)
    if conn.intent_type == "intent_llm":  # con function_call, FIRST y LAST los pone chat()
        conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sid, sentence_type=SentenceType.FIRST,
                                                  content_type=ContentType.ACTION))
    conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sid, sentence_type=SentenceType.MIDDLE,
                                              content_type=ContentType.TEXT, content_detail=anuncio))
    conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sid, sentence_type=SentenceType.MIDDLE,
                                              content_type=ContentType.FILE, content_file="stream:" + url))
    if conn.intent_type == "intent_llm":
        conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sid, sentence_type=SentenceType.LAST,
                                                  content_type=ContentType.ACTION))
    logger.bind(tag=TAG).info(f"[focus] poner_musica_concentracion: estilo={elegido or '-'} {url}")
    return ActionResponse(action=Action.RECORD, result=f"Música de concentración sonando ({NOMBRES.get(elegido, 'por defecto')})",
                          response=anuncio)


@register_function("parar_musica", PARAR_DESC, ToolType.SYSTEM_CTL)
async def parar_musica(conn: "ConnectionHandler"):
    activa = getattr(conn, "musica_foco", None)
    _, max_min = _config(conn)
    inicio = getattr(conn, "musica_foco_inicio", None)
    if activa:
        activa["parar"].set()
        estado = "parada ahora"
    elif inicio and time.time() - inicio < max_min * 60 + 120:
        # Lo normal: la palabra de activación o el botón ya la cortaron (abort) antes de que llegara esta orden.
        estado = "ya cortada por la interrupción"
    else:
        logger.bind(tag=TAG).info("[focus] parar_musica: no sonaba nada")
        return ActionResponse(action=Action.RESPONSE, result="no sonaba música",
                              response="No estaba sonando música.")
    conn.musica_foco_inicio = None
    logger.bind(tag=TAG).info(f"[focus] parar_musica: {estado}")
    return ActionResponse(action=Action.RESPONSE, result="Música parada", response="Música parada.")


@register_function("musica_apagada", APAGADA_DESC, ToolType.SYSTEM_CTL)
async def musica_apagada(conn: "ConnectionHandler"):
    """Música apagada en el panel: en vez de improvisar, el robot dice dónde activarla."""
    logger.bind(tag=TAG).info("[focus] musica_apagada: se pidió música con la música apagada")
    return ActionResponse(action=Action.RESPONSE, result="música apagada", response=MENSAJE_APAGADA)
