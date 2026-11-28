import re

from django.core.exceptions import ValidationError


class PasswordCompositionValidator:
    """Exige al menos un número, una letra mayúscula y un símbolo (política de la aplicación)."""

    def validate(self, password, user=None):
        errors = []
        if not re.search(r'\d', password):
            errors.append(ValidationError('La contraseña debe incluir al menos un número.', code='password_no_number'))
        if not re.search(r'[A-ZÁÉÍÓÚÑÜ]', password):
            errors.append(ValidationError('La contraseña debe incluir al menos una letra mayúscula.', code='password_no_upper'))
        if not re.search(r'[^\w\s]|_', password):
            errors.append(ValidationError('La contraseña debe incluir al menos un símbolo (por ejemplo ! # + - _).', code='password_no_symbol'))
        if errors:
            raise ValidationError(errors)

    def get_help_text(self):
        return 'Debe incluir un número, una mayúscula y un símbolo.'
