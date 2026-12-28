import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import DetailView, TemplateView

from apps.accounts.permissions import RoleRequiredMixin
from apps.core.audit import record_portal_audit
from apps.core.models import PortalAuditLog
from apps.inventory.services import build_site_hierarchy_payload

from .forms import (
    AlertHistoryFilterForm,
    AlertNotificationSettingsForm,
    DeviceInventoryForm,
    MonitorFilterForm,
    ZabbixDeviceTypeForm,
    ZabbixHostMappingForm,
)
from .models import (
    AlertNotificationSettings,
    DeviceInventory,
    NetworkAlert,
    NotificationPreference,
    UserAlertNotification,
    ZabbixHost,
    ZabbixHostMapping,
    ZabbixSyncStatus,
)
from .services import (
    acknowledge_network_alert,
    expire_user_backlog_on_popup_reenable,
    filter_monitored_hosts,
    filter_network_alerts,
    get_monitoring_dashboard_summary,
    get_user_notifications_payload,
    mark_popups_delivered,
    reconcile_device_inventory_links,
    refresh_host_classification,
    sync_zabbix_inventory,
)

User = get_user_model()


class MonitorDashboardView(LoginRequiredMixin, TemplateView):
    """
    Zabbix Network Monitoring dashboard (/monitor/) displaying server sync health,
    device-type summary, ICMP connectivity breakdown, active problems, and filterable devices.
    """

    template_name = 'monitoring/dashboard.html'
    paginate_by = 20
    problems_paginate_by = 15

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET

        mon_status = params.get('monitoring_status', 'ENABLED').strip().upper()
        if mon_status not in {'ENABLED', 'DISABLED', 'ALL'}:
            mon_status = 'ENABLED'

        filters = {
            'query': params.get('q', '').strip(),
            'device_type': params.get('device_type', '').strip(),
            'division': params.get('division', '').strip(),
            'area_office': params.get('area_office', '').strip(),
            'district': params.get('district', '').strip(),
            'site_id': params.get('site', '').strip(),
            'connectivity': params.get('connectivity', '').strip(),
            'problem_severity': params.get('problem_severity', '').strip(),
            'monitoring_status': mon_status,
            'availability': params.get('availability', '').strip(),
            'mapping_status': params.get('mapping_status', '').strip(),
        }

        form = MonitorFilterForm(
            initial={
                'q': filters['query'],
                'device_type': filters['device_type'],
                'division': filters['division'],
                'area_office': filters['area_office'],
                'district': filters['district'],
                'site': filters['site_id'],
                'connectivity': filters['connectivity'],
                'problem_severity': filters['problem_severity'],
                'monitoring_status': filters['monitoring_status'],
                'availability': filters['availability'],
                'mapping_status': filters['mapping_status'],
            }
        )

        hosts_qs = filter_monitored_hosts(**filters)
        paginator = Paginator(hosts_qs, self.paginate_by)
        page_obj = paginator.get_page(params.get('page'))

        query_no_page = params.copy()
        query_no_page.pop('page', None)

        summary = get_monitoring_dashboard_summary()
        problems_paginator = Paginator(summary['active_problems'], self.problems_paginate_by)
        problems_page_obj = problems_paginator.get_page(params.get('p_page'))
        query_no_ppage = params.copy()
        query_no_ppage.pop('p_page', None)

        user = self.request.user
        has_active_filters = any(
            val
            for key, val in filters.items()
            if not (key == 'monitoring_status' and val == 'ENABLED')
        )
        context.update(summary)
        if not user.is_portal_admin:
            context['registered_devices'] = []
        context.update(
            {
                'filter_form': form,
                'site_hierarchy_data': build_site_hierarchy_payload(),
                'page_obj': page_obj,
                'is_paginated': page_obj.has_other_pages(),
                'querystring_no_page': query_no_page.urlencode(),
                'problems_page_obj': problems_page_obj,
                'problems_is_paginated': problems_page_obj.has_other_pages(),
                'querystring_no_ppage': query_no_ppage.urlencode(),
                'has_active_filters': has_active_filters,
                'can_refresh': user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
                'can_map': user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
                'can_unmap': user.is_portal_admin,
                'can_assign_device_type': user.is_portal_admin,
                'can_manage_devices': user.is_portal_admin,
                'active_alerts_count': NetworkAlert.objects.filter(status=NetworkAlert.Status.ACTIVE).count(),
            }
        )
        return context


