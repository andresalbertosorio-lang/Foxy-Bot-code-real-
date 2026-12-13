"""
domino.py v3: dominó de muerte con reglas reales.
- 2 jugadores (1 contra 1) o 4 (2 contra 2), con bots de 3 dificultades.
- Robar, Jugar pieza y Paso según las reglas: solo se roba si no hay ficha que encaje y queda pozo.
- Estilos de fichas, tiempo de partida y dibujo de la mesa con fichas reales.
"""
import asyncio
import io
import json
import os
import random
import time
import traceback
from typing import Optional

import discord
from discord import app_commands
from discord.ext import tasks
from PIL import Image, ImageDraw

DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
RUTA_CFG = os.path.join(DATA_DIR, "config_domino.json")
RUTA_STATS = os.path.join(DATA_DIR, "stats_domino.json")

CFG_DEFECTO = {"canal_id": None, "rol_id": None, "max_partidas": 3, "ping_turno": True,
               "permitir_bots": True, "estadisticas": True, "timeout_min": 15, "estilo": "clasico"}
OPCIONES_BOOL = {
    "ping_turno": "Mencionar al jugador cuando le toca",
    "permitir_bots": "Rellenar asientos libres con bots",
    "estadisticas": "Guardar victorias y ranking",
}
DURACIONES = {0: "Sin límite", 10: "Rápida (10 min)", 20: "Normal (20 min)", 40: "Larga (40 min)"}
DIFICULTADES = {"facil": "Fácil", "medio": "Medio", "dificil": "Difícil"}
FICHAS = [(a, b) for a in range(7) for b in range(a, 7)]

# ----------------------------------------------------------------------------
# ESTILOS DE FICHAS
# ----------------------------------------------------------------------------
ESTILOS = {
    "clasico": {"nombre": "Clásico marfil", "cara": "#f8f4e3", "pip": "#1b1b1b", "borde": "#4a3a22",
                "linea": "#5a4a30", "sombra": "#0d3b1c", "mesa": "#1e6b34"},
    "negro": {"nombre": "Negro", "cara": "#1f1f1f", "pip": "#f2f2f2", "borde": "#000000",
              "linea": "#777777", "sombra": "#0a2614", "mesa": "#0d4a24"},
    "azul": {"nombre": "Azul", "cara": "#1d4f9c", "pip": "#ffffff", "borde": "#0a2a57",
             "linea": "#8fb8ff", "sombra": "#0d3b1c", "mesa": "#1e6b34"},
    "madera": {"nombre": "Madera", "cara": "#c48a4f", "pip": "#2b1505", "borde": "#5a3212",
               "linea": "#6b3d18", "sombra": "#0d3b1c", "mesa": "#24553a"},
}

# ----------------------------------------------------------------------------
# DIBUJO
# ----------------------------------------------------------------------------
S = 56           # lado de una mitad de ficha en píxeles
ANCHO = 1000     # ancho máximo de la mesa
PIPS = {0: [], 1: [(1, 1)], 2: [(0, 0), (2, 2)], 3: [(0, 0), (1, 1), (2, 2)],
        4: [(0, 0), (0, 2), (2, 0), (2, 2)], 5: [(0, 0), (0, 2), (1, 1), (2, 0), (2, 2)],
        6: [(0, 0), (0, 1), (0, 2), (2, 0), (2, 1), (2, 2)]}


def _media(d, x, y, lado, valor, est):
    c = lado / 3
    r = c * 0.3
    for gx, gy in PIPS[valor]:
        cx, cy = x + c * gx + c / 2, y + c * gy + c / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=est["pip"])


def _ficha(d, x, y, a, b, vertical, est):
    w, h = (S, 2 * S) if vertical else (2 * S, S)
    d.rounded_rectangle((x + 4, y + 5, x + w + 4, y + h + 5), radius=10, fill=est["sombra"])
    d.rounded_rectangle((x, y, x + w, y + h), radius=10, fill=est["cara"], outline=est["borde"], width=3)
    if vertical:
        d.line((x + 6, y + S, x + S - 6, y + S), fill=est["linea"], width=3)
        _media(d, x + 6, y + 6, S - 12, a, est)
        _media(d, x + 6, y + S + 6, S - 12, b, est)
    else:
        d.line((x + S, y + 6, x + S, y + S - 6), fill=est["linea"], width=3)
        _media(d, x + 6, y + 6, S - 12, a, est)
        _media(d, x + S + 6, y + 6, S - 12, b, est)


def _layout(fichas, ancho):
    """Fichas en filas de izquierda a derecha. Los dobles van en vertical, como en el juego real."""
    pos, x, y = [], 0, 0
    for a, b in fichas:
        doble = a == b
        w = S if doble else 2 * S
        if x + w > ancho:
            y += 2 * S + 14
            x = 0
        pos.append((x, y, a, b, doble))
        x += w + 8
    return pos, y + 2 * S


