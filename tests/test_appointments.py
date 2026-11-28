from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.schedules.models import Schedule
from tests.conftest import future_slot


def body(response):
    data = response.data
    return data['results'] if isinstance(data, dict) and 'results' in data else data


def payload(barber, service, start):
    return {'barber': barber.id, 'service': service.id, 'start_datetime': start.isoformat()}


@pytest.mark.django_db
class TestCreate:
    def test_client_can_create(self, client_api, client_user, barber_user, service):
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 201, response.data
        assert response.data['status'] == 'scheduled'
        assert response.data['client'] == client_user.id

    def test_barber_cannot_create(self, barber_api, barber_user, service):
        response = barber_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 403

    def test_anonymous_cannot_create(self, api_client, barber_user, service):
        response = api_client.post(
            '/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 401

    def test_no_past_dates(self, client_api, barber_user, service):
        start = timezone.now() - timedelta(days=1)
        response = client_api.post('/api/appointments/', payload(barber_user, service, start), format='json')
        assert response.status_code == 400

    def test_min_one_hour_advance(self, client_api, barber_user, service):
        start = timezone.now() + timedelta(minutes=20)
        response = client_api.post('/api/appointments/', payload(barber_user, service, start), format='json')
        assert response.status_code == 400

    def test_max_thirty_days(self, client_api, barber_user, service):
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot(days=40)), format='json')
        assert response.status_code == 400

    def test_outside_barber_hours(self, client_api, barber_user, service):
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot(hour=22)), format='json')
        assert response.status_code == 400

    def test_barber_not_working_that_day(self, client_api, barber_user, service):
        start = future_slot()
        Schedule.objects.filter(barber=barber_user, day=start.weekday()).update(is_active=False)
        response = client_api.post('/api/appointments/', payload(barber_user, service, start), format='json')
        assert response.status_code == 400

    def test_no_double_booking_barber(self, client_api, other_client_api, barber_user, service):
        start = future_slot()
        assert client_api.post(
            '/api/appointments/', payload(barber_user, service, start), format='json').status_code == 201
        response = other_client_api.post(
            '/api/appointments/', payload(barber_user, service, start), format='json')
        assert response.status_code == 400

    def test_client_overlap(self, client_api, barber_user, service):
        start = future_slot()
        assert client_api.post(
            '/api/appointments/', payload(barber_user, service, start), format='json').status_code == 201
        response = client_api.post(
            '/api/appointments/',
            payload(barber_user, service, start + timedelta(minutes=15)), format='json')
        assert response.status_code == 400

    def test_max_two_per_day(self, client_api, barber_user, service):
        for hour in (9, 11):
            assert client_api.post(
                '/api/appointments/', payload(barber_user, service, future_slot(hour=hour)),
                format='json').status_code == 201
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot(hour=14)), format='json')
        assert response.status_code == 400

    def test_cancelled_slot_can_be_rebooked(self, other_client_api, barber_user, service,
                                            make_appointment):
        start = future_slot()
        make_appointment(start=start, status='cancelled_client')
        response = other_client_api.post(
            '/api/appointments/', payload(barber_user, service, start), format='json')
        assert response.status_code == 201


@pytest.mark.django_db
class TestListVisibility:
    def test_client_sees_only_own(self, client_api, other_client_user, make_appointment):
        mine = make_appointment()
        make_appointment(start=future_slot(hour=15), client=other_client_user)
        ids = [a['id'] for a in body(client_api.get('/api/appointments/'))]
        assert ids == [mine.id]

    def test_barber_sees_own_appointments(self, barber_api, make_appointment):
        appt = make_appointment()
        ids = [a['id'] for a in body(barber_api.get('/api/appointments/'))]
        assert appt.id in ids

    def test_requires_auth(self, api_client):
        assert api_client.get('/api/appointments/').status_code == 401