class MonitorRefreshView(RoleRequiredMixin, View):
    """Trigger a manual backend synchronization with the configured Zabbix server."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def post(self, request, *args, **kwargs):
        sync_status = sync_zabbix_inventory(user=request.user)
        if sync_status.status == ZabbixSyncStatus.Status.CONNECTED:
            messages.success(request, sync_status.message)
        else:
            messages.warning(
                request,
                f'Zabbix synchronization did not complete ({sync_status.get_status_display()}): {sync_status.message}',
            )
        return redirect('monitoring:dashboard')


class MonitorHostDetailView(LoginRequiredMixin, DetailView):
    """Display full Zabbix host interfaces, groups, active problems, and mapped physical site details."""

    model = ZabbixHost
    template_name = 'monitoring/host_detail.html'
    context_object_name = 'host'

    def get_queryset(self):
        return ZabbixHost.objects.select_related(
            'inventory_mapping',
            'inventory_mapping__site_location',
            'inventory_mapping__inventory_record',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        mapping = getattr(self.object, 'inventory_mapping', None)
        context.update(
            {
                'mapping': mapping,
                'problems': self.object.problems.all(),
                'recent_alerts': self.object.alerts.all()[:10],
                'can_map': user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
                'can_unmap': user.is_portal_admin,
                'can_assign_device_type': user.is_portal_admin,
                'device_type_form': ZabbixDeviceTypeForm(
                    initial={'device_type': mapping.device_type if mapping else ''}
                ),
            }
        )
        return context


class ZabbixHostMappingView(RoleRequiredMixin, View):
    """Create or update the explicit inventory site mapping (and Admin device type) for a Zabbix host."""

    template_name = 'monitoring/host_map_form.html'
    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, pk, *args, **kwargs):
        host = get_object_or_404(ZabbixHost, pk=pk)
        existing_mapping = getattr(host, 'inventory_mapping', None)
        can_assign = request.user.is_portal_admin
        form = ZabbixHostMappingForm(
            instance=existing_mapping,
            zabbix_host=host,
            can_assign_device_type=can_assign,
        )
        return render(
            request,
            self.template_name,
            {
                'host': host,
                'form': form,
                'existing_mapping': existing_mapping,
                'can_assign_device_type': can_assign,
            },
        )

    def post(self, request, pk, *args, **kwargs):
        host = get_object_or_404(ZabbixHost, pk=pk)
        existing_mapping = getattr(host, 'inventory_mapping', None)
        can_assign = request.user.is_portal_admin
        form = ZabbixHostMappingForm(
            request.POST,
            instance=existing_mapping,
            zabbix_host=host,
            can_assign_device_type=can_assign,
        )
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    'host': host,
                    'form': form,
                    'existing_mapping': existing_mapping,
                    'can_assign_device_type': can_assign,
                },
            )

        mapping = form.save(commit=False)
        mapping.zabbix_host = host
        mapping.mapped_by = request.user
        mapping.save()
        refresh_host_classification(host)

        details_parts = []
        if mapping.site_location_id:
            details_parts.append(
                f'Division: {mapping.site_location.division}; Area Office: {mapping.site_location.area_office}; '
                f'District: {mapping.site_location.district}'
            )
            target_str = f'{host.display_name} -> {mapping.site_location.site_name}'
        else:
            target_str = host.display_name
        if mapping.device_type:
            details_parts.append(f'Manual device type: {mapping.get_device_type_display()}')

        record_portal_audit(
            action=PortalAuditLog.Action.HOST_MAPPED,
            user=request.user,
            target=target_str,
            details='; '.join(details_parts) or 'Mapping updated',
            request=request,
        )
        messages.success(
            request,
            f'Updated mapping/classification for Zabbix host "{host.display_name}".',
        )
        return redirect('monitoring:host_detail', pk=host.pk)


class ZabbixHostDeviceTypeView(RoleRequiredMixin, View):
    """Admin-only endpoint to assign, update, or reset a Zabbix host's explicit device_type."""

    allowed_roles = (User.Role.ADMIN,)

    def post(self, request, pk, *args, **kwargs):
        host = get_object_or_404(ZabbixHost, pk=pk)
        form = ZabbixDeviceTypeForm(request.POST)
        if not form.is_valid():
            messages.error(request, 'Invalid device type selection.')
            return redirect('monitoring:host_detail', pk=host.pk)

        selected_type = form.cleaned_data.get('device_type', '')
        existing_mapping = getattr(host, 'inventory_mapping', None)

        if selected_type:
            if existing_mapping is None:
                existing_mapping = ZabbixHostMapping(
                    zabbix_host=host,
                    device_type=selected_type,
                    mapped_by=request.user,
                )
            else:
                existing_mapping.device_type = selected_type
                existing_mapping.mapped_by = request.user
            existing_mapping.save()
            action_msg = f'Assigned device type "{existing_mapping.get_device_type_display()}" to "{host.display_name}".'
        else:
            if existing_mapping is not None:
                if existing_mapping.site_location_id is None:
                    existing_mapping.delete()
                else:
                    existing_mapping.device_type = ''
                    existing_mapping.mapped_by = request.user
                    existing_mapping.save()
            action_msg = f'Cleared manual device type for "{host.display_name}". Classification reverted to Zabbix metadata.'

        linked_dev = getattr(host, 'registered_device', None)
        if linked_dev is not None and selected_type in DeviceInventory.DeviceType.values:
            linked_dev.device_type = selected_type
            linked_dev.updated_by = request.user
            linked_dev.save()

        refresh_host_classification(host)
        record_portal_audit(
            action=PortalAuditLog.Action.HOST_MAPPED,
            user=request.user,
            target=host.display_name,
            details=action_msg,
            request=request,
        )
        messages.success(request, action_msg)

        next_url = (request.POST.get('next') or '').strip()
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect('monitoring:host_detail', pk=host.pk)