def render_fichas(fichas, estilo: str) -> Optional[bytes]:
    if not fichas:
        return None
    est = ESTILOS.get(estilo, ESTILOS["clasico"])
    pos, alto = _layout(fichas, ANCHO)
    img = Image.new("RGB", (ANCHO + 24, alto + 24), est["mesa"])
    d = ImageDraw.Draw(img)
    for x, y, a, b, doble in pos:
        # los dobles van en vertical y centrados en su fila; las demás, a media altura
        ty = y if doble else y + S // 2
        _ficha(d, 12 + x, 12 + ty, a, b, doble, est)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ----------------------------------------------------------------------------
# CONFIG Y ESTADÍSTICAS
# ----------------------------------------------------------------------------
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
partidas: dict = {}  # (guild_id, user_id) -> Partida
_bot = None


def get_cfg(gid) -> dict:
    return {**CFG_DEFECTO, **CONFIGS.get(str(gid), {})}


def set_cfg(gid, **cambios):
    cfg = get_cfg(gid)
    cfg.update(cambios)
    CONFIGS[str(gid)] = cfg
    _guardar(RUTA_CFG, CONFIGS)


def fmt(f) -> str:
    return f"[{f[0]}|{f[1]}]"


def _orientar(f, v):
    a, b = f
    return (b, a) if a == v else (a, b)


def _norm(f):
    return (min(f), max(f))


