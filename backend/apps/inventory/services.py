import csv
import io
import ipaddress
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Iterable

from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.core.audit import record_portal_audit
from apps.core.db_utils import atomic_transaction, parse_pk
from apps.core.models import PortalAuditLog

from .models import InventoryAuditLog, NetworkInventory, SiteLocation

SEARCH_TYPE_CHOICES = (
    ('all', 'All'),
    ('ip', 'IP Address'),
    ('location', 'Location'),
    ('connection', 'Connection'),
)

SORT_FIELD_MAP = {
    'division': 'division',
    'area_office': 'area_office',
    'district': 'district',
    'site_name': 'site_name',
    'connection_name': 'connection_name',
    'provider': 'provider',
    'connection_type': 'connection_type',
    'ip_range': 'ip_range',
    'prefix_length': 'prefix_length',
    'gateway_ip': 'gateway_ip',
    'provider_sdwan_serial_number': 'provider_sdwan_serial_number',
    'address': 'address',
    'updated_at': 'updated_at',
}

CSV_EXPORT_HEADERS = [
    'division',
    'area_office',
    'district',
    'site_name',
    'connection_name',
    'provider',
    'connection_type',
    'ip_range',
    'gateway_ip',
    'address',
    'latitude',
    'longitude',
    'description',
]

CSV_REQUIRED_HEADERS = (
    'division',
    'area_office',
    'district',
    'site_name',
    'connection_name',
    'provider',
    'connection_type',
    'ip_range',
)

_LOOKS_LIKE_IPV4_OR_CIDR = re.compile(r'^(?:\d+(?:\.\d+){3}(?:/[^\s]*)?|\d+(?:\.\d+)*/[^\s]*)$')
_LOOKS_LIKE_IPV6_OR_CIDR = re.compile(r'^[0-9a-fA-F:]+:[0-9a-fA-F:]*(?:/[^\s]*)?$')


@dataclass
class InventorySearchResult:
    records: list[NetworkInventory] | QuerySet = field(default_factory=list)
    error_message: str | None = None
    searched_ip: str | None = None
    searched_cidr: str | None = None
    search_mode_used: str = 'all'
    has_query_or_filters: bool = False
    is_overlapping_match: bool = False
    has_exact_ip_match: bool = False

    @property
    def total_count(self) -> int:
        if isinstance(self.records, QuerySet):
            return self.records.count()
        return len(self.records)


def looks_like_ip_or_cidr_attempt(raw_query: str) -> bool:
    """Detect strings shaped like a full IP/CIDR so malformed octets/masks produce clear errors."""
    value = raw_query.strip()
    return bool(_LOOKS_LIKE_IPV4_OR_CIDR.match(value) or _LOOKS_LIKE_IPV6_OR_CIDR.match(value))


def parse_ip_or_cidr(raw_query: str):
    """
    Parse a string as an IPv4/IPv6 address or CIDR network using Python's ipaddress module.
    Returns (ip_obj, None) or (None, network_obj). Raises ValueError if invalid.
    """
    value = raw_query.strip()
    if '/' in value:
        return None, ipaddress.ip_network(value, strict=False)
    return ipaddress.ip_address(value), None


def _can_parse_ip(raw_query: str) -> bool:
    try:
        parse_ip_or_cidr(raw_query)
        return True
    except ValueError:
        return False


def _apply_advanced_filters(queryset: QuerySet, filters: dict) -> tuple[QuerySet, bool]:
    """Apply optional structured filters safely using Django ORM."""
    has_filters = False
    exact_fields = ('division', 'area_office', 'district', 'provider', 'connection_type')
    for field_name in exact_fields:
        value = (filters.get(field_name) or '').strip()
        if value:
            queryset = queryset.filter(**{field_name: value})
            has_filters = True

    ip_version = (filters.get('ip_version') or '').strip()
    if ip_version in {'4', '6'}:
        queryset = queryset.filter(ip_version=int(ip_version))
        has_filters = True

    return queryset, has_filters


