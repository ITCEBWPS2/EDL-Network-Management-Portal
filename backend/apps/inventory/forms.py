import ipaddress
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from .models import NetworkInventory, SiteLocation
from .services import (
    SEARCH_TYPE_CHOICES,
    get_operational_inventory_queryset,
    get_operational_sites_queryset,
)


class NetworkSearchForm(forms.Form):
    """Search and advanced filter form for Network Inventory lookup."""

    q = forms.CharField(
        required=False,
        label='Search Query',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': 'Search IP (e.g. 10.238.x.x), Circuit ID, Serial Number, or Location',
                'autocomplete': 'off',
            }
        ),
    )
    search_type = forms.ChoiceField(
        required=False,
        choices=SEARCH_TYPE_CHOICES,
        initial='all',
        widget=forms.HiddenInput(),
    )
    division = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    area_office = forms.ChoiceField(
        required=False,
        label='Area Office',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    district = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    provider = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    connection_type = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    ip_version = forms.ChoiceField(
        required=False,
        choices=(('', 'All IP Versions'), ('4', 'IPv4'), ('6', 'IPv6')),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        inv_qs = get_operational_inventory_queryset()
        site_qs = get_operational_sites_queryset()

        divisions = sorted(
            {
                val
                for val in inv_qs.exclude(division='').values_list('division', flat=True).distinct()
            }
        )
        self.fields['division'].choices = [('', 'All Divisions')] + [(val, val) for val in divisions]

        area_vals = sorted(
            {
                *site_qs.exclude(area_office='').values_list('area_office', flat=True).distinct(),
                *inv_qs.exclude(area_office='').values_list('area_office', flat=True).distinct(),
            }
        )
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(val, val) for val in area_vals]

        selected_area = (self.initial.get('area_office') or '').strip()
        if selected_area and selected_area not in area_vals:
            selected_area = ''
            self.initial['area_office'] = ''

        dist_site_qs = site_qs.filter(area_office=selected_area) if selected_area else site_qs
        dist_inv_qs = inv_qs.filter(area_office=selected_area) if selected_area else inv_qs
        district_vals = sorted(
            {
                *dist_site_qs.exclude(district='').values_list('district', flat=True).distinct(),
                *dist_inv_qs.exclude(district='').values_list('district', flat=True).distinct(),
            }
        )
        self.fields['district'].choices = [('', 'All Districts')] + [(val, val) for val in district_vals]

        selected_district = (self.initial.get('district') or '').strip()
        if selected_district and selected_district not in district_vals:
            self.initial['district'] = ''

        providers = (
            inv_qs.exclude(provider='')
            .values_list('provider', flat=True)
            .distinct()
            .order_by('provider')
        )
        self.fields['provider'].choices = [('', 'All Providers')] + [(val, val) for val in providers]

        type_labels = {
            **NetworkInventory.LEGACY_CONNECTION_TYPE_LABELS,
            **dict(NetworkInventory.ConnectionType.choices),
        }
        used_types = list(
            inv_qs.exclude(connection_type='').values_list('connection_type', flat=True).distinct()
        )
        type_choices = sorted(
            ((code, type_labels.get(code, code)) for code in used_types),
            key=lambda item: (item[1].lower(), item[0]),
        )
        self.fields['connection_type'].choices = [('', 'All Types')] + type_choices


class NetworkInventoryForm(forms.ModelForm):
    """
    Create/Edit form for NetworkInventory records, including structured SiteLocation
    latitude/longitude validation ready for Leaflet maps.
    """

    latitude = forms.DecimalField(
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal('-90'),
        max_value=Decimal('90'),
        label='Latitude',
        help_text='Optional decimal degrees (-90 to 90), e.g. 6.927079',
        widget=forms.NumberInput(
            attrs={
                'class': 'form-control',
                'step': '0.000001',
                'min': '-90',
                'max': '90',
                'placeholder': 'e.g. 6.927079',
            }
        ),
    )
    longitude = forms.DecimalField(
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal('-180'),
        max_value=Decimal('180'),
        label='Longitude',
        help_text='Optional decimal degrees (-180 to 180), e.g. 79.861244',
        widget=forms.NumberInput(
            attrs={
                'class': 'form-control',
                'step': '0.000001',
                'min': '-180',
                'max': '180',
                'placeholder': 'e.g. 79.861244',
            }
        ),
    )

    class Meta:
        model = NetworkInventory
        fields = [
            'division',
            'area_office',
            'district',
            'site_name',
            'address',
            'connection_name',
            'provider',
            'connection_type',
            'ip_range',
            'gateway_ip',
            'provider_sdwan_serial_number',
            'description',
        ]
        labels = {
            'division': 'Division',
            'area_office': 'Area Office',
            'district': 'District',
            'site_name': 'Site Name / Unit',
            'address': 'Full Address / Location',
            'connection_name': 'Circuit ID / Connection Number',
            'provider': 'ISP / Provider',
            'connection_type': 'Connection Type',
            'ip_range': 'IP Range / CIDR',
            'gateway_ip': 'Gateway IP',
            'provider_sdwan_serial_number': 'Provider/SDWAN Serial Number',
            'description': 'Description / Notes',
        }
        error_messages = {
            'gateway_ip': {
                'invalid': 'Enter a valid IPv4 or IPv6 gateway IP address.',
            },
        }
        widgets = {
            'division': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Demo Division'}),
            'area_office': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Demo Area Office'}),
            'district': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Colombo'}),
            'site_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Demo Site 01'}),
            'address': forms.Textarea(
                attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'Full physical street address or site location'}
            ),
            'connection_name': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g. CKT-COL-001 or Connection Number'}
            ),
            'provider': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Demo ISP'}),
            'connection_type': forms.Select(attrs={'class': 'form-select'}),
            'ip_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 10.238.0.0/24'}),
            'gateway_ip': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 10.238.0.1'}),
            'provider_sdwan_serial_number': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g. SDWAN-SN-001234 (optional)'}
            ),
            'description': forms.Textarea(
                attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional circuit notes or operational remarks'}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['provider_sdwan_serial_number'].required = False
        # Guarantee Connection Type dropdown displays ONLY the 6 approved technology choices
        self.fields['connection_type'].choices = list(NetworkInventory.ConnectionType.choices)
        self.legacy_connection_type = None
        if self.instance and self.instance.pk:
            if self.instance.connection_type not in NetworkInventory.ConnectionType.values:
                self.legacy_connection_type = self.instance.connection_type_label
            if self.instance.site_location:
                site = self.instance.site_location
                self.fields['latitude'].initial = site.latitude
                self.fields['longitude'].initial = site.longitude
                if not self.instance.address and site.full_address:
                    self.fields['address'].initial = site.full_address

        if self.is_bound:
            for name, field in self.fields.items():
                if self.errors.get(name):
                    css = field.widget.attrs.get('class', '')
                    if 'is-invalid' not in css:
                        field.widget.attrs['class'] = f'{css} is-invalid'.strip()

    def clean(self):
        cleaned = super().clean()

        for text_field in (
            'division',
            'area_office',
            'district',
            'site_name',
            'connection_name',
            'provider',
            'provider_sdwan_serial_number',
            'address',
        ):
            if text_field in cleaned and isinstance(cleaned[text_field], str):
                cleaned[text_field] = cleaned[text_field].strip()
        if cleaned.get('provider_sdwan_serial_number') is None:
            cleaned['provider_sdwan_serial_number'] = ''

        raw_cidr = (cleaned.get('ip_range') or '').strip()
        parsed_net = None
        if raw_cidr:
            try:
                parsed_net = ipaddress.ip_network(raw_cidr, strict=False)
                cleaned['ip_range'] = str(parsed_net)
            except ValueError:
                self.add_error(
                    'ip_range',
                    'Enter a valid IPv4 or IPv6 CIDR range (for example, 192.168.10.0/24).',
                )

        raw_gw = cleaned.get('gateway_ip')
        if raw_gw:
            try:
                parsed_gw = ipaddress.ip_address(str(raw_gw).strip())
                cleaned['gateway_ip'] = str(parsed_gw)
                if parsed_net is not None and parsed_gw.version != parsed_net.version:
                    self.add_error(
                        'gateway_ip',
                        f'Gateway IP must be IPv{parsed_net.version} to match {cleaned["ip_range"]}.',
                    )
            except ValueError:
                self.add_error('gateway_ip', 'Enter a valid IPv4 or IPv6 gateway IP address.')

        lat = cleaned.get('latitude')
        lon = cleaned.get('longitude')
        if (lat is None) != (lon is None):
            msg = 'Provide both latitude and longitude, or leave both blank when unmapped.'
            self.add_error('latitude', msg)
            self.add_error('longitude', msg)

        # Duplicate record check before database save
        ip_range = cleaned.get('ip_range')
        site_name = cleaned.get('site_name')
        connection_name = cleaned.get('connection_name')
        if ip_range and site_name and connection_name:
            dup_qs = NetworkInventory.objects.filter(
                ip_range=ip_range,
                site_name=site_name,
                connection_name=connection_name,
            )
            if self.instance and self.instance.pk:
                dup_qs = dup_qs.exclude(pk=self.instance.pk)
            if dup_qs.exists():
                raise ValidationError(
                    f'A network record for "{site_name}" — "{connection_name}" ({ip_range}) already exists.'
                )

        return cleaned

    def save_with_site(self, user=None) -> NetworkInventory:
        """
        Save the NetworkInventory record and create/update its shared SiteLocation record.
        """
        instance = super().save(commit=False)
        lat = self.cleaned_data.get('latitude')
        lon = self.cleaned_data.get('longitude')

        site, created = SiteLocation.objects.get_or_create(
            division=instance.division,
            area_office=instance.area_office,
            district=instance.district,
            site_name=instance.site_name,
            defaults={
                'full_address': instance.address,
                'latitude': lat,
                'longitude': lon,
            },
        )
        if not created:
            site_changed = False
            if instance.address and site.full_address != instance.address:
                site.full_address = instance.address
                site_changed = True
            if lat is not None and lon is not None:
                if site.latitude != lat or site.longitude != lon:
                    site.latitude = lat
                    site.longitude = lon
                    site_changed = True
            elif 'latitude' in self.changed_data or 'longitude' in self.changed_data:
                site.latitude = None
                site.longitude = None
                site_changed = True
            if site_changed:
                site.full_clean()
                site.save()
                # Keep denormalized address synced on sibling connections sharing this physical site
                if site.full_address:
                    NetworkInventory.objects.filter(site_location=site).exclude(pk=instance.pk).update(
                        address=site.full_address
                    )

        instance.site_location = site
        if user is not None and getattr(user, 'is_authenticated', False):
            if not instance.pk:
                instance.created_by = user
            instance.updated_by = user
        instance.save()
        return instance


class InventoryCSVUploadForm(forms.Form):
    """Admin-only CSV upload form for bulk inventory import."""

    csv_file = forms.FileField(
        label='Inventory CSV File',
        help_text='Upload a UTF-8 CSV file. All rows are validated before any record is saved.',
        widget=forms.ClearableFileInput(
            attrs={
                'class': 'form-control',
                'accept': '.csv,text/csv',
            }
        ),
    )

    def clean_csv_file(self):
        uploaded = self.cleaned_data['csv_file']
        if uploaded.size > 5 * 1024 * 1024:
            raise ValidationError('CSV file size must not exceed 5 MB.')
        if not uploaded.name.lower().endswith('.csv'):
            raise ValidationError('Please upload a file with a .csv extension.')
        return uploaded


class LocationFilterForm(forms.Form):
    """Filter form for the EDL Division 03 interactive Location Map and Site List."""

    q = forms.CharField(
        required=False,
        label='Search Locations',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Search site name / unit, Area Office, district, or address...',
                'autocomplete': 'off',
                'data-location-filter': 'q',
            }
        ),
    )
    area_office = forms.ChoiceField(
        required=False,
        label='Area Office',
        widget=forms.Select(attrs={'class': 'form-select', 'data-location-filter': 'area_office'}),
    )
    district = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select', 'data-location-filter': 'district'}),
    )
    site = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select', 'data-location-filter': 'site'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base_sites_qs = get_operational_sites_queryset()

        area_vals = list(
            base_sites_qs.exclude(area_office='')
            .values_list('area_office', flat=True)
            .distinct()
            .order_by('area_office')
        )
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(val, val) for val in area_vals]

        selected_area = (self.initial.get('area_office') or '').strip()
        if selected_area and selected_area not in area_vals:
            selected_area = ''
            self.initial['area_office'] = ''

        district_sites_qs = base_sites_qs.filter(area_office=selected_area) if selected_area else base_sites_qs
        district_vals = list(
            district_sites_qs.exclude(district='')
            .values_list('district', flat=True)
            .distinct()
            .order_by('district')
        )
        self.fields['district'].choices = [('', 'All Districts')] + [(val, val) for val in district_vals]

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
