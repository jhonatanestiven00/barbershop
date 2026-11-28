from datetime import datetime, timedelta
from django.utils import timezone
from apps.schedules.models import Schedule
from apps.appointments.models import Appointment


MIN_ADVANCE_HOURS = 1
MAX_ADVANCE_DAYS = 30
MAX_CLIENT_APPOINTMENTS_PER_DAY = 2


def client_day_is_full(client, date):
    """El cliente ya alcanzó el máximo de citas agendadas ese día."""
    if client is None:
        return False
    return Appointment.objects.filter(
        client=client, status='scheduled', start_datetime__date=date
    ).count() >= MAX_CLIENT_APPOINTMENTS_PER_DAY


def client_has_conflict(client, slot_start, slot_end):
    """El cliente ya tiene otra cita agendada que se cruza con ese horario."""
    if client is None:
        return False
    return Appointment.objects.filter(
        client=client, status='scheduled',
        start_datetime__lt=slot_end, end_datetime__gt=slot_start,
    ).exists()


def slot_is_bookable(slot_start, slot_end, client=None, now=None):
    """
    Reglas de tiempo y de cliente que el backend aplicaría al agendar.
    Se usan al LISTAR horarios para que el usuario nunca vea como
    disponible un horario que luego sería rechazado.
    """
    now = now or timezone.now()
    if slot_start < now + timedelta(hours=MIN_ADVANCE_HOURS):
        return False
    if slot_start > now + timedelta(days=MAX_ADVANCE_DAYS):
        return False
    return not client_has_conflict(client, slot_start, slot_end)


def get_available_slots(barber, date, service, client=None):
    """
    Retorna lista de horarios disponibles para un barbero
    en una fecha específica dado un servicio. Solo incluye horarios
    realmente agendables: con anticipación suficiente, dentro de los
    30 días permitidos y, si se indica `client`, sin cruzarse con sus
    otras citas ni superar su límite diario.
    """
    if client_day_is_full(client, date):
        return []

    # Obtener el día de la semana (0=lunes, 6=domingo)
    day_of_week = date.weekday()

    # Verificar si el barbero trabaja ese día
    try:
        schedule = Schedule.objects.get(
            barber=barber,
            day=day_of_week,
            is_active=True
        )
    except Schedule.DoesNotExist:
        return []

    # Generar slots cada 30 minutos dentro del horario del barbero
    slots = []
    current = datetime.combine(date, schedule.start_time)
    end = datetime.combine(date, schedule.end_time)
    duration = timedelta(minutes=service.duration)

    while current + duration <= end:
        slot_start = timezone.make_aware(current)
        slot_end = slot_start + duration

        # Verificar que no haya cita en ese slot
        conflict = Appointment.objects.filter(
            barber=barber,
            status='scheduled',
            start_datetime__lt=slot_end,
            end_datetime__gt=slot_start
        ).exists()

        if not conflict and slot_is_bookable(slot_start, slot_end, client):
            slots.append({
                'start': slot_start.strftime('%H:%M'),
                'end': slot_end.strftime('%H:%M'),
            })

        current += timedelta(minutes=30)

    return slots