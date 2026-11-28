"""
Correo de bienvenida: confirma al cliente que su registro quedó hecho.

Usa la misma plantilla y el mismo envío seguro que los correos de citas
(`apps/appointments/notifications.py`): una falla al enviarlo nunca impide
que la cuenta se cree.
"""

from apps.appointments.notifications import _html, _send


def send_welcome_email(user) -> bool:
    """Confirma el registro de un usuario nuevo y lo invita a agendar su primera cita."""
    nombre = user.first_name or user.email
    rows = [('Nombre', user.get_full_name() or user.first_name or '—'), ('Correo', user.email)]
    if user.phone:
        rows.append(('Teléfono', user.phone))
    rows.append(('Tipo de cuenta', user.get_role_display()))
    text = (
        f"Hola {nombre},\n\n"
        f"¡Bienvenido a Barbería Cali! Tu cuenta quedó registrada con estos datos:\n\n"
        + ''.join(f"  {label}: {value}\n" for label, value in rows)
        + "\nYa puedes agendar tu primera cita: elige tu servicio, tu barbero y el horario que prefieras. "
          "También puedes pedirle a la IA que te sugiera uno.\n\n"
          "— Barbería Cali"
    )
    html = _html(
        kind='ok', badge='Registro confirmado', title='¡Bienvenido a Barbería Cali!',
        greeting=f'Hola {nombre},', intro='Tu cuenta quedó registrada con estos datos:',
        rows=rows,
        note='Elige tu servicio, tu barbero y el horario que prefieras. También puedes pedirle a la IA que te sugiera uno.',
        cta_label='Agendar mi primera cita', cta_path='/agendar')
    return _send(user.email, '¡Bienvenido a Barbería Cali! Tu registro está confirmado', text, html,
                 'bienvenida', f'usuario {user.pk}')
