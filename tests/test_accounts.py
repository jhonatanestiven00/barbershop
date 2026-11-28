import pytest

from apps.accounts.models import User
from tests.conftest import PASSWORD

REGISTER = {
    'email': 'nuevo@test.com',
    'first_name': 'Nuevo',
    'phone': '3111111111',
    'password': PASSWORD,
    'password2': PASSWORD,
}


@pytest.mark.django_db
class TestRegister:
    def test_register_without_username(self, api_client):
        response = api_client.post('/api/accounts/register/', REGISTER, format='json')
        assert response.status_code == 201
        user = User.objects.get(email='nuevo@test.com')
        assert user.username  # generado internamente
        assert user.role == 'client'

    def test_passwords_must_match(self, api_client):
        response = api_client.post(
            '/api/accounts/register/', {**REGISTER, 'password2': 'otra'}, format='json')
        assert response.status_code == 400

    def test_duplicate_email(self, api_client, client_user):
        response = api_client.post(
            '/api/accounts/register/', {**REGISTER, 'email': client_user.email}, format='json')
        assert response.status_code == 400
        assert 'email' in response.data

    def test_duplicate_phone(self, api_client, client_user):
        response = api_client.post(
            '/api/accounts/register/', {**REGISTER, 'phone': client_user.phone}, format='json')
        assert response.status_code == 400
        assert 'phone' in response.data

    def test_cannot_self_register_as_admin(self, api_client):
        response = api_client.post(
            '/api/accounts/register/', {**REGISTER, 'role': 'admin'}, format='json')
        assert response.status_code == 400
        assert not User.objects.filter(email='nuevo@test.com').exists()


@pytest.mark.django_db
class TestLogin:
    def test_login_with_email(self, api_client, client_user):
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.email, 'password': PASSWORD}, format='json')
        assert response.status_code == 200
        assert 'access' in response.data and 'refresh' in response.data

    def test_login_with_phone(self, api_client, client_user):
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.phone, 'password': PASSWORD}, format='json')
        assert response.status_code == 200

    def test_email_is_case_insensitive(self, api_client, client_user):
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.email.upper(), 'password': PASSWORD}, format='json')
        assert response.status_code == 200

    def test_wrong_password(self, api_client, client_user):
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.email, 'password': 'incorrecta'}, format='json')
        assert response.status_code == 400

    def test_unknown_user(self, api_client, db):
        response = api_client.post('/api/accounts/login/', {
            'identifier': 'nadie@test.com', 'password': PASSWORD}, format='json')
        assert response.status_code == 400

    def test_inactive_user(self, api_client, client_user):
        client_user.is_active = False
        client_user.save()
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.email, 'password': PASSWORD}, format='json')
        assert response.status_code == 400


@pytest.mark.django_db
class TestProfileAndUsers:
    def test_profile_requires_auth(self, api_client):
        assert api_client.get('/api/accounts/profile/').status_code == 401

    def test_get_profile(self, client_api, client_user):
        response = client_api.get('/api/accounts/profile/')
        assert response.status_code == 200
        assert response.data['email'] == client_user.email

    def test_update_profile(self, client_api, client_user):
        response = client_api.patch('/api/accounts/profile/', {'first_name': 'Otro'}, format='json')
        assert response.status_code == 200
        client_user.refresh_from_db()
        assert client_user.first_name == 'Otro'

    def test_user_list_forbidden_for_client(self, client_api):
        assert client_api.get('/api/accounts/users/').status_code == 403

    def test_user_list_allowed_for_admin(self, admin_api):
        assert admin_api.get('/api/accounts/users/').status_code == 200

    def test_barber_list_for_authenticated(self, client_api, barber_user):
        response = client_api.get('/api/accounts/barbers/')
        assert response.status_code == 200
        data = response.data['results'] if isinstance(response.data, dict) else response.data
        assert any(b['id'] == barber_user.id for b in data)


