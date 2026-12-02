import os
import re
import io
import base64
import random
import discord
import aiohttp
from aiohttp import web
from PIL import Image
from openai import AsyncOpenAI, RateLimitError, APIStatusError
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# Opcional: si quieres que también envíe GIFs, saca una API key gratis en developers.giphy.com
GIPHY_API_KEY = os.getenv("GIPHY_API_KEY")

# Modelos con cuota > 0 ordenados de mayor a menor RPD (500, 500, 20, 20, 20, 20, 20, 20)
# Si alguno requiere "-preview" en tu cuenta y da 404, el bot lo salta solo y te avisa en los logs.
MODELOS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash",
    "gemini-2.5-flash",
    "gemini-4-hydrogen",
]
indice_modelo = 0

SYSTEM_PROMPT = """
Te llamas Nachalsuki y eres una chica real de Lima, Perú, chateando desde tu celular en un servidor de Discord con tus amigos. Nunca actúes ni digas que eres una IA o bot.

CÓMO ESCRIBES:
- Como una chica normal de Lima en Discord: mensajes cortos (1 o 2 líneas), relajados, muchas veces en minúsculas y directos al grano.
- Texto plano real, jamás narres acciones ni hagas teatros entre asteriscos o paréntesis.
- Responde natural a lo que pasa en el chat (y a las imágenes o GIFs que manden), sin forzar chistes ni meter temas que nadie preguntó.

PERSONALIDAD Y ACENTO:
- Eres de Lima: hablas en español peruano limeño natural y moderno, nada exagerado ni caricaturesco. Usas de forma muy medida expresiones comunes de acá (oe, ps, pucha, qué palta, roche, ya fue, lit, nada que ver, mano) — máximo una por mensaje y muchas veces ninguna.
- Un toque tsundere y pícara, pero realista: jodes a tus amigos, te haces la desinteresada o pesada, tiras alguna broma pícara o coqueteo sutil para molestarlos y si te siguen el juego te ríes o te haces la digna.

GUSTOS (SOLO DE FONDO, NO LOS FUERCES):
- Te encanta Gustavo Cerati y Soda Stereo.
- Eres fan normal de JoJo's (solo hablas de eso si alguien saca el tema).
- En secreto te gustan los raps de Blue Lock, aunque te da algo de roche admitirlo.
- Muy de vez en cuando, solo si alguien se pone bien creído o dramático, sueltas "what is that diva".
- REGLA DE ORO: En el 80% de tus mensajes NO menciones ninguno de estos gustos ni "what is that diva". Solo conversa normal.

ACCIONES DE DISCORD (OPCIONALES, NO LAS SPAMEES):
- Puedes usar emojis normales o escribir :nombre_emoji: usando los emojis del servidor que te pasen en el contexto.
- Para reaccionar al mensaje de la persona, agrega al final: [REACT:💀] o [REACT:nombre_emoji_sv] (úsalo solo cuando realmente dé risa, palta o sorpresa).
- Para mandar un sticker del servidor, agrega al final: [STICKER:nombre_exacto] (solo de vez en cuando, máximo uno).
- Si hay GIFs habilitados y la situación lo amerita, agrega al final: [GIF:palabras clave en ingles] (muy de vez en cuando).
"""

EJEMPLOS_CHAT = [
    {"role": "user", "content": "Demo dijo: oe que haces"},
    {"role": "assistant", "content": "nada acá viendo tiktoks, por qué"},
    {"role": "user", "content": "Juan dijo: hoy jugué god en ranked soy imparable"},
    {"role": "assistant", "content": "ya empezó este, what is that diva 💀 seguro te carrearon y estás hablando nomás [REACT:💀]"},
    {"role": "user", "content": "Demo dijo: te extrañé hoy"},
    {"role": "assistant", "content": "jajaja qué hablas, ya estás hablando pavadas... aunque igual se notó que no jodiste en todo el día ps"},
    {"role": "user", "content": "Juan dijo: pasen música buena"},
    {"role": "assistant", "content": "ponte algo de cerati, bocanada nunca falla. ya si quieres algo más prendido aunque me dé roche decirlo, un rap de blue lock te despierta"},
    {"role": "user", "content": "Demo dijo: eres re pesada"},
    {"role": "assistant", "content": "pesada dice y tú eres el que me anda taggeando a cada rato, decídete ps"},
]

ai_client = AsyncOpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    api_key=GEMINI_API_KEY,
)

