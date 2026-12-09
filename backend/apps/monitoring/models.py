from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.inventory.models import NetworkInventory, SiteLocation


class ZabbixHost(models.Model):
    """
    Cached snapshot of a host monitored in Zabbix, updated via backend synchronization.
    """

    class MonitoringStatus(models.TextChoices):
        ENABLED = 'ENABLED', 'Enabled'
        DISABLED = 'DISABLED', 'Disabled'

    class AvailabilityStatus(models.TextChoices):
        AVAILABLE = 'AVAILABLE', 'Available'
        UNAVAILABLE = 'UNAVAILABLE', 'Unavailable'
        UNKNOWN = 'UNKNOWN', 'Unknown'

    class ConnectivityStatus(models.TextChoices):
        CONNECTED = 'CONNECTED', 'Connected'
        DISCONNECTED = 'DISCONNECTED', 'Disconnected'
        UNKNOWN = 'UNKNOWN', 'Unknown'

    class DeviceType(models.TextChoices):
        ROUTER = 'ROUTER', 'Router'
        SWITCH = 'SWITCH', 'Switch'
        PC = 'PC', 'PC / Computer'
        OTHER = 'OTHER', 'Other / Unclassified'

    zabbix_host_id = models.CharField(max_length=64, unique=True, db_index=True)
    host_code = models.CharField(max_length=255, db_index=True, help_text='Zabbix technical host name')
    display_name = models.CharField(max_length=255, db_index=True, help_text='Zabbix visible host name')
    primary_ip = models.CharField(max_length=64, blank=True, db_index=True)
    interfaces_json = models.JSONField(default=list, blank=True)
    host_groups = models.JSONField(default=list, blank=True)
    host_tags = models.JSONField(default=list, blank=True)
    zabbix_inventory_type = models.CharField(max_length=120, blank=True)
    device_type = models.CharField(
        max_length=20,
        choices=DeviceType.choices,
        default=DeviceType.OTHER,
        db_index=True,
    )
    device_type_source = models.CharField(max_length=64, blank=True)
    monitoring_status = models.CharField(
        max_length=20,
        choices=MonitoringStatus.choices,
        default=MonitoringStatus.ENABLED,
        db_index=True,
    )
    availability = models.CharField(
        max_length=20,
        choices=AvailabilityStatus.choices,
        default=AvailabilityStatus.UNKNOWN,
        db_index=True,
    )
    connectivity_status = models.CharField(
        max_length=20,
        choices=ConnectivityStatus.choices,
        default=ConnectivityStatus.UNKNOWN,
        db_index=True,
    )
    connectivity_source = models.CharField(max_length=120, blank=True)
    icmpping_value = models.CharField(max_length=32, blank=True)
    last_check_at = models.DateTimeField(null=True, blank=True, db_index=True)
    availability_error = models.TextField(blank=True)
    active_problem_count = models.PositiveIntegerField(default=0)
    latest_problem_summary = models.CharField(max_length=500, blank=True)
    latest_problem_severity = models.PositiveSmallIntegerField(null=True, blank=True)
    latest_problem_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_name', 'host_code']
        verbose_name = 'Zabbix Host'
        verbose_name_plural = 'Zabbix Hosts'
        indexes = [
            models.Index(fields=['monitoring_status', 'availability'], name='zabbix_host_status_avail_idx'),
            models.Index(fields=['monitoring_status', 'connectivity_status'], name='zbx_host_status_conn_idx'),
            models.Index(fields=['monitoring_status', 'device_type'], name='zbx_host_status_dtype_idx'),
        ]

    @property
    def host_groups_display(self) -> str:
        return ', '.join(self.host_groups) if self.host_groups else '—'

    @property
    def host_tags_display(self) -> str:
        if not self.host_tags:
            return '—'
        parts = []
        for item in self.host_tags:
            if not isinstance(item, dict):
                continue
            tag = str(item.get('tag') or '').strip()
            val = str(item.get('value') or '').strip()
            if tag and val:
                parts.append(f'{tag}={val}')
            elif tag:
                parts.append(tag)
        return ', '.join(parts) if parts else '—'

    @property
    def mapped_site(self) -> SiteLocation | None:
        mapping = getattr(self, 'inventory_mapping', None)
        return mapping.site_location if mapping else None

    def __str__(self) -> str:
        return f'{self.display_name} ({self.primary_ip or self.host_code})'


