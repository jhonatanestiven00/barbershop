"""
Capa de lenguaje natural de la recomendación de horarios: el modelo de
lenguaje DECIDE, pero solo sobre opciones que el sistema ya verificó.

Dos tareas, ambas con salida JSON validada:

1. Interpretar la petición. Convierte lo que el cliente escribió («el jueves
   después de las 5, pero no muy tarde») en restricciones estructuradas: día
   relativo, días de la semana y rango de horas. Reemplaza a las reglas de
   expresiones regulares, que se conservan solo como respaldo.
2. Elegir y ordenar los horarios. Recibe los horarios libres ya verificados
   contra la disponibilidad real, con el puntaje del modelo de afinidad
   (preference_model.py), el perfil del cliente y su petición, y devuelve cuáles
   mostrar y en qué orden, con una explicación breve.

Garantías que no dependen del modelo
-------------------------------------
- Solo se aceptan identificadores de la lista enviada: el modelo no puede
  proponer un horario que no exista ni que esté ocupado.
- Todo lo que devuelve se valida (tipos, rangos, sin repetidos, máximo de
  opciones). Si algo no cumple, se descarta la respuesta completa y quien
  llama usa el modelo de afinidad, que no necesita internet.
- El mensaje no puede mencionar una hora que no esté entre las elegidas.
- No se envían datos personales del cliente (ni nombre, ni teléfono, ni
  correo): solo el servicio, el nombre del barbero, la petición escrita y un
  resumen de hábitos.
"""

import json
import logging
import re
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from apps.appointments.date_utils import format_date_es

logger = logging.getLogger(__name__)

MODEL = 'openai/gpt-oss-120b'
MAX_CHOICES = 4


# ------------------------------------------------------------------ llamada

def _extract_json(text):
    """Saca el primer objeto JSON de la respuesta, tolerando ``` y texto extra."""
    if not text:
        return None
    text = text.strip()
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text, flags=re.IGNORECASE)
    start, end = text.find('{'), text.rfind('}')
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _chat_json(prompt, max_tokens=1500):
    """
    Pide al modelo una respuesta JSON. Devuelve el diccionario o None si el
    servicio falla o la respuesta no es JSON. El modelo razona antes de
    responder, por eso se limita el esfuerzo de razonamiento y se deja margen
    de tokens: con un tope bajo, el razonamiento consume todo y la respuesta
    llega vacía.
    """
    # Se toma la clase Groq del módulo ai en el momento de la llamada, para
    # que una sola sustitución en las pruebas cubra todo el sistema.
    from apps.appointments import ai as ai_module
    try:
        client = ai_module.Groq(api_key=settings.GROQ_API_KEY)
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{'role': 'user', 'content': prompt}],
            temperature=0.1,
            reasoning_effort='low',
            max_completion_tokens=max_tokens,
        )
        return _extract_json(response.choices[0].message.content)
    except Exception:
        logger.warning('El modelo de lenguaje no respondió; se usa el respaldo.', exc_info=True)
        return None


# -------------------------------------------------------- 1. interpretación

