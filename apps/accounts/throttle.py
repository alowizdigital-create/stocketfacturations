"""Blocage des connexions après plusieurs codes PIN faux.

En base (et non dans le cache) : en ligne, gunicorn tourne avec plusieurs
processus, un cache mémoire compterait les essais séparément dans chacun.
"""
from datetime import timedelta

from django.utils import timezone

from .models import LoginAttempt

WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_IP = 30


def client_ip(request):
    """Derrière Caddy, la vraie adresse est la DERNIÈRE de X-Forwarded-For
    (celle ajoutée par Caddy) ; les précédentes peuvent être inventées par
    le client."""
    if request is None:
        return ""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()[:45]
    return (request.META.get("REMOTE_ADDR") or "")[:45]


def _recent(**filters):
    return LoginAttempt.objects.filter(created_at__gte=timezone.now() - WINDOW, **filters)


def minutes_locked(email, ip):
    """0 si la connexion est permise, sinon le nombre de minutes à attendre."""
    email = (email or "").strip().lower()
    now = timezone.now()
    blocking = []
    if email:
        by_email = _recent(email=email).order_by("-created_at")
        if by_email.count() >= MAX_FAILURES_PER_EMAIL:
            blocking.append(by_email.values_list("created_at", flat=True)[MAX_FAILURES_PER_EMAIL - 1])
    if ip:
        by_ip = _recent(ip=ip).order_by("-created_at")
        if by_ip.count() >= MAX_FAILURES_PER_IP:
            blocking.append(by_ip.values_list("created_at", flat=True)[MAX_FAILURES_PER_IP - 1])
    if not blocking:
        return 0
    # Débloqué quand le plus ancien essai qui compte sort de la fenêtre.
    until = max(blocking) + WINDOW
    return max(1, int((until - now).total_seconds() // 60) + 1)


def record_failure(email, ip):
    LoginAttempt.objects.create(email=(email or "").strip().lower()[:254], ip=ip or "")
    # Ménage : on ne garde rien au-delà d'un jour.
    LoginAttempt.objects.filter(created_at__lt=timezone.now() - timedelta(days=1)).delete()


def clear_failures(email):
    LoginAttempt.objects.filter(email=(email or "").strip().lower()).delete()
