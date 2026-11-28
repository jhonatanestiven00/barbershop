from rest_framework import viewsets, permissions, views, response, status
from apps.accounts.permissions import IsAdmin
from apps.services.models import Category, Service
from apps.services.serializers import CategorySerializer, ServiceSerializer
from apps.services.ai import get_service_recommendation
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers as drf_serializers


def _admin_wants_inactive(request) -> bool:
    """El administrador del negocio puede pedir también lo desactivado (?include_inactive=1)."""
    user = request.user
    return (
        user.is_authenticated and user.is_admin
        and request.query_params.get('include_inactive') in ('1', 'true', 'True')
    )


class CategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CategorySerializer

    def get_queryset(self):
        queryset = Category.objects.all()
        if not _admin_wants_inactive(self.request):
            queryset = queryset.filter(is_active=True)
        return queryset

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            # El catálogo es público: se puede explorar sin sesión,
            # solo agendar requiere estar autenticado.
            return [permissions.AllowAny()]
        # Crear, editar y quitar categorías: solo el rol «admin» del negocio.
        return [IsAdmin()]

    def destroy(self, request, *args, **kwargs):
        category = self.get_object()
        if category.services.exists():
            # Tiene servicios: no se borra (se conservan sus citas), se desactiva.
            category.is_active = False
            category.save(update_fields=['is_active'])
            return response.Response({'detail': 'La categoría tiene servicios y se desactivó en lugar de borrarse.', 'deactivated': True})
        category.delete()
        return response.Response(status=status.HTTP_204_NO_CONTENT)


class ServiceViewSet(viewsets.ModelViewSet):
    serializer_class = ServiceSerializer

    def get_queryset(self):
        queryset = Service.objects.select_related('category')
        if not _admin_wants_inactive(self.request):
            queryset = queryset.filter(is_active=True)
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category__id=category)
        return queryset

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            # El catálogo es público: se puede explorar sin sesión,
            # solo agendar requiere estar autenticado.
            return [permissions.AllowAny()]
        # Agregar, editar y quitar servicios: solo el rol «admin» del negocio.
        return [IsAdmin()]

    def destroy(self, request, *args, **kwargs):
        service = self.get_object()
        if service.appointments.exists():
            # Tiene citas: no se borra (el historial se conserva), se desactiva.
            service.is_active = False
            service.save(update_fields=['is_active'])
            return response.Response({'detail': 'El servicio tiene citas y se desactivó en lugar de borrarse.', 'deactivated': True})
        service.delete()
        return response.Response(status=status.HTTP_204_NO_CONTENT)


class ServiceRecommendationView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary='Recomendar servicio con IA',
        request=inline_serializer(
            name='ServiceRecommendationRequest',
            fields={'description': drf_serializers.CharField()}
        ),
        responses={200: inline_serializer(
            name='ServiceRecommendationResponse',
            fields={
                'service_name': drf_serializers.CharField(),
                'reason': drf_serializers.CharField(),
                'tips': drf_serializers.CharField(),
                'service_id': drf_serializers.IntegerField(),
                'price': drf_serializers.CharField(),
                'duration': drf_serializers.IntegerField(),
                'category': drf_serializers.CharField(),
            }
        )}
    )
    def post(self, request):
        description = request.data.get('description')

        if not description:
            return response.Response(
                {'error': 'El campo description es requerido.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(description) < 5:
            return response.Response(
                {'error': 'La descripción es muy corta, sé más específico.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            recommendation = get_service_recommendation(description)
            return response.Response(recommendation)
        except Exception as e:
            return response.Response(
                {'error': 'No se pudo generar la recomendación. Intenta de nuevo.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )