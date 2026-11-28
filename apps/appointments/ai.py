from groq import Groq
from django.conf import settings
from django.utils import timezone
from datetime import datetime, timedelta
from apps.accounts.models import User
from apps.services.models import Service
from apps.schedules.models import Schedule
from apps.appointments.models import Appointment
from apps.appointments.utils import (
    get_available_slots,
    client_day_is_full,
    slot_is_bookable,
)
from apps.appointments.date_utils import format_date_es
from apps.appointments import llm_planner, preference_model
import json
import re


_MORNING_PHRASES = (
    'en la mañana', 'por la mañana', 'de la mañana', 'en la manana',
    'por la manana', 'de la manana', 'temprano',
)


def parse_day_preference(description: str) -> list:
    """
    Detecta preferencia de día en la descripción del cliente.
    Retorna lista de días de la semana (0=lunes, 6=domingo).
    Entiende "hoy", "mañana" (el día siguiente, no la franja) y
    "pasado mañana", además de los nombres de los días.
    """
    description = description.lower()
    today = timezone.localdate()

    day_map = {
        'lunes': [0], 'martes': [1], 'miércoles': [2], 'miercoles': [2],
        'jueves': [3], 'viernes': [4], 'sábado': [5], 'sabado': [5],
        'domingo': [6], 'fin de semana': [5, 6], 'entre semana': [0, 1, 2, 3, 4]
    }
    for key, days in day_map.items():
        if key in description:
            return days

    if 'pasado mañana' in description or 'pasado manana' in description:
        return [(today + timedelta(days=2)).weekday()]

    # "mañana" también es una franja del día ("en la mañana"): solo se
    # toma como el día siguiente cuando no se usa en ese sentido.
    cleaned = description
    for phrase in _MORNING_PHRASES:
        cleaned = cleaned.replace(phrase, ' ')
    if 'mañana' in cleaned or 'manana' in cleaned:
        return [(today + timedelta(days=1)).weekday()]
    if 'hoy' in cleaned.split() or 'hoy,' in cleaned or 'hoy.' in cleaned:
        return [today.weekday()]

    return list(range(7))


def parse_day_offset(description: str):
    """0 = hoy, 1 = mañana, 2 = pasado mañana; None si no menciona un
    día relativo (en ese caso se busca en los próximos días)."""
    description = description.lower()
    if 'pasado mañana' in description or 'pasado manana' in description:
        return 2
    cleaned = description
    for phrase in _MORNING_PHRASES:
        cleaned = cleaned.replace(phrase, ' ')
    if 'mañana' in cleaned or 'manana' in cleaned:
        return 1
    if re.search(r'hoy', cleaned):
        return 0
    return None