class ZabbixHostUnmapView(RoleRequiredMixin, View):
    """Admin-only POST endpoint to remove an existing Zabbix host-to-inventory mapping."""

    allowed_roles = (User.Role.ADMIN,)

    def post(self, request, pk, *args, **kwargs):
        host = get_object_or_404(ZabbixHost, pk=pk)
        deleted_count, _ = ZabbixHostMapping.objects.filter(zabbix_host=host).delete()
        if deleted_count:
            refresh_host_classification(host)
            record_portal_audit(
                action=PortalAuditLog.Action.HOST_UNMAPPED,
                user=request.user,
                target=host.display_name,
                details=f'Removed site/type mapping for Zabbix host ID {host.zabbix_host_id}',
                request=request,
            )
            messages.success(request, f'Removed inventory mapping for "{host.display_name}".')
        return redirect('monitoring:host_detail', pk=host.pk)


class DeviceInventoryCreateView(RoleRequiredMixin, View):
    """Admin-only view to register a verified Router, Switch (managed or unmanaged), or PC."""

    template_name = 'monitoring/device_form.html'
    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, *args, **kwargs):
        return render(
            request,
            self.template_name,
            {'form': DeviceInventoryForm(), 'is_edit': False},
        )

    def post(self, request, *args, **kwargs):
        form = DeviceInventoryForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {'form': form, 'is_edit': False},
            )
        device = form.save(commit=False)
        device.created_by = request.user
        device.updated_by = request.user
        device.save()
        reconcile_device_inventory_links(device)
        record_portal_audit(
            action=PortalAuditLog.Action.INVENTORY_CREATED,
            user=request.user,
            target=f'{device.device_name} ({device.get_device_type_display()})',
            details=f'Registered device inventory IP={device.ip_address or "None"}',
            request=request,
        )
        messages.success(
            request,
            f'Registered {device.get_device_type_display()} "{device.device_name}".',
        )
        return redirect('monitoring:dashboard')


