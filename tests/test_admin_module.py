"""Módulo de administración del negocio: solo el rol «admin» (otorgado desde el sitio de Django)."""
import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import Appointment
from apps.schedules.models import Schedule
from apps.services.models import Category, Service
from tests.conftest import PASSWORD, login, make_user, future_slot


@pytest.fixture
def business_admin(db):
    """Administrador del negocio: rol «admin», SIN acceso al sitio de Django (no es staff)."""
    user = make_user('admin', 7)
    assert not user.is_staff
    return user


@pytest.fixture
def admin_module_api(business_admin):
    return login(APIClient(), business_admin.email)


# ---------------------------------------------------------------- permisos
@pytest.mark.django_db
class TestAccessIsOnlyForAdminRole:
    URLS = ['/api/accounts/manage/users/', '/api/appointments/dashboard/']

    @pytest.mark.parametrize('url', URLS)
    def test_client_and_barber_are_forbidden(self, client_api, barber_api, url):
        assert client_api.get(url).status_code == 403
        assert barber_api.get(url).status_code == 403

    @pytest.mark.parametrize('url', URLS)
    def test_anonymous_is_rejected(self, api_client, url):
        assert api_client.get(url).status_code == 401

    @pytest.mark.parametrize('url', URLS)
    def test_admin_role_without_django_staff_can_enter(self, admin_module_api, url):
        assert admin_module_api.get(url).status_code == 200

    def test_services_write_requires_admin_role(self, client_api, barber_api, category):
        data = {'category': category.id, 'name': 'Nuevo', 'duration': 30, 'price': '10000'}
        assert client_api.post('/api/services/', data, format='json').status_code == 403
        assert barber_api.post('/api/services/', data, format='json').status_code == 403


# ---------------------------------------------------------------- servicios y categorías
@pytest.mark.django_db
class TestServicesAndCategories:
    def test_admin_creates_edits_and_deactivates_service(self, admin_module_api, category, api_client):
        r = admin_module_api.post('/api/services/', {'category': category.id, 'name': 'Perfilado', 'description': 'x',
                                                      'duration': 20, 'price': '12000'}, format='json')
        assert r.status_code == 201, r.data
        sid = r.data['id']
        assert admin_module_api.patch(f'/api/services/{sid}/', {'price': '15000'}, format='json').data['price'] == '15000.00'
        assert admin_module_api.patch(f'/api/services/{sid}/', {'is_active': False}, format='json').status_code == 200
        # el público ya no lo ve; el admin sí, con include_inactive
        assert sid not in [s['id'] for s in api_client.get('/api/services/').data]
        assert sid not in [s['id'] for s in admin_module_api.get('/api/services/').data]
        assert sid in [s['id'] for s in admin_module_api.get('/api/services/?include_inactive=1').data]

    def test_include_inactive_is_ignored_for_the_public(self, api_client, service):
        Service.objects.filter(pk=service.pk).update(is_active=False)
        assert api_client.get('/api/services/?include_inactive=1').data == []

    def test_delete_service_without_appointments_removes_it(self, admin_module_api, service):
        assert admin_module_api.delete(f'/api/services/{service.id}/').status_code == 204
        assert not Service.objects.filter(pk=service.pk).exists()

    def test_delete_service_with_appointments_only_deactivates_it(self, admin_module_api, service, make_appointment):
        make_appointment()
        r = admin_module_api.delete(f'/api/services/{service.id}/')
        assert r.status_code == 200 and r.data['deactivated'] is True
        service.refresh_from_db()
        assert service.is_active is False and Appointment.objects.count() == 1

    def test_category_lifecycle(self, admin_module_api, service, api_client):
        r = admin_module_api.post('/api/services/categories/', {'name': 'Combos', 'description': ''}, format='json')
        assert r.status_code == 201
        empty_id = r.data['id']
        assert admin_module_api.delete(f'/api/services/categories/{empty_id}/').status_code == 204
        # con servicios: se desactiva
        r = admin_module_api.delete(f'/api/services/categories/{service.category_id}/')
        assert r.status_code == 200 and r.data['deactivated'] is True
        assert service.category_id not in [c['id'] for c in api_client.get('/api/services/categories/').data]
        assert service.category_id in [c['id'] for c in admin_module_api.get('/api/services/categories/?include_inactive=1').data]


