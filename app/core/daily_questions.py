"""Preguntas de "La del día": una por día, para todos igual.

Van en el código (no en la base) para no gastar espacio: el día elige la
pregunta. Para agregar más, basta sumarlas al final de la lista.
"""

from datetime import date

QUESTIONS: list[tuple[str, list[str]]] = [
    (
        "¿Pupusas de qué?",
        ["Revueltas", "Queso con loroco", "Frijol con queso", "Chicharrón"],
    ),
    ("¿Playa o montaña?", ["Playa 🏖️", "Montaña 🏔️"]),
    ("¿Café o chocolate?", ["Café ☕", "Chocolate 🍫"]),
    (
        "¿A qué hora rindes más estudiando?",
        ["Mañana", "Tarde", "Noche", "Madrugada 🦉"],
    ),
    (
        "¿Cuál es tu plan ideal de viernes?",
        ["Salir", "Película en casa", "Videojuegos", "Dormir"],
    ),
    ("¿Perros o gatos?", ["Perros 🐶", "Gatos 🐱", "Los dos", "Ninguno"]),
    (
        "¿Música para estudiar?",
        ["Lo-fi", "Reggaetón", "Silencio total", "Lo que salga"],
    ),
    (
        "¿Superpoder favorito?",
        ["Volar", "Teletransportarse", "Leer mentes", "Ser invisible"],
    ),
    ("¿Dónde comerías hoy?", ["Pupusería", "Comida rápida", "En casa", "Food truck"]),
    ("¿Serie o película?", ["Serie", "Película"]),
    (
        "¿Qué red social abres primero?",
        ["Instagram", "TikTok", "WhatsApp", "Connect Do 😉"],
    ),
    ("¿Lunes o domingo?", ["Lunes, nuevo comienzo", "Domingo, descanso"]),
    ("¿Clases presenciales o en línea?", ["Presenciales", "En línea", "Híbridas"]),
    ("¿Qué harías con $100 extra?", ["Ahorrar", "Salir", "Comprar algo", "Regalar"]),
    ("¿Equipo de grupo o trabajo solo?", ["En grupo", "Solo"]),
    ("¿Lago de Coatepeque o Suchitoto?", ["Coatepeque", "Suchitoto"]),
    ("¿Tamales de qué?", ["Pollo", "Chipilín", "Elote", "Pisque"]),
    ("¿Lluvia o sol?", ["Lluvia 🌧️", "Sol ☀️"]),
    (
        "¿A qué le tienes más miedo?",
        ["Exámenes", "Exponer", "Arañas", "Quedarme sin batería"],
    ),
    ("¿Viaje soñado?", ["Japón", "Europa", "Sudamérica", "Recorrer El Salvador"]),
    ("¿Desayuno favorito?", ["Típico", "Pan con algo", "Cereal", "No desayuno"]),
    (
        "¿Cuántas alarmas pones para despertar?",
        ["Una", "Dos o tres", "Más de cinco", "Ninguna"],
    ),
    ("¿Qué deporte prefieres?", ["Fútbol", "Básquetbol", "Gimnasio", "Ninguno"]),
    ("¿Leer o escuchar podcasts?", ["Leer", "Podcasts", "Los dos"]),
    ("¿Cuál te define más?", ["Organizado", "Último minuto", "Depende del día"]),
    ("¿Tu bebida de la tienda?", ["Horchata", "Kolashanpan", "Café", "Agua"]),
    ("¿Celular en silencio o con sonido?", ["Silencio", "Sonido", "Vibración"]),
    ("¿Ciudad o pueblo?", ["Ciudad", "Pueblo"]),
    ("¿Qué emoji usas más?", ["😂", "❤️", "🔥", "🥲"]),
    ("¿Cómo vas a la U?", ["Bus", "Carro", "Moto", "A pie"]),
    ("¿Dulce o salado?", ["Dulce", "Salado"]),
    (
        "¿Qué te gustaría aprender este año?",
        ["Un idioma", "Programar", "Un instrumento", "Cocinar"],
    ),
    ("¿Tu momento favorito del día?", ["Mañana", "Mediodía", "Atardecer", "Noche"]),
    ("¿Prefieres hablar o escribir?", ["Hablar", "Escribir", "Audios 🎙️"]),
    (
        "¿Qué no puede faltar en tu mochila?",
        ["Cargador", "Audífonos", "Snacks", "Cuaderno"],
    ),
    ("¿Concierto o festival?", ["Concierto", "Festival"]),
    ("¿Videojuego de qué?", ["Fútbol", "Aventura", "Disparos", "No juego"]),
    ("¿Te gusta madrugar?", ["Sí", "No", "Solo si hay playa"]),
    ("¿Navidad o Año Nuevo?", ["Navidad 🎄", "Año Nuevo 🎆"]),
    ("¿Pizza con piña?", ["Sí 🍍", "Jamás"]),
    (
        "¿Cómo estudias para un examen?",
        ["Con tiempo", "La noche antes", "En grupo", "Rezando 🙏"],
    ),
    (
        "¿Tu trabajo soñado sería…?",
        ["En una empresa grande", "Mi propio negocio", "Remoto", "Viajando"],
    ),
    (
        "¿Qué prefieres de regalo?",
        ["Algo hecho a mano", "Comida", "Ropa", "Una experiencia"],
    ),
    ("¿Foto o video?", ["Foto 📷", "Video 🎥"]),
    (
        "¿Cuánto duras sin ver el celular?",
        ["Minutos", "Una hora", "Medio día", "Todo el día"],
    ),
    ("¿Qué fruta te gana?", ["Mango", "Sandía", "Piña", "Mamey"]),
    (
        "¿Prefieres la U por…?",
        ["Lo que aprendo", "Los amigos", "La cafetería", "Las vacaciones"],
    ),
    ("¿Hablar en público?", ["Me encanta", "Me pongo nervioso", "Prefiero que no"]),
    (
        "¿Cuál es tu estilo?",
        ["Cómodo", "Elegante", "Deportivo", "Lo primero que encuentro"],
    ),
    ("¿Mar o piscina?", ["Mar 🌊", "Piscina"]),
    ("¿Te gusta cocinar?", ["Mucho", "Solo lo básico", "Ni un huevo"]),
    ("¿Qué te motiva más?", ["Mi familia", "Mis metas", "El dinero", "Ayudar a otros"]),
    ("¿Planes o improvisar?", ["Planes", "Improvisar"]),
    (
        "¿Un domingo perfecto incluye…?",
        ["Familia", "Amigos", "Dormir", "Salir de paseo"],
    ),
    (
        "¿Qué te gusta más de El Salvador?",
        ["La comida", "Las playas", "La gente", "Los volcanes"],
    ),
    ("¿Escuchas música en…?", ["Spotify", "YouTube", "Apple Music", "Radio"]),
    ("¿Tu color favorito?", ["Azul", "Negro", "Verde", "Rojo"]),
    ("¿Te consideras…?", ["Introvertido", "Extrovertido", "Un poco de los dos"]),
    (
        "¿Mejor época del año?",
        ["Agosto", "Semana Santa", "Diciembre", "Inicio de clases 😅"],
    ),
    (
        "¿Qué harías primero si fueras famoso?",
        ["Viajar", "Ayudar a mi familia", "Invertir", "Esconderme"],
    ),
]


def question_for(day: date) -> tuple[str, list[str]]:
    return QUESTIONS[day.toordinal() % len(QUESTIONS)]
