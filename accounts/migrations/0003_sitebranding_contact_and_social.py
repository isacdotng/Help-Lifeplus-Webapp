from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_sitebranding'),
    ]

    operations = [
        migrations.AddField(
            model_name='sitebranding',
            name='contact_address',
            field=models.TextField(
                blank=True,
                help_text='Public office or postal address.',
            ),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='contact_phone',
            field=models.CharField(
                blank=True,
                help_text='Public contact number, including the country code where applicable.',
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='facebook_url',
            field=models.URLField(blank=True),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='instagram_url',
            field=models.URLField(blank=True),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='linkedin_url',
            field=models.URLField(blank=True),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='twitter_url',
            field=models.URLField(blank=True, verbose_name='X (Twitter) URL'),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='whatsapp_url',
            field=models.URLField(
                blank=True,
                help_text='Use a complete link such as https://wa.me/2348000000000.',
            ),
        ),
        migrations.AddField(
            model_name='sitebranding',
            name='youtube_url',
            field=models.URLField(blank=True),
        ),
    ]
