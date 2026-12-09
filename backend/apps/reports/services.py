from collections import Counter
import csv
import io
from datetime import datetime, time as dt_time

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.core.audit import record_portal_audit
from apps.core.db_utils import parse_pk
from apps.core.models import PortalAuditLog
from apps.inventory.models import NetworkInventory, SiteLocation
from apps.inventory.services import _sanitize_csv_cell
from apps.monitoring.models import ZabbixHost, ZabbixProblem


REPORT_DIVISION_SCOPE = 'Division 03'


def get_report_sites_queryset():
    """Return actual SiteLocation records within EDL Division 03 scope, excluding seeded sample/demo sites."""
    sample_site_ids = set(
        NetworkInventory.objects.filter(is_sample=True, site_location_id__isnull=False)
        .values_list('site_location_id', flat=True)
    )
    real_site_ids = set(
        NetworkInventory.objects.filter(is_sample=False, site_location_id__isnull=False)
        .values_list('site_location_id', flat=True)
    )
    only_sample_site_ids = list(sample_site_ids - real_site_ids)
    queryset = (
        SiteLocation.objects.filter(is_sample=False, division__iexact=REPORT_DIVISION_SCOPE)
        .exclude(division__icontains='(sample)')
        .exclude(district__iendswith=' Demo')
        .exclude(site_name__istartswith='Demo ')
    )
    if only_sample_site_ids:
        queryset = queryset.exclude(pk__in=only_sample_site_ids)
    return queryset


def get_report_connections_queryset():
    """Return actual non-sample NetworkInventory records within EDL Division 03 scope."""
    allowed_site_ids = list(get_report_sites_queryset().values_list('pk', flat=True))
    return (
        NetworkInventory.objects.select_related('site_location')
        .filter(is_sample=False, division__iexact=REPORT_DIVISION_SCOPE)
        .filter(Q(site_location__isnull=True) | Q(site_location_id__in=allowed_site_ids))
    )


def _host_matches_report_scope(
    host_obj: ZabbixHost,
    *,
    allowed_site_id_set: set,
    area_office: str,
    district: str,
    site_pk,
    has_conn_filter: bool,
    matching_inv_id_set: set,
    matching_conn_site_id_set: set,
) -> bool:
    mapping = getattr(host_obj, 'inventory_mapping', None)
    if mapping is None:
        return not any((area_office, district, site_pk, has_conn_filter))
    if mapping.site_location_id is not None and mapping.site_location_id not in allowed_site_id_set:
        return False
    inv_rec = getattr(mapping, 'inventory_record', None)
    if inv_rec is not None and inv_rec.is_sample:
        return False
    site_loc = getattr(mapping, 'site_location', None)
    if area_office and (site_loc is None or site_loc.area_office != area_office):
        return False
    if district and (site_loc is None or site_loc.district != district):
        return False
    if site_pk is not None and mapping.site_location_id != site_pk:
        return False
    if has_conn_filter:
        matches_inv = mapping.inventory_record_id in matching_inv_id_set
        matches_site = mapping.site_location_id in matching_conn_site_id_set
        if not (matches_inv or matches_site):
            return False
    return True


