import ipaddress
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class SiteLocation(models.Model):
    """
    Normalized physical site location shared across one or more network connections,
    structured for future Leaflet map visualization.
    """

    division = models.CharField(max_length=120, db_index=True)
    area_office = models.CharField(max_length=120, db_index=True, verbose_name='Area Office')
    district = models.CharField(max_length=120, db_index=True)
    site_name = models.CharField(max_length=160, db_index=True, verbose_name='Site Name / Unit')
    full_address = models.TextField(blank=True, verbose_name='Full Address')
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('-90.0')), MaxValueValidator(Decimal('90.0'))],
        help_text='Decimal degrees between -90 and 90 (optional).',
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('-180.0')), MaxValueValidator(Decimal('180.0'))],
        help_text='Decimal degrees between -180 and 180 (optional).',
    )
    is_sample = models.BooleanField(
        default=False,
        db_index=True,
        help_text='Marks fictional demonstration records used for testing.',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division', 'area_office', 'district', 'site_name']
        verbose_name = 'Site Location'
        verbose_name_plural = 'Site Locations'
        constraints = [
            models.UniqueConstraint(
                fields=['division', 'area_office', 'district', 'site_name'],
                name='uniq_site_location_identity',
            ),
        ]
        indexes = [
            models.Index(fields=['division', 'area_office', 'district'], name='site_region_idx'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.latitude is not None and not (Decimal('-90') <= self.latitude <= Decimal('90')):
            errors['latitude'] = 'Latitude must be between -90 and 90 degrees.'
        if self.longitude is not None and not (Decimal('-180') <= self.longitude <= Decimal('180')):
            errors['longitude'] = 'Longitude must be between -180 and 180 degrees.'
        if (self.latitude is None) != (self.longitude is None):
            msg = 'Provide both latitude and longitude, or leave both blank if unmapped.'
            errors.setdefault('latitude', msg)
            errors.setdefault('longitude', msg)
        if errors:
            raise ValidationError(errors)

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def coordinates_display(self) -> str:
        if self.has_coordinates:
            return f'{self.latitude}, {self.longitude}'
        return 'Not mapped'

    def __str__(self) -> str:
        return f'{self.site_name} ({self.district}, {self.division})'


class NetworkInventory(models.Model):
    """
    Stores network subnet allocations, site locations, gateways, and circuit details
    for EDL internal search and inventory management.
    """

    class ConnectionType(models.TextChoices):
        FIBER = 'FIBER', 'Fiber Optic'
        ADSL = 'ADSL', 'ADSL'
        MPLS = 'MPLS', 'MPLS'
        LTE = 'LTE', 'LTE / 4G / 5G'
        BROADBAND = 'BROADBAND', 'Broadband'
        OTHER = 'OTHER', 'Other'

    LEGACY_CONNECTION_TYPE_LABELS = {
        'LEASED_LINE': 'Leased Line (Legacy)',
        'VPN': 'VPN (Legacy)',
        'MICROWAVE': 'Microwave (Legacy)',
        'WIRELESS': 'Wireless (Legacy)',
    }

    site_location = models.ForeignKey(
        SiteLocation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='connections',
        help_text='Shared geographical site record for this network connection.',
    )
    division = models.CharField(max_length=120, db_index=True)
    area_office = models.CharField(max_length=120, db_index=True, verbose_name='Area Office')
    district = models.CharField(max_length=120, db_index=True)
    site_name = models.CharField(max_length=160, db_index=True, verbose_name='Site Name / Unit')
    connection_name = models.CharField(
        max_length=160,
        db_index=True,
        verbose_name='Circuit ID / Connection Number',
    )
    provider = models.CharField(max_length=120, db_index=True, verbose_name='ISP / Provider')
    connection_type = models.CharField(
        max_length=32,
        choices=ConnectionType.choices,
        default=ConnectionType.FIBER,
        db_index=True,
    )
    ip_range = models.CharField(
        max_length=64,
        db_index=True,
        verbose_name='IP Range / CIDR',
        help_text='IPv4 or IPv6 CIDR notation, e.g. 192.168.10.0/24',
    )
    ip_version = models.PositiveSmallIntegerField(default=4, editable=False, db_index=True)
    prefix_length = models.PositiveSmallIntegerField(default=24, editable=False, db_index=True)
    gateway_ip = models.GenericIPAddressField(
        protocol='both',
        unpack_ipv4=True,
        blank=True,
        null=True,
        db_index=True,
        verbose_name='Gateway IP',
    )
    provider_sdwan_serial_number = models.CharField(
        max_length=120,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Provider/SDWAN Serial Number',
    )
    address = models.TextField(blank=True, verbose_name='Address / Location')
    description = models.TextField(blank=True)
    is_sample = models.BooleanField(
        default=False,
        db_index=True,
        help_text='Marks fictional demonstration records used for testing.',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_network_records',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_network_records',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division', 'area_office', 'site_name', '-prefix_length', 'ip_range']
        verbose_name = 'Network Inventory Record'
        verbose_name_plural = 'Network Inventory Records'
        constraints = [
            models.UniqueConstraint(
                fields=['ip_range', 'site_name', 'connection_name'],
                name='uniq_inventory_cidr_site_connection',
            ),
        ]
        indexes = [
            models.Index(fields=['division', 'area_office', 'district'], name='inv_region_idx'),
            models.Index(fields=['ip_version', '-prefix_length'], name='inv_ip_spec_idx'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        parsed_network = None

        if self.site_location_id and self.site_location is not None:
            self.division = self.site_location.division
            self.area_office = self.site_location.area_office
            self.district = self.site_location.district
            self.site_name = self.site_location.site_name
            if not self.address and self.site_location.full_address:
                self.address = self.site_location.full_address

        raw_cidr = (self.ip_range or '').strip()
        if not raw_cidr:
            errors['ip_range'] = 'IP Range / CIDR is required.'
        else:
            try:
                parsed_network = ipaddress.ip_network(raw_cidr, strict=False)
                self.ip_range = str(parsed_network)
                self.ip_version = parsed_network.version
                self.prefix_length = parsed_network.prefixlen
            except ValueError:
                errors['ip_range'] = (
                    'Enter a valid IPv4 or IPv6 CIDR range (for example, 192.168.10.0/24).'
                )

        if self.gateway_ip:
            raw_gw = str(self.gateway_ip).strip()
            try:
                parsed_gw = ipaddress.ip_address(raw_gw)
                self.gateway_ip = str(parsed_gw)
                if parsed_network is not None and parsed_gw.version != parsed_network.version:
                    errors['gateway_ip'] = (
                        f'Gateway IP must be IPv{parsed_network.version} to match {self.ip_range}.'
                    )
            except ValueError:
                errors['gateway_ip'] = 'Enter a valid IPv4 or IPv6 gateway address.'

        if errors:
            raise ValidationError(errors)

    def _sync_site_location(self):
        """Ensure every NetworkInventory record links to a shared SiteLocation record."""
        if self.site_location_id is None and self.division and self.area_office and self.district and self.site_name:
            site, created = SiteLocation.objects.get_or_create(
                division=self.division.strip(),
                area_office=self.area_office.strip(),
                district=self.district.strip(),
                site_name=self.site_name.strip(),
                defaults={
                    'full_address': (self.address or '').strip(),
                    'is_sample': self.is_sample,
                },
            )
            if not created:
                update_fields = []
                if self.address and not site.full_address:
                    site.full_address = self.address.strip()
                    update_fields.append('full_address')
                if not self.is_sample and site.is_sample:
                    site.is_sample = False
                    update_fields.append('is_sample')
                if update_fields:
                    update_fields.append('updated_at')
                    site.save(update_fields=update_fields)
            self.site_location = site

    def save(self, *args, **kwargs):
        self._sync_site_location()
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def latitude(self):
        return self.site_location.latitude if self.site_location_id else None

    @property
    def longitude(self):
        return self.site_location.longitude if self.site_location_id else None

    @property
    def coordinates_display(self) -> str:
        if self.site_location_id and self.site_location:
            return self.site_location.coordinates_display
        return 'Not mapped'

    @property
    def network_object(self):
        return ipaddress.ip_network(self.ip_range, strict=False)

    def get_subnet_summary(self) -> dict:
        """Compute readable subnet metadata using Python's ipaddress module."""
        net = self.network_object
        total_addresses = net.num_addresses
        if net.version == 4:
            if net.prefixlen <= 30:
                usable_hosts = total_addresses - 2
                first_host = str(net.network_address + 1)
                last_host = str(net.broadcast_address - 1)
            elif net.prefixlen == 31:
                usable_hosts = 2
                first_host = str(net.network_address)
                last_host = str(net.broadcast_address)
            else:
                usable_hosts = 1
                first_host = str(net.network_address)
                last_host = str(net.network_address)
            broadcast_display = str(net.broadcast_address)
        else:
            usable_hosts = total_addresses
            first_host = str(net.network_address)
            last_host = str(net[-1])
            broadcast_display = 'N/A (IPv6)'

        return {
            'network_address': str(net.network_address),
            'broadcast_address': broadcast_display,
            'netmask': str(net.netmask),
            'hostmask': str(net.hostmask),
            'prefix_length': net.prefixlen,
            'ip_version': f'IPv{net.version}',
            'total_addresses': total_addresses,
            'usable_hosts': usable_hosts,
            'first_usable': first_host,
            'last_usable': last_host,
        }

    @property
    def connection_type_label(self) -> str:
        """Display active ConnectionType labels cleanly and annotate preserved legacy types."""
        active_map = dict(self.ConnectionType.choices)
        if self.connection_type in active_map:
            return active_map[self.connection_type]
        return self.LEGACY_CONNECTION_TYPE_LABELS.get(self.connection_type, self.connection_type)

    @property
    def is_legacy_connection_type(self) -> bool:
        return self.connection_type not in self.ConnectionType.values

    def __str__(self) -> str:
        return f'{self.site_name} — {self.connection_name} ({self.ip_range})'


class InventoryAuditLog(models.Model):
    """
    Immutable audit trail for network inventory creation, updates, deletions,
    and bulk CSV import/export operations.
    """

    class Action(models.TextChoices):
        CREATED = 'CREATED', 'Created'
        UPDATED = 'UPDATED', 'Updated'
        DELETED = 'DELETED', 'Deleted'
        IMPORTED = 'IMPORTED', 'Imported (CSV)'
        EXPORTED = 'EXPORTED', 'Exported (CSV)'

    action = models.CharField(max_length=20, choices=Action.choices, db_index=True)
    inventory_record = models.ForeignKey(
        NetworkInventory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    record_id_snapshot = models.CharField(max_length=64, blank=True, default='')
    record_summary = models.CharField(max_length=255)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_audit_logs',
    )
    username_snapshot = models.CharField(max_length=150, db_index=True)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Inventory Audit Log'
        verbose_name_plural = 'Inventory Audit Logs'

    def __str__(self) -> str:
        return f'[{self.action}] {self.record_summary} by {self.username_snapshot}'