class DeviceInventoryUpdateView(RoleRequiredMixin, View):
    """Admin-only view to update a registered DeviceInventory record."""

    template_name = 'monitoring/device_form.html'
    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, pk, *args, **kwargs):
        device = get_object_or_404(DeviceInventory, pk=pk)
        return render(
            request,
            self.template_name,
            {'form': DeviceInventoryForm(instance=device), 'device': device, 'is_edit': True},
        )

    def post(self, request, pk, *args, **kwargs):
        device = get_object_or_404(DeviceInventory, pk=pk)
        previous_host = device.zabbix_host
        form = DeviceInventoryForm(request.POST, instance=device)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {'form': form, 'device': device, 'is_edit': True},
            )
        updated = form.save(commit=False)
        updated.updated_by = request.user
        updated.save()
        reconcile_device_inventory_links(updated, previous_host=previous_host)
        record_portal_audit(
            action=PortalAuditLog.Action.INVENTORY_UPDATED,
            user=request.user,
            target=f'{updated.device_name} ({updated.get_device_type_display()})',
            details=f'Updated device inventory IP={updated.ip_address or "None"}',
            request=request,
        )
        messages.success(
            request,
            f'Updated {updated.get_device_type_display()} "{updated.device_name}".',
        )
        return redirect('monitoring:dashboard')


class DeviceInventoryDeleteView(RoleRequiredMixin, View):
    """Admin-only confirmation and deletion for a registered DeviceInventory record."""

    template_name = 'monitoring/device_confirm_delete.html'
    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, pk, *args, **kwargs):
        device = get_object_or_404(DeviceInventory, pk=pk)
        return render(request, self.template_name, {'device': device})

    def post(self, request, pk, *args, **kwargs):
        device = get_object_or_404(DeviceInventory, pk=pk)
        linked_host = device.zabbix_host
        dev_name = device.device_name
        dev_type_label = device.get_device_type_display()
        device.delete()
        if linked_host is not None:
            refresh_host_classification(linked_host)
        record_portal_audit(
            action=PortalAuditLog.Action.INVENTORY_DELETED,
            user=request.user,
            target=f'{dev_name} ({dev_type_label})',
            details='Deleted registered DeviceInventory record',
            request=request,
        )
        messages.success(request, f'Deleted registered device "{dev_name}".')
        return redirect('monitoring:dashboard')


class AlertHistoryView(LoginRequiredMixin, TemplateView):
    """
    Alert History console (/monitor/alerts/) displaying active, resolved, acknowledged,
    and unacknowledged network alerts with region, device, severity, status, and date filters.
    """

    template_name = 'monitoring/alert_history.html'
    paginate_by = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET

        filters = {
            'query': params.get('q', '').strip(),
            'division': params.get('division', '').strip(),
            'area_office': params.get('area_office', '').strip(),
            'district': params.get('district', '').strip(),
            'site_id': params.get('site', '').strip(),
            'device': params.get('device', '').strip(),
            'severity': params.get('severity', '').strip(),
            'status_filter': params.get('status', '').strip(),
            'date_from': params.get('date_from', '').strip(),
            'date_to': params.get('date_to', '').strip(),
        }

        form = AlertHistoryFilterForm(
            initial={
                'q': filters['query'],
                'division': filters['division'],
                'area_office': filters['area_office'],
                'district': filters['district'],
                'site': filters['site_id'],
                'device': filters['device'],
                'severity': filters['severity'],
                'status': filters['status_filter'],
                'date_from': filters['date_from'],
                'date_to': filters['date_to'],
            }
        )

        alerts_qs = filter_network_alerts(**filters)
        paginator = Paginator(alerts_qs, self.paginate_by)
        page_obj = paginator.get_page(params.get('page'))

        query_no_page = params.copy()
        query_no_page.pop('page', None)

        alert_counts = NetworkAlert.objects.aggregate(
            active_count=Count('id', filter=Q(status=NetworkAlert.Status.ACTIVE)),
            resolved_count=Count('id', filter=Q(status=NetworkAlert.Status.RESOLVED)),
            acknowledged_count=Count('id', filter=Q(is_acknowledged=True)),
            unacknowledged_count=Count('id', filter=Q(is_acknowledged=False)),
        )
        user = self.request.user
        context.update(
            {
                'filter_form': form,
                'site_hierarchy_data': build_site_hierarchy_payload(),
                'page_obj': page_obj,
                'is_paginated': page_obj.has_other_pages(),
                'querystring_no_page': query_no_page.urlencode(),
                'has_active_filters': any(filters.values()),
                'active_count': alert_counts['active_count'] or 0,
                'resolved_count': alert_counts['resolved_count'] or 0,
                'acknowledged_count': alert_counts['acknowledged_count'] or 0,
                'unacknowledged_count': alert_counts['unacknowledged_count'] or 0,
                'can_acknowledge': user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
                'can_manage_settings': user.is_portal_admin,
            }
        )
        return context