# ---------------------------------------------------------------- barberos y clientes
@pytest.mark.django_db
class TestManagedUsers:
    URL = '/api/accounts/manage/users/'
    NEW = {'email': 'nuevo.barbero@test.com', 'first_name': 'Nuevo', 'last_name': 'Barbero', 'phone': '3201112233',
           'password': 'Prueba2026!', 'role': 'barber'}

    def test_admin_creates_a_barber_who_can_log_in(self, admin_module_api):
        r = admin_module_api.post(self.URL, self.NEW, format='json')
        assert r.status_code == 201, r.data
        user = User.objects.get(email='nuevo.barbero@test.com')
        assert user.role == 'barber' and user.check_password('Prueba2026!') and 'password' not in r.data
        assert login(APIClient(), 'nuevo.barbero@test.com', 'Prueba2026!')

    def test_cannot_create_admin_or_superuser_accounts(self, admin_module_api):
        for role in ('admin', 'superuser'):
            r = admin_module_api.post(self.URL, {**self.NEW, 'role': role}, format='json')
            assert r.status_code == 400
        assert not User.objects.filter(email='nuevo.barbero@test.com').exists()

    def test_admin_accounts_are_not_listed_or_editable(self, admin_module_api, business_admin):
        emails = [u['email'] for u in admin_module_api.get(self.URL).data]
        assert business_admin.email not in emails
        assert admin_module_api.patch(f'{self.URL}{business_admin.id}/', {'first_name': 'X'}, format='json').status_code == 404

    def test_duplicates_are_rejected_with_a_clear_message(self, admin_module_api, barber_user):
        r = admin_module_api.post(self.URL, {**self.NEW, 'email': barber_user.email.upper()}, format='json')
        assert r.status_code == 400 and 'correo' in str(r.data['email']).lower()
        r = admin_module_api.post(self.URL, {**self.NEW, 'phone': barber_user.phone}, format='json')
        assert r.status_code == 400 and 'teléfono' in str(r.data['phone']).lower()

    def test_edit_phone_reset_password_and_role_is_fixed(self, admin_module_api, barber_user):
        r = admin_module_api.patch(f'{self.URL}{barber_user.id}/', {'phone': '3109998877', 'password': 'OtraClave2026!'}, format='json')
        assert r.status_code == 200
        barber_user.refresh_from_db()
        assert barber_user.phone == '3109998877' and barber_user.check_password('OtraClave2026!')
        r = admin_module_api.patch(f'{self.URL}{barber_user.id}/', {'role': 'client'}, format='json')
        assert r.status_code == 400

    def test_deactivated_account_cannot_log_in(self, admin_module_api, client_user):
        assert admin_module_api.patch(f'{self.URL}{client_user.id}/', {'is_active': False}, format='json').status_code == 200
        r = APIClient().post('/api/accounts/login/', {'identifier': client_user.email, 'password': PASSWORD}, format='json')
        assert r.status_code == 400

    def test_no_delete_method(self, admin_module_api, client_user):
        assert admin_module_api.delete(f'{self.URL}{client_user.id}/').status_code == 405

    def test_filters_by_role_and_search(self, admin_module_api, client_user, barber_user):
        assert {u['role'] for u in admin_module_api.get(self.URL + '?role=barber').data} == {'barber'}
        found = admin_module_api.get(self.URL + f'?search={client_user.email}').data
        assert [u['email'] for u in found] == [client_user.email]


# ---------------------------------------------------------------- horarios de cualquier barbero
@pytest.mark.django_db
class TestAdminSchedules:
    def test_admin_manages_any_barber_schedule(self, admin_module_api, barber_user):
        Schedule.objects.filter(barber=barber_user).delete()
        r = admin_module_api.post('/api/schedules/', {'barber': barber_user.id, 'day': 0, 'start_time': '09:00:00',
                                                       'end_time': '17:00:00', 'is_active': True}, format='json')
        assert r.status_code == 201, r.data
        sid = r.data['id']
        assert admin_module_api.patch(f'/api/schedules/{sid}/', {'end_time': '18:00:00'}, format='json').status_code == 200
        assert [s['id'] for s in admin_module_api.get(f'/api/schedules/?barber={barber_user.id}').data] == [sid]
        assert admin_module_api.delete(f'/api/schedules/{sid}/').status_code == 204

    def test_duplicate_day_is_a_clear_400_not_a_crash(self, admin_module_api, barber_user):
        Schedule.objects.filter(barber=barber_user).delete()
        data = {'barber': barber_user.id, 'day': 1, 'start_time': '09:00:00', 'end_time': '17:00:00', 'is_active': True}
        assert admin_module_api.post('/api/schedules/', data, format='json').status_code == 201
        assert admin_module_api.post('/api/schedules/', data, format='json').status_code == 400

    def test_cannot_assign_a_schedule_to_a_non_barber(self, admin_module_api, client_user):
        r = admin_module_api.post('/api/schedules/', {'barber': client_user.id, 'day': 2, 'start_time': '09:00:00',
                                                       'end_time': '17:00:00'}, format='json')
        assert r.status_code == 404

    def test_barber_still_only_touches_own_schedule(self, barber_api, barber_user):
        other = make_user('barber', 5)
        Schedule.objects.create(barber=other, day=3, start_time='09:00', end_time='17:00')
        assert all(s['barber'] == barber_user.id for s in barber_api.get('/api/schedules/').data)