def _build_text_query(tokens: Iterable[str], search_type: str) -> Q:
    """Build a parameterized Django ORM Q expression across allowed fields."""
    if search_type == 'location':
        fields = ('division', 'area_office', 'district', 'site_name', 'address')
    elif search_type == 'connection':
        fields = (
            'connection_name',
            'provider',
            'connection_type',
            'gateway_ip',
            'provider_sdwan_serial_number',
            'description',
        )
    else:
        fields = (
            'division',
            'area_office',
            'district',
            'site_name',
            'connection_name',
            'provider',
            'connection_type',
            'ip_range',
            'gateway_ip',
            'provider_sdwan_serial_number',
            'address',
            'description',
        )

    combined = Q()
    for token in tokens:
        token_q = Q()
        for field_name in fields:
            token_q |= Q(**{f'{field_name}__icontains': token})
        combined &= token_q
    return combined


def _sort_records_python(records: list[NetworkInventory], sort_param: str) -> list[NetworkInventory]:
    """Sort an in-memory list of NetworkInventory records by a whitelisted sort key."""
    if not sort_param:
        return records

    descending = sort_param.startswith('-')
    field_key = sort_param[1:] if descending else sort_param
    model_field = SORT_FIELD_MAP.get(field_key)
    if not model_field:
        return records

    def key_fn(obj: NetworkInventory):
        val = getattr(obj, model_field, '')
        if val is None:
            return (1, '')
        if isinstance(val, int):
            return (0, val)
        return (0, str(val).lower())

    return sorted(records, key=key_fn, reverse=descending)


def _apply_queryset_sort(queryset: QuerySet, sort_param: str) -> QuerySet:
    if not sort_param:
        return queryset.order_by('division', 'area_office', 'site_name', '-prefix_length', 'ip_range')

    descending = sort_param.startswith('-')
    field_key = sort_param[1:] if descending else sort_param
    model_field = SORT_FIELD_MAP.get(field_key)
    if not model_field:
        return queryset.order_by('division', 'area_office', 'site_name', '-prefix_length', 'ip_range')

    order_expr = f'-{model_field}' if descending else model_field
    return queryset.order_by(order_expr, '-prefix_length', 'site_name')


def get_operational_sites_queryset() -> QuerySet:
    """Return actual non-sample SiteLocation records."""
    return SiteLocation.objects.filter(is_sample=False)


def get_operational_inventory_queryset() -> QuerySet:
    """Return actual non-sample NetworkInventory records."""
    return NetworkInventory.objects.select_related('site_location').filter(is_sample=False)


def build_site_hierarchy_payload(*, include_inventory_fallback: bool = False) -> list[dict]:
    """
    Return JSON-serializable non-sample hierarchy entries for cascading Area Office -> District -> Site filters.
    """
    site_rows = list(
        get_operational_sites_queryset().order_by('area_office', 'district', 'site_name')
    )
    entries = [
        {
            'id': str(s.pk),
            'area_office': s.area_office,
            'district': s.district,
            'site_name': s.site_name,
            'label': f'{s.site_name} ({s.district})',
        }
        for s in site_rows
    ]
    if include_inventory_fallback:
        known_pairs = {(e['area_office'], e['district']) for e in entries}
        inv_pairs = (
            get_operational_inventory_queryset()
            .exclude(area_office='')
            .values_list('area_office', 'district')
            .distinct()
        )
        for area_office, district in inv_pairs:
            if (area_office, district) not in known_pairs:
                known_pairs.add((area_office, district))
                entries.append(
                    {
                        'id': '',
                        'area_office': area_office,
                        'district': district,
                        'site_name': '',
                        'label': '',
                    }
                )
    return entries


def _find_linked_inventory_pks_for_text(tokens: list[str], search_type: str) -> list:
    """
    Resolve NetworkInventory PKs linked from DeviceInventory or ZabbixHostMapping
    without cross-collection joins so search never produces duplicate rows.
    """
    if not tokens or search_type not in {'all', 'connection'}:
        return []

    from apps.monitoring.models import DeviceInventory, ZabbixHost, ZabbixHostMapping

    inv_pks: set = set()

    dev_q = Q()
    for token in tokens:
        dev_q &= Q(device_name__icontains=token) | Q(description__icontains=token)
    for inv_id in DeviceInventory.objects.filter(
        inventory_record_id__isnull=False
    ).filter(dev_q).values_list('inventory_record_id', flat=True):
        inv_pks.add(inv_id)

    if search_type == 'all':
        host_q = Q()
        for token in tokens:
            host_q &= Q(display_name__icontains=token) | Q(host_code__icontains=token)
        matched_host_ids = list(ZabbixHost.objects.filter(host_q).values_list('pk', flat=True))
        if matched_host_ids:
            for inv_id in ZabbixHostMapping.objects.filter(
                inventory_record_id__isnull=False,
                zabbix_host_id__in=matched_host_ids,
            ).values_list('inventory_record_id', flat=True):
                inv_pks.add(inv_id)

    return list(inv_pks)


