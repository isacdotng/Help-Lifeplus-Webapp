from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('hlp_contributions', '0006_enrollmentcharge_last_checked_at'),
    ]

    operations = [
        migrations.AlterField(
            model_name='enrollmentcharge',
            name='status',
            field=models.CharField(
                choices=[
                    ('initiated', 'Initiated'),
                    ('failed', 'Initialization failed'),
                    ('confirmed', 'Confirmed'),
                    ('duplicate', 'Duplicate—refund review'),
                    ('disputed', 'Disputed'),
                    ('reversed', 'Reversed'),
                ],
                default='initiated',
                max_length=20,
            ),
        ),
    ]
