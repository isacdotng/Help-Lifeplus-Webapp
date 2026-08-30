from django.db import models, transaction
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta

User = get_user_model()

class PaymentAccount(models.Model):

    # PLAN_CHOICES = [
    #     ('Regular', 'Regular Savings'),
    #     ('Investment', 'Investment Savings'),
    #     ('Children', 'Children Savings'),
    # ]

    PLAN_CHOICES = [
        ('Ordinary', 'Ordinary Savings'),
        ('Special', 'Special Savings'),
    ]

    plan_type = models.CharField(max_length=50, choices=PLAN_CHOICES, unique=True)
    account_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=50)
    bank_name = models.CharField(max_length=255)

    def __str__(self):
        return f"{self.bank_name} - {self.account_number} ({self.get_plan_type_display()})"


class SavingsPlan(models.Model):
    # PLAN_CHOICES = [
    #     ('Regular', 'Regular Savings'),
    #     ('Investment', 'Investment Savings'),
    #     ('Children', 'Children Savings'),
    # ]
    PLAN_CHOICES = [
        ('Ordinary', 'Ordinary Savings'),
        ('Special', 'Special Savings'),
    ]

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('matured', 'Matured'),
        ('closed', 'Closed'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    plan_type = models.CharField(max_length=50, choices=PLAN_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    interest_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    payment_account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="savings_plans")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    maturity_date = models.DateField(null=True, blank=True)
    last_transaction_date = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if not self.payment_account:
            self.payment_account = PaymentAccount.objects.get(plan_type=self.plan_type)

        if not self.maturity_date:
            self.maturity_date = timezone.now().date() + timedelta(days=730)  # 2 years restriction

        if self.interest_rate == 0.00:
            self.interest_rate = 10.00  # 10% interest for investment plans

        super().save(*args, **kwargs)

    def calculate_interest(self):
        """Calculate interest earned on this plan's balance at its rate."""
        return self.amount * (self.interest_rate / 100)

    def __str__(self):
        return f"{self.user.first_name} {self.user.last_name} - {self.plan_type}"


class SavingsTransaction(models.Model):
    TRANSACTION_TYPES = [
        ('deposit', 'Deposit'),
        ('withdrawal', 'Withdrawal'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    savings_plan = models.ForeignKey(SavingsPlan, on_delete=models.CASCADE, related_name="transactions")
    transaction_type = models.CharField(max_length=20, choices=TRANSACTION_TYPES)
    amount = models.DecimalField(max_digits=12, decimal_places=2,)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    transaction_date = models.DateTimeField(auto_now_add=True)
    payment_proof = models.FileField(upload_to='savings/proofs/', null=True, blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_transactions')
    approval_date = models.DateTimeField(null=True, blank=True)
    reference_number = models.CharField(max_length=50, unique=True)
    description = models.TextField(blank=True)

    def save(self, *args, **kwargs):
        previous_status = None
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list(
                'status', flat=True
            ).first()

        newly_approved = self.status == 'approved' and previous_status != 'approved'
        if not newly_approved:
            return super().save(*args, **kwargs)

        with transaction.atomic():
            plan = SavingsPlan.objects.select_for_update().get(pk=self.savings_plan_id)
            if self.transaction_type == 'withdrawal' and self.amount > plan.amount:
                raise ValueError("Withdrawal amount exceeds savings balance")

            now = timezone.now()
            self.approval_date = self.approval_date or now
            super().save(*args, **kwargs)

            if self.transaction_type == 'deposit':
                plan.amount += self.amount
            else:
                plan.amount -= self.amount
            plan.last_transaction_date = now
            if plan.maturity_date and now.date() >= plan.maturity_date:
                plan.status = 'matured'
            plan.save(update_fields=['amount', 'last_transaction_date', 'status'])

    def __str__(self):
        return f"{self.transaction_type.capitalize()} {self.reference_number} - {self.amount} for {self.savings_plan}"

    @property
    def mono_verification(self):
        # Latest bank-reconciliation check for this transaction, or None.
        from django.contrib.contenttypes.models import ContentType
        from mono.models import TransactionBankCheck
        ct = ContentType.objects.get_for_model(self.__class__)
        return (TransactionBankCheck.objects
                .filter(content_type=ct, object_id=self.pk)
                .order_by("-run_at")
                .first())
