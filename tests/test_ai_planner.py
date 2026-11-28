"""
IA en el agendamiento (OE4): modelo de afinidad horaria (capa 1) y modelo de
lenguaje que interpreta y elige entre horarios verificados (capa 2).

Ninguna prueba llama a Groq: la respuesta del modelo se simula. Lo que se
comprueba es lo que el sistema garantiza pase lo que pase con el modelo.
"""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.appointments import llm_planner, preference_model
from apps.appointments.models import Appointment
from tests.conftest import future_slot, make_user


def _slots(date, hours=range(8, 20)):
    return [f'{date.isoformat()}T{h:02d}:{m:02d}:00' for h in hours for m in (0, 30)]


def _hour(slot):
    return int(slot.split('T')[1][:2])


def _past(client, barber, service, days, hour, status='completed'):
    start = future_slot(days=-days, hour=hour)
    return Appointment.objects.create(
        client=client, barber=barber, service=service, start_datetime=start,
        end_datetime=start + timedelta(minutes=service.duration), status=status)


@pytest.fixture
def target_date():
    return timezone.localdate() + timedelta(days=2)


# ------------------------------------------------ capa 1: modelo de afinidad

@pytest.mark.django_db
class TestAffinityModel:
    def test_no_signal_returns_none(self, client_user, barber_user, service, target_date):
        assert preference_model.rank_slots(_slots(target_date), client_user, barber_user, 30) is None

    def test_learns_the_clients_usual_hour(self, client_user, barber_user, service, target_date):
        for days in (5, 12, 19):
            _past(client_user, barber_user, service, days, hour=15)
        ranked = preference_model.rank_slots(_slots(target_date), client_user, barber_user, 30)
        assert 14 <= _hour(ranked[0]['slot']) <= 16
        morning = [r for r in ranked if _hour(r['slot']) < 11]
        assert all(r['score'] < ranked[0]['score'] for r in morning)

    def test_cold_start_uses_the_population(self, client_user, barber_user, service, target_date):
        # Sin historial propio, mandan los hábitos de los demás clientes.
        for n in (2, 3, 4):
            other = make_user('client', n)
            for days in (4, 11):
                _past(other, barber_user, service, days, hour=10)
        ranked = preference_model.rank_slots(_slots(target_date), client_user, barber_user, 30)
        assert 9 <= _hour(ranked[0]['slot']) <= 11

    def test_own_history_outweighs_population(self, client_user, barber_user, service, target_date):
        for days in (3, 8, 15, 22, 29):
            _past(client_user, barber_user, service, days, hour=17)
        for n in (2, 3):
            other = make_user('client', n)
            for days in (4, 11):
                _past(other, barber_user, service, days, hour=10)
        ranked = preference_model.rank_slots(_slots(target_date), client_user, barber_user, 30)
        assert 16 <= _hour(ranked[0]['slot']) <= 18

    def test_old_appointments_weigh_less(self, client_user, barber_user, service, target_date):
        for days in (700, 720, 740):                      # hábito antiguo: mañana
            _past(client_user, barber_user, service, days, hour=9)
        for days in (3, 10):                              # hábito reciente: noche
            _past(client_user, barber_user, service, days, hour=18)
        ranked = preference_model.rank_slots(_slots(target_date), client_user, barber_user, 30)
        assert _hour(ranked[0]['slot']) >= 17

    def test_prefers_slots_that_compact_the_barbers_agenda(self, client_user, barber_user, service, target_date):
        start = timezone.make_aware(
            timezone.datetime.combine(target_date, timezone.datetime.min.time()).replace(hour=10))
        Appointment.objects.create(
            client=make_user('client', 2), barber=barber_user, service=service,
            start_datetime=start, end_datetime=start + timedelta(minutes=30), status='scheduled')
        slots = [f'{target_date.isoformat()}T10:30:00', f'{target_date.isoformat()}T13:00:00',
                 f'{target_date.isoformat()}T16:00:00']
        ranked = preference_model.rank_slots(slots, client_user, barber_user, 30)
        assert ranked[0]['slot'].endswith('T10:30:00') and ranked[0]['adjacent'] is True

    def test_selection_avoids_near_duplicates(self):
        date = '2030-01-10'
        ranked = [
            {'slot': f'{date}T15:00:00', 'score': 0.90}, {'slot': f'{date}T15:30:00', 'score': 0.89},
            {'slot': f'{date}T16:00:00', 'score': 0.88}, {'slot': f'{date}T10:00:00', 'score': 0.50},
            {'slot': f'{date}T19:00:00', 'score': 0.40},
        ]
        picked = [p['slot'] for p in preference_model.select_diverse(ranked, 3)]
        assert picked[0].endswith('T15:00:00')
        assert not any(p.endswith(('T15:30:00', 'T16:00:00')) for p in picked[1:])
        assert len(picked) == 3


