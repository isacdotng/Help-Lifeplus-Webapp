from django.shortcuts import render
from django.views.generic import DetailView, CreateView, UpdateView, DeleteView, ListView, View
from .models import *
from django.urls import reverse_lazy
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404
from django.urls import reverse
from .forms import CreateDepositForm, PaymentAccountForm, SavingsPlanForm, SavingsTransactionForm
import json
from help_lifeplus.paystack import initialize_transaction, verify_transaction
from django.http import JsonResponse
from django.shortcuts import redirect
from decimal import Decimal
import logging
from django.core.paginator import Paginator
from django.db.models import Sum
from django.utils import timezone
from help_lifeplus.csv_export import CSVExportMixin
from django.http import FileResponse
from .utils import generate_savings_receipt_pdf
from django.contrib.auth.mixins import UserPassesTestMixin
from audit.services import log_status_transition

# Set up logger
logger = logging.getLogger(__name__)


# List all savings plans for the member
class SavingsPlansListView(LoginRequiredMixin, ListView):
    """
    This view lists all savings plans for a member.

    It displays a list of all savings plans for the member, along with the total savings across all plans and the total interest earned across all plans.
    """
    model = SavingsPlan
    template_name = 'savings/plans_list.html'
    context_object_name = 'savings_plans'

    def get_queryset(self):
        return SavingsPlan.objects.filter(user=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Add total savings across all plans
        context['total_savings'] = sum(plan.amount for plan in context['savings_plans'])
        # Add total interest earned
        context['total_interest'] = sum(plan.calculate_interest() for plan in context['savings_plans'])

        # Now, adding transactions for the current user (similar to UserTransactionListView)
        user_transactions = SavingsTransaction.objects.filter(savings_plan__user=self.request.user).order_by('-transaction_date')

        # Paginate the transactions (by 20 transactions per page)
        paginator = Paginator(user_transactions, 20)
        page_number = self.request.GET.get('page')  # Get the page number from the request
        page_obj = paginator.get_page(page_number)

        # Adding the paginated transactions to the context
        context['user_transactions'] = page_obj
        # # Adding the list of transactions to context
        # context['user_transactions'] = user_transactions

        # Optionally, you can also add counts for pending transactions
        context['pending_transactions'] = user_transactions.filter(status='pending').count()

        return context


class SavingsPlanDetailView(LoginRequiredMixin, DetailView):
    model = SavingsPlan
    template_name = 'savings/plan_details.html'
    context_object_name = 'plan'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Calculate interest
        context['interest_earned'] = self.object.calculate_interest()
        # Get payment account details
        context['payment_details'] = self.object.payment_account

        # Get transactions for this specific savings plan and user
        transactions = SavingsTransaction.objects.filter(
            savings_plan=self.object,
            savings_plan__user=self.request.user
        ).select_related('savings_plan').order_by('-transaction_date')

        # Paginate transactions
        paginator = Paginator(transactions, 10)  # Show 10 transactions per page
        page_number = self.request.GET.get('page')
        page_obj = paginator.get_page(page_number)

        context['transactions'] = page_obj

        # Calculate totals for this plan (using full queryset, not paginated)
        deposits = transactions.filter(
            transaction_type='deposit',
            status='approved'
        ).aggregate(total=Sum('amount'))['total'] or 0

        withdrawals = transactions.filter(
            transaction_type='withdrawal',
            status='approved'
        ).aggregate(total=Sum('amount'))['total'] or 0

        context['total_deposits'] = deposits
        context['total_withdrawals'] = withdrawals

        return context


class CreateSavingsPlanView(LoginRequiredMixin, SuccessMessageMixin, CreateView):
    model = SavingsPlan
    template_name = 'savings/create_plan.html'
    fields = ['plan_type']
    success_url = reverse_lazy('savings:plans_list')
    success_message = "Your savings plan has been created successfully!"

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show plan types that have payment accounts
        available_plans = PaymentAccount.objects.values_list('plan_type', flat=True)
        form.fields['plan_type'].choices = [
            choice for choice in form.fields['plan_type'].choices
            if choice[0] in available_plans
        ]
        return form

    def form_valid(self, form):
        try:
            form.instance.user = self.request.user
            # Get corresponding payment account
            form.instance.payment_account = PaymentAccount.objects.get(
                plan_type=form.instance.plan_type
            )
            return super().form_valid(form)
        except PaymentAccount.DoesNotExist:
            messages.error(self.request, "This savings plan type is currently unavailable. Please contact admin.")
            return self.form_invalid(form)



class CreateDepositView(LoginRequiredMixin, CreateView):
    model = SavingsTransaction
    template_name = 'savings/create_deposit.html'
    form_class = CreateDepositForm
    # fields = ['amount', 'payment_proof', 'payment_account']

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['savings_plan'] = get_object_or_404(
            SavingsPlan,
            id=self.kwargs['pk'],
            user=self.request.user
        )
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['plan'] = get_object_or_404(
            SavingsPlan,
            id=self.kwargs['pk'],
            user=self.request.user
        )
        return context

    # def form_valid(self, form):
    #     plan = get_object_or_404(
    #         SavingsPlan,
    #         id=self.kwargs['pk'],
    #         user=self.request.user
    #     )
    #     form.instance.savings_plan = plan
    #     form.instance.transaction_type = 'deposit'
    #     form.instance.reference_number = f"DEP-{timezone.now().strftime('%Y%m%d%H%M%S')}"
    #     return super().form_valid(form)

    def form_valid(self, form):
        plan = get_object_or_404(
            SavingsPlan,
            id=self.kwargs['pk'],
            user=self.request.user
        )
        form.instance.savings_plan = plan
        form.instance.transaction_type = 'deposit'
        form.instance.reference_number = f"DEP-{timezone.now().strftime('%Y%m%d%H%M%S')}"

        response = super().form_valid(form)

        # Add detailed success message
        amount = form.instance.amount
        ref_number = form.instance.reference_number
        messages.success(
            self.request,
            f'Your deposit of ₦{amount:,.2f} has been submitted successfully!\n'
            f'Reference Number: {ref_number}\n'
            f'Status: Pending Admin Verification\n'
            'Your transaction will be processed once the payment proof is verified. '
            'You will be notified when the deposit is approved.'
        )

        # Log the transaction
        logger.info(
            f"New deposit submitted - Amount: ₦{amount:,.2f}, "
            f"Reference: {ref_number}, Plan: {plan.plan_type}"
        )

        return response


    def get_success_url(self):
        # Redirect to the plan details page after a successful deposit
        return reverse('savings:plan_details', kwargs={'pk': self.kwargs['pk']})


class PaystackDepositView(LoginRequiredMixin, View):
    def post(self, request, pk):
        plan = get_object_or_404(SavingsPlan, id=pk, user=request.user)
        # amount = request.POST.get('amount')

        try:
            data = json.loads(request.body)
            amount = data.get('amount')

            # Payment description included in metadata for reference
            payment_description = (
                f"Deposit to {plan.get_plan_type_display()} Savings Plan - "
                f"Bank: {plan.payment_account.bank_name}, "
                f"Account: {plan.payment_account.account_name}, "
                f"Number: {plan.payment_account.account_number}"
            )

            authorization_url = initialize_transaction(
                email=request.user.email,
                amount_naira=amount,
                callback_url=request.build_absolute_uri(reverse('savings:paystack_callback')),
                reference=f"DEP-{plan.id}-{timezone.now().strftime('%Y%m%d%H%M%S')}",
                metadata={
                    'plan_id': plan.id,
                    'plan_type': plan.plan_type,
                    'payment_account': {
                        'bank': plan.payment_account.bank_name,
                        'name': plan.payment_account.account_name,
                        'number': plan.payment_account.account_number
                    },
                    'description': payment_description,
                },
            )
            return JsonResponse({
                'status': 'success',
                'authorization_url': authorization_url
            })

        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': str(e)
            }, status=400)

