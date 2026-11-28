# Barbershop API

API REST para la gestión de citas de una barbería (Santiago de Cali), desarrollada con Django REST Framework. Cubre catálogo de servicios, horarios de barberos, agendamiento con reglas de negocio deterministas, y un módulo de recomendaciones con IA que sugiere horarios y personaliza el mensaje al cliente según su historial.

## Stack tecnológico

- Python 3.12
- Django 6.0
- Django REST Framework + SimpleJWT (autenticación por token)
- PostgreSQL (SQLite funciona para desarrollo local sin configurar nada)
- Groq API (`openai/gpt-oss-120b`) — solo para redactar mensajes en lenguaje natural; la disponibilidad y las recomendaciones siempre se calculan de forma determinista contra la base de datos
- drf-spectacular (documentación OpenAPI / Swagger)
- django-cors-headers

## Apps

| App | Responsabilidad |
|---|---|
| `apps.accounts` | Usuario personalizado (login con correo o teléfono, roles), registro, perfil |
| `apps.services` | Categorías y catálogo de servicios |
| `apps.schedules` | Horario semanal de cada barbero (autogestionado por el barbero) |
| `apps.appointments` | Citas, disponibilidad, sugerencia de horarios con IA, perfil de preferencias del cliente, dashboard |

## Instalación local

1. Crea el entorno virtual:
   ```bash
   python -m venv venv
   venv\Scripts\activate          # Windows
   source venv/bin/activate       # Linux/Mac
   ```

2. Instala dependencias:
   ```bash
   pip install -r requirements/base.txt
   ```

3. Crea el archivo `.env` en la raíz del proyecto (`BACK/barbershop/.env`):
   ```
   SECRET_KEY=una-clave-secreta
   DEBUG=True
   ALLOWED_HOSTS=localhost,127.0.0.1
   CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
   DATABASE_URL=postgres://usuario:password@localhost:5432/barbershop
   GROQ_API_KEY=tu-api-key-de-groq
   ```
   Sin `GROQ_API_KEY` la app sigue funcionando: la disponibilidad se calcula igual, solo el mensaje de la IA cae a un texto genérico de respaldo.

4. Corre las migraciones:
   ```bash
   python manage.py migrate
   ```

5. Crea el superusuario:
   ```bash
   python manage.py createsuperuser
   ```

6. Inicia el servidor:
   ```bash
   python manage.py runserver
   ```

### Para probar desde otro dispositivo en la misma red (celular, etc.)

```bash
python manage.py runserver 0.0.0.0:8000
```

y agrega la IP de tu máquina (ej. `192.168.1.17`) tanto a `ALLOWED_HOSTS` como a `CORS_ALLOWED_ORIGINS` en el `.env`. También necesitas una regla de firewall que permita el puerto 8000 en entrada.

## Documentación interactiva

- Swagger UI: `http://localhost:8000/api/docs/`
- ReDoc: `http://localhost:8000/api/redoc/`
- Admin: `http://localhost:8000/admin/`

## Endpoints principales

Todos bajo el prefijo `/api/`.

### Cuentas (`/api/accounts/`)

| Método | Endpoint | Descripción |
|---|---|---|
| POST | `register/` | Registro (nombre, correo, teléfono, contraseña) |
| POST | `login/` | Login con correo **o** teléfono + contraseña |
| POST | `token/refresh/` | Refrescar el access token |
| GET/PATCH | `profile/` | Perfil del usuario autenticado |
| GET | `barbers/` | Lista pública de barberos |
| GET | `users/` | Lista de usuarios (admin) |

### Servicios (`/api/services/`)

| Método | Endpoint | Descripción |
|---|---|---|
| GET | `categories/` | Categorías del catálogo |
| GET | `` | Lista de servicios (pública, sin login) |
| GET | `recommend/` | Recomendación de servicio a partir de una descripción libre (IA) |

### Horarios (`/api/schedules/`)

CRUD estándar; cada barbero solo puede ver/crear/editar **su propio** horario (el campo `barber` es de solo lectura en el serializer, no se puede suplantar desde el cliente).

