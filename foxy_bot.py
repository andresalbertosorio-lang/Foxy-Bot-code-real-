"""
Foxy Bot — bot de Discord con juegos (ajedrez, dominó y ahorcado)
 - Contra el bot (ELO 100-1000) y multijugador (PvP) con pings
 - 15 modos de juego y retos
 - Entrenador (lecciones, puzzles, consejos) y minijuegos de solitario
Archivo único: incluye motor, dominó, ahorcado e info.  Token en la variable DISCORD_TOKEN.
"""

# ═══ Módulos incluidos en este archivo (motor, info, domino, ahorcado) ═══
import sys as _sys
import types as _types

_MODULOS = {
    'motor': r'''"""
motor.py — lógica de ajedrez sin Discord:
motor con ELO 100-1000, modos de juego, entrenador, puzzles y solitarios.
"""
import random
import re
import time
import unicodedata
from typing import Optional

import chess
import chess.svg
import chess.variant

try:
    import cairosvg
except Exception:
    cairosvg = None

# ----------------------------------------------------------------------------
# DATOS BÁSICOS
# ----------------------------------------------------------------------------
ELOS = [100, 200, 400, 600, 800, 1000]

NIVELES = {  # azar = prob. de jugada al azar, prof = profundidad, ruido = error en la evaluación
    100:  {"azar": 0.85, "prof": 1, "ruido": 300},
    200:  {"azar": 0.60, "prof": 1, "ruido": 200},
    400:  {"azar": 0.35, "prof": 2, "ruido": 150},
    600:  {"azar": 0.20, "prof": 2, "ruido": 100},
    800:  {"azar": 0.10, "prof": 2, "ruido": 60},
    1000: {"azar": 0.03, "prof": 3, "ruido": 40},
}

VALORES = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330, chess.ROOK: 500, chess.QUEEN: 900}
VAL_ATK = {**VALORES, chess.KING: 10000}
NOMBRES = {chess.PAWN: "peón", chess.KNIGHT: "caballo", chess.BISHOP: "alfil",
           chess.ROOK: "torre", chess.QUEEN: "dama", chess.KING: "rey"}
INF = 10 ** 9


def describir_jugada(b: chess.Board, m: chess.Move) -> str:
    """Describe una jugada en español sencillo (llamar ANTES de hacerla)."""
    if b.is_castling(m):
        corto = chess.square_file(m.to_square) > chess.square_file(m.from_square)
        return "enroque corto" if corto else "enroque largo"
    pieza = b.piece_at(m.from_square)
    texto = f"{NOMBRES[pieza.piece_type]} {chess.square_name(m.from_square)} → {chess.square_name(m.to_square)}"
    if b.is_en_passant(m):
        texto += " (captura al paso)"
    elif b.is_capture(m):
        victima = b.piece_at(m.to_square)
        texto += f" (captura {NOMBRES[victima.piece_type]})" if victima else " (captura)"
    if m.promotion:
        texto += f" y corona a {NOMBRES[m.promotion]}"
    return texto


# ----------------------------------------------------------------------------
# MOTOR
# ----------------------------------------------------------------------------
def evaluar_blancas(board: chess.Board) -> int:
    total = sum(v * (len(board.pieces(t, chess.WHITE)) - len(board.pieces(t, chess.BLACK)))
                for t, v in VALORES.items())
    return -total if board.uci_variant in ("giveaway", "suicide", "antichess") else total


def evaluar_turno(board: chess.Board) -> int:
    ev = evaluar_blancas(board)
    return ev if board.turn == chess.WHITE else -ev


def ordenar(board: chess.Board, jugadas):
    return sorted(jugadas, key=lambda m: (not board.is_capture(m), not m.promotion))


def _terminal(board: chess.Board, prof: int):
    if board.is_variant_loss():
        return -100000 - prof
    if board.is_variant_win():
        return 100000 + prof
    if board.is_variant_draw():
        return 0
    if board.is_checkmate():
        return -100000 - prof
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    return None


def negamax(board: chess.Board, prof: int, alfa: int, beta: int) -> int:
    t = _terminal(board, prof)
    if t is not None:
        return t
    if prof <= 0:
        return evaluar_turno(board)
    mejor = -INF
    for m in ordenar(board, board.legal_moves):
        board.push(m)
        s = -negamax(board, prof - 1, -beta, -alfa)
        board.pop()
        if s > mejor:
            mejor = s
        alfa = max(alfa, s)
        if alfa >= beta:
            break
    return mejor


def elegir_jugada(board: chess.Board, elo: int) -> chess.Move:
    nivel = NIVELES[elo]
    legales = list(board.legal_moves)
    if random.random() < nivel["azar"]:
        return random.choice(legales)
    prof = nivel["prof"] if len(legales) <= 40 else min(nivel["prof"], 2)
    mejor, mejor_s = legales[0], -INF
    for m in ordenar(board, legales):
        board.push(m)
        s = -negamax(board, prof - 1, -INF, INF)
        board.pop()
        s += random.gauss(0, nivel["ruido"])
        if s > mejor_s:
            mejor, mejor_s = m, s
    return mejor


# ----------------------------------------------------------------------------
# ENTENDER JUGADAS ESCRITAS (sin notación rara)
# ----------------------------------------------------------------------------
PALABRAS_PIEZA = {"peon": chess.PAWN, "caballo": chess.KNIGHT, "alfil": chess.BISHOP,
                  "torre": chess.ROOK, "dama": chess.QUEEN, "reina": chess.QUEEN, "rey": chess.KING}
RE_CASILLA = re.compile(r"^[a-h][1-8]$")


def _quitar_acentos(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def _san_uci(board: chess.Board, texto: str) -> Optional[chess.Move]:
    t = texto.strip().replace("0-0-0", "O-O-O").replace("0-0", "O-O")
    if not t or len(t) > 10 or " " in t:
        return None
    for intento in (t, t[0].upper() + t[1:]):
        try:
            return board.parse_san(intento)
        except ValueError:
            pass
    try:
        m = chess.Move.from_uci(t.lower())
        if m in board.legal_moves:
            return m
    except ValueError:
        pass
    return None


def interpretar(board: chess.Board, texto: str):
    """Devuelve (jugada, error). (None, None) = no parece una jugada."""
    m = _san_uci(board, texto)
    if m:
        return m, None
    t = _quitar_acentos(texto.lower().strip())
    if not t or len(t) > 40:
        return None, None
    if t.startswith("enroque"):
        try:
            return board.parse_san("O-O-O" if "largo" in t else "O-O"), None
        except ValueError:
            return None, "❌ No puedes hacer ese enroque ahora."
    t = re.sub(r"\b(a|al|en|de|del|la|el|con|hacia|x|mueve|mover|muevo)\b|[-=,.]", " ", t)
    tokens = t.split()
    cas = [x for x in tokens if RE_CASILLA.match(x)]
    pzs = [x for x in tokens if x in PALABRAS_PIEZA]
    if not cas or len(cas) > 2 or len(cas) + len(pzs) != len(tokens):
        return None, None

    if len(cas) == 2:  # origen y destino
        if len(pzs) > 1:
            return None, None
        desde, hasta = chess.parse_square(cas[0]), chess.parse_square(cas[1])
        promo = PALABRAS_PIEZA[pzs[0]] if pzs else chess.QUEEN
        if promo in (chess.PAWN, chess.KING):
            promo = chess.QUEEN
        for mv in board.legal_moves:
            if mv.from_square == desde and mv.to_square == hasta and mv.promotion in (None, promo):
                return mv, None
        return None, f"❌ {cas[0]} → {cas[1]} no es una jugada legal ahora mismo."

    if len(pzs) > 1:
        return None, None
    tipo = PALABRAS_PIEZA[pzs[0]] if pzs else chess.PAWN
    destino = chess.parse_square(cas[0])
    cand = [mv for mv in board.legal_moves
            if mv.to_square == destino and board.piece_type_at(mv.from_square) == tipo
            and mv.promotion in (None, chess.QUEEN)]
    if len(cand) == 1:
        return cand[0], None
    if not cand:
        return None, f"❌ Ningún {NOMBRES[tipo]} puede ir a {cas[0]} ahora mismo."
    origenes = " o ".join(chess.square_name(c.from_square) for c in cand)
    ejemplo = f"{chess.square_name(cand[0].from_square)} {cas[0]}"
    return None, f"🤔 Varias piezas pueden ir a {cas[0]} (desde {origenes}). Escribe origen y destino, ej: `{ejemplo}`"


def parsear(board: chess.Board, texto: str) -> Optional[chess.Move]:
    return interpretar(board, texto)[0]


# ----------------------------------------------------------------------------
# MODOS DE JUEGO  (nombre, descripción, fábrica(color_con_ventaja), válido_en_pvp)
# ----------------------------------------------------------------------------
def _sin_pieza(color_ventaja: bool, tipo: int) -> chess.Board:
    b = chess.Board()
    for sq in b.pieces(tipo, not color_ventaja):
        b.remove_piece_at(sq)
        if tipo == chess.ROOK:
            break
    b.castling_rights = b.clean_castling_rights()
    return b


MODOS = {
    "normal": ("♟️ Clásico", "El ajedrez de siempre.", lambda c: chess.Board(), True),
    "dama": ("👑 Ventaja de dama", "Tu rival empieza sin dama.", lambda c: _sin_pieza(c, chess.QUEEN), False),
    "torre": ("🏰 Ventaja de torre", "Tu rival empieza sin una torre.", lambda c: _sin_pieza(c, chess.ROOK), False),
    "alfiles_torres": ("⛪ 15 alfiles vs 15 torres", "Blancas: rey + 15 alfiles. Negras: rey + 15 torres.",
                       lambda c: chess.Board("rrrrkrrr/rrrrrrrr/8/8/8/8/BBBBBBBB/BBBBKBBB w - - 0 1"), True),
    "caballos_alfiles": ("🐴 15 caballos vs 15 alfiles", "Blancas: rey + 15 caballos. Negras: rey + 15 alfiles.",
                         lambda c: chess.Board("bbbbkbbb/bbbbbbbb/8/8/8/8/NNNNNNNN/NNNNKNNN w - - 0 1"), True),
    "peones": ("🌾 Guerra de peones", "Solo reyes y 8 peones por bando. ¡Corona primero!",
               lambda c: chess.Board("4k3/pppppppp/8/8/8/8/PPPPPPPP/4K3 w - - 0 1"), True),
    "reina_peones": ("👸 Reina vs 8 peones", "Blancas: dama + rey. Negras: 8 peones + rey.",
                     lambda c: chess.Board("4k3/pppppppp/8/8/8/8/8/3QK3 w - - 0 1"), True),
    "reinas": ("💥 Guerra de reinas", "8 reinas contra 8 reinas. Caos total.",
               lambda c: chess.Board("4k3/qqqqqqqq/8/8/8/8/QQQQQQQQ/4K3 w - - 0 1"), True),
    "horda": ("🧟 Horda", "Blancas: 36 peones y sin rey. Negras: ejército normal. Las negras ganan capturándolos todos.",
              lambda c: chess.variant.HordeBoard(), True),
    "chess960": ("🎲 Ajedrez 960", "Las piezas de la fila inicial están colocadas al azar.",
                 lambda c: chess.Board.from_chess960_pos(random.randint(0, 959)), True),
    "colina": ("⛰️ Rey de la colina", "Gana quien lleve su rey al centro (d4, e4, d5 o e5).",
               lambda c: chess.variant.KingOfTheHillBoard(), True),
    "tres_jaques": ("3️⃣ Tres jaques", "Gana quien dé jaque tres veces.",
                    lambda c: chess.variant.ThreeCheckBoard(), True),
    "carreras": ("🏎️ Carrera de reyes", "No hay jaques. Gana el primero que lleve su rey a la fila 8.",
                 lambda c: chess.variant.RacingKingsBoard(), True),
    "atomico": ("☢️ Atómico", "Cada captura explota las piezas de alrededor. ¡Explota al rey rival!",
                lambda c: chess.variant.AtomicBoard(), True),
    "anti": ("🔄 Antiajedrez", "Capturar es obligatorio. Gana quien se quede sin piezas.",
             lambda c: chess.variant.AntichessBoard(), True),
}


def crear_tablero(modo: str, color_ventaja: bool = chess.WHITE) -> chess.Board:
    return MODOS[modo][2](color_ventaja)


# ----------------------------------------------------------------------------
# RENDER
# ----------------------------------------------------------------------------
TEMAS = {
    "verde":  ("#eeeed2", "#769656", "#f7f769", "#bbcb2b"),
    "marron": ("#f0d9b5", "#b58863", "#cdd26a", "#aaa23a"),
    "azul":   ("#dee3e6", "#8ca2ad", "#a9d4f0", "#6fa8d0"),
    "gris":   ("#e8e8e8", "#9a9a9a", "#f3e9a0", "#c9be6b"),
}


def render_png(board, orient, ultima, cfg, flechas=(), casillas=None, relleno=None, tamano=None):
    if cairosvg is None:
        return None
    lc, dc, ll, dl = TEMAS.get(cfg.get("tema", "verde"), TEMAS["verde"])
    colores = {"square light": lc, "square dark": dc,
               "square light lastmove": ll, "square dark lastmove": dl,
               "margin": "#2b2b2b", "coord": "#d0d0d0"}
    resaltar = cfg.get("resaltar_ultima", True)
    try:
        check = board.king(board.turn) if (resaltar and board.is_check()) else None
    except Exception:
        check = None
    svg = chess.svg.board(
        board, orientation=orient, lastmove=ultima if resaltar else None, check=check,
        arrows=list(flechas), squares=chess.SquareSet(casillas) if casillas else None,
        fill=relleno or {}, coordinates=cfg.get("coordenadas", True),
        size=tamano or cfg.get("tamano", 480), colors=colores)
    return cairosvg.svg2png(bytestring=svg.encode("utf-8"))


# ----------------------------------------------------------------------------
# ENTRENADOR: análisis básico
# ----------------------------------------------------------------------------
def piezas_en_peligro(board: chess.Board, color: bool):
    """Piezas de `color` atacadas que están sin defender o atacadas por algo de menos valor."""
    res = []
    for sq, pz in board.piece_map().items():
        if pz.color != color or pz.piece_type == chess.KING:
            continue
        ataq = board.attackers(not color, sq)
        if not ataq:
            continue
        defendida = bool(board.attackers(color, sq))
        menor = min(VAL_ATK[board.piece_type_at(a)] for a in ataq)
        if not defendida or menor < VALORES[pz.piece_type]:
            res.append(sq)
    return res


def consejos(board: chess.Board, color: bool) -> list:
    lineas = []
    if board.turn == color and board.is_check():
        lineas.append("⚠️ Estás en jaque: tienes que salir de él (mover el rey, capturar o tapar).")
    for sq in piezas_en_peligro(board, color)[:3]:
        lineas.append(f"⚠️ Tu {NOMBRES[board.piece_type_at(sq)]} en {chess.square_name(sq)} está en peligro.")
    if board.turn == color:
        for sq in piezas_en_peligro(board, not color)[:3]:
            lineas.append(f"🎯 El {NOMBRES[board.piece_type_at(sq)]} rival en {chess.square_name(sq)} "
                          f"está atacado y mal defendido.")
    if not lineas:
        lineas.append("✅ Sin peligros inmediatos. Controla el centro, desarrolla tus piezas y enroca.")
    return lineas


# ----------------------------------------------------------------------------
# PUZZLES generados al vuelo
# ----------------------------------------------------------------------------
def _mover_al_azar(b: chess.Board):
    legales = list(b.legal_moves)
    caps = [m for m in legales if b.is_capture(m)]
    b.push(random.choice(caps) if caps and random.random() < 0.5 else random.choice(legales))


def _da_mate(b: chess.Board, m: chess.Move) -> bool:
    b.push(m)
    r = b.is_checkmate()
    b.pop()
    return r


def _captura_gratis(b: chess.Board, m: chess.Move) -> bool:
    victima = b.piece_at(m.to_square)
    if victima is None or VALORES.get(victima.piece_type, 0) < 320:
        return False
    b.push(m)
    atacada = b.is_attacked_by(b.turn, m.to_square)
    b.pop()
    return not atacada


def _puzzle_clasico():
    b = chess.Board()
    if random.random() < 0.5:
        for s in ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6"]:
            b.push_san(s)
        sol = ["h5f7"]
    else:
        for s in ["f3", "e5", "g4"]:
            b.push_san(s)
        sol = ["d8h4"]
    return {"fen": b.fen(), "soluciones": sol, "tema": "Mate en 1"}


def generar_puzzle(tipo: str):
    """tipo: 'mate1' o 'gratis'."""
    fin = time.time() + 3
    while time.time() < fin:
        b = chess.Board()
        for ply in range(80):
            if b.is_game_over():
                break
            if ply >= 10 and not b.is_check():
                legales = list(b.legal_moves)
                if len(legales) >= 8:
                    if tipo == "mate1":
                        sol = [m for m in legales if _da_mate(b, m)]
                    else:
                        sol = [m for m in legales if _captura_gratis(b, m)]
                    if 1 <= len(sol) <= 2:
                        tema = "Mate en 1" if tipo == "mate1" else "Captura una pieza que no puedan recapturar"
                        return {"fen": b.fen(), "soluciones": [m.uci() for m in sol], "tema": tema}
            _mover_al_azar(b)
    return _puzzle_clasico()


# ----------------------------------------------------------------------------
# LECCIONES
# ----------------------------------------------------------------------------
_INI = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
LECCIONES = [
    {"titulo": "🏁 El tablero", "fen": _INI, "marcar": ["e4"],
     "texto": "El tablero tiene 64 casillas. Las **columnas** van de la **a** a la **h** y las **filas** del **1** al **8**. "
              "Cada casilla se nombra con letra + número: la marcada es **e4**.\n"
              "Las blancas empiezan abajo y **mueven primero**. La esquina de abajo a la derecha siempre es blanca."},
    {"titulo": "♟️ El peón", "fen": "8/8/8/3p1p2/4P3/8/8/8 w - - 0 1", "pieza": "e4",
     "texto": "Avanza **1 casilla** hacia delante (**2** la primera vez que se mueve). "
              "**Captura en diagonal**, una casilla. Nunca retrocede.\n"
              "Aquí el peón puede avanzar a e5 o capturar en d5 y f5. Si llega al final del tablero, **corona**."},
    {"titulo": "🏰 La torre", "fen": "8/8/3p4/8/3R4/8/8/8 w - - 0 1", "pieza": "d4",
     "texto": "Se mueve en **línea recta**: horizontal o vertical, todas las casillas que quiera. "
              "**No salta** piezas: si hay una rival, puede capturarla, pero no pasar de ella."},
    {"titulo": "⛪ El alfil", "fen": "8/8/5p2/8/3B4/8/8/8 w - - 0 1", "pieza": "d4",
     "texto": "Se mueve en **diagonal**, todas las casillas que quiera, sin saltar piezas. "
              "Cada alfil se queda siempre en el mismo color de casillas."},
    {"titulo": "👑 La dama", "fen": "8/8/8/8/3Q4/8/8/8 w - - 0 1", "pieza": "d4",
     "texto": "La pieza más poderosa: se mueve como **torre + alfil** (recto y en diagonal), sin saltar piezas."},
    {"titulo": "🤴 El rey", "fen": "8/8/8/8/3K4/8/8/8 w - - 0 1", "pieza": "d4",
     "texto": "Se mueve **una casilla** en cualquier dirección. Es la pieza más importante: "
              "si lo atacan sin escapatoria, pierdes. No puede ir a una casilla atacada."},
    {"titulo": "🐴 El caballo", "fen": "8/8/8/8/3N4/8/8/8 w - - 0 1", "pieza": "d4",
     "texto": "Se mueve en **L**: dos casillas en una dirección y una al lado. "
              "Es la **única pieza que salta** sobre otras."},
    {"titulo": "⚠️ El jaque", "fen": "4k3/8/8/8/8/8/8/4RK2 b - - 0 1", "flechas": ["e1e8"],
     "texto": "**Jaque** = tu rey está siendo atacado. Tienes que evitarlo: **mover el rey**, "
              "**capturar** a la pieza que ataca o **taparle el paso** con otra pieza."},
    {"titulo": "🏁 Jaque mate", "fen": "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1", "flechas": ["a1a8"],
     "texto": "**Jaque mate** = hay jaque y no se puede evitar. La partida termina y gana quien lo da.\n"
              "Aquí **Ta8** es mate: el rey negro no puede escapar porque sus propios peones le tapan las casillas."},
    {"titulo": "🔄 El enroque", "fen": "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1", "pieza": "e1", "flechas": ["h1f1", "a1d1"],
     "texto": "Movimiento especial: el rey va **2 casillas** hacia una torre y la torre salta al otro lado. "
              "Pone al rey a salvo.\nNo se puede si el rey o esa torre ya se movieron, si hay piezas en medio, "
              "si estás en jaque o si pasas por una casilla atacada."},
    {"titulo": "👻 Captura al paso", "fen": "8/8/8/3pP3/8/8/8/8 w - d6 0 1", "pieza": "e5",
     "texto": "Si un peón rival avanza 2 casillas y queda **al lado** de tu peón, "
              "puedes capturarlo como si solo hubiera avanzado 1 (aquí exd6). "
              "**Solo se puede en el turno inmediato.**"},
    {"titulo": "🎓 Coronación", "fen": "8/4P3/8/8/8/8/8/8 w - - 0 1", "pieza": "e7",
     "texto": "Cuando un peón llega a la última fila **se convierte** en dama, torre, alfil o caballo "
              "(casi siempre en dama). ¡Por eso los peones valen tanto en los finales!"},
    {"titulo": "⚖️ Valor de las piezas", "fen": _INI,
     "texto": "Sirve para decidir si un cambio te conviene:\n"
              "♟️ Peón **1** · 🐴 Caballo **3** · ⛪ Alfil **3** · 🏰 Torre **5** · 👑 Dama **9**\n"
              "El rey no tiene valor: no se puede cambiar."},
    {"titulo": "🚀 Principios de apertura", "fen": "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3",
     "marcar": ["e4", "d4", "e5", "d5"],
     "texto": "1️⃣ **Controla el centro** (casillas marcadas).\n2️⃣ **Saca caballos y alfiles** antes que torres y dama.\n"
              "3️⃣ **Enroca pronto** para proteger a tu rey.\n4️⃣ No muevas la misma pieza dos veces ni la dama demasiado pronto."},
    {"titulo": "🔱 La horquilla", "fen": "r3k3/8/4N3/8/8/8/8/4K3 w - - 0 1", "flechas": ["e6c7", "c7a8", "c7e8"],
     "texto": "Una **horquilla** es cuando una pieza ataca **dos** a la vez. "
              "Aquí **Cc7+** da jaque al rey y ataca la torre: el rival salva al rey y tú ganas la torre."},
    {"titulo": "🐑 Mate del pastor", "jugadas": ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6"], "flechas": ["h5f7"],
     "texto": "Un ataque rápido: dama y alfil apuntan a **f7**. Aquí **Dxf7** es mate. "
              "Si juegas con negras, protege f7; si juegas con blancas, ¡no esperes que te caiga!"},
    {"titulo": "🤡 Mate del loco", "jugadas": ["f3", "e5", "g4"], "flechas": ["d8h4"],
     "texto": "El mate más rápido: después de 1.f3 e5 2.g4, las negras dan mate con **Dh4**. "
              "Moral: no abras la diagonal de tu rey sin necesidad."},
]


def preparar_leccion(i: int):
    l = LECCIONES[i]
    if "jugadas" in l:
        b = chess.Board()
        for s in l["jugadas"]:
            b.push_san(s)
    else:
        b = chess.Board(l["fen"])
    casillas = [chess.parse_square(x) for x in l.get("marcar", [])]
    if l.get("pieza"):
        sq = chess.parse_square(l["pieza"])
        casillas += [m.to_square for m in b.pseudo_legal_moves if m.from_square == sq]
    flechas = [(chess.parse_square(a[:2]), chess.parse_square(a[2:])) for a in l.get("flechas", [])]
    return b, casillas, flechas


# ----------------------------------------------------------------------------
# SOLITARIO DE CAPTURAS (todas las jugadas son capturas; deja una sola pieza)
# ----------------------------------------------------------------------------
REGION = [chess.square(f, r) for f in range(2, 6) for r in range(2, 6)]
TIPOS_SOLITARIO = [chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN, chess.KING]


def _llega(b: chess.Board, X: int, Y: int, pz: chess.Piece) -> bool:
    t = b.copy()
    t.remove_piece_at(X)
    t.set_piece_at(Y, pz)
    return X in t.attacks(Y)


def generar_solitario(n: int):
    """Genera hacia atrás, así que siempre tiene solución."""
    for _ in range(300):
        b = chess.Board(None)
        b.set_piece_at(random.choice(REGION), chess.Piece(random.choice(TIPOS_SOLITARIO), chess.WHITE))
        ok = True
        for _ in range(n - 1):
            piezas = list(b.piece_map().items())
            random.shuffle(piezas)
            hecho = False
            for X, pz in piezas:
                origenes = [Y for Y in REGION if b.piece_at(Y) is None and _llega(b, X, Y, pz)]
                if not origenes:
                    continue
                Y = random.choice(origenes)
                b.remove_piece_at(X)
                b.set_piece_at(Y, pz)
                b.set_piece_at(X, chess.Piece(random.choice(TIPOS_SOLITARIO), chess.WHITE))
                hecho = True
                break
            if not hecho:
                ok = False
                break
        if ok:
            return b
    return None


def capturas(b: chess.Board) -> list:
    res = []
    for sq in b.piece_map():
        for t in b.attacks(sq):
            if b.piece_at(t) is not None:
                res.append(chess.Move(sq, t))
    return res


def aplicar_captura(b: chess.Board, m: chess.Move):
    pz = b.remove_piece_at(m.from_square)
    b.set_piece_at(m.to_square, pz)


# ----------------------------------------------------------------------------
# RECORRIDO DEL CABALLO (visita las 64 casillas sin repetir)
# ----------------------------------------------------------------------------
def tour_tablero(actual: int) -> chess.Board:
    b = chess.Board(None)
    b.set_piece_at(actual, chess.Piece(chess.KNIGHT, chess.WHITE))
    return b


def tour_movs(b: chess.Board, actual: int, visitadas) -> list:
    return [chess.Move(actual, t) for t in b.attacks(actual) if t not in visitadas]
''',
    'info': r'''"""Foxy Bot: información del proyecto. Ejecuta `python info.py` para verla completa."""

NOMBRE = "Foxy Bot"
VERSION = "1.1"
DESCRIPCION = "Foxy Bot: bot de Discord con juegos (ajedrez, dominó y ahorcado) y comandos propios."

ARCHIVO_PRINCIPAL = "foxy_bot.py"
ARCHIVOS = {
    "foxy_bot.py": "Arranque del bot, ajedrez, entrenador y configuración.",
    "motor.py": "Motor de ajedrez, modos de juego y lecciones.",
    "domino.py": "Juego de dominó (2 o 4 jugadores).",
    "ahorcado.py": "Juego del ahorcado (solitario o multijugador).",
    "info.py": "Este archivo con la información del bot.",
    "requirements.txt": "Dependencias de Python.",
}
DEPENDENCIAS = ["discord.py>=2.4", "chess==1.11.2"]  # Pillow y cairosvg son opcionales (imágenes)

ARRANQUE = [
    "Define la variable DISCORD_TOKEN con el token del bot (nunca lo escribas en el código).",
    "Opcional: DATA_DIR = carpeta donde se guardan configuración y estadísticas.",
    "Activa 'Message Content Intent' en el Developer Portal de Discord.",
    "Ejecuta: python foxy_bot.py",
]
DATOS_GUARDADOS = ["foxy_config.json", "foxy_stats.json", "foxy_partidas.json"]

# Comandos de barra por grupo: (subcomando, descripción)
COMANDOS = {
    "foxy": [
        ('ayuda', 'Qué puede hacer Foxy Bot y cómo empezar'),
        ('info', 'Versión y datos de Foxy Bot'),
        ('ping', 'Comprueba que Foxy Bot responde'),
    ],
    "ajedrez": [
        ('jugar', 'Empieza una partida contra el bot'),
        ('retar', 'Reta a otro jugador (multijugador)'),
        ('mover', 'Mueve una pieza con menús, o escribiendo (e2 e4, caballo f3...)'),
        ('ver', 'Muestra de nuevo el tablero de tu partida'),
        ('rendirse', 'Abandona tu partida'),
        ('tablas', 'Ofrece tablas'),
        ('deshacer', 'Deshace tu última jugada (solo contra el bot)'),
        ('consejo', 'El entrenador te avisa de peligros y oportunidades'),
        ('modos', 'Lista de modos de juego y retos'),
        ('stats', 'Tus estadísticas (o las de otro jugador)'),
        ('ranking', 'Los mejores jugadores del servidor'),
        ('ayuda', 'Cómo se juega'),
    ],
    "entrenador": [
        ('lecciones', 'Aprende a jugar paso a paso'),
        ('puzzle', 'Un reto táctico para practicar'),
        ('solitario', 'Solitario: captura piezas hasta que quede solo una'),
        ('caballo', 'Minijuego: recorre las 64 casillas con un caballo sin repetir'),
    ],
    "ajedrez-config": [
        ('canal', 'Canal donde se juega (vacío = cualquiera)'),
        ('resultados', 'Canal donde se publican las partidas terminadas (vacío = ninguno)'),
        ('elo', 'Permitir o bloquear un ELO'),
        ('modo', 'Permitir o bloquear un modo de juego'),
        ('opcion', 'Activa o desactiva una opción'),
        ('tema', 'Colores del tablero'),
        ('tamano', 'Tamaño del tablero en píxeles (300-900)'),
        ('timeout', 'Minutos de inactividad antes de perder la partida'),
        ('rol', 'Rol necesario para jugar (vacío = todos)'),
        ('maximo', 'Partidas simultáneas en el servidor'),
        ('ver', 'Muestra la configuración actual'),
        ('reset', 'Restaura la configuración por defecto'),
    ],
    "domino": [
        ('crear', 'Crea una mesa de dominó y espera jugadores'),
        ('abandonar', 'Abandona tu partida de dominó (gana el equipo rival)'),
        ('ranking', 'Mejores jugadores de dominó del servidor'),
        ('ayuda', 'Cómo se juega al dominó'),
    ],
    "domino-config": [
        ('canal', 'Canal donde se juega al dominó (vacío = cualquiera)'),
        ('estilo', 'Diseño de fichas por defecto'),
        ('rol', 'Rol necesario para jugar (vacío = todos)'),
        ('maximo', 'Mesas activas a la vez en el servidor'),
        ('timeout', 'Minutos sin jugar antes de perder por inactividad'),
        ('opcion', 'Activa o desactiva una opción'),
        ('ver', 'Muestra la configuración del dominó'),
        ('reset', 'Restaura la configuración por defecto'),
    ],
    "ahorcado": [
        ('jugar', 'Empieza un ahorcado en solitario o multijugador'),
        ('abandonar', 'Abandona tu partida de ahorcado'),
        ('ranking', 'Mejores jugadores de ahorcado del servidor (multijugador)'),
        ('ayuda', 'Cómo se juega al ahorcado'),
    ],
    "ahorcado-config": [
        ('canal', 'Canal donde se juega al ahorcado (vacío = cualquiera)'),
        ('errores', 'Fallos permitidos antes de perder (4 a 8)'),
        ('categoria', 'Activar o desactivar una categoría de palabras'),
        ('maximo', 'Partidas activas a la vez en el servidor'),
        ('timeout', 'Minutos sin jugar antes de terminar la partida'),
        ('rol', 'Rol necesario para jugar (vacío = todos)'),
        ('opcion', 'Activa o desactiva una opción'),
        ('ver', 'Muestra la configuración del ahorcado'),
        ('reset', 'Restaura la configuración por defecto'),
    ],
}


def texto():
    filas = [f"{NOMBRE} v{VERSION}", DESCRIPCION, "", "ARCHIVOS"]
    filas += [f"  {n}: {d}" for n, d in ARCHIVOS.items()]
    filas += ["", "DEPENDENCIAS"] + [f"  {d}" for d in DEPENDENCIAS]
    filas += ["", "CÓMO ARRANCAR"] + [f"  {i}. {p}" for i, p in enumerate(ARRANQUE, 1)]
    filas += ["", "COMANDOS"]
    for grupo, items in COMANDOS.items():
        filas.append(f"  /{grupo}")
        filas += [f"    {s}: {d}" for s, d in items]
    return "\n".join(filas)


if __name__ == "__main__":
    print(texto())
''',
    'domino': r'''"""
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
try:
    from PIL import Image, ImageDraw
except Exception:  # Android: Pillow no está disponible; se usa texto
    Image = ImageDraw = None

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
    if not fichas or Image is None:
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
    elif p.mesa:
        emb.add_field(name="Mesa", value=" ".join(fmt(f) for f in p.mesa)[:1000], inline=False)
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
        if png is None:
            return await inter.response.send_message(f"Tus fichas: {txt}", ephemeral=True)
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
''',
    'ahorcado': r'''"""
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
try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # Android: Pillow no está disponible; se usa texto
    Image = ImageDraw = ImageFont = None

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


def texto_tablero(j: Juego) -> str:
    """Respaldo sin imagen: palabra, errores y fallos de cada jugador."""
    filas = []
    for s in ([0] if j.modo == "solo" else [0, 1]):
        obj = j.objetivo(s) or ""
        est = j.estado[s]
        prog = " ".join(c.upper() if norm(c) in est["letras"] else "_" for c in obj)
        quien = "" if j.modo == "solo" else f"{j.nombre(s)}: "
        fallos = " ".join(x.upper() for x in est["fallos"]) or "—"
        filas.append(f"{quien}`{prog}`\n❌ {est['errores']}/{j.max_err} · Fallos: {fallos}")
    return "\n".join(filas)


def render_tablero(j: Juego) -> Optional[bytes]:
    """Una o dos horcas (una por jugador). Solo muestra letras ya acertadas."""
    if Image is None:
        return None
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
        if png:
            emb.set_image(url="attachment://ahorcado.png")
            kw["file"] = discord.File(io.BytesIO(png), filename="ahorcado.png")
        else:
            emb.add_field(name="Tablero", value=texto_tablero(j)[:1000], inline=False)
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
''',
}
for _n, _src in _MODULOS.items():
    _m = _types.ModuleType(_n)
    _m.__file__ = __file__
    _sys.modules[_n] = _m
    exec(compile(_src, f"<{_n}>", "exec"), _m.__dict__)
# ═══ Fin de los módulos incluidos ═══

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
INICIO = time.time()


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
    h, resto = divmod(int(time.time() - INICIO), 3600)
    emb.add_field(name="Encendido", value=f"{h} h {resto // 60} min")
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