def _int_or_none(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def validate_interpretation(data):
    """
    Valida la respuesta de interpretación. Devuelve
    {'day_offset', 'weekdays', 'from_hour', 'to_hour'} (cada uno puede ser
    None) o None si la respuesta no tiene el formato esperado.
    """
    if not isinstance(data, dict) or not (
        {'offset_dias', 'dias_semana', 'hora_desde', 'hora_hasta'} & data.keys()
    ):
        return None

    offset = data.get('offset_dias')
    offset = offset if offset in (0, 1, 2) and not isinstance(offset, bool) else None

    weekdays = data.get('dias_semana')
    if isinstance(weekdays, list):
        weekdays = sorted({d for d in weekdays if _int_or_none(d, 0, 6) is not None})
        weekdays = weekdays or None
    else:
        weekdays = None

    start = _int_or_none(data.get('hora_desde'), 0, 23)
    end = _int_or_none(data.get('hora_hasta'), 0, 24)
    if start is not None and end is not None and start >= end:
        start = end = None

    return {'day_offset': offset, 'weekdays': weekdays, 'from_hour': start, 'to_hour': end}


def interpret_request(description, today=None):
    """Interpreta con el modelo lo que el cliente escribió. None si no se pudo."""
    if not description or not description.strip():
        return None
    today = today or timezone.localdate()
    prompt = f"""Hoy es {format_date_es(datetime.combine(today, datetime.min.time()), '%A %d de %B de %Y')}.
Un cliente de una barbería escribió cuándo quiere su cita: "{description.strip()}"

Extrae SOLO lo que el cliente dijo. Responde únicamente con un objeto JSON con estos campos:
- "offset_dias": 0 solo si el cliente dice literalmente "hoy", 1 solo si dice "mañana" como día, 2 solo si dice "pasado mañana"; null en cualquier otro caso. Si nombra un día de la semana ("el sábado"), usa "dias_semana" y deja "offset_dias" en null, aunque ese día sea hoy.
- "dias_semana": lista de enteros (0=lunes ... 6=domingo) con los días que acepta, o null si no limita el día.
- "hora_desde": entero de 0 a 23 con la hora más temprana que acepta, o null.
- "hora_hasta": entero de 0 a 24 con la hora más tardía a la que aceptaría terminar, o null.
Reglas: "en la mañana" es de 6 a 12, "en la tarde" de 12 a 18, "en la noche" de 18 a 22. "Después de las 5" es hora_desde 17.
Las horas sin am ni pm entre la 1 y las 7 son de la tarde, porque la barbería no abre de madrugada.
"Mañana" como franja del día ("en la mañana") no es el día siguiente. No inventes restricciones que el cliente no dijo."""
    return validate_interpretation(_chat_json(prompt, max_tokens=900))


# ------------------------------------------------------------- 2. elección

def _slot_label(slot):
    return format_date_es(datetime.strptime(slot, '%Y-%m-%dT%H:%M:%S'), '%A %d de %B, %H:%M')


def validate_choice(data, id_to_slot, max_count=MAX_CHOICES):
    """
    Valida la elección del modelo. Devuelve {'slots', 'message', 'tips'} o
    None. Rechaza identificadores que no estén en la lista enviada, repetidos,
    vacíos o más de `max_count`.
    """
    if not isinstance(data, dict):
        return None
    chosen = data.get('elegidos')
    if not isinstance(chosen, list) or not 1 <= len(chosen) <= max_count:
        return None
    if not all(isinstance(c, str) and c in id_to_slot for c in chosen):
        return None
    if len(set(chosen)) != len(chosen):
        return None
    slots = [id_to_slot[c] for c in chosen]

    def text(key):
        value = data.get(key)
        return value.strip() if isinstance(value, str) else ''

    return {'slots': slots, 'message': text('mensaje'), 'tips': text('consejo')}


def message_is_consistent(message, slots):
    """
    El mensaje no puede nombrar una hora que no esté entre los horarios
    elegidos ni dejar ver los identificadores internos (H1, H2...).
    """
    if re.search(r'\bH\d+\b', message):
        return False
    allowed = {s.split('T')[1][:5] for s in slots}
    mentioned = {f'{int(h):02d}:{m}' for h, m in re.findall(r'\b(\d{1,2}):(\d{2})\b', message)}
    return mentioned <= allowed


TOP_SCORES_ANCHOR = 3


def follows_scores(chosen_slots, candidates, top_n=TOP_SCORES_ANCHOR):
    """
    Cuando el cliente no escribió una petición concreta, el primer horario que
    se le muestra debe estar entre los `top_n` de mayor puntaje del modelo de
    afinidad (con empates incluidos). Sin una petición que lo justifique, el
    modelo de lenguaje no puede dejar de lado lo que se aprendió del historial.
    """
    scores = sorted((c.get('score', 0.0) for c in candidates), reverse=True)
    if not scores or not chosen_slots:
        return True
    threshold = scores[min(top_n, len(scores)) - 1]
    first = next((c for c in candidates if c['slot'] == chosen_slots[0]), None)
    return first is not None and first.get('score', 0.0) >= threshold


def choose_slots(candidates, barber_name, service_name, request_text=None,
                 context=None, profile_summary=None, max_count=MAX_CHOICES,
                 anchor_to_scores=False):
    """
    Pide al modelo que elija y ordene hasta `max_count` horarios entre los
    candidatos. `candidates`: lista de {'slot', 'score', 'adjacent'} ya
    verificados. Devuelve {'slots', 'message', 'tips'} o None.
    Con `anchor_to_scores`, se rechaza la elección si su primer horario no está
    entre los de mayor puntaje (ver `follows_scores`).
    """
    if not candidates:
        return None
    # La lista se presenta de mayor a menor puntaje. El puntaje ya incluye la
    # bonificación por compactar la agenda del barbero, así que no se muestra
    # aparte: una columna extra hacía que el modelo la sobrevalorara.
    candidates = sorted(candidates, key=lambda c: -c.get('score', 0.0))
    ids = {f'H{i + 1}': c['slot'] for i, c in enumerate(candidates)}
    lines = '\n'.join(
        f"H{i + 1} | {_slot_label(c['slot'])} | {c.get('score', 0):.2f}"
        for i, c in enumerate(candidates)
    )
    request = (f'El cliente escribió: "{request_text.strip()}"' if request_text
               else f'El cliente pidió ver opciones para: {context or "los próximos días"}.')
    profile = profile_summary or 'sin historial suficiente'

    prompt = f"""Eres el motor de recomendación de horarios de una barbería. El cliente verá exactamente los horarios que elijas, en el orden que los pongas.

Servicio: {service_name}. Barbero: {barber_name}.
{request}
Hábitos del cliente (calculados de su historial): {profile}.

Horarios libres, ya verificados contra la agenda real, ordenados de mayor a menor puntaje del modelo de afinidad (id | cuándo | puntaje de 0 a 1):
{lines}

Reglas:
- Elige entre 1 y {max_count} horarios, SOLO de esta lista, nombrándolos por su id.
- Ordénalos del más recomendable al menos recomendable.
- El puntaje es la señal principal: resume qué tan probable es que el cliente prefiera ese horario, según su historial y el de otros clientes, y si ayuda a compactar la agenda del barbero. Elige los de mayor puntaje y empieza por el mejor. Solo te apartas de él si lo que el cliente escribió lo exige; si no escribió nada concreto, no te apartes.
- Si los horarios que eliges coinciden con la franja habitual del cliente, dilo en el mensaje.
- Ofrece opciones distintas entre sí, no horarios casi iguales.
- El mensaje (máximo 2 frases) explica brevemente por qué recomiendas esos horarios. Solo puede mencionar horas de los que elegiste y nunca los ids (H1, H2...): el cliente no los ve.
- El consejo es una frase corta y amable, por ejemplo llegar unos minutos antes. No inventes nada sobre lo que hará el barbero.

Responde únicamente con un objeto JSON: {{"elegidos": ["H3", "H1"], "mensaje": "...", "consejo": "..."}}"""

    choice = validate_choice(_chat_json(prompt), ids, max_count)
    if choice and anchor_to_scores and not follows_scores(choice['slots'], candidates):
        return None  # se aparta del historial sin una petición que lo justifique
    if choice and choice['message'] and not message_is_consistent(choice['message'], choice['slots']):
        choice['message'] = ''  # se descarta el mensaje, se conservan los horarios válidos
    return choice