def build_report_context(filters: dict) -> dict:
    """
    Aggregate inventory, site location, and Zabbix monitoring summaries for EDL Division 03,
    excluding sample/demo data and respecting active filters.
    """
    area_office = (filters.get('area_office') or '').strip()
    district = (filters.get('district') or '').strip()
    site_id = (filters.get('site') or '').strip()
    provider = (filters.get('provider') or '').strip()
    connection_type = (filters.get('connection_type') or '').strip()
    date_from = (filters.get('date_from') or '').strip()
    date_to = (filters.get('date_to') or '').strip()

    sites_qs = get_report_sites_queryset()
    allowed_site_ids = list(sites_qs.values_list('pk', flat=True))
    allowed_site_id_set = set(allowed_site_ids)
    connections_qs = get_report_connections_queryset()

    site_pk = parse_pk(site_id) if site_id else None

    if area_office:
        sites_qs = sites_qs.filter(area_office=area_office)
        connections_qs = connections_qs.filter(area_office=area_office)
    if district:
        sites_qs = sites_qs.filter(district=district)
        connections_qs = connections_qs.filter(district=district)
    if site_pk is not None:
        sites_qs = sites_qs.filter(pk=site_pk)
        connections_qs = connections_qs.filter(site_location_id=site_pk)

    has_conn_filter = bool(provider or connection_type)
    matching_inv_id_set: set = set()
    matching_conn_site_id_set: set = set()
    if has_conn_filter:
        conn_match_qs = NetworkInventory.objects.filter(is_sample=False)
        if provider:
            connections_qs = connections_qs.filter(provider=provider)
            conn_match_qs = conn_match_qs.filter(provider=provider)
        if connection_type:
            connections_qs = connections_qs.filter(connection_type=connection_type)
            conn_match_qs = conn_match_qs.filter(connection_type=connection_type)
        for inv_id, inv_site_id in conn_match_qs.values_list('pk', 'site_location_id'):
            matching_inv_id_set.add(inv_id)
            if inv_site_id is not None:
                matching_conn_site_id_set.add(inv_site_id)
        sites_qs = sites_qs.filter(pk__in=list(matching_conn_site_id_set))

    tz = timezone.get_current_timezone()
    start_dt = None
    end_dt = None
    if date_from:
        try:
            start_d = datetime.strptime(date_from, '%Y-%m-%d').date()
            start_dt = timezone.make_aware(datetime.combine(start_d, dt_time.min), tz)
            connections_qs = connections_qs.filter(created_at__gte=start_dt)
        except ValueError:
            start_dt = None
    if date_to:
        try:
            end_d = datetime.strptime(date_to, '%Y-%m-%d').date()
            end_dt = timezone.make_aware(datetime.combine(end_d, dt_time.max), tz)
            connections_qs = connections_qs.filter(created_at__lte=end_dt)
        except ValueError:
            end_dt = None

    sites_list = list(sites_qs)
    connections_list = list(connections_qs)

    all_hosts = list(
        ZabbixHost.objects.select_related(
            'inventory_mapping',
            'inventory_mapping__site_location',
            'inventory_mapping__inventory_record',
        ).all()
    )
    hosts_list = [
        h
        for h in all_hosts
        if _host_matches_report_scope(
            h,
            allowed_site_id_set=allowed_site_id_set,
            area_office=area_office,
            district=district,
            site_pk=site_pk,
            has_conn_filter=has_conn_filter,
            matching_inv_id_set=matching_inv_id_set,
            matching_conn_site_id_set=matching_conn_site_id_set,
        )
    ]
    matching_host_id_set = {h.pk for h in hosts_list}

    problems_qs = ZabbixProblem.objects.select_related(
        'zabbix_host',
        'zabbix_host__inventory_mapping__site_location',
    ).filter(zabbix_host_id__in=list(matching_host_id_set))
    if start_dt is not None:
        problems_qs = problems_qs.filter(occurred_at__gte=start_dt)
    if end_dt is not None:
        problems_qs = problems_qs.filter(occurred_at__lte=end_dt)

    total_sites = len(sites_list)
    total_connections = len(connections_list)
    mapped_devices_count = sum(
        1
        for h in hosts_list
        if getattr(h, 'inventory_mapping', None) is not None and h.inventory_mapping.site_location_id is not None
    )
    total_monitored_hosts = len(hosts_list)
    total_inventory_devices = mapped_devices_count

    filtered_site_ids = [s.pk for s in sites_list]
    conn_count_by_site_id: Counter = Counter()
    if filtered_site_ids:
        for sid in NetworkInventory.objects.filter(
            is_sample=False,
            site_location_id__in=filtered_site_ids,
        ).values_list('site_location_id', flat=True):
            conn_count_by_site_id[sid] += 1

    div_summary: dict[str, dict] = {}
    dist_summary: dict[tuple[str, str], dict] = {}
    for site_obj in sites_list:
        div_entry = div_summary.setdefault(
            site_obj.division,
            {'division': site_obj.division, 'site_count': 0, 'connection_count': 0},
        )
        div_entry['site_count'] += 1
        div_entry['connection_count'] += conn_count_by_site_id.get(site_obj.pk, 0)

        dist_key = (site_obj.district, site_obj.division)
        dist_entry = dist_summary.setdefault(
            dist_key,
            {'district': site_obj.district, 'division': site_obj.division, 'site_count': 0},
        )
        dist_entry['site_count'] += 1

    sites_by_division = sorted(
        div_summary.values(),
        key=lambda row: (-row['site_count'], row['division']),
    )
    sites_by_district = sorted(
        dist_summary.values(),
        key=lambda row: (-row['site_count'], row['district']),
    )

    provider_counts = Counter(conn.provider for conn in connections_list)
    connections_by_provider = [
        {'provider': prov, 'connection_count': count}
        for prov, count in sorted(provider_counts.items(), key=lambda item: (-item[1], item[0]))
    ]

    type_labels = {
        **NetworkInventory.LEGACY_CONNECTION_TYPE_LABELS,
        **dict(NetworkInventory.ConnectionType.choices),
    }
    type_counts = Counter(conn.connection_type for conn in connections_list)
    connection_types_summary = [
        {
            'code': code,
            'label': type_labels.get(code, code),
            'connection_count': count,
        }
        for code, count in sorted(type_counts.items(), key=lambda item: (-item[1], item[0]))
    ]

    available_hosts = sum(
        1
        for h in hosts_list
        if h.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED
        and h.availability == ZabbixHost.AvailabilityStatus.AVAILABLE
    )
    unavailable_hosts = sum(
        1
        for h in hosts_list
        if h.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED
        and h.availability == ZabbixHost.AvailabilityStatus.UNAVAILABLE
    )
    unknown_hosts = sum(
        1
        for h in hosts_list
        if h.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED
        and h.availability == ZabbixHost.AvailabilityStatus.UNKNOWN
    )
    disabled_hosts = sum(
        1
        for h in hosts_list
        if h.monitoring_status == ZabbixHost.MonitoringStatus.DISABLED
    )

    active_problems = list(problems_qs[:50])
    active_problems_count = problems_qs.count()

    chart_data = {
        'divisions': {
            'labels': [r['division'] for r in sites_by_division],
            'values': [r['site_count'] for r in sites_by_division],
        },
        'districts': {
            'labels': [r['district'] for r in sites_by_district[:10]],
            'values': [r['site_count'] for r in sites_by_district[:10]],
        },
        'providers': {
            'labels': [r['provider'] for r in connections_by_provider],
            'values': [r['connection_count'] for r in connections_by_provider],
        },
        'connection_types': {
            'labels': [r['label'] for r in connection_types_summary],
            'values': [r['connection_count'] for r in connection_types_summary],
        },
        'availability': {
            'labels': ['Available', 'Unavailable', 'Unknown', 'Disabled'],
            'values': [available_hosts, unavailable_hosts, unknown_hosts, disabled_hosts],
        },
    }

    active_filter_labels = []
    if area_office:
        active_filter_labels.append(f'Area Office: {area_office}')
    if district:
        active_filter_labels.append(f'District: {district}')
    if site_pk is not None:
        site_obj = get_report_sites_queryset().filter(pk=site_pk).first()
        if site_obj:
            active_filter_labels.append(f'Site: {site_obj.site_name}')
    if provider:
        active_filter_labels.append(f'Provider: {provider}')
    if connection_type:
        active_filter_labels.append(f'Type: {type_labels.get(connection_type, connection_type)}')
    if date_from:
        active_filter_labels.append(f'From: {date_from}')
    if date_to:
        active_filter_labels.append(f'To: {date_to}')

    return {
        'total_sites': total_sites,
        'total_connections': total_connections,
        'total_inventory_devices': total_inventory_devices,
        'mapped_devices_count': mapped_devices_count,
        'total_monitored_hosts': total_monitored_hosts,
        'available_hosts': available_hosts,
        'unavailable_hosts': unavailable_hosts,
        'unknown_hosts': unknown_hosts,
        'disabled_hosts': disabled_hosts,
        'active_problems_count': active_problems_count,
        'sites_by_division': sites_by_division,
        'sites_by_district': sites_by_district,
        'connections_by_provider': connections_by_provider,
        'connection_types_summary': connection_types_summary,
        'active_problems': active_problems,
        'connections_qs': connections_qs,
        'connections_detail': connections_list[:200],
        'chart_data': chart_data,
        'active_filter_labels': active_filter_labels,
        'generated_at': timezone.now(),
    }


