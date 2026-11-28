"""
Formateo de fechas en español.

`datetime.strftime('%A')/('%B')` depende del locale del sistema operativo,
no de `LANGUAGE_CODE` de Django — en Windows, sin el locale es_CO
instalado, esto devuelve los nombres en inglés ("Saturday", "september")
aunque toda la app esté en español. Se traduce a mano para no depender
de que el locale correcto esté instalado en cada máquina donde corra
el proyecto (incluida la de producción).
"""

from datetime import datetime

DIAS = {
    'Monday': 'lunes',
    'Tuesday': 'martes',
    'Wednesday': 'miércoles',
    'Thursday': 'jueves',
    'Friday': 'viernes',
    'Saturday': 'sábado',
    'Sunday': 'domingo',
}

MESES = {
    'January': 'enero',
    'February': 'febrero',
    'March': 'marzo',
    'April': 'abril',
    'May': 'mayo',
    'June': 'junio',
    'July': 'julio',
    'August': 'agosto',
    'September': 'septiembre',
    'October': 'octubre',
    'November': 'noviembre',
    'December': 'diciembre',
}


def format_date_es(dt: datetime, fmt: str) -> str:
    """
    Igual que `dt.strftime(fmt)`, pero traduce %A (día) y %B (mes) al
    español sin depender del locale del sistema operativo.
    """
    text = dt.strftime(fmt)
    for en, es in DIAS.items():
        text = text.replace(en, es)
    for en, es in MESES.items():
        text = text.replace(en, es)
    return text
