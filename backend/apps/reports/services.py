import csv
import io
from xml.sax.saxutils import escape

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
from apps.inventory.models import SiteLocation
from apps.inventory.services import _sanitize_csv_cell
from apps.monitoring.models import DeviceInventory, ZabbixHost
from apps.monitoring.services import _extract_host_ip_candidates, _normalize_ip

LOCATION_SCOPE_CHOICES = (
    ('ALL', 'All Locations'),
    ('AREA_OFFICE', 'Area Office'),
    ('DISTRICT', 'District'),
    ('SITE', 'Site / Unit'),
)

LOCATION_SCOPE_LABELS = dict(LOCATION_SCOPE_CHOICES)

DEVICE_TYPE_FILTER_CHOICES = (
    ('', 'All Devices'),
    (DeviceInventory.DeviceType.ROUTER, 'Routers Only'),
    (DeviceInventory.DeviceType.SWITCH, 'Switches Only'),
    (DeviceInventory.DeviceType.PC, 'PCs / Computers Only'),
    (DeviceInventory.DeviceType.OTHER, 'Other Devices Only'),
)

DEVICE_TYPE_FILTER_LABELS = dict(DEVICE_TYPE_FILTER_CHOICES)

CONNECTIVITY_FILTER_CHOICES = (
    ('', 'All Statuses'),
    ('CONNECTED', 'Connected'),
    ('DISCONNECTED', 'Disconnected'),
    ('NOT_MONITORED', 'Not Monitored'),
)

CONNECTIVITY_STATUS_LABELS = {
    'CONNECTED': 'Connected',
    'DISCONNECTED': 'Disconnected',
    'NOT_MONITORED': 'Not Monitored',
}


def _format_report_timestamp(dt_val) -> str:
    if not dt_val:
        return '—'
    return timezone.localtime(dt_val).strftime('%Y-%m-%d %H:%M:%S')


def get_operational_report_sites_queryset():
    """Return non-sample SiteLocation records available for location-based device reporting."""
    return SiteLocation.objects.filter(is_sample=False).order_by('area_office', 'district', 'site_name')


def build_device_connectivity_report(filters: dict | None = None) -> dict:
    """
    Build the unified All Registered Devices Connectivity Report across Routers,
    Switches (managed & unmanaged), PCs / Computers, and Other registered devices.

    Uses actual non-sample DeviceInventory records paired 1-to-1 with ZabbixHost
    monitoring records without fabricating connectivity status or past snapshots.
    """
    filters = filters or {}
    raw_scope = (filters.get('location_scope') or 'ALL').strip().upper()
    location_scope = raw_scope if raw_scope in LOCATION_SCOPE_LABELS else 'ALL'
    area_office = (filters.get('area_office') or '').strip()
    district = (filters.get('district') or '').strip()
    site_id = (filters.get('site') or '').strip()
    device_type = (filters.get('device_type') or '').strip().upper()
    connectivity = (filters.get('connectivity') or '').strip().upper()

    site_pk = parse_pk(site_id) if (location_scope == 'SITE' and site_id) else None

    all_hosts = list(ZabbixHost.objects.select_related('registered_device').all())
    hosts_by_pk = {h.pk: h for h in all_hosts}
    unlinked_hosts_by_ip: dict[str, ZabbixHost] = {}
    for host in all_hosts:
        if getattr(host, 'registered_device', None) is not None:
            continue
        for ip_str in _extract_host_ip_candidates(host.primary_ip, host.interfaces_json):
            if ip_str not in unlinked_hosts_by_ip:
                unlinked_hosts_by_ip[ip_str] = host

    registered_devices = list(
        DeviceInventory.objects.select_related(
            'site_location',
            'inventory_record',
            'zabbix_host',
        ).order_by('device_type', 'device_name')
    )

    claimed_unlinked_host_pks: set = set()
    all_rows: list[dict] = []

    for dev in registered_devices:
        # Exclude demo/sample records linked via SiteLocation or NetworkInventory
        if (dev.site_location and dev.site_location.is_sample) or (
            dev.inventory_record and dev.inventory_record.is_sample
        ):
            continue

        linked_host = hosts_by_pk.get(dev.zabbix_host_id) if dev.zabbix_host_id else None
        if linked_host is None and not getattr(dev, 'is_unmanaged', False) and dev.ip_address:
            norm_ip = _normalize_ip(dev.ip_address)
            if norm_ip:
                candidate = unlinked_hosts_by_ip.get(norm_ip)
                if candidate is not None and candidate.pk not in claimed_unlinked_host_pks:
                    linked_host = candidate
                    claimed_unlinked_host_pks.add(candidate.pk)

        if linked_host is not None and linked_host.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED:
            if linked_host.connectivity_status == ZabbixHost.ConnectivityStatus.CONNECTED:
                conn_code = 'CONNECTED'
                conn_label = 'Connected'
                conn_badge = 'success'
                conn_detail = linked_host.connectivity_source or 'icmpping = 1'
            elif linked_host.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED:
                conn_code = 'DISCONNECTED'
                conn_label = 'Disconnected'
                conn_badge = 'danger'
                conn_detail = linked_host.connectivity_source or 'icmpping = 0'
            else:
                conn_code = 'NOT_MONITORED'
                conn_label = 'Not Monitored'
                conn_badge = 'secondary'
                conn_detail = linked_host.connectivity_source or 'No ICMP check data'
        elif linked_host is not None:
            conn_code = 'NOT_MONITORED'
            conn_label = 'Not Monitored'
            conn_badge = 'secondary'
            conn_detail = 'Disabled in Zabbix'
        else:
            conn_code = 'NOT_MONITORED'
            conn_label = 'Not Monitored'
            conn_badge = 'secondary'
            conn_detail = 'Unmanaged device' if dev.is_unmanaged else 'No Zabbix host linked'

        site_obj = dev.site_location
        inv_obj = dev.inventory_record
        site_name = site_obj.site_name if site_obj else (inv_obj.site_name if inv_obj else '')
        row_district = site_obj.district if site_obj else (inv_obj.district if inv_obj else '')
        row_area_office = site_obj.area_office if site_obj else (inv_obj.area_office if inv_obj else '')
        row_division = site_obj.division if site_obj else (inv_obj.division if inv_obj else '')
        row_site_id = str(dev.site_location_id) if dev.site_location_id else ''

        ip_display = dev.ip_address or ''
        if not ip_display and linked_host is not None and not dev.is_unmanaged:
            ip_display = linked_host.primary_ip or ''

        last_checked_at = None
        if linked_host is not None:
            last_checked_at = linked_host.last_check_at or linked_host.last_synced_at

        all_rows.append(
            {
                'pk': str(dev.pk),
                'device_name': dev.device_name,
                'device_type': dev.device_type,
                'device_type_label': dev.get_device_type_display(),
                'ip_address': ip_display,
                'site_id': row_site_id,
                'site_name': site_name,
                'district': row_district,
                'area_office': row_area_office,
                'division': row_division,
                'is_unmanaged': bool(dev.is_unmanaged),
                'managed_status': 'Unmanaged' if dev.is_unmanaged else 'Managed',
                'connectivity_code': conn_code,
                'connectivity_label': conn_label,
                'connectivity_badge': conn_badge,
                'connectivity_detail': conn_detail,
                'last_checked_at': last_checked_at,
                'last_updated_at': dev.updated_at,
                'linked_host_name': linked_host.display_name if linked_host else '',
            }
        )

    filtered_rows: list[dict] = []
    for row in all_rows:
        if location_scope == 'AREA_OFFICE' and area_office and row['area_office'] != area_office:
            continue
        if location_scope == 'DISTRICT' and district and row['district'] != district:
            continue
        if location_scope == 'SITE' and site_pk is not None and row['site_id'] != str(site_pk):
            continue
        if device_type in DeviceInventory.DeviceType.values and row['device_type'] != device_type:
            continue
        if connectivity in CONNECTIVITY_STATUS_LABELS and row['connectivity_code'] != connectivity:
            continue
        filtered_rows.append(row)

    breakdown_map = {
        code: {
            'code': code,
            'label': label,
            'total_registered': 0,
            'connected': 0,
            'disconnected': 0,
            'not_monitored': 0,
        }
        for code, label in DeviceInventory.DeviceType.choices
    }
    for row in filtered_rows:
        b_row = breakdown_map[row['device_type']]
        b_row['total_registered'] += 1
        if row['connectivity_code'] == 'CONNECTED':
            b_row['connected'] += 1
        elif row['connectivity_code'] == 'DISCONNECTED':
            b_row['disconnected'] += 1
        else:
            b_row['not_monitored'] += 1

    device_type_breakdown = [breakdown_map[code] for code, _ in DeviceInventory.DeviceType.choices]
    total_registered = len(filtered_rows)
    connected_count = sum(1 for r in filtered_rows if r['connectivity_code'] == 'CONNECTED')
    disconnected_count = sum(1 for r in filtered_rows if r['connectivity_code'] == 'DISCONNECTED')
    not_monitored_count = sum(1 for r in filtered_rows if r['connectivity_code'] == 'NOT_MONITORED')

    # Selected filter summary labels for UI, Print, CSV, and PDF
    selected_location_display = 'All Locations'
    if location_scope == 'AREA_OFFICE':
        selected_location_display = f'Area Office: {area_office}' if area_office else 'Area Office: All'
    elif location_scope == 'DISTRICT':
        selected_location_display = f'District: {district}' if district else 'District: All'
    elif location_scope == 'SITE':
        if site_pk is not None:
            site_obj = SiteLocation.objects.filter(pk=site_pk, is_sample=False).first()
            selected_location_display = f'Site / Unit: {site_obj.site_name}' if site_obj else 'Site / Unit: Selected'
        else:
            selected_location_display = 'Site / Unit: All'

    selected_device_type_display = DEVICE_TYPE_FILTER_LABELS.get(device_type, 'All Devices')
    selected_connectivity_display = CONNECTIVITY_STATUS_LABELS.get(connectivity, 'All Statuses')

    active_filter_labels = [
        f'Location: {selected_location_display}',
        f'Device Type: {selected_device_type_display}',
        f'Connectivity: {selected_connectivity_display}',
    ]

    return {
        'devices': filtered_rows,
        'total_registered': total_registered,
        'connected_count': connected_count,
        'disconnected_count': disconnected_count,
        'not_monitored_count': not_monitored_count,
        'device_type_breakdown': device_type_breakdown,
        'selected_location_scope': location_scope,
        'selected_location_scope_label': LOCATION_SCOPE_LABELS[location_scope],
        'selected_location_display': selected_location_display,
        'selected_device_type_display': selected_device_type_display,
        'selected_connectivity_display': selected_connectivity_display,
        'active_filter_labels': active_filter_labels,
    }


