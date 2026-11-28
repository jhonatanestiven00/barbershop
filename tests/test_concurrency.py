"""
Reservas simultáneas (reglas 6, 7 y 8 de agendamiento).

Las reglas de cruce se validan consultando las citas existentes antes de
guardar. Sin protección, dos solicitudes simultáneas por el mismo horario
pasarían ambas la validación. Estas pruebas lanzan solicitudes reales desde
hilos distintos, cada uno con su propia conexión, y comprueban que solo una
cita llegue a guardarse.

Para que la condición de carrera ocurra siempre y no de forma ocasional, se
alarga artificialmente el tiempo entre la validación y el guardado. Solo
tienen sentido en PostgreSQL, que es la base de datos del sistema: SQLite
ignora los bloqueos de fila.
"""

import threading
import time

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from datetime import time as dtime

from apps.appointments.models import Appointment
from apps.appointments.serializers import AppointmentSerializer
from apps.schedules.models import Schedule
from tests.conftest import future_slot, login, make_user

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        connection.vendor != 'postgresql',
        reason='Los bloqueos de fila requieren PostgreSQL.',
    ),
]


@pytest.fixture
def slow_validation(monkeypatch):
    """Deja pasar 0,4 s entre validar y guardar, para forzar la carrera."""
    original = AppointmentSerializer.validate

    def slow(self, attrs):
        result = original(self, attrs)
        time.sleep(0.4)
        return result

    monkeypatch.setattr(AppointmentSerializer, 'validate', slow)


def _post_concurrently(requests):
    """
    Envía todas las solicitudes a la vez. `requests` es una lista de
    (APIClient, payload). Devuelve los códigos de estado.
    """
    barrier = threading.Barrier(len(requests))
    statuses = [None] * len(requests)

    def worker(i, api, data):
        try:
            barrier.wait()
            statuses[i] = api.post('/api/appointments/', data, format='json').status_code
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(i, api, data)) for i, (api, data) in enumerate(requests)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return statuses


def _payload(barber, service, start):
    return {'barber': barber.id, 'service': service.id, 'start_datetime': start.isoformat()}


def _barber(n):
    barber = make_user('barber', n)
    for day in range(7):
        Schedule.objects.create(barber=barber, day=day, start_time=dtime(8, 0), end_time=dtime(20, 0), is_active=True)
    return barber


def test_two_clients_same_barber_same_slot(service, slow_validation):
    barber = _barber(1)
    api_a = login(APIClient(), make_user('client', 1).email)
    api_b = login(APIClient(), make_user('client', 2).email)
    start = future_slot()

    statuses = _post_concurrently([
        (api_a, _payload(barber, service, start)),
        (api_b, _payload(barber, service, start)),
    ])

    assert sorted(statuses) == [201, 400], statuses
    assert Appointment.objects.filter(barber=barber, status='scheduled').count() == 1


def test_same_client_double_submit(service, slow_validation):
    barber = _barber(1)
    api = login(APIClient(), make_user('client', 1).email)
    start = future_slot()

    statuses = _post_concurrently([
        (api, _payload(barber, service, start)),
        (api, _payload(barber, service, start)),
    ])

    assert sorted(statuses) == [201, 400], statuses
    assert Appointment.objects.filter(status='scheduled').count() == 1


def test_same_client_overlapping_slots_with_two_barbers(service, slow_validation):
    # Regla 8: un cliente no puede tener dos citas que se crucen, aunque
    # sean con barberos distintos y se pidan al mismo tiempo.
    barber_1, barber_2 = _barber(1), _barber(2)
    api = login(APIClient(), make_user('client', 1).email)
    start = future_slot()

    statuses = _post_concurrently([
        (api, _payload(barber_1, service, start)),
        (api, _payload(barber_2, service, start)),
    ])

    assert sorted(statuses) == [201, 400], statuses
    assert Appointment.objects.filter(status='scheduled').count() == 1


def test_different_slots_do_not_block_each_other(service, slow_validation):
    barber = _barber(1)
    api_a = login(APIClient(), make_user('client', 1).email)
    api_b = login(APIClient(), make_user('client', 2).email)

    statuses = _post_concurrently([
        (api_a, _payload(barber, service, future_slot(hour=10))),
        (api_b, _payload(barber, service, future_slot(hour=14))),
    ])

    assert statuses == [201, 201], statuses
    assert Appointment.objects.filter(barber=barber, status='scheduled').count() == 2
