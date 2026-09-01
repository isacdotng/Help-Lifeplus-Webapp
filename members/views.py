from django.http import HttpResponse, JsonResponse
from django.db import IntegrityError, models
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.views.generic import DetailView, CreateView
from django.urls import reverse_lazy
from .models import Member, MembershipApplication, PaymentVerification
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
from help_lifeplus.paystack import initialize_transaction, verify_transaction
from .forms import MembershipApplicationForm, MemberForm
from django.views.decorators.csrf import csrf_exempt
import logging
import time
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

class MemberProfileView(LoginRequiredMixin, DetailView):
    model = MembershipApplication
    template_name = 'members/member_profile.html'
    context_object_name = 'application'

    def get_object(self, queryset=None):
        return get_object_or_404(MembershipApplication, user=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form'] = MembershipApplicationForm(instance=self.get_object())
        return context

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

    if request.method == 'POST':
        form = MembershipApplicationForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                application = form.save(commit=False)
                application.user = request.user
                application.save()
                messages.success(request, 'Application submitted successfully. Please proceed with payment.')
                return redirect('members:payment_initiate')
            except Exception as e:
                messages.error(request, 'Error saving application. Please try again.')
        else:
            messages.error(request, 'Please correct the errors in the form.')
    else:
        form = MembershipApplicationForm(initial={
            'email': request.user.email,
            'full_name': f"{request.user.first_name} {request.user.last_name}"
        })

    return render(request, 'members/apply.html', {'form': form})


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
@user_passes_test(check_role_admin)
def review_applications(request):
    applications = MembershipApplication.objects.filter(status='PENDING').order_by('-application_date')
    return render(request, 'members/review_applications.html', {
        'applications': applications
    })


@login_required(login_url='login')
@user_passes_test(check_role_admin)
def review_application(request, application_id):
    application = get_object_or_404(MembershipApplication, id=application_id)
    payments = PaymentVerification.objects.filter(application=application)

    if request.method == 'POST':
        action = request.POST.get('action')
        already_approved = application.status == 'APPROVED'
        already_rejected = application.status == 'REJECTED'
        if action == 'approve':
            verified_payment_types = list(
                PaymentVerification.objects.filter(application=application, verified=False)
                .values_list('payment_type', flat=True)
            )

            # Verify any payment proofs still awaiting verification (e.g.
            # entered via the admin inline) before approving.
            for payment in PaymentVerification.objects.filter(application=application, verified=False):
                payment.verified = True
                payment.verified_by = request.user
                payment.verification_date = timezone.now()
                payment.verification_notes = payment.verification_notes or 'Verified during application approval'
                payment.save()

            # Each payment.save() above may have updated payment_completed
            # via the post_save signal; reload before overwriting the row.
            application.refresh_from_db()

            # Update application status
            application.status = 'APPROVED'
            application.approval_date = timezone.now()
            application.save()

            # The Member object will be created by the signal handler
            # No need to create it here

            description = f'Membership application {application.application_number} for {application.full_name}'
            if verified_payment_types:
                description += f'; {len(verified_payment_types)} payment(s) verified: ' + ', '.join(verified_payment_types)
            if not already_approved:
                log_action(request.user, 'membership_application_approved', application, description=description)

            messages.success(request, 'Application approved, payments verified, and member profile created.')
        elif action == 'reject':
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
        try:
            application = get_object_or_404(MembershipApplication, user=request.user)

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
        except MembershipApplication.DoesNotExist:
            messages.error(request, 'Please submit your membership application first.')
            return redirect('members:apply_membership')

    def post(self, request):
        try:
            application = get_object_or_404(MembershipApplication, user=request.user)

            if application.payment_completed:
                return JsonResponse({
                    'status': 'error',
                    'message': 'Payment has already been completed'
                }, status=400)

            reference = f"MEM-{application.application_number}-{timezone.now().strftime('%Y%m%d%H%M%S')}"

            authorization_url = initialize_transaction(
                email=request.user.email,
                amount_naira=settings.MEMBERSHIP_FEE,
                callback_url=request.build_absolute_uri(reverse('members:payment_callback')),
                reference=reference,
                metadata={
                    'application_id': str(application.id),
                    'user_id': request.user.id,
                    'application_number': application.application_number
                },
            )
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
        reference = request.GET.get('reference')
        logger.info(f"Received Paystack callback for membership payment: {reference}")

        try:
            verified = verify_transaction(reference)
            logger.info(f"Paystack verification response: {verified}")

            if verified.get('status') == 'success':
                # Get application from metadata
                application_id = verified['metadata']['application_id']
                application = MembershipApplication.objects.get(id=application_id)

                # Update application status. Online payment is treated as
                # sufficient for auto-approval; the post_save signal on
                # MembershipApplication (handle_application_approval) creates
                # the Member profile once status='APPROVED' and
                # payment_completed=True are both set here.
                application.payment_completed = True
                application.payment_reference = reference
                application.payment_date = timezone.now()
                application.status = 'APPROVED'
                application.approval_date = timezone.now()
                application.save()

                messages.success(request, 'Payment successful! Your membership has been approved.')
                return redirect('members:memberDashboard')

            else:
                logger.error(f"Payment verification failed. Status: {verified.get('status')}")
                messages.error(request, 'Payment verification failed. Please try again or contact support.')
                return redirect('members:payment_initiate')

        except Exception as e:
            logger.error(f"Error in PaystackCallbackView: {str(e)}")
            messages.error(request, f'Error processing payment: {str(e)}')
            return redirect('members:payment_initiate')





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
            # editApplicationForm's submit handler only checks
            # response.success and reloads the page.
            return JsonResponse({'success': True})
        return super().form_valid(form)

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