def build_device_connectivity_csv_response(report_data: dict, user, request=None) -> HttpResponse:
    """Export the filtered Device Connectivity Report to CSV and record an audit log."""
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'edl_device_connectivity_report_{timestamp}.csv'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow(['EDL Network Management Portal - All Registered Devices Connectivity Report'])
    writer.writerow(['Location Scope / Selection', report_data['selected_location_display']])
    writer.writerow(['Device Type Filter', report_data['selected_device_type_display']])
    writer.writerow(['Connectivity Status Filter', report_data['selected_connectivity_display']])
    writer.writerow([])

    writer.writerow(['Summary Metric', 'Count'])
    writer.writerow(['Total Registered Devices', report_data['total_registered']])
    writer.writerow(['Connected', report_data['connected_count']])
    writer.writerow(['Disconnected', report_data['disconnected_count']])
    writer.writerow(['Not Monitored', report_data['not_monitored_count']])
    writer.writerow([])

    writer.writerow(['Device Type Breakdown', 'Total Registered', 'Connected', 'Disconnected', 'Not Monitored'])
    for row in report_data['device_type_breakdown']:
        writer.writerow(
            [
                _sanitize_csv_cell(row['label']),
                row['total_registered'],
                row['connected'],
                row['disconnected'],
                row['not_monitored'],
            ]
        )
    writer.writerow([])

    writer.writerow(
        [
            'Device Name',
            'Device Type',
            'IP Address',
            'Site Name / Unit',
            'District',
            'Area Office / Division',
            'Managed / Unmanaged',
            'Connectivity Status',
            'Last Checked',
            'Last Updated',
        ]
    )
    for row in report_data['devices']:
        area_div = ' / '.join(part for part in (row['area_office'], row['division']) if part) or '—'
        writer.writerow(
            [
                _sanitize_csv_cell(row['device_name']),
                _sanitize_csv_cell(row['device_type_label']),
                _sanitize_csv_cell(row['ip_address'] or '—'),
                _sanitize_csv_cell(row['site_name'] or '—'),
                _sanitize_csv_cell(row['district'] or '—'),
                _sanitize_csv_cell(area_div),
                _sanitize_csv_cell(row['managed_status']),
                _sanitize_csv_cell(row['connectivity_label']),
                _sanitize_csv_cell(_format_report_timestamp(row['last_checked_at'])),
                _sanitize_csv_cell(_format_report_timestamp(row['last_updated_at'])),
            ]
        )

    record_portal_audit(
        action=PortalAuditLog.Action.REPORT_EXPORTED,
        user=user,
        target=f'CSV Report ({filename})',
        details=f'Filters: {"; ".join(report_data["active_filter_labels"])}; Count: {report_data["total_registered"]}',
        request=request,
    )
    return response