_HOUR_RE = re.compile(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?')


def _to_24h(hour: int, suffix) -> int:
    """Convierte una hora dicha en lenguaje natural a formato 24 h.
    Sin am/pm, las horas 1-7 se asumen de la tarde (la barbería no abre
    de madrugada)."""
    if suffix:
        pm = suffix.startswith('p')
        if pm and hour < 12:
            return hour + 12
        if not pm and hour == 12:
            return 0
        return hour
    return hour + 12 if 1 <= hour <= 7 else hour


def _hours_in(text: str) -> list:
    return [
        _to_24h(int(m.group(1)), m.group(3))
        for m in _HOUR_RE.finditer(text)
        if 1 <= int(m.group(1)) <= 24
    ]


def parse_time_preference(description: str) -> tuple:
    """
    Detecta preferencia de hora en la descripción.
    Retorna (hora_inicio, hora_fin). Entiende horas concretas
    ("después de las 5pm", "antes de las 12", "entre las 2 y las 4",
    "a las 3") y franjas ("en la mañana", "tarde", "noche").
    """
    description = description.lower()

    after = re.search(r'(?:después|despues|luego|a partir) de(?:l| las| la)?\s+(.*)', description)
    if after:
        hours = _hours_in(after.group(1))
        if hours:
            return (hours[0], 22)

    before = re.search(r'antes de(?:l| las| la)?\s+(.*)', description)
    if before:
        hours = _hours_in(before.group(1))
        if hours:
            return (8, hours[0])

    between = re.search(r'entre(?: las| la)?\s+(.*)', description)
    if between:
        hours = _hours_in(between.group(1))
        if len(hours) >= 2:
            return (hours[0], hours[1])

    exact = re.search(r'a las\s+(.*)', description)
    if exact:
        hours = _hours_in(exact.group(1))
        if hours:
            return (hours[0], hours[0] + 2)

    if any(p in description for p in _MORNING_PHRASES):
        return (8, 12)
    if 'tarde' in description:
        return (12, 18)
    if 'noche' in description:
        return (18, 22)
    return (8, 18)


def get_available_slots_for_barber(barber, service, preferred_days, time_range, limit=3, client=None, day_offset=None):
    """
    Busca slots disponibles para un barbero específico
    dentro de los próximos 7 días.
    """
    now = timezone.now()
    slots = []
    # Si el cliente pidió un día relativo (hoy / mañana / pasado mañana)
    # se busca solo en ese día, no en la semana siguiente.
    days_checked = day_offset or 0
    max_days = day_offset + 1 if day_offset is not None else 14

    while len(slots) < limit and days_checked < max_days:
        check_date = timezone.localdate() + timedelta(days=days_checked)
        day_of_week = check_date.weekday()

        if day_of_week not in preferred_days or client_day_is_full(client, check_date):
            days_checked += 1
            continue

        try:
            schedule = Schedule.objects.get(
                barber=barber,
                day=day_of_week,
                is_active=True
            )
        except Schedule.DoesNotExist:
            days_checked += 1
            continue

        start_hour, end_hour = time_range
        current = datetime.combine(check_date, schedule.start_time)
        end = datetime.combine(check_date, schedule.end_time)
        duration = timedelta(minutes=service.duration)

        # Ajustar al rango de preferencia horaria
        if current.hour < start_hour:
            current = current.replace(hour=start_hour, minute=0)
        if end.hour > end_hour:
            end = end.replace(hour=end_hour, minute=0)

        while current + duration <= end and len(slots) < limit:
            slot_start = timezone.make_aware(current)
            slot_end = slot_start + duration

            # Solo horarios agendables (anticipación y citas del cliente)
            if not slot_is_bookable(slot_start, slot_end, client):
                current += timedelta(minutes=30)
                continue

            # Verificar conflictos
            conflict = Appointment.objects.filter(
                barber=barber,
                status='scheduled',
                start_datetime__lt=slot_end,
                end_datetime__gt=slot_start
            ).exists()

            if not conflict:
                slots.append(slot_start.strftime('%Y-%m-%dT%H:%M:%S'))

            current += timedelta(minutes=30)

        days_checked += 1

    return slots


def get_smart_appointment_recommendation(description: str) -> dict:
    """
    Recibe descripción del cliente y recomienda
    servicio, barbero y horarios disponibles.
    """
    # Obtener catálogo de servicios
    services = Service.objects.filter(is_active=True).select_related('category')
    catalog = "\n".join([
        f"- ID:{s.id} {s.name} (Categoría: {s.category.name}, "
        f"Duración: {s.duration} min, Precio: ${s.price})"
        for s in services
    ])

    # Obtener barberos disponibles
    barbers = User.objects.filter(role='barber')
    barbers_text = "\n".join([
        f"- ID:{b.id} {b.get_full_name() or b.username}"
        for b in barbers
    ])

    prompt = f"""Eres un asistente inteligente de una barbería. 
Analiza la descripción del cliente y recomienda el servicio y barbero más adecuados.

Servicios disponibles:
{catalog}

Barberos disponibles:
{barbers_text}

Descripción del cliente: "{description}"

Responde SOLO en formato JSON con esta estructura exacta:
{{
    "service_id": <id del servicio recomendado>,
    "service_name": "<nombre exacto del servicio>",
    "barber_id": <id del barbero recomendado>,
    "reason": "<explicación de por qué este servicio y barbero son ideales>",
    "tips": "<consejo útil para el cliente>"
}}

No agregues texto fuera del JSON."""

    client = Groq(api_key=settings.GROQ_API_KEY)
    response = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=500
    )

    content = response.choices[0].message.content.strip()
    result = json.loads(content)

    # Obtener datos reales del servicio y barbero
    service = Service.objects.select_related('category').get(
        id=result['service_id'], is_active=True
    )
    barber = User.objects.get(id=result['barber_id'], role='barber')

    # Detectar preferencias de día y hora
    preferred_days = parse_day_preference(description)
    time_range = parse_time_preference(description)

    # Buscar slots disponibles
    slots = get_available_slots_for_barber(
        barber, service, preferred_days, time_range, limit=3
    )

    # Verificar si hay slots disponibles
    if not slots:
        # Intentar con todos los días sin preferencia
        slots_fallback = get_available_slots_for_barber(
            barber, service, list(range(7)), (8, 18), limit=3
        )

        if not slots_fallback:
            return {
                "service": {
                    "id": service.id,
                    "name": service.name,
                    "category": service.category.name,
                    "duration": service.duration,
                    "price": str(service.price),
                    "image_url": service.image_url,
                },
                "barber": {
                    "id": barber.id,
                    "name": barber.get_full_name() or barber.username,
                    "image_url": barber.image_url,
                },
                "suggested_slots": [],
                "available": False,
                "message": (
                    f"Lo sentimos, {barber.get_full_name() or barber.username} "
                    f"no tiene disponibilidad en los próximos 14 días. "
                    f"Te recomendamos intentar con otro barbero o consultar "
                    f"la disponibilidad directamente en /api/appointments/availability/."
                ),
                "reason": result['reason'],
                "tips": result['tips'],
            }

        # Hay slots pero no en el horario preferido
        return {
            "service": {
                "id": service.id,
                "name": service.name,
                "category": service.category.name,
                "duration": service.duration,
                "price": str(service.price),
                "image_url": service.image_url,
            },
            "barber": {
                "id": barber.id,
                "name": barber.get_full_name() or barber.username,
                "image_url": barber.image_url,
            },
            "suggested_slots": slots_fallback,
            "available": True,
            "message": (
                f"No hay disponibilidad en el horario que prefieres, "
                f"pero encontramos {len(slots_fallback)} horario(s) alternativo(s) "
                f"para {service.name} con {barber.get_full_name() or barber.username}."
            ),
            "reason": result['reason'],
            "tips": result['tips'],
        }

    return {
        "service": {
            "id": service.id,
            "name": service.name,
            "category": service.category.name,
            "duration": service.duration,
            "price": str(service.price),
            "image_url": service.image_url,
        },
        "barber": {
            "id": barber.id,
            "name": barber.get_full_name() or barber.username,
            "image_url": barber.image_url,
        },
        "suggested_slots": slots,
        "available": True,
        "message": (
            f"Encontramos {len(slots)} horario(s) disponible(s) "
            f"para {service.name} con {barber.get_full_name() or barber.username}."
        ),
        "reason": result['reason'],
        "tips": result['tips'],
    }


