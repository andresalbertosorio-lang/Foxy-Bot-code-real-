"""
ahorcado.py: ahorcado con imágenes.
- Solitario contra el bot (el bot elige la palabra).
- Multijugador 1 contra 1: cada uno escribe una palabra en secreto (solo la ve él)
  y gana quien adivine la del rival primero.
"""
import asyncio
import io
import json
import os
import random
import time
import traceback
import unicodedata
from typing import Optional

import discord
from discord import app_commands
from discord.ext import tasks
from PIL import Image, ImageDraw, ImageFont

DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
RUTA_CFG = os.path.join(DATA_DIR, "config_ahorcado.json")
RUTA_STATS = os.path.join(DATA_DIR, "stats_ahorcado.json")

PALABRAS = {
    "animales": ["perro", "gato", "elefante", "tortuga", "jirafa", "caballo", "delfin", "murcielago",
                 "pinguino", "leon", "serpiente", "cocodrilo", "canguro", "mariposa", "tiburon"],
    "comida": ["pizza", "chocolate", "manzana", "espagueti", "hamburguesa", "galleta", "aguacate",
               "tortilla", "helado", "sandia", "limon", "naranja", "queso", "ensalada", "pastel"],
    "paises": ["mexico", "espana", "japon", "canada", "brasil", "peru", "italia", "francia",
               "argentina", "colombia", "alemania", "egipto", "noruega", "portugal", "marruecos"],
    "objetos": ["teclado", "ventana", "paraguas", "reloj", "bicicleta", "telefono", "lampara",
                "mochila", "cuchillo", "tijeras", "almohada", "espejo", "guitarra", "sombrero", "martillo"],
    "naturaleza": ["montana", "rio", "volcan", "tormenta", "bosque", "desierto", "arcoiris", "playa",
                   "nube", "lluvia", "cascada", "estrella", "luna", "isla", "trueno"],
}
CATEGORIAS = {"animales": "🐾 Animales", "comida": "🍕 Comida", "paises": "🌍 Países",
              "objetos": "🔧 Objetos", "naturaleza": "🌿 Naturaleza"}
LARGOS = {"corta": ("Cortas (hasta 5 letras)", lambda n: n <= 5),
          "media": ("Medias (6 o 7 letras)", lambda n: 6 <= n <= 7),
          "larga": ("Largas (8 letras o más)", lambda n: n >= 8)}

CFG_DEFECTO = {"canal_id": None, "rol_id": None, "max_partidas": 5, "timeout_min": 10, "errores": 6,
               "pistas": True, "ping": True, "estadisticas": True, "categorias": list(PALABRAS)}
OPCIONES_BOOL = {
    "pistas": "Permitir pistas (revela una letra y cuesta un fallo)",
    "ping": "Mencionar a los jugadores al empezar y al terminar",
    "estadisticas": "Guardar victorias y ranking",
}

CONFIGS = {}
STATS = {}
partidas: dict = {}  # (guild_id, user_id) -> Juego
_bot = None


def _cargar(ruta):
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _guardar(ruta, datos):
    try:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print("No se pudo guardar", ruta, e, flush=True)


CONFIGS = _cargar(RUTA_CFG)
STATS = _cargar(RUTA_STATS)


def get_cfg(gid) -> dict:
    return {**CFG_DEFECTO, **CONFIGS.get(str(gid), {})}


def set_cfg(gid, **cambios):
    cfg = get_cfg(gid)
    cfg.update(cambios)
    CONFIGS[str(gid)] = cfg
    _guardar(RUTA_CFG, CONFIGS)


def norm(c: str) -> str:
    """Minúscula y sin tildes: 'Á' y 'a' cuentan como la misma letra."""
    return "".join(ch for ch in unicodedata.normalize("NFD", c.lower()) if unicodedata.category(ch) != "Mn")


def elegir_palabra_bot(categorias, largo):
    pool = [w for c in categorias if c in PALABRAS for w in PALABRAS[c] if LARGOS[largo][1](len(w))]
    return random.choice(pool or [w for c in PALABRAS.values() for w in c])