def build_device_connectivity_pdf_response(report_data: dict, user, request=None) -> HttpResponse:
    """Export the filtered Device Connectivity Report to landscape A4 PDF and record an audit log."""
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'edl_device_connectivity_report_{timestamp}.pdf'

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title='EDL All Registered Devices Connectivity Report',
    )

    styles = getSampleStyleSheet()
    cell_style = styles['BodyText'].clone('EDLDeviceCell')
    cell_style.fontSize = 8
    cell_style.leading = 10
    head_style = styles['BodyText'].clone('EDLDeviceHeaderCell')
    head_style.fontName = 'Helvetica-Bold'
    head_style.fontSize = 8
    head_style.leading = 10
    head_style.textColor = colors.white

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
                    ('FONTSIZE', (0, 0), (-1, -1), 8),
                    ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
                    ('GRID', (0, 0), (-1, -1), 0.4, border_col),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]
            )
        )
        return tbl

    def p(text, style=cell_style):
        return Paragraph(escape(str(text)), style)

    elements = [
        Paragraph('EDL Network Management Portal — All Registered Devices Connectivity Report', styles['Title']),
        Paragraph(
            f'{escape(report_data["selected_location_display"])} | '
            f'Device Type: {escape(report_data["selected_device_type_display"])} | '
            f'Connectivity: {escape(report_data["selected_connectivity_display"])}',
            styles['Normal'],
        ),
        Spacer(1, 8),
        Paragraph('Summary Counts', styles['Heading2']),
        styled_table(
            [
                ['Total Registered Devices', 'Connected', 'Disconnected', 'Not Monitored'],
                [
                    str(report_data['total_registered']),
                    str(report_data['connected_count']),
                    str(report_data['disconnected_count']),
                    str(report_data['not_monitored_count']),
                ],
            ],
            col_widths=[70 * mm, 66 * mm, 66 * mm, 67 * mm],
        ),
        Spacer(1, 8),
        Paragraph('Device Type Breakdown', styles['Heading2']),
        styled_table(
            [['Device Type', 'Total Registered', 'Connected', 'Disconnected', 'Not Monitored']]
            + [
                [
                    row['label'],
                    str(row['total_registered']),
                    str(row['connected']),
                    str(row['disconnected']),
                    str(row['not_monitored']),
                ]
                for row in report_data['device_type_breakdown']
            ],
            col_widths=[89 * mm, 45 * mm, 45 * mm, 45 * mm, 45 * mm],
        ),
        Spacer(1, 10),
        Paragraph('Registered Device Connectivity Details', styles['Heading2']),
    ]

    device_rows = [
        [
            p('Device Name', head_style),
            p('Device Type', head_style),
            p('IP Address', head_style),
            p('Site Name / Unit', head_style),
            p('District', head_style),
            p('Area Office / Division', head_style),
            p('Managed / Unmanaged', head_style),
            p('Connectivity', head_style),
            p('Last Checked / Updated', head_style),
        ]
    ]
    for row in report_data['devices']:
        area_div = ' / '.join(part for part in (row['area_office'], row['division']) if part) or '—'
        time_label = (
            f'Checked: {_format_report_timestamp(row["last_checked_at"])}'
            if row['last_checked_at']
            else f'Updated: {_format_report_timestamp(row["last_updated_at"])}'
        )
        device_rows.append(
            [
                p(row['device_name']),
                p(row['device_type_label']),
                p(row['ip_address'] or '—'),
                p(row['site_name'] or '—'),
                p(row['district'] or '—'),
                p(area_div),
                p(row['managed_status']),
                p(row['connectivity_label']),
                p(time_label),
            ]
        )

    if len(device_rows) == 1:
        device_rows.append(
            [
                p('No matching registered devices'),
                p('—'),
                p('—'),
                p('—'),
                p('—'),
                p('—'),
                p('—'),
                p('—'),
                p('—'),
            ]
        )

    elements.append(
        styled_table(
            device_rows,
            col_widths=[36 * mm, 22 * mm, 24 * mm, 34 * mm, 24 * mm, 38 * mm, 22 * mm, 24 * mm, 45 * mm],
        )
    )

    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()

    record_portal_audit(
        action=PortalAuditLog.Action.REPORT_EXPORTED,
        user=user,
        target=f'PDF Report ({filename})',
        details=f'Filters: {"; ".join(report_data["active_filter_labels"])}; Count: {report_data["total_registered"]}',
        request=request,
    )

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
