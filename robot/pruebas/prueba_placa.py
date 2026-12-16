"""Prueba de [placa] (tts_base.py): el texto que se enseña en la placa va sin saltos de línea ni markdown; lo que se
habla no cambia. Y los mensajes de texto de la placa se tratan igual con o sin el campo «source».
Contenedor DESECHABLE con la imagen del robot y --network none: el TTS está simulado.

Montajes (O = /opt/xiaozhi-esp32-server):
  tts_base.py con [placa]                      -> $O/core/providers/tts/base.py
  un base.py sin [placa] (el anterior o el de la imagen) -> /x/tts_base_antes.py
"""
import importlib.machinery
import importlib.util
import sys
import types

sys.path.insert(0, "/opt/xiaozhi-esp32-server")
from core.providers.tts import base as B  # noqa: E402  el parche montado


def cargar(ruta, nombre):
    spec = importlib.util.spec_from_file_location(nombre, ruta, loader=importlib.machinery.SourceFileLoader(nombre, ruta))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


A = cargar("/x/tts_base_antes.py", "core.providers.tts.base_antes")
FALLOS, N = [], 0


def caso(nombre, cond, detalle=""):
    global N
    N += 1
    if not cond:
        FALLOS.append(nombre)
    print(("  ok   " if cond else "  FALLO ") + nombre + (f" — {detalle}" if detalle and not cond else ""))


def igual(nombre, entrada, esperado):
    r = B.texto_placa(entrada)
    caso(nombre, r == esperado, f"{r!r} (esperado {esperado!r})")


# El trozo real de las 16:42 (registro del robot), tal cual llegó a la placa
REAL = ("en un triángulo rectángulo, el cuadrado de la hipotenusa (el lado más largo, frente al ángulo recto) es igual a "
        "la suma de los cuadrados de los otros dos catetos.\n\nCon fórmula: **a² + b² = c²**\n\nPor ejemplo, con catetos "
        "de 3 y 4, la hipotenusa mide 5, porque 9 + 16 = 25")

print("A. texto_placa")
igual("el caso real de las 16:42", REAL,
      "en un triángulo rectángulo, el cuadrado de la hipotenusa (el lado más largo, frente al ángulo recto) es igual a la "
      "suma de los cuadrados de los otros dos catetos. Con fórmula: a² + b² = c² Por ejemplo, con catetos de 3 y 4, la "
      "hipotenusa mide 5, porque 9 + 16 = 25")
igual("un salto de línea -> un espacio", "uno.\ndos", "uno. dos")
igual("varios saltos y espacios alrededor -> un solo espacio", "uno.  \n \n\n  dos", "uno. dos")
igual("\\r\\n (Windows) también", "uno.\r\ndos\rtres", "uno. dos tres")
igual("salto al principio o al final del trozo: fuera", "\n\nCon fórmula\n", "Con fórmula")
igual("negrita **", "Es **muy** fácil", "Es muy fácil")
igual("negrita ***", "Es ***clave***", "Es clave")
igual("cursiva *", "Es *muy* fácil", "Es muy fácil")
igual("negrita partida entre dos trozos (1)", "Nota: **ojo con", "Nota: ojo con")
igual("negrita partida entre dos trozos (2)", "el signo** y sigue", "el signo y sigue")
igual("títulos # al principio de línea", "## Pitágoras\nEl teorema", "Pitágoras El teorema")
igual("título en mitad del trozo tras salto", "Hola.\n### Paso 1\nSuma", "Hola. Paso 1 Suma")
igual("# que no es título se queda (#1)", "Es el #1 de la lista", "Es el #1 de la lista")
igual("código en línea `", "Escribe `a + b` y ya", "Escribe a + b y ya")
igual("bloque de código ``` con etiqueta", "Mira:\n```python\nprint(1)\n```\nFin", "Mira: print(1) Fin")
igual("lista con * -> - ", "Pasos:\n* uno\n* dos", "Pasos: - uno - dos")
igual("lista con - se queda", "Pasos:\n- uno\n- dos", "Pasos: - uno - dos")
igual("multiplicación 3 * 4 se conserva", "3 * 4 = 12", "3 * 4 = 12")
igual("multiplicación 3*4*5 se conserva", "3*4*5 = 60", "3*4*5 = 60")
igual("negrita con multiplicación dentro", "**3 * 4** son 12", "3 * 4 son 12")
igual("a*b se conserva", "a*b", "a*b")
igual("a * b se conserva", "a * b", "a * b")
igual("2*x se conserva", "2*x + 3", "2*x + 3")
igual("5 * a se conserva", "5 * a", "5 * a")
igual("x²*y se conserva", "x²*y", "x²*y")
igual("(a+b)*c se conserva", "(a+b)*c", "(a+b)*c")
igual("`a*b`: fuera las comillas, el * se queda", "`a*b`", "a*b")
igual("cursiva partida entre trozos (1)", "*hola, adiós", "hola, adiós")
igual("cursiva partida entre trozos (2)", "y fin* del todo", "y fin del todo")
igual("cursiva entre comillas y signos", "«*muy* bien», ¿*seguro*?", "«muy bien», ¿seguro?")
igual("#1 a principio de línea se queda (no es título)", "#1 de la lista", "#1 de la lista")
igual("guion bajo y otros signos no se tocan", "a_b ~ 3/4 (75 %) ¿sí? ¡vale!", "a_b ~ 3/4 (75 %) ¿sí? ¡vale!")
igual("texto normal: idéntico", "Hecho, ahí tienes 3/4 en pantalla: tres partes de cuatro iguales",
      "Hecho, ahí tienes 3/4 en pantalla: tres partes de cuatro iguales")
