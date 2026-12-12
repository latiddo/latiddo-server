"""Contraseña del panel (mejora 20, 12/12/2026): funciones puras, sin red ni Docker. Las usan la web y el aplicador.

- La huella es la misma que escribe setup.sh: pbkdf2_sha256:300000:<sal de 16 bytes en hex>:<hash en hex>.
- Dónde vive: LATIDDO_CLAVE_HASH en .env (la pone setup.sh) y, si se cambia desde el panel, el archivo
  .clave_panel de la carpeta de datos del robot (640, lo escribe el aplicador; la web lo lee en cada petición, sin
  reiniciar nada). Si ese archivo existe y es válido, manda él. `setup.sh --nueva-clave-panel` lo borra (plan B).
- La contraseña nunca se guarda, ni se registra, ni viaja al aplicador: solo su huella.
- El usuario no cambia aquí (LATIDDO_USUARIO).
"""

import hashlib
import hmac
import re
import secrets

ARCHIVO = ".clave_panel"
ITERACIONES = 300000          # = setup.sh (hash_clave)
MIN_LARGO, MAX_LARGO = 10, 128
MAX_ARCHIVO = 300             # bytes: una huella ocupa ~140
HUELLA_RE = re.compile(r"^pbkdf2_sha256:(\d{6,8}):([0-9a-f]{32}):([0-9a-f]{64})$")
IMPRIMIBLE_RE = re.compile(r"^[\x20-\x7e]+$")
TEXTO_HISTORIAL = "Contraseña del panel cambiada"

AVISO_COMUN = ("Esa contraseña es muy común o fácil de adivinar (una palabra conocida, el usuario, «latiddo» o una "
               "serie de teclas o números). Cualquiera en tu red podría probarla.")

# Contraseñas de 10 o más caracteres de las listas de filtraciones más conocidas, y palabras que, rodeadas solo de
# números o símbolos («Latiddo2026!»), siguen siendo fáciles de adivinar.
COMUNES = {
    "1234567890", "0123456789", "0987654321", "9876543210", "1111111111", "0000000000", "1234512345", "1122334455",
    "123456789a", "a123456789", "1234567890a", "qwertyuiop", "asdfghjkl", "1q2w3e4r5t", "1qaz2wsx3edc", "zaq12wsx",
    "q1w2e3r4t5", "qwerty1234", "qwerty123456", "password12", "password123", "password1234", "passw0rd123",
    "iloveyou12", "iloveyou123", "contraseña1", "contraseña123", "contrasena1", "contrasena123", "abcdefghij",
    "abc1234567", "abcd123456", "administrador", "administrator", "welcome123", "bienvenido1", "princesa123",
    "superman123", "football123", "baseball123", "dragon1234", "sunshine123", "michael123", "letmein123",
}
PALABRAS = {
    "password", "passw0rd", "contraseña", "contrasena", "contrasenia", "clave", "latiddo", "latido", "xiaozhi",
    "admin", "administrador", "administrator", "usuario", "user", "panel", "robot", "qwerty", "iloveyou", "teamo",
    "welcome", "bienvenido", "holamundo", "hola", "princesa", "dragon", "monkey", "letmein", "sunshine", "football",
    "futbol", "superman", "batman", "secreto", "secret",
}
SERIES = ("01234567890123456789", "98765432109876543210", "abcdefghijklmnopqrstuvwxyz", "qwertyuiopasdfghjklzxcvbnm",
          "1q2w3e4r5t6y7u8i9o0p", "qazwsxedcrfvtgbyhnujmikolp", "1qaz2wsx3edc4rfv5tgb", "azertyuiop")


def es_comun(clave: str, usuario: str = "") -> bool:
    """Aviso (no bloqueo): lista de comunes, 3 caracteres distintos o menos, trozo de una serie de teclas o números,
    o una palabra conocida (o el usuario) rodeada solo de números y símbolos."""
    c = (clave or "").lower()
    if c in COMUNES or len(set(c)) <= 3 or any(c in s for s in SERIES):
        return True
    nucleo = re.sub(r"^[\d\W_]+|[\d\W_]+$", "", c)
    palabras = PALABRAS | ({usuario.lower()} if len(usuario or "") >= 3 else set())
    if nucleo in palabras or nucleo.replace(" ", "") in palabras:
        return True
    return any(len(p) >= 3 and nucleo == p * (len(nucleo) // len(p)) for p in palabras if nucleo)  # «latiddolatiddo»


def validar(nueva, repetir, actual) -> str | None:
    """Mensaje en español si la nueva no vale; None si vale. Nunca repite la contraseña."""
    if not all(isinstance(x, str) for x in (nueva, repetir, actual)):
        return "Petición mal formada."
    if nueva != repetir:
        return "Las dos contraseñas nuevas no coinciden: no se ha cambiado nada."
    if len(nueva) < MIN_LARGO:
        return f"La nueva contraseña debe tener al menos {MIN_LARGO} caracteres."
    if len(nueva) > MAX_LARGO:
        return f"La nueva contraseña puede tener como mucho {MAX_LARGO} caracteres."
    if not IMPRIMIBLE_RE.match(nueva):
        return ("Usa solo letras sin tildes ni «ñ», números, espacios y símbolos del teclado: algunos navegadores "
                "envían mal esos caracteres al entrar y te quedarías fuera.")
    if nueva != nueva.strip():
        return "La nueva contraseña no puede empezar ni acabar con un espacio."
    if nueva == actual:
        return "La nueva contraseña es igual que la actual."
    return None


def huella(clave: str, sal: bytes | None = None, iteraciones: int = ITERACIONES) -> str:
    """La misma huella que setup.sh (hash_clave)."""
    sal = sal if sal is not None else secrets.token_bytes(16)
    return f"pbkdf2_sha256:{iteraciones}:{sal.hex()}:" + hashlib.pbkdf2_hmac("sha256", clave.encode(), sal, iteraciones).hex()


def huella_valida(h) -> bool:
    """Formato exacto y entre 100.000 y 10.000.000 iteraciones (lo que acepta el aplicador y lo que lee la web)."""
    m = HUELLA_RE.match(h) if isinstance(h, str) else None
    return bool(m) and 100_000 <= int(m.group(1)) <= 10_000_000


def comprobar(clave: str, h: str) -> bool:
    try:
        alg, it, sal, esperado = h.split(":")
        assert alg == "pbkdf2_sha256"
        calc = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), int(it)).hex()
    except (ValueError, AssertionError, AttributeError):
        return False
    return hmac.compare_digest(calc, esperado)
