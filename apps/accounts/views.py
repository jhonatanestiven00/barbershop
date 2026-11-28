from rest_framework import generics, permissions, filters, response
from apps.accounts.serializers import (
    RegisterSerializer,
    UserSerializer,
    EmailOrPhoneTokenObtainPairSerializer,
)
from apps.accounts.models import User
from apps.accounts.notifications import send_welcome_email
from apps.accounts.permissions import IsAdmin, IsSuperUser


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    # Sin autenticación previa: un token vencido o inválido que el navegador
    # siga enviando no debe bloquear el registro con un 401.
    authentication_classes = []

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def perform_create(self, serializer):
        user = serializer.save()
        # Confirmación de registro por correo; una falla de envío no impide el registro.
        send_welcome_email(user)


class EmailOrPhoneLoginView(generics.GenericAPIView):
    serializer_class = EmailOrPhoneTokenObtainPairSerializer
    permission_classes = [permissions.AllowAny]
    # Igual que el registro: DRF intenta autenticar el header Authorization
    # ANTES de revisar permisos, así que un token vencido en el navegador
    # hacía fallar el login con 401 aunque las credenciales fueran correctas.
    authentication_classes = []

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return response.Response(serializer.validated_data)


class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user


class UserListView(generics.ListAPIView):
    serializer_class = UserSerializer
    permission_classes = [IsAdmin]
    filter_backends = [filters.SearchFilter]
    search_fields = ['username', 'email', 'first_name', 'last_name']

    def get_queryset(self):
        queryset = User.objects.all()
        role = self.request.query_params.get('role')
        if role:
            queryset = queryset.filter(role=role)
        return queryset


class BarberListView(generics.ListAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = User.objects.filter(role=User.Role.BARBER)