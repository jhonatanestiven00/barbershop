"""
Protección contra reservas simultáneas.

Las reglas de agendamiento 6, 7 y 8 (límite de dos citas por día y cruces de
horario del barbero y del cliente) se validan consultando las citas
existentes y después se guarda la nueva. Entre la consulta y el guardado hay
una ventana en la que otra solicitud puede crear una cita en el mismo horario:
dos clientes que piden el mismo turno al mismo tiempo pasarían ambos la
validación y se guardarían las dos citas.

Para cerrar esa ventana, validar y guardar se ejecutan dentro de una misma
transacción que primero bloquea la fila del barbero y la del cliente
(`SELECT ... FOR UPDATE`). Una segunda solicitud sobre el mismo barbero o el
mismo cliente espera a que la primera termine y, al validar, ya ve su cita.
Las filas se bloquean siempre en el mismo orden (por id) para que dos
solicitudes nunca queden esperándose entre sí.

Es una defensa a nivel de aplicación. Una restricción de exclusión de
PostgreSQL sobre el rango de la cita sería la defensa a nivel de datos.
"""

from django.db import transaction

from apps.accounts.models import User


def lock_users(*user_ids):
    """
    Bloquea las filas de los usuarios indicados hasta que termine la
    transacción actual. Debe llamarse dentro de `transaction.atomic()`.
    Ignora ids vacíos o inválidos: de esos se encarga la validación normal.
    """
    ids = set()
    for value in user_ids:
        try:
            ids.add(int(value))
        except (TypeError, ValueError):
            continue
    if not ids:
        return
    assert transaction.get_connection().in_atomic_block, 'lock_users requiere una transacción'
    list(
        User.objects.select_for_update()
        .filter(pk__in=ids)
        .order_by('pk')
        .values_list('pk', flat=True)
    )