def search_network_inventory(
    *,
    query: str = '',
    search_type: str = 'all',
    filters: dict | None = None,
    sort: str = '',
) -> InventorySearchResult:
    """
    Execute a network inventory search combining ipaddress CIDR/IP matching,
    location/connection keyword queries, advanced filters, and specificity sorting.
    Excludes sample/demo records from operational views and searches.
    """
    filters = filters or {}
    clean_query = (query or '').strip()
    valid_types = {choice[0] for choice in SEARCH_TYPE_CHOICES}
    clean_type = search_type if search_type in valid_types else 'all'

    queryset = get_operational_inventory_queryset()
    queryset, has_filters = _apply_advanced_filters(queryset, filters)
    has_query_or_filters = bool(clean_query or has_filters)

    if not clean_query:
        ordered_qs = _apply_queryset_sort(queryset, sort)
        return InventorySearchResult(
            records=ordered_qs,
            search_mode_used='filter_only' if has_filters else 'all',
            has_query_or_filters=has_query_or_filters,
        )

    should_parse_ip = clean_type == 'ip' or (
        clean_type == 'all' and (looks_like_ip_or_cidr_attempt(clean_query) or _can_parse_ip(clean_query))
    )

    if should_parse_ip:
        try:
            ip_obj, net_obj = parse_ip_or_cidr(clean_query)
        except ValueError:
            return InventorySearchResult(
                records=[],
                error_message=(
                    f'"{clean_query}" is not a valid IP address or CIDR range. '
                    'Enter a valid IPv4/IPv6 address (e.g. 192.168.10.25) or CIDR block (e.g. 192.168.10.0/24).'
                ),
                search_mode_used='ip',
                has_query_or_filters=True,
            )

        target_version = ip_obj.version if ip_obj is not None else net_obj.version
        candidates = queryset.filter(ip_version=target_version)

        device_exact_inv_pks: set = set()
        if ip_obj is not None:
            from apps.monitoring.models import DeviceInventory

            device_exact_inv_pks = set(
                DeviceInventory.objects.filter(
                    inventory_record_id__isnull=False,
                    is_unmanaged=False,
                    ip_address=str(ip_obj),
                ).values_list('inventory_record_id', flat=True)
            )

        matched: list[NetworkInventory] = []
        for record in candidates:
            record_net = ipaddress.ip_network(record.ip_range, strict=False)
            if ip_obj is not None:
                in_subnet = ip_obj in record_net
                gw_match = bool(record.gateway_ip and ipaddress.ip_address(record.gateway_ip) == ip_obj)
                host_match = bool(
                    record_net.prefixlen == record_net.max_prefixlen
                    and record_net.network_address == ip_obj
                )
                device_ip_match = record.pk in device_exact_inv_pks
                if in_subnet or gw_match or device_ip_match:
                    record.matched_ip = str(ip_obj)
                    record.gateway_matched = gw_match
                    record.subnet_matched = in_subnet
                    record.exact_ip_matched = gw_match or host_match or device_ip_match
                    record._match_rank = (0 if in_subnet else 1, -record_net.prefixlen, record.site_name.lower())
                    matched.append(record)
            else:
                if net_obj.overlaps(record_net):
                    is_exact = record_net == net_obj
                    record.matched_cidr = str(net_obj)
                    record.subnet_matched = True
                    record._match_rank = (0 if is_exact else 1, -record_net.prefixlen, record.site_name.lower())
                    matched.append(record)

        matched.sort(key=lambda r: r._match_rank)

        if len(matched) > 1:
            top_prefix = max(r.prefix_length for r in matched)
            for r in matched:
                r.is_most_specific = r.prefix_length == top_prefix
        elif len(matched) == 1:
            matched[0].is_most_specific = True

        if sort:
            matched = _sort_records_python(matched, sort)

        has_exact_ip_match = bool(
            ip_obj is not None and any(getattr(r, 'exact_ip_matched', False) for r in matched)
        )

        return InventorySearchResult(
            records=matched,
            searched_ip=str(ip_obj) if ip_obj is not None else None,
            searched_cidr=str(net_obj) if net_obj is not None else None,
            search_mode_used='ip' if ip_obj is not None else 'cidr',
            has_query_or_filters=True,
            is_overlapping_match=len(matched) > 1,
            has_exact_ip_match=has_exact_ip_match,
        )

    tokens = clean_query.split()
    text_q = _build_text_query(tokens, clean_type)
    linked_inv_pks = _find_linked_inventory_pks_for_text(tokens, clean_type)
    if linked_inv_pks:
        text_q = text_q | Q(pk__in=linked_inv_pks)
    ordered_qs = _apply_queryset_sort(queryset.filter(text_q), sort)
    return InventorySearchResult(
        records=ordered_qs,
        search_mode_used=clean_type,
        has_query_or_filters=True,
    )