class ZabbixProblem(models.Model):
    """
    Active problem snapshot retrieved from Zabbix triggers/problems.
    """

    class Severity(models.IntegerChoices):
        NOT_CLASSIFIED = 0, 'Not classified'
        INFORMATION = 1, 'Information'
        WARNING = 2, 'Warning'
        AVERAGE = 3, 'Average'
        HIGH = 4, 'High'
        DISASTER = 5, 'Disaster'

    event_id = models.CharField(max_length=64, unique=True, db_index=True)
    zabbix_host = models.ForeignKey(
        ZabbixHost,
        on_delete=models.CASCADE,
        related_name='problems',
    )
    name = models.CharField(max_length=500)
    severity = models.PositiveSmallIntegerField(
        choices=Severity.choices,
        default=Severity.NOT_CLASSIFIED,
        db_index=True,
    )
    acknowledged = models.BooleanField(default=False)
    occurred_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-occurred_at', '-severity']
        verbose_name = 'Zabbix Problem'
        verbose_name_plural = 'Zabbix Problems'

    def __str__(self) -> str:
        return f'[{self.get_severity_display()}] {self.name}'


class ZabbixHostMapping(models.Model):
    """
    Explicitly links a Zabbix monitored host to an existing physical SiteLocation
    (and optionally a specific NetworkInventory circuit) and/or an explicit Admin-assigned
    device type, without assuming host IP or hostname equals physical site or hardware class.
    """

    zabbix_host = models.OneToOneField(
        ZabbixHost,
        on_delete=models.CASCADE,
        related_name='inventory_mapping',
    )
    site_location = models.ForeignKey(
        SiteLocation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='zabbix_host_mappings',
    )
    inventory_record = models.ForeignKey(
        NetworkInventory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='zabbix_host_mappings',
        help_text='Optional specific network connection/circuit at the selected physical site.',
    )
    device_type = models.CharField(
        max_length=20,
        choices=ZabbixHost.DeviceType.choices,
        blank=True,
        default='',
        db_index=True,
        help_text='Explicit Admin-assigned device type (Router, Switch, PC / Computer, Other / Unclassified).',
    )
    notes = models.CharField(max_length=255, blank=True)
    mapped_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_zabbix_mappings',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['site_location__division', 'site_location__site_name', 'zabbix_host__display_name']
        verbose_name = 'Zabbix Host Mapping'
        verbose_name_plural = 'Zabbix Host Mappings'

    def clean(self):
        super().clean()
        if self.inventory_record_id and self.inventory_record is not None:
            inv_site = self.inventory_record.site_location
            if self.site_location_id is None and inv_site is not None:
                self.site_location = inv_site
            elif inv_site is not None and self.site_location_id and inv_site.pk != self.site_location_id:
                raise ValidationError(
                    {
                        'inventory_record': (
                            f'Selected connection belongs to "{inv_site.site_name}", '
                            f'which does not match selected site "{self.site_location.site_name}".'
                        )
                    }
                )
        if self.site_location_id is None and not self.device_type:
            raise ValidationError(
                'Specify either a Physical Site Location or an explicit Device Type.'
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        target_parts = []
        if self.site_location_id and self.site_location is not None:
            target_parts.append(self.site_location.site_name)
        if self.device_type:
            target_parts.append(self.get_device_type_display())
        target = ' | '.join(target_parts) or 'Unassigned'
        return f'{self.zabbix_host.display_name} -> {target}'


class ZabbixSyncStatus(models.Model):
    """
    Tracks Zabbix API synchronization attempts and server connection health without storing credentials.
    """

    class Status(models.TextChoices):
        CONNECTED = 'CONNECTED', 'Connected'
        CONFIG_ERROR = 'CONFIG_ERROR', 'Not Configured / Invalid URL'
        AUTH_ERROR = 'AUTH_ERROR', 'Authentication Failed'
        UNAVAILABLE = 'UNAVAILABLE', 'Server Unavailable'
        API_ERROR = 'API_ERROR', 'API Error'

    status = models.CharField(max_length=24, choices=Status.choices, db_index=True)
    api_version = models.CharField(max_length=32, blank=True)
    message = models.TextField(blank=True)
    total_hosts = models.PositiveIntegerField(default=0)
    available_hosts = models.PositiveIntegerField(default=0)
    unavailable_hosts = models.PositiveIntegerField(default=0)
    problem_count = models.PositiveIntegerField(default=0)
    synced_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='zabbix_sync_logs',
    )
    synced_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-synced_at', '-pk']
        verbose_name = 'Zabbix Sync Status'
        verbose_name_plural = 'Zabbix Sync Statuses'

    def __str__(self) -> str:
        return f'{self.get_status_display()} @ {self.synced_at:%Y-%m-%d %H:%M:%S}'