@pytest.mark.django_db
class TestClientCancel:
    def url(self, appt):
        return f'/api/appointments/{appt.id}/cancel/'

    def test_owner_can_cancel(self, client_api, make_appointment):
        appt = make_appointment()
        response = client_api.post(self.url(appt))
        assert response.status_code == 200
        appt.refresh_from_db()
        assert appt.status == 'cancelled_client'  # no se borra

    def test_cancel_frees_slot(self, client_api, other_client_api, barber_user, service,
                               make_appointment):
        appt = make_appointment()
        client_api.post(self.url(appt))
        response = other_client_api.post(
            '/api/appointments/', payload(barber_user, service, appt.start_datetime), format='json')
        assert response.status_code == 201

    def test_other_client_gets_404(self, other_client_api, make_appointment):
        appt = make_appointment()
        assert other_client_api.post(self.url(appt)).status_code == 404
        appt.refresh_from_db()
        assert appt.status == 'scheduled'

    def test_anonymous_gets_401(self, api_client, make_appointment):
        assert api_client.post(self.url(make_appointment())).status_code == 401

    def test_barber_cannot_use_client_endpoint(self, barber_api, make_appointment):
        assert barber_api.post(self.url(make_appointment())).status_code == 403

    def test_cannot_cancel_twice(self, client_api, make_appointment):
        appt = make_appointment()
        assert client_api.post(self.url(appt)).status_code == 200
        assert client_api.post(self.url(appt)).status_code == 400

    def test_cannot_cancel_completed(self, client_api, make_appointment):
        assert client_api.post(self.url(make_appointment(status='completed'))).status_code == 400

    def test_cannot_cancel_under_one_hour(self, client_api, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(minutes=30))
        assert client_api.post(self.url(appt)).status_code == 400
        appt.refresh_from_db()
        assert appt.status == 'scheduled'

    def test_can_cancel_flag(self, client_api, make_appointment):
        far = make_appointment()
        near = make_appointment(start=timezone.now() + timedelta(minutes=30))
        done = make_appointment(start=future_slot(hour=15), status='completed')
        flags = {a['id']: a['can_cancel'] for a in body(client_api.get('/api/appointments/'))}
        assert flags == {far.id: True, near.id: False, done.id: False}


@pytest.mark.django_db
class TestStatusChange:
    def test_barber_can_complete_own(self, barber_api, make_appointment):
        appt = make_appointment()
        response = barber_api.patch(
            f'/api/appointments/{appt.id}/status/', {'status': 'completed'}, format='json')
        assert response.status_code == 200
        appt.refresh_from_db()
        assert appt.status == 'completed'

    def test_invalid_status(self, barber_api, make_appointment):
        response = barber_api.patch(
            f'/api/appointments/{make_appointment().id}/status/', {'status': 'pending'}, format='json')
        assert response.status_code == 400

    def test_client_cannot_change_status(self, client_api, make_appointment):
        response = client_api.patch(
            f'/api/appointments/{make_appointment().id}/status/', {'status': 'completed'}, format='json')
        assert response.status_code == 403


@pytest.mark.django_db
class TestAvailability:
    def test_slots_exclude_booked(self, client_api, barber_user, service, make_appointment):
        start = future_slot()
        make_appointment(start=start)
        response = client_api.get('/api/appointments/availability/', {
            'barber_id': barber_user.id, 'service_id': service.id,
            'date': timezone.localtime(start).strftime('%Y-%m-%d'),
        })
        assert response.status_code == 200
        starts = [s['start'] for s in response.data['available_slots']]
        assert '10:00' not in starts
        assert '08:00' in starts


@pytest.mark.django_db
class TestPreferences:
    def test_not_enough_data(self, client_api):
        response = client_api.get('/api/appointments/preferences/')
        assert response.status_code == 200
        assert response.data['has_enough_data'] is False

    def test_profile_from_history(self, client_api, barber_user, service, make_appointment):
        make_appointment(start=future_slot(days=3, hour=15))
        make_appointment(start=future_slot(days=4, hour=16))
        response = client_api.get('/api/appointments/preferences/')
        assert response.data['has_enough_data'] is True
        assert response.data['favorite_barber']['id'] == barber_user.id
        assert response.data['favorite_service']['id'] == service.id
        assert response.data['preferred_time_band'] == 'tarde'

    def test_barber_forbidden(self, barber_api):
        assert barber_api.get('/api/appointments/preferences/').status_code == 403