class PaystackCallbackView(LoginRequiredMixin, View):
    def get(self, request):
        reference = request.GET.get('reference')
        logger.info(f"Received Paystack callback for reference: {reference}")

        try:
            verified = verify_transaction(reference)
            logger.info(f"Paystack verification response: {verified}")

            if verified.get('status') == 'success':
                # Extract plan_id from reference
                try:
                    ref_parts = reference.split('-')
                    plan_id = int(ref_parts[1])
                    plan = SavingsPlan.objects.get(id=plan_id)
                except (IndexError, ValueError, SavingsPlan.DoesNotExist) as e:
                    logger.error(f"Error extracting plan_id from reference: {str(e)}")
                    messages.error(request, 'Invalid transaction reference. Please contact support.')
                    return redirect('savings:plans_list')

                try:
                    # Convert amount from kobo to Naira and ensure it's a decimal
                    amount = Decimal(str(verified['amount'])) / Decimal('100')

                    # Create transaction record
                    transaction = SavingsTransaction.objects.create(
                        savings_plan=plan,
                        transaction_type='deposit',
                        amount=amount,
                        status='approved',  # Auto-approve online payments
                        reference_number=reference,
                        description=f'Online payment via Paystack - {reference}',
                        approval_date=timezone.now()
                    )

                    logger.info(f"Successfully created transaction: {transaction.id} for plan: {plan_id}")
                    messages.success(request, f'Payment successful! Your deposit of ₦{amount:,.2f} has been processed.')
                    return redirect('savings:plan_details', pk=plan_id)

                except (ValueError, Decimal.InvalidOperation) as e:
                    logger.error(f"Error processing amount: {str(e)}")
                    messages.error(request, 'Error processing payment amount. Please contact support.')
                    return redirect('savings:plans_list')

            else:
                logger.error(f"Payment verification failed. Status: {verified.get('status')}")
                messages.error(request, 'Payment verification failed. Please contact support.')
                return redirect('savings:plans_list')

        except Exception as e:
            logger.error(f"Error in PaystackCallbackView: {str(e)}")
            messages.error(request, f'Error processing payment: {str(e)}')
            return redirect('savings:plans_list')



