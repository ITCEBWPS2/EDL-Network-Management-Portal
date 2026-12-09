from datetime import datetime, time as dt_time
import hashlib
import ipaddress
import logging
import math

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView, LogoutView
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from apps.core.audit import record_portal_audit
from apps.core.db_utils import atomic_transaction
from apps.core.models import PortalAuditLog

from .forms import (
    PortalAdminSetPasswordForm,
    PortalAuditLogFilterForm,
    PortalAuthenticationForm,
    PortalUserCreateForm,
    PortalUserEditForm,
)
from .permissions import RoleRequiredMixin

User = get_user_model()
security_logger = logging.getLogger('django.security')


def _other_active_admins_exist(target_user) -> bool:
    """Return True if at least one other active Admin/superuser account remains."""
    return (
        User.objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(role=User.Role.ADMIN))
        .exclude(pk=target_user.pk)
        .exists()
    )


def _extract_client_ip(request) -> str:
    """Return normalized client IP address, optionally honoring trusted proxy headers."""
    candidates: list[str] = []
    if getattr(settings, 'LOGIN_RATE_LIMIT_TRUST_PROXY', True):
        cf_ip = (request.META.get('HTTP_CF_CONNECTING_IP') or '').strip()
        if cf_ip:
            candidates.append(cf_ip)
        forwarded_for = (request.META.get('HTTP_X_FORWARDED_FOR') or '').strip()
        if forwarded_for:
            candidates.append(forwarded_for.split(',')[0].strip())
    remote_addr = (request.META.get('REMOTE_ADDR') or '').strip()
    if remote_addr:
        candidates.append(remote_addr)

    for candidate in candidates:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
    return 'unknown'


def _login_rate_limit_keys(client_ip: str, username: str) -> tuple[str, str | None]:
    ip_digest = hashlib.sha256(client_ip.encode('utf-8')).hexdigest()
    ip_key = f'edl:login:ip:{ip_digest}'
    normalized_user = (username or '').strip().lower()
    if not normalized_user:
        return ip_key, None
    acct_digest = hashlib.sha256(f'{client_ip}|{normalized_user}'.encode('utf-8')).hexdigest()
    return ip_key, f'edl:login:acct:{acct_digest}'


def _increment_counter(key: str, window_seconds: int) -> int:
    if cache.add(key, 1, timeout=window_seconds):
        return 1
    try:
        return int(cache.incr(key))
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return 1