# ----------------------------------------------------------------------------
# REGLAS
# ----------------------------------------------------------------------------
class Partida:
    def __init__(self, gid, canal_id, n, uid, nombre, dificultad="medio", estilo="clasico", duracion=0):
        self.gid, self.canal_id, self.n = gid, canal_id, n
        self.dificultad, self.estilo, self.duracion = dificultad, estilo, duracion
        self.asientos = [None] * n
        self.asientos[0] = {"uid": uid, "bot": False, "nombre": nombre}
        self.started = False
        self.manos = [[] for _ in range(n)]
        self.pozo, self.mesa = [], []
        self.extremos, self.abrir = None, None
        self.turno, self.pases, self.ganador, self.fin = 0, 0, None, None
        self.fin_at = None
        self.historial, self.msg_id = [], None
        self.ultimo = time.time()
        self.lock = asyncio.Lock()

    def equipo(self, i) -> int:
        return i % 2 if self.n == 4 else i

    def nombre(self, i) -> str:
        a = self.asientos[i]
        return a["nombre"] if a else "—"

    def nombre_equipo(self, g) -> str:
        return " y ".join(self.nombre(i) for i in range(self.n) if self.equipo(i) == g)

    def es_bot(self, i) -> bool:
        return bool(self.asientos[i]["bot"])

    def seat_de(self, uid) -> Optional[int]:
        for i, a in enumerate(self.asientos):
            if a and not a["bot"] and a["uid"] == uid:
                return i
        return None

    def uids(self) -> list:
        return [a["uid"] for a in self.asientos if a and not a["bot"]]

    def _log(self, texto):
        self.historial.append(texto)
        self.historial = self.historial[-6:]

    def repartir(self):
        while True:
            fichas = FICHAS[:]
            random.shuffle(fichas)
            self.manos = [sorted(fichas[i * 7:(i + 1) * 7]) for i in range(self.n)]
            self.pozo = fichas[self.n * 7:]
            mejor = None
            for i, mano in enumerate(self.manos):
                for f in mano:
                    if f[0] == f[1] and (mejor is None or f[0] > mejor[0][0]):
                        mejor = (f, i)
            if mejor:
                self.abrir, self.turno = mejor[0], mejor[1]
                break
        self.mesa, self.extremos, self.pases = [], None, 0
        self.historial = [f"🎲 {self.nombre(self.turno)} tiene el doble más alto y empieza con {fmt(self.abrir)}."]
        self.fin_at = time.time() + self.duracion * 60 if self.duracion else None

    def jugadas(self, i) -> list:
        res = []
        for f in self.manos[i]:
            if self.extremos is None:
                if f == self.abrir:
                    res.append((f, "d"))
                continue
            izq, der = self.extremos
            if f[0] == izq or f[1] == izq:
                res.append((f, "i"))
            if f[0] == der or f[1] == der:
                res.append((f, "d"))
        return res

    def _colocar(self, i, f, lado):
        self.manos[i].remove(f)
        if self.extremos is None:
            self.mesa = [f]
            self.extremos = [f[0], f[1]]
            return
        if lado == "i":
            ext, inter = _orientar(f, self.extremos[0])
            self.mesa.insert(0, (ext, inter))
            self.extremos[0] = ext
        else:
            ext, inter = _orientar(f, self.extremos[1])
            self.mesa.append((inter, ext))
            self.extremos[1] = ext

    def aplicar(self, i, f, lado):
        """Juega una ficha. Devuelve False si la jugada no es legal."""
        if (f, lado) not in self.jugadas(i):
            return False
        self._colocar(i, f, lado)
        self.ultimo = time.time()
        self._log(f"▶️ {self.nombre(i)} juega {fmt(f)}")
        if not self.manos[i]:
            self.ganador = self.equipo(i)
            self.fin = f"🏆 {self.nombre(i)} se queda sin fichas. ¡Gana {self.nombre_equipo(self.ganador)}!"
            return True
        self.pases = 0
        self.turno = (i + 1) % self.n
        for aviso in self.avanzar():
            self._log(aviso)
        return True

    def robar(self, i) -> bool:
        """Solo se puede robar si no hay ficha que encaje y queda pozo."""
        if self.jugadas(i) or not self.pozo:
            return False
        self.manos[i].append(self.pozo.pop())
        self.ultimo = time.time()
        self._log(f"🃏 {self.nombre(i)} roba una ficha.")
        return True

    def paso(self, i) -> bool:
        """Solo se puede pasar si no hay ficha que encaje y el pozo está vacío."""
        if self.jugadas(i) or self.pozo:
            return False
        self.ultimo = time.time()
        self._pasar(i)
        if self.ganador is None:
            for aviso in self.avanzar():
                self._log(aviso)
        return True

    def _pasar(self, i):
        self.pases += 1
        self._log(f"⏭️ {self.nombre(i)} pasa.")
        if self.pases >= self.n:
            self._bloqueo()
        else:
            self.turno = (i + 1) % self.n

    def avanzar(self) -> list:
        """Mueve a los bots (roban o pasan) hasta que le toque a una persona."""
        avisos = []
        while self.ganador is None:
            i = self.turno
            if self.jugadas(i):
                break
            if not self.es_bot(i):
                break
            if self.pozo:
                self.manos[i].append(self.pozo.pop())
                avisos.append(f"🃏 {self.nombre(i)} roba una ficha.")
                continue
            self._pasar(i)
            avisos.append(f"⏭️ {self.nombre(i)} pasa.")
        return avisos

    def _bloqueo(self):
        pts = [0, 0]
        for i, mano in enumerate(self.manos):
            pts[self.equipo(i)] += sum(a + b for a, b in mano)
        if pts[0] == pts[1]:
            self.ganador = "empate"
            self.fin = f"🤝 Tablas: nadie puede jugar y ambos lados suman {pts[0]} puntos."
        else:
            g = 0 if pts[0] < pts[1] else 1
            self.ganador = g
            self.fin = f"🔒 Bloqueo. Gana {self.nombre_equipo(g)} con {pts[g]} puntos (el rival tiene {pts[1 - g]})."

    def vencer_por_tiempo(self):
        fichas, pts = [0, 0], [0, 0]
        for i, mano in enumerate(self.manos):
            t = self.equipo(i)
            fichas[t] += len(mano)
            pts[t] += sum(a + b for a, b in mano)
        if fichas[0] != fichas[1]:
            g, criterio = (0 if fichas[0] < fichas[1] else 1), "menos fichas"
        elif pts[0] != pts[1]:
            g, criterio = (0 if pts[0] < pts[1] else 1), "menos puntos"
        else:
            self.ganador = "empate"
            self.fin = "⏱️ Se acabó el tiempo y hay empate."
            return
        self.ganador = g
        self.fin = f"⏱️ Se acabó el tiempo. Gana {self.nombre_equipo(g)} por tener {criterio}."

    def abandonar(self, seat):
        g = 1 - self.equipo(seat)
        self.ganador = g
        self.fin = f"🏳️ {self.nombre(seat)} abandona. ¡Gana {self.nombre_equipo(g)}!"


# ----------------------------------------------------------------------------
# BOTS (3 niveles)
# ----------------------------------------------------------------------------
def elegir_bot(p: Partida, i):
    """Elige jugada. Usa lo que el bot ve: sus fichas y las que ya salieron."""
    jug = p.jugadas(i)
    vistas = {_norm(f) for f in p.mesa} | {_norm(f) for f in p.manos[i]}
    no_vistas = [f for f in FICHAS if f not in vistas]

    def fichas_rival_con(v):
        return sum(1 for f in no_vistas if v in f)

    def puntuar(m):
        f, lado = m
        if p.extremos is None:
            nuevos = [f[0], f[1]]
        else:
            izq, der = p.extremos
            nuevos = [f[1] if f[0] == izq else f[0], der] if lado == "i" else [izq, f[1] if f[0] == der else f[0]]
        resto = [x for x in p.manos[i] if x != f]
        if not resto:
            return 10_000  # cerrar la partida siempre es lo mejor
        s = sum(f) + (4 if f[0] == f[1] else 0)
        flex = sum(1 for x in resto if nuevos[0] in x or nuevos[1] in x)
        # bloquear: si el rival tiene pocas fichas con ese valor, es más difícil que pueda seguir
        bloqueo = -(fichas_rival_con(nuevos[0]) + fichas_rival_con(nuevos[1]))
        if p.dificultad == "facil":
            return s + 1.5 * flex + random.uniform(0, 6)
        if p.dificultad == "medio":
            return s + 2.5 * flex + 1.0 * bloqueo + random.uniform(0, 1.5)
        return s + 3.5 * flex + 2.0 * bloqueo + random.uniform(0, 0.5)

    return max(jug, key=puntuar)


