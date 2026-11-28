"""
Notificaciones automáticas de citas (Objetivo específico 2: "recordatorios
automáticos"; Objetivo específico 3: "sistema de reservas y notificaciones").

Mismo principio de diseño que el resto del proyecto: el envío es un efecto
secundario simple y determinista (nada de IA aquí), y una falla al enviar
el correo NUNCA debe tumbar la creación de la cita — el agendamiento ya
quedó guardado en la base de datos antes de que esto se ejecute.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import F
from django.utils import timezone

from apps.appointments.date_utils import format_date_es
from apps.appointments.models import Appointment

logger = logging.getLogger(__name__)

# HU-07: el recordatorio se envía cuando faltan 24 horas o menos para la cita.
REMINDER_HOURS_BEFORE = 24


def _deliver(appointment, subject, message, label) -> bool:
    """
    Envía un correo al cliente de la cita. Devuelve True/False según si se
    pudo enviar, pero nunca lanza una excepción hacia quien la llama.
    """
    client = appointment.client
    if not client.email:
        # Hay clientes que se registran solo con teléfono; no es un error.
        return False

    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[client.email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception('No se pudo enviar el correo de %s de la cita %s', label, appointment.id)
        return False


def _details(appointment) -> dict:
    """Datos de la cita ya formateados para el cuerpo de los correos."""
    local_start = timezone.localtime(appointment.start_datetime)
    client = appointment.client
    return {
        'cliente': client.first_name or client.email,
        'servicio': appointment.service.name,
        'barbero': appointment.barber.get_full_name() or appointment.barber.username,
        'fecha': format_date_es(local_start, '%A %d de %B de %Y').capitalize(),
        'hora': local_start.strftime('%H:%M'),
        'precio': appointment.service.price,
    }


def send_appointment_confirmation_email(appointment) -> bool:
    """Confirma al cliente su cita recién agendada."""
    d = _details(appointment)
    message = (
        f"Hola {d['cliente']},\n\n"
        f"Tu cita quedó agendada con estos detalles:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n"
        f"  Precio: ${d['precio']}\n\n"
        f"Te recomendamos llegar unos minutos antes de tu cita.\n\n"
        f"— Barbería Cali"
    )
    return _deliver(appointment, 'Tu cita en Barbería Cali está confirmada', message, 'confirmación')


def send_appointment_cancellation_email(appointment) -> bool:
    """Avisa al cliente que su cita fue cancelada (por él mismo o por el barbero)."""
    d = _details(appointment)
    if appointment.status == Appointment.Status.CANCELLED_BY_BARBER:
        motivo = (
            f"Lamentamos informarte que {d['barbero']} canceló tu cita. "
            f"Puedes agendar un nuevo horario cuando quieras."
        )
    else:
        motivo = "Confirmamos que cancelaste tu cita. Cuando quieras puedes agendar una nueva."
    message = (
        f"Hola {d['cliente']},\n\n"
        f"{motivo}\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n\n"
        f"— Barbería Cali"
    )
    return _deliver(appointment, 'Tu cita en Barbería Cali fue cancelada', message, 'cancelación')


def send_appointment_rescheduled_email(appointment, previous_start) -> bool:
    """Avisa al cliente que su cita cambió de fecha u hora (HU-04)."""
    d = _details(appointment)
    antes = timezone.localtime(previous_start)
    message = (
        f"Hola {d['cliente']},\n\n"
        f"Tu cita fue reprogramada. Estos son los nuevos detalles:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Nueva fecha: {d['fecha']}\n"
        f"  Nueva hora: {d['hora']}\n\n"
        f"Horario anterior: {format_date_es(antes, '%A %d de %B de %Y').capitalize()} a las {antes.strftime('%H:%M')}.\n\n"
        f"— Barbería Cali"
    )
    return _deliver(appointment, 'Tu cita en Barbería Cali fue reprogramada', message, 'reprogramación')


def send_appointment_reminder_email(appointment) -> bool:
    """Recuerda al cliente que su cita es dentro de las próximas 24 horas."""
    d = _details(appointment)
    message = (
        f"Hola {d['cliente']},\n\n"
        f"Te recordamos que tienes una cita en las próximas {REMINDER_HOURS_BEFORE} horas:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n\n"
        f"Si no puedes asistir, cancélala desde la aplicación para liberar el horario.\n\n"
        f"— Barbería Cali"
    )
    return _deliver(appointment, 'Recordatorio: tu cita en Barbería Cali', message, 'recordatorio')


def send_due_reminders(now=None, hours_before=REMINDER_HOURS_BEFORE) -> int:
    """
    Envía el recordatorio de las citas agendadas que empiezan dentro de las
    próximas `hours_before` horas y que aún no lo recibieron. Devuelve cuántos
    correos se enviaron.

    Pensada para ejecutarse de forma periódica (por ejemplo cada hora con
    `python manage.py send_appointment_reminders`). Es idempotente: cada cita
    se marca con `reminder_sent_at` solo cuando el correo sí salió, así que
    una falla se reintenta en la siguiente ejecución y nunca se envía dos veces.

    Se omiten las citas agendadas con menos de `hours_before` horas de
    anticipación: el cliente acaba de recibir la confirmación.
    """
    now = now or timezone.now()
    limit = timedelta(hours=hours_before)
    due = (
        Appointment.objects
        .filter(
            status=Appointment.Status.SCHEDULED,
            reminder_sent_at__isnull=True,
            start_datetime__gt=now,
            start_datetime__lte=now + limit,
            created_at__lt=F('start_datetime') - limit,
            client__email__isnull=False,
        )
        .exclude(client__email='')
        .select_related('client', 'barber', 'service')
    )

    sent = 0
    for appointment in due:
        if send_appointment_reminder_email(appointment):
            Appointment.objects.filter(pk=appointment.pk).update(reminder_sent_at=timezone.now())
            sent += 1
    return sent