def log_inventory_action(
    *,
    action: str,
    user,
    record: NetworkInventory | None = None,
    summary: str = '',
    details: str = '',
) -> InventoryAuditLog:
    """Create an immutable InventoryAuditLog entry and mirror it into PortalAuditLog."""
    username = getattr(user, 'username', '') or 'system'
    record_summary = summary or (str(record) if record is not None else action)
    entry = InventoryAuditLog.objects.create(
        action=action,
        inventory_record=record if (record is not None and record.pk is not None) else None,
        record_id_snapshot=str(record.pk) if (record is not None and record.pk is not None) else '',
        record_summary=record_summary[:255],
        performed_by=user if getattr(user, 'is_authenticated', False) else None,
        username_snapshot=username[:150],
        details=details,
    )
    action_map = {
        InventoryAuditLog.Action.CREATED: PortalAuditLog.Action.INVENTORY_CREATED,
        InventoryAuditLog.Action.UPDATED: PortalAuditLog.Action.INVENTORY_UPDATED,
        InventoryAuditLog.Action.DELETED: PortalAuditLog.Action.INVENTORY_DELETED,
        InventoryAuditLog.Action.IMPORTED: PortalAuditLog.Action.INVENTORY_IMPORTED,
        InventoryAuditLog.Action.EXPORTED: PortalAuditLog.Action.INVENTORY_EXPORTED,
    }
    portal_action = action_map.get(action)
    if portal_action:
        record_portal_audit(
            action=portal_action,
            user=user,
            username=username,
            target=record_summary,
            details=details,
        )
    return entry


def _sanitize_csv_cell(value) -> str:
    """Prevent CSV spreadsheet formula injection on text cells while keeping negative numbers intact."""
    if value is None:
        return ''
    text = str(value)
    if not text:
        return ''
    if text[0] in ('=', '+', '-', '@', '\t', '\r'):
        try:
            float(text)
            return text
        except ValueError:
            return f"'{text}"
    return text


def build_inventory_csv_response(records: Iterable[NetworkInventory], user) -> HttpResponse:
    """Generate a downloadable CSV export of NetworkInventory records and log the export."""
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'edl_network_inventory_{timestamp}.csv'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow(CSV_EXPORT_HEADERS)

    count = 0
    for rec in records:
        count += 1
        writer.writerow(
            [
                _sanitize_csv_cell(rec.division),
                _sanitize_csv_cell(rec.area_office),
                _sanitize_csv_cell(rec.district),
                _sanitize_csv_cell(rec.site_name),
                _sanitize_csv_cell(rec.connection_name),
                _sanitize_csv_cell(rec.provider),
                _sanitize_csv_cell(rec.connection_type_label),
                _sanitize_csv_cell(rec.ip_range),
                _sanitize_csv_cell(rec.gateway_ip or ''),
                _sanitize_csv_cell(rec.address),
                _sanitize_csv_cell(rec.latitude if rec.latitude is not None else ''),
                _sanitize_csv_cell(rec.longitude if rec.longitude is not None else ''),
                _sanitize_csv_cell(rec.description),
            ]
        )

    log_inventory_action(
        action=InventoryAuditLog.Action.EXPORTED,
        user=user,
        summary=f'Exported {count} inventory record(s) to {filename}',
        details=f'Total exported rows: {count}',
    )
    return response


