import secrets

from django.utils import timezone


def generate_reference(prefix, length=12):
    stamp = timezone.now().strftime("%y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3).upper()}"[:length + len(prefix) + 1]