def build_report_csv_response(report_data: dict, user, request=None) -> HttpResponse:
    """Export filtered network report summaries and connections to CSV and record audit log."""
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'edl_network_report_{timestamp}.csv'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow(['EDL Network Management Portal - Summary Report'])
    writer.writerow(['Generated At', timezone.localtime(report_data['generated_at']).strftime('%Y-%m-%d %H:%M:%S')])
    writer.writerow(['Active Filters', '; '.join(report_data['active_filter_labels']) or 'None'])
    writer.writerow([])

    writer.writerow(['Summary Metric', 'Count'])
    writer.writerow(['Total Network Sites', report_data['total_sites']])
    writer.writerow(['Total Network Connections', report_data['total_connections']])
    writer.writerow(['Total Inventory Devices (Mapped)', report_data['total_inventory_devices']])
    writer.writerow(['Total Monitored Hosts', report_data['total_monitored_hosts']])
    writer.writerow(['Available Hosts', report_data['available_hosts']])
    writer.writerow(['Unavailable Hosts', report_data['unavailable_hosts']])
    writer.writerow(['Unknown Availability Hosts', report_data['unknown_hosts']])
    writer.writerow(['Disabled Hosts', report_data['disabled_hosts']])
    writer.writerow(['Active Monitoring Problems', report_data['active_problems_count']])
    writer.writerow([])

    writer.writerow(['Sites by Division', 'Sites', 'Connections'])
    for row in report_data['sites_by_division']:
        writer.writerow([_sanitize_csv_cell(row['division']), row['site_count'], row['connection_count']])
    writer.writerow([])

    writer.writerow(['Sites by District', 'Division', 'Sites'])
    for row in report_data['sites_by_district']:
        writer.writerow([_sanitize_csv_cell(row['district']), _sanitize_csv_cell(row['division']), row['site_count']])
    writer.writerow([])

    writer.writerow(['Connections by Provider', 'Connections'])
    for row in report_data['connections_by_provider']:
        writer.writerow([_sanitize_csv_cell(row['provider']), row['connection_count']])
    writer.writerow([])

    writer.writerow(['Connection Types Summary', 'Connections'])
    for row in report_data['connection_types_summary']:
        writer.writerow([_sanitize_csv_cell(row['label']), row['connection_count']])
    writer.writerow([])

    writer.writerow(['Active Monitoring Problems', 'Severity', 'Host', 'Site', 'Occurred At'])
    for prob in report_data['active_problems']:
        site_name = prob.zabbix_host.mapped_site.site_name if prob.zabbix_host.mapped_site else 'Unmapped'
        writer.writerow(
            [
                _sanitize_csv_cell(prob.name),
                _sanitize_csv_cell(prob.get_severity_display()),
                _sanitize_csv_cell(prob.zabbix_host.display_name),
                _sanitize_csv_cell(site_name),
                timezone.localtime(prob.occurred_at).strftime('%Y-%m-%d %H:%M:%S'),
            ]
        )
    writer.writerow([])

    writer.writerow(['Division', 'Area Office', 'District', 'Site', 'Circuit ID / Connection Number', 'Provider', 'Type', 'IP Range / CIDR', 'Gateway'])
    for conn in report_data['connections_detail']:
        writer.writerow(
            [
                _sanitize_csv_cell(conn.division),
                _sanitize_csv_cell(conn.area_office),
                _sanitize_csv_cell(conn.district),
                _sanitize_csv_cell(conn.site_name),
                _sanitize_csv_cell(conn.connection_name),
                _sanitize_csv_cell(conn.provider),
                _sanitize_csv_cell(conn.connection_type_label),
                _sanitize_csv_cell(conn.ip_range),
                _sanitize_csv_cell(conn.gateway_ip or ''),
            ]
        )

    record_portal_audit(
        action=PortalAuditLog.Action.REPORT_EXPORTED,
        user=user,
        target=f'CSV Report ({filename})',
        details=f'Filters: {"; ".join(report_data["active_filter_labels"]) or "None"}',
        request=request,
    )
    return response


