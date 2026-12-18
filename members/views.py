from django.http import HttpResponse, JsonResponse
from django import forms
from django.core.cache import cache
from django.db import IntegrityError, models
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.views.generic import DetailView, CreateView
from django.urls import reverse_lazy
from .models import Member, MembershipApplication, MembershipApplicationDraft, PaymentVerification
from audit.services import log_action
from help_lifeplus.csv_export import CSVExportMixin
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.contrib.auth.decorators import login_required, user_passes_test
from accounts.views import check_role_member, check_role_admin, memberDashboard
from accounts.utils import detectUser, get_member
from django.shortcuts import render, HttpResponse
import json
from django.views.generic.edit import UpdateView, CreateView, DeleteView
from django.views.generic import ListView
from django.db import transaction
from django.urls import reverse
from django.conf import settings
from django.utils import timezone
from help_lifeplus.paystack import PaystackError, PaystackRateLimit, PaystackRejection, initialize_transaction
from .bank_lookup import bank_for_code, bank_name_matches, nigerian_banks, verified_account_name
from .forms import MembershipApplicationForm, MemberForm
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from help_lifeplus.paystack import verify_webhook_signature
import logging
import time
from uuid import uuid4
from decimal import Decimal
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.views import View
from .forms import MembershipApplicationForm, AdminMemberForm, AdminMembershipApplicationForm
logger = logging.getLogger(__name__)

@login_required(login_url='login')
@user_passes_test(check_role_member)
def profile(request):
    try:
        member = Member.objects.get(user=request.user)
    except Member.DoesNotExist:
        messages.error(request, 'Member profile not found.')
        return redirect('members:apply_membership')

    if request.method == 'POST':
        form = MemberForm(request.POST, request.FILES, instance=member)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile updated successfully.')
            return redirect('members:profile')
    else:
        form = MemberForm(instance=member)

    # Get application and payment history
    application = member.application
    payments = PaymentVerification.objects.filter(application=application)

    context = {
        'form': form,
        'member': member,
        'application': application,
        'payments': payments,
    }
    return render(request, 'members/profile.html', context)


# class MembershipApplicationView(LoginRequiredMixin, DetailView):
#     model = MembershipApplication
#     form_class = MemberProfileForm
#     template_name = 'members/member_profile.html'
#     success_url = reverse_lazy('members:profile')

#     def get_object(self, queryset=None):
#         return Member.objects.get(user=self.request.user)

#     def get_context_data(self, **kwargs):
#         context = super().get_context_data(**kwargs)
#         context['member'] = self.get_object()
#         return context

#     def form_valid(self, form):
#         messages.success(self.request, 'Your profile has been updated successfully!')
#         return super().form_valid(form)

class MemberProfileView(LoginRequiredMixin, View):
    def get(self, request):
        application = MembershipApplication.objects.filter(user=request.user).first()
        if application:
            return render(request, 'members/member_profile.html', {
                'application': application,
                'member': Member.objects.filter(user=request.user).first(),
            })

        member = Member.objects.filter(user=request.user).first()
        if member is None:
            return redirect('members:apply_membership')

        return render(request, 'members/member_profile.html', {'member': member})

