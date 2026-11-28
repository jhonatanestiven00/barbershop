from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.appointments.models import Appointment
from apps.schedules.models import Schedule
from apps.services.models import Category, Service

PASSWORD = 'Barberia#2026'


def future_slot(days=3, hour=10, minute=0):
    """Fecha futura (hora local de Cali), válida para las reglas de agendamiento."""
    base = timezone.localtime() + timedelta(days=days)
    naive = datetime.combine(base.date(), time(hour, minute))
    return timezone.make_aware(naive)


_PHONE_PREFIX = {'client': '301', 'barber': '302', 'admin': '303'}


def make_user(role, n):
    return User.objects.create_user(
        username=f'{role}{n}',
        email=f'{role}{n}@test.com',
        phone=f'{_PHONE_PREFIX[role]}000000{n}',
        password=PASSWORD,
        first_name=role.capitalize(),
        role=role,
    )


def login(client, identifier, password=PASSWORD):
    response = client.post('/api/accounts/login/', {
        'identifier': identifier, 'password': password,
    }, format='json')
    assert response.status_code == 200, response.data
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
    return client


@pytest.fixture(autouse=True)
def fast_password_hasher(settings):
    # El hasher por defecto es lento a propósito; en pruebas no hace falta.
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


@pytest.fixture(autouse=True)
def block_real_groq(monkeypatch):
    """
    Ninguna prueba debe llamar al servicio externo de IA por accidente (usaría
    la clave real del .env y no sería reproducible). Las pruebas que necesitan
    una respuesta del modelo la simulan sustituyendo `ai.Groq`.
    """
    def blocked(*args, **kwargs):
        raise RuntimeError('Las pruebas no pueden llamar a Groq: sustituye Groq en la prueba.')

    monkeypatch.setattr('apps.appointments.ai.Groq', blocked)
    monkeypatch.setattr('apps.services.ai.Groq', blocked)


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def client_user(db):
    return make_user('client', 1)


@pytest.fixture
def other_client_user(db):
    return make_user('client', 2)


@pytest.fixture
def barber_user(db):
    barber = make_user('barber', 1)
    for day in range(7):
        Schedule.objects.create(
            barber=barber, day=day,
            start_time=time(8, 0), end_time=time(20, 0), is_active=True,
        )
    return barber


@pytest.fixture
def client_api(client_user):
    return login(APIClient(), client_user.email)


@pytest.fixture
def other_client_api(other_client_user):
    return login(APIClient(), other_client_user.email)


@pytest.fixture
def barber_api(barber_user):
    return login(APIClient(), barber_user.email)


@pytest.fixture
def admin_api(db):
    admin = User.objects.create_superuser(
        username='admin1', email='admin1@test.com', password=PASSWORD, role='admin',
    )
    return login(APIClient(), admin.email)


@pytest.fixture
def category(db):
    return Category.objects.create(name='Cortes de cabello')


@pytest.fixture
def service(category):
    return Service.objects.create(
        category=category, name='Diesel', duration=30, price=25000,
    )


@pytest.fixture
def make_appointment(client_user, barber_user, service):
    def _make(start=None, status='scheduled', client=None):
        start = start or future_slot()
        return Appointment.objects.create(
            client=client or client_user, barber=barber_user, service=service,
            start_datetime=start,
            end_datetime=start + timedelta(minutes=service.duration),
            status=status,
        )
    return _make