def build_report_pdf_response(report_data: dict, user, request=None) -> HttpResponse:
    """Generate an enterprise PDF report using ReportLab respecting active filters."""
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'edl_network_report_{timestamp}.pdf'

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title='EDL Network Management Portal Report',
    )

    styles = getSampleStyleSheet()
    navy = colors.HexColor('#0b1f3a')
    light_bg = colors.HexColor('#f1f5f9')
    border_col = colors.HexColor('#cbd5e1')

    def styled_table(rows, col_widths=None):
        tbl = Table(rows, colWidths=col_widths, repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ('BACKGROUND', (0, 0), (-1, 0), navy),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 8.5),
                    ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
                    ('GRID', (0, 0), (-1, -1), 0.4, border_col),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 5),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
                ]
            )
        )
        return tbl

    elements = [
        Paragraph('EDL Network Management Portal — Operational Report', styles['Title']),
        Paragraph(
            f'Generated: {timezone.localtime(report_data["generated_at"]):%Y-%m-%d %H:%M:%S} | '
            f'Filters: {", ".join(report_data["active_filter_labels"]) or "None"}',
            styles['Normal'],
        ),
        Spacer(1, 10),
        Paragraph('Executive Summary', styles['Heading2']),
        styled_table(
            [
                ['Metric', 'Value', 'Metric', 'Value'],
                [
                    'Total Network Sites',
                    str(report_data['total_sites']),
                    'Total Monitored Hosts',
                    str(report_data['total_monitored_hosts']),
                ],
                [
                    'Total Network Connections',
                    str(report_data['total_connections']),
                    'Available / Unavailable Hosts',
                    f"{report_data['available_hosts']} / {report_data['unavailable_hosts']}",
                ],
                [
                    'Mapped Inventory Devices',
                    str(report_data['total_inventory_devices']),
                    'Active Monitoring Problems',
                    str(report_data['active_problems_count']),
                ],
            ],
            col_widths=[65 * mm, 45 * mm, 65 * mm, 45 * mm],
        ),
        Spacer(1, 10),
        Paragraph('Sites by Division', styles['Heading2']),
    ]

    div_rows = [['Division', 'Sites', 'Connections']] + [
        [r['division'], str(r['site_count']), str(r['connection_count'])]
        for r in report_data['sites_by_division']
    ]
    if len(div_rows) == 1:
        div_rows.append(['No matching divisions', '0', '0'])
    elements.append(styled_table(div_rows, col_widths=[120 * mm, 50 * mm, 50 * mm]))
    elements.append(Spacer(1, 10))

    elements.append(Paragraph('Connections by Provider & Type', styles['Heading2']))
    prov_rows = [['ISP / Provider', 'Connections']] + [
        [r['provider'], str(r['connection_count'])] for r in report_data['connections_by_provider']
    ]
    if len(prov_rows) == 1:
        prov_rows.append(['No matching providers', '0'])
    elements.append(styled_table(prov_rows, col_widths=[140 * mm, 80 * mm]))
    elements.append(Spacer(1, 10))

    type_rows = [['Connection Type', 'Connections']] + [
        [r['label'], str(r['connection_count'])] for r in report_data['connection_types_summary']
    ]
    if len(type_rows) == 1:
        type_rows.append(['No matching connection types', '0'])
    elements.append(styled_table(type_rows, col_widths=[140 * mm, 80 * mm]))
    elements.append(Spacer(1, 10))

    elements.append(Paragraph('Active Monitoring Problems', styles['Heading2']))
    prob_rows = [['Severity', 'Host', 'Site', 'Problem Description', 'Occurred At']]
    for prob in report_data['active_problems'][:25]:
        site_name = prob.zabbix_host.mapped_site.site_name if prob.zabbix_host.mapped_site else 'Unmapped'
        prob_rows.append(
            [
                prob.get_severity_display(),
                prob.zabbix_host.display_name,
                site_name,
                prob.name[:90],
                timezone.localtime(prob.occurred_at).strftime('%Y-%m-%d %H:%M'),
            ]
        )
    if len(prob_rows) == 1:
        prob_rows.append(['—', '—', '—', 'No active monitoring problems matching filters', '—'])
    elements.append(styled_table(prob_rows, col_widths=[28 * mm, 45 * mm, 45 * mm, 105 * mm, 38 * mm]))

    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()

    record_portal_audit(
        action=PortalAuditLog.Action.REPORT_EXPORTED,
        user=user,
        target=f'PDF Report ({filename})',
        details=f'Filters: {"; ".join(report_data["active_filter_labels"]) or "None"}',
        request=request,
    )

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
