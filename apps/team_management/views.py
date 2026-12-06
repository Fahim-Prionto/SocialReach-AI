from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login as auth_login
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpResponseForbidden, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership
from .models import TeamInvitation
from .forms import TeamInviteForm, AcceptInvitationForm

User = get_user_model()


def is_business_admin_or_owner(user, business):
    if user.is_super_admin:
        return True
    if business.owner_id == user.id:
        return True
    return BusinessMembership.objects.filter(
        business=business,
        user=user,
        role=BusinessMembership.Role.BUSINESS_ADMIN,
        status=BusinessMembership.Status.ACTIVE,
    ).exists()


@login_required
@business_access_required
def team_list_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    memberships = (
        BusinessMembership.objects.filter(business=business)
        .select_related('user')
        .order_by('-joined_at', '-created_at')
    )

    pending_invitations = TeamInvitation.objects.filter(
        business=business,
        status=TeamInvitation.Status.PENDING,
        expires_at__gt=timezone.now(),
    ).select_related('invited_by')

    is_admin = is_business_admin_or_owner(request.user, business)
    invite_form = TeamInviteForm()

    return render(request, 'team/team_list.html', {
        'business': business,
        'memberships': memberships,
        'pending_invitations': pending_invitations,
        'is_admin': is_admin,
        'invite_form': invite_form,
        'roles': BusinessMembership.Role.choices,
    })


@login_required
@business_access_required
def team_invite_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    if not is_business_admin_or_owner(request.user, business):
        messages.error(request, 'Only Business Admins can invite team members.')
        return redirect('team_list')

    if request.method == 'POST':
        form = TeamInviteForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email'].strip().lower()
            role = form.cleaned_data['role']
            first_name = form.cleaned_data.get('first_name', '')
            last_name = form.cleaned_data.get('last_name', '')

            # Check if user is already an active member of this business
            if BusinessMembership.objects.filter(business=business, user__email__iexact=email, status=BusinessMembership.Status.ACTIVE).exists():
                messages.warning(request, f'A member with email "{email}" is already active in {business.name}.')
                return redirect('team_list')

            # Check if an invitation is already pending
            existing_invite = TeamInvitation.objects.filter(
                business=business,
                email__iexact=email,
                status=TeamInvitation.Status.PENDING,
                expires_at__gt=timezone.now(),
            ).first()
            if existing_invite:
                messages.info(request, f'An active invitation is already pending for "{email}".')
                return redirect('team_list')

            invitation = TeamInvitation.objects.create(
                business=business,
                email=email,
                first_name=first_name,
                last_name=last_name,
                role=role,
                invited_by=request.user,
            )

            # Send invitation email
            accept_url = request.build_absolute_uri(
                reverse('team_invitation_accept', kwargs={'token': invitation.token})
            )
            subject = f"You have been invited to join {business.name} on SocialReach AI"
            body = (
                f"Hello {first_name or email},\n\n"
                f"{request.user.get_full_name() or request.user.email} has invited you to join "
                f"{business.name} as a {invitation.get_role_display()} on SocialReach AI.\n\n"
                f"Click the link below to accept the invitation:\n{accept_url}\n\n"
                f"This invitation will expire in 7 days.\n\n"
                f"— The SocialReach AI Team"
            )
            try:
                send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [email], fail_silently=True)
            except Exception:
                pass

            messages.success(request, f'Invitation sent to {email} as {invitation.get_role_display()}.')
            return redirect('team_list')
    else:
        form = TeamInviteForm()

    return render(request, 'team/invite_form.html', {
        'business': business,
        'form': form,
    })


@login_required
@business_access_required
@require_POST
def team_role_update_view(request, membership_id):
    business = get_current_business(request)
    if not business or not is_business_admin_or_owner(request.user, business):
        return HttpResponseForbidden("Unauthorized role update.")

    membership = get_object_or_404(BusinessMembership, pk=membership_id, business=business)

    # Cannot demote business owner
    if membership.user_id == business.owner_id:
        messages.error(request, "The business owner's role cannot be modified.")
        return redirect('team_list')

    new_role = request.POST.get('role')
    valid_roles = [r[0] for r in BusinessMembership.Role.choices]
    if new_role in valid_roles:
        membership.role = new_role
        membership.save(update_fields=['role'])
        messages.success(request, f"Role for {membership.user.email} updated to {membership.get_role_display()}.")
    else:
        messages.error(request, "Invalid role specified.")

    return redirect('team_list')