@login_required
def apply_membership(request):
    # Check if user already has an application
    try:
        application = MembershipApplication.objects.get(user=request.user)
        if application.payment_completed:
            return redirect('members:memberDashboard')
        return redirect('members:payment_initiate')
    except MembershipApplication.DoesNotExist:
        pass

    draft = MembershipApplicationDraft.objects.filter(user=request.user).first()
    if request.method == 'POST' and request.POST.get('action') == 'save_draft':
        try:
            save_membership_draft(request, draft)
        except Exception:
            logger.exception('Could not save membership draft for user %s', request.user.pk)
            messages.error(request, 'Could not save your draft. Please try again.')
        else:
            messages.success(request, 'Draft saved. You can return to verify your bank account and submit later.')
        return redirect('members:apply_membership')

    if request.method == 'POST':
        form = MembershipApplicationForm(request.POST, request.FILES, user=request.user, draft=draft)
        if form.is_valid():
            try:
                bank_code = form.cleaned_data['bank_code']
                bank = bank_for_code(bank_code)
                if bank is None:
                    form.add_error('bank_code', 'Select a bank from the list.')
                    raise ValueError('Invalid bank selection')
                account_name = verified_account_name(form.cleaned_data['account_number'], bank_code)
            except (PaystackError, ValueError):
                if form.errors:
                    messages.error(request, 'Please select a valid bank and try again.')
                else:
                    try:
                        save_membership_draft(request, draft)
                    except Exception:
                        logger.exception('Could not save membership draft for user %s', request.user.pk)
                        messages.error(request, 'Bank verification failed and we could not save your draft. Please try again.')
                    else:
                        messages.warning(request, 'Bank verification is unavailable or the account could not be resolved. Your draft is saved; please retry later.')
                    return redirect('members:apply_membership')
            else:
                try:
                    application = form.save(commit=False)
                    application.user = request.user
                    application.bank_code = bank_code
                    application.bank_name = bank['name']
                    application.account_name = account_name
                    application.bank_verified_at = timezone.now()
                    application.bank_verification_status = (
                        MembershipApplication.BankVerificationStatus.VERIFIED
                        if bank_name_matches(request.user.get_full_name(), account_name)
                        else MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED
                    )
                    if draft and draft.profile_picture and not form.cleaned_data.get('profile_picture'):
                        application.profile_picture = draft.profile_picture.name
                    with transaction.atomic():
                        application.save()
                        if draft:
                            draft.delete()
                    messages.success(request, 'Application submitted successfully. Please proceed with payment.')
                    return redirect('members:payment_initiate')
                except Exception:
                    logger.exception('Could not save membership application for user %s', request.user.pk)
                    messages.error(request, 'Error saving application. Please try again.')
        else:
            messages.error(request, 'Please correct the errors in the form.')
    else:
        form = MembershipApplicationForm(user=request.user, draft=draft, initial=draft.data if draft else None)

    return render(request, 'members/apply.html', {
        'form': form,
        'membership_fee': settings.MEMBERSHIP_FEE,
        'draft': draft,
    })


def save_membership_draft(request, draft=None):
    if draft is None:
        draft = MembershipApplicationDraft(user=request.user)
    fields = MembershipApplicationForm.Meta.fields
    draft.data = {
        field: request.POST.get(field, '')[:200]
        for field in fields if field not in ('full_name', 'email', 'profile_picture', 'referrer_is_member')
    }
    draft.data['referrer_is_member'] = request.POST.get('referrer_is_member') == 'on'
    draft.save()
    picture = request.FILES.get('profile_picture')
    if picture:
        forms.ImageField().clean(picture)
        picture.seek(0)
        draft.profile_picture.save(picture.name, picture)
    return draft


@login_required
@require_GET
def list_membership_banks(request):
    try:
        return JsonResponse({'banks': nigerian_banks()})
    except PaystackError:
        return JsonResponse({'detail': 'Bank list is temporarily unavailable. Save a draft and retry later.'}, status=503)


@login_required
@require_POST
def resolve_membership_account(request):
    throttle_key = f'bank-lookup-user-{request.user.pk}'
    cache.add(throttle_key, 0, 60)
    if cache.incr(throttle_key) > 20:
        return JsonResponse({'detail': 'Too many lookups. Please wait a minute.'}, status=429)
    account_number = request.POST.get('account_number', '')
    bank_code = request.POST.get('bank_code', '')
    try:
        account_name = verified_account_name(account_number, bank_code)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    except PaystackRejection:
        return JsonResponse({'detail': 'Could not resolve this account. Check the bank and account number.'}, status=422)
    except PaystackRateLimit as exc:
        response = JsonResponse({'detail': 'Bank verification is busy. Please wait before retrying.'}, status=429)
        response['Retry-After'] = str(exc.retry_after)
        return response
    except PaystackError:
        return JsonResponse({'detail': 'Verification is temporarily unavailable. Save a draft and retry later.'}, status=503)
    return JsonResponse({
        'account_name': account_name,
        'name_matches': bank_name_matches(request.user.get_full_name(), account_name),
    })


