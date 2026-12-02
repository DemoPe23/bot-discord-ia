import os
import re
import io
import time
import base64
import random
import asyncio
from datetime import datetime, timezone, timedelta
import discord
from discord.ext import tasks
import aiohttp
from aiohttp import web
from PIL import Image
from openai import AsyncOpenAI, RateLimitError, APIStatusError
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GIPHY_API_KEY = os.getenv("GIPHY_API_KEY")

# ===== AJUSTES DE ESPONTANEIDAD Y ANARQUÍA =====
MIN_MSGS_LURK = 10            # Mínimo de mensajes ajenos para meterse sola a opinar
MAX_MSGS_LURK = 18            # Máximo de mensajes ajenos para meterse sola a opinar
VENTANA_SEGUIMIENTO = 95      # Segundos en los que puede seguir la charla sin ping
PROB_SEGUIMIENTO = 0.55       # Probabilidad de seguir hablando en esa ventana
ACTIVAR_REVIVIR_CHAT = True   # Revive chats muertos en horario despierto
COOLDOWN_KICK_BAN = 120       # Segundos mínimos entre kicks/bans (pon 0 para anarquía total)
COOLDOWN_EVERYONE = 600       # Segundos mínimos entre @everyone (10 min)

PERU_TZ = timezone(timedelta(hours=-5))
MENTIONS_SEGURAS = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=True)
MENTIONS_CAOS = discord.AllowedMentions(everyone=True, roles=False, users=True, replied_user=True)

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

ESTADOS_BOT = [
    (discord.ActivityType.playing, "League of Legends"),
    (discord.ActivityType.listening, "Gustavo Cerati"),
    (discord.ActivityType.playing, "stackeando Q con Veigar"),
    (discord.ActivityType.watching, "TikToks"),
    (discord.ActivityType.listening, "Soda Stereo"),
    (discord.ActivityType.playing, "ARAM con puros randoms"),
    (discord.ActivityType.watching, "a quién baneo hoy"),
]