@pytest.mark.django_db
class TestConfirmationEmail:
    def test_email_sent_on_create(self, client_api, client_user, barber_user, service, settings):
        settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
        mail.outbox.clear()
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 201
        to_client = [m for m in mail.outbox if m.to == [client_user.email]]
        to_barber = [m for m in mail.outbox if m.to == [barber_user.email]]
        assert len(to_client) == 1 and len(to_barber) == 1
        assert service.name in to_client[0].body
        # versión HTML con la identidad de la aplicación
        html = to_client[0].alternatives[0][0]
        assert 'BARBER SHOP' in html and service.name in html
        assert 'nueva cita' in to_barber[0].subject.lower()
        assert client_user.first_name in to_barber[0].body

    def test_email_failure_does_not_break_booking(self, client_api, barber_user, service,
                                                  settings, monkeypatch):
        settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'

        def boom(*args, **kwargs):
            raise RuntimeError('smtp caído')

        monkeypatch.setattr('apps.appointments.notifications.EmailMultiAlternatives', boom)
        response = client_api.post(
            '/api/appointments/', payload(barber_user, service, future_slot()), format='json')
        assert response.status_code == 201
        assert Appointment.objects.count() == 1


@pytest.mark.django_db
class TestOnlyBookableSlotsShown:
    """Lo que se muestra como disponible nunca debe ser rechazado al agendar."""

    def slots(self, api, barber, service, start):
        response = api.get('/api/appointments/availability/', {
            'barber_id': barber.id, 'service_id': service.id,
            'date': timezone.localtime(start).strftime('%Y-%m-%d'),
        })
        return [s['start'] for s in response.data['available_slots']]

    def test_hides_slots_overlapping_own_appointment(self, client_api, barber_user, service,
                                                     make_appointment):
        start = future_slot()
        make_appointment(start=start)  # 10:00-10:30
        starts = self.slots(client_api, barber_user, service, start)
        assert '10:00' not in starts
        assert '10:30' in starts

    def test_hides_day_when_client_has_two_appointments(self, client_api, barber_user, service,
                                                        make_appointment):
        make_appointment(start=future_slot(hour=9))
        make_appointment(start=future_slot(hour=11))
        assert self.slots(client_api, barber_user, service, future_slot()) == []

    def test_hides_slots_under_one_hour(self, client_api, barber_user, service):
        soon = timezone.localtime() + timedelta(minutes=20)
        starts = self.slots(client_api, barber_user, service, soon)
        today = soon.replace(second=0, microsecond=0)
        assert all(
            timezone.make_aware(
                timezone.datetime.combine(today.date(), timezone.datetime.strptime(s, '%H:%M').time())
            ) >= timezone.now() + timedelta(hours=1)
            for s in starts
        )

    def test_every_suggested_slot_can_be_booked(self, client_api, barber_user, service,
                                                make_appointment):
        make_appointment(start=future_slot(hour=10))
        response = client_api.post('/api/appointments/suggest-slots/', {
            'barber_id': barber_user.id, 'service_id': service.id,
            'when': 'custom', 'description': 'el próximo lunes por la mañana',
        }, format='json')
        assert response.status_code == 200
        for slot in response.data['suggested_slots']:
            start = timezone.make_aware(timezone.datetime.fromisoformat(slot))
            assert start > timezone.now() + timedelta(hours=1)


class TestTextParsing:
    def test_after_hour(self):
        from apps.appointments.ai import parse_time_preference
        assert parse_time_preference('el jueves después de las 5pm') == (17, 22)

    def test_between_hours(self):
        from apps.appointments.ai import parse_time_preference
        assert parse_time_preference('entre las 2 y las 4') == (14, 16)

    def test_manana_as_day_vs_morning(self):
        from apps.appointments.ai import parse_day_offset, parse_time_preference
        assert parse_day_offset('mañana en la tarde') == 1
        assert parse_time_preference('mañana en la tarde') == (12, 18)
        assert parse_day_offset('en la mañana') is None
        assert parse_time_preference('en la mañana') == (8, 12)


def _band(slot):
    hour = int(slot.split('T')[1][:2])
    return 'mañana' if hour < 12 else ('tarde' if hour < 17 else 'noche')


class TestPreferredBandSelection:
    """La franja preferida del perfil cambia la muestra de horarios (HU-05, HU-10)."""
    SLOTS = [f'2030-01-10T{h:02d}:{m:02d}:00' for h in range(8, 20) for m in (0, 30)]

    def test_without_preference_is_chronological_and_spread(self):
        from apps.appointments.ai import _diversify_slots
        picked = _diversify_slots(self.SLOTS, 4)
        assert picked == sorted(picked)
        assert {_band(s) for s in picked} == {'mañana', 'tarde', 'noche'}

    def test_preferred_band_gets_two_slots_and_goes_first(self):
        from apps.appointments.ai import _diversify_slots
        picked = _diversify_slots(self.SLOTS, 4, preferred_band='tarde')
        assert [_band(s) for s in picked[:2]] == ['tarde', 'tarde']
        assert sum(_band(s) == 'tarde' for s in picked) == 2
        assert {_band(s) for s in picked[2:]} == {'mañana', 'noche'}

    def test_preference_without_slots_in_band_keeps_sample(self):
        from apps.appointments.ai import _diversify_slots
        morning_only = [s for s in self.SLOTS if _band(s) == 'mañana']
        picked = _diversify_slots(morning_only, 4, preferred_band='noche')
        assert len(picked) == 4 and picked == sorted(picked)