def _activas(gid) -> int:
    return len({id(p) for (g, _), p in partidas.items() if g == gid})


def _registrar(p: Partida):
    g = STATS.setdefault(str(p.gid), {})
    for i, a in enumerate(p.asientos):
        if not a or a["bot"]:
            continue
        s = g.setdefault(str(a["uid"]), {"j": 0, "g": 0})
        s["j"] += 1
        if isinstance(p.ganador, int) and p.equipo(i) == p.ganador:
            s["g"] += 1
    _guardar(RUTA_STATS, STATS)


def _cerrar(p: Partida):
    for u in p.uids():
        partidas.pop((p.gid, u), None)
    if get_cfg(p.gid)["estadisticas"]:
        _registrar(p)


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


def _hora_fin(p: Partida) -> str:
    if not p.fin_at:
        return "sin límite"
    return time.strftime("%H:%M", time.localtime(p.fin_at))


def emb_lobby(p: Partida):
    cfg = get_cfg(p.gid)
    filas = []
    for i, a in enumerate(p.asientos):
        eq = f" · Equipo {'AB'[p.equipo(i)]}" if p.n == 4 else ""
        if a is None:
            filas.append(f"**{i + 1}.** _(libre)_{eq}")
        elif a["bot"]:
            filas.append(f"**{i + 1}.** {a['nombre']}{eq}")
        else:
            filas.append(f"**{i + 1}.** <@{a['uid']}>{eq}")
    emb = discord.Embed(
        title=f"🎲 Dominó · mesa de {p.n}",
        description="Pulsa **Unirse**. Quien creó la mesa pulsa **Empezar** cuando estén listos.",
        color=discord.Color.blurple())
    emb.add_field(name="Jugadores", value="\n".join(filas), inline=False)
    emb.add_field(name="Ajustes", value=(
        f"Bots: {DIFICULTADES[p.dificultad]} · Fichas: {ESTILOS[p.estilo]['nombre']}\n"
        f"Duración: {DURACIONES[p.duracion]}" + ("" if cfg["permitir_bots"] else " · sin bots")), inline=False)
    emb.set_footer(text="Reglas de muerte: quien se queda sin fichas gana")
    return emb


def emb_mesa(p: Partida):
    desc = f"**Turno:** {p.nombre(p.turno)}\n**Pozo:** {len(p.pozo)} fichas"
    if p.extremos:
        desc += f"\n**Extremos:** izquierda {p.extremos[0]} · derecha {p.extremos[1]}"
    if p.fin_at:
        desc += f"\n**Termina a las:** {_hora_fin(p)}"
    emb = discord.Embed(title=f"🎲 Dominó · {p.n} jugadores", description=desc, color=discord.Color.green())
    emb.add_field(name="Fichas por jugador", value="\n".join(f"{p.nombre(i)}: {len(p.manos[i])}" for i in range(p.n)), inline=False)
    if p.historial:
        emb.add_field(name="Últimos movimientos", value="\n".join(p.historial[-4:]), inline=False)
    emb.set_footer(text="Jugar pieza · Robar · Paso (solo cuando toca) · Mi mano es privada")
    return emb


def emb_final(p: Partida):
    emb = discord.Embed(title="🏁 Partida terminada", description=p.fin, color=discord.Color.gold())
    if p.historial:
        emb.add_field(name="Últimos movimientos", value="\n".join(p.historial[-4:]), inline=False)
    return emb


async def publicar(p: Partida):
    """Juega los turnos de los bots y publica el estado. Llamar con p.lock adquirido."""
    while p.ganador is None and p.es_bot(p.turno):
        await asyncio.sleep(1.2)
        f, lado = elegir_bot(p, p.turno)
        p.aplicar(p.turno, f, lado)

    canal = await _canal(p.canal_id)
    cfg = get_cfg(p.gid)
    kw = {"allowed_mentions": discord.AllowedMentions(users=True)}
    png = render_fichas(p.mesa, p.estilo)
    if p.ganador is not None:
        _cerrar(p)
        emb = emb_final(p)
        if cfg["ping_turno"] and p.uids():
            kw["content"] = " ".join(f"<@{u}>" for u in p.uids())
    else:
        emb = emb_mesa(p)
        kw["view"] = TableView(p)
        if cfg["ping_turno"] and not p.es_bot(p.turno):
            kw["content"] = f"<@{p.asientos[p.turno]['uid']}> ¡te toca jugar!"
    if png:
        emb.set_image(url="attachment://mesa.png")
        kw["file"] = discord.File(io.BytesIO(png), filename="mesa.png")
    kw["embed"] = emb
    if canal is None:
        return
    msg = await canal.send(**kw)
    if p.msg_id:
        await _borrar(p.canal_id, p.msg_id)
    p.msg_id = msg.id