# --------------------------------------- capa 2: validación de lo que dice el LLM

class TestLlmValidation:
    IDS = {'H1': '2030-01-10T09:00:00', 'H2': '2030-01-10T15:00:00', 'H3': '2030-01-11T10:00:00'}

    def test_valid_choice_keeps_the_models_order(self):
        out = llm_planner.validate_choice(
            {'elegidos': ['H3', 'H1'], 'mensaje': 'Hola', 'consejo': 'Llega temprano'}, self.IDS)
        assert out['slots'] == [self.IDS['H3'], self.IDS['H1']]

    @pytest.mark.parametrize('bad', [
        {'elegidos': ['H9']},                      # id inventado
        {'elegidos': ['H1', 'H1']},                # repetido
        {'elegidos': []},                          # vacío
        {'elegidos': ['H1', 'H2', 'H3', 'H1', 'H2']},   # demasiados
        {'elegidos': 'H1'},                        # tipo incorrecto
        {'elegidos': ['2030-01-10T09:00:00']},     # horario en lugar de id
        {'mensaje': 'sin elegidos'},
        ['H1'],
        None,
    ])
    def test_invalid_choice_is_rejected(self, bad):
        assert llm_planner.validate_choice(bad, self.IDS) is None

    def test_message_cannot_mention_an_unchosen_hour(self):
        assert llm_planner.message_is_consistent('Te sirve a las 15:00.', ['2030-01-10T15:00:00'])
        assert not llm_planner.message_is_consistent('Hay a las 11:30.', ['2030-01-10T15:00:00'])
        assert llm_planner.message_is_consistent('Opciones en la tarde.', ['2030-01-10T15:00:00'])
        assert not llm_planner.message_is_consistent('H1 a las 15:00 te sirve.', ['2030-01-10T15:00:00'])

    def test_interpretation_is_validated(self):
        ok = llm_planner.validate_interpretation(
            {'offset_dias': 1, 'dias_semana': [3, 3, 9, 'x'], 'hora_desde': 17, 'hora_hasta': None})
        assert ok == {'day_offset': 1, 'weekdays': [3], 'from_hour': 17, 'to_hour': None}
        bad_hours = llm_planner.validate_interpretation(
            {'offset_dias': 7, 'dias_semana': None, 'hora_desde': 20, 'hora_hasta': 9})
        assert bad_hours == {'day_offset': None, 'weekdays': None, 'from_hour': None, 'to_hour': None}
        assert llm_planner.validate_interpretation({'otra': 'cosa'}) is None
        assert llm_planner.validate_interpretation('texto') is None

    def test_first_choice_must_be_among_the_top_scores(self):
        candidates = [{'slot': f'2030-01-10T{h:02d}:00:00', 'score': s}
                      for h, s in ((9, 0.1), (10, 0.9), (11, 0.8), (12, 0.7), (13, 0.2))]
        slot = lambda h: f'2030-01-10T{h:02d}:00:00'
        assert llm_planner.follows_scores([slot(10)], candidates)
        assert llm_planner.follows_scores([slot(12), slot(9)], candidates)      # 3.º mejor
        assert not llm_planner.follows_scores([slot(13), slot(10)], candidates)  # empieza por uno bajo
        tied = [{'slot': slot(h), 'score': 0.0} for h in (9, 10, 11, 12)]
        assert llm_planner.follows_scores([slot(12)], tied)                      # sin señal, todos valen

    def test_json_inside_code_fences_is_accepted(self):
        assert llm_planner._extract_json('```json\n{"a": 1}\n```') == {'a': 1}
        assert llm_planner._extract_json('Claro: {"a": 1} listo') == {'a': 1}
        assert llm_planner._extract_json('sin json') is None