@login_required
def member_profile(request):
    try:
        member = Member.objects.get(user=request.user)
        return render(request, 'members/profile.html', {'member': member})
    except Member.DoesNotExist:
        return redirect('members:apply_membership')


@login_required(login_url='login')
@user_passes_test(check_role_member)
def application_status(request):
    try:
        application = MembershipApplication.objects.get(user=request.user)
        payments = PaymentVerification.objects.filter(application=application)

        # If application is approved but no member profile exists
        if application.status == 'APPROVED':
            try:
                member = Member.objects.get(user=request.user)
                return redirect('members:memberDashboard')
            except Member.DoesNotExist:
                return redirect('members:memberDashboard')  # pass Continue showing application status

        return render(request, 'members/application_status.html', {
            'application': application,
            'payments': payments
        })
    except MembershipApplication.DoesNotExist:
        messages.error(request, 'No application found.')
        return redirect('members:apply_membership')


@login_required(login_url='login')
@user_passes_test(lambda account: check_role_admin(account) or account.is_superuser)
def review_applications(request):
    applications = MembershipApplication.objects.filter(
        models.Q(status='PENDING') |
        models.Q(bank_verification_status=MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED)
    ).order_by('-application_date')
    return render(request, 'members/review_applications.html', {
        'applications': applications
    })


@login_required(login_url='login')
@user_passes_test(lambda account: check_role_admin(account) or account.is_superuser)
def review_application(request, application_id):
    application = get_object_or_404(MembershipApplication, id=application_id)
    payments = PaymentVerification.objects.filter(application=application)

    if request.method == 'POST':
        action = request.POST.get('action')
        already_approved = application.status == 'APPROVED'
        already_rejected = application.status == 'REJECTED'
        if action == 'clear_bank_review':
            if application.bank_verification_status != MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED:
                messages.error(request, 'This application does not have a bank-name review hold.')
                return redirect('members:review_application', application_id=application.id)
            note = request.POST.get('bank_review_note', '').strip()
            if not note:
                messages.error(request, 'Add a review note before clearing the payout hold.')
                return redirect('members:review_application', application_id=application.id)
            application.bank_verification_status = MembershipApplication.BankVerificationStatus.CLEARED
            application.bank_reviewed_at = timezone.now()
            application.bank_reviewed_by = request.user
            application.save(update_fields=('bank_verification_status', 'bank_reviewed_at', 'bank_reviewed_by'))
            log_action(request.user, 'bank_name_review_cleared', application, description=f'{application.application_number}: {note[:500]}')
            messages.success(request, 'Bank-name review completed; payout hold cleared.')
            return redirect('members:review_application', application_id=application.id)
        if action == 'approve':
            from apps.hlp_contributions.models import EnrollmentCharge
            if not EnrollmentCharge.objects.filter(user=application.user, application_key=application.application_number, status=EnrollmentCharge.Status.CONFIRMED, ledger__isnull=False).exists():
                messages.error(request, 'A verified programme payment is required before approval.')
                return redirect('members:review_application', application_id=application.id)
            application.status = 'APPROVED'
            application.approval_date = timezone.now()
            application.save()
            description = f'Membership application {application.application_number} for {application.full_name}'
            if not already_approved:
                log_action(request.user, 'membership_application_approved', application, description=description)
            messages.success(request, 'Application approved; verified programme payment remains on record.')
        elif action == 'reject':
            if application.payment_completed:
                messages.error(request, 'Paid membership must be handled through the dispute or reversal process.')
                return redirect('members:review_application', application_id=application.id)
            application.status = 'REJECTED'
            application.rejection_reason = request.POST.get('rejection_reason', '')
            application.save()
            if not already_rejected:
                log_action(
                    request.user, 'membership_application_rejected', application,
                    description=f'Membership application {application.application_number} for {application.full_name}: {application.rejection_reason}',
                )
            messages.success(request, 'Application rejected.')

        return redirect('members:review_applications')

    return render(request, 'members/review_application.html', {
        'application': application,
        'payments': payments
    })


