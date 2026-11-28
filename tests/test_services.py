import pytest

from apps.services.models import Service


def results(response):
    data = response.data
    return data['results'] if isinstance(data, dict) and 'results' in data else data


@pytest.mark.django_db
class TestCatalogPublic:
    def test_categories_public(self, api_client, category):
        assert api_client.get('/api/services/categories/').status_code == 200

    def test_services_public(self, api_client, service):
        assert api_client.get('/api/services/').status_code == 200

    def test_inactive_services_hidden(self, api_client, service):
        service.is_active = False
        service.save()
        assert all(s['id'] != service.id for s in results(api_client.get('/api/services/')))

    def test_filter_by_category(self, api_client, service, category):
        response = api_client.get(f'/api/services/?category={category.id}')
        assert [s['id'] for s in results(response)] == [service.id]


@pytest.mark.django_db
class TestCatalogWrite:
    def payload(self, category):
        return {'category': category.id, 'name': 'Nuevo', 'duration': 30, 'price': '20000.00'}

    def test_anonymous_cannot_create(self, api_client, category):
        response = api_client.post('/api/services/', self.payload(category), format='json')
        assert response.status_code == 401

    def test_client_cannot_create(self, client_api, category):
        response = client_api.post('/api/services/', self.payload(category), format='json')
        assert response.status_code == 403

    def test_admin_can_create(self, admin_api, category):
        response = admin_api.post('/api/services/', self.payload(category), format='json')
        assert response.status_code == 201
        assert Service.objects.filter(name='Nuevo').exists()


@pytest.mark.django_db
class TestRecommendValidation:
    def test_requires_auth(self, api_client):
        response = api_client.post('/api/services/recommend/', {'description': 'corte'}, format='json')
        assert response.status_code == 401

    def test_missing_description(self, client_api):
        assert client_api.post('/api/services/recommend/', {}, format='json').status_code == 400

    def test_too_short_description(self, client_api):
        response = client_api.post('/api/services/recommend/', {'description': 'ab'}, format='json')
        assert response.status_code == 400
