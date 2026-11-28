from django.core.management.base import BaseCommand

from apps.appointments.notifications import REMINDER_HOURS_BEFORE, send_due_reminders


class Command(BaseCommand):
    help = (
        'Envía por correo el recordatorio de las citas que empiezan en las próximas '
        'horas (HU-07). Está pensado para ejecutarse de forma periódica, por ejemplo '
        'cada hora con cron o el Programador de tareas de Windows.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--hours', type=int, default=REMINDER_HOURS_BEFORE,
            help='Antelación del recordatorio en horas (por defecto %(default)s).',
        )

    def handle(self, *args, **options):
        sent = send_due_reminders(hours_before=options['hours'])
        self.stdout.write(self.style.SUCCESS(f'Recordatorios enviados: {sent}'))