class PaystackMembershipPaymentView(LoginRequiredMixin, View):
    def get(self, request):
        application = MembershipApplication.objects.filter(user=request.user).first()
        if application is None:
            messages.error(request, 'Please submit your membership application first.')
            return redirect('members:apply_membership')
        if application.payment_completed:
            messages.info(request, 'Payment has already been completed.')
            return redirect('members:memberDashboard')

        context = {
            'PAYSTACK_PUBLIC_KEY': settings.PAYSTACK_PUBLIC_KEY,
            'email': request.user.email,
            'amount': settings.MEMBERSHIP_FEE,
            'application': application
        }
        return render(request, 'members/payment_initiate.html', context)

    def post(self, request):
        try:
            if not settings.HELP_LIFEPLUS_ENABLED:
                raise ValueError('HELP-LIFEPLUS must be enabled for programme enrollment')
            application = MembershipApplication.objects.filter(user=request.user).first()
            if application is None:
                return JsonResponse({'status': 'error', 'message': 'Submit your membership application before payment'}, status=400)
            from apps.hlp_contributions.models import EnrollmentCharge
            from apps.hlp_contributions.services.funding import ADMIN_SHARE, ENROLLMENT_FEE, PROGRAMME_SHARE, validate_programme_policy
            validate_programme_policy()
            if application.payment_completed or Member.objects.filter(user=request.user).exists():
                return JsonResponse({
                    'status': 'error',
                    'message': 'Payment has already been completed'
                }, status=400)

            reference = f"MEM-{application.application_number}-{uuid4().hex}"
            charge = EnrollmentCharge.objects.create(
                user=request.user, application_key=application.application_number,
                reference=reference, amount=ENROLLMENT_FEE, admin_amount=ADMIN_SHARE,
                programme_amount=PROGRAMME_SHARE,
            )

            try:
                authorization_url = initialize_transaction(
                    email=request.user.email,
                    amount_naira=ENROLLMENT_FEE,
                    callback_url=request.build_absolute_uri(reverse('members:payment_callback')),
                    reference=reference,
                    metadata={
                        'application_id': str(application.id),
                        'user_id': request.user.id,
                        'application_number': application.application_number
                    },
                )
            except PaystackRejection:
                charge.status = EnrollmentCharge.Status.FAILED
                charge.save(update_fields=('status',))
                raise
            return JsonResponse({
                'status': 'success',
                'authorization_url': authorization_url,
                'reference': reference,
                'metadata': {
                    'application_id': application.id,
                    'user_id': request.user.id,
                    'application_number': application.application_number
                }
            })

        except Exception as e:
            logger.error(f"Error in PaystackMembershipPaymentView: {str(e)}")
            return JsonResponse({
                'status': 'error',
                'message': str(e)
            }, status=400)