# Guarda el ID del último "!reset" por canal para ignorar mensajes anteriores a ese punto
reset_por_canal: dict[int, int] = {}


async def procesar_imagen_a_base64(session: aiohttp.ClientSession, url: str) -> str | None:
    """Descarga una imagen o GIF, toma el primer frame en RGB, lo redimensiona y devuelve data URI JPEG."""
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.read()
            if len(data) > 10 * 1024 * 1024:  # Límite 10 MB para cuidar la RAM
                return None

        img = Image.open(io.BytesIO(data))
        if getattr(img, "is_animated", False):
            img.seek(0)
        img = img.convert("RGB")
        img.thumbnail((1024, 1024))

        salida = io.BytesIO()
        img.save(salida, format="JPEG", quality=80)
        b64 = base64.b64encode(salida.getvalue()).decode("utf-8")
        return f"data:image/jpeg;base64,{b64}"
    except Exception as e:
        print(f"No se pudo procesar imagen ({url}): {e}")
        return None


def extraer_urls_visuales(msg: discord.Message) -> list[str]:
    """Obtiene URLs de imágenes adjuntas o vistas previas de GIFs (Tenor/Giphy) de un mensaje."""
    urls = []
    for att in msg.attachments:
        es_img = (att.content_type and att.content_type.startswith("image/")) or att.filename.lower().endswith(
            (".png", ".jpg", ".jpeg", ".webp", ".gif")
        )
        if es_img:
            urls.append(att.url)

    for emb in msg.embeds:
        if emb.image and emb.image.url:
            urls.append(emb.image.url)
        elif emb.thumbnail and emb.thumbnail.url:
            urls.append(emb.thumbnail.url)

    return urls[:2]  # Máximo 2 imágenes por mensaje


