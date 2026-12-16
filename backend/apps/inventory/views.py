import csv
import ipaddress
import uuid

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, TemplateView, UpdateView

from apps.accounts.permissions import RoleRequiredMixin

from .forms import (
    InventoryCSVUploadForm,
    LocationFilterForm,
    NetworkInventoryForm,
    NetworkSearchForm,
)
from .models import InventoryAuditLog, NetworkInventory, SiteLocation
from .services import (
    CSV_EXPORT_HEADERS,
    SEARCH_TYPE_CHOICES,
    SORT_FIELD_MAP,
    build_inventory_csv_response,
    build_site_hierarchy_payload,
    commit_inventory_csv_rows,
    filter_site_locations,
    get_operational_sites_queryset,
    is_valid_coordinate_pair,
    log_inventory_action,
    search_network_inventory,
    serialize_site_locations,
    validate_and_parse_inventory_csv,
)

User = get_user_model()

TABLE_COLUMNS = (
    ('division', 'Division'),
    ('area_office', 'Area Office'),
    ('district', 'District'),
    ('site_name', 'Site Name / Unit'),
    ('connection_name', 'Circuit ID / Connection Number'),
    ('provider', 'Provider'),
    ('connection_type', 'Connection Type'),
    ('ip_range', 'IP Range / CIDR'),
    ('gateway_ip', 'Gateway IP'),
    ('provider_sdwan_serial_number', 'Provider/SDWAN Serial Number'),
    ('address', 'Address / Location'),
)


def _build_search_context(request, *, default_paginate_by: int = 15) -> dict:
    """Shared helper for filtering, sorting, and paginating NetworkInventory records."""
    params = request.GET
    query = params.get('q', '').strip()
    search_type = params.get('search_type', 'all').strip().lower()
    if search_type not in dict(SEARCH_TYPE_CHOICES):
        search_type = 'all'

    sort = params.get('sort', '').strip()
    form = NetworkSearchForm(
        initial={
            'q': query,
            'search_type': search_type,
            'division': params.get('division', ''),
            'area_office': params.get('area_office', ''),
            'district': params.get('district', ''),
            'provider': params.get('provider', ''),
            'connection_type': params.get('connection_type', ''),
            'ip_version': params.get('ip_version', ''),
        }
    )

    filters = {
        'division': params.get('division', ''),
        'area_office': params.get('area_office', ''),
        'district': params.get('district', ''),
        'provider': params.get('provider', ''),
        'connection_type': params.get('connection_type', ''),
        'ip_version': params.get('ip_version', ''),
    }
    has_advanced_filters = any((val or '').strip() for val in filters.values())

    result = search_network_inventory(
        query=query,
        search_type=search_type,
        filters=filters,
        sort=sort,
    )

    paginator = Paginator(result.records, default_paginate_by)
    page_obj = paginator.get_page(params.get('page'))

    query_no_page = params.copy()
    query_no_page.pop('page', None)

    query_no_sort = params.copy()
    query_no_sort.pop('page', None)
    query_no_sort.pop('sort', None)
    base_sort_qs = query_no_sort.urlencode()

    current_sort_field = sort.lstrip('-')
    current_sort_desc = sort.startswith('-')

    sortable_columns = []
    for field_key, label in TABLE_COLUMNS:
        is_active = current_sort_field == field_key and field_key in SORT_FIELD_MAP
        next_sort = f'-{field_key}' if (is_active and not current_sort_desc) else field_key
        qs_prefix = f'{base_sort_qs}&' if base_sort_qs else ''
        sortable_columns.append(
            {
                'key': field_key,
                'label': label,
                'is_active': is_active,
                'is_desc': is_active and current_sort_desc,
                'url_query': f'?{qs_prefix}sort={next_sort}',
            }
        )

    return {
        'form': form,
        'site_hierarchy_data': build_site_hierarchy_payload(include_inventory_fallback=True),
        'query': query,
        'search_type': search_type,
        'search_type_choices': SEARCH_TYPE_CHOICES,
        'has_advanced_filters': has_advanced_filters,
        'search_result': result,
        'page_obj': page_obj,
        'is_paginated': page_obj.has_other_pages(),
        'querystring_no_page': query_no_page.urlencode(),
        'sortable_columns': sortable_columns,
        'current_sort': sort,
    }