async def ejecutar(inter, p: Partida, seat, f, lado):
    async with p.lock:
        if p.ganador is not None or p.turno != seat or not p.aplicar(seat, f, lado):
            return await inter.response.edit_message(content="Esa jugada ya no es válida.", view=None)
        await inter.response.edit_message(content=f"✅ Jugaste {fmt(f)}.", view=None)
        await publicar(p)


class LadoView(discord.ui.View):
    def __init__(self, p, seat, f, lados):
        super().__init__(timeout=300)
        self.p, self.seat, self.f = p, seat, f
        for lado, label in (("i", "⬅️ Izquierda"), ("d", "Derecha ➡️")):
            if lado in lados:
                b = discord.ui.Button(label=label, style=discord.ButtonStyle.primary)
                b.callback = self._cb(lado)
                self.add_item(b)

    def _cb(self, lado):
        async def cb(inter):
            await ejecutar(inter, self.p, self.seat, self.f, lado)
        return cb


class FichaView(discord.ui.View):
    def __init__(self, p, seat, jug):
        super().__init__(timeout=300)
        self.p, self.seat, self.jug = p, seat, jug
        fichas = sorted({f for f, _ in jug})
        sel = discord.ui.Select(placeholder="Elige la ficha",
                                options=[discord.SelectOption(label=fmt(f), value=f"{f[0]}-{f[1]}") for f in fichas])
        sel.callback = self._elegida
        self.add_item(sel)

    async def _elegida(self, inter):
        a, b = map(int, inter.data["values"][0].split("-"))
        f = (a, b)
        lados = [lado for ff, lado in self.jug if ff == f]
        if len(set(lados)) == 1:
            return await ejecutar(inter, self.p, self.seat, f, lados[0])
        await inter.response.edit_message(content=f"¿Por qué lado pones {fmt(f)}?",
                                          view=LadoView(self.p, self.seat, f, lados))


class TableView(discord.ui.View):
    """Botones según las reglas: Jugar si hay ficha, Robar si no la hay y queda pozo, Paso si no hay pozo."""

    def __init__(self, p: Partida):
        super().__init__(timeout=21600)
        self.p = p
        puede = bool(p.jugadas(p.turno))
        b_jugar = discord.ui.Button(label="Jugar pieza", emoji="🎯", style=discord.ButtonStyle.primary, disabled=not puede)
        b_robar = discord.ui.Button(label="Robar", emoji="🃏", style=discord.ButtonStyle.secondary,
                                    disabled=puede or not p.pozo)
        b_paso = discord.ui.Button(label="Paso", emoji="⏭️", style=discord.ButtonStyle.secondary,
                                   disabled=puede or bool(p.pozo))
        b_mano = discord.ui.Button(label="Mi mano", emoji="👀", style=discord.ButtonStyle.secondary)
        b_jugar.callback = self.jugar
        b_robar.callback = self.robar
        b_paso.callback = self.paso
        b_mano.callback = self.mano
        for b in (b_jugar, b_robar, b_paso, b_mano):
            self.add_item(b)

    async def _turno_de(self, inter):
        p = self.p
        seat = p.seat_de(inter.user.id)
        if seat is None:
            await inter.response.send_message("No estás en esta partida.", ephemeral=True)
            return None
        if p.ganador is not None:
            await inter.response.send_message("La partida ya terminó.", ephemeral=True)
            return None
        if seat != p.turno:
            await inter.response.send_message(f"Todavía no es tu turno. Juega {p.nombre(p.turno)}.", ephemeral=True)
            return None
        return seat

    async def jugar(self, inter: discord.Interaction):
        seat = await self._turno_de(inter)
        if seat is None:
            return
        jug = self.p.jugadas(seat)
        if not jug:
            return await inter.response.send_message("No tienes ninguna ficha que encaje. Roba o pasa.", ephemeral=True)
        await inter.response.send_message("**Elige la ficha:**", view=FichaView(self.p, seat, jug), ephemeral=True)

    async def _accion(self, inter, fn, texto):
        seat = await self._turno_de(inter)
        if seat is None:
            return
        async with self.p.lock:
            if not fn(self.p, seat):
                return await inter.response.send_message("Esa acción no se puede hacer ahora.", ephemeral=True)
            await inter.response.send_message(texto, ephemeral=True)
            await publicar(self.p)

    async def robar(self, inter: discord.Interaction):
        await self._accion(inter, lambda p, s: p.robar(s), "🃏 Robaste una ficha.")

    async def paso(self, inter: discord.Interaction):
        await self._accion(inter, lambda p, s: p.paso(s), "⏭️ Pasaste el turno.")

    async def mano(self, inter: discord.Interaction):
        seat = self.p.seat_de(inter.user.id)
        if seat is None:
            return await inter.response.send_message("No estás en esta partida.", ephemeral=True)
        png = render_fichas(self.p.manos[seat], self.p.estilo) or render_fichas([(0, 0)], self.p.estilo)
        txt = " ".join(fmt(f) for f in self.p.manos[seat]) or "(sin fichas)"
        archivo = discord.File(io.BytesIO(png), filename="mano.png")
        await inter.response.send_message(f"Tus fichas: {txt}", file=archivo, ephemeral=True)