class PaystackCallbackView(LoginRequiredMixin, View):
    def get(self, request):
        if not settings.HELP_LIFEPLUS_ENABLED:
            return HttpResponse(status=404)
        reference = request.GET.get('reference')
        if not reference:
            messages.error(request, 'Missing payment reference.')
            return redirect('members:payment_initiate')
        try:
            from apps.hlp_contributions.models import EnrollmentCharge
            from .enrollment import reconcile_enrollment
            if not EnrollmentCharge.objects.filter(reference=reference, user=request.user).exists():
                raise ValueError('Payment does not belong to this account')
            result = reconcile_enrollment(reference)
            if result == 'pending':
                messages.warning(request, 'Payment is not confirmed yet. We will check it again automatically.')
                return redirect('members:payment_initiate')
            if result == 'duplicate':
                messages.warning(request, 'Duplicate payment is awaiting refund review.')
                return redirect('members:memberDashboard')
            messages.success(request, 'Payment confirmed. Membership and your first ledger are active.')
            return redirect('members:memberDashboard')
        except Exception:
            logger.exception('Could not reconcile programme payment')
            messages.error(request, 'Payment could not be reconciled. Please contact support with your reference.')
            return redirect('members:payment_initiate')


@csrf_exempt
@require_POST
def paystack_enrollment_webhook(request):
    if not settings.HELP_LIFEPLUS_ENABLED:
        return HttpResponse(status=404)
    if not verify_webhook_signature(request.body, request.headers):
        return HttpResponse(status=401)
    try:
        event = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return HttpResponse(status=400)
    if not isinstance(event, dict) or event.get('event') != 'charge.success':
        return HttpResponse(status=200)
    data = event.get('data')
    reference = data.get('reference') if isinstance(data, dict) else None
    if not isinstance(reference, str) or not reference:
        return HttpResponse(status=400)
    from apps.hlp_contributions.models import EnrollmentCharge
    from .enrollment import reconcile_enrollment
    if not EnrollmentCharge.objects.filter(reference=reference).exists():
        return HttpResponse(status=200)
    try:
        result = reconcile_enrollment(reference, drain=False)
        if result == 'pending':
            return HttpResponse(status=503)
    except Exception:
        logger.exception('Could not reconcile Paystack webhook for reference %s', reference)
        return HttpResponse(status=503)
    return HttpResponse(status=200)





########################
#Admin VIEWS
################



class AdminRequiredMixin(UserPassesTestMixin):
    def test_func(self):
        return self.request.user.is_staff


def is_ajax_request(request):
    """request.is_ajax() was removed in Django 3.1; this is the documented replacement."""
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def form_errors_message(form):
    return '; '.join(f"{field}: {', '.join(errors)}" for field, errors in form.errors.items())

# Member Views
class AdminMemberListView(AdminRequiredMixin, ListView):
    model = Member
    template_name = 'members/admin/member_list.html'
    context_object_name = 'members'
    paginate_by = 10

    def get_queryset(self):
        queryset = super().get_queryset()
        status = self.request.GET.get('status')
        search = self.request.GET.get('search')

        if status:
            if status == 'active':
                queryset = queryset.filter(is_active=True, blacklisted=False)
            elif status == 'inactive':
                queryset = queryset.filter(is_active=False)
            elif status == 'blacklisted':
                queryset = queryset.filter(blacklisted=True)

        if search:
            queryset = queryset.filter(
                models.Q(membership_number__icontains=search) |
                models.Q(user__first_name__icontains=search) |
                models.Q(user__last_name__icontains=search) |
                models.Q(user__email__icontains=search)
            )

        return queryset.select_related('user', 'application')


class AdminMemberExportView(CSVExportMixin, AdminMemberListView):
    csv_filename_prefix = 'members'

    def get_csv_headers(self):
        return ['Membership Number', 'Name', 'Email', 'Status', 'Join Date']

    def get_csv_row(self, obj):
        if obj.blacklisted:
            status = 'Blacklisted'
        elif obj.is_active:
            status = 'Active'
        else:
            status = 'Inactive'
        return [
            obj.membership_number,
            f'{obj.user.first_name} {obj.user.last_name}',
            obj.user.email,
            status,
            obj.join_date,
        ]


class AdminMemberDetailView(AdminRequiredMixin, DetailView):
    model = Member
    template_name = 'members/admin/member_detail.html'
    context_object_name = 'member'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form'] = AdminMemberForm(instance=self.object)
        return context