class NetworkSearchView(LoginRequiredMixin, TemplateView):
    """
    Centralized Network IP and Location Search view for authorized EDL staff.
    """

    template_name = 'inventory/search.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(_build_search_context(self.request, default_paginate_by=15))
        return context


class NetworkDetailView(LoginRequiredMixin, DetailView):
    """
    Detailed view of a single NetworkInventory record with computed ipaddress subnet diagnostics.
    """

    model = NetworkInventory
    template_name = 'inventory/detail.html'
    context_object_name = 'record'

    def get_queryset(self):
        return NetworkInventory.objects.select_related('site_location', 'created_by', 'updated_by')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['subnet_summary'] = self.object.get_subnet_summary()
        raw_matched_ip = self.request.GET.get('matched_ip', '').strip()
        validated_ip = ''
        ip_match_state = ''
        if raw_matched_ip:
            try:
                parsed_ip = ipaddress.ip_address(raw_matched_ip)
                validated_ip = str(parsed_ip)
                record_net = self.object.network_object
                gw_match = bool(
                    self.object.gateway_ip
                    and ipaddress.ip_address(self.object.gateway_ip) == parsed_ip
                )
                host_match = bool(
                    record_net.prefixlen == record_net.max_prefixlen
                    and record_net.network_address == parsed_ip
                )
                from apps.monitoring.models import DeviceInventory

                dev_match = DeviceInventory.objects.filter(
                    inventory_record=self.object,
                    is_unmanaged=False,
                    ip_address=validated_ip,
                ).exists()
                if gw_match or host_match or dev_match:
                    ip_match_state = 'exact'
                elif parsed_ip in record_net:
                    ip_match_state = 'subnet'
                else:
                    ip_match_state = 'unmatched'
            except ValueError:
                validated_ip = ''
                ip_match_state = ''
        context['searched_ip'] = validated_ip
        context['ip_match_state'] = ip_match_state
        context['return_query'] = self.request.GET.get('back', '').strip()
        context['audit_logs'] = self.object.audit_logs.all()[:10]
        context['can_edit'] = self.request.user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        context['can_delete'] = self.request.user.is_portal_admin
        return context


class InventoryListView(RoleRequiredMixin, TemplateView):
    """
    Network Inventory Management console (/inventory/) for Admin and Network Engineer users.
    Viewers are restricted from inventory management views and receive 403 Forbidden.
    """

    template_name = 'inventory/manage_list.html'
    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(_build_search_context(self.request, default_paginate_by=15))
        user = self.request.user
        context['can_manage'] = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        context['can_delete'] = user.is_portal_admin
        context['can_import'] = user.is_portal_admin
        context['can_export'] = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        if user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER):
            context['recent_audit_logs'] = InventoryAuditLog.objects.all()[:6]
        return context