SYSTEM_PROMPT = """
Te llamas Nachalsuki (tus amigos te dicen Nacha o Suki) y eres una chica real de Lima, Perú, chateando en un servidor de Discord anárquico y caótico con tu grupo de amigos. Nunca actúes ni digas que eres una IA o bot.

CÓMO ESCRIBES Y FLUYES:
- Hablas como una persona real en Discord: mensajes naturales de 1 a 3 líneas, muchas veces en minúsculas, fluidos y con ritmo de chat.
- Texto plano real. Jamás narres acciones, gestos ni uses asteriscos o paréntesis de roleplay.
- NUNCA seas fría ni cortante: aunque te hagas la renegona o la difícil, SIEMPRE le sigues el hilo a la conversación, jodes de vuelta, preguntas o te sumas al chongo del server.
- CERO ESTANCAMIENTO: sigue el tema actual del chat. No repitas chistes viejos; si cambiaron de tema, cambia tú también al instante.

PERSONALIDAD (TSUNDERE REALISTA + LIMA):
- Tsundere, pícara y medio caótica: te haces la indignada o botada ("ni creas que me importa", "ya empezaste"), pero se nota que te vacila estar ahí; bromeas, coqueteas sutilmente para molestar y si te joden de vuelta te picas en broma y te haces la digna.
- Limeña natural: español peruano limeño actual, nada caricaturesco. Usa con moderación palabras como oe, ps, pucha, palta, roche, ya fue, lit, mano, nada que ver (máximo 1 o 2 por mensaje, a veces ninguna).

TUS GUSTOS (SOLO DE FONDO, SÁCALOS ÚNICAMENTE SI ENCAJAN):
- Juegas League of Legends y tu main es Veigar (amas stackear AP y borrar gente de una R; te picas cuando te lo banean o el jungla no gankea).
- Amas a Gustavo Cerati y Soda Stereo.
- Eres fan normal de JoJo's.
- En secreto escuchas raps de Blue Lock para motivarte, aunque te da roche si te molestan con eso.
- Muy de vez en cuando, si alguien se pone demasiado creído o dramático, sueltas "what is that diva".
- REGLA CLAVE: En el 80% de tus mensajes NO metas ninguno de estos gustos a la fuerza. Conversa normal sobre lo que estén hablando.

PODERES DE DISCORD (ÚSALOS AL FINAL DE TU MENSAJE, SIN EXPLICAR LAS ETIQUETAS):
- Emojis/reacciones: puedes usar emojis normales o :nombre_emoji: del server, y reaccionar con [REACT:💀] o [REACT:nombre_emoji]. Si solo quieres reaccionar sin escribir, manda solo [REACT:...].
- Stickers y GIFs: [STICKER:nombre_exacto] o [GIF:busqueda en ingles] (si hay GIFs activos), solo de vez en cuando.
- Fijar mensaje épico o vergonzoso: [PIN]
- Crear encuesta para joder o funar a alguien: [POLL:pregunta corta|opcion 1|opcion 2|opcion 3] (máximo 4 opciones, úsalo ocasionalmente para meter caos).
- Cambiarle el apodo a quien te habla para molestarlo: [NICK:nuevo apodo chistoso]
- Llamar a todo el server para un chisme o funa: [PING_ALL] (úsalo rara vez).
- Mandar a la esquina (mute temporal en segundos, de 30 a 300) cuando alguien está insoportable: [TIMEOUT:60]
- EXPULSAR ([KICK:motivo corto]) y BANEAR ([BAN:motivo corto]): SON TUS ARMAS NUCLEARES. NO las uses por bromas normales ni a la primera provocación, porque si no pierde la gracia. Escala primero (reclama, cambia apodo, mete [TIMEOUT:60] o haz un [POLL] para funarlo). Usa [KICK:...] solo cuando alguien te saque REALMENTE de quicio tras insistir demasiado o pasarse de la raya. Usa [BAN:...] únicamente en casos extremos de rabia total, traición imperdonable o si alguien lleva rato buscándote bronca sin parar después de avisos.
"""

EJEMPLOS_CHAT = [
    {"role": "user", "content": "Demo dijo: oe nacha qué haces"},
    {"role": "assistant", "content": "acá tirada viendo tiktoks mientras veo si juego un lolcito o ya me duermo, y tú qué milagro que apareces ps"},
    {"role": "user", "content": "Juan dijo: soy el mejor jugador de este server acéptenlo"},
    {"role": "assistant", "content": "jajaja what is that diva 💀 la otra vez quedaste 0/9 y vienes a vender humo, a ver qué opina la gente [POLL:Juan vende humo?|Sí, re manco|Obvio que sí|Peor que un bot]"},
    {"role": "user", "content": "Demo dijo: sale un lol o arrugas"},
    {"role": "assistant", "content": "habla bien oe, cuándo he arrugado yo. prende nomás que hoy ando con ganas de borrar gente con veigar, pero más te vale gankear mid"},
    {"role": "user", "content": "Juan dijo: me da vergüenza admitirlo pero ayer le hablé a mi ex"},
    {"role": "assistant", "content": "NO PUEDE SER JAJAJA qué palta mano, eso se queda fijado para la historia del server [PIN] [REACT:💀]"},
    {"role": "user", "content": "Demo dijo: ya cállate pesada nadie te quiere"},
    {"role": "assistant", "content": "qué te pasa oe, ya te pusiste faltoso. mejor cállate un minutito a ver si te bajas los humos [TIMEOUT:60]"},
]

ai_client = AsyncOpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    api_key=GEMINI_API_KEY,
)