def _resolve_connection_type(raw_value: str) -> str | None:
    value = (raw_value or '').strip()
    if not value:
        return None
    upper = value.upper()
    if upper in NetworkInventory.ConnectionType.values:
        return upper
    label_map = {label.lower(): code for code, label in NetworkInventory.ConnectionType.choices}
    label_map['fiber'] = NetworkInventory.ConnectionType.FIBER
    label_map['fiber optic'] = NetworkInventory.ConnectionType.FIBER
    label_map['adsl'] = NetworkInventory.ConnectionType.ADSL
    label_map['mpls'] = NetworkInventory.ConnectionType.MPLS
    label_map['lte'] = NetworkInventory.ConnectionType.LTE
    label_map['lte / 4g'] = NetworkInventory.ConnectionType.LTE
    label_map['lte / 4g / 5g'] = NetworkInventory.ConnectionType.LTE
    label_map['4g'] = NetworkInventory.ConnectionType.LTE
    label_map['5g'] = NetworkInventory.ConnectionType.LTE
    label_map['broadband'] = NetworkInventory.ConnectionType.BROADBAND
    label_map['other'] = NetworkInventory.ConnectionType.OTHER
    return label_map.get(value.lower())


def validate_and_parse_inventory_csv(file_bytes: bytes) -> tuple[list[dict], list[str]]:
    """
    Validate all rows of an uploaded inventory CSV before saving anything.
    Returns (validated_rows, errors). If errors is non-empty, no rows should be imported.
    """
    errors: list[str] = []
    validated_rows: list[dict] = []

    try:
        decoded = file_bytes.decode('utf-8-sig')
    except UnicodeDecodeError:
        return [], ['File must be UTF-8 encoded CSV text.']

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        return [], ['CSV file is empty or missing a header row.']

    normalized_headers = {h.strip().lower(): h for h in reader.fieldnames if h}
    # Support both new "area_office" CSV column header and legacy "subdivision" header
    if 'area_office' not in normalized_headers and 'subdivision' in normalized_headers:
        normalized_headers['area_office'] = normalized_headers['subdivision']
    if 'connection_name' not in normalized_headers and 'circuit_id' in normalized_headers:
        normalized_headers['connection_name'] = normalized_headers['circuit_id']
    missing_headers = [col for col in CSV_REQUIRED_HEADERS if col not in normalized_headers]
    if missing_headers:
        return [], [f'Missing required CSV column(s): {", ".join(missing_headers)}']

    existing_keys = set(
        NetworkInventory.objects.values_list('ip_range', 'site_name', 'connection_name')
    )
    seen_csv_keys: set[tuple[str, str, str]] = set()

    for row_num, raw_row in enumerate(reader, start=2):
        # Skip completely empty lines
        if not any((v or '').strip() for v in raw_row.values()):
            continue

        row = {
            norm_key: (raw_row.get(orig_key) or '').strip()
            for norm_key, orig_key in normalized_headers.items()
        }

        row_errors: list[str] = []
        for req_col in CSV_REQUIRED_HEADERS:
            if not row.get(req_col):
                row_errors.append(f'"{req_col}" is required')

        conn_type = _resolve_connection_type(row.get('connection_type', ''))
        if row.get('connection_type') and not conn_type:
            row_errors.append(f'invalid connection_type "{row.get("connection_type")}"')

        parsed_net = None
        normalized_cidr = ''
        if row.get('ip_range'):
            try:
                parsed_net = ipaddress.ip_network(row['ip_range'], strict=False)
                normalized_cidr = str(parsed_net)
            except ValueError:
                row_errors.append(f'invalid IP/CIDR "{row["ip_range"]}"')

        normalized_gw = None
        if row.get('gateway_ip'):
            try:
                parsed_gw = ipaddress.ip_address(row['gateway_ip'])
                normalized_gw = str(parsed_gw)
                if parsed_net is not None and parsed_gw.version != parsed_net.version:
                    row_errors.append(
                        f'gateway_ip "{normalized_gw}" does not match IPv{parsed_net.version}'
                    )
            except ValueError:
                row_errors.append(f'invalid gateway_ip "{row["gateway_ip"]}"')

        lat_val = None
        lon_val = None
        raw_lat = row.get('latitude', '')
        raw_lon = row.get('longitude', '')
        if raw_lat or raw_lon:
            if not (raw_lat and raw_lon):
                row_errors.append('both latitude and longitude must be provided together')
            else:
                try:
                    lat_val = Decimal(raw_lat)
                    if not (Decimal('-90') <= lat_val <= Decimal('90')):
                        row_errors.append('latitude must be between -90 and 90')
                except InvalidOperation:
                    row_errors.append(f'invalid latitude "{raw_lat}"')
                try:
                    lon_val = Decimal(raw_lon)
                    if not (Decimal('-180') <= lon_val <= Decimal('180')):
                        row_errors.append('longitude must be between -180 and 180')
                except InvalidOperation:
                    row_errors.append(f'invalid longitude "{raw_lon}"')

        if normalized_cidr and row.get('site_name') and row.get('connection_name'):
            key = (normalized_cidr, row['site_name'], row['connection_name'])
            if key in existing_keys:
                row_errors.append(f'duplicate of existing record ({normalized_cidr} / {row["site_name"]} / {row["connection_name"]})')
            elif key in seen_csv_keys:
                row_errors.append(f'duplicate row within CSV ({normalized_cidr} / {row["site_name"]} / {row["connection_name"]})')
            else:
                seen_csv_keys.add(key)

        if row_errors:
            errors.append(f'Row {row_num}: {"; ".join(row_errors)}.')
        else:
            validated_rows.append(
                {
                    'division': row['division'],
                    'area_office': row['area_office'],
                    'district': row['district'],
                    'site_name': row['site_name'],
                    'connection_name': row['connection_name'],
                    'provider': row['provider'],
                    'connection_type': conn_type,
                    'ip_range': normalized_cidr,
                    'gateway_ip': normalized_gw,
                    'address': row.get('address', ''),
                    'latitude': str(lat_val) if lat_val is not None else None,
                    'longitude': str(lon_val) if lon_val is not None else None,
                    'description': row.get('description', ''),
                }
            )

    if not validated_rows and not errors:
        errors.append('CSV file contains no data rows to import.')

    return validated_rows, errors