class LobbyView(discord.ui.View):
    def __init__(self, p: Partida):
        super().__init__(timeout=1800)
        self.p = p

    @discord.ui.button(label="Unirse", emoji="➕", style=discord.ButtonStyle.success)
    async def unirse(self, inter: discord.Interaction, button: discord.ui.Button):
        p = self.p
        if p.started:
            return await inter.response.send_message("La partida ya empezó.", ephemeral=True)
        if p.seat_de(inter.user.id) is not None:
            return await inter.response.send_message("Ya estás en esta mesa.", ephemeral=True)
        if (p.gid, inter.user.id) in partidas:
            return await inter.response.send_message("Ya estás en otra partida de dominó.", ephemeral=True)
        libre = next((i for i, a in enumerate(p.asientos) if a is None), None)
        if libre is None:
            return await inter.response.send_message("La mesa está llena.", ephemeral=True)
        p.asientos[libre] = {"uid": inter.user.id, "bot": False, "nombre": inter.user.display_name}
        partidas[(p.gid, inter.user.id)] = p
        await inter.response.edit_message(embed=emb_lobby(p), view=self)

    @discord.ui.button(label="Salir", emoji="🚪", style=discord.ButtonStyle.danger)
    async def salir(self, inter: discord.Interaction, button: discord.ui.Button):
        p = self.p
        seat = p.seat_de(inter.user.id)
        if seat is None:
            return await inter.response.send_message("No estás en esta mesa.", ephemeral=True)
        if seat == 0:
            for u in p.uids():
                partidas.pop((p.gid, u), None)
            self.stop()
            return await inter.response.edit_message(content="❌ Mesa cancelada por quien la creó.", embed=None, view=None)
        p.asientos[seat] = None
        partidas.pop((p.gid, inter.user.id), None)
        await inter.response.edit_message(embed=emb_lobby(p), view=self)

    @discord.ui.button(label="Empezar", emoji="▶️", style=discord.ButtonStyle.primary)
    async def empezar(self, inter: discord.Interaction, button: discord.ui.Button):
        p = self.p
        if inter.user.id != p.asientos[0]["uid"]:
            return await inter.response.send_message("Solo quien creó la mesa puede empezar.", ephemeral=True)
        if p.started:
            return await inter.response.send_message("La partida ya empezó.", ephemeral=True)
        vacios = [i for i, a in enumerate(p.asientos) if a is None]
        if vacios and not get_cfg(p.gid)["permitir_bots"]:
            return await inter.response.send_message(f"Faltan {len(vacios)} jugador(es).", ephemeral=True)
        async with p.lock:
            for i in vacios:
                p.asientos[i] = {"uid": None, "bot": True, "nombre": f"🤖 Bot {i + 1}"}
            p.started = True
            p.repartir()
            self.stop()
            p.msg_id = inter.message.id
            await inter.response.edit_message(content="⚔️ ¡Empieza la partida!", embed=None, view=None)
            await publicar(p)


def _validar(inter, cfg) -> Optional[str]:
    if cfg["rol_id"] and inter.user.get_role(cfg["rol_id"]) is None:
        return f"Necesitas el rol <@&{cfg['rol_id']}> para jugar."
    return None


# ----------------------------------------------------------------------------
# COMANDOS
# ----------------------------------------------------------------------------
grupo = app_commands.Group(name="domino", description="Juega dominó", guild_only=True)
cfg_grupo = app_commands.Group(name="domino-config", description="Configura el dominó (requiere Gestionar servidor)",
                               default_permissions=discord.Permissions(manage_guild=True), guild_only=True)


@grupo.command(name="crear", description="Crea una mesa de dominó y espera jugadores")
@app_commands.describe(jugadores="2 (1 contra 1) o 4 (2 contra 2)",
                       dificultad="Nivel de los bots que rellenan asientos",
                       estilo="Diseño de las fichas",
                       duracion="Cuánto dura la partida",
                       canal="Canal donde se juega (vacío = este canal)")
