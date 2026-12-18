from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def display_legacy_banks(apps, schema_editor):
    application = apps.get_model('members', 'MembershipApplication')
    names = {
        'ACCESS': 'Access Bank', 'CITIBANK': 'Citibank Nigeria', 'ECOBANK': 'Ecobank Nigeria',
        'FIDELITY': 'Fidelity Bank', 'FCMB': 'First City Monument Bank', 'FSDH': 'FSDH Merchant Bank',
        'GTB': 'Guaranty Trust Bank', 'HERITAGE': 'Heritage Bank', 'KEYSTONE': 'Keystone Bank',
        'POLARIS': 'Polaris Bank', 'PROVIDUS': 'Providus Bank', 'STANBIC': 'Stanbic IBTC Bank',
        'STANDARD': 'Standard Chartered Bank', 'STERLING': 'Sterling Bank', 'SUNTRUST': 'SunTrust Bank',
        'TITAN': 'Titan Trust Bank', 'UBA': 'United Bank for Africa', 'UNION': 'Union Bank',
        'UNITY': 'Unity Bank', 'WEMA': 'Wema Bank', 'ZENITH': 'Zenith Bank',
    }
    for code, name in names.items():
        application.objects.filter(bank_name=code).update(bank_name=name)


class Migration(migrations.Migration):
    dependencies = [
        ('members', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='membershipapplication', name='bank_name',
            field=models.CharField(blank=True, help_text='Bank selected for payouts', max_length=150, null=True),
        ),
        migrations.AlterField(
            model_name='membershipapplication', name='account_name',
            field=models.CharField(blank=True, help_text='Name returned by the bank', max_length=150, null=True),
        ),
        migrations.AddField(
            model_name='membershipapplication', name='bank_code', field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name='membershipapplication', name='bank_verification_status',
            field=models.CharField(choices=[('legacy', 'Not checked (existing application)'), ('verified', 'Verified'), ('review_required', 'Payout review required'), ('cleared', 'Reviewed and cleared')], default='legacy', max_length=20),
        ),
        migrations.AddField(
            model_name='membershipapplication', name='bank_verified_at', field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='membershipapplication', name='bank_reviewed_at', field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='membershipapplication', name='bank_reviewed_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reviewed_bank_applications', to=settings.AUTH_USER_MODEL),
        ),
        migrations.CreateModel(
            name='MembershipApplicationDraft',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('data', models.JSONField(default=dict)),
                ('profile_picture', models.ImageField(blank=True, upload_to='member_pictures/drafts/')),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='membership_application_draft', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.RunPython(display_legacy_banks, migrations.RunPython.noop),
    ]
