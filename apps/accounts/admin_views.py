"""
Gestión de barberos y clientes por el administrador del negocio (rol «admin»).

Solo se pueden administrar cuentas de barbero y de cliente. Las cuentas con rol de
administrador o superusuario no aparecen aquí: ese rol se otorga únicamente desde el
sitio de administración de Django. No se borran cuentas (se conserva el historial de
citas): se desactivan.
"""

from rest_framework import filters, serializers, viewsets

from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin
from apps.accounts.serializers import RegisterSerializer, check_password_policy

MANAGED_ROLES = [User.Role.BARBER, User.Role.CLIENT]


class ManagedUserSerializer(serializers.ModelSerializer):
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, style={'input_type': 'password'})
    email = serializers.EmailField(required=True)
    # Campo explícito: así el mensaje de teléfono repetido lo da validate_phone (en español y claro).
    phone = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=15)
    role = serializers.ChoiceField(choices=[(r.value, r.label) for r in MANAGED_ROLES], required=False)

    class Meta:
        model = User
        fields = ['id', 'email', 'first_name', 'last_name', 'phone', 'image_url', 'role', 'role_display',
                  'is_active', 'date_joined', 'password']
        read_only_fields = ['id', 'date_joined']

    def validate_email(self, value):
        qs = User.objects.filter(email__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('Este correo ya está registrado.')
        return value

    def validate_phone(self, value):
        if not value:
            return None
        qs = User.objects.filter(phone=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('Este teléfono ya está registrado.')
        return value

    def validate(self, attrs):
        if attrs.get('password'):
            source = self.instance or User(
                email=attrs.get('email', ''), first_name=attrs.get('first_name', ''),
                last_name=attrs.get('last_name', ''), username=attrs.get('email', '').split('@')[0])
            check_password_policy(attrs['password'], source)
        if not self.instance:
            if not attrs.get('password'):
                raise serializers.ValidationError({'password': 'Define una contraseña inicial.'})
            if not attrs.get('first_name'):
                raise serializers.ValidationError({'first_name': 'Escribe el nombre.'})
            attrs.setdefault('role', User.Role.BARBER)
        elif 'role' in attrs and attrs['role'] != self.instance.role:
            raise serializers.ValidationError({'role': 'El rol de una cuenta no se cambia desde aquí.'})
        return attrs

    def create(self, validated_data):
        password = validated_data.pop('password')
        validated_data['username'] = RegisterSerializer._generate_username(validated_data['email'])
        return User.objects.create_user(password=password, **validated_data)

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        validated_data.pop('role', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


class ManagedUserViewSet(viewsets.ModelViewSet):
    """Barberos y clientes: listar, crear, editar y activar o desactivar."""
    serializer_class = ManagedUserSerializer
    permission_classes = [IsAdmin]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filter_backends = [filters.SearchFilter]
    search_fields = ['email', 'first_name', 'last_name', 'phone']

    def get_queryset(self):
        qs = User.objects.filter(role__in=MANAGED_ROLES).order_by('role', 'first_name', 'last_name')
        role = self.request.query_params.get('role')
        if role in MANAGED_ROLES:
            qs = qs.filter(role=role)
        active = self.request.query_params.get('active')
        if active in ('1', 'true'):
            qs = qs.filter(is_active=True)
        elif active in ('0', 'false'):
            qs = qs.filter(is_active=False)
        return qs
