from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("hlp_contributions", "0004_contribution_payment_reference_and_more"),
        ("hlp_ledgers", "0003_workflowlock"),
        ("members", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="contribution",
            name="source_member",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="help_lifeplus_contributions_made", to=settings.HELP_LIFEPLUS_MEMBER_MODEL),
        ),
        migrations.AddConstraint(
            model_name="contribution",
            constraint=models.UniqueConstraint(fields=("beneficiary_ledger", "stage", "source_member"), condition=Q(status="completed", source_member__isnull=False), name="hlp_distinct_source_per_stage"),
        ),
        migrations.CreateModel(
            name="EnrollmentCharge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("application_key", models.CharField(max_length=50)),
                ("reference", models.CharField(max_length=100, unique=True)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=15)),
                ("admin_amount", models.DecimalField(decimal_places=2, max_digits=15)),
                ("programme_amount", models.DecimalField(decimal_places=2, max_digits=15)),
                ("provider_fee", models.DecimalField(decimal_places=2, default=0, max_digits=15)),
                ("currency", models.CharField(default="NGN", max_length=3)),
                ("status", models.CharField(choices=[("initiated", "Initiated"), ("confirmed", "Confirmed"), ("duplicate", "Duplicate—refund review"), ("disputed", "Disputed"), ("reversed", "Reversed")], default="initiated", max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("ledger", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="enrollment_charge", to="hlp_ledgers.ledger")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="help_lifeplus_charges", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "hlp_enrollment_charge"},
        ),
        migrations.AddConstraint(
            model_name="enrollmentcharge",
            constraint=models.UniqueConstraint(fields=("user",), condition=Q(status="confirmed"), name="hlp_one_confirmed_charge_per_user"),
        ),
        migrations.AddConstraint(
            model_name="enrollmentcharge",
            constraint=models.CheckConstraint(condition=Q(amount__gte=0, admin_amount__gte=0, programme_amount__gte=0, provider_fee__gte=0), name="hlp_charge_amounts_nonnegative"),
        ),
        migrations.CreateModel(
            name="ReservedCredit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ordinal", models.PositiveSmallIntegerField()),
                ("amount", models.DecimalField(decimal_places=2, max_digits=15)),
                ("status", models.CharField(choices=[("reserved", "Reserved for future stage"), ("pending", "Released, awaiting recipient"), ("allocated", "Allocated"), ("cancelled", "Cancelled after reversal")], default="reserved", max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("released_at", models.DateTimeField(blank=True, null=True)),
                ("contribution", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reserved_credit", to="hlp_contributions.contribution")),
                ("ledger", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reserved_credits", to="hlp_ledgers.ledger")),
                ("stage", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reserved_credits", to="hlp_ledgers.stage")),
            ],
            options={"db_table": "hlp_reserved_credit"},
        ),
        migrations.AddConstraint(
            model_name="reservedcredit",
            constraint=models.UniqueConstraint(fields=("ledger", "ordinal"), name="hlp_unique_credit_ordinal"),
        ),
        migrations.AddConstraint(
            model_name="reservedcredit",
            constraint=models.UniqueConstraint(fields=("ledger", "stage"), name="hlp_unique_credit_stage"),
        ),
        migrations.AddConstraint(
            model_name="reservedcredit",
            constraint=models.CheckConstraint(condition=Q(amount__gt=0), name="hlp_credit_amount_positive"),
        ),
    ]