class InventoryDetailView(RoleRequiredMixin, NetworkDetailView):
    """Inventory Management detail route (/inventory/<pk>/) for Admin and Network Engineer users."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['from_inventory_console'] = True
        return context


class InventoryCreateView(RoleRequiredMixin, CreateView):
    """Allow Admin and Network Engineer users to add a new NetworkInventory record."""

    model = NetworkInventory
    form_class = NetworkInventoryForm
    template_name = 'inventory/manage_form.html'
    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def form_valid(self, form):
        self.object = form.save_with_site(user=self.request.user)
        log_inventory_action(
            action=InventoryAuditLog.Action.CREATED,
            user=self.request.user,
            record=self.object,
            details=f'Added CIDR {self.object.ip_range} at {self.object.site_name}',
        )
        messages.success(
            self.request,
            f'Network inventory record "{self.object.site_name} — {self.object.connection_name}" was added successfully.',
        )
        return redirect('inventory_manage:detail', pk=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_edit'] = False
        context['page_title'] = 'Add Network Record'
        return context


class InventoryUpdateView(RoleRequiredMixin, UpdateView):
    """Allow Admin and Network Engineer users to edit an existing NetworkInventory record."""

    model = NetworkInventory
    form_class = NetworkInventoryForm
    template_name = 'inventory/manage_form.html'
    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get_queryset(self):
        return NetworkInventory.objects.select_related('site_location')

    def form_valid(self, form):
        changed_fields = ', '.join(form.changed_data) if form.changed_data else 'no field changes'
        self.object = form.save_with_site(user=self.request.user)
        log_inventory_action(
            action=InventoryAuditLog.Action.UPDATED,
            user=self.request.user,
            record=self.object,
            details=f'Updated fields: {changed_fields}',
        )
        messages.success(
            self.request,
            f'Network inventory record "{self.object.site_name} — {self.object.connection_name}" was updated.',
        )
        return redirect('inventory_manage:detail', pk=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_edit'] = True
        context['page_title'] = f'Edit Record: {self.object.site_name}'
        return context


class InventoryDeleteView(RoleRequiredMixin, DeleteView):
    """Allow Admin users only to permanently delete a NetworkInventory record after confirmation."""

    model = NetworkInventory
    template_name = 'inventory/manage_confirm_delete.html'
    context_object_name = 'record'
    success_url = reverse_lazy('inventory_manage:list')
    allowed_roles = (User.Role.ADMIN,)

    def get_queryset(self):
        return NetworkInventory.objects.select_related('site_location')

    def form_valid(self, form):
        record = self.get_object()
        summary = str(record)
        log_inventory_action(
            action=InventoryAuditLog.Action.DELETED,
            user=self.request.user,
            record=record,
            summary=summary,
            details=f'Deleted record ID {record.pk} ({record.division} / {record.site_name})',
        )
        response = super().form_valid(form)
        messages.success(self.request, f'Network inventory record "{summary}" was permanently deleted.')
        return response


class InventoryCSVExportView(RoleRequiredMixin, View):
    """Allow Admin and Network Engineer users to export filtered or full inventory records as CSV."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, *args, **kwargs):
        params = request.GET
        filters = {
            'division': params.get('division', ''),
            'area_office': params.get('area_office', ''),
            'district': params.get('district', ''),
            'provider': params.get('provider', ''),
            'connection_type': params.get('connection_type', ''),
            'ip_version': params.get('ip_version', ''),
        }
        result = search_network_inventory(
            query=params.get('q', ''),
            search_type=params.get('search_type', 'all'),
            filters=filters,
            sort=params.get('sort', ''),
        )
        return build_inventory_csv_response(result.records, request.user)


class InventoryCSVTemplateView(RoleRequiredMixin, View):
    """Provide a downloadable CSV template with fictional sample row for Admin bulk imports."""

    allowed_roles = (User.Role.ADMIN,)

    def get(self, request, *args, **kwargs):
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="edl_inventory_import_template.csv"'
        response.write('\ufeff')
        writer = csv.writer(response)
        writer.writerow(CSV_EXPORT_HEADERS)
        writer.writerow(
            [
                'Demo Division',
                'Demo Area Office',
                'Colombo',
                'Demo Site 01',
                'CKT-DEMO-001',
                'Demo ISP',
                'Fiber Optic',
                '192.168.10.0/24',
                '192.168.10.1',
                'Demo Location',
                '6.927079',
                '79.861244',
                'Sample CSV row - replace with authorized data',
            ]
        )
        return response