# ------------------------------------------- las dos capas dentro del endpoint

@pytest.fixture
def fake_groq(monkeypatch):
    """Sustituye al servicio externo. `responder(prompt)` devuelve texto o una excepción."""
    calls = []

    def install(responder):
        class _Completions:
            def create(self, **kwargs):
                prompt = kwargs['messages'][0]['content']
                calls.append(prompt)
                out = responder(prompt)
                if isinstance(out, Exception):
                    raise out
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=out))])

        class _Client:
            def __init__(self, api_key=None):
                self.chat = SimpleNamespace(completions=_Completions())

        monkeypatch.setattr('apps.appointments.ai.Groq', _Client)
        return calls

    return install


def _ids_in(prompt):
    import re
    return [m.group(1) for line in prompt.splitlines() if (m := re.match(r'^(H\d+) \| ', line))]


def _tomorrow_free(barber, service):
    from apps.appointments.ai import _slots_for_date
    return set(_slots_for_date(barber, service, timezone.localdate() + timedelta(days=1)))


@pytest.mark.django_db
class TestSuggestEndpoint:
    def _post(self, api, barber, service, **extra):
        body = {'barber_id': barber.id, 'service_id': service.id, 'when': 'manana', **extra}
        return api.post('/api/appointments/suggest-slots/', body, format='json')

    def test_llm_decides_among_verified_slots(self, client_api, barber_user, service, fake_groq):
        def responder(prompt):
            ids = _ids_in(prompt)
            return json.dumps({'elegidos': [ids[1], ids[0]], 'mensaje': 'Te recomiendo estos.', 'consejo': 'Llega temprano.'})
        calls = fake_groq(responder)
        response = self._post(client_api, barber_user, service)
        assert response.status_code == 200
        assert response.data['decided_by'] == 'ia'
        assert response.data['message'] == 'Te recomiendo estos.'
        assert len(response.data['suggested_slots']) == 2
        assert set(response.data['suggested_slots']) <= _tomorrow_free(barber_user, service)
        assert len(calls) == 1

    def test_invented_slot_is_rejected_and_the_model_decides(self, client_api, barber_user, service, fake_groq):
        fake_groq(lambda p: json.dumps({'elegidos': ['H99'], 'mensaje': 'x', 'consejo': 'y'}))
        response = self._post(client_api, barber_user, service)
        assert response.data['decided_by'] in ('modelo', 'basico')
        assert response.data['suggested_slots']
        assert set(response.data['suggested_slots']) <= _tomorrow_free(barber_user, service)

    @pytest.mark.parametrize('reply', ['esto no es json', '', '{"elegidos": "H1"}', RuntimeError('caído')])
    def test_any_llm_failure_falls_back(self, client_api, barber_user, service, fake_groq, reply):
        fake_groq(lambda p: reply)
        response = self._post(client_api, barber_user, service)
        assert response.status_code == 200
        assert response.data['decided_by'] in ('modelo', 'basico')
        assert response.data['available'] is True
        assert response.data['message']

    def test_message_with_an_unchosen_hour_is_replaced(self, client_api, barber_user, service, fake_groq):
        def responder(prompt):
            return json.dumps({'elegidos': [_ids_in(prompt)[0]], 'mensaje': 'Hay a las 23:45 libre.', 'consejo': 'ok'})
        fake_groq(responder)
        response = self._post(client_api, barber_user, service)
        assert response.data['decided_by'] == 'ia'
        assert '23:45' not in response.data['message']

    def test_learned_model_decides_when_the_llm_is_down(self, client_api, client_user, barber_user, service, fake_groq):
        for days in (5, 12, 19):
            _past(client_user, barber_user, service, days, hour=17)
        fake_groq(lambda p: RuntimeError('caído'))
        response = self._post(client_api, barber_user, service)
        assert response.data['decided_by'] == 'modelo'
        assert 16 <= _hour(response.data['suggested_slots'][0]) <= 18

    def test_client_personal_data_is_not_sent_to_the_llm(self, client_api, client_user, barber_user, service, fake_groq):
        for days in (5, 12):
            _past(client_user, barber_user, service, days, hour=15)
        calls = fake_groq(lambda p: RuntimeError('caído'))
        self._post(client_api, barber_user, service)
        sent = ' '.join(calls)
        assert client_user.email not in sent and client_user.phone not in sent
        assert calls, 'el modelo debía haberse consultado'

    def test_llm_cannot_ignore_the_history_without_a_request(self, client_api, client_user, barber_user, service, fake_groq):
        # El cliente siempre agenda a las 17:00 y no escribió nada: si el modelo de
        # lenguaje empieza por el horario de menor puntaje, se rechaza su elección.
        for days in (5, 12, 19):
            _past(client_user, barber_user, service, days, hour=17)
        fake_groq(lambda p: json.dumps({'elegidos': [_ids_in(p)[-1], _ids_in(p)[0]], 'mensaje': 'x', 'consejo': 'y'}))
        response = self._post(client_api, barber_user, service)
        assert response.data['decided_by'] == 'modelo'
        assert 16 <= _hour(response.data['suggested_slots'][0]) <= 18

    def test_llm_may_depart_from_the_scores_when_the_client_asked(self, client_api, client_user, barber_user, service, fake_groq):
        for days in (5, 12, 19):
            _past(client_user, barber_user, service, days, hour=17)

        def responder(prompt):
            if 'Extrae SOLO' in prompt:
                return json.dumps({'offset_dias': 1, 'dias_semana': None, 'hora_desde': 8, 'hora_hasta': 22})
            ids = _ids_in(prompt)
            return json.dumps({'elegidos': [ids[-1]], 'mensaje': 'Como pediste.', 'consejo': 'ok'})
        fake_groq(responder)
        response = self._post(client_api, barber_user, service, when='custom',
                              description='mañana, lo más temprano que haya')
        assert response.data['decided_by'] == 'ia'

    def test_free_text_is_interpreted_by_the_llm(self, client_api, barber_user, service, fake_groq):
        def responder(prompt):
            if 'Extrae SOLO' in prompt:
                return json.dumps({'offset_dias': 1, 'dias_semana': None, 'hora_desde': 17, 'hora_hasta': 22})
            return json.dumps({'elegidos': [_ids_in(prompt)[0]], 'mensaje': 'Listo.', 'consejo': 'ok'})
        fake_groq(responder)
        response = self._post(client_api, barber_user, service, when='custom',
                              description='mañana en la noche, nada muy temprano')
        assert response.data['interpreted_by'] == 'ia'
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        assert all(s.startswith(tomorrow) and _hour(s) >= 17 for s in response.data['suggested_slots'])

    def test_free_text_falls_back_to_rules(self, client_api, barber_user, service, fake_groq):
        fake_groq(lambda p: RuntimeError('caído'))
        response = self._post(client_api, barber_user, service, when='custom',
                              description='mañana después de las 5pm')
        assert response.data['interpreted_by'] == 'reglas'
        assert response.data['available'] is True
        assert all(_hour(s) >= 17 for s in response.data['suggested_slots'])