def commit_inventory_csv_rows(validated_rows: list[dict], user) -> list[NetworkInventory]:
    """
    Atomically create SiteLocation and NetworkInventory records from validated CSV rows.
    """
    created_records: list[NetworkInventory] = []
    with atomic_transaction():
        for item in validated_rows:
            lat = Decimal(item['latitude']) if item['latitude'] is not None else None
            lon = Decimal(item['longitude']) if item['longitude'] is not None else None

            site, created = SiteLocation.objects.get_or_create(
                division=item['division'],
                area_office=item['area_office'],
                district=item['district'],
                site_name=item['site_name'],
                defaults={
                    'full_address': item['address'],
                    'latitude': lat,
                    'longitude': lon,
                },
            )
            if not created:
                changed = False
                if item['address'] and not site.full_address:
                    site.full_address = item['address']
                    changed = True
                if lat is not None and lon is not None and not site.has_coordinates:
                    site.latitude = lat
                    site.longitude = lon
                    changed = True
                if changed:
                    site.full_clean()
                    site.save()

            record = NetworkInventory.objects.create(
                site_location=site,
                division=site.division,
                area_office=site.area_office,
                district=site.district,
                site_name=site.site_name,
                connection_name=item['connection_name'],
                provider=item['provider'],
                connection_type=item['connection_type'],
                ip_range=item['ip_range'],
                gateway_ip=item['gateway_ip'],
                address=item['address'] or site.full_address,
                description=item['description'],
                created_by=user if getattr(user, 'is_authenticated', False) else None,
                updated_by=user if getattr(user, 'is_authenticated', False) else None,
            )
            created_records.append(record)

        log_inventory_action(
            action=InventoryAuditLog.Action.IMPORTED,
            user=user,
            summary=f'Bulk CSV import: {len(created_records)} record(s) created',
            details=', '.join(f'{r.site_name} ({r.ip_range})' for r in created_records[:10]),
        )

    return created_records


