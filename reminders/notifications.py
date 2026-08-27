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
