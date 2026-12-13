"""
Foxy Bot — bot de Discord con juegos (ajedrez, dominó y ahorcado)
 - Contra el bot (ELO 100-1000) y multijugador (PvP) con pings
 - 15 modos de juego y retos
 - Entrenador (lecciones, puzzles, consejos) y minijuegos de solitario
Necesita motor.py, domino.py y ahorcado.py en la misma carpeta.  Token en la variable DISCORD_TOKEN.
"""
import asyncio
import io
import json
import math
import os
import random
import sys
import time
import traceback
from typing import Optional

import chess
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import tasks

import motor
import ahorcado
import info as foxy_info
import domino
from motor import ELOS, MODOS, NOMBRES, LECCIONES, describir_jugada, interpretar

# ----------------------------------------------------------------------------
# CONFIGURACIÓN Y DATOS GUARDADOS
# ----------------------------------------------------------------------------
DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
RUTA_CONFIG = os.path.join(DATA_DIR, "foxy_config.json")
RUTA_STATS = os.path.join(DATA_DIR, "foxy_stats.json")
RUTA_PARTIDAS = os.path.join(DATA_DIR, "foxy_partidas.json")

CONFIG_DEFECTO = {
    "canal_id": None,                 # canal donde se juega (None = cualquiera)
    "canal_resultados": None,         # canal donde se publican las partidas terminadas
    "elos_permitidos": ELOS[:],
    "modos_permitidos": list(MODOS),
    "pvp": True,                      # partidas entre jugadores
    "vs_bot": True,                   # partidas contra el bot
    "permitir_deshacer": True,
    "permitir_tablas": True,
    "entrenador": True,               # consejos, lecciones, puzzles y minijuegos
    "ping_pvp": True,                 # mencionar al rival cuando le toca
    "ping_vs_bot": False,             # mencionarte cuando el bot ya jugó
    "mover_por_mensaje": True,
    "borrar_mensajes": False,         # borrar el mensaje con la jugada
    "borrar_tablero_anterior": True,  # deja solo el tablero más reciente
    "autocompletar": False,
    "estadisticas": True,
    "tema": "verde", "tamano": 480, "coordenadas": True,
    "resaltar_ultima": True, "voltear": True,
    "timeout_min": 30, "rol_id": None, "max_partidas": 5,
}

OPCIONES_BOOL = {
    "pvp": "Partidas entre jugadores (PvP)",
    "vs_bot": "Partidas contra el bot",
    "permitir_deshacer": "Permitir deshacer jugadas",
    "permitir_tablas": "Permitir ofrecer tablas",
    "entrenador": "Entrenador y minijuegos",
    "ping_pvp": "Mencionar al rival en cada jugada (PvP)",
    "ping_vs_bot": "Mencionar al jugador tras la jugada del bot",
    "mover_por_mensaje": "Mover escribiendo en el chat",
    "borrar_mensajes": "Borrar mensajes con jugadas",
    "borrar_tablero_anterior": "Borrar el tablero anterior",
    "autocompletar": "Sugerir jugadas legales al escribir",
    "estadisticas": "Guardar estadísticas y ranking",
    "coordenadas": "Coordenadas en el tablero",
    "resaltar_ultima": "Resaltar última jugada y jaque",
    "voltear": "Girar el tablero según tu color",
}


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
        print("No se pudo guardar", ruta, e)


CONFIGS: dict = _cargar(RUTA_CONFIG)
STATS: dict = _cargar(RUTA_STATS)


def get_cfg(guild_id) -> dict:
    return {**CONFIG_DEFECTO, **CONFIGS.get(str(guild_id), {})}


def set_cfg(guild_id, **cambios):
    cfg = get_cfg(guild_id)
    cfg.update(cambios)
    CONFIGS[str(guild_id)] = cfg
    _guardar(RUTA_CONFIG, CONFIGS)


# ----------------------------------------------------------------------------
# PARTIDAS
# ----------------------------------------------------------------------------
class Partida:
    def __init__(self, guild_id, canal_id, board, modo, blanco_id, negro_id, elo=None, entrenador=False):
        self.guild_id, self.canal_id, self.board, self.modo = guild_id, canal_id, board, modo
        self.blanco_id, self.negro_id = blanco_id, negro_id  # None = el bot
        self.elo = elo                                       # solo si juega el bot
        self.entrenador = entrenador
        self.nombres = {chess.WHITE: "Blancas", chess.BLACK: "Negras"}
        self.san: list = []
        self.desc: list = []
        self.ultimo = time.time()
        self.lock = asyncio.Lock()
        self.msg_id = None

    @property
    def vs_bot(self):
        return self.elo is not None

    def id_de(self, color):
        return self.blanco_id if color == chess.WHITE else self.negro_id

    def color_de(self, uid):
        if uid == self.blanco_id:
            return chess.WHITE
        if uid == self.negro_id:
            return chess.BLACK
        return None

    @property
    def humanos(self):
        return [x for x in (self.blanco_id, self.negro_id) if x is not None]

    @property
    def color_humano(self):
        return chess.WHITE if self.blanco_id is not None else chess.BLACK

    def mover(self, m: chess.Move):
        texto = describir_jugada(self.board, m)
        self.san.append(self.board.san(m))
        self.board.push(m)
        if self.board.is_checkmate():
            texto += " — **¡jaque mate!**"
        elif self.board.is_check():
            texto += " — ¡jaque!"
        self.desc.append(texto)


partidas: dict = {}  # (guild_id, user_id) -> Partida  (en PvP el mismo objeto va en las dos claves)

MOTIVOS = {
    chess.Termination.STALEMATE: "rey ahogado",
    chess.Termination.INSUFFICIENT_MATERIAL: "material insuficiente",
    chess.Termination.SEVENTYFIVE_MOVES: "la regla de 75 jugadas",
    chess.Termination.FIFTY_MOVES: "la regla de 50 jugadas",
    chess.Termination.FIVEFOLD_REPETITION: "repetición de posición",
    chess.Termination.THREEFOLD_REPETITION: "triple repetición",
}


def total_partidas(gid) -> int:
    return len({id(p) for (g, _), p in partidas.items() if g == gid})


def guardar_partidas():
    """Guarda las partidas en curso para que un reinicio no las pierda."""
    vistos, datos = set(), []
    for p in partidas.values():
        if id(p) in vistos:
            continue
        vistos.add(id(p))
        datos.append({
            "guild_id": p.guild_id, "canal_id": p.canal_id, "modo": p.modo,
            "blanco_id": p.blanco_id, "negro_id": p.negro_id, "elo": p.elo, "entrenador": p.entrenador,
            "nombres": {"w": p.nombres[chess.WHITE], "b": p.nombres[chess.BLACK]}, "msg_id": p.msg_id,
            "fen": p.board.root().fen(), "chess960": p.board.chess960,
            "jugadas": [m.uci() for m in p.board.move_stack],
        })
    _guardar(RUTA_PARTIDAS, datos)


def cargar_partidas():
    datos = _cargar(RUTA_PARTIDAS)
    if not isinstance(datos, list):
        return
    cargadas = 0
    for d in datos:
        try:
            cls = type(motor.crear_tablero(d["modo"]))
            p = Partida(d["guild_id"], d["canal_id"], cls(d["fen"], chess960=d["chess960"]), d["modo"],
                        d["blanco_id"], d["negro_id"], elo=d["elo"], entrenador=d["entrenador"])
            p.nombres = {chess.WHITE: d["nombres"]["w"], chess.BLACK: d["nombres"]["b"]}
            p.msg_id = d.get("msg_id")
            for u in d["jugadas"]:
                p.mover(chess.Move.from_uci(u))
            if p.vs_bot and p.board.turn != p.color_humano and not p.board.is_game_over():
                p.mover(motor.elegir_jugada(p.board.copy(), p.elo))
            for u in p.humanos:
                partidas[(p.guild_id, u)] = p
            cargadas += 1
        except Exception:
            traceback.print_exc()
    print(f"♻️ Partidas recuperadas: {cargadas}", flush=True)


def quien(p: Partida, color) -> str:
    uid = p.id_de(color)
    return f"<@{uid}>" if uid else f"🤖 Bot (ELO {p.elo})"


def evaluar_fin(p: Partida):
    o = p.board.outcome(claim_draw=True)
    if o is None:
        return None
    if o.winner is None:
        return f"🤝 Tablas por {MOTIVOS.get(o.termination, 'la regla del modo')}.", None
    como = "por jaque mate" if o.termination == chess.Termination.CHECKMATE else "por la regla del modo"
    if p.vs_bot:
        texto = f"🏆 ¡Ganaste {como}!" if o.winner == p.color_humano else f"💀 El bot gana {como}."
    else:
        texto = f"🏆 ¡{quien(p, o.winner)} gana {como}!"
    return texto, o.winner


