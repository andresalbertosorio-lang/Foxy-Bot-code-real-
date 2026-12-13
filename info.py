"""Foxy Bot: información del proyecto. Ejecuta `python info.py` para verla completa."""

NOMBRE = "Foxy Bot"
VERSION = "1.0"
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
DEPENDENCIAS = ["discord.py>=2.4", "chess==1.11.2", "pillow"]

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