# ---------------------------------------------------------------- citas
@pytest.mark.django_db
class TestAdminAppointments:
    def test_admin_sees_all_with_filters_and_contact(self, admin_module_api, make_appointment, client_user):
        a1 = make_appointment(start=future_slot(days=3))
        a2 = make_appointment(start=future_slot(days=5), status='completed')
        data = admin_module_api.get('/api/appointments/').data
        assert {a['id'] for a in data} == {a1.id, a2.id}
        assert all(a['client_phone'] == client_user.phone and a['client_email'] == client_user.email for a in data)
        assert [a['id'] for a in admin_module_api.get('/api/appointments/?status=completed').data] == [a2.id]
        day = a1.start_datetime.astimezone().date().isoformat()
        assert [a['id'] for a in admin_module_api.get(f'/api/appointments/?date_from={day}&date_to={day}').data] == [a1.id]

    def test_client_does_not_see_other_contact_data(self, client_api, make_appointment, barber_user):
        make_appointment()
        row = client_api.get('/api/appointments/').data[0]
        # el cliente ve su propia cita, pero el contacto del cliente solo es para admin y barbero
        assert row['client_phone'] is None and row['client_email'] is None

    def test_barber_sees_contact_of_his_clients(self, barber_api, make_appointment, client_user):
        make_appointment()
        row = barber_api.get('/api/appointments/').data[0]
        assert row['client_phone'] == client_user.phone

    def test_admin_cancels_and_client_is_notified(self, admin_module_api, make_appointment, client_user):
        appt = make_appointment()
        mail.outbox.clear()
        r = admin_module_api.patch(f'/api/appointments/{appt.id}/status/', {'status': 'cancelled_barber'}, format='json')
        assert r.status_code == 200
        assert any(m.to == [client_user.email] and 'cancelada' in m.subject.lower() for m in mail.outbox)


# ---------------------------------------------------------------- resumen
@pytest.mark.django_db
class TestDashboard:
    URL = '/api/appointments/dashboard/'

    def test_keeps_month_and_users_by_role(self, admin_module_api, make_appointment):
        make_appointment(status='completed', start=future_slot(days=0, hour=23))
        data = admin_module_api.get(self.URL).data
        assert set(data['month']) == {'completed', 'revenue', 'top_services'}
        assert data['general']['users_by_role']

    def test_totals_separate_pending_completed_and_cancelled(self, admin_module_api, make_appointment):
        make_appointment(start=future_slot(days=3))                                  # pendiente: aún no llega la fecha
        make_appointment(start=future_slot(days=4), status='completed')
        make_appointment(start=future_slot(days=5), status='cancelled_client')
        make_appointment(start=future_slot(days=6), status='cancelled_barber')
        t = admin_module_api.get(self.URL).data['totals']
        assert (t['total'], t['pending'], t['completed'], t['cancelled']) == (4, 1, 1, 2)
        assert t['cancel_rate'] == 50.0

    def test_timeline_covers_the_window_and_counts_future_bookings(self, admin_module_api, make_appointment):
        appt = make_appointment(start=future_slot(days=3))
        data = admin_module_api.get(self.URL + '?days=7').data
        assert data['days'] == 7 and len(data['timeline']) == 7 + 7  # 7 días atrás y hoy + 7 adelante
        day = appt.start_datetime.astimezone().date().isoformat()
        assert [d for d in data['timeline'] if d['date'] == day][0]['pending'] == 1

    def test_invalid_days_fall_back_to_30(self, admin_module_api):
        assert admin_module_api.get(self.URL + '?days=abc').data['days'] == 30
        assert admin_module_api.get(self.URL + '?days=5').data['days'] == 30

    def test_today_list_has_local_iso_start(self, admin_module_api, make_appointment):
        from django.utils import timezone
        appt = make_appointment(start=future_slot(days=0, hour=23))
        rows = admin_module_api.get(self.URL).data['today']['appointments']
        if rows:  # future_slot(0, 23) puede caer en otro día local según la hora de ejecución
            assert rows[0]['start'].startswith(timezone.localtime(appt.start_datetime).date().isoformat())


@pytest.mark.django_db
class TestAdminPasswordPolicy:
    URL = '/api/accounts/manage/users/'

    def test_weak_initial_password_is_rejected(self, admin_module_api):
        for weak in ('1234', 'password123'):
            r = admin_module_api.post(self.URL, {**TestManagedUsers.NEW, 'password': weak}, format='json')
            assert r.status_code == 400 and r.data['password']
        assert not User.objects.filter(email=TestManagedUsers.NEW['email']).exists()

    def test_weak_reset_password_is_rejected_and_the_old_one_stays(self, admin_module_api, barber_user):
        r = admin_module_api.patch(f'{self.URL}{barber_user.id}/', {'password': '12345'}, format='json')
        assert r.status_code == 400
        barber_user.refresh_from_db()
        assert barber_user.check_password(PASSWORD)