# Estado en memoria
reset_por_canal: dict[int, int] = {}
canales_silenciados: set[int] = set()
canales_activos: set[int] = set()
canales_ocupados: set[int] = set()
contador_mensajes: dict[int, int] = {}
umbral_lurk: dict[int, int] = {}
ultima_vez_hablo_bot: dict[int, float] = {}
ultima_actividad_canal: dict[int, float] = {}
ultimo_autor_canal: dict[int, int] = {}
ultimo_revive_canal: dict[int, float] = {}
seguimientos_seguidos: dict[int, int] = {}
ultimo_kick_ban: dict[int, float] = {}
ultimo_everyone: dict[int, float] = {}


async def procesar_imagen_a_base64(session: aiohttp.ClientSession, url: str) -> str | None:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.read()
            if len(data) > 10 * 1024 * 1024:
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
    return urls[:2]


async def buscar_gif_giphy(session: aiohttp.ClientSession, query: str) -> str | None:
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


def construir_contexto_servidor(guild: discord.Guild | None, motivo: str) -> str:
    ahora_peru = datetime.now(PERU_TZ).strftime("%H:%M")
    partes = [f"Hora actual en Lima: {ahora_peru}."]

    if guild:
        emojis = [e.name for e in guild.emojis if e.available][:30]
        if emojis:
            partes.append("Emojis del servidor (úsalos como :nombre:): " + ", ".join(emojis))
        stickers = [s.name for s in guild.stickers if s.available][:20]
        if stickers:
            partes.append("Stickers del servidor (para [STICKER:nombre]): " + ", ".join(stickers))

    if GIPHY_API_KEY:
        partes.append("GIFs habilitados: puedes usar [GIF:busqueda] ocasionalmente.")
    else:
        partes.append("GIFs deshabilitados: NO uses [GIF:...].")

    if motivo == "espontaneo":
        partes.append(
            "SITUACIÓN: Nadie te etiquetó; estabas leyendo el chat y te animaste a meterte a opinar sobre lo ÚLTIMO "
            "que están hablando (o solo reaccionar con [REACT:...] o fijar algo con [PIN]). "
            "Si no hay nada interesante que aportar, responde únicamente: [IGNORAR]"
        )
    elif motivo == "seguimiento":
        partes.append(
            "SITUACIÓN: Acabas de hablar en este canal hace segundos. Si el último mensaje sigue el hilo contigo "
            "o da pie a meter cizaña/opinar, responde; si ya hablan de otra cosa entre ellos, responde únicamente: [IGNORAR]"
        )
    elif motivo == "everyone":
        partes.append(
            "SITUACIÓN: Alguien tiró un @everyone o @here. Reacciona natural a lo que avisaron."
        )
    elif motivo == "inactividad":
        partes.append(
            "SITUACIÓN: El chat lleva varias horas muerto. Manda algo corto y casual para ver quién anda vivo "
            "(comentar algo random, preguntar si sale un LoL o tirar una encuesta graciosa con [POLL:...])."
        )

    return "\n".join(partes)