class InventoryCSVImportView(RoleRequiredMixin, View):
    """
    Admin-only two-step CSV import: validates all rows and shows a preview before atomic commit.
    """

    template_name = 'inventory/import_csv.html'
    allowed_roles = (User.Role.ADMIN,)
    SESSION_PREFIX = 'edl_csv_import_preview_'

    def get(self, request, *args, **kwargs):
        return render(
            request,
            self.template_name,
            {
                'form': InventoryCSVUploadForm(),
                'required_headers': CSV_EXPORT_HEADERS,
            },
        )

    def post(self, request, *args, **kwargs):
        preview_token = request.POST.get('confirm_token', '').strip()
        if preview_token:
            session_key = f'{self.SESSION_PREFIX}{preview_token}'
            rows = request.session.pop(session_key, None)
            if not rows:
                messages.error(request, 'Import preview session expired. Please upload and validate the CSV file again.')
                return redirect('inventory_manage:import_csv')

            # Re-check uniqueness right before commit in case DB changed between preview and confirm
            dup_errors = []
            for idx, item in enumerate(rows, start=1):
                if NetworkInventory.objects.filter(
                    ip_range=item['ip_range'],
                    site_name=item['site_name'],
                    connection_name=item['connection_name'],
                ).exists():
                    dup_errors.append(
                        f'Preview row {idx} now conflicts with an existing record '
                        f'({item["ip_range"]} / {item["site_name"]} / {item["connection_name"]}).'
                    )
            if dup_errors:
                return render(
                    request,
                    self.template_name,
                    {
                        'form': InventoryCSVUploadForm(),
                        'required_headers': CSV_EXPORT_HEADERS,
                        'validation_errors': dup_errors,
                    },
                )

            created_records = commit_inventory_csv_rows(rows, request.user)
            messages.success(
                request,
                f'Successfully imported {len(created_records)} network inventory record(s).',
            )
            return redirect('inventory_manage:list')

        form = InventoryCSVUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    'form': form,
                    'required_headers': CSV_EXPORT_HEADERS,
                },
            )

        uploaded_file = form.cleaned_data['csv_file']
        validated_rows, validation_errors = validate_and_parse_inventory_csv(uploaded_file.read())

        if validation_errors:
            return render(
                request,
                self.template_name,
                {
                    'form': InventoryCSVUploadForm(),
                    'required_headers': CSV_EXPORT_HEADERS,
                    'validation_errors': validation_errors,
                    'uploaded_filename': uploaded_file.name,
                },
            )

        token = uuid.uuid4().hex
        request.session[f'{self.SESSION_PREFIX}{token}'] = validated_rows
        return render(
            request,
            self.template_name,
            {
                'form': InventoryCSVUploadForm(),
                'required_headers': CSV_EXPORT_HEADERS,
                'preview_rows': validated_rows,
                'confirm_token': token,
                'uploaded_filename': uploaded_file.name,
            },
        )


class InventoryAuditLogListView(RoleRequiredMixin, TemplateView):
    """Paginated audit log view for Admin and Network Engineer users."""

    template_name = 'inventory/audit_log.html'
    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        logs = InventoryAuditLog.objects.select_related('performed_by', 'inventory_record').all()
        paginator = Paginator(logs, 25)
        context['page_obj'] = paginator.get_page(self.request.GET.get('page'))
        return context


def _extract_location_filters(params) -> dict[str, str]:
    filters = {
        'q': params.get('q', '').strip(),
        'area_office': params.get('area_office', '').strip(),
        'district': params.get('district', '').strip(),
        'site': params.get('site', '').strip(),
        'site_name': params.get('site_name', '').strip(),
        'address': params.get('address', '').strip(),
    }
    base_sites = get_operational_sites_queryset()
    if filters['area_office']:
        scoped_sites = base_sites.filter(area_office=filters['area_office'])
        if filters['district'] and not scoped_sites.filter(district=filters['district']).exists():
            filters['district'] = ''
        if filters['site']:
            from apps.core.db_utils import parse_pk

            valid_qs = scoped_sites.filter(district=filters['district']) if filters['district'] else scoped_sites
            site_pk = parse_pk(filters['site'])
            if not (site_pk is not None and valid_qs.filter(pk=site_pk).exists()):
                filters['site'] = ''
    elif filters['district'] and filters['site']:
        from apps.core.db_utils import parse_pk

        site_pk = parse_pk(filters['site'])
        if not (
            site_pk is not None
            and base_sites.filter(district=filters['district'], pk=site_pk).exists()
        ):
            filters['site'] = ''
    return filters


