from django.conf import settings
from django.core.mail import EmailMessage

_MESSAGES = {
    'ledger_activated': 'Your Help-LifePlus ledger is active.',
    'stage_progress_completed': 'Your Help-LifePlus stage is complete.',
    'stage_advanced': 'Your Help-LifePlus ledger has advanced to a new stage.',
    'payout_created': 'A Help-LifePlus payout is awaiting review.',
    'payout_approved': 'Your Help-LifePlus payout has been approved.',
    'payout_paid': 'Your Help-LifePlus payout has been recorded as paid.',
}


def send_member_notification(*, member, event, context, idempotency_key):
    email = member.user.email
    if not email:
        raise ValueError('Member has no email address')
    message = _MESSAGES.get(event, 'Your Help-LifePlus account has an update.')
    details = []
    for key in ('stage', 'ledger', 'reference'):
        if context.get(key):
            details.append(f'{key.title()}: {context[key]}')
    body = '\n'.join([message, *details, '', f'Sign in at https://{settings.SITE_DOMAIN}/help-lifeplus/ for details.'])
    email_message = EmailMessage(
        subject='Help-LifePlus account update', body=body,
        from_email=settings.DEFAULT_FROM_EMAIL, to=[email],
        headers={'Message-ID': f'<hlp-{idempotency_key}@{settings.SITE_DOMAIN}>'},
    )
    if email_message.send(fail_silently=False) != 1:
        raise RuntimeError('Notification email was not accepted by the mail backend')