### Citas (`/api/appointments/`)

| Método | Endpoint | Descripción |
|---|---|---|
| GET/POST | `` | Listar (filtrado por rol) / crear cita |
| PATCH | `{id}/status/` | Cambiar estado: `scheduled`, `completed`, `cancelled_client`, `cancelled_barber` |
| POST | `{id}/cancel/` | El cliente cancela **su propia** cita agendada (queda como `cancelled_client`, no se borra). Solo hasta 1 hora antes |
| GET | `availability/` | Horarios disponibles de un barbero en una fecha puntual. Solo devuelve horarios realmente agendables: respeta la anticipación mínima/máxima y excluye los que se cruzan con otras citas del cliente o superan su límite diario |
| GET | `availability/month/` | Estado de cada día del mes (disponible / lleno / cerrado), para el calendario |
| POST | `suggest-slots/` | Sugiere horarios (Hoy / Mañana / Fin de semana / descripción libre) libres reales; sobre ellos deciden la IA (modelo de afinidad horaria + modelo de lenguaje, ver "IA en el agendamiento") y la respuesta indica con `decided_by` quién eligió |
| GET | `preferences/` | Perfil de preferencias del cliente autenticado, inferido de su historial real de citas (servicio y barbero favoritos, franja horaria preferida) |
| GET | `dashboard/` | Métricas administrativas |

## Roles del sistema

| Rol | Permisos |
|---|---|
| Superusuario | Acceso total |
| Admin | Gestión completa |
| Barbero | Ve y gestiona sus propias citas y su propio horario |
| Cliente | Agenda y ve sus propias citas |

La autorización de la app se hace con el campo `role` propio (`apps/accounts/permissions.py`), no con el sistema de grupos/permisos nativo de Django — ese queda inerte y oculto del admin a propósito.

## Reglas de negocio (agendamiento)

- No se pueden agendar citas en fechas pasadas.
- Anticipación mínima de **1 hora**.
- Anticipación máxima de **30 días**.
- El barbero debe trabajar ese día y la cita debe caer dentro de su horario.
- Un cliente no puede tener más de **2 citas el mismo día**.
- No se permiten conflictos de horario, ni para el barbero ni para el cliente.
- El cliente puede cancelar su cita hasta **1 hora antes**; el horario queda libre y el barbero la ve como "Cancelada por cliente". Cada cita expone `can_cancel` para que el frontend sepa si mostrar el botón.
- Estados de una cita: `scheduled` (agendada, estado por defecto) → `completed`, `cancelled_client` o `cancelled_barber`. El cliente solo ve "Agendada" o "Cancelada"; el barbero ve el detalle completo.

## Módulo de perfiles personalizados (`apps/appointments/preferences.py`)

Infiere el perfil del cliente a partir de su historial real de citas (servicio y barbero más elegidos, franja horaria preferida), sin encuestas. Ese perfil prioriza el orden de los horarios sugeridos y se le explica al cliente en el mensaje de la IA ("...que son en la tarde, como prefieres"), siguiendo el mismo principio del resto del proyecto: la IA nunca inventa datos, solo redacta sobre hechos ya calculados.

## IA en el agendamiento (`preference_model.py`, `llm_planner.py`)

La disponibilidad se calcula siempre de forma determinista. Sobre esos horarios libres, la IA decide en dos capas:

1. **Modelo de afinidad horaria (`preference_model.py`)**, aprendido del historial: densidad con núcleo gaussiano sobre la hora de las citas del cliente, factor de día de la semana, peso por antigüedad (vida media de 90 días), contracción bayesiana hacia los hábitos de los demás clientes (arranque en frío) y una bonificación a los horarios pegados a otra cita del barbero. Selección final con relevancia marginal máxima para no ofrecer horarios casi iguales. Sin ninguna señal devuelve `None` y se usa el muestreo básico por franjas.
2. **Modelo de lenguaje (`llm_planner.py`, `openai/gpt-oss-120b` por Groq)**: interpreta el texto libre (día, días de la semana, rango de horas) y elige y ordena hasta cuatro horarios entre los candidatos ya verificados, con su puntaje. El sistema valida toda la respuesta (solo ids de la lista enviada, sin repetidos, JSON bien formado, el mensaje no puede nombrar una hora no elegida). Si falla o responde algo inválido, decide el modelo de afinidad. No se envía nombre, teléfono ni correo del cliente.