# ==========================================================
# Gestión de citas: sugerencia de HORARIOS para un barbero y
# servicio que el cliente ya eligió (no vuelve a decidir qué
# corte pedir). La disponibilidad SIEMPRE se calcula de forma
# determinista contra la base de datos; la IA solo redacta el
# mensaje y el tip para el cliente.
# ==========================================================

def _slots_for_date(barber, service, date, min_advance_hours=0, client=None):
    """Convierte los slots de una fecha puntual a strings ISO,
    filtrando los que no cumplen la anticipación mínima."""
    now = timezone.now()
    result = []

    for slot in get_available_slots(barber, date, service, client=client):
        hour, minute = map(int, slot['start'].split(':'))
        start_dt = timezone.make_aware(
            datetime.combine(date, datetime.min.time()).replace(hour=hour, minute=minute)
        )
        if min_advance_hours and start_dt < now + timedelta(hours=min_advance_hours):
            continue
        result.append(start_dt.strftime('%Y-%m-%dT%H:%M:%S'))

    return result


def day_status(barber, service, date, today=None, client=None):
    """
    Estado de un día para el calendario del cliente:
    - 'closed': el barbero no trabaja ese día (sin horario configurado).
    - 'available': trabaja y le queda al menos un horario libre.
    - 'full': trabaja pero no le queda ningún horario libre ese día
      (ya sea por citas ya tomadas o porque el día ya casi termina).
    """
    if today is None:
        today = timezone.localdate()

    has_schedule = Schedule.objects.filter(
        barber=barber, day=date.weekday(), is_active=True
    ).exists()
    if not has_schedule:
        return 'closed'

    min_advance_hours = 1 if date == today else 0
    slots = _slots_for_date(
        barber, service, date, min_advance_hours=min_advance_hours, client=client
    )
    return 'available' if slots else 'full'


