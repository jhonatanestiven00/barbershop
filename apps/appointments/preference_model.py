"""
Modelo de afinidad horaria: la parte de la recomendación que APRENDE de datos.

Dado un conjunto de horarios libres (ya verificados contra la disponibilidad
real), puntúa cada uno según qué tan probable es que el cliente lo elija. El
modelo se ajusta con las citas reales guardadas en la base de datos: no usa
datos inventados ni parámetros fijados a mano para un cliente concreto.

Componentes
-----------
1. Afinidad personal. Estimación de densidad con núcleo gaussiano (KDE) sobre
   la hora del día de las citas pasadas del cliente, multiplicada por un
   factor de día de la semana suavizado (Laplace). Cada cita pesa menos cuanto
   más antigua es (vida media de 90 días), para seguir los cambios de hábito.
2. Prior poblacional. La misma estimación sobre las citas de los demás
   clientes. Es la señal colaborativa: sirve cuando un cliente tiene poco o
   ningún historial (arranque en frío).
3. Contracción bayesiana. La afinidad final mezcla ambas con el peso
   n / (n + PRIOR_STRENGTH), donde n es el número efectivo de citas del
   cliente: con una sola cita manda sobre todo la población; con muchas, manda
   el cliente. Es el mismo principio de los sistemas de recomendación de
   retroalimentación implícita (Hu et al., 2008).
4. Compactación de la agenda del barbero. Pequeña bonificación a los horarios
   que empiezan donde termina otra cita del barbero o terminan donde empieza
   otra, para no dejar huecos sueltos. Es la parte del modelo que mira por la
   disponibilidad del barbero y no solo por el gusto del cliente.
5. Selección diversa. De los mejor puntuados se toman los primeros evitando
   ofrecer varios horarios casi iguales el mismo día (relevancia marginal
   máxima, Carbonell y Goldstein, 1998).

Si no hay ninguna señal (ni historial propio, ni de la población, ni
adyacencia), el modelo lo reconoce y devuelve None para que quien lo llama use
el muestreo básico por franjas. Nunca inventa disponibilidad: solo ordena los
horarios que recibe.
"""

import math
from collections import defaultdict
from datetime import datetime, timedelta

from django.utils import timezone

from apps.appointments.models import Appointment

BANDWIDTH_HOURS = 1.5       # ancho del núcleo gaussiano sobre la hora del día
HALF_LIFE_DAYS = 90         # una cita pesa la mitad cada 90 días
PRIOR_STRENGTH = 1.0        # citas "virtuales" que aporta la población
AFFINITY_WEIGHT = 0.85
ADJACENCY_WEIGHT = 0.15
MIN_GAP_MINUTES = 90        # separación mínima entre horarios ofrecidos el mismo día
DIVERSITY_PENALTY = 0.5
OBSERVED_STATUSES = ('scheduled', 'completed')
PERSONAL_LIMIT = 500        # citas más recientes del cliente que se leen
POPULATION_LIMIT = 2000     # citas más recientes de los demás clientes que se leen


def _parse(slot):
    return datetime.strptime(slot, '%Y-%m-%dT%H:%M:%S')


def _observations(queryset, now, limit):
    """
    Citas -> lista de (hora del día, día de la semana, peso por antigüedad).
    Solo se leen las `limit` más recientes: con vida media de 90 días las más
    antiguas casi no pesan, y así el costo por solicitud no crece con la base.
    """
    observations = []
    for start in queryset.order_by('-start_datetime').values_list('start_datetime', flat=True)[:limit]:
        local = timezone.localtime(start)
        age_days = max(0.0, (now - start).total_seconds() / 86400)
        weight = 0.5 ** (age_days / HALF_LIFE_DAYS)
        observations.append((local.hour + local.minute / 60, local.weekday(), weight))
    return observations


def _affinity(hour, weekday, observations):
    """Densidad horaria (KDE) por factor de día de la semana, sin normalizar."""
    if not observations:
        return 0.0
    density = sum(
        w * math.exp(-0.5 * ((hour - h) / BANDWIDTH_HOURS) ** 2) for h, _, w in observations
    )
    counts = defaultdict(float)
    for _, d, w in observations:
        counts[d] += w
    weekday_factor = (counts[weekday] + 1) / (max(counts.values()) + 1)
    return density * weekday_factor