for v in (None, ""):
    caso(f"{v!r} se devuelve tal cual", B.texto_placa(v) == v)

print("B. to_tts_stream / to_tts: la placa recibe el texto limpio; la voz, lo mismo que antes")


def tts(modulo):
    class T(modulo.TTSProviderBase):
        def __init__(self):
            super().__init__({"output_dir": "/tmp/"}, True)
            self.hablado = []
            self.conn = types.SimpleNamespace(sample_rate=24000)
            self.opus_encoder = None

        async def text_to_speak(self, text, output_file):
            self.hablado.append(text)
            return b"\x00" * 10

    modulo.audio_bytes_to_data_stream = lambda *a, **k: None  # sin audio real
    return T()


nuevo, antes = tts(B), tts(A)
for t in (nuevo, antes):
    t.to_tts_stream(REAL)
item = nuevo.tts_audio_queue.get_nowait()
item_antes = antes.tts_audio_queue.get_nowait()
caso("antes: la placa recibía los saltos y los **", "\n\n" in item_antes[2] and "**" in item_antes[2])
caso("ahora: la placa recibe el texto limpio", item[2] == B.texto_placa(REAL), repr(item[2]))
caso("lo que se habla es idéntico a antes", nuevo.hablado == antes.hablado, f"{nuevo.hablado!r} / {antes.hablado!r}")
caso("mismo tipo de mensaje (FIRST) que antes", item[0] == item_antes[0])
r = nuevo.to_tts("Mira:\n\n**a² + b² = c²**")
ra = antes.to_tts("Mira:\n\n**a² + b² = c²**")
caso("to_tts: el audio generado no cambia", r == ra and nuevo.hablado[-1] == antes.hablado[-1])

print("C. Mensajes de texto de la placa con y sin «source» (el servidor no lo usa: todo igual)")
import asyncio  # noqa: E402
from core.handle.textHandler import listenMessageHandler as L  # noqa: E402

LLAMADAS = []
L.startToChat = lambda conn, texto: _anotar(("chat", texto))
L.enqueue_asr_report = lambda conn, texto, audio: LLAMADAS.append(("informe", texto))


async def _anotar(x):
    LLAMADAS.append(x)


def conexion():
    c = types.SimpleNamespace(client_have_voice=True, last_activity_time=0, just_woken_up=False, client_listen_mode=None,
                              config={"wakeup_words": ["hola latiddo"], "enable_greeting": True})
    c.reset_audio_states = lambda: None
    c.logger = types.SimpleNamespace(bind=lambda **k: types.SimpleNamespace(debug=lambda *a: None, info=lambda *a: None))
    return c


def pasar(msg):
    LLAMADAS.clear()
    c = conexion()
    asyncio.run(L.ListenTextMessageHandler().handle(c, msg))
    return list(LLAMADAS), (c.client_have_voice, c.just_woken_up, c.client_listen_mode)


BASE = {"session_id": "s", "type": "listen", "state": "detect", "text": "explícame el teorema de Pitágoras"}
sin = pasar(dict(BASE))
caso("sin «source»: la frase va al modelo", sin[0] == [("informe", BASE["text"]), ("chat", BASE["text"])], str(sin))
for fuente in ("telegram", "portal", "voz", ""):
    caso(f"con «source»: {fuente!r}: exactamente igual que sin él", pasar({**BASE, "source": fuente}) == sin)
caso("«start» con «mode» y sin «source»: igual que con él",
     pasar({"type": "listen", "state": "start", "mode": "auto"}) == pasar({"type": "listen", "state": "start", "mode": "auto", "source": "telegram"}))
caso("el texto de pantalla no depende de «source» (texto_placa solo mira el texto)",
     B.texto_placa.__code__.co_argcount == 1 and "source" not in B.texto_placa.__code__.co_names)

print()
print(f"RESULTADO: {N - len(FALLOS)}/{N} ok" + (f" · FALLOS: {FALLOS}" if FALLOS else ""))
sys.exit(1 if FALLOS else 0)