class CreateWithdrawalView(LoginRequiredMixin, CreateView):
    model = SavingsTransaction
    template_name = 'savings/create_withdrawal.html'
    fields = ['amount', 'description']

    def get_plan(self):
        return get_object_or_404(
            SavingsPlan,
            id=self.kwargs['pk'],
            user=self.request.user
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['plan'] = self.get_plan()
        return context

    def form_valid(self, form):
        plan = self.get_plan()

        # Check withdrawal restrictions
        if plan.maturity_date and timezone.now().date() < plan.maturity_date:
            messages.error(
                self.request,
                f'Cannot withdraw from this savings plan before maturity date ({plan.maturity_date.strftime("%B %d, %Y")})'
            )
            return self.form_invalid(form)

        if form.instance.amount > plan.amount:
            messages.error(
                self.request,
                f'Withdrawal amount (₦{form.instance.amount:,.2f}) exceeds available balance (₦{plan.amount:,.2f})'
            )
            return self.form_invalid(form)

        form.instance.savings_plan = plan
        form.instance.transaction_type = 'withdrawal'
        form.instance.reference_number = f"WIT-{timezone.now().strftime('%Y%m%d%H%M%S')}"
        form.instance.status = 'pending'  # Ensure status is set to pending
        response = super().form_valid(form)

        amount = form.instance.amount
        ref_number = form.instance.reference_number

        # Format success message for better readability
        message_parts = [
            f'Your withdrawal of ₦{amount:,.2f} has been submitted successfully!',
            f'Reference Number: {ref_number}',
            'Status: Pending Admin Verification',
            'Your transaction will be processed once verified.',
            'You will be notified when the withdrawal is approved.'
        ]
        messages.success(self.request, '\n'.join(message_parts))

        # Log the transaction
        logger.info(
            f"New withdrawal submitted - Amount: ₦{amount:,.2f}, "
            f"Reference: {ref_number}, Plan: {plan.plan_type}"
        )
        return response

    def get_success_url(self):
        # Redirect to the plan details page after a successful withdrawal
        return reverse('savings:plan_details', kwargs={'pk': self.kwargs['pk']})


class UserTransactionListView(LoginRequiredMixin, ListView):
    model = SavingsTransaction
    template_name = 'savings/dashboard/user_transactions.html'
    context_object_name = 'transactions'
    paginate_by = 20

    def get_queryset(self):
        # Here we just filter by the current user and no savings_plan filter.
        return SavingsTransaction.objects.filter(user=self.request.user).order_by('-transaction_date')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Add any additional context if needed, such as the number of pending transactions, etc.
        context['pending_transactions'] = self.get_queryset().filter(status='pending').count()
        return context


class TransactionListView(LoginRequiredMixin, ListView):
    model = SavingsTransaction
    template_name = 'savings/transactions.html'
    context_object_name = 'transactions'
    paginate_by = 20

    def get_queryset(self):
        return SavingsTransaction.objects.filter(
            savings_plan__user=self.request.user
        ).select_related('savings_plan').order_by('-transaction_date')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['pending_transactions'] = self.get_queryset().filter(status='pending').count()
        return context


class TransactionDetailView(LoginRequiredMixin, DetailView):
    model = SavingsTransaction
    template_name = 'savings/transaction_detail.html'
    context_object_name = 'plan'

    def get_queryset(self):
        return SavingsTransaction.objects.filter(
            savings_plan__user=self.request.user
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Add plan type for template display
        context['savings'] = self.object.savings_plan

        # Add plan type specific information
        if self.object.savings_plan.plan_type == 'Investment':
            context['days_to_maturity'] = (self.object.savings_plan.maturity_date - timezone.now().date()).days if self.object.savings_plan.maturity_date else None
            context['total_investment'] = SavingsPlan.objects.filter(
                user=self.request.user,
                plan_type='Investment'
            ).aggregate(total=Sum('amount'))['total'] or 0
        elif self.object.savings_plan.plan_type == 'Savings':
            context['total_savings'] = SavingsPlan.objects.filter(
                user=self.request.user,
                plan_type='Savings'
            ).aggregate(total=Sum('amount'))['total'] or 0
        elif self.object.savings_plan.plan_type == 'Children':
            context['total_children_savings'] = SavingsPlan.objects.filter(
                user=self.request.user,
                plan_type='Children'
            ).aggregate(total=Sum('amount'))['total'] or 0

        return context



class DownloadTransactionReceiptView(LoginRequiredMixin, View):
    def get(self, request, pk):
        try:
            transaction = SavingsTransaction.objects.get(
                pk=pk,
                savings_plan__user=request.user,
                status='approved'  # Only allow downloading receipts for approved transactions
            )

            # Generate PDF
            pdf_buffer = generate_savings_receipt_pdf(transaction)

            # Create response
            response = FileResponse(
                pdf_buffer,
                as_attachment=True,
                filename=f'savings_receipt_{transaction.reference_number}.pdf'
            )
            return response

        except SavingsTransaction.DoesNotExist:
            messages.error(request, "Transaction not found or not approved.")
            return redirect('savings:plans_list')



###########################################################################
# ADMIN VIEWS
#######################################################



# Admin CRUD Views for SavingsTransaction
class AdminTransactionListView(LoginRequiredMixin, UserPassesTestMixin, ListView):
    model = SavingsTransaction
    template_name = 'savings/admin/transaction_list.html'
    context_object_name = 'transactions'
    paginate_by = 20

    def test_func(self):
        return self.request.user.is_staff

    def get_queryset(self):
        queryset = super().get_queryset()
        status = self.request.GET.get('status')
        if status:
            queryset = queryset.filter(status=status)
        transaction_type = self.request.GET.get('type')
        if transaction_type:
            queryset = queryset.filter(transaction_type=transaction_type)
        return queryset.select_related('savings_plan', 'savings_plan__user').order_by('-transaction_date')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Savings Transactions'
        context['pending_count'] = self.model.objects.filter(status='pending').count()
        context['total_deposits'] = self.model.objects.filter(
            transaction_type='deposit', status='approved'
        ).aggregate(total=Sum('amount'))['total'] or 0
        context['total_withdrawals'] = self.model.objects.filter(
            transaction_type='withdrawal', status='approved'
        ).aggregate(total=Sum('amount'))['total'] or 0
        return context


class AdminTransactionExportView(CSVExportMixin, AdminTransactionListView):
    csv_filename_prefix = 'savings_transactions'

    def get_csv_headers(self):
        return ['Reference Number', 'Member', 'Type', 'Amount', 'Status', 'Date', 'Approved By']

    def get_csv_row(self, obj):
        member = obj.savings_plan.user
        return [
            obj.reference_number,
            f'{member.first_name} {member.last_name}',
            obj.get_transaction_type_display(),
            obj.amount,
            obj.get_status_display(),
            obj.transaction_date,
            obj.approved_by.get_full_name() if obj.approved_by else '',
        ]


class AdminTransactionDetailView(LoginRequiredMixin, UserPassesTestMixin, DetailView):
    model = SavingsTransaction
    template_name = 'savings/admin/transaction_detail.html'
    context_object_name = 'transaction'

    def test_func(self):
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = f'Transaction: {self.object.reference_number}'
        return context


class AdminTransactionUpdateView(UserPassesTestMixin, UpdateView):
    model = SavingsTransaction
    form_class = SavingsTransactionForm
    template_name = 'savings/admin/transaction_form.html'
    success_message = "Transaction was updated successfully!"

    def test_func(self):
        return self.request.user.is_staff

    def form_valid(self, form):
        previous_status = SavingsTransaction.objects.filter(pk=self.object.pk).values_list(
            'status', flat=True
        ).first()
        response = super().form_valid(form)
        log_status_transition(
            self.request.user, previous_status, self.object,
            approved_action='savings_transaction_approved',
            rejected_action='savings_transaction_rejected',
            description=f'{self.object.get_transaction_type_display()} of ₦{self.object.amount} for {self.object.savings_plan.user.get_full_name()}',
        )
        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'message': self.success_message
            })
        messages.success(self.request, self.success_message)
        return response

    def form_invalid(self, form):
        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': False,
                'message': 'Please correct the errors below.',
                'errors': form.errors
            })
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse_lazy('savings:admin_transaction_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Update Transaction'
        context['transaction'] = self.object
        return context