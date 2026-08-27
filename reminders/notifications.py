from herald.base import EmailNotification


class LoanRepaymentReminder(EmailNotification):
    template_name = 'loan_repayment_reminder'

    def __init__(self, loan):
        self.loan = loan
        self.to_emails = [loan.user.email]
        self.subject = (
            f"Reminder: your loan repayment of NGN {loan.monthly_payment} "
            f"is due on {loan.next_payment_date}"
        )
        self.context = {'loan': loan, 'user': loan.user}


class SavingsMaturityReminder(EmailNotification):
    template_name = 'savings_maturity_reminder'

    def __init__(self, plan):
        self.plan = plan
        self.to_emails = [plan.user.email]
        self.subject = (
            f"Your {plan.get_plan_type_display()} savings plan matures on "
            f"{plan.maturity_date}"
        )
        self.context = {'plan': plan, 'user': plan.user}