La respuesta de `suggest-slots/` incluye `decided_by` (`ia`, `modelo` o `basico`) e `interpreted_by` (`ia` o `reglas`, solo con texto libre). Las pruebas (`test_ai_planner.py`) simulan al modelo de lenguaje y un fixture automático impide que cualquier prueba llame al Groq real.

## Notificaciones por correo (`apps/appointments/notifications.py`)

HU-07: el cliente recibe un correo al **agendar** (confirmación), al **cancelar** la cita (él mismo o el barbero) y un **recordatorio** cuando faltan 24 horas o menos. Una falla al enviar nunca bloquea la operación. Sin `EMAIL_HOST_USER` los correos se imprimen en la consola del servidor.

El recordatorio no se envía solo: hay que ejecutar periódicamente (por ejemplo cada hora, con cron o el Programador de tareas de Windows):

```bash
python manage.py send_appointment_reminders
```

Con Docker no hace falta programarlo a mano: `docker compose up` levanta también el servicio `reminders`, que ejecuta este comando cada hora.

Es idempotente: cada cita se marca con `reminder_sent_at` al enviarse (campo nuevo, requiere `python manage.py migrate`). Se omiten las citas agendadas con menos de 24 horas de anticipación, porque el cliente acaba de recibir la confirmación.

## Tests

```bash
python -m pytest tests/ -v
```

Usa pytest + pytest-django con una base de datos de pruebas separada (la de desarrollo no se toca). Las fixtures compartidas están en `tests/conftest.py`; las fechas se generan dinámicamente (`future_slot()`), así que las pruebas no caducan con el tiempo.

| Archivo | Qué cubre |
|---|---|
| `test_accounts.py` | Registro (sin username, correo/teléfono duplicados, rol protegido), login por correo o teléfono, perfil, permisos de listados |
| `test_services.py` | Catálogo público, filtro por categoría, escritura solo para admin, validación de `recommend` |
| `test_appointments.py` | Reglas de agendamiento, visibilidad por rol, cancelación del cliente y `can_cancel`, cambio de estado, disponibilidad, preferencias, correo de confirmación |
| `test_notifications.py` | Aviso de cancelación (cliente y barbero), recordatorio 24 h antes (ventana, idempotencia, reintento, omisiones) y comando `send_appointment_reminders` |
| `test_concurrency.py` | Reservas simultáneas por el mismo horario (dos clientes, doble envío, citas cruzadas con dos barberos). Solo corre en PostgreSQL: SQLite ignora los bloqueos de fila |
| `test_ai_planner.py` | Modelo de afinidad horaria, validación de lo que devuelve el modelo de lenguaje, respaldo ante fallas y no envío de datos personales |

Crear y reprogramar una cita valida y guarda dentro de una transacción que bloquea la fila del barbero y la del cliente (`apps/appointments/locking.py`), para que dos solicitudes simultáneas no pasen ambas la validación de cruces.

Las pruebas no llaman a la API de Groq: la respuesta del modelo se simula (`fake_groq`) y un fixture automático bloquea cualquier llamada real. La integración con el modelo real se comprobó aparte, con datos ficticios (`Resultado pruebas/Evidencias 2026-11-14/ia/`).

## Variables de entorno

| Variable | Descripción |
|---|---|
| `SECRET_KEY` | Clave secreta de Django |
| `DEBUG` | Modo debug (`True`/`False`) |
| `ALLOWED_HOSTS` | Hosts permitidos, separados por coma |
| `CORS_ALLOWED_ORIGINS` | Orígenes permitidos para el frontend, separados por coma |
| `DATABASE_URL` | URL de conexión a PostgreSQL |
| `GROQ_API_KEY` | API key de Groq (opcional; sin ella, mensajes de respaldo) |
