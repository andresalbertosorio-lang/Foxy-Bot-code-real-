"""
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