class AdminMemberUpdateView(AdminRequiredMixin, UpdateView):
    model = Member
    form_class = AdminMemberForm
    template_name = 'members/admin/member_form.html'

    def form_valid(self, form):
        self.object = form.save()
        if is_ajax_request(self.request):
            # editMemberForm's submit handler only checks response.success
            # and reloads the page -- it never reads a rendered fragment.
            return JsonResponse({'success': True})
        return super().form_valid(form)

    def form_invalid(self, form):
        if is_ajax_request(self.request):
            # editMemberForm's submit handler reads response.message on failure.
            return JsonResponse({'success': False, 'message': form_errors_message(form)})
        return super().form_invalid(form)

class AdminMemberDeleteView(AdminRequiredMixin, DeleteView):
    model = Member
    template_name = 'members/admin/member_confirm_delete.html'
    success_url = reverse_lazy('members:admin_member_list')

    def post(self, request, *args, **kwargs):
        # Django's DeleteView.post() no longer calls self.delete(), so the
        # AJAX branch has to live here to actually run.
        if is_ajax_request(request):
            self.object = self.get_object()
            self.object.delete()
            return JsonResponse({'success': True})
        return super().post(request, *args, **kwargs)

# MembershipApplication Views
class AdminMembershipApplicationListView(AdminRequiredMixin, ListView):
    model = MembershipApplication
    template_name = 'members/admin/application_list.html'
    context_object_name = 'applications'
    paginate_by = 10

    def get_queryset(self):
        queryset = super().get_queryset()
        status = self.request.GET.get('status')
        search = self.request.GET.get('search')

        if status:
            queryset = queryset.filter(status=status.upper())

        if search:
            queryset = queryset.filter(
                models.Q(application_number__icontains=search) |
                models.Q(full_name__icontains=search) |
                models.Q(email__icontains=search) |
                models.Q(phone_number__icontains=search)
            )

        return queryset.select_related('user')


class AdminMembershipApplicationExportView(CSVExportMixin, AdminMembershipApplicationListView):
    csv_filename_prefix = 'membership_applications'

    def get_csv_headers(self):
        return ['Application Number', 'Full Name', 'Email', 'Phone', 'Status', 'Applied On']

    def get_csv_row(self, obj):
        return [
            obj.application_number,
            obj.full_name,
            obj.email,
            obj.phone_number,
            obj.get_status_display(),
            obj.application_date,
        ]


class AdminMembershipApplicationDetailView(AdminRequiredMixin, DetailView):
    model = MembershipApplication
    template_name = 'members/admin/application_detail.html'
    context_object_name = 'application'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form'] = AdminMembershipApplicationForm(instance=self.object)
        return context

class AdminMembershipApplicationUpdateView(AdminRequiredMixin, UpdateView):
    model = MembershipApplication
    form_class = AdminMembershipApplicationForm
    template_name = 'members/admin/application_form.html'

    def form_valid(self, form):
        self.object = form.save()
        if is_ajax_request(self.request):
            return JsonResponse({'success': True})
        return redirect('members:admin_application_detail', pk=self.object.pk)

    def form_invalid(self, form):
        if is_ajax_request(self.request):
            # editApplicationForm's submit handler reads response.message on failure.
            return JsonResponse({'success': False, 'message': form_errors_message(form)})
        return super().form_invalid(form)

class AdminMembershipApplicationDeleteView(AdminRequiredMixin, DeleteView):
    model = MembershipApplication
    template_name = 'members/admin/application_confirm_delete.html'
    success_url = reverse_lazy('members:admin_application_list')

    def post(self, request, *args, **kwargs):
        if is_ajax_request(request):
            self.object = self.get_object()
            self.object.delete()
            return JsonResponse({'success': True})
        return super().post(request, *args, **kwargs)
