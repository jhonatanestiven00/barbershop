from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from apps.accounts import views
from apps.accounts.admin_views import ManagedUserViewSet

router = DefaultRouter()
router.register('manage/users', ManagedUserViewSet, basename='managed-user')

urlpatterns = [
    path('register/', views.RegisterView.as_view(), name='register'),
    path('login/', views.EmailOrPhoneLoginView.as_view(), name='login'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('profile/', views.ProfileView.as_view(), name='profile'),
    path('users/', views.UserListView.as_view(), name='user-list'),
    path('barbers/', views.BarberListView.as_view(), name='barber-list'),
    path('', include(router.urls)),
]