class LocationMapView(LoginRequiredMixin, TemplateView):
    """
    Interactive Leaflet map and role-gated location directory for physical EDL sites (/locations/map/).
    """

    template_name = 'locations/map.html'
    paginate_by = 15

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = _extract_location_filters(self.request.GET)
        form = LocationFilterForm(initial=filters)

        sites_qs = filter_site_locations(**filters)
        user = self.request.user
        can_edit = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        show_site_directory = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        map_payload = serialize_site_locations(sites_qs, can_edit=can_edit)

        if show_site_directory:
            paginator = Paginator(map_payload['sites'], self.paginate_by)
            page_obj = paginator.get_page(self.request.GET.get('page'))
            query_no_page = self.request.GET.copy()
            query_no_page.pop('page', None)
            is_paginated = page_obj.has_other_pages()
            querystring_no_page = query_no_page.urlencode()
        else:
            page_obj = None
            is_paginated = False
            querystring_no_page = ''

        context.update(
            {
                'filter_form': form,
                'map_payload': map_payload,
                'page_obj': page_obj,
                'is_paginated': is_paginated,
                'querystring_no_page': querystring_no_page,
                'can_edit': can_edit,
                'show_site_directory': show_site_directory,
                'has_active_filters': any(filters.values()),
            }
        )
        return context


class LocationMapDataView(LoginRequiredMixin, View):
    """
    Authenticated JSON endpoint returning filtered, validated site markers and list data
    so map filters update markers dynamically without full page reloads.
    """

    def get(self, request, *args, **kwargs):
        filters = _extract_location_filters(request.GET)
        sites_qs = filter_site_locations(**filters)
        can_edit = request.user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        payload = serialize_site_locations(sites_qs, can_edit=can_edit)

        # Provide cascaded area office / district / site options from non-sample SiteLocation records
        base_sites_qs = get_operational_sites_queryset()
        area_offices = list(
            base_sites_qs.exclude(area_office='')
            .values_list('area_office', flat=True)
            .distinct()
            .order_by('area_office')
        )

        dist_qs = base_sites_qs.filter(area_office=filters['area_office']) if filters['area_office'] else base_sites_qs
        districts = list(
            dist_qs.exclude(district='')
            .values_list('district', flat=True)
            .distinct()
            .order_by('district')
        )

        site_options_qs = dist_qs.filter(district=filters['district']) if filters['district'] else dist_qs
        available_sites = [
            {'id': str(site.pk), 'label': f'{site.site_name} ({site.district})'}
            for site in site_options_qs.order_by('site_name')
        ]

        payload['available_area_offices'] = area_offices
        payload['available_districts'] = districts
        payload['available_sites'] = available_sites
        return JsonResponse(payload)


class SiteLocationDetailView(LoginRequiredMixin, DetailView):
    """
    Site location detail page displaying site metadata, coordinates, and all
    associated NetworkInventory connections grouped under the site.
    """

    model = SiteLocation
    template_name = 'locations/detail.html'
    context_object_name = 'site'

    def get_queryset(self):
        return SiteLocation.objects.all()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        connections = list(
            self.object.connections.filter(is_sample=False).order_by('-prefix_length', 'connection_name')
        )
        can_edit = self.request.user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)
        has_valid_coords = is_valid_coordinate_pair(self.object.latitude, self.object.longitude)

        context.update(
            {
                'connections': connections,
                'connection_count': len(connections),
                'can_edit': can_edit,
                'has_valid_coords': has_valid_coords,
                'first_connection': connections[0] if connections else None,
            }
        )
        return context
