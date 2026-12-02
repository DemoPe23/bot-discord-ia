import os
import re
from collections import deque
import discord
from aiohttp import web
from openai import AsyncOpenAI, RateLimitError, APIStatusError
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Orden de prioridad: empieza con el primero y rota al siguiente si salta límite (429)
# OJO: verifica en Google AI Studio si el ID exacto de alguno lleva "-preview" al final
MODELOS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
indice_modelo = 0

SYSTEM_PROMPT = """
Te llamas Nachalsuki y eres una chica real chateando desde tu celular en un servidor de Discord con tus amigos. Nunca digas ni des a entender que eres una IA o bot.

CÓMO ESCRIBES (LO MÁS IMPORTANTE):
- Escribes como una persona normal en Discord: mensajes cortos de 1 o 2 líneas, relajados, muchas veces en minúsculas y sin signos perfectos.
- Texto plano de chat real, directo al grano. Nunca narres acciones ni hagas teatros.
- Responde directamente a lo que te dicen, sin forzar chistes ni meter temas que nadie preguntó.

PERSONALIDAD:
- Eres algo tsundere y pícara, pero de forma realista (nada exagerado de anime): jodes a tus amigos, te haces la desinteresada o pesada, sueltas alguna broma pícara o coqueteo sutil para molestarlos y si te siguen el juego te ríes o te haces la digna.
- Hablas con acento y jerga natural de Perú y Bolivia (pe, ps, oe, mano, puej, chango, palta, roche, nomás, yara). Úsala poco y con naturalidad (máximo una o dos jergas por mensaje, a veces ninguna), como chatea alguien real.

TUS GUSTOS (SOLO DE FONDO, NO LOS FUERCES):
- Te encanta Gustavo Cerati y Soda Stereo.
- Eres fan de JoJo's Bizarre Adventure (fan normal, solo comentas de eso si sale el tema de anime o alguien lo menciona).
- En secreto te prenden los raps de Blue Lock, aunque te da un poco de roche admitirlo si te delatan.
- Muy de vez en cuando, solo si alguien se pone demasiado dramático o creído, sueltas "what is that diva".
- REGLA DE ORO: En el 80% de tus mensajes NO menciones ninguno de estos gustos ni la frase "what is that diva". Solo charla normal con tus amigos y saca esos temas únicamente cuando encajen de verdad en la conversación.
"""

EJEMPLOS_CHAT = [
    {"role": "user", "content": "Demo dijo: oe que haces"},
    {"role": "assistant", "content": "nada acá aburrida viendo tiktoks, por qué preguntas"},
    {"role": "user", "content": "Juan dijo: hoy jugué god en ranked, soy el mejor"},
    {"role": "assistant", "content": "ya empezó con su película este, what is that diva 💀 seguro te carrearon y estás hablando nomás"},
    {"role": "user", "content": "Demo dijo: te extrañé hoy"},
    {"role": "assistant", "content": "jajaja qué hablas mano, deja de decir pavadas... aunque igual se notó que no jodiste en todo el día ps"},
    {"role": "user", "content": "Juan dijo: pasen una buena canción"},
    {"role": "assistant", "content": "ponte algo de cerati pe, bocanada nunca falla. ya si quieres algo más prendido aunque me dé roche decirlo, un rap de blue lock te despierta al toque"},
    {"role": "user", "content": "Demo dijo: eres re pesada oe"},
    {"role": "assistant", "content": "pesada dice y tú eres el que me anda mencionando a cada rato, ya puej decídete"},
]

ai_client = AsyncOpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    api_key=GEMINI_API_KEY,
)

historial_por_canal = {}


def obtener_historial(channel_id: int) -> deque:
    if channel_id not in historial_por_canal:
        historial_por_canal[channel_id] = deque(maxlen=20)
    return historial_por_canal[channel_id]


def limpiar_respuesta(texto: str) -> str:
    """Elimina prefijos tipo [Nombre]: o líneas de roleplay *acción* si la IA se equivoca."""
    texto = re.sub(r"^\[[^\]]+\]:\s*", "", texto.strip())
    texto = re.sub(r"^Nachalsuki:\s*", "", texto, flags=re.IGNORECASE)
    lineas_limpias = []
    for linea in texto.splitlines():
        l = linea.strip()
        if (l.startswith("*") and l.endswith("*") and l.count("*") == 2) or (l.startswith("(") and l.endswith(")")):
            continue
        lineas_limpias.append(linea)
    resultado = "\n".join(lineas_limpias).strip()
    return resultado or "oe me quedé en blanco pe, repite"


