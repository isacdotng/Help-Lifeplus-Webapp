from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('hlp_contributions', '0005_enrollment_funding'),
    ]

    operations = [
        migrations.AddField(
            model_name='enrollmentcharge',
            name='last_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name='enrollmentcharge',
            index=models.Index(fields=['status', 'last_checked_at', 'created_at'], name='hlp_charge_recovery_idx'),
        ),
    ]