class AlertDetailView(LoginRequiredMixin, DetailView):
    """Detailed view of a single NetworkAlert with inventory context, downtime, and acknowledgement."""

    model = NetworkAlert
    template_name = 'monitoring/alert_detail.html'
    context_object_name = 'alert'

    def get_queryset(self):
        return NetworkAlert.objects.select_related(
            'zabbix_host',
            'site_location',
            'inventory_record',
            'acknowledged_by',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['can_acknowledge'] = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        return context


class AlertAcknowledgeView(RoleRequiredMixin, View):
    """
    Allow Admin and Network Engineer users to acknowledge an alert without closing/resolving
    the underlying Zabbix problem. Viewers receive 403 Forbidden.
    """

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def post(self, request, pk, *args, **kwargs):
        alert = get_object_or_404(NetworkAlert, pk=pk)
        note = request.POST.get('acknowledgement_note', '').strip()
        if not note and request.content_type == 'application/json':
            try:
                body = json.loads(request.body.decode('utf-8') or '{}')
                note = str(body.get('acknowledgement_note', '')).strip()
            except ValueError:
                pass

        acknowledge_network_alert(alert, request.user, note=note)
        record_portal_audit(
            action=PortalAuditLog.Action.ALERT_ACKNOWLEDGED,
            user=request.user,
            target=f'{alert.device_name} (Event {alert.zabbix_event_id})',
            details=note or 'Alert acknowledged',
            request=request,
        )

        wants_json = (
            'application/json' in request.headers.get('Accept', '')
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        )
        if wants_json:
            return JsonResponse(
                {
                    'ok': True,
                    'alert_id': str(alert.pk),
                    'is_acknowledged': alert.is_acknowledged,
                    'acknowledged_by': request.user.username,
                    'acknowledged_at': timezone.localtime(alert.acknowledged_at).strftime('%Y-%m-%d %H:%M:%S'),
                    'status': alert.get_status_display(),
                }
            )

        messages.success(
            request,
            f'Alert for "{alert.device_name}" acknowledged by {request.user.username}. (Zabbix problem remains open until Zabbix reports recovery.)',
        )
        next_url = (request.POST.get('next') or '').strip()
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect('monitoring:alert_detail', pk=alert.pk)


class AlertSettingsView(RoleRequiredMixin, View):
    """Admin-only view to manage global Zabbix alert polling and detection settings."""

    template_name = 'monitoring/alert_settings.html'
    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, *args, **kwargs):
        settings_obj = AlertNotificationSettings.get_solo()
        form = AlertNotificationSettingsForm(instance=settings_obj)
        return render(request, self.template_name, {'form': form, 'settings_obj': settings_obj})

    def post(self, request, *args, **kwargs):
        settings_obj = AlertNotificationSettings.get_solo()
        form = AlertNotificationSettingsForm(request.POST, instance=settings_obj)
        if not form.is_valid():
            return render(request, self.template_name, {'form': form, 'settings_obj': settings_obj})

        updated = form.save(commit=False)
        updated.updated_by = request.user
        updated.save()
        record_portal_audit(
            action=PortalAuditLog.Action.ZABBIX_SETTINGS_UPDATED,
            user=request.user,
            target='AlertNotificationSettings',
            details=(
                f'auto_poll={updated.auto_poll_enabled}, '
                f'interval={updated.poll_interval_seconds}s, '
                f'critical_min_severity={updated.critical_min_severity}'
            ),
            request=request,
        )
        messages.success(request, 'Notification settings updated successfully.')
        return redirect('monitoring:alert_settings')


