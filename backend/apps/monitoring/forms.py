from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.inventory.models import NetworkInventory, SiteLocation

from .models import AlertNotificationSettings, DeviceInventory, NetworkAlert, ZabbixHost, ZabbixHostMapping, ZabbixProblem


class MonitorFilterForm(forms.Form):
    """Filter form for the Zabbix Monitor Dashboard."""

    MONITORING_STATUS_CHOICES = (
        ('ENABLED', 'Active / Monitored'),
        ('ALL', 'All Synced Hosts'),
        ('DISABLED', 'Disabled Only'),
    )

    q = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Search device name, IP, Area Office, or problem...',
                'autocomplete': 'off',
            }
        ),
    )
    device_type = forms.ChoiceField(
        required=False,
        label='Device Type',
        choices=[('', 'All Device Types')] + list(ZabbixHost.DeviceType.choices),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    area_office = forms.ChoiceField(required=False, label='Area Office', widget=forms.Select(attrs={'class': 'form-select'}))
    connectivity = forms.ChoiceField(
        required=False,
        label='Connectivity Status',
        choices=[('', 'All Connectivity States')] + list(ZabbixHost.ConnectivityStatus.choices),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    problem_severity = forms.ChoiceField(
        required=False,
        label='Problem Severity',
        choices=(
            [
                ('', 'All Problem States'),
                ('active', 'Has Active Problems'),
                ('none', 'No Active Problems'),
            ]
            + [(str(code), label) for code, label in reversed(ZabbixProblem.Severity.choices)]
        ),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    monitoring_status = forms.ChoiceField(
        required=False,
        label='Monitoring State',
        choices=MONITORING_STATUS_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    division = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    district = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    site = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    availability = forms.ChoiceField(
        required=False,
        choices=[('', 'All Interface States')] + list(ZabbixHost.AvailabilityStatus.choices),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    mapping_status = forms.ChoiceField(
        required=False,
        choices=(('', 'All Mapping States'), ('mapped', 'Mapped to Inventory'), ('unmapped', 'Unmapped')),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base_sites_qs = SiteLocation.objects.filter(is_sample=False)
        self.fields['division'].choices = self._site_choices('division', 'All Divisions', queryset=base_sites_qs)

        area_vals = self._distinct_site_values('area_office', queryset=base_sites_qs)
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(v, v) for v in area_vals]

        selected_area = (self.initial.get('area_office') or '').strip()
        if selected_area and selected_area not in area_vals:
            selected_area = ''
            self.initial['area_office'] = ''

        district_sites_qs = base_sites_qs.filter(area_office=selected_area) if selected_area else base_sites_qs
        district_vals = self._distinct_site_values('district', queryset=district_sites_qs)
        self.fields['district'].choices = [('', 'All Districts')] + [(v, v) for v in district_vals]

        selected_district = (self.initial.get('district') or '').strip()
        if selected_district and selected_district not in district_vals:
            selected_district = ''
            self.initial['district'] = ''

        site_options_qs = district_sites_qs.filter(district=selected_district) if selected_district else district_sites_qs
        sites = list(site_options_qs.order_by('site_name'))
        valid_site_ids = {str(s.pk) for s in sites}
        self.fields['site'].choices = [('', 'All Sites')] + [
            (str(s.pk), f'{s.site_name} ({s.district})') for s in sites
        ]
        selected_site = (self.initial.get('site') or '').strip()
        if selected_site and selected_site not in valid_site_ids:
            self.initial['site'] = ''

    @staticmethod
    def _distinct_site_values(field_name: str, *, queryset=None) -> list[str]:
        base_qs = queryset if queryset is not None else SiteLocation.objects.filter(is_sample=False)
        return list(
            base_qs.exclude(**{field_name: ''})
            .values_list(field_name, flat=True)
            .distinct()
            .order_by(field_name)
        )

    @classmethod
    def _site_choices(cls, field_name: str, empty_label: str, *, queryset=None) -> list[tuple[str, str]]:
        vals = cls._distinct_site_values(field_name, queryset=queryset)
        return [('', empty_label)] + [(v, v) for v in vals]


class ZabbixHostMappingForm(forms.ModelForm):
    """
    Form to explicitly map a Zabbix host to an existing SiteLocation, optional NetworkInventory
    circuit, and (for Admin users) an optional manual Device Type override.
    """

    class Meta:
        model = ZabbixHostMapping
        fields = ['site_location', 'inventory_record', 'device_type', 'notes']
        labels = {
            'site_location': 'Physical Site Location',
            'inventory_record': 'Associated Network Circuit / Connection (Optional)',
            'device_type': 'Manual Device Type (Admin Only)',
            'notes': 'Mapping Notes',
        }
        widgets = {
            'site_location': forms.Select(attrs={'class': 'form-select'}),
            'inventory_record': forms.Select(attrs={'class': 'form-select'}),
            'device_type': forms.Select(attrs={'class': 'form-select'}),
            'notes': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'Optional device role or rack note'}
            ),
        }

    def __init__(
        self,
        *args,
        zabbix_host: ZabbixHost | None = None,
        can_assign_device_type: bool = False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.zabbix_host = zabbix_host
        self.can_assign_device_type = can_assign_device_type
        site_filter = Q(is_sample=False)
        inv_filter = Q(is_sample=False)
        if self.instance and self.instance.pk:
            if self.instance.site_location_id:
                site_filter |= Q(pk=self.instance.site_location_id)
            if self.instance.inventory_record_id:
                inv_filter |= Q(pk=self.instance.inventory_record_id)
        self.fields['site_location'].queryset = SiteLocation.objects.filter(site_filter).order_by(
            'division', 'area_office', 'site_name'
        )
        self.fields['inventory_record'].queryset = (
            NetworkInventory.objects.filter(inv_filter)
            .select_related('site_location')
            .order_by('site_name', 'connection_name')
        )
        self.fields['inventory_record'].required = False

        if can_assign_device_type:
            self.fields['site_location'].required = False
            self.fields['device_type'].required = False
            self.fields['device_type'].choices = [
                ('', '— Auto-detect from Zabbix tags / groups / inventory —')
            ] + list(ZabbixHost.DeviceType.choices)
        else:
            self.fields['site_location'].required = True
            self.fields.pop('device_type', None)

    def clean(self):
        cleaned = super().clean()
        site = cleaned.get('site_location')
        inv = cleaned.get('inventory_record')
        dtype = cleaned.get('device_type', '') if self.can_assign_device_type else ''

        if inv is not None and site is not None and inv.site_location_id != site.pk:
            raise ValidationError(
                {
                    'inventory_record': (
                        f'Selected connection "{inv.connection_name}" belongs to '
                        f'"{inv.site_name}", not "{site.site_name}".'
                    )
                }
            )
        if not self.can_assign_device_type and site is None:
            raise ValidationError({'site_location': 'Select a physical site location.'})
        if self.can_assign_device_type and site is None and not dtype:
            raise ValidationError(
                'Select either a Physical Site Location or a Manual Device Type.'
            )
        return cleaned


class ZabbixDeviceTypeForm(forms.Form):
    """Admin-only form to assign or clear explicit ZabbixHostMapping.device_type."""

    device_type = forms.ChoiceField(
        required=False,
        label='Device Type',
        choices=[('', 'Auto-detect from Zabbix metadata')] + list(ZabbixHost.DeviceType.choices),
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )


class AlertHistoryFilterForm(forms.Form):
    """Filter form for the Network Alert History page."""

    STATUS_CHOICES = (
        ('', 'All Statuses'),
        ('active', 'Active Alerts'),
        ('resolved', 'Resolved Alerts'),
        ('acknowledged', 'Acknowledged Alerts'),
        ('unacknowledged', 'Unacknowledged Alerts'),
    )

    q = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Search device, IP, problem, or site...',
                'autocomplete': 'off',
            }
        ),
    )
    division = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    area_office = forms.ChoiceField(required=False, label='Area Office', widget=forms.Select(attrs={'class': 'form-select'}))
    district = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    site = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    device = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Device / router name'}),
    )
    severity = forms.ChoiceField(
        required=False,
        choices=[('', 'All Severities')] + list(ZabbixProblem.Severity.choices),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    status = forms.ChoiceField(
        required=False,
        choices=STATUS_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    date_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    date_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base_sites_qs = SiteLocation.objects.filter(is_sample=False)
        self.fields['division'].choices = MonitorFilterForm._site_choices(
            'division', 'All Divisions', queryset=base_sites_qs
        )

        area_vals = MonitorFilterForm._distinct_site_values('area_office', queryset=base_sites_qs)
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(v, v) for v in area_vals]

        selected_area = (self.initial.get('area_office') or '').strip()
        if selected_area and selected_area not in area_vals:
            selected_area = ''
            self.initial['area_office'] = ''

        district_sites_qs = base_sites_qs.filter(area_office=selected_area) if selected_area else base_sites_qs
        district_vals = MonitorFilterForm._distinct_site_values('district', queryset=district_sites_qs)
        self.fields['district'].choices = [('', 'All Districts')] + [(v, v) for v in district_vals]

        selected_district = (self.initial.get('district') or '').strip()
        if selected_district and selected_district not in district_vals:
            selected_district = ''
            self.initial['district'] = ''

        site_options_qs = district_sites_qs.filter(district=selected_district) if selected_district else district_sites_qs
        sites = list(site_options_qs.order_by('site_name'))
        valid_site_ids = {str(s.pk) for s in sites}
        self.fields['site'].choices = [('', 'All Sites')] + [
            (str(s.pk), f'{s.site_name} ({s.district})') for s in sites
        ]
        selected_site = (self.initial.get('site') or '').strip()
        if selected_site and selected_site not in valid_site_ids:
            self.initial['site'] = ''


class AlertNotificationSettingsForm(forms.ModelForm):
    """Admin-only form to configure global Zabbix alert polling and detection behavior."""

    class Meta:
        model = AlertNotificationSettings
        fields = ['auto_poll_enabled', 'poll_interval_seconds', 'critical_min_severity', 'default_sound_enabled']
        labels = {
            'auto_poll_enabled': 'Enable Controlled Background Polling',
            'poll_interval_seconds': 'Minimum Zabbix Poll Cooldown (seconds)',
            'critical_min_severity': 'Minimum Severity for Critical Alerts',
            'default_sound_enabled': 'Enable Sound by Default for New Users',
        }
        widgets = {
            'auto_poll_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'poll_interval_seconds': forms.NumberInput(attrs={'class': 'form-control', 'min': '15'}),
            'critical_min_severity': forms.Select(attrs={'class': 'form-select'}),
            'default_sound_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class DeviceInventoryForm(forms.ModelForm):
    """Admin-only form to register or update a Router, Managed/Unmanaged Switch, PC, or Other device."""

    class Meta:
        model = DeviceInventory
        fields = [
            'device_name',
            'device_type',
            'is_unmanaged',
            'ip_address',
            'site_location',
            'inventory_record',
            'zabbix_host',
            'description',
        ]
        labels = {
            'device_name': 'Device Name',
            'device_type': 'Device Type',
            'is_unmanaged': 'Unmanaged Device (No Management IP / SNMP — e.g. Unmanaged Switch)',
            'ip_address': 'IP Address (Optional for unmanaged switches)',
            'site_location': 'Site Location',
            'inventory_record': 'Related Circuit ID / Connection',
            'zabbix_host': 'Linked Zabbix Host (Optional)',
            'description': 'Description',
        }
        widgets = {
            'device_name': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g. Kosgama Router 01 or Floor 2 Unmanaged Switch'}
            ),
            'device_type': forms.Select(attrs={'class': 'form-select'}),
            'is_unmanaged': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'ip_address': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g. 10.238.99.1 (leave blank for unmanaged switches)'}
            ),
            'site_location': forms.Select(attrs={'class': 'form-select'}),
            'inventory_record': forms.Select(attrs={'class': 'form-select'}),
            'zabbix_host': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(
                attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional hardware location, rack, or managed/unmanaged switch note'}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        site_filter = Q(is_sample=False)
        inv_filter = Q(is_sample=False)
        if self.instance and self.instance.pk:
            if self.instance.site_location_id:
                site_filter |= Q(pk=self.instance.site_location_id)
            if self.instance.inventory_record_id:
                inv_filter |= Q(pk=self.instance.inventory_record_id)
        self.fields['site_location'].queryset = SiteLocation.objects.filter(site_filter).order_by(
            'division', 'area_office', 'site_name'
        )
        self.fields['site_location'].required = False
        self.fields['inventory_record'].queryset = (
            NetworkInventory.objects.filter(inv_filter)
            .select_related('site_location')
            .order_by('site_name', 'connection_name')
        )
        self.fields['inventory_record'].required = False

        # Restrict selectable Zabbix hosts to unlinked hosts + current instance's host
        linked_qs = DeviceInventory.objects.exclude(zabbix_host__isnull=True)
        if self.instance and self.instance.pk:
            linked_qs = linked_qs.exclude(pk=self.instance.pk)
        taken_host_ids = linked_qs.values_list('zabbix_host_id', flat=True)
        self.fields['zabbix_host'].queryset = ZabbixHost.objects.exclude(
            pk__in=taken_host_ids
        ).order_by('display_name', 'host_code')
        self.fields['zabbix_host'].required = False
        self.fields['description'].required = False