def registrar(p: Partida, ganador):
    g = STATS.setdefault(str(p.guild_id), {})
    pref = "" if p.vs_bot else "pvp_"
    for color in (chess.WHITE, chess.BLACK):
        uid = p.id_de(color)
        if uid is None:
            continue
        s = g.setdefault(str(uid), {})
        for k in ("g", "p", "t", "pvp_g", "pvp_p", "pvp_t", "elo_max"):
            s.setdefault(k, 0)
        if ganador is None:
            s[pref + "t"] += 1
        elif ganador == color:
            s[pref + "g"] += 1
            if p.vs_bot:
                s["elo_max"] = max(s["elo_max"], p.elo)
        else:
            s[pref + "p"] += 1
    _guardar(RUTA_STATS, STATS)


async def cerrar_partida(p: Partida, ganador, texto=""):
    for u in p.humanos:
        partidas.pop((p.guild_id, u), None)
    guardar_partidas()
    cfg = get_cfg(p.guild_id)
    if cfg["estadisticas"]:
        registrar(p, ganador)
    if cfg["canal_resultados"]:
        try:
            ch = bot.get_channel(cfg["canal_resultados"]) or await bot.fetch_channel(cfg["canal_resultados"])
            jug = " ".join(f"{'⚪' if i == 0 else '⚫'} {quien(p, c)}" for i, c in enumerate((chess.WHITE, chess.BLACK)))
            movs = " ".join(f"{i // 2 + 1}.{s}" if i % 2 == 0 else s for i, s in enumerate(p.san))
            await ch.send(f"♟️ **Partida terminada** · {MODOS[p.modo][0]}\n{jug}\n{texto}\n"
                          f"```{movs[:1500]}```", allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            pass


async def intentar_jugada(gid, uid, texto):
    """Hace la jugada (y la respuesta del bot). Devuelve (estado, partida, texto_final)."""
    p = partidas.get((gid, uid))
    if p is None:
        return "nopartida", None, None
    async with p.lock:
        if p.board.turn != p.color_de(uid):
            return "noturno", p, None
        m = motor.parsear(p.board, texto)
        if m is None:
            return "ilegal", p, None
        p.mover(m)
        fin = evaluar_fin(p)
        if not fin and p.vs_bot:
            bm = await asyncio.to_thread(motor.elegir_jugada, p.board.copy(), p.elo)
            p.mover(bm)
            fin = evaluar_fin(p)
        p.ultimo = time.time()
        if fin:
            await cerrar_partida(p, fin[1], fin[0])
        return ("fin" if fin else "sigue"), p, (fin[0] if fin else None)


# ----------------------------------------------------------------------------
# TABLERO EN PANTALLA
# ----------------------------------------------------------------------------
def archivo(png: bytes, nombre: str) -> discord.File:
    return discord.File(io.BytesIO(png), filename=nombre)


def describir_ultimas(p: Partida, n: int = 2) -> str:
    lineas = []
    for i in range(max(0, len(p.desc) - n), len(p.desc)):
        color = chess.WHITE if i % 2 == 0 else chess.BLACK
        if p.vs_bot:
            q = "Tú" if color == p.color_humano else "🤖 Bot"
        else:
            q = f"{'⚪' if color == chess.WHITE else '⚫'} {p.nombres[color]}"
        lineas.append(f"{q}: {p.desc[i]}")
    return "\n".join(lineas)


async def construir(p: Partida, cfg: dict, fin: Optional[str] = None) -> dict:
    if fin:
        titulo, desc, color = "🏁 Partida terminada", fin, discord.Color.gold()
    elif p.vs_bot:
        titulo, desc, color = f"♟️ Tu turno · Bot ELO {p.elo}", "", discord.Color.green()
    else:
        titulo, desc, color = f"♟️ Turno de {p.nombres[p.board.turn]}", "", discord.Color.green()
    if p.modo != "normal":
        desc += f"\n🎮 Modo: **{MODOS[p.modo][0]}**"
    ult = describir_ultimas(p)
    desc += ("\n" + ult) if ult else "\nEmpieza la partida."

    orient = p.color_humano if (p.vs_bot and cfg["voltear"]) else chess.WHITE
    ultima = p.board.move_stack[-1] if p.board.move_stack else None
    png = await asyncio.to_thread(motor.render_png, p.board, orient, ultima, cfg)
    if png is None:
        desc += "\n```\n" + p.board.unicode(borders=False, empty_square="·") + "\n```"

    emb = discord.Embed(title=titulo, description=desc, color=color)
    if p.vs_bot:
        lado = "blancas" if p.color_humano == chess.WHITE else "negras"
        pie = f"{p.nombres[p.color_humano]} juega con {lado}"
    else:
        pie = f"⚪ {p.nombres[chess.WHITE]}  vs  ⚫ {p.nombres[chess.BLACK]}"
    if not fin:
        pie += " · Botón «Mover una pieza» o escribe: e2 e4 / caballo f3"
    emb.set_footer(text=pie)
    if p.entrenador and p.vs_bot and not fin:
        emb.add_field(name="🎓 Entrenador", value="\n".join(motor.consejos(p.board, p.color_humano))[:1000], inline=False)

    kw = {"embed": emb, "allowed_mentions": discord.AllowedMentions(users=True)}
    if png:
        emb.set_image(url="attachment://tablero.png")
        kw["file"] = archivo(png, "tablero.png")
    if not fin:
        kw["view"] = BotonMover(p)
        uid = p.id_de(p.board.turn)
        if uid is not None and ((not p.vs_bot and cfg["ping_pvp"]) or (p.vs_bot and cfg["ping_vs_bot"])):
            kw["content"] = f"<@{uid}> ¡te toca mover!"
    elif not p.vs_bot and cfg["ping_pvp"]:
        kw["content"] = " ".join(f"<@{u}>" for u in p.humanos)
    return kw


async def borrar_msg(canal_id, msg_id):
    try:
        ch = bot.get_channel(canal_id) or await bot.fetch_channel(canal_id)
        await ch.get_partial_message(msg_id).delete()
    except Exception:
        pass


async def enviar_tablero(destino, p: Partida, cfg: dict, fin=None, extra=None):
    kw = await construir(p, cfg, fin)
    if extra:
        kw["content"] = (extra + "\n" + kw.get("content", "")).strip()
    msg = await destino.send(**kw)
    if cfg["borrar_tablero_anterior"] and p.msg_id:
        await borrar_msg(p.canal_id, p.msg_id)
    p.msg_id = msg.id
    guardar_partidas()
    return msg


# ----------------------------------------------------------------------------
# SELECTORES DE JUGADA CON MENÚS (sirven para partidas, puzzles y minijuegos)
# ----------------------------------------------------------------------------
def _trozos(lista, n=25):
    return [lista[i:i + n] for i in range(0, len(lista), n)]


class SelectPieza(discord.ui.Select):
    def __init__(self, jugadas, board, callback, simple, opciones, n, total):
        super().__init__(placeholder="Elige la pieza" + (f" ({n}/{total})" if total > 1 else ""), options=opciones)
        self.jugadas, self.board, self.cb, self.simple = jugadas, board, callback, simple

    async def callback(self, inter: discord.Interaction):
        origen = chess.parse_square(self.values[0])
        sub = [m for m in self.jugadas if m.from_square == origen]
        if not sub:
            return await inter.response.edit_message(content="Esa pieza ya no puede moverse.", view=None)
        nombre = NOMBRES[self.board.piece_at(origen).piece_type]
        await inter.response.edit_message(
            content=f"**Paso 2:** ¿A dónde va tu {nombre} de **{self.values[0]}**?",
            view=DestinoView(sub, self.board, self.cb, self.simple, volver=self.jugadas))


class PiezaView(discord.ui.View):
    def __init__(self, jugadas, board, callback, simple=False):
        super().__init__(timeout=300)
        conteo: dict = {}
        for m in jugadas:
            conteo[m.from_square] = conteo.get(m.from_square, 0) + 1
        ops = []
        for sq in sorted(conteo, key=lambda x: (board.piece_at(x).piece_type, x)):
            pz = board.piece_at(sq)
            ops.append(discord.SelectOption(
                label=f"{pz.unicode_symbol()} {NOMBRES[pz.piece_type].capitalize()} en {chess.square_name(sq)}",
                description=f"{conteo[sq]} movimiento(s)", value=chess.square_name(sq)))
        trozos = _trozos(ops)
        for i, t in enumerate(trozos, 1):
            self.add_item(SelectPieza(jugadas, board, callback, simple, t, i, len(trozos)))


class SelectDestino(discord.ui.Select):
    def __init__(self, jugadas, callback, opciones, n, total):
        super().__init__(placeholder="Elige la casilla" + (f" ({n}/{total})" if total > 1 else ""), options=opciones)
        self.jugadas, self.cb = jugadas, callback

    async def callback(self, inter: discord.Interaction):
        m = next((x for x in self.jugadas if x.uci() == self.values[0]), None)
        if m is None:
            return await inter.response.edit_message(content="Jugada no disponible.", view=None)
        await self.cb(inter, m)


class DestinoView(discord.ui.View):
    def __init__(self, jugadas, board, callback, simple=False, volver=None):
        super().__init__(timeout=300)
        self.board, self.cb, self.simple, self.jug_volver = board, callback, simple, volver
        ops = []
        for m in sorted(jugadas, key=lambda m: (m.to_square, m.promotion or 0)):
            label = chess.square_name(m.to_square)
            if m.promotion:
                label += f" → corona a {NOMBRES[m.promotion]}"
            desc = None
            victima = board.piece_at(m.to_square)
            if not simple and board.is_castling(m):
                desc = "Enroque"
            elif not simple and board.is_en_passant(m):
                desc = "Captura al paso"
            elif victima is not None:
                desc = f"Captura {NOMBRES[victima.piece_type]}"
            ops.append(discord.SelectOption(label=label, description=desc, value=m.uci()))
        trozos = _trozos(ops)
        for i, t in enumerate(trozos, 1):
            self.add_item(SelectDestino(jugadas, callback, t, i, len(trozos)))
        if volver is not None:
            b = discord.ui.Button(label="Elegir otra pieza", emoji="↩️", style=discord.ButtonStyle.secondary)
            b.callback = self._volver
            self.add_item(b)

    async def _volver(self, inter: discord.Interaction):
        await inter.response.edit_message(content="**Paso 1:** ¿Qué pieza quieres mover?",
                                          view=PiezaView(self.jug_volver, self.board, self.cb, self.simple))


# ----------------------------------------------------------------------------
# BOTONES DE LAS PARTIDAS
# ----------------------------------------------------------------------------
async def mover_desde_panel(inter: discord.Interaction, move: chess.Move):
    await inter.response.defer()
    estado, p, fin = await intentar_jugada(inter.guild_id, inter.user.id, move.uci())
    if estado not in ("sigue", "fin"):
        return await inter.edit_original_response(content="❌ No se pudo hacer esa jugada.", view=None)
    await inter.edit_original_response(content="✅ Jugada hecha.", view=None)
    await enviar_tablero(inter.channel, p, get_cfg(inter.guild_id), fin)


async def abrir_panel(inter: discord.Interaction, p: Partida):
    if partidas.get((p.guild_id, inter.user.id)) is not p:
        return await inter.response.send_message("Esta partida no es tuya o ya terminó.", ephemeral=True)
    if p.board.turn != p.color_de(inter.user.id):
        return await inter.response.send_message("Todavía no es tu turno.", ephemeral=True)
    await inter.response.send_message("**Paso 1:** ¿Qué pieza quieres mover?",
                                      view=PiezaView(list(p.board.legal_moves), p.board, mover_desde_panel),
                                      ephemeral=True)


class BotonMover(discord.ui.View):
    def __init__(self, p: Partida):
        super().__init__(timeout=3600)
        self.p = p

    @discord.ui.button(label="Mover una pieza", emoji="♟️", style=discord.ButtonStyle.primary)
    async def mover(self, inter: discord.Interaction, button: discord.ui.Button):
        await abrir_panel(inter, self.p)


class RetoView(discord.ui.View):
    def __init__(self, retador, oponente, modo, color_retador, nombres):
        super().__init__(timeout=300)
        self.retador, self.oponente, self.modo = retador, oponente, modo
        self.color_retador, self.nombres, self.mensaje = color_retador, nombres, None

    async def on_timeout(self):
        if self.mensaje:
            try:
                await self.mensaje.edit(content="⌛ El reto expiró.", embed=None, view=None)
            except Exception:
                pass

    @discord.ui.button(label="Aceptar", emoji="✅", style=discord.ButtonStyle.success)
    async def aceptar(self, inter: discord.Interaction, button: discord.ui.Button):
        if inter.user.id != self.oponente:
            return await inter.response.send_message("Este reto no es para ti.", ephemeral=True)
        gid, cfg = inter.guild_id, get_cfg(inter.guild_id)
        if (gid, self.retador) in partidas or (gid, self.oponente) in partidas:
            return await inter.response.send_message("Alguno de los dos ya está en una partida.", ephemeral=True)
        if total_partidas(gid) >= cfg["max_partidas"]:
            return await inter.response.send_message("Hay demasiadas partidas activas en el servidor.", ephemeral=True)
        self.stop()
        blanco, negro = (self.retador, self.oponente) if self.color_retador == chess.WHITE else (self.oponente, self.retador)
        p = Partida(gid, inter.channel_id, motor.crear_tablero(self.modo), self.modo, blanco, negro)
        p.nombres = {chess.WHITE: self.nombres[blanco], chess.BLACK: self.nombres[negro]}
        partidas[(gid, blanco)] = p
        partidas[(gid, negro)] = p
        await inter.response.edit_message(content="⚔️ ¡Reto aceptado! Que empiece la partida.", embed=None, view=None)
        await enviar_tablero(inter.channel, p, cfg)

    @discord.ui.button(label="Rechazar", emoji="✖️", style=discord.ButtonStyle.danger)
    async def rechazar(self, inter: discord.Interaction, button: discord.ui.Button):
        if inter.user.id not in (self.oponente, self.retador):
            return await inter.response.send_message("Este reto no es tuyo.", ephemeral=True)
        self.stop()
        await inter.response.edit_message(content="❌ Reto cancelado.", embed=None, view=None)


class TablasView(discord.ui.View):
    def __init__(self, p: Partida, recibe_id):
        super().__init__(timeout=300)
        self.p, self.recibe = p, recibe_id

    @discord.ui.button(label="Aceptar tablas", emoji="🤝", style=discord.ButtonStyle.success)
    async def aceptar(self, inter: discord.Interaction, button: discord.ui.Button):
        if inter.user.id != self.recibe:
            return await inter.response.send_message("Esta oferta no es para ti.", ephemeral=True)
        if partidas.get((self.p.guild_id, self.recibe)) is not self.p:
            return await inter.response.send_message("La partida ya terminó.", ephemeral=True)
        self.stop()
        await inter.response.edit_message(content="🤝 Tablas aceptadas.", view=None)
        await cerrar_partida(self.p, None, "🤝 Tablas por acuerdo.")
        await enviar_tablero(inter.channel, self.p, get_cfg(self.p.guild_id), "🤝 Tablas por acuerdo.")

    @discord.ui.button(label="Rechazar", emoji="✖️", style=discord.ButtonStyle.danger)
    async def rechazar(self, inter: discord.Interaction, button: discord.ui.Button):
        if inter.user.id != self.recibe:
            return await inter.response.send_message("Esta oferta no es para ti.", ephemeral=True)
        self.stop()
        await inter.response.edit_message(content="✖️ Tablas rechazadas. ¡Sigan jugando!", view=None)


# ----------------------------------------------------------------------------
# BOT Y GRUPOS DE COMANDOS
# ----------------------------------------------------------------------------
class Bot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # actívalo también en el Developer Portal
        super().__init__(intents=intents, activity=discord.Game("/foxy ayuda · Foxy Bot"))
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        for g in (foxy, ajedrez, entrenador, config_grp, *domino.grupos(), *ahorcado.grupos()):
            self.tree.add_command(g)
        domino.iniciar(self)
        ahorcado.iniciar(self)
        cargar_partidas()
        await self.tree.sync()
        revisar_timeouts.start()
        vigilante.start()
        await iniciar_keepalive()


bot = Bot()
ajedrez = app_commands.Group(name="ajedrez", description="Juega ajedrez", guild_only=True)
entrenador = app_commands.Group(name="entrenador", description="Aprende y practica ajedrez", guild_only=True)
config_grp = app_commands.Group(
    name="ajedrez-config", description="Configura el ajedrez (requiere Gestionar servidor)",
    default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

ELO_CHOICES = [app_commands.Choice(name=f"ELO {e}", value=e) for e in ELOS]
MODO_CHOICES = [app_commands.Choice(name=v[0][:100], value=k) for k, v in MODOS.items()]
MODO_PVP_CHOICES = [app_commands.Choice(name=v[0][:100], value=k) for k, v in MODOS.items() if v[3]]
foxy = app_commands.Group(name="foxy", description="Foxy Bot: ayuda e información")


@foxy.command(name="ayuda", description="Qué puede hacer Foxy Bot y cómo empezar")
async def cmd_foxy_ayuda(inter: discord.Interaction):
    await inter.response.send_message(
        "**🦊 Foxy Bot**\n"
        "Juegos para tu servidor:\n"
        "♟️ **Ajedrez** · `/ajedrez ayuda`, `/ajedrez jugar`, `/entrenador lecciones`\n"
        "🎲 **Dominó** · `/domino ayuda`, `/domino crear`\n"
        "🔤 **Ahorcado** · `/ahorcado ayuda`, `/ahorcado jugar`\n\n"
        "Cada juego se configura con su comando `-config` (requiere Gestionar servidor).\n"
        "Más información: `/foxy info`",
        ephemeral=True)


@foxy.command(name="info", description="Versión y datos de Foxy Bot")
async def cmd_foxy_info(inter: discord.Interaction):
    emb = discord.Embed(title=f"🦊 {foxy_info.NOMBRE} v{foxy_info.VERSION}",
                        description=foxy_info.DESCRIPCION, color=discord.Color.orange())
    emb.add_field(name="Servidores", value=str(len(bot.guilds)))
    emb.add_field(name="Latencia", value=f"{round(bot.latency * 1000)} ms" if not math.isnan(bot.latency) else "—")
    await inter.response.send_message(embed=emb, ephemeral=True)


@foxy.command(name="ping", description="Comprueba que Foxy Bot responde")
async def cmd_foxy_ping(inter: discord.Interaction):
    await inter.response.send_message("🦊 ¡Aquí estoy!", ephemeral=True)


COLOR_CHOICES = [app_commands.Choice(name="Blancas", value="blancas"),
                 app_commands.Choice(name="Negras", value="negras"),
                 app_commands.Choice(name="Aleatorio", value="aleatorio")]


def validar(inter: discord.Interaction, cfg: dict, canal=True) -> Optional[str]:
    if canal and cfg["canal_id"] and inter.channel_id != cfg["canal_id"]:
        return f"♟️ El ajedrez se juega en <#{cfg['canal_id']}>."
    if cfg["rol_id"] and inter.user.get_role(cfg["rol_id"]) is None:
        return f"Necesitas el rol <@&{cfg['rol_id']}> para jugar."
    return None


def elegir_color(valor: Optional[str]) -> bool:
    if valor == "blancas":
        return chess.WHITE
    if valor == "negras":
        return chess.BLACK
    return random.choice([chess.WHITE, chess.BLACK])


@bot.tree.error
async def on_app_command_error(inter: discord.Interaction, error: app_commands.AppCommandError):
    traceback.print_exception(type(error), error, error.__traceback__)
    texto = "⚠️ Algo falló. Inténtalo de nuevo en unos segundos."
    try:
        if inter.response.is_done():
            await inter.followup.send(texto, ephemeral=True)
        else:
            await inter.response.send_message(texto, ephemeral=True)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# /ajedrez  (partidas)
# ----------------------------------------------------------------------------
@ajedrez.command(name="jugar", description="Empieza una partida contra el bot")
@app_commands.describe(elo="Nivel del bot", color="Tu color", modo="Modo de juego o reto",
                       entrenador="Activa los consejos del entrenador durante la partida")
@app_commands.choices(elo=ELO_CHOICES, color=COLOR_CHOICES, modo=MODO_CHOICES)
async def cmd_jugar(inter: discord.Interaction, elo: app_commands.Choice[int],
                    color: Optional[app_commands.Choice[str]] = None,
                    modo: Optional[app_commands.Choice[str]] = None, entrenador: bool = False):
    cfg, gid, uid = get_cfg(inter.guild_id), inter.guild_id, inter.user.id
    modo_k = modo.value if modo else "normal"
    err = validar(inter, cfg)
    if not err and not cfg["vs_bot"]:
        err = "Las partidas contra el bot están desactivadas en este servidor."
    if not err and elo.value not in cfg["elos_permitidos"]:
        err = "ELO no permitido aquí. Permitidos: " + ", ".join(map(str, cfg["elos_permitidos"]))
    if not err and modo_k not in cfg["modos_permitidos"]:
        err = "Ese modo está desactivado en este servidor. Mira `/ajedrez modos`."
    if not err and (gid, uid) in partidas:
        err = "Ya tienes una partida. Usa `/ajedrez ver` o `/ajedrez rendirse`."
    if not err and total_partidas(gid) >= cfg["max_partidas"]:
        err = "Hay demasiadas partidas activas en el servidor. Prueba más tarde."
    if err:
        return await inter.response.send_message(err, ephemeral=True)

    col = elegir_color(color.value if color else None)
    p = Partida(gid, inter.channel_id, motor.crear_tablero(modo_k, col), modo_k,
                uid if col == chess.WHITE else None, uid if col == chess.BLACK else None,
                elo=elo.value, entrenador=bool(entrenador and cfg["entrenador"]))
    p.nombres = {col: inter.user.display_name, (not col): f"Bot ELO {elo.value}"}
    partidas[(gid, uid)] = p
    await inter.response.defer()
    if col == chess.BLACK:
        p.mover(await asyncio.to_thread(motor.elegir_jugada, p.board.copy(), p.elo))
    intro = "Pulsa **♟️ Mover una pieza**" + (" o escribe en el chat (ej: `e2 e4`, `caballo f3`)." if cfg["mover_por_mensaje"] else ".")
    if p.modo != "normal":
        intro += f"\n{MODOS[p.modo][1]}"
    await enviar_tablero(inter.followup, p, cfg, extra=intro)


@ajedrez.command(name="retar", description="Reta a otro jugador (multijugador)")
@app_commands.describe(oponente="A quién retas", modo="Modo de juego", color="Tu color")
@app_commands.choices(modo=MODO_PVP_CHOICES, color=COLOR_CHOICES)
async def cmd_retar(inter: discord.Interaction, oponente: discord.Member,
                    modo: Optional[app_commands.Choice[str]] = None,
                    color: Optional[app_commands.Choice[str]] = None):
    cfg, gid = get_cfg(inter.guild_id), inter.guild_id
    modo_k = modo.value if modo else "normal"
    err = validar(inter, cfg)
    if not err and not cfg["pvp"]:
        err = "El multijugador está desactivado en este servidor."
    if not err and (oponente.bot or oponente.id == inter.user.id):
        err = "Elige a otra persona (no a ti ni a un bot)."
    if not err and modo_k not in cfg["modos_permitidos"]:
        err = "Ese modo está desactivado en este servidor."
    if not err and ((gid, inter.user.id) in partidas or (gid, oponente.id) in partidas):
        err = "Alguno de los dos ya está en una partida."
    if not err and total_partidas(gid) >= cfg["max_partidas"]:
        err = "Hay demasiadas partidas activas en el servidor."
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    col = elegir_color(color.value if color else None)
    nombres = {inter.user.id: inter.user.display_name, oponente.id: oponente.display_name}
    view = RetoView(inter.user.id, oponente.id, modo_k, col, nombres)
    emb = discord.Embed(title="⚔️ ¡Reto de ajedrez!",
                        description=f"{inter.user.mention} te reta a **{MODOS[modo_k][0]}**.\n"
                                    f"{MODOS[modo_k][1]}\nÉl/ella juega con **{'blancas' if col else 'negras'}**.",
                        color=discord.Color.orange())
    await inter.response.send_message(content=oponente.mention, embed=emb, view=view,
                                      allowed_mentions=discord.AllowedMentions(users=True))
    view.mensaje = await inter.original_response()


@ajedrez.command(name="mover", description="Mueve una pieza con menús, o escribiendo (e2 e4, caballo f3...)")
@app_commands.describe(jugada="Opcional. Ej: e2 e4 · caballo f3 · enroque corto. Vacío = eliges con menús")
async def cmd_mover(inter: discord.Interaction, jugada: Optional[str] = None):
    cfg, gid, uid = get_cfg(inter.guild_id), inter.guild_id, inter.user.id
    err = validar(inter, cfg)
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    p = partidas.get((gid, uid))
    if not p:
        return await inter.response.send_message("No tienes ninguna partida. Empieza con `/ajedrez jugar` o `/ajedrez retar`.", ephemeral=True)
    if p.board.turn != p.color_de(uid):
        return await inter.response.send_message("Todavía no es tu turno.", ephemeral=True)
    if not jugada:
        return await abrir_panel(inter, p)
    m, error = interpretar(p.board, jugada)
    if m is None:
        return await inter.response.send_message(
            error or f"❌ No entendí `{jugada}`. Prueba `e2 e4`, `caballo f3` o `enroque corto`, o usa `/ajedrez mover` sin nada para elegir con menús.",
            ephemeral=True)
    await inter.response.defer()
    estado, p, fin = await intentar_jugada(gid, uid, m.uci())
    if estado not in ("sigue", "fin"):
        return await inter.followup.send("No se pudo hacer esa jugada.", ephemeral=True)
    await enviar_tablero(inter.followup, p, cfg, fin)


@cmd_mover.autocomplete("jugada")
async def ac_jugada(inter: discord.Interaction, actual: str):
    cfg = get_cfg(inter.guild_id)
    p = partidas.get((inter.guild_id, inter.user.id))
    if not cfg["autocompletar"] or not p or p.board.turn != p.color_de(inter.user.id):
        return []
    res = []
    for m in p.board.legal_moves:
        nombre = describir_jugada(p.board, m)
        if actual.lower() in nombre.lower():
            res.append(app_commands.Choice(name=nombre[:100], value=m.uci()))
    return res[:25]


@ajedrez.command(name="ver", description="Muestra de nuevo el tablero de tu partida")
async def cmd_ver(inter: discord.Interaction):
    p = partidas.get((inter.guild_id, inter.user.id))
    if not p:
        return await inter.response.send_message("No tienes ninguna partida.", ephemeral=True)
    await inter.response.defer()
    await enviar_tablero(inter.followup, p, get_cfg(inter.guild_id))


@ajedrez.command(name="rendirse", description="Abandona tu partida")
async def cmd_rendirse(inter: discord.Interaction):
    uid = inter.user.id
    p = partidas.get((inter.guild_id, uid))
    if not p:
        return await inter.response.send_message("No tienes ninguna partida.", ephemeral=True)
    c = p.color_de(uid)
    texto = "🏳️ Te rendiste. Gana el bot." if p.vs_bot else f"🏳️ {p.nombres[c]} se rinde. ¡{quien(p, not c)} gana!"
    await inter.response.defer()
    await cerrar_partida(p, not c, texto)
    await enviar_tablero(inter.followup, p, get_cfg(inter.guild_id), texto)


@ajedrez.command(name="tablas", description="Ofrece tablas")
async def cmd_tablas(inter: discord.Interaction):
    cfg, uid = get_cfg(inter.guild_id), inter.user.id
    p = partidas.get((inter.guild_id, uid))
    if not p:
        return await inter.response.send_message("No tienes ninguna partida.", ephemeral=True)
    if not cfg["permitir_tablas"]:
        return await inter.response.send_message("Las tablas están desactivadas en este servidor.", ephemeral=True)
    if not p.vs_bot:
        rival = p.id_de(not p.color_de(uid))
        return await inter.response.send_message(
            f"🤝 {inter.user.mention} ofrece tablas. <@{rival}>, ¿aceptas?", view=TablasView(p, rival),
            allowed_mentions=discord.AllowedMentions(users=True))
    ev = motor.evaluar_blancas(p.board)
    ventaja_bot = ev if p.color_humano == chess.BLACK else -ev
    if len(p.board.move_stack) < 20 or ventaja_bot > 100:
        return await inter.response.send_message("🤖 El bot rechaza las tablas. ¡A seguir jugando!")
    await inter.response.defer()
    await cerrar_partida(p, None, "🤝 El bot acepta las tablas.")
    await enviar_tablero(inter.followup, p, cfg, "🤝 El bot acepta las tablas.")


@ajedrez.command(name="deshacer", description="Deshace tu última jugada (solo contra el bot)")
async def cmd_deshacer(inter: discord.Interaction):
    cfg = get_cfg(inter.guild_id)
    p = partidas.get((inter.guild_id, inter.user.id))
    if not cfg["permitir_deshacer"]:
        return await inter.response.send_message("Deshacer está desactivado en este servidor.", ephemeral=True)
    if not p:
        return await inter.response.send_message("No tienes ninguna partida.", ephemeral=True)
    if not p.vs_bot:
        return await inter.response.send_message("En partidas entre jugadores no se puede deshacer.", ephemeral=True)
    async with p.lock:
        if len(p.board.move_stack) < 2 or p.board.turn != p.color_humano:
            return await inter.response.send_message("No hay nada que deshacer.", ephemeral=True)
        p.board.pop()
        p.board.pop()
        del p.san[-2:]
        del p.desc[-2:]
        p.ultimo = time.time()
    await inter.response.defer()
    await enviar_tablero(inter.followup, p, cfg, extra="↩️ Jugada deshecha.")


@ajedrez.command(name="consejo", description="El entrenador te avisa de peligros y oportunidades")
async def cmd_consejo(inter: discord.Interaction):
    cfg = get_cfg(inter.guild_id)
    p = partidas.get((inter.guild_id, inter.user.id))
    if not cfg["entrenador"]:
        return await inter.response.send_message("El entrenador está desactivado en este servidor.", ephemeral=True)
    if not p:
        return await inter.response.send_message("Necesitas una partida activa.", ephemeral=True)
    lineas = motor.consejos(p.board, p.color_de(inter.user.id))
    await inter.response.send_message("🎓 **Entrenador**\n" + "\n".join(lineas), ephemeral=True)


@ajedrez.command(name="modos", description="Lista de modos de juego y retos")
async def cmd_modos(inter: discord.Interaction):
    cfg = get_cfg(inter.guild_id)
    lineas = [f"**{v[0]}**{'' if k in cfg['modos_permitidos'] else ' _(desactivado)_'}\n{v[1]}" + ("" if v[3] else " _(solo contra el bot)_")
              for k, v in MODOS.items()]
    await inter.response.send_message("**🎮 Modos de juego**\n\n" + "\n\n".join(lineas), ephemeral=True)


@ajedrez.command(name="stats", description="Tus estadísticas (o las de otro jugador)")
async def cmd_stats(inter: discord.Interaction, usuario: Optional[discord.Member] = None):
    u = usuario or inter.user
    s = STATS.get(str(inter.guild_id), {}).get(str(u.id))
    if not s:
        return await inter.response.send_message(f"{u.display_name} todavía no tiene partidas registradas.", ephemeral=True)
    emb = discord.Embed(title=f"📊 {u.display_name}", color=discord.Color.blurple())
    emb.add_field(name="🤖 Contra el bot", value=f"Ganadas {s['g']} · Perdidas {s['p']} · Tablas {s['t']}\nMayor ELO vencido: {s['elo_max'] or '—'}", inline=False)
    emb.add_field(name="⚔️ Contra jugadores", value=f"Ganadas {s['pvp_g']} · Perdidas {s['pvp_p']} · Tablas {s['pvp_t']}", inline=False)
    await inter.response.send_message(embed=emb)


@ajedrez.command(name="ranking", description="Los mejores jugadores del servidor")
async def cmd_ranking(inter: discord.Interaction):
    g = STATS.get(str(inter.guild_id), {})
    top = sorted(g.items(), key=lambda kv: kv[1].get("g", 0) + kv[1].get("pvp_g", 0) * 2, reverse=True)[:10]
    if not top:
        return await inter.response.send_message("Aún no hay partidas registradas.", ephemeral=True)
    medallas = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    lineas = [f"{medallas[i]} <@{uid}> — {s.get('g', 0)} vs bot · {s.get('pvp_g', 0)} vs jugadores"
              for i, (uid, s) in enumerate(top)]
    await inter.response.send_message("**🏆 Ranking de ajedrez**\n(las victorias vs jugadores valen doble)\n\n" + "\n".join(lineas),
                                      allowed_mentions=discord.AllowedMentions.none())


@ajedrez.command(name="ayuda", description="Cómo se juega")
async def cmd_ayuda(inter: discord.Interaction):
    await inter.response.send_message(
        "**♟️ Ajedrez**\n"
        "`/ajedrez jugar` contra el bot (ELO 100–1000, modos y entrenador)\n"
        "`/ajedrez retar @usuario` multijugador: se menciona al rival en cada jugada\n"
        "`/ajedrez modos` retos como 15 alfiles vs 15 torres, Horda, 960...\n\n"
        "**Mover (3 formas, sin notación rara):**\n"
        "1️⃣ Botón **Mover una pieza** → eliges la pieza y luego la casilla\n"
        "2️⃣ Escribe origen y destino: `e2 e4`\n"
        "3️⃣ Escribe pieza y destino: `caballo f3`, `peón e4`, `enroque corto`\n\n"
        "Otros: `/ajedrez ver` · `deshacer` · `tablas` · `rendirse` · `consejo` · `stats` · `ranking`\n"
        "🎓 `/entrenador lecciones` · `puzzle` · `solitario` · `caballo`",
        ephemeral=True)


# ----------------------------------------------------------------------------
# /entrenador  (lecciones, puzzles y minijuegos)
# ----------------------------------------------------------------------------
async def _pre_entrenador(inter: discord.Interaction):
    cfg = get_cfg(inter.guild_id)
    err = validar(inter, cfg, canal=False)
    if not err and not cfg["entrenador"]:
        err = "El entrenador y los minijuegos están desactivados en este servidor."
    return cfg, err


async def _solo_dueno(inter: discord.Interaction, user_id: int) -> bool:
    if inter.user.id != user_id:
        await inter.response.send_message("Esto lo abrió otra persona. Abre el tuyo con su comando `/entrenador`.", ephemeral=True)
        return False
    return True


# ---- lecciones ----
async def construir_leccion(i: int, cfg: dict) -> dict:
    l = LECCIONES[i]
    b, casillas, flechas = motor.preparar_leccion(i)
    png = await asyncio.to_thread(motor.render_png, b, chess.WHITE, None, cfg, flechas, casillas, None, 420)
    emb = discord.Embed(title=f"🎓 Lección {i + 1}/{len(LECCIONES)} · {l['titulo']}",
                        description=l["texto"], color=discord.Color.blurple())
    emb.set_footer(text="Cuando termines, practica con /entrenador puzzle")
    kw = {"embed": emb}
    if png:
        emb.set_image(url="attachment://leccion.png")
        kw["file"] = archivo(png, "leccion.png")
    else:
        emb.description += "\n```\n" + b.unicode(borders=False, empty_square="·") + "\n```"
    return kw


class LeccionView(discord.ui.View):
    def __init__(self, user_id, i, cfg):
        super().__init__(timeout=900)
        self.user_id, self.i, self.cfg = user_id, i, cfg
        self.sel = discord.ui.Select(placeholder="Ir a una lección", options=[
            discord.SelectOption(label=f"{n + 1}. {l['titulo']}"[:100], value=str(n)) for n, l in enumerate(LECCIONES)][:25])
        self.sel.callback = self.ir
        self.add_item(self.sel)

    async def _mostrar(self, inter: discord.Interaction):
        await inter.response.defer()
        kw = await construir_leccion(self.i, self.cfg)
        await inter.edit_original_response(embed=kw["embed"], attachments=[kw["file"]] if "file" in kw else [], view=self)

    async def ir(self, inter: discord.Interaction):
        if await _solo_dueno(inter, self.user_id):
            self.i = int(self.sel.values[0])
            await self._mostrar(inter)

    @discord.ui.button(label="Anterior", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def anterior(self, inter: discord.Interaction, button: discord.ui.Button):
        if await _solo_dueno(inter, self.user_id):
            self.i = (self.i - 1) % len(LECCIONES)
            await self._mostrar(inter)

    @discord.ui.button(label="Siguiente", emoji="▶️", style=discord.ButtonStyle.primary)
    async def siguiente(self, inter: discord.Interaction, button: discord.ui.Button):
        if await _solo_dueno(inter, self.user_id):
            self.i = (self.i + 1) % len(LECCIONES)
            await self._mostrar(inter)


@entrenador.command(name="lecciones", description="Aprende a jugar paso a paso")
@app_commands.describe(leccion="Número de lección para empezar (opcional)")
async def cmd_lecciones(inter: discord.Interaction, leccion: Optional[app_commands.Range[int, 1, len(LECCIONES)]] = None):
    cfg, err = await _pre_entrenador(inter)
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    await inter.response.defer()
    i = (leccion or 1) - 1
    await inter.followup.send(view=LeccionView(inter.user.id, i, cfg), **await construir_leccion(i, cfg))


# ---- puzzles ----
class PuzzleView(discord.ui.View):
    def __init__(self, user_id, board: chess.Board, soluciones):
        super().__init__(timeout=1800)
        self.user_id, self.board, self.sol = user_id, board, soluciones

    @discord.ui.button(label="Responder", emoji="✍️", style=discord.ButtonStyle.primary)
    async def responder(self, inter: discord.Interaction, button: discord.ui.Button):
        if not await _solo_dueno(inter, self.user_id):
            return
        await inter.response.send_message("**Paso 1:** ¿Qué pieza mueves?",
                                          view=PiezaView(list(self.board.legal_moves), self.board, self.al_responder),
                                          ephemeral=True)

    async def al_responder(self, inter: discord.Interaction, move: chess.Move):
        if move.uci() in self.sol:
            await inter.response.edit_message(content="✅ **¡Correcto!** Muy bien visto.", view=None)
            await inter.channel.send(f"🧩 {inter.user.mention} resolvió el puzzle: **{describir_jugada(self.board, move)}**",
                                     allowed_mentions=discord.AllowedMentions.none())
        else:
            await inter.response.edit_message(content="❌ Esa no es. ¡Piensa otra vez y vuelve a pulsar **Responder**!", view=None)

    @discord.ui.button(label="Pista", emoji="💡", style=discord.ButtonStyle.secondary)
    async def pista(self, inter: discord.Interaction, button: discord.ui.Button):
        if await _solo_dueno(inter, self.user_id):
            m = chess.Move.from_uci(self.sol[0])
            await inter.response.send_message(f"💡 Tienes que mover tu **{NOMBRES[self.board.piece_type_at(m.from_square)]}**.", ephemeral=True)

    @discord.ui.button(label="Ver solución", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def solucion(self, inter: discord.Interaction, button: discord.ui.Button):
        if await _solo_dueno(inter, self.user_id):
            m = chess.Move.from_uci(self.sol[0])
            await inter.response.send_message(f"La solución era: **{describir_jugada(self.board, m)}**", ephemeral=True)


@entrenador.command(name="puzzle", description="Un reto táctico para practicar")
@app_commands.choices(tipo=[app_commands.Choice(name="Mate en 1", value="mate1"),
                            app_commands.Choice(name="Captura una pieza gratis", value="gratis")])
async def cmd_puzzle(inter: discord.Interaction, tipo: Optional[app_commands.Choice[str]] = None):
    cfg, err = await _pre_entrenador(inter)
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    await inter.response.defer()
    pz = await asyncio.to_thread(motor.generar_puzzle, tipo.value if tipo else random.choice(["mate1", "gratis"]))
    b = chess.Board(pz["fen"])
    png = await asyncio.to_thread(motor.render_png, b, b.turn, None, cfg)
    emb = discord.Embed(title=f"🧩 Puzzle · {pz['tema']}",
                        description=f"Juegan las **{'blancas' if b.turn else 'negras'}**. ¡Encuentra la jugada!",
                        color=discord.Color.purple())
    kw = {"embed": emb}
    if png:
        emb.set_image(url="attachment://puzzle.png")
        kw["file"] = archivo(png, "puzzle.png")
    else:
        emb.description += "\n```\n" + b.unicode(borders=False, empty_square="·") + "\n```"
    await inter.followup.send(view=PuzzleView(inter.user.id, b, pz["soluciones"]), **kw)


# ---- solitario de capturas ----
class EstadoSolitario:
    def __init__(self, user_id, canal_id, n, tablero):
        self.user_id, self.canal_id, self.n = user_id, canal_id, n
        self.inicial, self.b, self.movs, self.msg_id = tablero, tablero.copy(), 0, None


async def enviar_solitario(destino, st: EstadoSolitario, cfg: dict):
    caps = motor.capturas(st.b)
    quedan = len(st.b.piece_map())
    if quedan == 1:
        titulo, color = "🎉 ¡Resuelto!", discord.Color.gold()
        desc = f"Dejaste una sola pieza en {st.movs} capturas. ¡Bien jugado!"
    elif not caps:
        titulo, color = "😵 Sin capturas posibles", discord.Color.red()
        desc = f"Quedan {quedan} piezas y ninguna puede capturar. Pulsa **Reiniciar** y piensa otro orden."
    else:
        titulo, color = "🧩 Solitario de capturas", discord.Color.green()
        desc = (f"Todas las piezas son tuyas. **Cada jugada debe ser una captura** (con el movimiento normal de la pieza). "
                f"Termina con **una sola pieza**.\nPiezas: **{quedan}** · Capturas hechas: **{st.movs}**")
    png = await asyncio.to_thread(motor.render_png, st.b, chess.WHITE, None, cfg, (), None, None, 400)
    emb = discord.Embed(title=titulo, description=desc, color=color)
    kw = {"embed": emb, "view": SolitarioView(st, bool(caps) and quedan > 1)}
    if png:
        emb.set_image(url="attachment://solitario.png")
        kw["file"] = archivo(png, "solitario.png")
    else:
        emb.description += "\n```\n" + st.b.unicode(borders=False, empty_square="·") + "\n```"
    msg = await destino.send(**kw)
    if st.msg_id:
        await borrar_msg(st.canal_id, st.msg_id)
    st.msg_id = msg.id


class SolitarioView(discord.ui.View):
    def __init__(self, st: EstadoSolitario, puede_mover: bool):
        super().__init__(timeout=1800)
        self.st = st
        for label, emoji, estilo, cb, dis in [
            ("Mover", "♟️", discord.ButtonStyle.primary, self.mover, not puede_mover),
            ("Reiniciar", "🔄", discord.ButtonStyle.secondary, self.reiniciar, False),
            ("Nuevo", "🎲", discord.ButtonStyle.secondary, self.nuevo, False)]:
            b = discord.ui.Button(label=label, emoji=emoji, style=estilo, disabled=dis)
            b.callback = cb
            self.add_item(b)

    async def mover(self, inter: discord.Interaction):
        if not await _solo_dueno(inter, self.st.user_id):
            return
        caps = motor.capturas(self.st.b)
        if not caps:
            return await inter.response.send_message("No hay capturas posibles.", ephemeral=True)
        await inter.response.send_message("**Paso 1:** ¿Qué pieza captura?",
                                          view=PiezaView(caps, self.st.b, self.al_mover, simple=True), ephemeral=True)

    async def al_mover(self, inter: discord.Interaction, move: chess.Move):
        if move not in motor.capturas(self.st.b):
            return await inter.response.edit_message(content="Esa captura ya no es posible.", view=None)
        await inter.response.defer()
        motor.aplicar_captura(self.st.b, move)
        self.st.movs += 1
        await inter.edit_original_response(content="✅ Captura hecha.", view=None)
        await enviar_solitario(inter.channel, self.st, get_cfg(inter.guild_id))

    async def reiniciar(self, inter: discord.Interaction):
        if await _solo_dueno(inter, self.st.user_id):
            await inter.response.defer()
            self.st.b, self.st.movs = self.st.inicial.copy(), 0
            await enviar_solitario(inter.channel, self.st, get_cfg(inter.guild_id))

    async def nuevo(self, inter: discord.Interaction):
        if await _solo_dueno(inter, self.st.user_id):
            await inter.response.defer()
            b = await asyncio.to_thread(motor.generar_solitario, self.st.n)
            if b is not None:
                self.st.inicial, self.st.b, self.st.movs = b, b.copy(), 0
            await enviar_solitario(inter.channel, self.st, get_cfg(inter.guild_id))


@entrenador.command(name="solitario", description="Solitario: captura piezas hasta que quede solo una")
@app_commands.choices(dificultad=[app_commands.Choice(name="Fácil (4 piezas)", value="4"),
                                  app_commands.Choice(name="Medio (6 piezas)", value="6"),
                                  app_commands.Choice(name="Difícil (8 piezas)", value="8")])
async def cmd_solitario(inter: discord.Interaction, dificultad: Optional[app_commands.Choice[str]] = None):
    cfg, err = await _pre_entrenador(inter)
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    n = int(dificultad.value) if dificultad else 4
    await inter.response.defer()
    b = await asyncio.to_thread(motor.generar_solitario, n)
    if b is None:
        return await inter.followup.send("No pude generar el tablero, inténtalo otra vez.", ephemeral=True)
    await enviar_solitario(inter.followup, EstadoSolitario(inter.user.id, inter.channel_id, n, b), cfg)


# ---- recorrido del caballo ----
class EstadoTour:
    def __init__(self, user_id, canal_id):
        self.user_id, self.canal_id, self.msg_id = user_id, canal_id, None
        self.reiniciar()

    def reiniciar(self):
        self.actual = chess.A1
        self.visitadas = {chess.A1}


async def enviar_tour(destino, st: EstadoTour, cfg: dict):
    b = motor.tour_tablero(st.actual)
    movs = motor.tour_movs(b, st.actual, st.visitadas)
    n = len(st.visitadas)
    if n == 64:
        titulo, color, desc = "🎉 ¡Recorrido completo!", discord.Color.gold(), "¡Visitaste las 64 casillas! Eres un maestro del caballo."
    elif not movs:
        titulo, color = "😵 El caballo se quedó atrapado", discord.Color.red()
        desc = f"Visitaste **{n}/64** casillas. Pulsa **Reiniciar** e inténtalo con otra ruta."
    else:
        titulo, color = "🐴 Recorrido del caballo", discord.Color.green()
        desc = (f"Visita las **64 casillas** sin repetir ninguna, moviéndote solo como caballo.\n"
                f"Casillas visitadas: **{n}/64** · Consejo: ve primero a la casilla desde la que tengas **menos** salidas.")
    relleno = {sq: "#aed581" for sq in st.visitadas}
    relleno[st.actual] = "#ffee58"
    png = await asyncio.to_thread(motor.render_png, b, chess.WHITE, None, cfg, (), [m.to_square for m in movs], relleno, 480)
    emb = discord.Embed(title=titulo, description=desc, color=color)
    view = discord.ui.View(timeout=1800)
    for label, emoji, estilo, cb, dis in [("Mover", "🐴", discord.ButtonStyle.primary, _tour_mover(st), not movs),
                                          ("Reiniciar", "🔄", discord.ButtonStyle.secondary, _tour_reiniciar(st), False)]:
        btn = discord.ui.Button(label=label, emoji=emoji, style=estilo, disabled=dis)
        btn.callback = cb
        view.add_item(btn)
    kw = {"embed": emb, "view": view}
    if png:
        emb.set_image(url="attachment://caballo.png")
        kw["file"] = archivo(png, "caballo.png")
    else:
        emb.description += "\n```\n" + b.unicode(borders=False, empty_square="·") + "\n```"
    msg = await destino.send(**kw)
    if st.msg_id:
        await borrar_msg(st.canal_id, st.msg_id)
    st.msg_id = msg.id


def _tour_mover(st: EstadoTour):
    async def al_mover(inter: discord.Interaction, move: chess.Move):
        await inter.response.defer()
        st.actual = move.to_square
        st.visitadas.add(st.actual)
        await inter.edit_original_response(content="✅ Movimiento hecho.", view=None)
        await enviar_tour(inter.channel, st, get_cfg(inter.guild_id))

    async def abrir(inter: discord.Interaction):
        if not await _solo_dueno(inter, st.user_id):
            return
        b = motor.tour_tablero(st.actual)
        movs = motor.tour_movs(b, st.actual, st.visitadas)
        if not movs:
            return await inter.response.send_message("El caballo no tiene salidas.", ephemeral=True)
        await inter.response.send_message("¿A qué casilla salta el caballo?",
                                          view=DestinoView(movs, b, al_mover, simple=True), ephemeral=True)
    return abrir


def _tour_reiniciar(st: EstadoTour):
    async def reiniciar(inter: discord.Interaction):
        if await _solo_dueno(inter, st.user_id):
            await inter.response.defer()
            st.reiniciar()
            await enviar_tour(inter.channel, st, get_cfg(inter.guild_id))
    return reiniciar


@entrenador.command(name="caballo", description="Minijuego: recorre las 64 casillas con un caballo sin repetir")
async def cmd_caballo(inter: discord.Interaction):
    cfg, err = await _pre_entrenador(inter)
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    await inter.response.defer()
    await enviar_tour(inter.followup, EstadoTour(inter.user.id, inter.channel_id), cfg)


# ----------------------------------------------------------------------------
# /ajedrez-config
# ----------------------------------------------------------------------------
async def ok(inter, texto):
    await inter.response.send_message(f"✅ {texto}", ephemeral=True)


@config_grp.command(name="canal", description="Canal donde se juega (vacío = cualquiera)")
async def cfg_canal(inter: discord.Interaction, canal: Optional[discord.TextChannel] = None):
    set_cfg(inter.guild_id, canal_id=canal.id if canal else None)
    await ok(inter, f"Canal de ajedrez: {canal.mention if canal else 'cualquiera'}")


@config_grp.command(name="resultados", description="Canal donde se publican las partidas terminadas (vacío = ninguno)")
async def cfg_resultados(inter: discord.Interaction, canal: Optional[discord.TextChannel] = None):
    set_cfg(inter.guild_id, canal_resultados=canal.id if canal else None)
    await ok(inter, f"Canal de resultados: {canal.mention if canal else 'ninguno'}")


@config_grp.command(name="elo", description="Permitir o bloquear un ELO")
@app_commands.choices(elo=ELO_CHOICES)
async def cfg_elo(inter: discord.Interaction, elo: app_commands.Choice[int], permitir: bool):
    lista = set(get_cfg(inter.guild_id)["elos_permitidos"])
    (lista.add if permitir else lista.discard)(elo.value)
    if not lista:
        return await inter.response.send_message("Tiene que quedar al menos un ELO permitido.", ephemeral=True)
    set_cfg(inter.guild_id, elos_permitidos=sorted(lista))
    await ok(inter, f"ELO {elo.value}: {'permitido' if permitir else 'bloqueado'}")


@config_grp.command(name="modo", description="Permitir o bloquear un modo de juego")
@app_commands.choices(modo=MODO_CHOICES)
async def cfg_modo(inter: discord.Interaction, modo: app_commands.Choice[str], permitir: bool):
    lista = set(get_cfg(inter.guild_id)["modos_permitidos"])
    (lista.add if permitir else lista.discard)(modo.value)
    if not lista:
        return await inter.response.send_message("Tiene que quedar al menos un modo permitido.", ephemeral=True)
    set_cfg(inter.guild_id, modos_permitidos=[k for k in MODOS if k in lista])
    await ok(inter, f"{modo.name}: {'permitido' if permitir else 'bloqueado'}")


@config_grp.command(name="opcion", description="Activa o desactiva una opción")
@app_commands.choices(opcion=[app_commands.Choice(name=v[:100], value=k) for k, v in OPCIONES_BOOL.items()])
async def cfg_opcion(inter: discord.Interaction, opcion: app_commands.Choice[str], activar: bool):
    set_cfg(inter.guild_id, **{opcion.value: activar})
    await ok(inter, f"{opcion.name}: {'activado' if activar else 'desactivado'}")


@config_grp.command(name="tema", description="Colores del tablero")
@app_commands.choices(tema=[app_commands.Choice(name=t, value=t) for t in motor.TEMAS])
async def cfg_tema(inter: discord.Interaction, tema: app_commands.Choice[str]):
    set_cfg(inter.guild_id, tema=tema.value)
    await ok(inter, f"Tema: {tema.value}")


@config_grp.command(name="tamano", description="Tamaño del tablero en píxeles (300-900)")
async def cfg_tamano(inter: discord.Interaction, pixeles: app_commands.Range[int, 300, 900]):
    set_cfg(inter.guild_id, tamano=pixeles)
    await ok(inter, f"Tamaño: {pixeles}px")


@config_grp.command(name="timeout", description="Minutos de inactividad antes de perder la partida")
async def cfg_timeout(inter: discord.Interaction, minutos: app_commands.Range[int, 1, 1440]):
    set_cfg(inter.guild_id, timeout_min=minutos)
    await ok(inter, f"Timeout: {minutos} min")


@config_grp.command(name="rol", description="Rol necesario para jugar (vacío = todos)")
async def cfg_rol(inter: discord.Interaction, rol: Optional[discord.Role] = None):
    set_cfg(inter.guild_id, rol_id=rol.id if rol else None)
    await ok(inter, f"Rol requerido: {rol.mention if rol else 'ninguno'}")


@config_grp.command(name="maximo", description="Partidas simultáneas en el servidor")
async def cfg_maximo(inter: discord.Interaction, partidas_max: app_commands.Range[int, 1, 50]):
    set_cfg(inter.guild_id, max_partidas=partidas_max)
    await ok(inter, f"Máximo de partidas: {partidas_max}")


@config_grp.command(name="ver", description="Muestra la configuración actual")
async def cfg_ver(inter: discord.Interaction):
    c = get_cfg(inter.guild_id)
    ch = lambda k: f"<#{c[k]}>" if c[k] else "ninguno"
    rol = f"<@&{c['rol_id']}>" if c["rol_id"] else "ninguno"
    estado = "\n".join(f"{'✅' if c[k] else '❌'} {v}" for k, v in OPCIONES_BOOL.items())
    texto = (f"**⚙️ Configuración de ajedrez**\n"
             f"Canal: {ch('canal_id')} · Resultados: {ch('canal_resultados')}\n"
             f"ELOs: {', '.join(map(str, c['elos_permitidos']))}\n"
             f"Modos: {len(c['modos_permitidos'])}/{len(MODOS)} activos (ver `/ajedrez modos`)\n"
             f"Tema: {c['tema']} · Tamaño: {c['tamano']}px · Timeout: {c['timeout_min']} min · Máx. partidas: {c['max_partidas']}\n"
             f"Rol requerido: {rol}\n\n{estado}")
    await inter.response.send_message(texto, ephemeral=True)


@config_grp.command(name="reset", description="Restaura la configuración por defecto")
async def cfg_reset(inter: discord.Interaction):
    CONFIGS.pop(str(inter.guild_id), None)
    _guardar(RUTA_CONFIG, CONFIGS)
    await ok(inter, "Configuración restaurada.")


# ----------------------------------------------------------------------------
# EVENTOS
# ----------------------------------------------------------------------------
@bot.event
async def on_message(msg: discord.Message):
    """Permite jugar escribiendo la jugada en el canal de la partida."""
    if msg.author.bot or not msg.guild:
        return
    cfg = get_cfg(msg.guild.id)
    p = partidas.get((msg.guild.id, msg.author.id))
    if not cfg["mover_por_mensaje"] or not p or msg.channel.id != p.canal_id:
        return
    if p.board.turn != p.color_de(msg.author.id):
        return
    m, error = interpretar(p.board, msg.content)
    if m is None:
        if error:
            await msg.reply(error, delete_after=12, mention_author=False)
        return
    async with msg.channel.typing():
        estado, p, fin = await intentar_jugada(msg.guild.id, msg.author.id, m.uci())
    if estado not in ("sigue", "fin"):
        return
    if cfg["borrar_mensajes"]:
        try:
            await msg.delete()
        except discord.HTTPException:
            pass
    await enviar_tablero(msg.channel, p, cfg, fin)


@tasks.loop(minutes=1)
async def revisar_timeouts():
    try:
        await _revisar_timeouts()
    except Exception:
        traceback.print_exc()


async def _revisar_timeouts():
    ahora, vistos = time.time(), set()
    for p in list(partidas.values()):
        if id(p) in vistos:
            continue
        vistos.add(id(p))
        if ahora - p.ultimo > get_cfg(p.guild_id)["timeout_min"] * 60:
            pierde = p.color_humano if p.vs_bot else p.board.turn
            texto = f"⏰ {quien(p, pierde)} se quedó sin responder y pierde por inactividad."
            await cerrar_partida(p, not pierde, texto)
            try:
                ch = bot.get_channel(p.canal_id) or await bot.fetch_channel(p.canal_id)
                await ch.send(texto, allowed_mentions=discord.AllowedMentions(users=True))
            except Exception:
                pass


_fallos_conexion = 0


@tasks.loop(minutes=1)
async def vigilante():
    """Si el bot lleva 5 minutos sin conexión real con Discord, se reinicia (la app lo relanza con «Reinicio al fallar»)."""
    global _fallos_conexion
    bien = bot.is_ready() and not (math.isnan(bot.latency) or math.isinf(bot.latency))
    _fallos_conexion = 0 if bien else _fallos_conexion + 1
    if _fallos_conexion >= 5:
        print("⚠️ 5 minutos sin conexión con Discord: reiniciando el proceso…", flush=True)
        os._exit(1)


async def iniciar_keepalive():
    """Pequeña web de 'estoy vivo' (útil si el hosting o un monitor tipo UptimeRobot la necesita)."""
    puerto = os.environ.get("PORT")
    if not puerto:
        return
    try:
        async def salud(_):
            return web.Response(text="Foxy Bot ok")
        app = web.Application()
        app.router.add_get("/", salud)
        app.router.add_get("/health", salud)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(puerto)).start()
        print(f"🌐 Servidor de salud en el puerto {puerto}", flush=True)
    except Exception:
        traceback.print_exc()


@bot.event
async def on_ready():
    print(f"🦊 Foxy Bot conectado como {bot.user} · imagen del tablero: {'sí' if motor.cairosvg else 'no (modo texto)'}", flush=True)


if __name__ == "__main__":
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        print("❌ Falta la variable de entorno DISCORD_TOKEN", flush=True)
        sys.exit(2)
    try:
        bot.run(token)
    except discord.LoginFailure:
        print("❌ El token es inválido. Regénéralo en el Developer Portal y actualiza DISCORD_TOKEN.", flush=True)
        sys.exit(2)
    except discord.PrivilegedIntentsRequired:
        print("❌ Activa 'Message Content Intent' en el Developer Portal (pestaña Bot).", flush=True)
        sys.exit(2)