def month_availability(barber, service, year, month, client=None):
    """
    Estado de cada día del mes (desde hoy en adelante, hasta 30 días)
    para pintar el calendario. Los días pasados o fuera del rango
    permitido para agendar simplemente no se incluyen.
    """
    import calendar as calendar_module

    today = timezone.localdate()
    max_date = today + timedelta(days=30)
    _, days_in_month = calendar_module.monthrange(year, month)

    days = {}
    for day in range(1, days_in_month + 1):
        date = datetime(year, month, day).date()
        if date < today or date > max_date:
            continue
        days[date.isoformat()] = day_status(barber, service, date, today, client=client)

    return days


def _band_of_slot(slot):
    hour = int(slot.split('T')[1][:2])
    return "mañana" if hour < 12 else ("tarde" if hour < 17 else "noche")


def _describe_slots_with_ai(barber, service, slots, context, personalization_note=None, preferred_band=None):
    """Le pide al modelo SOLO redactar un mensaje amigable con los
    horarios ya calculados; nunca decide disponibilidad.

    `personalization_note`: dato ya verificado del perfil de preferencias
    del cliente (ver apps/appointments/preferences.py), que la IA puede
    mencionar en el mensaje para que la personalización sea explícita y
    no un ordenamiento silencioso que el cliente nunca nota (Tintarev &
    Masthoff, 2015, sobre transparencia en recomendaciones). La IA solo
    puede repetir este hecho, nunca inventar uno nuevo.
    """
    barber_name = barber.get_full_name() or barber.username

    slots_text = ", ".join(
        format_date_es(datetime.strptime(s, '%Y-%m-%dT%H:%M:%S'), '%A %d de %B a las %H:%M')
        for s in slots
    ) if slots else "ninguno"

    personalization_line = (
        f'\nDato real sobre este cliente (puedes mencionarlo brevemente si es natural, '
        f'nunca inventes otro): {personalization_note}.'
        if personalization_note else ""
    )

    prompt = f"""Eres el asistente de agendamiento de una barbería.
El cliente ya eligió el servicio "{service.name}" con el barbero {barber_name}.
Está buscando disponibilidad para: {context}.
Horarios disponibles encontrados: {slots_text}.{personalization_line}

Responde SOLO en formato JSON con esta estructura exacta:
{{
    "message": "<mensaje breve y amigable resumiendo lo que encontraste, máximo 2 frases>",
    "tips": "<un consejo corto y amigable, como sugerir llegar unos minutos antes de la cita. No inventes razones sobre lo que hará el barbero (como "preparar todo"); solo invita a llegar con anticipación de forma simple>"
}}

Si no hay horarios disponibles, el mensaje debe explicarlo con amabilidad y
sugerir intentar otro día o con otro barbero. No agregues texto fuera del JSON."""

    try:
        client = Groq(api_key=settings.GROQ_API_KEY)
        response = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.6,
            max_tokens=200,
        )
        content = response.choices[0].message.content.strip()
        result = json.loads(content)
        return result.get("message", ""), result.get("tips", "")
    except Exception:
        # Si la IA falla, la funcionalidad sigue funcionando con un
        # mensaje genérico: la disponibilidad ya se calculó antes.
        return _fallback_slot_message(barber_name, service, slots, preferred_band)


def _fallback_slot_message(barber_name, service, slots, preferred_band=None):
    """Mensaje y consejo predefinidos, para cuando el modelo de lenguaje no responde."""
    if slots:
        note = (
            f" Te mostramos primero los de la {preferred_band}, "
            f"la franja que sueles elegir."
            if preferred_band and any(_band_of_slot(s) == preferred_band for s in slots)
            else ""
        )
        return (
            f"Encontramos {len(slots)} horario(s) disponible(s) para "
            f"{service.name} con {barber_name}.{note}",
            "Intenta llegar unos minutos antes de tu cita.",
        )
    return (
        f"No encontramos disponibilidad para {service.name} con "
        f"{barber_name} en ese rango. Intenta con otra fecha.",
        "Prueba consultando otro día u otro barbero disponible.",
    )