# ----------------------------------------------------------------------------
# REGLAS
# ----------------------------------------------------------------------------
class Juego:
    def __init__(self, gid, canal_id, modo, max_err, pistas, uid, nombre):
        self.gid, self.canal_id, self.modo = gid, canal_id, modo
        self.max_err, self.pistas = max_err, pistas
        self.asientos = [{"uid": uid, "bot": False, "nombre": nombre}, None]
        self.palabras = [None, None]          # palabras[i] = la palabra que eligió el jugador i
        self.fase = "lobby"                   # lobby -> palabras -> juego -> fin
        self.estado = [self._nuevo_estado(), self._nuevo_estado()]
        self.ganador = None                   # 0, 1, "empate" o None
        self.fin = None
        self.historial = []
        self.msg_id = None
        self.ultimo = time.time()
        self.lock = asyncio.Lock()

    @staticmethod
    def _nuevo_estado():
        return {"letras": set(), "fallos": [], "errores": 0, "estado": "jugando"}

    def nombre(self, i):
        a = self.asientos[i]
        return a["nombre"] if a else "—"

    def seat_de(self, uid) -> Optional[int]:
        for i, a in enumerate(self.asientos):
            if a and not a["bot"] and a["uid"] == uid:
                return i
        return None

    def uids(self):
        return [a["uid"] for a in self.asientos if a and not a["bot"]]

    def objetivo(self, seat) -> str:
        """La palabra que intenta adivinar `seat` es la del rival."""
        return self.palabras[1 - seat]

    def _log(self, texto):
        self.historial = (self.historial + [texto])[-5:]

    def empezar_juego(self):
        self.fase = "juego"
        self.ultimo = time.time()
        self._log("🎲 ¡Empieza! Adivina la palabra de tu rival.")

    def elegir_palabra(self, seat, texto) -> tuple:
        t = texto.strip()
        if not (3 <= len(t) <= 15) or not all(c.isalpha() for c in t):
            return False, "La palabra tiene que tener entre 3 y 15 letras, sin números ni espacios."
        if self.palabras[seat] is not None:
            return False, "Ya elegiste tu palabra."
        self.palabras[seat] = t.lower()
        self.ultimo = time.time()
        if self.palabras[0] and self.palabras[1]:
            self.empezar_juego()
        return True, f"✅ Palabra guardada: **{t.lower()}**. Solo tú la ves."

    def adivinar(self, seat, texto) -> tuple:
        est = self.estado[seat]
        if self.fase != "juego" or est["estado"] != "jugando":
            return False, "Ya no puedes jugar en esta partida."
        t = texto.strip()
        if not t or not all(c.isalpha() for c in t):
            return False, "Escribe una letra o una palabra completa (solo letras)."
        obj = self.objetivo(seat)
        nobj = norm(obj)
        nt = norm(t)
        self.ultimo = time.time()
        if len(nt) == 1:
            if nt in est["letras"] or nt in est["fallos"]:
                return False, f"La letra {nt.upper()} ya se usó."
            if nt in nobj:
                est["letras"].add(nt)
                msg = f"✅ **{nt.upper()}** está en la palabra."
                self._log(f"✅ {self.nombre(seat)} acierta la letra {nt.upper()}")
            else:
                est["fallos"].append(nt)
                est["errores"] += 1
                msg = f"❌ **{nt.upper()}** no está en la palabra."
                self._log(f"❌ {self.nombre(seat)} falla la letra {nt.upper()}")
        else:
            if nt == nobj:
                est["letras"].update(nobj)
                msg = "🎯 ¡Palabra acertada!"
            else:
                est["errores"] += 1
                msg = f"❌ {t.upper()} no es la palabra."
                self._log(f"❌ {self.nombre(seat)} prueba una palabra y falla")
        self._comprobar(seat)
        return True, msg

    def pista(self, seat) -> tuple:
        if not self.pistas:
            return False, "Las pistas están desactivadas en este servidor."
        est = self.estado[seat]
        if self.fase != "juego" or est["estado"] != "jugando":
            return False, "Ya no puedes pedir pistas."
        obj = norm(self.objetivo(seat))
        ocultas = [c for c in set(obj) if c not in est["letras"]]
        if not ocultas:
            return False, "No quedan letras por revelar."
        letra = random.choice(ocultas)
        est["letras"].add(letra)
        est["errores"] += 1
        self.ultimo = time.time()
        self._log(f"💡 {self.nombre(seat)} usa una pista (cuesta un fallo)")
        self._comprobar(seat)
        return True, f"💡 Pista: la letra **{letra.upper()}** está en la palabra (te costó un fallo)."

    def _comprobar(self, seat):
        est = self.estado[seat]
        obj = norm(self.objetivo(seat))
        if all(c in est["letras"] for c in obj):
            est["estado"] = "gana"
            self.fase, self.ganador = "fin", seat
            self.fin = f"🏆 ¡{self.nombre(seat)} adivinó primero la palabra **{self.objetivo(seat).upper()}**!" \
                if self.modo == "multi" else f"🏆 ¡Adivinaste la palabra **{self.objetivo(seat).upper()}**!"
            return
        if est["errores"] >= self.max_err:
            est["estado"] = "pierde"
            if self.modo == "solo":
                self.fase, self.ganador = "fin", None
                self.fin = f"💀 Te quedaste sin intentos. La palabra era **{self.objetivo(seat).upper()}**."
            elif self.estado[1 - seat]["estado"] == "pierde":
                self.fase, self.ganador = "fin", "empate"
                self.fin = "🤝 Los dos se quedaron sin intentos: empate."
            else:
                self._log(f"💀 {self.nombre(seat)} se queda sin intentos")

    def abandonar(self, seat):
        self.estado[seat]["estado"] = "pierde"
        self.fase = "fin"
        self.ganador = 1 - seat if self.modo == "multi" else None
        self.fin = (f"🏳️ {self.nombre(seat)} abandona. ¡Gana {self.nombre(1 - seat)}!" if self.modo == "multi"
                    else f"🏳️ Abandonaste. La palabra era **{self.objetivo(seat).upper()}**.")