@pytest.mark.django_db
class TestPersonalizedSuggestions:
    def _suggest(self, api, barber, service):
        return api.post('/api/appointments/suggest-slots/', {
            'barber_id': barber.id, 'service_id': service.id, 'when': 'manana',
        }, format='json')

    def test_history_changes_suggestions(self, client_api, client_user, other_client_user,
                                         barber_user, service, make_appointment, monkeypatch):
        def no_groq(*args, **kwargs):
            raise RuntimeError('sin acceso a Groq en pruebas')
        monkeypatch.setattr('apps.appointments.ai.Groq', no_groq)
        for days in (5, 12):
            make_appointment(start=future_slot(days=-days, hour=15), status='completed')

        from tests.conftest import login
        from rest_framework.test import APIClient
        other_api = login(APIClient(), other_client_user.email)

        with_history = self._suggest(client_api, barber_user, service)
        without_history = self._suggest(other_api, barber_user, service)
        assert with_history.status_code == 200 and without_history.status_code == 200
        assert with_history.data['personalized'] is True
        assert _band(with_history.data['suggested_slots'][0]) == 'tarde'
        assert with_history.data['suggested_slots'] != without_history.data['suggested_slots']
        assert 'tarde' in with_history.data['message']


@pytest.mark.django_db
class TestClientReschedule:
    """El cliente reprograma su propia cita (HU-04)."""
    def _post(self, api, appointment, start):
        return api.post(f'/api/appointments/{appointment.id}/reschedule/',
                        {'start_datetime': start.isoformat()}, format='json')

    def test_client_reschedules_own_appointment(self, client_api, make_appointment, settings):
        settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
        mail.outbox.clear()
        appt = make_appointment(start=future_slot(days=3, hour=10))
        Appointment.objects.filter(pk=appt.pk).update(reminder_sent_at=timezone.now())
        new_start = future_slot(days=4, hour=15)
        response = self._post(client_api, appt, new_start)
        assert response.status_code == 200, response.data
        appt.refresh_from_db()
        assert appt.start_datetime == new_start
        assert appt.status == 'scheduled'
        assert appt.reminder_sent_at is None
        assert Appointment.objects.count() == 1
        assert len(mail.outbox) == 2
        assert all('reprogramada' in m.subject for m in mail.outbox)
        assert {tuple(m.to) for m in mail.outbox} == {(appt.client.email,), (appt.barber.email,)}

    def test_same_day_slot_does_not_conflict_with_itself(self, client_api, make_appointment):
        appt = make_appointment(start=future_slot(days=3, hour=10))
        response = self._post(client_api, appt, future_slot(days=3, hour=10, minute=30))
        assert response.status_code == 200, response.data

    def test_cannot_move_to_barber_busy_slot(self, client_api, make_appointment, other_client_user):
        busy = future_slot(days=4, hour=11)
        make_appointment(start=busy, client=other_client_user)
        appt = make_appointment(start=future_slot(days=3, hour=10))
        assert self._post(client_api, appt, busy).status_code == 400

    def test_cannot_reschedule_others_appointment(self, client_api, make_appointment, other_client_user):
        appt = make_appointment(client=other_client_user)
        assert self._post(client_api, appt, future_slot(days=5)).status_code == 404

    def test_cannot_reschedule_cancelled(self, client_api, make_appointment):
        appt = make_appointment(status='cancelled_client')
        assert self._post(client_api, appt, future_slot(days=5)).status_code == 400

    def test_cannot_reschedule_less_than_one_hour_before(self, client_api, make_appointment):
        appt = make_appointment(start=timezone.now() + timedelta(minutes=30))
        assert self._post(client_api, appt, future_slot(days=5)).status_code == 400

    def test_barber_forbidden(self, barber_api, make_appointment):
        appt = make_appointment()
        assert self._post(barber_api, appt, future_slot(days=5)).status_code == 403
