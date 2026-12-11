import httpx
from config.logger import setup_logging
from plugins_func.register import register_function, ToolType, ActionResponse, Action
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

GET_WEATHER_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Consulta el tiempo actual y la prevision de una ciudad con Open-Meteo (sin clave). Usalo cuando el usuario pregunte por el tiempo, la temperatura o el pronostico. Si no dice ciudad, usa Madrid.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "Ciudad, por ejemplo Madrid. Opcional."},
                "lang": {"type": "string", "description": "Idioma, por defecto es."},
            },
            "required": ["lang"],
        },
    },
}

WMO = {
    0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado", 3: "nublado",
    45: "niebla", 48: "niebla con escarcha", 51: "llovizna ligera", 53: "llovizna",
    55: "llovizna intensa", 61: "lluvia ligera", 63: "lluvia", 65: "lluvia fuerte",
    66: "lluvia helada", 67: "lluvia helada fuerte", 71: "nieve ligera", 73: "nieve",
    75: "nieve fuerte", 77: "granos de nieve", 80: "chubascos ligeros", 81: "chubascos",
    82: "chubascos fuertes", 85: "chubascos de nieve", 86: "chubascos de nieve fuertes",
    95: "tormenta", 96: "tormenta con granizo", 99: "tormenta con granizo fuerte",
}


async def _geocode(name):
    url = "https://geocoding-api.open-meteo.com/v1/search"
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0)) as c:
        r = await c.get(url, params={"name": name, "count": 1, "language": "es", "format": "json"})
    res = (r.json() or {}).get("results") or []
    return res[0] if res else None


async def _forecast(lat, lon):
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min",
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=3.0)) as c:
        r = await c.get(url, params=params)
    return r.json()


@register_function("get_weather", GET_WEATHER_FUNCTION_DESC, ToolType.SYSTEM_CTL)
async def get_weather(conn: "ConnectionHandler", location: str = None, lang: str = "es"):
    cfg = conn.config.get("plugins", {}).get("get_weather", {})
    if not location:
        location = cfg.get("default_location", "Madrid")
    try:
        geo = await _geocode(location)
        if not geo:
            return ActionResponse(Action.REQLLM, f"No he encontrado la ciudad {location}.", None)
        data = await _forecast(geo["latitude"], geo["longitude"])
        cur = data.get("current", {})
        daily = data.get("daily", {})
        name = geo.get("name", location)
        rep = f"Tiempo en {name}. "
        rep += f"Ahora: {WMO.get(cur.get('weather_code'), 'desconocido')}, {cur.get('temperature_2m')} grados (sensacion {cur.get('apparent_temperature')}), humedad {cur.get('relative_humidity_2m')} por ciento, viento {cur.get('wind_speed_10m')} km/h. "
        rep += "Proximos dias: "
        t = daily.get("time", [])
        cd = daily.get("weather_code", [])
        mx = daily.get("temperature_2m_max", [])
        mn = daily.get("temperature_2m_min", [])
        for i in range(min(7, len(t))):
            rep += f"{t[i]}: {WMO.get(cd[i], 'desconocido')}, de {mn[i]} a {mx[i]} grados. "
        return ActionResponse(Action.REQLLM, rep, None)
    except Exception as e:
        logger.bind(tag=TAG).error(f"Open-Meteo error: {e}")
        return ActionResponse(Action.REQLLM, f"No he podido consultar el tiempo de {location} ahora mismo.", None)