class NotificationFeedAPIView(LoginRequiredMixin, View):
    """
    Authenticated JSON endpoint polled periodically by the portal UI.
    Triggers cooldown-protected backend Zabbix sync when poll=1 and returns unread/popup items.
    """

    def get(self, request, *args, **kwargs):
        trigger_sync = request.GET.get('poll', '0') == '1'
        raw_active_ids = (request.GET.get('active_ids') or '').strip()
        active_popup_ids = [item.strip() for item in raw_active_ids.split(',') if item.strip()][:20]
        payload = get_user_notifications_payload(
            request.user,
            trigger_sync=trigger_sync,
            active_popup_ids=active_popup_ids,
        )
        return JsonResponse(payload)


class NotificationMarkReadView(LoginRequiredMixin, View):
    """Mark a single user notification as read (distinct from acknowledging the alert)."""

    def post(self, request, pk, *args, **kwargs):
        notif = get_object_or_404(UserAlertNotification, pk=pk, user=request.user)
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = timezone.now()
            notif.save(update_fields=['is_read', 'read_at'])
        unread_count = UserAlertNotification.objects.filter(
            user=request.user,
            is_read=False,
            alert__zabbix_host__device_type=ZabbixHost.DeviceType.ROUTER,
        ).count()
        return JsonResponse({'ok': True, 'unread_count': unread_count})


class NotificationPopupDeliveredView(LoginRequiredMixin, View):
    """Confirm browser toast rendering before marking router notifications as delivered."""

    def post(self, request, *args, **kwargs):
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body.decode('utf-8') or '{}')
            except ValueError:
                data = {}
            raw_ids = data.get('notification_ids') or []
        else:
            raw_ids = request.POST.getlist('notification_ids')

        if not isinstance(raw_ids, list):
            raw_ids = [raw_ids]
        updated = mark_popups_delivered(request.user, raw_ids)
        return JsonResponse({'ok': True, 'updated': updated})


class NotificationMarkAllReadView(LoginRequiredMixin, View):
    """Mark all unread notifications for the authenticated user as read."""

    def post(self, request, *args, **kwargs):
        UserAlertNotification.objects.filter(user=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return JsonResponse({'ok': True, 'unread_count': 0})


class NotificationPreferenceUpdateView(LoginRequiredMixin, View):
    """Update the authenticated user's notification sound or popup preference."""

    def post(self, request, *args, **kwargs):
        pref = NotificationPreference.for_user(request.user)
        was_popup_enabled = pref.popup_enabled
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body.decode('utf-8') or '{}')
            except ValueError:
                data = {}
        else:
            data = request.POST

        if 'sound_enabled' in data:
            val = data.get('sound_enabled')
            pref.sound_enabled = val if isinstance(val, bool) else str(val).lower() in {'1', 'true', 'yes', 'on'}
        if 'popup_enabled' in data:
            val = data.get('popup_enabled')
            pref.popup_enabled = val if isinstance(val, bool) else str(val).lower() in {'1', 'true', 'yes', 'on'}
        pref.save()
        if not was_popup_enabled and pref.popup_enabled:
            expire_user_backlog_on_popup_reenable(request.user)
        return JsonResponse(
            {
                'ok': True,
                'sound_enabled': pref.sound_enabled,
                'popup_enabled': pref.popup_enabled,
            }
        )