def _activas(gid) -> int:
    return len({id(p) for (g, _), p in partidas.items() if g == gid})


def _registrar(j: Juego):
    g = STATS.setdefault(str(j.gid), {})
    for i, a in enumerate(j.asientos):
        if not a or a["bot"]:
            continue
        s = g.setdefault(str(a["uid"]), {"j": 0, "g": 0})
        s["j"] += 1
        if j.ganador == i:
            s["g"] += 1
    _guardar(RUTA_STATS, STATS)


def _cerrar(j: Juego):
    for u in j.uids():
        partidas.pop((j.gid, u), None)
    if get_cfg(j.gid)["estadisticas"] and j.modo == "multi":
        _registrar(j)


# ----------------------------------------------------------------------------
# IMÁGENES
# ----------------------------------------------------------------------------
def _fuente(tam, negrita=False):
    rutas = (["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if negrita else []) + \
            ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"]
    for r in rutas:
        try:
            return ImageFont.truetype(r, tam)
        except Exception:
            pass
    return ImageFont.load_default()


def _panel(titulo, progreso, fallos, errores, maximo, color_titulo="#222"):
    W, H = 380, 400
    img = Image.new("RGB", (W, H), "#f4f1e8")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, W - 4, H - 4), radius=16, outline="#8a7a5c", width=3)
    d.text((18, 14), titulo, fill=color_titulo, font=_fuente(18, True))
    # horca
    d.line((50, 300, 250, 300), fill="#5a4630", width=8)
    d.line((100, 300, 100, 70), fill="#5a4630", width=8)
    d.line((100, 70, 230, 70), fill="#5a4630", width=8)
    d.line((230, 70, 230, 105), fill="#333", width=4)
    partes = 6 if errores >= maximo else min(6, errores * 6 // max(1, maximo))
    if partes >= 1:
        d.ellipse((208, 105, 252, 149), outline="#222", width=4)
    if partes >= 2:
        d.line((230, 149, 230, 210), fill="#222", width=4)
    if partes >= 3:
        d.line((230, 165, 200, 190), fill="#222", width=4)
    if partes >= 4:
        d.line((230, 165, 260, 190), fill="#222", width=4)
    if partes >= 5:
        d.line((230, 210, 205, 250), fill="#222", width=4)
    if partes >= 6:
        d.line((230, 210, 255, 250), fill="#222", width=4)
    # palabra
    n = len(progreso)
    tam = 30 if n <= 8 else max(12, 240 // n)
    f = _fuente(tam, True)
    ancho_letra = max(14, (W - 40) // max(1, n))
    x0 = (W - ancho_letra * n) // 2
    for k, c in enumerate(progreso):
        cx = x0 + k * ancho_letra + ancho_letra // 2
        if c == "_":
            d.line((cx - ancho_letra // 3, 340, cx + ancho_letra // 3, 340), fill="#222", width=3)
        else:
            d.text((cx, 325), c.upper(), fill="#222", font=f, anchor="mm")
    d.text((18, 362), f"Errores: {errores}/{maximo}", fill="#333", font=_fuente(15))
    if fallos:
        d.text((18, 380), "Fallos: " + " ".join(x.upper() for x in fallos), fill="#a02020", font=_fuente(14))
    return img


def render_tablero(j: Juego) -> bytes:
    """Una o dos horcas (una por jugador). Solo muestra letras ya acertadas."""
    paneles = []
    seats = [0] if j.modo == "solo" else [0, 1]
    for s in seats:
        obj = j.objetivo(s) or ""
        est = j.estado[s]
        prog = "".join(c if norm(c) in est["letras"] else "_" for c in obj)
        rival = j.nombre(1 - s) if j.modo == "multi" else "palabra secreta"
        titulo = f"{j.nombre(s)} · palabra de {rival}" if j.modo == "multi" else "Adivina la palabra"
        if j.modo == "multi" and j.palabras[1 - s] is None:
            titulo = f"{j.nombre(s)} · esperando"
        if j.modo == "multi" and est["estado"] == "pierde":
            titulo += " (eliminado)"
        paneles.append(_panel(titulo[:40], prog, est["fallos"], est["errores"], j.max_err))
    W = sum(p.width for p in paneles) + 8 * (len(paneles) - 1)
    img = Image.new("RGB", (W, paneles[0].height), "#f4f1e8")
    x = 0
    for p in paneles:
        img.paste(p, (x, 0))
        x += p.width + 8
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ----------------------------------------------------------------------------
# DISCORD
# ----------------------------------------------------------------------------
async def _canal(cid):
    if not cid or _bot is None:
        return None
    try:
        return _bot.get_channel(cid) or await _bot.fetch_channel(cid)
    except Exception:
        return None


async def _borrar(cid, mid):
    try:
        ch = await _canal(cid)
        if ch:
            await ch.get_partial_message(mid).delete()
    except Exception:
        pass


def emb_lobby(j: Juego):
    filas = [f"**1.** {'<@' + str(j.asientos[0]['uid']) + '>'}"]
    filas.append(f"**2.** <@{j.asientos[1]['uid']}>" if j.asientos[1] else "**2.** _(libre)_")
    emb = discord.Embed(title="🔤 Ahorcado · multijugador",
                        description="Cada jugador escribe una palabra **en secreto**. Gana quien adivine la del rival primero.\n"
                                    "Pulsa **Unirse** y, cuando estén los dos, quien creó la partida pulsa **Empezar**.",
                        color=discord.Color.blurple())
    emb.add_field(name="Jugadores", value="\n".join(filas), inline=False)
    emb.add_field(name="Ajustes", value=f"Errores permitidos: {j.max_err} · Pistas: {'sí' if j.pistas else 'no'}", inline=False)
    return emb


def emb_palabras(j: Juego):
    estado = "\n".join(f"{'✅' if j.palabras[i] else '⏳'} {j.nombre(i)}" for i in range(2))
    emb = discord.Embed(title="🤫 Elige tu palabra",
                        description="Pulsa **Elegir mi palabra**. Solo la verás tú, y el rival tendrá que adivinarla.\n"
                                    "Cuando los dos la hayan elegido, empieza la partida.",
                        color=discord.Color.orange())
    emb.add_field(name="Estado", value=estado, inline=False)
    return emb


def emb_juego(j: Juego):
    desc = ""
    if j.modo == "multi":
        desc = "Cada uno intenta adivinar la palabra del rival. **Gana el primero que la acierte.**"
    else:
        desc = f"Adivina la palabra. Tienes **{j.max_err}** fallos."
    emb = discord.Embed(title="🔤 Ahorcado", description=desc, color=discord.Color.green())
    if j.historial:
        emb.add_field(name="Últimos movimientos", value="\n".join(j.historial[-4:]), inline=False)
    emb.set_footer(text="Pulsa Adivinar (letra o palabra completa)" + (" · Pista cuesta un fallo" if j.pistas else ""))
    return emb


def emb_final(j: Juego):
    emb = discord.Embed(title="🏁 Partida terminada", description=j.fin, color=discord.Color.gold())
    if j.historial:
        emb.add_field(name="Últimos movimientos", value="\n".join(j.historial[-4:]), inline=False)
    return emb


async def publicar(j: Juego):
    """Publica el estado actual de la partida. Llamar con j.lock adquirido."""
    canal = await _canal(j.canal_id)
    cfg = get_cfg(j.gid)
    kw = {"allowed_mentions": discord.AllowedMentions(users=True)}
    if j.fase == "lobby":
        emb, kw["view"] = emb_lobby(j), LobbyView(j)
    elif j.fase == "palabras":
        emb, kw["view"] = emb_palabras(j), PalabrasView(j)
    elif j.fase == "juego":
        emb, kw["view"] = emb_juego(j), JuegoView(j)
    else:
        _cerrar(j)
        emb = emb_final(j)
        if cfg["ping"] and j.modo == "multi":
            kw["content"] = " ".join(f"<@{u}>" for u in j.uids())
        if j.modo == "solo":
            kw["view"] = FinView(j)
    if j.fase in ("juego", "fin"):
        png = render_tablero(j)
        emb.set_image(url="attachment://ahorcado.png")
        kw["file"] = discord.File(io.BytesIO(png), filename="ahorcado.png")
    if j.fase == "juego" and j.modo == "multi" and cfg["ping"] and j.historial and "¡Empieza!" in j.historial[-1]:
        kw["content"] = " ".join(f"<@{u}>" for u in j.uids()) + " ¡a adivinar!"
    kw["embed"] = emb
    if canal is None:
        return
    msg = await canal.send(**kw)
    if j.msg_id:
        await _borrar(j.canal_id, j.msg_id)
    j.msg_id = msg.id


class PalabraModal(discord.ui.Modal, title="Tu palabra secreta"):
    def __init__(self, juego: Juego, seat: int):
        super().__init__()
        self.juego, self.seat = juego, seat
        self.campo = discord.ui.TextInput(label="Palabra (solo letras, de 3 a 15)", min_length=3, max_length=15)
        self.add_item(self.campo)

    async def on_submit(self, inter: discord.Interaction):
        j = self.juego
        async with j.lock:
            ok, msg = j.elegir_palabra(self.seat, self.campo.value)
            await inter.response.send_message(msg, ephemeral=True)
            if ok:
                await publicar(j)


class GuessModal(discord.ui.Modal, title="Adivinar"):
    def __init__(self, juego: Juego, seat: int):
        super().__init__()
        self.juego, self.seat = juego, seat
        self.campo = discord.ui.TextInput(label="Letra o palabra completa", min_length=1, max_length=20)
        self.add_item(self.campo)

    async def on_submit(self, inter: discord.Interaction):
        j = self.juego
        async with j.lock:
            ok, msg = j.adivinar(self.seat, self.campo.value)
            await inter.response.send_message(msg, ephemeral=True)
            if ok:
                await publicar(j)


class LobbyView(discord.ui.View):
    def __init__(self, j: Juego):
        super().__init__(timeout=1800)
        self.j = j

    @discord.ui.button(label="Unirse", emoji="➕", style=discord.ButtonStyle.success)
    async def unirse(self, inter: discord.Interaction, button: discord.ui.Button):
        j = self.j
        if j.asientos[1] is not None:
            return await inter.response.send_message("La partida ya está completa.", ephemeral=True)
        if j.seat_de(inter.user.id) is not None:
            return await inter.response.send_message("Ya estás en esta partida.", ephemeral=True)
        if (j.gid, inter.user.id) in partidas:
            return await inter.response.send_message("Ya estás en otra partida de ahorcado.", ephemeral=True)
        j.asientos[1] = {"uid": inter.user.id, "bot": False, "nombre": inter.user.display_name}
        partidas[(j.gid, inter.user.id)] = j
        await inter.response.edit_message(embed=emb_lobby(j), view=self)

    @discord.ui.button(label="Salir", emoji="🚪", style=discord.ButtonStyle.danger)
    async def salir(self, inter: discord.Interaction, button: discord.ui.Button):
        j = self.j
        seat = j.seat_de(inter.user.id)
        if seat is None:
            return await inter.response.send_message("No estás en esta partida.", ephemeral=True)
        if seat == 0:
            for u in j.uids():
                partidas.pop((j.gid, u), None)
            self.stop()
            return await inter.response.edit_message(content="❌ Partida cancelada por quien la creó.", embed=None, view=None)
        j.asientos[1] = None
        partidas.pop((j.gid, inter.user.id), None)
        await inter.response.edit_message(embed=emb_lobby(j), view=self)

    @discord.ui.button(label="Empezar", emoji="▶️", style=discord.ButtonStyle.primary)
    async def empezar(self, inter: discord.Interaction, button: discord.ui.Button):
        j = self.j
        if inter.user.id != j.asientos[0]["uid"]:
            return await inter.response.send_message("Solo quien creó la partida puede empezar.", ephemeral=True)
        if j.asientos[1] is None:
            return await inter.response.send_message("Falta el segundo jugador.", ephemeral=True)
        async with j.lock:
            j.fase = "palabras"
            self.stop()
            j.msg_id = inter.message.id
            await inter.response.edit_message(content="🤫 Elegid vuestras palabras.", embed=None, view=None)
            await publicar(j)


class PalabrasView(discord.ui.View):
    def __init__(self, j: Juego):
        super().__init__(timeout=1800)
        self.j = j

    @discord.ui.button(label="Elegir mi palabra", emoji="🤫", style=discord.ButtonStyle.primary)
    async def elegir(self, inter: discord.Interaction, button: discord.ui.Button):
        seat = self.j.seat_de(inter.user.id)
        if seat is None:
            return await inter.response.send_message("No estás en esta partida.", ephemeral=True)
        if self.j.palabras[seat] is not None:
            return await inter.response.send_message("Ya elegiste tu palabra. Espera al rival.", ephemeral=True)
        await inter.response.send_modal(PalabraModal(self.j, seat))


class JuegoView(discord.ui.View):
    def __init__(self, j: Juego):
        super().__init__(timeout=21600)
        self.j = j
        b_adivinar = discord.ui.Button(label="Adivinar", emoji="🔤", style=discord.ButtonStyle.primary)
        b_pista = discord.ui.Button(label="Pista", emoji="💡", style=discord.ButtonStyle.secondary, disabled=not j.pistas)
        b_adivinar.callback = self.adivinar
        b_pista.callback = self.pista
        self.add_item(b_adivinar)
        self.add_item(b_pista)
        if j.modo == "multi":
            b_rendirse = discord.ui.Button(label="Rendirse", emoji="🏳️", style=discord.ButtonStyle.danger)
            b_rendirse.callback = self.rendirse
            self.add_item(b_rendirse)

    async def _seat(self, inter):
        seat = self.j.seat_de(inter.user.id)
        if seat is None:
            await inter.response.send_message("No estás en esta partida.", ephemeral=True)
            return None
        if self.j.estado[seat]["estado"] != "jugando":
            await inter.response.send_message("Ya no puedes jugar en esta partida.", ephemeral=True)
            return None
        return seat

    async def adivinar(self, inter: discord.Interaction):
        seat = await self._seat(inter)
        if seat is not None:
            await inter.response.send_modal(GuessModal(self.j, seat))

    async def pista(self, inter: discord.Interaction):
        seat = await self._seat(inter)
        if seat is None:
            return
        async with self.j.lock:
            ok, msg = self.j.pista(seat)
            await inter.response.send_message(msg, ephemeral=True)
            if ok:
                await publicar(self.j)

    async def rendirse(self, inter: discord.Interaction):
        seat = await self._seat(inter)
        if seat is None:
            return
        async with self.j.lock:
            self.j.abandonar(seat)
            await inter.response.send_message("🏳️ Te rendiste.", ephemeral=True)
            await publicar(self.j)


class FinView(discord.ui.View):
    """Botón para jugar otra palabra en solitario."""

    def __init__(self, j: Juego):
        super().__init__(timeout=1800)
        self.j = j
        b = discord.ui.Button(label="Otra palabra", emoji="🎲", style=discord.ButtonStyle.primary)
        b.callback = self.otra
        self.add_item(b)

    async def otra(self, inter: discord.Interaction):
        cfg = get_cfg(self.j.gid)
        nuevo = Juego(self.j.gid, self.j.canal_id, "solo", self.j.max_err, self.j.pistas,
                      inter.user.id, inter.user.display_name)
        nuevo.palabras[1] = elegir_palabra_bot(cfg["categorias"], getattr(self.j, "largo", "media"))
        nuevo.largo = getattr(self.j, "largo", "media")
        nuevo.empezar_juego()
        partidas[(self.j.gid, inter.user.id)] = nuevo
        await inter.response.send_message("🎲 Nueva palabra lista.", ephemeral=True)
        await publicar(nuevo)


# ----------------------------------------------------------------------------
# COMANDOS
# ----------------------------------------------------------------------------
grupo = app_commands.Group(name="ahorcado", description="Juega al ahorcado", guild_only=True)
cfg_grupo = app_commands.Group(name="ahorcado-config", description="Configura el ahorcado (requiere Gestionar servidor)",
                               default_permissions=discord.Permissions(manage_guild=True), guild_only=True)


@grupo.command(name="jugar", description="Empieza un ahorcado en solitario o multijugador")
@app_commands.describe(modo="Solitario contra el bot o 1 contra 1",
                       largo="Longitud de la palabra (solo en solitario)",
                       canal="Canal donde se juega (vacío = este canal)")
@app_commands.choices(
    modo=[app_commands.Choice(name="Solitario (contra el bot)", value="solo"),
          app_commands.Choice(name="Multijugador (1 contra 1)", value="multi")],
    largo=[app_commands.Choice(name=v[0], value=k) for k, v in LARGOS.items()])
async def cmd_jugar(inter: discord.Interaction, modo: Optional[app_commands.Choice[str]] = None,
                    largo: Optional[app_commands.Choice[str]] = None, canal: Optional[discord.TextChannel] = None):
    cfg, gid, uid = get_cfg(inter.guild_id), inter.guild_id, inter.user.id
    destino = canal.id if canal else inter.channel_id
    modo_k = modo.value if modo else "solo"
    err = None
    if cfg["canal_id"] and destino != cfg["canal_id"]:
        err = f"🔤 En este servidor el ahorcado se juega en <#{cfg['canal_id']}>."
    if not err and cfg["rol_id"] and inter.user.get_role(cfg["rol_id"]) is None:
        err = f"Necesitas el rol <@&{cfg['rol_id']}> para jugar."
    if not err and (gid, uid) in partidas:
        err = "Ya tienes una partida de ahorcado. Termínala o usa `/ahorcado abandonar`."
    if not err and _activas(gid) >= cfg["max_partidas"]:
        err = "Hay demasiadas partidas activas en el servidor."
    if not err and not cfg["categorias"]:
        err = "No hay categorías activadas. Un admin debe activar alguna con `/ahorcado-config categoria`."
    if err:
        return await inter.response.send_message(err, ephemeral=True)

    j = Juego(gid, destino, modo_k, cfg["errores"], cfg["pistas"], uid, inter.user.display_name)
    j.largo = largo.value if largo else "media"
    partidas[(gid, uid)] = j
    if modo_k == "solo":
        j.palabras[1] = elegir_palabra_bot(cfg["categorias"], j.largo)
        j.empezar_juego()
        if destino == inter.channel_id:
            await inter.response.defer()
            return await _publicar_nuevo_en_respuesta(inter, j)
        ch = await _canal(destino)
        if ch is None:
            partidas.pop((gid, uid), None)
            return await inter.response.send_message("No puedo escribir en ese canal.", ephemeral=True)
        await publicar(j)
        return await inter.response.send_message(f"🔤 Partida creada en <#{destino}>.", ephemeral=True)

    # multijugador: primero el lobby
    if destino == inter.channel_id:
        await inter.response.send_message(embed=emb_lobby(j), view=LobbyView(j))
        j.msg_id = (await inter.original_response()).id
    else:
        ch = await _canal(destino)
        if ch is None:
            partidas.pop((gid, uid), None)
            return await inter.response.send_message("No puedo escribir en ese canal.", ephemeral=True)
        msg = await ch.send(embed=emb_lobby(j), view=LobbyView(j))
        j.msg_id = msg.id
        await inter.response.send_message(f"🔤 Partida creada en <#{destino}>.", ephemeral=True)


async def _publicar_nuevo_en_respuesta(inter, j: Juego):
    """En solitario en el mismo canal: publica el tablero como mensaje normal."""
    async with j.lock:
        await publicar(j)
    await inter.followup.send("🔤 ¡Empieza el ahorcado! Pulsa **Adivinar** en el tablero.", ephemeral=True)


@grupo.command(name="abandonar", description="Abandona tu partida de ahorcado")
async def cmd_abandonar(inter: discord.Interaction):
    j = partidas.get((inter.guild_id, inter.user.id))
    if not j:
        return await inter.response.send_message("No tienes ninguna partida de ahorcado.", ephemeral=True)
    if j.fase == "lobby":
        for u in j.uids():
            partidas.pop((j.gid, u), None)
        return await inter.response.send_message("❌ Saliste de la partida.", ephemeral=True)
    async with j.lock:
        j.abandonar(j.seat_de(inter.user.id))
        await inter.response.send_message("🏳️ Abandonaste.", ephemeral=True)
        await publicar(j)


@grupo.command(name="ranking", description="Mejores jugadores de ahorcado del servidor (multijugador)")
async def cmd_ranking(inter: discord.Interaction):
    g = STATS.get(str(inter.guild_id), {})
    top = sorted(((u, s) for u, s in g.items() if s.get("j", 0) > 0),
                 key=lambda kv: kv[1].get("g", 0), reverse=True)[:10]
    if not top:
        return await inter.response.send_message("Aún no hay partidas multijugador registradas.", ephemeral=True)
    medallas = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    lineas = [f"{medallas[i]} <@{u}> · {s.get('g', 0)} victorias de {s.get('j', 0)} partidas"
              for i, (u, s) in enumerate(top)]
    await inter.response.send_message("**🏆 Ranking de ahorcado**\n\n" + "\n".join(lineas),
                                      allowed_mentions=discord.AllowedMentions.none())


@grupo.command(name="ayuda", description="Cómo se juega al ahorcado")
async def cmd_ayuda(inter: discord.Interaction):
    await inter.response.send_message(
        "**🔤 Ahorcado**\n"
        "**Solitario:** el bot elige una palabra y tienes que adivinarla antes de quedarte sin intentos.\n"
        "**Multijugador:** cada uno escribe una palabra en secreto. Gana quien adivine la del rival primero.\n"
        "**Adivinar:** escribe una letra o la palabra completa. Un fallo cuesta un intento.\n"
        "**Pista:** revela una letra y cuesta un fallo (si el servidor lo permite).\n"
        "`/ahorcado abandonar` · `/ahorcado ranking`",
        ephemeral=True)


@cfg_grupo.command(name="canal", description="Canal donde se juega al ahorcado (vacío = cualquiera)")
async def acfg_canal(inter: discord.Interaction, canal: Optional[discord.TextChannel] = None):
    set_cfg(inter.guild_id, canal_id=canal.id if canal else None)
    await inter.response.send_message(f"✅ Canal del ahorcado: {canal.mention if canal else 'cualquiera'}", ephemeral=True)


@cfg_grupo.command(name="errores", description="Fallos permitidos antes de perder (4 a 8)")
async def acfg_errores(inter: discord.Interaction, cantidad: app_commands.Range[int, 4, 8]):
    set_cfg(inter.guild_id, errores=cantidad)
    await inter.response.send_message(f"✅ Fallos permitidos: {cantidad}", ephemeral=True)


@cfg_grupo.command(name="categoria", description="Activar o desactivar una categoría de palabras")
@app_commands.choices(categoria=[app_commands.Choice(name=v, value=k) for k, v in CATEGORIAS.items()])
async def acfg_categoria(inter: discord.Interaction, categoria: app_commands.Choice[str], activar: bool):
    lista = set(get_cfg(inter.guild_id)["categorias"])
    (lista.add if activar else lista.discard)(categoria.value)
    if not lista:
        return await inter.response.send_message("Tiene que quedar al menos una categoría.", ephemeral=True)
    set_cfg(inter.guild_id, categorias=[k for k in PALABRAS if k in lista])
    await inter.response.send_message(f"✅ {categoria.name}: {'activada' if activar else 'desactivada'}", ephemeral=True)


@cfg_grupo.command(name="maximo", description="Partidas activas a la vez en el servidor")
async def acfg_maximo(inter: discord.Interaction, partidas_max: app_commands.Range[int, 1, 30]):
    set_cfg(inter.guild_id, max_partidas=partidas_max)
    await inter.response.send_message(f"✅ Máximo de partidas: {partidas_max}", ephemeral=True)


@cfg_grupo.command(name="timeout", description="Minutos sin jugar antes de terminar la partida")
async def acfg_timeout(inter: discord.Interaction, minutos: app_commands.Range[int, 1, 1440]):
    set_cfg(inter.guild_id, timeout_min=minutos)
    await inter.response.send_message(f"✅ Timeout: {minutos} min", ephemeral=True)


@cfg_grupo.command(name="rol", description="Rol necesario para jugar (vacío = todos)")
async def acfg_rol(inter: discord.Interaction, rol: Optional[discord.Role] = None):
    set_cfg(inter.guild_id, rol_id=rol.id if rol else None)
    await inter.response.send_message(f"✅ Rol requerido: {rol.mention if rol else 'ninguno'}", ephemeral=True)


@cfg_grupo.command(name="opcion", description="Activa o desactiva una opción")
@app_commands.choices(opcion=[app_commands.Choice(name=v, value=k) for k, v in OPCIONES_BOOL.items()])
async def acfg_opcion(inter: discord.Interaction, opcion: app_commands.Choice[str], activar: bool):
    set_cfg(inter.guild_id, **{opcion.value: activar})
    await inter.response.send_message(f"✅ {opcion.name}: {'activado' if activar else 'desactivado'}", ephemeral=True)


@cfg_grupo.command(name="ver", description="Muestra la configuración del ahorcado")
async def acfg_ver(inter: discord.Interaction):
    c = get_cfg(inter.guild_id)
    canal = f"<#{c['canal_id']}>" if c["canal_id"] else "cualquiera"
    rol = f"<@&{c['rol_id']}>" if c["rol_id"] else "ninguno"
    cats = ", ".join(CATEGORIAS[k] for k in c["categorias"]) or "ninguna"
    estado = "\n".join(f"{'✅' if c[k] else '❌'} {v}" for k, v in OPCIONES_BOOL.items())
    await inter.response.send_message(
        f"**⚙️ Configuración del ahorcado**\nCanal: {canal} · Rol: {rol}\n"
        f"Fallos: {c['errores']} · Partidas máx.: {c['max_partidas']} · Timeout: {c['timeout_min']} min\n"
        f"Categorías: {cats}\n{estado}", ephemeral=True)


@cfg_grupo.command(name="reset", description="Restaura la configuración por defecto")
async def acfg_reset(inter: discord.Interaction):
    CONFIGS.pop(str(inter.guild_id), None)
    _guardar(RUTA_CFG, CONFIGS)
    await inter.response.send_message("✅ Configuración restaurada.", ephemeral=True)


# ----------------------------------------------------------------------------
# VIGILANCIA: inactividad
# ----------------------------------------------------------------------------
@tasks.loop(minutes=1)
async def revisar():
    try:
        ahora = time.time()
        for j in {id(x): x for x in partidas.values()}.values():
            limite = get_cfg(j.gid)["timeout_min"] * 60
            if ahora - j.ultimo <= limite:
                continue
            async with j.lock:
                if j.fase == "fin":
                    continue
                if j.fase == "lobby":
                    for u in j.uids():
                        partidas.pop((j.gid, u), None)
                    continue
                j.fase, j.ganador = "fin", "empate"
                j.fin = "⏰ La partida se cerró por inactividad."
                await publicar(j)
    except Exception:
        traceback.print_exc()


def grupos():
    return [grupo, cfg_grupo]


def iniciar(cliente):
    """Llamar desde setup_hook del bot."""
    global _bot
    _bot = cliente
    revisar.start()