def _normalise(values):
    top = max(values) if values else 0.0
    return [v / top for v in values] if top > 0 else [0.0] * len(values)


def _adjacency(slots, barber, duration_minutes):
    """1 si el horario queda pegado a otra cita agendada del barbero; 0 si no."""
    dates = {_parse(s).date() for s in slots}
    busy = defaultdict(list)
    for appt in Appointment.objects.filter(
        barber=barber, status='scheduled', start_datetime__date__in=dates
    ):
        start = timezone.localtime(appt.start_datetime).replace(tzinfo=None)
        end = timezone.localtime(appt.end_datetime).replace(tzinfo=None)
        busy[start.date()].append((start, end))

    tolerance = timedelta(minutes=1)
    result = []
    for slot in slots:
        start = _parse(slot)
        end = start + timedelta(minutes=duration_minutes)
        touching = any(
            abs(start - b_end) <= tolerance or abs(end - b_start) <= tolerance
            for b_start, b_end in busy.get(start.date(), [])
        )
        result.append(1.0 if touching else 0.0)
    return result


def rank_slots(slots, client, barber, duration_minutes, now=None):
    """
    Puntúa los horarios libres. Devuelve una lista de diccionarios
    {'slot', 'score', 'personal', 'population', 'adjacent'} ordenada de mayor a
    menor puntaje, o None si el modelo no tiene ninguna señal con que ordenar.
    """
    if not slots:
        return None
    now = now or timezone.now()

    personal_obs, population_obs = [], []
    if client is not None:
        personal_obs = _observations(
            Appointment.objects.filter(client=client, status__in=OBSERVED_STATUSES), now, PERSONAL_LIMIT)
        population_obs = _observations(
            Appointment.objects.filter(status__in=OBSERVED_STATUSES).exclude(client=client), now, POPULATION_LIMIT)
    else:
        population_obs = _observations(
            Appointment.objects.filter(status__in=OBSERVED_STATUSES), now, POPULATION_LIMIT)

    parsed = [_parse(s) for s in slots]
    hours = [p.hour + p.minute / 60 for p in parsed]
    weekdays = [p.weekday() for p in parsed]

    personal = _normalise([_affinity(h, d, personal_obs) for h, d in zip(hours, weekdays)])
    population = _normalise([_affinity(h, d, population_obs) for h, d in zip(hours, weekdays)])
    adjacent = _adjacency(slots, barber, duration_minutes)

    n_effective = sum(w for _, _, w in personal_obs)
    personal_weight = n_effective / (n_effective + PRIOR_STRENGTH) if personal_obs else 0.0

    ranked = []
    for i, slot in enumerate(slots):
        affinity = personal_weight * personal[i] + (1 - personal_weight) * population[i]
        score = AFFINITY_WEIGHT * affinity + ADJACENCY_WEIGHT * adjacent[i]
        ranked.append({
            'slot': slot,
            'score': round(score, 4),
            'personal': round(personal[i], 3),
            'population': round(population[i], 3),
            'adjacent': bool(adjacent[i]),
        })

    scores = {r['score'] for r in ranked}
    if len(scores) == 1:
        return None  # sin señal: todos los horarios puntúan igual
    ranked.sort(key=lambda r: (-r['score'], r['slot']))
    return ranked


def select_diverse(ranked, max_count=4):
    """
    Toma los mejor puntuados evitando horarios casi iguales el mismo día
    (relevancia marginal máxima). Devuelve los horarios, el mejor primero.
    """
    pool = list(ranked)
    picked = []

    def penalty(item):
        start = _parse(item['slot'])
        near = any(
            _parse(p['slot']).date() == start.date()
            and abs((_parse(p['slot']) - start).total_seconds()) < MIN_GAP_MINUTES * 60
            for p in picked
        )
        return DIVERSITY_PENALTY if near else 0.0

    while pool and len(picked) < max_count:
        # A igual puntaje se prefiere el horario más temprano.
        best = max(pool, key=lambda it: (it['score'] - penalty(it), [-ord(c) for c in it['slot']]))
        picked.append(best)
        pool.remove(best)
    return picked
