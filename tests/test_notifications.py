"""
Pruebas de las notificaciones por correo (HU-07): aviso de cancelación y
recordatorio 24 horas antes de la cita. La confirmación al agendar ya
existía; aquí también se verifica que no se rompa.
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.appointments.notifications import send_due_reminders


def _booked_days_ago(appointment, days=3):
    """created_at es auto_now_add: se retrocede con update() para simular una cita agendada hace días."""
    Appointment.objects.filter(pk=appointment.pk).update(
        created_at=timezone.now() - timedelta(days=days)
    )


# ---------------------------------------------------------------- cancelación
@pytest.mark.django_db
class TestCancellationEmail:
    def test_client_cancel_sends_email_to_client(self, client_api, client_user, make_appointment):
        appt = make_appointment()
        mail.outbox.clear()

        response = client_api.post(f'/api/appointments/{appt.id}/cancel/')

        assert response.status_code == 200
        assert len(mail.outbox) == 2
        sent = next(m for m in mail.outbox if m.to == [client_user.email])
        assert 'cancelada' in sent.subject.lower()
        assert appt.service.name in sent.body
        # el barbero también se entera de que el cliente canceló
        to_barber = next(m for m in mail.outbox if m.to == [appt.barber.email])
        assert 'canceló' in to_barber.subject.lower()

    def test_barber_cancel_sends_email_saying_barber_cancelled(self, barber_api, client_user, make_appointment):
        appt = make_appointment()
        mail.outbox.clear()

        response = barber_api.patch(
            f'/api/appointments/{appt.id}/status/', {'status': 'cancelled_barber'}, format='json')

        assert response.status_code == 200
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == [client_user.email]
        assert 'barbero' in mail.outbox[0].body.lower()

    def test_completed_status_sends_nothing(self, barber_api, make_appointment):
        appt = make_appointment()
        mail.outbox.clear()

        response = barber_api.patch(
            f'/api/appointments/{appt.id}/status/', {'status': 'completed'}, format='json')

        assert response.status_code == 200
        assert mail.outbox == []

    def test_already_cancelled_appointment_does_not_resend(self, barber_api, make_appointment):
        appt = make_appointment(status='cancelled_client')
        mail.outbox.clear()

        response = barber_api.patch(
            f'/api/appointments/{appt.id}/status/', {'status': 'cancelled_barber'}, format='json')

        assert response.status_code == 200
        assert mail.outbox == []

    def test_client_without_email_cancels_without_error(self, client_api, client_user, make_appointment):
        appt = make_appointment()
        type(client_user).objects.filter(pk=client_user.pk).update(email=None)
        mail.outbox.clear()

        response = client_api.post(f'/api/appointments/{appt.id}/cancel/')

        assert response.status_code == 200
        # sin correo del cliente no se le escribe a nadie más que al barbero
        assert all(m.to == [appt.barber.email] for m in mail.outbox)

    def test_email_failure_does_not_block_cancellation(self, client_api, make_appointment):
        appt = make_appointment()

        with mock.patch('apps.appointments.notifications.EmailMultiAlternatives', side_effect=OSError('SMTP caído')):
            response = client_api.post(f'/api/appointments/{appt.id}/cancel/')

        assert response.status_code == 200
        appt.refresh_from_db()
        assert appt.status == 'cancelled_client'


# ---------------------------------------------------------------- recordatorio
@pytest.mark.django_db
class TestReminderEmail:
    def test_sends_reminder_when_appointment_is_within_24_hours(self, client_user, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20))
        _booked_days_ago(appt)
        mail.outbox.clear()

        sent = send_due_reminders()

        assert sent == 1
        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert email.to == [client_user.email]
        assert 'recordatorio' in email.subject.lower()
        assert appt.service.name in email.body
        assert 'BARBER SHOP' in email.alternatives[0][0]  # el recordatorio también usa el diseño de la app
        appt.refresh_from_db()
        assert appt.reminder_sent_at is not None

    def test_does_not_send_twice(self, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20))
        _booked_days_ago(appt)
        mail.outbox.clear()

        send_due_reminders()
        second = send_due_reminders()

        assert second == 0
        assert len(mail.outbox) == 1

    def test_ignores_appointment_more_than_24_hours_away(self, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=30))
        _booked_days_ago(appt)
        mail.outbox.clear()

        assert send_due_reminders() == 0
        assert mail.outbox == []

    def test_ignores_past_appointments(self, make_appointment):
        appt = make_appointment(start=timezone.now() - timedelta(hours=2))
        _booked_days_ago(appt)
        mail.outbox.clear()

        assert send_due_reminders() == 0
        assert mail.outbox == []

    @pytest.mark.parametrize('status', ['cancelled_client', 'cancelled_barber', 'completed'])
    def test_ignores_appointments_that_are_not_scheduled(self, make_appointment, status):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20), status=status)
        _booked_days_ago(appt)
        mail.outbox.clear()

        assert send_due_reminders() == 0
        assert mail.outbox == []

    def test_skips_appointment_booked_less_than_24_hours_ahead(self, make_appointment):
        # Se agendó hace un momento para dentro de 5 horas: el cliente ya recibió la confirmación.
        make_appointment(start=timezone.now() + timedelta(hours=5))
        mail.outbox.clear()

        assert send_due_reminders() == 0
        assert mail.outbox == []

    def test_skips_clients_without_email(self, client_user, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20))
        _booked_days_ago(appt)
        type(client_user).objects.filter(pk=client_user.pk).update(email=None)
        mail.outbox.clear()

        assert send_due_reminders() == 0
        assert mail.outbox == []

    def test_failed_send_is_retried_on_next_run(self, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20))
        _booked_days_ago(appt)
        mail.outbox.clear()

        with mock.patch('apps.appointments.notifications.EmailMultiAlternatives', side_effect=OSError('SMTP caído')):
            assert send_due_reminders() == 0
        appt.refresh_from_db()
        assert appt.reminder_sent_at is None

        assert send_due_reminders() == 1
        assert len(mail.outbox) == 1

    def test_management_command_sends_and_reports(self, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(hours=20))
        _booked_days_ago(appt)
        mail.outbox.clear()
        out = StringIO()

        call_command('send_appointment_reminders', stdout=out)

        assert len(mail.outbox) == 1
        assert '1' in out.getvalue()


# ---------------------------------------------------------------- correo HTML y aviso al barbero
@pytest.mark.django_db
class TestEmailDesign:
    def test_every_email_has_text_and_html_versions(self, client_api, make_appointment, settings):
        settings.SITE_URL = 'https://ejemplo.test'
        appt = make_appointment()
        mail.outbox.clear()
        client_api.post(f'/api/appointments/{appt.id}/cancel/')
        for m in mail.outbox:
            assert m.body.strip()
            html, mimetype = m.alternatives[0]
            assert mimetype == 'text/html' and 'BARBER SHOP' in html
            assert appt.service.name in html
            assert 'https://ejemplo.test/' in html

    def test_barber_without_email_does_not_break(self, client_api, barber_user, make_appointment):
        barber_user.email = None
        barber_user.save()
        appt = make_appointment()
        mail.outbox.clear()
        response = client_api.post(f'/api/appointments/{appt.id}/cancel/')
        assert response.status_code == 200
        assert len(mail.outbox) == 1  # solo el del cliente

    def test_barber_is_not_notified_of_own_cancellation(self, barber_api, make_appointment, barber_user):
        appt = make_appointment()
        mail.outbox.clear()
        barber_api.patch(f'/api/appointments/{appt.id}/status/', {'status': 'cancelled_barber'}, format='json')
        assert all(m.to != [barber_user.email] for m in mail.outbox)


# ---------------------------------------------------------------- datos de contacto en los correos
@pytest.mark.django_db
class TestContactDetailsInEmails:
    def test_client_email_includes_barber_contact(self, client_api, client_user, barber_user, service, settings):
        from tests.conftest import future_slot
        from tests.test_appointments import payload
        mail.outbox.clear()
        response = client_api.post('/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 201
        to_client = next(m for m in mail.outbox if m.to == [client_user.email])
        html = to_client.alternatives[0][0]
        for text in (barber_user.phone, barber_user.email):
            assert text in to_client.body and text in html

    def test_barber_email_includes_client_contact(self, client_api, client_user, barber_user, service):
        from tests.conftest import future_slot
        from tests.test_appointments import payload
        mail.outbox.clear()
        client_api.post('/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        to_barber = next(m for m in mail.outbox if m.to == [barber_user.email])
        html = to_barber.alternatives[0][0]
        for text in (client_user.phone, client_user.email):
            assert text in to_barber.body and text in html

    def test_contact_can_be_disabled(self, client_api, client_user, barber_user, service, settings):
        from tests.conftest import future_slot
        from tests.test_appointments import payload
        settings.EMAIL_SHARE_CONTACT = False
        mail.outbox.clear()
        client_api.post('/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        to_client = next(m for m in mail.outbox if m.to == [client_user.email])
        assert barber_user.phone not in to_client.body and 'Teléfono del barbero' not in to_client.alternatives[0][0]

    def test_missing_phone_is_omitted(self, client_api, client_user, barber_user, service):
        from tests.conftest import future_slot
        from tests.test_appointments import payload
        type(barber_user).objects.filter(pk=barber_user.pk).update(phone=None)
        mail.outbox.clear()
        client_api.post('/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        to_client = next(m for m in mail.outbox if m.to == [client_user.email])
        assert 'Teléfono del barbero' not in to_client.body and 'Correo del barbero' in to_client.body