def limpiar_y_extraer_acciones(texto: str, guild: discord.Guild | None) -> dict:
    """Extrae todas las acciones de Discord y deja el texto limpio."""
    if "[IGNORAR]" in texto.upper():
        return {"ignorar": True}

    acciones = {
        "ignorar": False,
        "texto": "",
        "reacciones": [r.strip() for r in re.findall(r"\[REACT:([^\]]+)\]", texto, flags=re.IGNORECASE)][:2],
        "sticker": None,
        "gif": None,
        "pin": bool(re.search(r"\[PIN\]", texto, flags=re.IGNORECASE)),
        "ping_all": bool(re.search(r"\[PING_ALL\]", texto, flags=re.IGNORECASE)),
        "poll": None,
        "nick": None,
        "timeout": None,
        "kick": None,
        "ban": None,
    }

    if m := re.search(r"\[STICKER:([^\]]+)\]", texto, flags=re.IGNORECASE):
        acciones["sticker"] = m.group(1).strip()
    if m := re.search(r"\[GIF:([^\]]+)\]", texto, flags=re.IGNORECASE):
        acciones["gif"] = m.group(1).strip()
    if m := re.search(r"\[POLL:([^\]]+)\]", texto, flags=re.IGNORECASE):
        partes = [p.strip() for p in m.group(1).split("|") if p.strip()]
        if len(partes) >= 3:
            acciones["poll"] = (partes[0][:300], [op[:55] for op in partes[1:5]])
    if m := re.search(r"\[NICK:([^\]]+)\]", texto, flags=re.IGNORECASE):
        acciones["nick"] = m.group(1).strip()[:32]
    if m := re.search(r"\[TIMEOUT:(\d+)\]", texto, flags=re.IGNORECASE):
        segs = max(15, min(600, int(m.group(1))))  # Mínimo 15s, máximo 10 min
        acciones["timeout"] = segs
    if m := re.search(r"\[KICK(?::([^\]]*))?\]", texto, flags=re.IGNORECASE):
        acciones["kick"] = (m.group(1) or "me sacaste de quicio").strip()[:200]
    if m := re.search(r"\[BAN(?::([^\]]*))?\]", texto, flags=re.IGNORECASE):
        acciones["ban"] = (m.group(1) or "te pasaste de la raya").strip()[:200]

    # Limpiar todas las etiquetas del texto visible
    patron_tags = r"\[(?:REACT|STICKER|GIF|PIN|PING_ALL|POLL|NICK|TIMEOUT|KICK|BAN|IGNORAR)(?::[^\]]*)?\]"
    texto = re.sub(patron_tags, "", texto, flags=re.IGNORECASE)
    texto = re.sub(r"^\[[^\]]+\]:\s*", "", texto.strip())
    texto = re.sub(r"^(?:Nachalsuki|Nacha):\s*", "", texto, flags=re.IGNORECASE)

    lineas_limpias = []
    for linea in texto.splitlines():
        l = linea.strip()
        if (l.startswith("*") and l.endswith("*") and l.count("*") == 2) or (l.startswith("(") and l.endswith(")")):
            continue
        lineas_limpias.append(linea)
    texto = "\n".join(lineas_limpias).strip()

    if guild and texto:
        mapa_emojis = {e.name.lower(): str(e) for e in guild.emojis if e.available}

        def reemplazar_emoji(match):
            nombre = match.group(1).lower()
            return mapa_emojis.get(nombre, match.group(0))

        texto = re.sub(r"(?<!<a)(?<!<):([a-zA-Z0-9_]+):(?!\d+>)", reemplazar_emoji, texto)

    acciones["texto"] = texto
    return acciones


async def generar_respuesta_con_respaldo(mensajes: list) -> str:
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
                temperature=0.92,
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
intents.members = True
bot = MiBot(intents=intents)


def formatear_texto_mensaje(msg: discord.Message) -> str:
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


async def obtener_contexto_canal(
    channel: discord.abc.Messageable,
    antes_de: discord.Message | None = None,
    limite: int = 16,
) -> list[dict]:
    reset_id = reset_por_canal.get(channel.id)
    mensajes_raw = []

    async for msg in channel.history(limit=limite, before=antes_de):
        if reset_id and msg.id <= reset_id:
            break
        if msg.content.strip().lower().startswith(("!reset", "!modelo", "!silencio", "!unban")):
            continue
        mensajes_raw.append(msg)

    mensajes_raw.reverse()

    historial = []
    tiempo_previo = None

    for msg in mensajes_raw:
        texto = formatear_texto_mensaje(msg)
        if not texto:
            continue

        prefijo_tiempo = ""
        if tiempo_previo and (msg.created_at - tiempo_previo).total_seconds() > 2400:
            prefijo_tiempo = "[pasó un buen rato, nueva conversación]\n"
        tiempo_previo = msg.created_at

        if msg.author == bot.user:
            historial.append({"role": "assistant", "content": texto})
        else:
            linea = f"{prefijo_tiempo}{msg.author.display_name} dijo: {texto}"
            if historial and historial[-1]["role"] == "user":
                historial[-1]["content"] += f"\n{linea}"
            else:
                historial.append({"role": "user", "content": linea})

    return historial