@pytest.mark.django_db
class TestStaleToken:
    """Un token vencido/inválido en el navegador no debe romper login ni registro."""

    def test_login_ignores_invalid_token(self, api_client, client_user):
        api_client.credentials(HTTP_AUTHORIZATION='Bearer token.invalido.x')
        response = api_client.post('/api/accounts/login/', {
            'identifier': client_user.email, 'password': PASSWORD}, format='json')
        assert response.status_code == 200

    def test_register_ignores_invalid_token(self, api_client):
        api_client.credentials(HTTP_AUTHORIZATION='Bearer token.invalido.x')
        response = api_client.post('/api/accounts/register/', REGISTER, format='json')
        assert response.status_code == 201


@pytest.mark.django_db
class TestRegistrationRoleAndWelcomeEmail:
    DATA = {'email': 'nuevo@test.com', 'first_name': 'Nuevo', 'last_name': 'Cliente', 'phone': '3150000001',
            'password': 'Prueba2026!', 'password2': 'Prueba2026!'}

    @pytest.mark.parametrize('role', ['barber', 'admin', 'superuser'])
    def test_public_registration_cannot_assign_privileged_roles(self, api_client, role):
        response = api_client.post('/api/accounts/register/', {**self.DATA, 'role': role}, format='json')
        assert response.status_code == 400
        assert not User.objects.filter(email='nuevo@test.com').exists()

    def test_welcome_email_is_sent_on_registration(self, api_client):
        from django.core import mail
        mail.outbox.clear()
        response = api_client.post('/api/accounts/register/', self.DATA, format='json')
        assert response.status_code == 201
        assert User.objects.get(email='nuevo@test.com').role == 'client'
        assert len(mail.outbox) == 1
        sent = mail.outbox[0]
        assert sent.to == ['nuevo@test.com'] and 'bienvenido' in sent.subject.lower()
        assert 'BARBER SHOP' in sent.alternatives[0][0]

    def test_registration_survives_email_failure(self, api_client, monkeypatch):
        def boom(*args, **kwargs):
            raise OSError('SMTP caído')
        monkeypatch.setattr('apps.appointments.notifications.EmailMultiAlternatives', boom)
        response = api_client.post('/api/accounts/register/', self.DATA, format='json')
        assert response.status_code == 201
        assert User.objects.filter(email='nuevo@test.com').exists()


@pytest.mark.django_db
class TestPasswordPolicy:
    """Mínimo de 8 caracteres con número, mayúscula y símbolo; sin claves comunes ni parecidas a los datos."""

    @pytest.mark.parametrize('weak, expected', [
        ('1234', '8'),                      # muy corta
        ('Ab1!', '8'),                      # 4 caracteres aunque cumpla la composición
        ('abcdefg1!', 'mayúscula'),
        ('Abcdefgh!', 'número'),
        ('Abcdefgh1', 'símbolo'),
        ('12345678', 'mayúscula'),          # solo números
    ])
    def test_register_rejects_weak_passwords(self, api_client, weak, expected):
        r = api_client.post('/api/accounts/register/', {**REGISTER, 'password': weak, 'password2': weak}, format='json')
        assert r.status_code == 400
        assert expected in ' '.join(r.data['password'])
        assert not User.objects.filter(email=REGISTER['email']).exists()

    def test_register_rejects_a_common_password(self, api_client):
        r = api_client.post('/api/accounts/register/', {**REGISTER, 'password': 'password', 'password2': 'password'}, format='json')
        assert r.status_code == 400 and r.data['password']

    def test_register_rejects_a_password_similar_to_the_email(self, api_client):
        data = {**REGISTER, 'email': 'juan.perez@test.com', 'password': 'Juan.Perez1!', 'password2': 'Juan.Perez1!'}
        r = api_client.post('/api/accounts/register/', data, format='json')
        assert r.status_code == 400 and r.data['password']

    @pytest.mark.parametrize('ok', ['Abcdef1!', 'Clave-Segura-77', 'Otra-Clave-Valida-9'])
    def test_register_accepts_strong_passwords(self, api_client, ok):
        r = api_client.post('/api/accounts/register/', {**REGISTER, 'password': ok, 'password2': ok}, format='json')
        assert r.status_code == 201, r.data