@login_required
@business_access_required
@require_POST
def team_status_toggle_view(request, membership_id):
    business = get_current_business(request)
    if not business or not is_business_admin_or_owner(request.user, business):
        return HttpResponseForbidden("Unauthorized status update.")

    membership = get_object_or_404(BusinessMembership, pk=membership_id, business=business)

    if membership.user_id == business.owner_id:
        messages.error(request, "The business owner cannot be suspended.")
        return redirect('team_list')
    if membership.user_id == request.user.id:
        messages.error(request, "You cannot suspend your own membership.")
        return redirect('team_list')

    if membership.status == BusinessMembership.Status.ACTIVE:
        membership.status = BusinessMembership.Status.SUSPENDED
        action_name = "suspended"
    else:
        membership.status = BusinessMembership.Status.ACTIVE
        action_name = "reactivated"

    membership.save(update_fields=['status'])
    messages.success(request, f"Membership for {membership.user.email} has been {action_name}.")
    return redirect('team_list')


@login_required
@business_access_required
@require_POST
def team_remove_view(request, membership_id):
    business = get_current_business(request)
    if not business or not is_business_admin_or_owner(request.user, business):
        return HttpResponseForbidden("Unauthorized membership removal.")

    membership = get_object_or_404(BusinessMembership, pk=membership_id, business=business)

    if membership.user_id == business.owner_id:
        messages.error(request, "The business owner cannot be removed.")
        return redirect('team_list')
    if membership.user_id == request.user.id:
        messages.error(request, "You cannot remove yourself from this business.")
        return redirect('team_list')

    email = membership.user.email
    membership.delete()
    messages.success(request, f"Member {email} was removed from {business.name}.")
    return redirect('team_list')


@login_required
@business_access_required
@require_POST
def team_invitation_cancel_view(request, invitation_id):
    business = get_current_business(request)
    if not business or not is_business_admin_or_owner(request.user, business):
        return HttpResponseForbidden("Unauthorized invitation cancellation.")

    invitation = get_object_or_404(TeamInvitation, pk=invitation_id, business=business)
    invitation.status = TeamInvitation.Status.CANCELLED
    invitation.save(update_fields=['status'])
    messages.success(request, f"Invitation for {invitation.email} was cancelled.")
    return redirect('team_list')


def team_invitation_accept_view(request, token):
    invitation = get_object_or_404(TeamInvitation, token=token)

    if not invitation.is_valid:
        return render(request, 'team/accept_invitation.html', {
            'invitation': invitation,
            'is_expired': True,
        })

    # If the user is already authenticated
    if request.user.is_authenticated:
        with transaction.atomic():
            membership, created = BusinessMembership.objects.get_or_create(
                business=invitation.business,
                user=request.user,
                defaults={
                    'role': invitation.role,
                    'status': BusinessMembership.Status.ACTIVE,
                    'joined_at': timezone.now(),
                }
            )
            if not created:
                membership.status = BusinessMembership.Status.ACTIVE
                membership.role = invitation.role
                membership.save(update_fields=['status', 'role'])

            invitation.status = TeamInvitation.Status.ACCEPTED
            invitation.save(update_fields=['status'])

            request.session['current_business_id'] = invitation.business.id

        messages.success(request, f"Welcome to {invitation.business.name}! You joined as {invitation.get_role_display()}.")
        return redirect('business_dashboard')

    # If user is not logged in: check if account exists for invitation email
    existing_user = User.objects.filter(email__iexact=invitation.email).first()

    if request.method == 'POST':
        form = AcceptInvitationForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = User.objects.create_user(
                    email=invitation.email,
                    password=form.cleaned_data['password'],
                    first_name=form.cleaned_data['first_name'],
                    last_name=form.cleaned_data['last_name'],
                    role=User.Role.TEAM_MEMBER,
                    is_active=True,
                    is_email_verified=True,
                )
                BusinessMembership.objects.create(
                    business=invitation.business,
                    user=user,
                    role=invitation.role,
                    status=BusinessMembership.Status.ACTIVE,
                    joined_at=timezone.now(),
                )
                invitation.status = TeamInvitation.Status.ACCEPTED
                invitation.save(update_fields=['status'])

                auth_login(request, user)
                request.session['current_business_id'] = invitation.business.id

            messages.success(request, f"Account created! Welcome to {invitation.business.name}.")
            return redirect('business_dashboard')
    else:
        form = AcceptInvitationForm(initial={
            'first_name': invitation.first_name,
            'last_name': invitation.last_name,
        })

    return render(request, 'team/accept_invitation.html', {
        'invitation': invitation,
        'form': form,
        'existing_user': existing_user,
    })