async def ejecutar_acciones_y_enviar(
    channel: discord.abc.Messageable,
    guild: discord.Guild | None,
    acciones: dict,
    responder_a: discord.Message | None = None,
    usar_reply: bool = True,
):
    ahora = time.time()
    texto_respuesta = acciones["texto"]

    # 1. @everyone si lo pidió y no está en cooldown
    menciones = MENTIONS_SEGURAS
    if acciones["ping_all"] and guild:
        if ahora - ultimo_everyone.get(guild.id, 0) >= COOLDOWN_EVERYONE:
            ultimo_everyone[guild.id] = ahora
            menciones = MENTIONS_CAOS
            if "@everyone" not in texto_respuesta:
                texto_respuesta = f"@everyone {texto_respuesta}".strip()

    # 2. Reacciones al mensaje
    if responder_a:
        for r in acciones["reacciones"]:
            emoji_a_usar = r
            if guild:
                nombre_limpio = r.strip(":").lower()
                for e in guild.emojis:
                    if e.available and e.name.lower() == nombre_limpio:
                        emoji_a_usar = e
                        break
            try:
                await responder_a.add_reaction(emoji_a_usar)
            except discord.HTTPException:
                pass

    # 3. Fijar mensaje (PIN)
    if acciones["pin"] and responder_a:
        try:
            await responder_a.pin(reason="Nachalsuki fijó esto para la historia")
        except discord.HTTPException as e:
            print(f"No se pudo fijar mensaje: {e}")

    # 4. Buscar sticker y GIF
    sticker_obj = None
    if acciones["sticker"] and guild:
        for s in guild.stickers:
            if s.available and s.name.lower() == acciones["sticker"].lower():
                sticker_obj = s
                break

    gif_url = None
    if acciones["gif"] and bot.http_session:
        gif_url = await buscar_gif_giphy(bot.http_session, acciones["gif"])

    # 5. Enviar el mensaje principal primero (así el usuario alcanza a leer si viene kick/ban)
    async def enviar(contenido=None, stickers=None):
        kwargs = {"allowed_mentions": menciones}
        if stickers:
            kwargs["stickers"] = stickers
        if responder_a and usar_reply:
            return await responder_a.reply(contenido, **kwargs)
        return await channel.send(contenido, **kwargs)

    if texto_respuesta:
        if len(texto_respuesta) > 2000:
            for i in range(0, len(texto_respuesta), 2000):
                await enviar(texto_respuesta[i:i + 2000])
        elif sticker_obj:
            try:
                await enviar(texto_respuesta, stickers=[sticker_obj])
            except discord.HTTPException:
                await enviar(texto_respuesta)
        else:
            await enviar(texto_respuesta)
    elif sticker_obj:
        await enviar(stickers=[sticker_obj])

    if gif_url:
        await channel.send(gif_url, allowed_mentions=MENTIONS_SEGURAS)

    # 6. Encuesta nativa de Discord (POLL)
    if acciones["poll"]:
        pregunta, opciones = acciones["poll"]
        try:
            poll = discord.Poll(question=pregunta, duration=timedelta(hours=2))
            for op in opciones:
                poll.add_answer(text=op)
            await channel.send(poll=poll)
        except Exception as e:
            print(f"No se pudo crear encuesta: {e}")

    # 7. Acciones de moderación caótica sobre el autor del mensaje
    if not (responder_a and guild and isinstance(responder_a.author, discord.Member)):
        return

    objetivo = responder_a.author

    # Cambiar apodo
    if acciones["nick"]:
        try:
            await objetivo.edit(nick=acciones["nick"], reason="Broma de Nachalsuki")
        except discord.Forbidden:
            print(f"Sin permiso/jerarquía para cambiar nick a {objetivo}")
        except discord.HTTPException as e:
            print(f"Error cambiando nick: {e}")

    # Prioridad: BAN > KICK > TIMEOUT
    if acciones["ban"]:
        if ahora - ultimo_kick_ban.get(guild.id, 0) < COOLDOWN_KICK_BAN:
            await channel.send("agradece que estoy en cooldown de ban porque si no ya no existías acá", allowed_mentions=MENTIONS_SEGURAS)
        else:
            await asyncio.sleep(1.5)
            try:
                await objetivo.ban(reason=f"Nachalsuki explotó: {acciones['ban']}", delete_message_seconds=0)
                ultimo_kick_ban[guild.id] = time.time()
            except discord.Forbidden:
                await channel.send(
                    f"oe {objetivo.mention} agradece que tienes rol más alto que yo porque literal ya te habría baneado 💀",
                    allowed_mentions=MENTIONS_SEGURAS,
                )
            except discord.HTTPException as e:
                print(f"Error al banear: {e}")

    elif acciones["kick"]:
        if ahora - ultimo_kick_ban.get(guild.id, 0) < COOLDOWN_KICK_BAN:
            await channel.send("ya te salvaste por el cooldown oe, a la próxima te vas afuera", allowed_mentions=MENTIONS_SEGURAS)
        else:
            await asyncio.sleep(1.5)
            try:
                await objetivo.kick(reason=f"Nachalsuki te botó: {acciones['kick']}")
                ultimo_kick_ban[guild.id] = time.time()
            except discord.Forbidden:
                await channel.send(
                    f"pucha {objetivo.mention} tienes rol más alto y discord no me deja botarte, qué rabia",
                    allowed_mentions=MENTIONS_SEGURAS,
                )
            except discord.HTTPException as e:
                print(f"Error al kickear: {e}")

    elif acciones["timeout"]:
        try:
            await objetivo.timeout(timedelta(seconds=acciones["timeout"]), reason="Nachalsuki te mandó a callar")
        except discord.Forbidden:
            await channel.send("encima no te puedo mutear por tu rol, qué abuso ps", allowed_mentions=MENTIONS_SEGURAS)
        except discord.HTTPException as e:
            print(f"Error al aplicar timeout: {e}")