def _diversify_slots(slots, max_count=4, preferred_band=None):
    """
    De una lista de horarios disponibles (ordenada), elige una muestra
    repartida entre mañana / tarde / tarde-noche, en vez de varios
    horarios seguidos del mismo bloque (ej: 4 opciones todas a las
    6:00, 6:30, 7:00, 7:30).

    `preferred_band` (opcional): 'mañana' | 'tarde' | 'noche', tomado del
    perfil de preferencias del cliente (preferences.py). Cuando se pasa y
    hay horarios en ese bloque:
      - el bloque preferido recibe hasta dos de los horarios de la muestra
        (los demás bloques, uno cada uno), y
      - la lista se devuelve con los horarios del bloque preferido primero
        y luego el resto en orden cronológico.
    Sin perfil, la muestra se devuelve en orden cronológico, como antes.
    Sigue siendo un cálculo determinista sobre disponibilidad real: la
    preferencia solo cambia cuáles horarios se muestran y en qué orden,
    nunca inventa disponibilidad.
    """
    def hour_of(slot):
        return int(slot.split('T')[1][:2])

    def band_of(slot):
        h = hour_of(slot)
        return "mañana" if h < 12 else ("tarde" if h < 17 else "noche")

    def preferred_first(picked):
        if not preferred_band:
            return sorted(picked)
        return sorted(picked, key=lambda s: (band_of(s) != preferred_band, s))

    if len(slots) <= max_count:
        return preferred_first(slots)

    segments = {
        "mañana": [s for s in slots if band_of(s) == "mañana"],
        "tarde": [s for s in slots if band_of(s) == "tarde"],
        "noche": [s for s in slots if band_of(s) == "noche"],
    }

    picked = []
    if preferred_band in segments and segments[preferred_band]:
        segment = segments[preferred_band]
        # Dos horarios repartidos dentro del bloque preferido (a un tercio
        # y a dos tercios), para no ofrecer dos horas seguidas.
        for pos in (len(segment) // 3, (2 * len(segment)) // 3):
            if segment[pos] not in picked and len(picked) < 2:
                picked.append(segment[pos])
        order = [b for b in segments if b != preferred_band]
    else:
        order = list(segments.keys())

    for band in order:
        segment = segments[band]
        if segment and len(picked) < max_count:
            picked.append(segment[len(segment) // 2])

    remaining = [s for s in slots if s not in picked]
    while len(picked) < max_count and remaining:
        picked.append(remaining.pop(len(remaining) // 2))

    return preferred_first(picked)


def suggest_slots_for_selection(barber, service, when, description=None, client=None):
    """
    Sugiere horarios para un barbero y servicio ya elegidos.
    `when`: 'hoy' | 'manana' | 'fin_de_semana' | 'custom'
    `description`: texto libre del cliente, solo se usa si when='custom'.
    `client`: usuario que está agendando (opcional). Si se pasa y tiene
    suficiente historial, su perfil de preferencias (preferences.py)
    prioriza el bloque horario que suele elegir y se lo mencionamos en
    el mensaje, cerrando el ciclo "perfil personalizado -> IA".
    """
    today = timezone.localdate()
    MAX_SLOTS = 4
    CANDIDATE_POOL = 12  # horarios que se le presentan al modelo de lenguaje

    preferred_band = None
    personalization_note = None
    profile_summary = None
    if client is not None:
        from apps.appointments.preferences import get_client_preferences

        profile = get_client_preferences(client)
        if profile["has_enough_data"]:
            preferred_band = profile["preferred_time_band"]
            if preferred_band:
                personalization_note = (
                    f"Este cliente suele preferir citas en la {preferred_band}"
                )
            parts = [f"{profile['total_appointments']} citas previas"]
            if preferred_band:
                parts.append(f"franja habitual: {preferred_band}")
            if profile["favorite_service"]:
                parts.append(f"servicio habitual: {profile['favorite_service']['name']}")
            if profile["favorite_barber"]:
                parts.append(f"barbero habitual: {profile['favorite_barber']['name']}")
            profile_summary = "; ".join(parts)

    if when == 'hoy':
        raw_slots = _slots_for_date(barber, service, today, min_advance_hours=1, client=client)
        context = "hoy"
    elif when == 'manana':
        raw_slots = _slots_for_date(barber, service, today + timedelta(days=1), client=client)
        context = "mañana"
    elif when == 'fin_de_semana':
        raw_slots = []
        days_found = 0
        for offset in range(0, 8):
            check_date = today + timedelta(days=offset)
            if check_date.weekday() in (5, 6):  # sábado, domingo
                raw_slots += _slots_for_date(
                    barber, service, check_date,
                    min_advance_hours=1 if check_date == today else 0,
                    client=client,
                )
                days_found += 1
            if days_found >= 2:
                break
        context = "el próximo fin de semana"
    else:
        # El modelo de lenguaje interpreta lo que el cliente escribió; las
        # reglas de texto quedan como respaldo si no responde o responde mal.
        interpreted = llm_planner.interpret_request(description)
        if interpreted:
            interpreted_by = 'ia'
            day_offset = interpreted['day_offset']
            # Un día relativo ya fija la fecha; si no hay, se usan los días
            # de la semana que el cliente aceptó (o todos).
            preferred_days = (
                list(range(7)) if day_offset is not None
                else (interpreted['weekdays'] or list(range(7)))
            )
            time_range = (
                interpreted['from_hour'] if interpreted['from_hour'] is not None else 8,
                interpreted['to_hour'] if interpreted['to_hour'] is not None else 22,
            )
        else:
            interpreted_by = 'reglas'
            preferred_days = parse_day_preference(description or "")
            time_range = parse_time_preference(description or "")
            day_offset = parse_day_offset(description or "")
        raw_slots = get_available_slots_for_barber(
            barber, service, preferred_days, time_range, limit=24, client=client,
            day_offset=day_offset,
        )
        context = description or "el horario que prefieres"

    barber_name = barber.get_full_name() or barber.username

    # Capa 1 (aprende del historial): puntúa cada horario libre. Sin ninguna
    # señal devuelve None y se usa el muestreo básico por franjas.
    scored = preference_model.rank_slots(raw_slots, client, barber, service.duration)
    if scored:
        model_slots = [p['slot'] for p in preference_model.select_diverse(scored, MAX_SLOTS)]
        candidates = preference_model.select_diverse(scored, CANDIDATE_POOL)
        decided_by = 'modelo'
    else:
        model_slots = _diversify_slots(raw_slots, MAX_SLOTS, preferred_band=preferred_band)
        candidates = [
            {'slot': s, 'score': 0.0, 'adjacent': False}
            for s in _diversify_slots(raw_slots, CANDIDATE_POOL, preferred_band=preferred_band)
        ]
        decided_by = 'basico'

    # Capa 2 (el modelo de lenguaje decide): elige y ordena entre los horarios
    # ya verificados. Si no responde o responde algo inválido, mandan los
    # horarios del modelo de afinidad.
    choice = llm_planner.choose_slots(
        candidates, barber_name, service.name,
        request_text=description if when == 'custom' else None,
        context=context, profile_summary=profile_summary, max_count=MAX_SLOTS,
        # Sin una petición escrita que lo justifique, el modelo de lenguaje no
        # puede dejar de lado lo que se aprendió del historial.
        anchor_to_scores=(when != 'custom'),
    )
    if choice:
        slots = choice['slots']
        decided_by = 'ia'
        message, tips = choice['message'], choice['tips']
    else:
        slots = model_slots
        message, tips = '', ''

    fallback_message, fallback_tips = _fallback_slot_message(
        barber_name, service, slots, preferred_band)
    message = message or fallback_message
    tips = tips or fallback_tips

    return {
        "decided_by": decided_by,
        "interpreted_by": interpreted_by if when == 'custom' else None,
        "barber": {
            "id": barber.id,
            "name": barber.get_full_name() or barber.username,
        },
        "service": {
            "id": service.id,
            "name": service.name,
            "price": str(service.price),
            "duration": service.duration,
        },
        "personalized": personalization_note is not None,
        "suggested_slots": slots,
        "available": len(slots) > 0,
        "message": message,
        "tips": tips,
    }