class PortalLoginView(LoginView):
    """Render and process the centralized EDL portal login page."""

    template_name = 'accounts/login.html'
    authentication_form = PortalAuthenticationForm
    redirect_authenticated_user = True

    @staticmethod
    def _lockout_message(window_seconds: int) -> str:
        minutes = max(1, math.ceil(window_seconds / 60))
        unit = 'minute' if minutes == 1 else 'minutes'
        return f'Too many failed sign-in attempts. Please wait {minutes} {unit} and try again.'

    @staticmethod
    def _is_rate_limited(client_ip: str, username: str) -> bool:
        if not getattr(settings, 'LOGIN_RATE_LIMIT_ENABLED', True):
            return False
        ip_key, acct_key = _login_rate_limit_keys(client_ip, username)
        ip_limit = int(getattr(settings, 'LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS', 15))
        user_limit = int(getattr(settings, 'LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 5))
        if int(cache.get(ip_key, 0) or 0) >= ip_limit:
            return True
        if acct_key and int(cache.get(acct_key, 0) or 0) >= user_limit:
            return True
        return False

    def post(self, request, *args, **kwargs):
        client_ip = _extract_client_ip(request)
        username = (request.POST.get('username') or '').strip()
        if self._is_rate_limited(client_ip, username):
            window_seconds = int(getattr(settings, 'LOGIN_RATE_LIMIT_WINDOW_SECONDS', 900))
            security_logger.warning('Login rate limit enforced for IP %s.', client_ip)
            form = self.authentication_form(request)
            form.cleaned_data = {}
            form.add_error(None, self._lockout_message(window_seconds))
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        client_ip = _extract_client_ip(self.request)
        _, acct_key = _login_rate_limit_keys(client_ip, form.get_user().username)
        if acct_key:
            cache.delete(acct_key)
        return super().form_valid(form)

    def form_invalid(self, form):
        if getattr(settings, 'LOGIN_RATE_LIMIT_ENABLED', True):
            client_ip = _extract_client_ip(self.request)
            username = (self.request.POST.get('username') or '').strip()
            window_seconds = int(getattr(settings, 'LOGIN_RATE_LIMIT_WINDOW_SECONDS', 900))
            ip_limit = int(getattr(settings, 'LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS', 15))
            user_limit = int(getattr(settings, 'LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 5))
            ip_key, acct_key = _login_rate_limit_keys(client_ip, username)

            ip_attempts = _increment_counter(ip_key, window_seconds)
            acct_attempts = _increment_counter(acct_key, window_seconds) if acct_key else 0
            if ip_attempts >= ip_limit or (acct_key and acct_attempts >= user_limit):
                security_logger.warning('Login rate limit threshold reached for IP %s.', client_ip)
                form.add_error(None, self._lockout_message(window_seconds))
                return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().form_invalid(form)


class PortalLogoutView(LogoutView):
    """Log out authenticated users via POST and return to the login screen."""

    http_method_names = ['post', 'options']


class PortalUserListView(RoleRequiredMixin, TemplateView):
    """Admin-only user directory with search, role, and active-status filters."""

    template_name = 'accounts/admin_user_list.html'
    allowed_roles = (User.Role.ADMIN,)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        q = params.get('q', '').strip()
        role = params.get('role', '').strip()
        active = params.get('active', '').strip()

        users = User.objects.all().order_by('username')
        if q:
            users = users.filter(
                Q(username__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(email__icontains=q)
                | Q(department__icontains=q)
            )
        if role in User.Role.values:
            users = users.filter(role=role)
        if active == '1':
            users = users.filter(is_active=True)
        elif active == '0':
            users = users.filter(is_active=False)

        paginator = Paginator(users, 20)
        page_obj = paginator.get_page(params.get('page'))
        context.update(
            {
                'page_obj': page_obj,
                'q': q,
                'role_filter': role,
                'active_filter': active,
                'role_choices': User.Role.choices,
                'total_users': User.objects.count(),
                'active_users': User.objects.filter(is_active=True).count(),
            }
        )
        return context


class PortalUserCreateView(RoleRequiredMixin, CreateView):
    """Admin-only view to create a new portal user with a role and hashed password."""

    model = User
    form_class = PortalUserCreateForm
    template_name = 'accounts/admin_user_form.html'
    success_url = reverse_lazy('portal_admin:user_list')
    allowed_roles = (User.Role.ADMIN,)

    def form_valid(self, form):
        self.object = form.save()
        record_portal_audit(
            action=PortalAuditLog.Action.USER_CREATED,
            user=self.request.user,
            target=f'User "{self.object.username}"',
            details=f'Role: {self.object.display_role}; Active: {self.object.is_active}',
            request=self.request,
        )
        messages.success(self.request, f'Created user "{self.object.username}" ({self.object.display_role}).')
        return redirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_edit'] = False
        context['page_title'] = 'Create Portal User'
        return context


class PortalUserUpdateView(RoleRequiredMixin, UpdateView):
    """Admin-only view to edit user details, role, and active status."""

    model = User
    form_class = PortalUserEditForm
    template_name = 'accounts/admin_user_form.html'
    success_url = reverse_lazy('portal_admin:user_list')
    allowed_roles = (User.Role.ADMIN,)

    def form_valid(self, form):
        target_user = self.get_object()
        prev_role = target_user.role
        prev_active = target_user.is_active

        # Prevent an admin from locking themselves out or removing the last active Admin
        if target_user.pk == self.request.user.pk:
            if not form.cleaned_data['is_active']:
                form.add_error('is_active', 'You cannot deactivate your own currently signed-in account.')
                return self.form_invalid(form)
            if not target_user.is_superuser and form.cleaned_data['role'] != User.Role.ADMIN:
                form.add_error('role', 'You cannot remove the Admin role from your own account.')
                return self.form_invalid(form)

        if target_user.is_active and target_user.is_portal_admin and not _other_active_admins_exist(target_user):
            if not form.cleaned_data['is_active']:
                form.add_error('is_active', 'Cannot deactivate the last active Admin account.')
                return self.form_invalid(form)
            if not target_user.is_superuser and form.cleaned_data['role'] != User.Role.ADMIN:
                form.add_error('role', 'Cannot remove the Admin role from the last active Admin account.')
                return self.form_invalid(form)

        self.object = form.save()

        if prev_role != self.object.role:
            record_portal_audit(
                action=PortalAuditLog.Action.USER_ROLE_CHANGED,
                user=self.request.user,
                target=f'User "{self.object.username}"',
                details=f'Role changed from {prev_role} to {self.object.role}',
                request=self.request,
            )
        if prev_active != self.object.is_active:
            record_portal_audit(
                action=PortalAuditLog.Action.USER_STATUS_CHANGED,
                user=self.request.user,
                target=f'User "{self.object.username}"',
                details=f'Account {"activated" if self.object.is_active else "deactivated"}',
                request=self.request,
            )
        if prev_role == self.object.role and prev_active == self.object.is_active:
            record_portal_audit(
                action=PortalAuditLog.Action.USER_UPDATED,
                user=self.request.user,
                target=f'User "{self.object.username}"',
                details=f'Updated fields: {", ".join(form.changed_data) or "none"}',
                request=self.request,
            )

        messages.success(self.request, f'Updated user "{self.object.username}".')
        return redirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_edit'] = True
        context['page_title'] = f'Edit User: {self.object.username}'
        return context


class PortalUserToggleActiveView(RoleRequiredMixin, View):
    """Admin-only POST endpoint to activate or deactivate a user account."""

    allowed_roles = (User.Role.ADMIN,)
    http_method_names = ['post', 'options']

    def post(self, request, pk, *args, **kwargs):
        target_user = get_object_or_404(User, pk=pk)
        if target_user.pk == request.user.pk:
            messages.error(request, 'You cannot deactivate your own currently signed-in account.')
            return redirect('portal_admin:user_list')

        if target_user.is_active and target_user.is_portal_admin and not _other_active_admins_exist(target_user):
            messages.error(request, 'Cannot deactivate the last active Admin account.')
            return redirect('portal_admin:user_list')

        target_user.is_active = not target_user.is_active
        target_user.save(update_fields=['is_active'])
        state_label = 'activated' if target_user.is_active else 'deactivated'
        record_portal_audit(
            action=PortalAuditLog.Action.USER_STATUS_CHANGED,
            user=request.user,
            target=f'User "{target_user.username}"',
            details=f'Account {state_label}',
            request=request,
        )
        messages.success(request, f'User "{target_user.username}" has been {state_label}.')
        return redirect('portal_admin:user_list')


class PortalUserDeleteView(RoleRequiredMixin, View):
    """Admin-only POST endpoint to safely delete a non-self, non-last-active-Admin user account."""

    allowed_roles = (User.Role.ADMIN,)
    http_method_names = ['post', 'options']

    def post(self, request, pk, *args, **kwargs):
        target_user = get_object_or_404(User, pk=pk)
        if target_user.pk == request.user.pk:
            messages.error(request, 'You cannot delete your own currently signed-in account.')
            return redirect('portal_admin:user_list')

        if target_user.is_active and target_user.is_portal_admin and not _other_active_admins_exist(target_user):
            messages.error(request, 'Cannot delete the last active Admin account.')
            return redirect('portal_admin:user_list')

        deleted_username = target_user.username
        deleted_role = target_user.display_role
        deleted_pk = target_user.pk

        with atomic_transaction():
            target_user.delete()
            record_portal_audit(
                action=PortalAuditLog.Action.USER_STATUS_CHANGED,
                user=request.user,
                target=f'User "{deleted_username}"',
                details=(
                    f'User account permanently deleted by "{request.user.username}" '
                    f'(previous role: {deleted_role}, ID: {deleted_pk}). '
                    'Related inventory, monitoring, and audit records preserved.'
                ),
                request=request,
            )

        messages.success(request, f'User "{deleted_username}" has been permanently deleted.')
        return redirect('portal_admin:user_list')


class PortalUserPasswordResetView(RoleRequiredMixin, View):
    """Admin-only secure password reset view using Django's SetPasswordForm."""

    template_name = 'accounts/admin_user_password.html'
    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, pk, *args, **kwargs):
        target_user = get_object_or_404(User, pk=pk)
        form = PortalAdminSetPasswordForm(user=target_user)
        return render(request, self.template_name, {'target_user': target_user, 'form': form})

    def post(self, request, pk, *args, **kwargs):
        target_user = get_object_or_404(User, pk=pk)
        form = PortalAdminSetPasswordForm(user=target_user, data=request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {'target_user': target_user, 'form': form})

        form.save()
        record_portal_audit(
            action=PortalAuditLog.Action.USER_PASSWORD_RESET,
            user=request.user,
            target=f'User "{target_user.username}"',
            details='Password reset by administrator (password not logged).',
            request=request,
        )
        messages.success(request, f'Password updated for "{target_user.username}".')
        return redirect('portal_admin:user_list')


class PortalAuditLogListView(RoleRequiredMixin, TemplateView):
    """Admin-only centralized Portal Audit Log viewer."""

    template_name = 'accounts/admin_audit_logs.html'
    allowed_roles = (User.Role.ADMIN,)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        q = params.get('q', '').strip()
        action = params.get('action', '').strip()
        date_from = params.get('date_from', '').strip()
        date_to = params.get('date_to', '').strip()

        form = PortalAuditLogFilterForm(
            initial={'q': q, 'action': action, 'date_from': date_from, 'date_to': date_to}
        )

        logs = PortalAuditLog.objects.select_related('actor').all()
        if q:
            logs = logs.filter(
                Q(actor_username__icontains=q) | Q(target__icontains=q) | Q(details__icontains=q)
            )
        if action in PortalAuditLog.Action.values:
            logs = logs.filter(action=action)

        tz = timezone.get_current_timezone()
        if date_from:
            try:
                start_d = datetime.strptime(date_from, '%Y-%m-%d').date()
                logs = logs.filter(created_at__gte=timezone.make_aware(datetime.combine(start_d, dt_time.min), tz))
            except ValueError:
                pass
        if date_to:
            try:
                end_d = datetime.strptime(date_to, '%Y-%m-%d').date()
                logs = logs.filter(created_at__lte=timezone.make_aware(datetime.combine(end_d, dt_time.max), tz))
            except ValueError:
                pass

        paginator = Paginator(logs, 25)
        page_obj = paginator.get_page(params.get('page'))
        query_no_page = params.copy()
        query_no_page.pop('page', None)

        context.update(
            {
                'filter_form': form,
                'page_obj': page_obj,
                'is_paginated': page_obj.has_other_pages(),
                'querystring_no_page': query_no_page.urlencode(),
            }
        )
        return context