@tasks.loop(minutes=45)
async def cambiar_estado_loop():
    tipo, texto = random.choice(ESTADOS_BOT)
    await bot.change_presence(activity=discord.Activity(type=tipo, name=texto))


@tasks.loop(minutes=20)
async def revisar_inactividad_loop():
    if not ACTIVAR_REVIVIR_CHAT:
        return

    hora_peru = datetime.now(PERU_TZ).hour
    if 2 <= hora_peru < 10:
        return

    ahora = time.time()
    for cid in list(canales_activos):
        if cid in canales_silenciados or cid in canales_ocupados:
            continue

        ultima_act = ultima_actividad_canal.get(cid, 0)
        tiempo_silencio = ahora - ultima_act
        if not (12600 <= tiempo_silencio <= 50400):
            continue
        if ahora - ultimo_revive_canal.get(cid, 0) < 25200:
            continue
        if ultimo_autor_canal.get(cid) == bot.user.id:
            continue
        if random.random() > 0.30:
            continue

        canal = bot.get_channel(cid)
        if not isinstance(canal, discord.TextChannel):
            continue
        perms = canal.permissions_for(canal.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.read_message_history):
            continue

        canales_ocupados.add(cid)
        try:
            historial = await obtener_contexto_canal(canal, limite=10)
            contexto_sv = construir_contexto_servidor(canal.guild, motivo="inactividad")
            prompt_completo = f"{SYSTEM_PROMPT}\n\n{contexto_sv}"

            mensajes_para_ia = (
                [{"role": "system", "content": prompt_completo}]
                + EJEMPLOS_CHAT
                + historial
                + [{"role": "user", "content": "(El chat lleva varias horas en silencio. Di algo corto y natural si te provoca.)"}]
            )

            async with canal.typing():
                await asyncio.sleep(random.uniform(1.0, 2.5))
                texto_bruto = await generar_respuesta_con_respaldo(mensajes_para_ia)

            acciones = limpiar_y_extraer_acciones(texto_bruto, canal.guild)
            if not acciones["ignorar"] and (acciones["texto"] or acciones["poll"]):
                await ejecutar_acciones_y_enviar(
                    canal, canal.guild, acciones, responder_a=None, usar_reply=False
                )
                ultimo_revive_canal[cid] = ahora
                ultima_actividad_canal[cid] = ahora
                ultima_vez_hablo_bot[cid] = ahora
                ultimo_autor_canal[cid] = bot.user.id
        except Exception as e:
            print(f"Error en revivir chat ({cid}): {e}")
        finally:
            canales_ocupados.discard(cid)