class AlertNotificationSettings(models.Model):
    """
    Portal-wide Zabbix alert polling and detection settings managed by Admin users.
    """

    singleton_key = models.CharField(max_length=32, unique=True, default='default', editable=False)
    auto_poll_enabled = models.BooleanField(
        default=True,
        help_text='Allow authenticated portal sessions to trigger cooldown-limited backend Zabbix syncs.',
    )
    poll_interval_seconds = models.PositiveIntegerField(
        default=30,
        help_text='Minimum interval in seconds between server-side Zabbix API polls (minimum 15s).',
    )
    critical_min_severity = models.PositiveSmallIntegerField(
        choices=ZabbixProblem.Severity.choices,
        default=ZabbixProblem.Severity.HIGH,
        help_text='Minimum Zabbix severity always treated as a Critical alert.',
    )
    default_sound_enabled = models.BooleanField(
        default=True,
        help_text='Default sound notification preference for newly created user profiles.',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_alert_settings',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Alert Notification Settings'
        verbose_name_plural = 'Alert Notification Settings'

    @classmethod
    def get_solo(cls) -> 'AlertNotificationSettings':
        obj, _ = cls.objects.get_or_create(singleton_key='default')
        return obj

    def clean(self):
        super().clean()
        if self.poll_interval_seconds < 15:
            raise ValidationError({'poll_interval_seconds': 'Poll interval must be at least 15 seconds.'})

    def save(self, *args, **kwargs):
        if not self.pk:
            existing = type(self).objects.filter(singleton_key='default').first()
            if existing is not None:
                self.pk = existing.pk
                self._state.adding = False
        self.singleton_key = 'default'
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return 'Global Alert Notification Settings'


class NotificationPreference(models.Model):
    """Per-user sound and popup preferences for portal alert notifications."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notification_preference',
    )
    sound_enabled = models.BooleanField(default=True)
    popup_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def for_user(cls, user) -> 'NotificationPreference':
        defaults = {'sound_enabled': AlertNotificationSettings.get_solo().default_sound_enabled}
        pref, _ = cls.objects.get_or_create(user=user, defaults=defaults)
        return pref

    def __str__(self) -> str:
        return f'NotificationPreference({self.user.username}, sound={self.sound_enabled})'


class NetworkAlert(models.Model):
    """
    Persistent alert lifecycle record derived from Zabbix problem and recovery events.
    Keyed by unique zabbix_event_id to prevent duplicate event processing.
    """

    class Category(models.TextChoices):
        CRITICAL = 'CRITICAL', 'Critical'
        WARNING = 'WARNING', 'Warning'

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        RESOLVED = 'RESOLVED', 'Resolved'

    zabbix_event_id = models.CharField(max_length=64, unique=True, db_index=True)
    zabbix_recovery_event_id = models.CharField(max_length=64, blank=True, db_index=True)
    zabbix_host = models.ForeignKey(
        ZabbixHost,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='alerts',
    )
    device_name = models.CharField(max_length=255, db_index=True)
    host_code = models.CharField(max_length=255, blank=True)
    ip_address = models.CharField(max_length=64, blank=True, db_index=True)
    site_location = models.ForeignKey(
        SiteLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='network_alerts',
    )
    inventory_record = models.ForeignKey(
        NetworkInventory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='network_alerts',
    )
    problem_description = models.CharField(max_length=500)
    severity = models.PositiveSmallIntegerField(
        choices=ZabbixProblem.Severity.choices,
        default=ZabbixProblem.Severity.HIGH,
        db_index=True,
    )
    alert_category = models.CharField(
        max_length=16,
        choices=Category.choices,
        default=Category.CRITICAL,
        db_index=True,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    detected_at = models.DateTimeField(db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True, db_index=True)
    downtime_seconds = models.PositiveIntegerField(null=True, blank=True)

    is_acknowledged = models.BooleanField(default=False, db_index=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='acknowledged_alerts',
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledgement_note = models.CharField(max_length=255, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-detected_at', '-severity']
        verbose_name = 'Network Alert'
        verbose_name_plural = 'Network Alerts'
        indexes = [
            models.Index(fields=['status', 'is_acknowledged', '-detected_at'], name='alert_status_ack_idx'),
        ]

    @property
    def downtime_display(self) -> str:
        if self.downtime_seconds is None:
            return 'Ongoing' if self.status == self.Status.ACTIVE else '—'
        total = int(self.downtime_seconds)
        days, rem = divmod(total, 86400)
        hours, rem = divmod(rem, 3600)
        minutes, seconds = divmod(rem, 60)
        parts = []
        if days:
            parts.append(f'{days}d')
        if hours:
            parts.append(f'{hours}h')
        if minutes:
            parts.append(f'{minutes}m')
        if seconds or not parts:
            parts.append(f'{seconds}s')
        return ' '.join(parts)

    def __str__(self) -> str:
        return f'[{self.get_status_display()}] {self.device_name}: {self.problem_description}'


class UserAlertNotification(models.Model):
    """
    Per-user delivery, read-state, and popup-tracking record for problem and recovery alerts.
    """

    class NotificationType(models.TextChoices):
        PROBLEM = 'PROBLEM', 'Problem Alert'
        RECOVERY = 'RECOVERY', 'Recovery'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='alert_notifications',
    )
    alert = models.ForeignKey(
        NetworkAlert,
        on_delete=models.CASCADE,
        related_name='user_notifications',
    )
    notification_type = models.CharField(
        max_length=16,
        choices=NotificationType.choices,
        default=NotificationType.PROBLEM,
        db_index=True,
    )
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    popup_delivered = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'User Alert Notification'
        verbose_name_plural = 'User Alert Notifications'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'alert', 'notification_type'],
                name='uniq_user_alert_notif_type',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'is_read', '-created_at'], name='user_notif_unread_idx'),
        ]

    def __str__(self) -> str:
        return f'{self.user.username} <- {self.notification_type} #{self.alert_id}'


class DeviceInventory(models.Model):
    """
    Verified physical network device asset (Router, Switch, or PC / Computer) registered
    for EDL monitoring & counting, including unmanaged switches without IPs or Zabbix records.
    """

    class DeviceType(models.TextChoices):
        ROUTER = 'ROUTER', 'Router'
        SWITCH = 'SWITCH', 'Switch'
        PC = 'PC', 'PC / Computer'
        OTHER = 'OTHER', 'Other'

    device_name = models.CharField(max_length=160, db_index=True)
    device_type = models.CharField(
        max_length=20,
        choices=DeviceType.choices,
        db_index=True,
    )
    is_unmanaged = models.BooleanField(
        default=False,
        help_text='Check for unmanaged switches or hardware without a management IP or SNMP monitoring.',
    )
    ip_address = models.GenericIPAddressField(
        protocol='both',
        unpack_ipv4=True,
        blank=True,
        null=True,
        db_index=True,
        help_text='Optional for unmanaged switches; required for PCs unless linked to a Zabbix host with an IP.',
    )
    site_location = models.ForeignKey(
        SiteLocation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='registered_devices',
    )
    inventory_record = models.ForeignKey(
        NetworkInventory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='registered_devices',
        verbose_name='Related Circuit ID / Connection',
    )
    zabbix_host = models.OneToOneField(
        ZabbixHost,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='registered_device',
        help_text='Optional link to the corresponding Zabbix host to avoid duplicate counting.',
    )
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_device_inventory',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_device_inventory',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['device_type', 'device_name']
        verbose_name = 'Registered Device Inventory'
        verbose_name_plural = 'Registered Device Inventory'
        constraints = [
            models.UniqueConstraint(
                fields=['ip_address'],
                condition=Q(ip_address__gt=''),
                name='uniq_device_inventory_ip',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if isinstance(self.device_name, str):
            self.device_name = self.device_name.strip()
        if not self.device_name:
            errors['device_name'] = 'Device Name is required.'

        if self.inventory_record_id and self.inventory_record is not None:
            inv_site = self.inventory_record.site_location
            if self.site_location_id is None and inv_site is not None:
                self.site_location = inv_site
            elif inv_site is not None and self.site_location_id and inv_site.pk != self.site_location_id:
                errors['inventory_record'] = (
                    f'Selected circuit "{self.inventory_record.connection_name}" belongs to '
                    f'"{inv_site.site_name}", which does not match "{self.site_location.site_name}".'
                )

        if not self.ip_address and self.zabbix_host_id and self.zabbix_host is not None:
            host_ip = (self.zabbix_host.primary_ip or '').strip()
            if host_ip:
                try:
                    import ipaddress
                    parsed = ipaddress.ip_address(host_ip)
                    if not (parsed.is_unspecified or parsed.is_loopback):
                        self.ip_address = str(parsed)
                except ValueError:
                    pass

        if self.device_type == self.DeviceType.PC and not self.ip_address:
            errors['ip_address'] = 'IP Address is required for PC / Computer records.'

        if self.ip_address:
            conflict_qs = DeviceInventory.objects.filter(ip_address=self.ip_address)
            if self.pk:
                conflict_qs = conflict_qs.exclude(pk=self.pk)
            if conflict_qs.exists():
                errors['ip_address'] = 'Another registered device already uses this IP address.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        ip_label = self.ip_address or 'Unmanaged / No IP'
        return f'{self.device_name} ({self.get_device_type_display()}, {ip_label})'
