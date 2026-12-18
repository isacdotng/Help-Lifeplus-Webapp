from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from accounts.email_context import get_email_branding

_MESSAGES = {
    'ledger_activated': 'Your {site_name} ledger is active.',
    'stage_progress_completed': 'Your {site_name} stage is complete.',
    'stage_advanced': 'Your {site_name} ledger has advanced to a new stage.',
    'payout_created': 'A {site_name} payout is awaiting review.',
    'payout_approved': 'Your {site_name} payout has been approved.',
    'payout_paid': 'Your {site_name} payout has been recorded as paid.',
}


def send_member_notification(*, member, event, context, idempotency_key):
    email = member.user.email
    if not email:
        raise ValueError('Member has no email address')
    branding = get_email_branding()
    message = _MESSAGES.get(event, 'Your {site_name} account has an update.').format(
        site_name=branding['site_name']
    )
    details = []
    for key in ('stage', 'ledger', 'reference'):
        if context.get(key):
            details.append(f'{key.title()}: {context[key]}')
    dashboard_url = f"{branding['site_url']}help-lifeplus/"
    body = '\n'.join([message, *details, '', f'Sign in at {dashboard_url} for details.'])
    html_body = render_to_string('emails/member_notification.html', {
        **branding,
        'member': member,
        'message': message,
        'details': [
            {'label': key.title(), 'value': context[key]}
            for key in ('stage', 'ledger', 'reference') if context.get(key)
        ],
        'dashboard_url': dashboard_url,
    })
    email_message = EmailMultiAlternatives(
        subject=f"{branding['site_name']} account update", body=body,
        from_email=settings.DEFAULT_FROM_EMAIL, to=[email],
        headers={'Message-ID': f'<hlp-{idempotency_key}@{settings.SITE_DOMAIN}>'},
    )
    email_message.attach_alternative(html_body, 'text/html')
    if email_message.send(fail_silently=False) != 1:
        raise RuntimeError('Notification email was not accepted by the mail backend')