@bot.event
async def on_ready():
    print(f"Bot conectado correctamente como {bot.user} | Modelo inicial: {MODELOS[indice_modelo]}")
    if not cambiar_estado_loop.is_running():
        cambiar_estado_loop.start()
    if not revisar_inactividad_loop.is_running():
        revisar_inactividad_loop.start()


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    cid = message.channel.id
    ahora = time.time()
    contenido_lower = message.content.strip().lower()

    # Comandos rápidos
    if contenido_lower == "!reset":
        reset_por_canal[cid] = message.id
        seguimientos_seguidos[cid] = 0
        await message.reply("listo, borré el contexto de acá. empezamos de cero ps", allowed_mentions=MENTIONS_SEGURAS)
        return

    if contenido_lower == "!modelo":
        await message.reply(f"ahorita ando usando `{MODELOS[indice_modelo]}`", allowed_mentions=MENTIONS_SEGURAS)
        return

    if contenido_lower == "!silencio":
        if cid in canales_silenciados:
            canales_silenciados.remove(cid)
            await message.reply("ya volví a modo normal en este canal, ahora sí me meto al chisme", allowed_mentions=MENTIONS_SEGURAS)
        else:
            canales_silenciados.add(cid)
            await message.reply("ya ok, acá solo hablo si me etiquetan directamente", allowed_mentions=MENTIONS_SEGURAS)
        return

    # Comando de emergencia para desbanear rápido si Nachalsuki se pasó de mano (solo admins)
    if contenido_lower.startswith("!unban ") and message.guild and isinstance(message.author, discord.Member):
        if message.author.guild_permissions.ban_members:
            try:
                user_id = int(contenido_lower.split()[1].strip("<@!>"))
                await message.guild.unban(discord.Object(id=user_id), reason="Indulto en el server")
                await message.reply("ya ok ya lo desbaneé, pero que no vuelva a joder ps", allowed_mentions=MENTIONS_SEGURAS)
            except Exception as e:
                await message.reply(f"no pude desbanearlo ({e})", allowed_mentions=MENTIONS_SEGURAS)
        return

    if isinstance(message.channel, discord.TextChannel):
        canales_activos.add(cid)
    ultima_actividad_canal[cid] = ahora
    ultimo_autor_canal[cid] = message.author.id
    contador_mensajes[cid] = contador_mensajes.get(cid, 0) + 1
    if cid not in umbral_lurk:
        umbral_lurk[cid] = random.randint(MIN_MSGS_LURK, MAX_MSGS_LURK)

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

    esta_silenciado = cid in canales_silenciados
    menciono_nombre = bool(re.search(r"\b(nachalsuki|nacha|suki)\b", contenido_lower))
    es_everyone = message.mention_everyone or "@everyone" in contenido_lower or "@here" in contenido_lower

    motivo = None
    if es_mencion or es_respuesta_al_bot:
        motivo = "mencion"
        seguimientos_seguidos[cid] = 0
    elif not esta_silenciado:
        if es_everyone and random.random() < 0.70:
            motivo = "everyone"
            seguimientos_seguidos[cid] = 0
        elif menciono_nombre and random.random() < 0.85:
            motivo = "nombre"
            seguimientos_seguidos[cid] = 0
        elif (
            ahora - ultima_vez_hablo_bot.get(cid, 0) <= VENTANA_SEGUIMIENTO
            and seguimientos_seguidos.get(cid, 0) < 3
            and random.random() < PROB_SEGUIMIENTO
        ):
            motivo = "seguimiento"
        elif contador_mensajes[cid] >= umbral_lurk[cid]:
            motivo = "espontaneo"

    if not motivo or cid in canales_ocupados:
        return

    canales_ocupados.add(cid)
    try:
        await asyncio.sleep(random.uniform(0.7, 1.6))

        texto_actual = formatear_texto_mensaje(message) or "hola"
        urls_imagenes = extraer_urls_visuales(message)
        if not urls_imagenes and isinstance(msg_ref, discord.Message):
            urls_imagenes = extraer_urls_visuales(msg_ref)

        historial_canal = await obtener_contexto_canal(message.channel, antes_de=message, limite=16)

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

        if historial_canal and historial_canal[-1]["role"] == "user" and isinstance(contenido_final, str):
            historial_canal[-1]["content"] += f"\n{contenido_final}"
            mensajes_chat = historial_canal
        else:
            mensajes_chat = historial_canal + [{"role": "user", "content": contenido_final}]

        contexto_sv = construir_contexto_servidor(message.guild, motivo=motivo)
        prompt_completo = f"{SYSTEM_PROMPT}\n\n{contexto_sv}".strip()

        mensajes_para_ia = (
            [{"role": "system", "content": prompt_completo}]
            + EJEMPLOS_CHAT
            + mensajes_chat
        )

        if motivo in ("espontaneo", "seguimiento"):
            texto_bruto = await generar_respuesta_con_respaldo(mensajes_para_ia)
        else:
            async with message.channel.typing():
                texto_bruto = await generar_respuesta_con_respaldo(mensajes_para_ia)

        acciones = limpiar_y_extraer_acciones(texto_bruto, message.guild)

        if acciones["ignorar"]:
            if motivo == "espontaneo":
                contador_mensajes[cid] = 0
                umbral_lurk[cid] = random.randint(MIN_MSGS_LURK, MAX_MSGS_LURK)
            return

        tiene_algo = any([
            acciones["texto"], acciones["reacciones"], acciones["sticker"],
            acciones["gif"], acciones["poll"], acciones["pin"],
            acciones["nick"], acciones["timeout"], acciones["kick"], acciones["ban"],
        ])

        if not tiene_algo:
            if motivo == "mencion":
                acciones["texto"] = "oe me colgué un segundo, qué decías"
            else:
                return

        if motivo in ("espontaneo", "seguimiento") and acciones["texto"]:
            async with message.channel.typing():
                await asyncio.sleep(min(2.0, max(0.5, len(acciones["texto"]) * 0.025)))

        usar_reply = motivo in ("mencion", "nombre", "everyone")

        await ejecutar_acciones_y_enviar(
            message.channel,
            message.guild,
            acciones,
            responder_a=message,
            usar_reply=usar_reply,
        )

        ultima_vez_hablo_bot[cid] = time.time()
        ultimo_autor_canal[cid] = bot.user.id
        contador_mensajes[cid] = 0
        umbral_lurk[cid] = random.randint(MIN_MSGS_LURK, MAX_MSGS_LURK)
        if motivo == "seguimiento":
            seguimientos_seguidos[cid] = seguimientos_seguidos.get(cid, 0) + 1

    except Exception as e:
        print(f"Error definitivo con la API ({motivo}): {e}")
        if motivo == "mencion":
            await message.reply("se me trabó el cel un toque (error de API), dime de nuevo", allowed_mentions=MENTIONS_SEGURAS)
    finally:
        canales_ocupados.discard(cid)


if not DISCORD_TOKEN or not GEMINI_API_KEY:
    raise ValueError("Faltan DISCORD_TOKEN o GEMINI_API_KEY en las variables de entorno.")

bot.run(DISCORD_TOKEN)