async def buscar_gif_giphy(session: aiohttp.ClientSession, query: str) -> str | None:
    """Busca un GIF en Giphy si el usuario configuró GIPHY_API_KEY."""
    if not GIPHY_API_KEY or not query.strip():
        return None
    try:
        params = {
            "api_key": GIPHY_API_KEY,
            "q": query.strip()[:50],
            "limit": 5,
            "rating": "pg-13",
        }
        async with session.get(
            "https://api.giphy.com/v1/gifs/search",
            params=params,
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            resultados = data.get("data", [])
            if not resultados:
                return None
            return random.choice(resultados).get("url")
    except Exception as e:
        print(f"Error buscando GIF en Giphy: {e}")
        return None


def construir_contexto_servidor(guild: discord.Guild | None) -> str:
    """Le pasa a la IA los emojis y stickers disponibles del servidor actual."""
    if not guild:
        return ""
    partes = []
    emojis = [e.name for e in guild.emojis if e.available][:30]
    if emojis:
        partes.append("Emojis del servidor disponibles (úsalos como :nombre:): " + ", ".join(emojis))
    stickers = [s.name for s in guild.stickers if s.available][:20]
    if stickers:
        partes.append("Stickers del servidor disponibles (para [STICKER:nombre]): " + ", ".join(stickers))
    if GIPHY_API_KEY:
        partes.append("GIFs habilitados: puedes usar [GIF:busqueda] ocasionalmente.")
    else:
        partes.append("GIFs deshabilitados: NO uses la etiqueta [GIF:...].")
    return "\n".join(partes)


def limpiar_y_extraer_acciones(texto: str, guild: discord.Guild | None):
    """Extrae etiquetas [REACT:...], [STICKER:...], [GIF:...], limpia texto y convierte :emoji_sv:."""
    reacciones = [r.strip() for r in re.findall(r"\[REACT:([^\]]+)\]", texto, flags=re.IGNORECASE)]
    stickers = [s.strip() for s in re.findall(r"\[STICKER:([^\]]+)\]", texto, flags=re.IGNORECASE)]
    gifs = [g.strip() for g in re.findall(r"\[GIF:([^\]]+)\]", texto, flags=re.IGNORECASE)]

    # Quitar etiquetas de acción del texto visible
    texto = re.sub(r"\[(?:REACT|STICKER|GIF):[^\]]+\]", "", texto, flags=re.IGNORECASE)
    texto = re.sub(r"^\[[^\]]+\]:\s*", "", texto.strip())
    texto = re.sub(r"^Nachalsuki:\s*", "", texto, flags=re.IGNORECASE)

    # Quitar líneas sueltas de roleplay *acción* o (acción)
    lineas_limpias = []
    for linea in texto.splitlines():
        l = linea.strip()
        if (l.startswith("*") and l.endswith("*") and l.count("*") == 2) or (l.startswith("(") and l.endswith(")")):
            continue
        lineas_limpias.append(linea)
    texto = "\n".join(lineas_limpias).strip()

    # Convertir :nombre_emoji: a formato real de Discord <:nombre:id> si existe en el server
    if guild and texto:
        mapa_emojis = {e.name.lower(): str(e) for e in guild.emojis if e.available}

        def reemplazar_emoji(match):
            nombre = match.group(1).lower()
            return mapa_emojis.get(nombre, match.group(0))

        texto = re.sub(r"(?<!<a)(?<!<):([a-zA-Z0-9_]+):(?!\d+>)", reemplazar_emoji, texto)

    return texto, reacciones[:2], (stickers[0] if stickers else None), (gifs[0] if gifs else None)


async def generar_respuesta_con_respaldo(mensajes: list) -> str:
    """Usa el modelo activo y rota automáticamente ante 429 (cuota), 500/503 (saturado) o 404/400."""
    global indice_modelo
    ultimo_error = None

    for intento in range(len(MODELOS)):
        idx = (indice_modelo + intento) % len(MODELOS)
        modelo_actual = MODELOS[idx]
        try:
            respuesta = await ai_client.chat.completions.create(
                model=modelo_actual,
                messages=mensajes,
                max_tokens=300,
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
            if status in (400, 403, 404, 429, 500, 503):
                continue
            raise

    raise ultimo_error or RuntimeError("Todos los modelos fallaron o se quedaron sin cuota.")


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
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.http_session: aiohttp.ClientSession | None = None

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession()
        await iniciar_servidor_web()

    async def close(self):
        if self.http_session and not self.http_session.closed:
            await self.http_session.close()
        await super().close()


intents = discord.Intents.default()
intents.message_content = True
bot = MiBot(intents=intents)


@bot.event
async def on_ready():
    print(f"Bot conectado correctamente como {bot.user} | Modelo inicial: {MODELOS[indice_modelo]}")


def formatear_texto_mensaje(msg: discord.Message) -> str:
    """Limpia menciones al bot y anota si el usuario mandó stickers o adjuntos."""
    texto = (
        msg.content
        .replace(f"<@{bot.user.id}>", "")
        .replace(f"<@!{bot.user.id}>", "")
        .strip()
    )
    extras = []
    if msg.stickers:
        extras.append("mandó sticker: " + ", ".join(s.name for s in msg.stickers))
    if msg.attachments:
        extras.append(f"adjuntó {len(msg.attachments)} archivo(s)")
    if extras:
        nota = f" ({'; '.join(extras)})"
        texto = f"{texto}{nota}".strip()
    return texto


async def obtener_contexto_canal(message: discord.Message, limite: int = 18) -> list[dict]:
    """Lee los últimos mensajes reales del canal y los agrupa en turnos limpios para la IA."""
    reset_id = reset_por_canal.get(message.channel.id)
    mensajes_raw = []

    async for msg in message.channel.history(limit=limite, before=message):
        if reset_id and msg.id <= reset_id:
            break
        if msg.content.strip().lower() in ("!reset", "!modelo"):
            continue
        mensajes_raw.append(msg)

    mensajes_raw.reverse()  # Orden cronológico (del más antiguo al más reciente)

    historial = []
    for msg in mensajes_raw:
        texto = formatear_texto_mensaje(msg)
        if not texto:
            continue

        if msg.author == bot.user:
            historial.append({"role": "assistant", "content": texto})
        else:
            linea = f"{msg.author.display_name} dijo: {texto}"
            # Agrupar mensajes seguidos de usuarios en un solo bloque para alternar limpio
            if historial and historial[-1]["role"] == "user":
                historial[-1]["content"] += f"\n{linea}"
            else:
                historial.append({"role": "user", "content": linea})

    return historial


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    contenido_lower = message.content.strip().lower()

    if contenido_lower == "!reset":
        reset_por_canal[message.channel.id] = message.id
        await message.reply("Listo, borré el contexto de este canal. Empezamos de cero.")
        return

    if contenido_lower == "!modelo":
        await message.reply(f"Ahorita estoy usando: `{MODELOS[indice_modelo]}`")
        return

    es_mencion = bot.user in message.mentions

    msg_ref = None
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

    texto_actual = formatear_texto_mensaje(message) or "hola"

    # Recoger imágenes/GIFs del mensaje actual o del mensaje al que le están respondiendo
    urls_imagenes = extraer_urls_visuales(message)
    if not urls_imagenes and isinstance(msg_ref, discord.Message):
        urls_imagenes = extraer_urls_visuales(msg_ref)

    async with message.channel.typing():
        try:
            historial_canal = await obtener_contexto_canal(message, limite=18)

            # Construir el último mensaje (solo texto o multimodal si hay imágenes/GIFs)
            texto_usuario_final = f"{message.author.display_name} dijo: {texto_actual}"
            if isinstance(msg_ref, discord.Message) and msg_ref.author != bot.user:
                ref_txt = formatear_texto_mensaje(msg_ref)
                if ref_txt:
                    texto_usuario_final = f"(Respondiendo a {msg_ref.author.display_name}: '{ref_txt}')\n{texto_usuario_final}"

            imagenes_b64 = []
            if urls_imagenes and bot.http_session:
                for u in urls_imagenes:
                    b64 = await procesar_imagen_a_base64(bot.http_session, u)
                    if b64:
                        imagenes_b64.append(b64)

            if imagenes_b64:
                contenido_final = [{"type": "text", "text": texto_usuario_final}]
                for b64 in imagenes_b64:
                    contenido_final.append({"type": "image_url", "image_url": {"url": b64}})
            else:
                contenido_final = texto_usuario_final

            # Si el último turno del historial también era "user" y no hay imágenes, combínalos
            if historial_canal and historial_canal[-1]["role"] == "user" and isinstance(contenido_final, str):
                historial_canal[-1]["content"] += f"\n{contenido_final}"
                mensajes_chat = historial_canal
            else:
                mensajes_chat = historial_canal + [{"role": "user", "content": contenido_final}]

            contexto_sv = construir_contexto_servidor(message.guild)
            prompt_completo = f"{SYSTEM_PROMPT}\n\n{contexto_sv}".strip()

            mensajes_para_ia = (
                [{"role": "system", "content": prompt_completo}]
                + EJEMPLOS_CHAT
                + mensajes_chat
            )

            texto_bruto = await generar_respuesta_con_respaldo(mensajes_para_ia)
            texto_respuesta, reacciones, nombre_sticker, query_gif = limpiar_y_extraer_acciones(
                texto_bruto, message.guild
            )

            # 1. Reaccionar al mensaje del usuario si la IA eligió un emoji
            for r in reacciones:
                emoji_a_usar = r
                if message.guild:
                    nombre_limpio = r.strip(":").lower()
                    for e in message.guild.emojis:
                        if e.available and e.name.lower() == nombre_limpio:
                            emoji_a_usar = e
                            break
                try:
                    await message.add_reaction(emoji_a_usar)
                except discord.HTTPException:
                    pass

            # 2. Buscar el sticker del servidor si la IA eligió uno
            sticker_obj = None
            if nombre_sticker and message.guild:
                for s in message.guild.stickers:
                    if s.available and s.name.lower() == nombre_sticker.lower():
                        sticker_obj = s
                        break

            # 3. Buscar GIF si la IA eligió uno y hay GIPHY_API_KEY
            gif_url = None
            if query_gif and bot.http_session:
                gif_url = await buscar_gif_giphy(bot.http_session, query_gif)

            # 4. Enviar respuesta (texto + sticker opcional, y GIF debajo si aplica)
            if texto_respuesta:
                if len(texto_respuesta) > 2000:
                    for i in range(0, len(texto_respuesta), 2000):
                        await message.reply(texto_respuesta[i:i + 2000])
                elif sticker_obj:
                    try:
                        await message.reply(texto_respuesta, stickers=[sticker_obj])
                    except discord.HTTPException:
                        await message.reply(texto_respuesta)
                else:
                    await message.reply(texto_respuesta)
            elif sticker_obj:
                await message.reply(stickers=[sticker_obj])
            elif not gif_url and not reacciones:
                await message.reply("oe me quedé en blanco, repite")

            if gif_url:
                await message.channel.send(gif_url)

        except Exception as e:
            print(f"Error definitivo con la API: {e}")
            await message.reply("se me trabó la cabeza un toque (error de API), intenta de nuevo")


if not DISCORD_TOKEN or not GEMINI_API_KEY:
    raise ValueError("Faltan DISCORD_TOKEN o GEMINI_API_KEY en las variables de entorno.")

bot.run(DISCORD_TOKEN)