@app_commands.choices(
    jugadores=[app_commands.Choice(name="2 jugadores (1 contra 1)", value=2),
               app_commands.Choice(name="4 jugadores (2 contra 2)", value=4)],
    dificultad=[app_commands.Choice(name=v, value=k) for k, v in DIFICULTADES.items()],
    estilo=[app_commands.Choice(name=v["nombre"], value=k) for k, v in ESTILOS.items()],
    duracion=[app_commands.Choice(name=v, value=k) for k, v in DURACIONES.items()])
async def cmd_crear(inter: discord.Interaction,
                    jugadores: Optional[app_commands.Choice[int]] = None,
                    dificultad: Optional[app_commands.Choice[str]] = None,
                    estilo: Optional[app_commands.Choice[str]] = None,
                    duracion: Optional[app_commands.Choice[int]] = None,
                    canal: Optional[discord.TextChannel] = None):
    cfg, gid, uid = get_cfg(inter.guild_id), inter.guild_id, inter.user.id
    destino = canal.id if canal else inter.channel_id
    err = _validar(inter, cfg)
    if not err and cfg["canal_id"] and destino != cfg["canal_id"]:
        err = f"🎲 En este servidor el dominó se juega en <#{cfg['canal_id']}>."
    if not err and (gid, uid) in partidas:
        err = "Ya estás en una partida de dominó. Usa `/domino abandonar`."
    if not err and _activas(gid) >= cfg["max_partidas"]:
        err = "Hay demasiadas mesas activas en el servidor."
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    p = Partida(gid, destino, jugadores.value if jugadores else 2, uid, inter.user.display_name,
                dificultad.value if dificultad else "medio",
                estilo.value if estilo else cfg["estilo"],
                duracion.value if duracion else 0)
    partidas[(gid, uid)] = p
    if destino == inter.channel_id:
        await inter.response.send_message(embed=emb_lobby(p), view=LobbyView(p))
        p.msg_id = (await inter.original_response()).id
    else:
        ch = await _canal(destino)
        if ch is None:
            partidas.pop((gid, uid), None)
            return await inter.response.send_message("No puedo escribir en ese canal.", ephemeral=True)
        msg = await ch.send(embed=emb_lobby(p), view=LobbyView(p))
        p.msg_id = msg.id
        await inter.response.send_message(f"🎲 Mesa creada en <#{destino}>.", ephemeral=True)


@grupo.command(name="abandonar", description="Abandona tu partida de dominó (gana el equipo rival)")
async def cmd_abandonar(inter: discord.Interaction):
    p = partidas.get((inter.guild_id, inter.user.id))
    if not p:
        return await inter.response.send_message("No tienes ninguna partida de dominó.", ephemeral=True)
    if not p.started:
        for u in p.uids():
            partidas.pop((p.gid, u), None)
        return await inter.response.send_message("❌ Saliste de la mesa.", ephemeral=True)
    async with p.lock:
        p.abandonar(p.seat_de(inter.user.id))
        await inter.response.send_message("🏳️ Abandonaste.", ephemeral=True)
        await publicar(p)


@grupo.command(name="ranking", description="Mejores jugadores de dominó del servidor")
async def cmd_ranking(inter: discord.Interaction):
    g = STATS.get(str(inter.guild_id), {})
    top = sorted(((u, s) for u, s in g.items() if s.get("j", 0) > 0),
                 key=lambda kv: kv[1].get("g", 0), reverse=True)[:10]
    if not top:
        return await inter.response.send_message("Aún no hay partidas registradas.", ephemeral=True)
    medallas = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    lineas = [f"{medallas[i]} <@{u}> · {s.get('g', 0)} victorias de {s.get('j', 0)} partidas"
              for i, (u, s) in enumerate(top)]
    await inter.response.send_message("**🏆 Ranking de dominó**\n\n" + "\n".join(lineas),
                                      allowed_mentions=discord.AllowedMentions.none())


@grupo.command(name="ayuda", description="Cómo se juega al dominó")
async def cmd_ayuda(inter: discord.Interaction):
    await inter.response.send_message(
        "**🎲 Dominó (reglas de muerte)**\n"
        "Cada jugador tiene 7 fichas. Empieza quien tenga el doble más alto.\n"
        "**Jugar pieza:** eliges una ficha que encaje con un extremo y el lado.\n"
        "**Robar:** solo si no tienes ficha que encaje y queda pozo. Se roba una ficha.\n"
        "**Paso:** solo si no tienes ficha que encaje y el pozo está vacío.\n"
        "Gana quien se queda sin fichas. Si la mesa se bloquea, gana quien tenga menos puntos. "
        "Si se acaba el tiempo, gana quien tenga menos fichas.\n"
        "`/domino abandonar` · `/domino ranking`",
        ephemeral=True)


