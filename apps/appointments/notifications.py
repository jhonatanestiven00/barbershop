"""
Notificaciones automáticas de citas (Objetivo específico 2: "recordatorios
automáticos"; Objetivo específico 3: "sistema de reservas y notificaciones").

Mismo principio de diseño que el resto del proyecto: el envío es un efecto
secundario simple y determinista (nada de IA aquí), y una falla al enviar
el correo NUNCA debe tumbar la creación de la cita — el agendamiento ya
quedó guardado en la base de datos antes de que esto se ejecute.

Cada correo se envía en dos versiones (texto simple y HTML con la identidad
visual de la aplicación), para que se lea bien en cualquier cliente de correo.
El cliente recibe la confirmación, el cambio, la cancelación y el recordatorio;
el barbero recibe un aviso cuando se le agenda, reprograma o cancela una cita.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import F
from django.template.loader import render_to_string
from django.utils import timezone

from apps.appointments.date_utils import format_date_es
from apps.appointments.models import Appointment

logger = logging.getLogger(__name__)

# HU-07: el recordatorio se envía cuando faltan 24 horas o menos para la cita.
REMINDER_HOURS_BEFORE = 24

# Colores de la insignia, tomados de la paleta de la aplicación.
BADGES = {
    'ok': ('#e5f2e8', '#1f6b2e'),        # confirmada / nueva
    'cambio': ('#f6ecd9', '#85601a'),    # reprogramada / recordatorio
    'cancelada': ('#f7e4e4', '#9b2b2b'),  # cancelada
}


def _cta_url(path):
    base = (getattr(settings, 'SITE_URL', '') or '').rstrip('/')
    return f'{base}{path}' if base else ''


def _send(to_email, subject, text, html, label, appointment_id) -> bool:
    """
    Envía un correo (texto + HTML). Devuelve True/False según si se pudo
    enviar, pero nunca lanza una excepción hacia quien la llama.
    """
    if not to_email:
        # Hay usuarios que se registran solo con teléfono; no es un error.
        return False
    try:
        msg = EmailMultiAlternatives(
            subject=subject,
            body=text,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[to_email],
        )
        if html:
            msg.attach_alternative(html, 'text/html')
        msg.send(fail_silently=False)
        return True
    except Exception:
        logger.exception('No se pudo enviar el correo de %s de la cita %s', label, appointment_id)
        return False


def _html(*, kind, badge, title, greeting, intro, rows, note='', cta_label='', cta_path=''):
    """Renderiza la plantilla HTML común de los correos."""
    bg, fg = BADGES[kind]
    return render_to_string('appointments/email.html', {
        'badge': badge, 'badge_bg': bg, 'badge_fg': fg,
        'title': title, 'preheader': intro, 'greeting': greeting, 'intro': intro,
        'rows': rows, 'note': note,
        'cta_label': cta_label, 'cta_url': _cta_url(cta_path) if cta_path else '',
    })


def _money(value) -> str:
    """Pesos colombianos con punto de miles: 25000 -> $25.000."""
    try:
        return '$' + f'{int(value):,}'.replace(',', '.')
    except (TypeError, ValueError):
        return f'${value}'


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
        'precio': _money(appointment.service.price),
    }


def _full_name(user) -> str:
    return user.get_full_name() or user.first_name or user.email or user.username


def _contact(user, who):
    """
    Datos de contacto de la otra parte de la cita (teléfono y correo), solo si existen
    y si `EMAIL_SHARE_CONTACT` lo permite. Se comparten únicamente entre el cliente y el
    barbero de una misma cita, que es la finalidad para la que se registraron.
    """
    if not getattr(settings, 'EMAIL_SHARE_CONTACT', True):
        return []
    rows = []
    if user.phone:
        rows.append((f'Teléfono {who}', user.phone))
    if user.email:
        rows.append((f'Correo {who}', user.email))
    return rows


def _contact_text(rows) -> str:
    return ''.join(f"  {label}: {value}\n" for label, value in rows)


def _rows(d, *, cliente=False, precio=True, fecha_label='Fecha', hora_label='Hora', extra=()):
    """Filas del recuadro de detalle. El barbero ve al cliente; el cliente ve al barbero."""
    rows = [('Servicio', d['servicio'])]
    rows.append(('Cliente', d['cliente_nombre']) if cliente else ('Barbero', d['barbero']))
    rows += [(fecha_label, d['fecha']), (hora_label, d['hora'])]
    if precio:
        rows.append(('Precio', d['precio']))
    rows.extend(extra)
    return rows


# ---------------------------------------------------------------- cliente
def send_appointment_confirmation_email(appointment) -> bool:
    """Confirma al cliente su cita recién agendada."""
    d = _details(appointment)
    text = (
        f"Hola {d['cliente']},\n\n"
        f"Tu cita quedó agendada con estos detalles:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n"
        f"  Precio: {d['precio']}\n"
        f"{_contact_text(_contact(appointment.barber, 'del barbero'))}\n"
        f"Te recomendamos llegar unos minutos antes de tu cita.\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='ok', badge='Cita confirmada', title='¡Tu cita está confirmada!',
        greeting=f"Hola {d['cliente']},", intro='Te esperamos. Estos son los detalles de tu cita:',
        rows=_rows(d, extra=_contact(appointment.barber, 'del barbero')), note='Te recomendamos llegar unos minutos antes de tu cita.',
        cta_label='Ver mis citas', cta_path='/agendar')
    return _send(appointment.client.email, 'Tu cita en Barbería Cali está confirmada', text, html,
                 'confirmación', appointment.id)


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
    text = (
        f"Hola {d['cliente']},\n\n"
        f"{motivo}\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='cancelada', badge='Cita cancelada', title='Tu cita fue cancelada',
        greeting=f"Hola {d['cliente']},", intro=motivo,
        rows=_rows(d, precio=False), cta_label='Agendar una nueva cita', cta_path='/agendar')
    return _send(appointment.client.email, 'Tu cita en Barbería Cali fue cancelada', text, html,
                 'cancelación', appointment.id)


def send_appointment_rescheduled_email(appointment, previous_start) -> bool:
    """Avisa al cliente que su cita cambió de fecha u hora (HU-04)."""
    d = _details(appointment)
    antes = timezone.localtime(previous_start)
    anterior = f"{format_date_es(antes, '%A %d de %B de %Y').capitalize()} a las {antes.strftime('%H:%M')}"
    text = (
        f"Hola {d['cliente']},\n\n"
        f"Tu cita fue reprogramada. Estos son los nuevos detalles:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Nueva fecha: {d['fecha']}\n"
        f"  Nueva hora: {d['hora']}\n"
        f"{_contact_text(_contact(appointment.barber, 'del barbero'))}\n"
        f"Horario anterior: {anterior}.\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='cambio', badge='Cita reprogramada', title='Tu cita cambió de horario',
        greeting=f"Hola {d['cliente']},", intro='Estos son los nuevos detalles de tu cita:',
        rows=_rows(d, precio=False, fecha_label='Nueva fecha', hora_label='Nueva hora',
                   extra=_contact(appointment.barber, 'del barbero')),
        note=f'Horario anterior: {anterior}.', cta_label='Ver mis citas', cta_path='/agendar')
    return _send(appointment.client.email, 'Tu cita en Barbería Cali fue reprogramada', text, html,
                 'reprogramación', appointment.id)


def send_appointment_reminder_email(appointment) -> bool:
    """Recuerda al cliente que su cita es dentro de las próximas 24 horas."""
    d = _details(appointment)
    text = (
        f"Hola {d['cliente']},\n\n"
        f"Te recordamos que tienes una cita en las próximas {REMINDER_HOURS_BEFORE} horas:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Barbero: {d['barbero']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n"
        f"{_contact_text(_contact(appointment.barber, 'del barbero'))}\n"
        f"Si no puedes asistir, cancélala desde la aplicación para liberar el horario.\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='cambio', badge='Recordatorio', title='Tu cita es muy pronto',
        greeting=f"Hola {d['cliente']},",
        intro=f'Te recordamos que tienes una cita en las próximas {REMINDER_HOURS_BEFORE} horas:',
        rows=_rows(d, precio=False, extra=_contact(appointment.barber, 'del barbero')),
        note='Si no puedes asistir, cancélala desde la aplicación para liberar el horario.',
        cta_label='Gestionar mi cita', cta_path='/agendar')
    return _send(appointment.client.email, 'Recordatorio: tu cita en Barbería Cali', text, html,
                 'recordatorio', appointment.id)


# ---------------------------------------------------------------- barbero
def _barber_context(appointment):
    d = _details(appointment)
    d['cliente_nombre'] = _full_name(appointment.client)
    d['saludo'] = appointment.barber.first_name or appointment.barber.username
    return d


def send_barber_new_appointment_email(appointment) -> bool:
    """Avisa al barbero que un cliente le agendó una cita."""
    d = _barber_context(appointment)
    text = (
        f"Hola {d['saludo']},\n\n"
        f"{d['cliente_nombre']} agendó una cita contigo:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n"
        f"{_contact_text(_contact(appointment.client, 'del cliente'))}\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='ok', badge='Nueva cita', title='Tienes una nueva cita',
        greeting=f"Hola {d['saludo']},", intro=f"{d['cliente_nombre']} agendó una cita contigo:",
        rows=_rows(d, cliente=True, precio=False, extra=_contact(appointment.client, 'del cliente')), cta_label='Ver mi agenda', cta_path='/panel-barbero')
    return _send(appointment.barber.email, 'Nueva cita agendada en Barbería Cali', text, html,
                 'nueva cita (barbero)', appointment.id)


def send_barber_rescheduled_email(appointment, previous_start) -> bool:
    """Avisa al barbero que un cliente cambió el horario de su cita."""
    d = _barber_context(appointment)
    antes = timezone.localtime(previous_start)
    anterior = f"{format_date_es(antes, '%A %d de %B de %Y').capitalize()} a las {antes.strftime('%H:%M')}"
    text = (
        f"Hola {d['saludo']},\n\n"
        f"{d['cliente_nombre']} reprogramó su cita contigo:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Nueva fecha: {d['fecha']}\n"
        f"  Nueva hora: {d['hora']}\n"
        f"{_contact_text(_contact(appointment.client, 'del cliente'))}\n"
        f"Horario anterior: {anterior}.\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='cambio', badge='Cita reprogramada', title='Una cita cambió de horario',
        greeting=f"Hola {d['saludo']},", intro=f"{d['cliente_nombre']} reprogramó su cita contigo:",
        rows=_rows(d, cliente=True, precio=False, fecha_label='Nueva fecha', hora_label='Nueva hora',
                   extra=_contact(appointment.client, 'del cliente')),
        note=f'Horario anterior: {anterior}.', cta_label='Ver mi agenda', cta_path='/panel-barbero')
    return _send(appointment.barber.email, 'Una cita fue reprogramada en Barbería Cali', text, html,
                 'reprogramación (barbero)', appointment.id)


def send_barber_cancellation_email(appointment) -> bool:
    """Avisa al barbero que un cliente canceló su cita."""
    d = _barber_context(appointment)
    text = (
        f"Hola {d['saludo']},\n\n"
        f"{d['cliente_nombre']} canceló su cita. El horario quedó libre:\n\n"
        f"  Servicio: {d['servicio']}\n"
        f"  Fecha: {d['fecha']}\n"
        f"  Hora: {d['hora']}\n\n"
        f"— Barbería Cali"
    )
    html = _html(
        kind='cancelada', badge='Cita cancelada', title='Un cliente canceló su cita',
        greeting=f"Hola {d['saludo']},", intro=f"{d['cliente_nombre']} canceló su cita. El horario quedó libre:",
        rows=_rows(d, cliente=True, precio=False), cta_label='Ver mi agenda', cta_path='/panel-barbero')
    return _send(appointment.barber.email, 'Un cliente canceló una cita en Barbería Cali', text, html,
                 'cancelación (barbero)', appointment.id)


# ---------------------------------------------------------------- recordatorios periódicos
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
