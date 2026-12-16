from django import forms

from .services import (
    CONNECTIVITY_FILTER_CHOICES,
    DEVICE_TYPE_FILTER_CHOICES,
    LOCATION_SCOPE_CHOICES,
    get_operational_report_sites_queryset,
)


class DeviceConnectivityReportFilterForm(forms.Form):
    """Filter form for the unified All Registered Devices Connectivity Report."""

    location_scope = forms.ChoiceField(
        required=False,
        label='Location Scope',
        choices=list(LOCATION_SCOPE_CHOICES),
        initial='ALL',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    area_office = forms.ChoiceField(
        required=False,
        label='Area Office',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    district = forms.ChoiceField(
        required=False,
        label='District',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    site = forms.ChoiceField(
        required=False,
        label='Site Name / Unit',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    device_type = forms.ChoiceField(
        required=False,
        label='Device Type',
        choices=list(DEVICE_TYPE_FILTER_CHOICES),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    connectivity = forms.ChoiceField(
        required=False,
        label='Connectivity Status',
        choices=list(CONNECTIVITY_FILTER_CHOICES),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sites_qs = get_operational_report_sites_queryset()

        area_vals = sorted(
            set(sites_qs.exclude(area_office='').values_list('area_office', flat=True).distinct())
        )
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(v, v) for v in area_vals]

        district_vals = sorted(
            set(sites_qs.exclude(district='').values_list('district', flat=True).distinct())
        )
        self.fields['district'].choices = [('', 'All Districts')] + [(v, v) for v in district_vals]

        sites = list(sites_qs)
        valid_site_ids = {str(s.pk) for s in sites}
        self.fields['site'].choices = [('', 'All Sites / Units')] + [
            (str(s.pk), f'{s.site_name} ({s.district})' if s.district else s.site_name) for s in sites
        ]

        selected_area = (self.initial.get('area_office') or '').strip()
        if selected_area and selected_area not in area_vals:
            self.initial['area_office'] = ''

        selected_district = (self.initial.get('district') or '').strip()
        if selected_district and selected_district not in district_vals:
            self.initial['district'] = ''

        selected_site = (self.initial.get('site') or '').strip()
        if selected_site and selected_site not in valid_site_ids:
            self.initial['site'] = ''