def is_valid_coordinate_pair(latitude, longitude) -> bool:
    """Validate that latitude (-90..90) and longitude (-180..180) are finite numeric values."""
    if latitude is None or longitude is None:
        return False
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return False
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def filter_site_locations(
    *,
    q: str = '',
    area_office: str = '',
    district: str = '',
    site: str = '',
    site_name: str = '',
    address: str = '',
) -> QuerySet:
    """
    Filter actual non-sample SiteLocation records using parameterized Django ORM queries.
    """
    queryset = (
        get_operational_sites_queryset()
        .order_by('area_office', 'district', 'site_name')
    )

    clean_q = (q or '').strip()
    if clean_q:
        for token in clean_q.split():
            queryset = queryset.filter(
                Q(site_name__icontains=token)
                | Q(area_office__icontains=token)
                | Q(district__icontains=token)
                | Q(full_address__icontains=token)
            )

    if area_office.strip():
        queryset = queryset.filter(area_office=area_office.strip())
    if district.strip():
        queryset = queryset.filter(district=district.strip())
    if site.strip():
        site_pk = parse_pk(site)
        if site_pk is not None:
            queryset = queryset.filter(pk=site_pk)
    if site_name.strip():
        queryset = queryset.filter(site_name__icontains=site_name.strip())
    if address.strip():
        queryset = queryset.filter(full_address__icontains=address.strip())

    return queryset


def serialize_site_locations(sites: Iterable[SiteLocation], *, can_edit: bool = False) -> dict:
    """
    Serialize filtered SiteLocation records safely for map markers and list views.
    Never exposes IP ranges, gateway IPs, or credentials in the map payload.
    Deduplicates markers when multiple sites share identical coordinates.
    """
    site_list = list(sites)
    site_ids = [site.pk for site in site_list]
    conns_by_site_id: dict = {}
    if site_ids:
        for conn in NetworkInventory.objects.filter(is_sample=False, site_location_id__in=site_ids).order_by('pk'):
            conns_by_site_id.setdefault(conn.site_location_id, []).append(conn)

    site_rows: list[dict] = []
    unmapped_sites: list[dict] = []
    markers_by_coord: dict[tuple[float, float], dict] = {}
    mapped_count = 0
    unmapped_count = 0

    for site in site_list:
        valid_coords = is_valid_coordinate_pair(site.latitude, site.longitude)
        site_conns = conns_by_site_id.get(site.pk, [])
        conn_count = getattr(site, 'connection_count', None)
        if conn_count is None:
            conn_count = len(site_conns)

        first_conn = site_conns[0] if site_conns else None
        edit_url = ''
        if can_edit and first_conn is not None:
            edit_url = reverse('inventory_manage:update', args=[first_conn.pk])

        detail_url = reverse('locations:detail', args=[site.pk])
        site_id_str = str(site.pk)
        lat_float = float(site.latitude) if valid_coords else None
        lon_float = float(site.longitude) if valid_coords else None
        lat_display = f'{site.latitude:.6f}' if valid_coords else None
        lon_display = f'{site.longitude:.6f}' if valid_coords else None

        if valid_coords:
            mapped_count += 1
            coord_key = (round(lat_float, 6), round(lon_float, 6))
            if coord_key not in markers_by_coord:
                markers_by_coord[coord_key] = {
                    'site_id': site_id_str,
                    'division': site.division,
                    'area_office': site.area_office,
                    'district': site.district,
                    'site_name': site.site_name,
                    'full_address': site.full_address,
                    'latitude': lat_float,
                    'longitude': lon_float,
                    'latitude_display': lat_display,
                    'longitude_display': lon_display,
                    'connection_count': conn_count,
                    'detail_url': detail_url,
                    'grouped_sites': [],
                }
            else:
                existing_marker = markers_by_coord[coord_key]
                existing_marker['connection_count'] += conn_count
                existing_marker['grouped_sites'].append(
                    {
                        'site_id': site_id_str,
                        'site_name': site.site_name,
                        'connection_count': conn_count,
                        'detail_url': detail_url,
                    }
                )
        else:
            unmapped_count += 1

        row_data = {
            'id': site_id_str,
            'division': site.division,
            'area_office': site.area_office,
            'district': site.district,
            'site_name': site.site_name,
            'full_address': site.full_address,
            'latitude': lat_float,
            'longitude': lon_float,
            'coordinates_display': f'{lat_display}, {lon_display}' if valid_coords else 'Not mapped',
            'has_valid_coordinates': valid_coords,
            'connection_count': conn_count,
            'detail_url': detail_url,
            'edit_url': edit_url,
        }
        site_rows.append(row_data)
        if not valid_coords:
            unmapped_sites.append(row_data)

    return {
        'sites': site_rows,
        'unmapped_sites': unmapped_sites,
        'markers': list(markers_by_coord.values()),
        'total_sites': len(site_rows),
        'mapped_count': mapped_count,
        'unmapped_count': unmapped_count,
    }
