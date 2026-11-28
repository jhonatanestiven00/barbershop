from django.shortcuts import get_object_or_404
from rest_framework import serializers, viewsets, permissions
from apps.schedules.models import Schedule
from apps.schedules.serializers import ScheduleSerializer
from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin, IsAdminOrBarber
from drf_spectacular.utils import extend_schema_view, extend_schema


@extend_schema_view(
    list=extend_schema(summary='Listar horarios'),
    retrieve=extend_schema(summary='Ver horario'),
    create=extend_schema(summary='Crear horario'),
    update=extend_schema(summary='Actualizar horario'),
    destroy=extend_schema(summary='Eliminar horario'),
)
class ScheduleViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduleSerializer

    def get_queryset(self):
        user = self.request.user
        if user.is_barber:
            return Schedule.objects.filter(barber=user)
        if user.is_admin:
            # El administrador del negocio ve (y puede editar) el horario de todos los barberos.
            qs = Schedule.objects.select_related('barber')
            barber = self.request.query_params.get('barber')
            return qs.filter(barber_id=barber) if barber else qs
        return Schedule.objects.filter(is_active=True)

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [permissions.IsAuthenticated()]
        elif self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [IsAdminOrBarber()]
        return [IsAdmin()]

    def perform_create(self, serializer):
        # Un barbero solo puede crear horarios para sí mismo. get_queryset
        # ya limita list/retrieve/update/destroy a sus propias filas; esto
        # cubre el caso de create, que no pasa por ese queryset.
        user = self.request.user
        if user.is_admin:
            barber = get_object_or_404(User, pk=self.request.data.get('barber'), role=User.Role.BARBER)
        else:
            barber = user
        if Schedule.objects.filter(barber=barber, day=serializer.validated_data.get('day')).exists():
            raise serializers.ValidationError({'day': 'Ese día ya tiene un horario; edítalo en lugar de crear otro.'})
        serializer.save(barber=barber)
