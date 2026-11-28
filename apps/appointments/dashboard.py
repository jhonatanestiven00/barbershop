from datetime import timedelta

from django.db.models import Count, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.models import Appointment

CANCELLED = ['cancelled_client', 'cancelled_barber']
FUTURE_DAYS = 7  # días hacia adelante que muestra la serie, para ver lo ya agendado


def _row(a):
    return {
        'id': a.id,
        'client': a.client.get_full_name() or a.client.username,
        'barber': a.barber.get_full_name() or a.barber.username,
        'service': a.service.name,
        'start': timezone.localtime(a.start_datetime).isoformat(),
        'status': a.status,
    }


def get_dashboard_data(days=30):
    now = timezone.now()
    today = timezone.localdate()  # día en la zona horaria del negocio, no en UTC
    days = days if days in (7, 30, 90) else 30

    # ------------------------------------------------------------ hoy
    today_qs = Appointment.objects.filter(start_datetime__date=today).select_related('client', 'barber', 'service')
    today_rows = list(today_qs.order_by('start_datetime'))
    by_status_today = today_qs.values('status').annotate(total=Count('id'))
    daily_revenue = today_qs.filter(status='completed').aggregate(total=Sum('service__price'))['total'] or 0
    busiest = today_qs.exclude(status__in=CANCELLED).values(
        'barber__first_name', 'barber__last_name', 'barber__username'
    ).annotate(total=Count('id')).order_by('-total').first()

    # ------------------------------------------------------------ totales de siempre
    all_qs = Appointment.objects.all()
    pending = all_qs.filter(status='scheduled', start_datetime__gte=now).count()   # aún no llega la fecha
    overdue = all_qs.filter(status='scheduled', start_datetime__lt=now).count()    # pasó la hora y siguen agendadas
    completed = all_qs.filter(status='completed').count()
    cancelled = all_qs.filter(status__in=CANCELLED).count()
    total = all_qs.count()

    # ------------------------------------------------------------ mes en curso
    month_start = today.replace(day=1)
    month_completed = all_qs.filter(status='completed', start_datetime__date__gte=month_start)
    month_revenue = month_completed.aggregate(total=Sum('service__price'))['total'] or 0

    # ------------------------------------------------------------ serie en el tiempo
    start_day = today - timedelta(days=days - 1)
    end_day = today + timedelta(days=FUTURE_DAYS)
    series = {
        start_day + timedelta(days=i): {'completed': 0, 'pending': 0, 'cancelled': 0}
        for i in range((end_day - start_day).days + 1)
    }
    window = all_qs.filter(start_datetime__date__gte=start_day, start_datetime__date__lte=end_day)
    for start, status in window.values_list('start_datetime', 'status'):
        day = timezone.localtime(start).date()
        if day not in series:
            continue
        if status == 'completed':
            series[day]['completed'] += 1
        elif status in CANCELLED:
            series[day]['cancelled'] += 1
        else:
            series[day]['pending'] += 1

    # ------------------------------------------------------------ servicios más pedidos en la ventana (sin canceladas)
    top_services = (
        window.exclude(status__in=CANCELLED)
        .values('service__name').annotate(total=Count('id')).order_by('-total')[:5]
    )

    upcoming = [a for a in today_rows if a.status == 'scheduled' and a.start_datetime >= now][:5]

    return {
        'date': str(today),
        'days': days,
        'today': {
            'total_appointments': len(today_rows),
            'revenue': float(daily_revenue),
            'completed': sum(1 for a in today_rows if a.status == 'completed'),
            'pending': sum(1 for a in today_rows if a.status == 'scheduled'),
            'cancelled': sum(1 for a in today_rows if a.status in CANCELLED),
            'by_status': list(by_status_today),
            'busiest_barber': busiest,
            'upcoming_appointments': [_row(a) for a in upcoming],
            'appointments': [_row(a) for a in today_rows],
        },
        'totals': {
            'total': total,
            'pending': pending,
            'overdue': overdue,
            'completed': completed,
            'cancelled': cancelled,
            'cancel_rate': round(cancelled * 100 / total, 1) if total else 0,
        },
        'month': {
            'completed': month_completed.count(),
            'revenue': float(month_revenue),
            'top_services': [{'service': r['service__name'], 'total': r['total']} for r in top_services],
        },
        'timeline': [{'date': d.isoformat(), **v} for d, v in sorted(series.items())],
        'general': {
            'appointments_by_status': list(all_qs.values('status').annotate(total=Count('id'))),
            'users_by_role': list(User.objects.values('role').annotate(total=Count('id'))),
            'total_appointments': total,
        },
    }