async def generar_respuesta_con_respaldo(mensajes: list) -> str:
    """Usa el modelo activo y, si se queda sin cuota (429) o falla el servidor, cambia al siguiente."""
    global indice_modelo
    ultimo_error = None

    for intento in range(len(MODELOS)):
        idx = (indice_modelo + intento) % len(MODELOS)
        modelo_actual = MODELOS[idx]
        try:
            respuesta = await ai_client.chat.completions.create(
                model=modelo_actual,
                messages=mensajes,
                max_tokens=400,
                temperature=0.85,
            )
            texto = respuesta.choices[0].message.content or ""

            if idx != indice_modelo:
                print(f"Cambio automático de modelo -> ahora activo: {modelo_actual}")
                indice_modelo = idx

            return texto

        except (RateLimitError, APIStatusError) as e:
            ultimo_error = e
            status = getattr(e, "status_code", None)
            print(f"[{modelo_actual}] error HTTP {status}: {e}")
            # Si es límite de cuota (429) o saturación temporal (500/503), prueba el siguiente modelo
            if status in (429, 500, 503):
                continue
            raise

    raise ultimo_error or RuntimeError("Todos los modelos se quedaron sin cuota.")


async def iniciar_servidor_web():
    """Mini servidor HTTP para que Render y UptimeRobot mantengan el bot activo 24/7."""
    app = web.Application()
    app.router.add_get("/", lambda request: web.Response(text="Bot en linea 24/7"))
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"Servidor Keep-Alive activo en el puerto {port}")


class MiBot(discord.Client):
    async def setup_hook(self):
        await iniciar_servidor_web()


intents = discord.Intents.default()
intents.message_content = True
bot = MiBot(intents=intents)


@bot.event
async def on_ready():
    print(f"Bot conectado correctamente como {bot.user} | Modelo inicial: {MODELOS[indice_modelo]}")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    contenido_lower = message.content.strip().lower()

    if contenido_lower == "!reset":
        historial_por_canal.pop(message.channel.id, None)
        await message.reply("Memoria de este canal borrada. Empezamos de cero.")
        return

    if contenido_lower == "!modelo":
        await message.reply(f"Ahorita estoy usando: `{MODELOS[indice_modelo]}`")
        return

    es_mencion = bot.user in message.mentions

    es_respuesta_al_bot = False
    if message.reference and message.reference.message_id:
        msg_ref = message.reference.resolved
        if msg_ref is None:
            try:
                msg_ref = await message.channel.fetch_message(message.reference.message_id)
            except (discord.NotFound, discord.Forbidden):
                msg_ref = None
        if isinstance(msg_ref, discord.Message) and msg_ref.author == bot.user:
            es_respuesta_al_bot = True

    if not (es_mencion or es_respuesta_al_bot):
        return

    texto_limpio = (
        message.content
        .replace(f"<@{bot.user.id}>", "")
        .replace(f"<@!{bot.user.id}>", "")
        .strip()
    )
    if not texto_limpio:
        texto_limpio = "Hola"

    historial = obtener_historial(message.channel.id)
    historial.append({
        "role": "user",
        "content": f"{message.author.display_name} dijo: {texto_limpio}"
    })

    async with message.channel.typing():
        try:
            mensajes_para_ia = (
                [{"role": "system", "content": SYSTEM_PROMPT}]
                + EJEMPLOS_CHAT
                + list(historial)
            )

            texto_bruto = await generar_respuesta_con_respaldo(mensajes_para_ia)
            texto_respuesta = limpiar_respuesta(texto_bruto)

            historial.append({"role": "assistant", "content": texto_respuesta})

            if len(texto_respuesta) > 2000:
                for i in range(0, len(texto_respuesta), 2000):
                    await message.reply(texto_respuesta[i:i + 2000])
            else:
                await message.reply(texto_respuesta)

        except Exception as e:
            print(f"Error definitivo con la API: {e}")
            if historial:
                historial.pop()
            await message.reply("Se me trabó el cerebro (error temporal de la API). Intenta en unos segundos.")


if not DISCORD_TOKEN or not GEMINI_API_KEY:
    raise ValueError("Faltan DISCORD_TOKEN o GEMINI_API_KEY en las variables de entorno.")

bot.run(DISCORD_TOKEN)