from django import forms

from apps.inventory.models import NetworkInventory

from .services import get_report_connections_queryset, get_report_sites_queryset


class ReportFilterForm(forms.Form):
    """Filter form for the EDL Division 03 Network Reports dashboard and exports."""

    area_office = forms.ChoiceField(
        required=False,
        label='Area Office',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    district = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    site = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    provider = forms.ChoiceField(required=False, widget=forms.Select(attrs={'class': 'form-select'}))
    connection_type = forms.ChoiceField(
        required=False,
        label='Connection Type',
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
        base_sites_qs = get_report_sites_queryset()
        base_connections_qs = get_report_connections_queryset()

        area_vals = list(
            base_sites_qs.exclude(area_office='')
            .values_list('area_office', flat=True)
            .distinct()
            .order_by('area_office')
        )
        self.fields['area_office'].choices = [('', 'All Area Offices')] + [(v, v) for v in area_vals]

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

        providers = (
            base_connections_qs.exclude(provider='')
            .values_list('provider', flat=True)
            .distinct()
            .order_by('provider')
        )
        self.fields['provider'].choices = [('', 'All Providers')] + [(p, p) for p in providers]

        type_labels = {
            **NetworkInventory.LEGACY_CONNECTION_TYPE_LABELS,
            **dict(NetworkInventory.ConnectionType.choices),
        }
        used_types = list(
            base_connections_qs.exclude(connection_type='')
            .values_list('connection_type', flat=True)
            .distinct()
        )
        type_choices = sorted(
            ((code, type_labels.get(code, code)) for code in used_types),
            key=lambda item: (item[1].lower(), item[0]),
        )
        self.fields['connection_type'].choices = [('', 'All Connection Types')] + type_choices