@cfg_grupo.command(name="canal", description="Canal donde se juega al dominó (vacío = cualquiera)")
async def dcfg_canal(inter: discord.Interaction, canal: Optional[discord.TextChannel] = None):
    set_cfg(inter.guild_id, canal_id=canal.id if canal else None)
    await inter.response.send_message(f"✅ Canal de dominó: {canal.mention if canal else 'cualquiera'}", ephemeral=True)


@cfg_grupo.command(name="estilo", description="Diseño de fichas por defecto")
@app_commands.choices(estilo=[app_commands.Choice(name=v["nombre"], value=k) for k, v in ESTILOS.items()])
async def dcfg_estilo(inter: discord.Interaction, estilo: app_commands.Choice[str]):
    set_cfg(inter.guild_id, estilo=estilo.value)
    await inter.response.send_message(f"✅ Estilo por defecto: {estilo.name}", ephemeral=True)


@cfg_grupo.command(name="rol", description="Rol necesario para jugar (vacío = todos)")
async def dcfg_rol(inter: discord.Interaction, rol: Optional[discord.Role] = None):
    set_cfg(inter.guild_id, rol_id=rol.id if rol else None)
    await inter.response.send_message(f"✅ Rol requerido: {rol.mention if rol else 'ninguno'}", ephemeral=True)


@cfg_grupo.command(name="maximo", description="Mesas activas a la vez en el servidor")
async def dcfg_maximo(inter: discord.Interaction, mesas: app_commands.Range[int, 1, 20]):
    set_cfg(inter.guild_id, max_partidas=mesas)
    await inter.response.send_message(f"✅ Máximo de mesas: {mesas}", ephemeral=True)


@cfg_grupo.command(name="timeout", description="Minutos sin jugar antes de perder por inactividad")
async def dcfg_timeout(inter: discord.Interaction, minutos: app_commands.Range[int, 1, 1440]):
    set_cfg(inter.guild_id, timeout_min=minutos)
    await inter.response.send_message(f"✅ Timeout: {minutos} min", ephemeral=True)


@cfg_grupo.command(name="opcion", description="Activa o desactiva una opción")
@app_commands.choices(opcion=[app_commands.Choice(name=v, value=k) for k, v in OPCIONES_BOOL.items()])
async def dcfg_opcion(inter: discord.Interaction, opcion: app_commands.Choice[str], activar: bool):
    set_cfg(inter.guild_id, **{opcion.value: activar})
    await inter.response.send_message(f"✅ {opcion.name}: {'activado' if activar else 'desactivado'}", ephemeral=True)


@cfg_grupo.command(name="ver", description="Muestra la configuración del dominó")
async def dcfg_ver(inter: discord.Interaction):
    c = get_cfg(inter.guild_id)
    canal = f"<#{c['canal_id']}>" if c["canal_id"] else "cualquiera"
    rol = f"<@&{c['rol_id']}>" if c["rol_id"] else "ninguno"
    estado = "\n".join(f"{'✅' if c[k] else '❌'} {v}" for k, v in OPCIONES_BOOL.items())
    await inter.response.send_message(
        f"**⚙️ Configuración de dominó**\nCanal: {canal} · Rol: {rol}\n"
        f"Mesas máx.: {c['max_partidas']} · Timeout: {c['timeout_min']} min · Estilo: {ESTILOS[c['estilo']]['nombre']}\n{estado}",
        ephemeral=True)


@cfg_grupo.command(name="reset", description="Restaura la configuración por defecto")
async def dcfg_reset(inter: discord.Interaction):
    CONFIGS.pop(str(inter.guild_id), None)
    _guardar(RUTA_CFG, CONFIGS)
    await inter.response.send_message("✅ Configuración restaurada.", ephemeral=True)


# ----------------------------------------------------------------------------
# VIGILANCIA: tiempo límite e inactividad
# ----------------------------------------------------------------------------
@tasks.loop(minutes=1)
async def revisar():
    try:
        ahora = time.time()
        for p in {id(x): x for x in partidas.values()}.values():
            if not p.started or p.ganador is not None:
                if not p.started and ahora - p.ultimo > get_cfg(p.gid)["timeout_min"] * 60:
                    for u in p.uids():
                        partidas.pop((p.gid, u), None)
                continue
            async with p.lock:
                if p.fin_at and ahora > p.fin_at:
                    p.vencer_por_tiempo()
                    await publicar(p)
                elif ahora - p.ultimo > get_cfg(p.gid)["timeout_min"] * 60 and not p.es_bot(p.turno):
                    p.abandonar(p.turno)
                    p.fin = f"⏰ {p.nombre(p.turno)} tardó demasiado. " + p.fin
                    await publicar(p)
    except Exception:
        traceback.print_exc()


def grupos():
    return [grupo, cfg_grupo]


def iniciar(cliente):
    """Llamar desde setup_hook del bot."""
    global _bot
    _bot = cliente
    revisar.start()
