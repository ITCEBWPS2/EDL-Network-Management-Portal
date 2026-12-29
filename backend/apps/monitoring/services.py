import ipaddress
import logging
import re
import threading
from datetime import datetime, time as dt_time, timedelta, timezone as dt_timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.core.db_utils import parse_pk
from apps.inventory.models import NetworkInventory

from .models import (
    AlertNotificationSettings,
    DeviceInventory,
    NetworkAlert,
    NotificationPreference,
    UserAlertNotification,
    ZabbixHost,
    ZabbixHostMapping,
    ZabbixProblem,
    ZabbixSyncStatus,
)
from .zabbix_client import (
    ZabbixAPIError,
    ZabbixAuthenticationError,
    ZabbixClient,
    ZabbixConfigurationError,
    ZabbixConnectionError,
    validate_zabbix_frontend_url,
)

User = get_user_model()
logger = logging.getLogger(__name__)
_ZABBIX_SYNC_LOCK = threading.Lock()

_NETWORK_ALERT_KEYWORDS = (
    'unavailable',
    'icmp',
    'ping',
    'unreachable',
    'router',
    'switch',
    'snmp',
    'link',
    'interface',
    'connectivity',
    'gateway',
    'bgp',
    'ospf',
    'timeout',
    'down',
)


def is_relevant_network_alert(
    problem_name: str,
    severity: int,
    host_obj: ZabbixHost,
    *,
    critical_min_severity: int = 4,
) -> bool:
    """
    Determine whether a Zabbix problem represents a Router-only alert notification.
    Switches, PCs, and other unclassified devices do not generate portal alerts/popups.
    """
    if host_obj.device_type != ZabbixHost.DeviceType.ROUTER:
        return False
    if severity >= critical_min_severity:
        return True
    if host_obj.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED and severity >= 1:
        return True
    if host_obj.availability == ZabbixHost.AvailabilityStatus.UNAVAILABLE and severity >= 2:
        return True
    lowered = (problem_name or '').lower()
    if severity >= 2 and any(kw in lowered for kw in _NETWORK_ALERT_KEYWORDS):
        return True
    return False


def classify_alert_category(
    problem_name: str,
    severity: int,
    host_obj: ZabbixHost,
    *,
    critical_min_severity: int = 4,
) -> str:
    """Classify a relevant alert into CRITICAL (red) or WARNING (orange)."""
    if severity >= critical_min_severity:
        return NetworkAlert.Category.CRITICAL
    lowered = (problem_name or '').lower()
    if (
        host_obj.availability == ZabbixHost.AvailabilityStatus.UNAVAILABLE
        or host_obj.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED
    ) and severity >= 3:
        return NetworkAlert.Category.CRITICAL
    if any(kw in lowered for kw in ('unavailable by icmp', 'unreachable', 'router unavailable')) and severity >= 3:
        return NetworkAlert.Category.CRITICAL
    return NetworkAlert.Category.WARNING


_DEVICE_TYPE_TAG_KEYS = frozenset({
    'device_type',
    'device-type',
    'devicetype',
    'type',
    'device',
    'role',
    'category',
    'class',
    'hardware',
    'asset_type',
})

_DEVICE_TYPE_VALUE_MAP = {
    'router': ZabbixHost.DeviceType.ROUTER,
    'routers': ZabbixHost.DeviceType.ROUTER,
    'wan router': ZabbixHost.DeviceType.ROUTER,
    'core router': ZabbixHost.DeviceType.ROUTER,
    'edge router': ZabbixHost.DeviceType.ROUTER,
    'branch router': ZabbixHost.DeviceType.ROUTER,
    'gateway router': ZabbixHost.DeviceType.ROUTER,
    'switch': ZabbixHost.DeviceType.SWITCH,
    'switches': ZabbixHost.DeviceType.SWITCH,
    'network switch': ZabbixHost.DeviceType.SWITCH,
    'l2 switch': ZabbixHost.DeviceType.SWITCH,
    'l3 switch': ZabbixHost.DeviceType.SWITCH,
    'core switch': ZabbixHost.DeviceType.SWITCH,
    'access switch': ZabbixHost.DeviceType.SWITCH,
    'distribution switch': ZabbixHost.DeviceType.SWITCH,
    'pc': ZabbixHost.DeviceType.PC,
    'pcs': ZabbixHost.DeviceType.PC,
    'pc / computer': ZabbixHost.DeviceType.PC,
    'computer': ZabbixHost.DeviceType.PC,
    'computers': ZabbixHost.DeviceType.PC,
    'workstation': ZabbixHost.DeviceType.PC,
    'workstations': ZabbixHost.DeviceType.PC,
    'desktop': ZabbixHost.DeviceType.PC,
    'desktops': ZabbixHost.DeviceType.PC,
    'laptop': ZabbixHost.DeviceType.PC,
    'laptops': ZabbixHost.DeviceType.PC,
    'client pc': ZabbixHost.DeviceType.PC,
}


def _match_device_type_label(raw_text: str) -> str | None:
    """
    Match only explicit normalized device-type strings or whole-word hardware
    category tokens (never called against hostnames or IP addresses).
    """
    normalized = ' '.join(re.findall(r'[a-z0-9]+', (raw_text or '').lower()))
    if not normalized:
        return None
    if normalized in _DEVICE_TYPE_VALUE_MAP:
        return _DEVICE_TYPE_VALUE_MAP[normalized]
    tokens = set(normalized.split())
    if tokens & {'router', 'routers'}:
        return ZabbixHost.DeviceType.ROUTER
    if tokens & {'switch', 'switches'}:
        return ZabbixHost.DeviceType.SWITCH
    if tokens & {'pc', 'pcs', 'computer', 'computers', 'workstation', 'workstations', 'desktop', 'desktops', 'laptop', 'laptops'}:
        return ZabbixHost.DeviceType.PC
    return None


def _normalize_ip(raw_ip: str | None) -> str | None:
    """Parse and canonicalize an IPv4/IPv6 address, rejecting loopback/unspecified/hostnames."""
    text = str(raw_ip or '').strip()
    if not text:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if addr.is_unspecified or addr.is_loopback:
        return None
    return str(addr)


def _extract_host_ip_candidates(primary_ip: str = '', interfaces: list[dict] | None = None) -> list[str]:
    """Collect distinct normalized IP candidates from a Zabbix host, primary IP first."""
    candidates: list[str] = []
    seen: set[str] = set()
    for raw in [primary_ip] + [str((iface or {}).get('ip') or '') for iface in (interfaces or [])]:
        norm = _normalize_ip(raw)
        if norm and norm not in seen:
            seen.add(norm)
            candidates.append(norm)
    return candidates


def _get_verified_gateway_ip(inv: NetworkInventory) -> str | None:
    """
    Return the verified router IP for a NetworkInventory record.
    Uses only the explicitly recorded `gateway_ip`; if `gateway_ip` is blank, the first
    usable IP of `ip_range` is NOT assumed to be a router without explicit verification.
    """
    return _normalize_ip(inv.gateway_ip)


def _build_inventory_gateway_lookup() -> dict[str, list[NetworkInventory]]:
    """Build a lookup map of normalized saved Inventory Gateway IPs -> NetworkInventory records."""
    lookup: dict[str, list[NetworkInventory]] = {}
    records = (
        NetworkInventory.objects.select_related('site_location')
        .exclude(gateway_ip__isnull=True)
        .order_by('pk')
    )
    for inv in records:
        norm_gw = _get_verified_gateway_ip(inv)
        if norm_gw:
            lookup.setdefault(norm_gw, []).append(inv)
    return lookup


def _find_inventory_gateway_record(
    ip_candidates: list[str],
    gateway_lookup: dict[str, list[NetworkInventory]] | None = None,
    *,
    preferred_site_id: int | None = None,
    preferred_inventory_id: int | None = None,
) -> NetworkInventory | None:
    """Find a matching NetworkInventory record whose saved Gateway IP matches one of the host IPs."""
    if not ip_candidates:
        return None
    lookup = gateway_lookup if gateway_lookup is not None else _build_inventory_gateway_lookup()
    if not lookup:
        return None

    matched_records: list[NetworkInventory] = []
    for ip_str in ip_candidates:
        matched_records.extend(lookup.get(ip_str, ()))
    if not matched_records:
        return None

    if preferred_inventory_id is not None:
        for inv in matched_records:
            if inv.pk == preferred_inventory_id:
                return inv
    if preferred_site_id is not None:
        for inv in matched_records:
            if inv.site_location_id == preferred_site_id:
                return inv
    return matched_records[0]


def _build_device_inventory_lookup() -> tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]]:
    """Build lookup maps of DeviceInventory by linked zabbix_host_id and normalized IP."""
    by_host_id: dict[int, DeviceInventory] = {}
    by_ip: dict[str, DeviceInventory] = {}
    for dev in DeviceInventory.objects.select_related('site_location', 'inventory_record', 'zabbix_host').all():
        if dev.zabbix_host_id:
            by_host_id[dev.zabbix_host_id] = dev
        if getattr(dev, 'is_unmanaged', False):
            continue
        norm_ip = _normalize_ip(dev.ip_address)
        if norm_ip and norm_ip not in by_ip:
            by_ip[norm_ip] = dev
    return by_host_id, by_ip


def _find_device_inventory_record(
    *,
    host_pk: int | None = None,
    ip_candidates: list[str] | None = None,
    device_lookup: tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]] | None = None,
) -> DeviceInventory | None:
    """Find a DeviceInventory record explicitly linked to a host or matching its IP (if unlinked)."""
    by_host_id, by_ip = device_lookup if device_lookup is not None else _build_device_inventory_lookup()
    if host_pk is not None and host_pk in by_host_id:
        return by_host_id[host_pk]
    for ip_str in ip_candidates or []:
        candidate = by_ip.get(ip_str)
        if candidate is not None and (candidate.zabbix_host_id is None or candidate.zabbix_host_id == host_pk):
            return candidate
    return None


def classify_zabbix_device(
    *,
    manual_device_type: str = '',
    device_inventory_record: DeviceInventory | None = None,
    inventory_gateway_record: NetworkInventory | None = None,
    host_tags: list[dict] | None = None,
    host_groups: list[str] | None = None,
    zabbix_inventory_type: str = '',
) -> tuple[str, str]:
    """
    Classify a Zabbix device strictly using priority order:
      1a. Explicit manual device type saved on ZabbixHostMapping
      1b. Registered DeviceInventory asset record (linked or IP-matched)
      1c. Verified NetworkInventory Gateway IP
      2.  Verified Zabbix host tags
      3.  Verified Zabbix host groups
      4.  Verified Zabbix inventory type
      5.  Other / Unclassified (never guessed from hostnames or subnet math)
    """
    if manual_device_type in ZabbixHost.DeviceType.values:
        return manual_device_type, 'Manual mapping'

    if device_inventory_record is not None:
        return device_inventory_record.device_type, 'Device Inventory'

    if inventory_gateway_record is not None:
        return ZabbixHost.DeviceType.ROUTER, 'Inventory Gateway IP'

    for tag_item in host_tags or []:
        if not isinstance(tag_item, dict):
            continue
        raw_key = str(tag_item.get('tag') or '').strip()
        raw_val = str(tag_item.get('value') or '').strip()
        key_norm = raw_key.lower().replace(' ', '_')
        if key_norm in _DEVICE_TYPE_TAG_KEYS and raw_val:
            matched = _match_device_type_label(raw_val)
            if matched:
                return matched, f'Zabbix tag ({raw_key}={raw_val})'
        elif not raw_val and raw_key:
            matched = _match_device_type_label(raw_key)
            if matched:
                return matched, f'Zabbix tag ({raw_key})'

    for group_name in host_groups or []:
        matched = _match_device_type_label(str(group_name))
        if matched:
            return matched, f'Host group ({group_name})'

    if zabbix_inventory_type:
        matched = _match_device_type_label(zabbix_inventory_type)
        if matched:
            return matched, f'Zabbix inventory ({zabbix_inventory_type})'

    return ZabbixHost.DeviceType.OTHER, 'Unclassified'


def _resolve_router_alert_context(
    target_host: ZabbixHost,
    *,
    gateway_lookup: dict[str, list[NetworkInventory]] | None = None,
    device_lookup: tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]] | None = None,
):
    """Resolve physical SiteLocation and NetworkInventory circuit for a Router ZabbixHost."""
    mapping = getattr(target_host, 'inventory_mapping', None)
    site_loc = mapping.site_location if mapping else None
    inv_rec = mapping.inventory_record if mapping else None

    ip_candidates = _extract_host_ip_candidates(target_host.primary_ip, target_host.interfaces_json)
    if site_loc is None or inv_rec is None:
        dev_rec = _find_device_inventory_record(
            host_pk=target_host.pk,
            ip_candidates=ip_candidates,
            device_lookup=device_lookup,
        )
        if dev_rec is not None:
            if site_loc is None and dev_rec.site_location_id is not None:
                site_loc = dev_rec.site_location
            if inv_rec is None and dev_rec.inventory_record_id is not None:
                inv_rec = dev_rec.inventory_record

    if inv_rec is None:
        gw_inv = _find_inventory_gateway_record(
            ip_candidates,
            gateway_lookup=gateway_lookup,
            preferred_site_id=site_loc.pk if site_loc else None,
        )
        if gw_inv is not None:
            inv_rec = gw_inv
            if site_loc is None:
                site_loc = gw_inv.site_location

    return site_loc, inv_rec


def ensure_active_router_alerts_for_host(
    host: ZabbixHost,
    *,
    active_users: list | None = None,
    gateway_lookup: dict[str, list[NetworkInventory]] | None = None,
    device_lookup: tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]] | None = None,
) -> int:
    """
    When an active ZabbixHost becomes classified as a Router, backfill any active
    ZabbixProblem alerts and missing per-user PROBLEM notifications without duplicating
    notifications already created for the same Zabbix event.
    """
    if host.device_type != ZabbixHost.DeviceType.ROUTER:
        return 0

    problems = list(ZabbixProblem.objects.filter(zabbix_host=host).order_by('-occurred_at', '-severity'))
    if not problems:
        return 0

    alert_settings = AlertNotificationSettings.get_solo()
    users = active_users if active_users is not None else list(User.objects.filter(is_active=True))
    site_loc, inv_rec = _resolve_router_alert_context(
        host,
        gateway_lookup=gateway_lookup,
        device_lookup=device_lookup,
    )

    created_notifs = 0
    for prob in problems:
        if not is_relevant_network_alert(
            prob.name,
            prob.severity,
            host,
            critical_min_severity=alert_settings.critical_min_severity,
        ):
            continue

        category = classify_alert_category(
            prob.name,
            prob.severity,
            host,
            critical_min_severity=alert_settings.critical_min_severity,
        )

        alert = NetworkAlert.objects.filter(zabbix_event_id=prob.event_id).first()
        if alert is None:
            alert = NetworkAlert.objects.create(
                zabbix_event_id=prob.event_id,
                zabbix_host=host,
                device_name=host.display_name,
                host_code=host.host_code,
                ip_address=host.primary_ip,
                site_location=site_loc,
                inventory_record=inv_rec,
                problem_description=prob.name,
                severity=prob.severity,
                alert_category=category,
                status=NetworkAlert.Status.ACTIVE,
                detected_at=prob.occurred_at,
            )
        else:
            updated_fields = []
            if alert.zabbix_host_id != host.pk:
                alert.zabbix_host = host
                updated_fields.append('zabbix_host')
            if alert.site_location_id is None and site_loc is not None:
                alert.site_location = site_loc
                updated_fields.append('site_location')
            if alert.inventory_record_id is None and inv_rec is not None:
                alert.inventory_record = inv_rec
                updated_fields.append('inventory_record')
            if updated_fields:
                alert.save(update_fields=updated_fields)

        if alert.status == NetworkAlert.Status.ACTIVE and users:
            existing_user_ids = set(
                UserAlertNotification.objects.filter(
                    alert=alert,
                    notification_type=UserAlertNotification.NotificationType.PROBLEM,
                ).values_list('user_id', flat=True)
            )
            missing_users = [u for u in users if u.pk not in existing_user_ids]
            if missing_users:
                _fan_out_notifications(alert, UserAlertNotification.NotificationType.PROBLEM, missing_users)
                created_notifs += len(missing_users)

    return created_notifs


def refresh_host_classification(
    host: ZabbixHost,
    *,
    gateway_lookup: dict[str, list[NetworkInventory]] | None = None,
    device_lookup: tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]] | None = None,
) -> ZabbixHost:
    """Recompute and persist ZabbixHost.device_type after manual mapping, DeviceInventory, or inventory checks."""
    mapping = ZabbixHostMapping.objects.filter(zabbix_host=host).first()
    manual_type = mapping.device_type if mapping else ''
    ip_candidates = _extract_host_ip_candidates(host.primary_ip, host.interfaces_json)
    dev_inv_match = _find_device_inventory_record(
        host_pk=host.pk,
        ip_candidates=ip_candidates,
        device_lookup=device_lookup,
    )
    inv_gw_match = _find_inventory_gateway_record(
        ip_candidates,
        gateway_lookup=gateway_lookup,
        preferred_site_id=mapping.site_location_id if mapping else None,
        preferred_inventory_id=mapping.inventory_record_id if mapping else None,
    )
    dtype, source = classify_zabbix_device(
        manual_device_type=manual_type,
        device_inventory_record=dev_inv_match,
        inventory_gateway_record=inv_gw_match,
        host_tags=host.host_tags,
        host_groups=host.host_groups,
        zabbix_inventory_type=host.zabbix_inventory_type,
    )
    if host.device_type != dtype or host.device_type_source != source:
        host.device_type = dtype
        host.device_type_source = source
        host.save(update_fields=['device_type', 'device_type_source', 'updated_at'])

    if host.device_type == ZabbixHost.DeviceType.ROUTER:
        ensure_active_router_alerts_for_host(
            host,
            gateway_lookup=gateway_lookup,
            device_lookup=device_lookup,
        )
    return host


def reconcile_device_inventory_links(
    device: DeviceInventory,
    *,
    previous_host: ZabbixHost | None = None,
) -> DeviceInventory:
    """
    Auto-link an unlinked ZabbixHost matching the device's IP (if uniquely available)
    and refresh Zabbix host classification + active router alerts cleanly.
    """
    if not getattr(device, 'is_unmanaged', False) and device.zabbix_host_id is None and device.ip_address:
        norm_ip = _normalize_ip(device.ip_address)
        if norm_ip:
            for host in ZabbixHost.objects.select_related('registered_device').all():
                if getattr(host, 'registered_device', None) is not None:
                    continue
                if norm_ip in _extract_host_ip_candidates(host.primary_ip, host.interfaces_json):
                    device.zabbix_host = host
                    device.save(update_fields=['zabbix_host', 'updated_at'])
                    break

    gateway_lookup = _build_inventory_gateway_lookup()
    device_lookup = _build_device_inventory_lookup()
    if previous_host is not None and previous_host.pk != device.zabbix_host_id:
        refresh_host_classification(previous_host, gateway_lookup=gateway_lookup, device_lookup=device_lookup)
    if device.zabbix_host is not None:
        refresh_host_classification(device.zabbix_host, gateway_lookup=gateway_lookup, device_lookup=device_lookup)
    return device


def _extract_icmp_connectivity(
    monitoring_status: str,
    host_items: list[dict] | None = None,
) -> tuple[str, str, str, datetime | None]:
    """
    Evaluate actual ICMP network reachability strictly from `icmpping` / `icmpping[...]`
    monitoring items, completely separate from Zabbix interface availability:
      - icmpping = 1 -> Connected
      - icmpping = 0 -> Disconnected
      - Missing, disabled host/item, unsupported state, or missing check data -> Unknown
    """
    if monitoring_status == ZabbixHost.MonitoringStatus.DISABLED:
        return ZabbixHost.ConnectivityStatus.UNKNOWN, 'Host disabled in Zabbix', '', None

    primary_items: list[dict] = []
    for item in host_items or []:
        key = str(item.get('key_') or '').strip().lower()
        if key == 'icmpping' or key.startswith('icmpping['):
            primary_items.append(item)

    if not primary_items:
        return ZabbixHost.ConnectivityStatus.UNKNOWN, 'No ICMP ping item', '', None

    def _item_sort_key(it: dict):
        key = str(it.get('key_') or '').strip().lower()
        enabled_score = 0 if str(it.get('status', '0')) == '0' else 1
        supported_score = 0 if str(it.get('state', '0')) == '0' else 1
        exact_score = 0 if key == 'icmpping' else 1
        try:
            clock = int(it.get('lastclock') or 0)
        except (TypeError, ValueError):
            clock = 0
        return (enabled_score, supported_score, exact_score, -clock)

    primary_items.sort(key=_item_sort_key)
    enabled_items = [it for it in primary_items if str(it.get('status', '0')) == '0']
    if not enabled_items:
        return ZabbixHost.ConnectivityStatus.UNKNOWN, 'ICMP ping item disabled', '', None

    chosen = enabled_items[0]
    if str(chosen.get('state', '0')) != '0':
        return ZabbixHost.ConnectivityStatus.UNKNOWN, 'ICMP ping item unsupported', '', None

    try:
        last_clock = int(chosen.get('lastclock') or 0)
    except (TypeError, ValueError):
        last_clock = 0
    if last_clock <= 0:
        return ZabbixHost.ConnectivityStatus.UNKNOWN, 'No ICMP check data yet', '', None

    last_check_at = _epoch_to_datetime(last_clock)
    raw_val = str(chosen.get('lastvalue') if chosen.get('lastvalue') is not None else '').strip()
    try:
        numeric_val = float(raw_val)
    except ValueError:
        return (
            ZabbixHost.ConnectivityStatus.UNKNOWN,
            'Invalid ICMP check value',
            raw_val[:32],
            last_check_at,
        )

    if numeric_val == 1.0:
        return ZabbixHost.ConnectivityStatus.CONNECTED, 'icmpping = 1', '1', last_check_at
    if numeric_val == 0.0:
        return ZabbixHost.ConnectivityStatus.DISCONNECTED, 'icmpping = 0', '0', last_check_at

    return (
        ZabbixHost.ConnectivityStatus.UNKNOWN,
        f'Unexpected icmpping value ({raw_val[:16]})',
        raw_val[:32],
        last_check_at,
    )


def _extract_host_metadata(
    raw_host: dict,
    *,
    existing_host_pk: int | None = None,
    host_items: list[dict] | None = None,
    manual_device_type: str = '',
    gateway_lookup: dict[str, list[NetworkInventory]] | None = None,
    device_lookup: tuple[dict[int, DeviceInventory], dict[str, DeviceInventory]] | None = None,
    preferred_site_id: int | None = None,
    preferred_inventory_id: int | None = None,
) -> dict:
    """
    Normalize host status, interface metadata, host groups/tags, ICMP connectivity,
    and priority-based device classification from a Zabbix host.get item.
    """
    raw_status = str(raw_host.get('status', '0'))
    monitoring_status = (
        ZabbixHost.MonitoringStatus.DISABLED if raw_status == '1' else ZabbixHost.MonitoringStatus.ENABLED
    )

    interfaces = raw_host.get('interfaces') or []
    normalized_interfaces = []
    primary_ip = ''
    iface_avail_signals: list[str] = []
    iface_errors: list[str] = []

    for iface in interfaces:
        ip_addr = str(iface.get('ip') or '').strip()
        dns_name = str(iface.get('dns') or '').strip()
        is_main = str(iface.get('main', '0')) == '1'
        iface_avail = str(iface.get('available', '0'))
        iface_err = str(iface.get('error') or '').strip()

        normalized_interfaces.append(
            {
                'interfaceid': str(iface.get('interfaceid', '')),
                'ip': ip_addr,
                'dns': dns_name,
                'port': str(iface.get('port', '')),
                'main': is_main,
                'type': str(iface.get('type', '')),
                'available': iface_avail,
                'error': iface_err,
            }
        )
        if is_main and not primary_ip:
            primary_ip = ip_addr or dns_name
        if iface_avail in {'1', '2'}:
            iface_avail_signals.append(iface_avail)
        if iface_err:
            iface_errors.append(iface_err)

    if not primary_ip and normalized_interfaces:
        first = normalized_interfaces[0]
        primary_ip = first['ip'] or first['dns']

    host_avail = str(raw_host.get('available', '0'))
    active_avail = str(raw_host.get('active_available', '0'))
    signals = [s for s in (host_avail, active_avail, *iface_avail_signals) if s in {'1', '2'}]

    if '1' in signals:
        availability = ZabbixHost.AvailabilityStatus.AVAILABLE
    elif '2' in signals:
        availability = ZabbixHost.AvailabilityStatus.UNAVAILABLE
    else:
        availability = ZabbixHost.AvailabilityStatus.UNKNOWN

    raw_groups = raw_host.get('hostgroups') or raw_host.get('groups') or []
    group_names = sorted({str(g.get('name', '')).strip() for g in raw_groups if g.get('name')})

    seen_tags: set[tuple[str, str]] = set()
    normalized_tags: list[dict[str, str]] = []
    for raw_tag in (raw_host.get('tags') or []) + (raw_host.get('inheritedTags') or []):
        if not isinstance(raw_tag, dict):
            continue
        t_name = str(raw_tag.get('tag') or '').strip()
        t_val = str(raw_tag.get('value') or '').strip()
        if t_name and (t_name, t_val) not in seen_tags:
            seen_tags.add((t_name, t_val))
            normalized_tags.append({'tag': t_name, 'value': t_val})

    raw_inventory = raw_host.get('inventory')
    inventory_type = ''
    if isinstance(raw_inventory, dict):
        inventory_type = str(raw_inventory.get('type') or '').strip()[:120]

    ip_candidates = _extract_host_ip_candidates(primary_ip, normalized_interfaces)
    dev_inv_match = _find_device_inventory_record(
        host_pk=existing_host_pk,
        ip_candidates=ip_candidates,
        device_lookup=device_lookup,
    )
    inv_gw_match = _find_inventory_gateway_record(
        ip_candidates,
        gateway_lookup=gateway_lookup,
        preferred_site_id=preferred_site_id,
        preferred_inventory_id=preferred_inventory_id,
    )

    device_type, device_type_source = classify_zabbix_device(
        manual_device_type=manual_device_type,
        device_inventory_record=dev_inv_match,
        inventory_gateway_record=inv_gw_match,
        host_tags=normalized_tags,
        host_groups=group_names,
        zabbix_inventory_type=inventory_type,
    )

    connectivity_status, connectivity_source, icmpping_value, last_check_at = _extract_icmp_connectivity(
        monitoring_status,
        host_items,
    )

    host_error = str(raw_host.get('error') or '').strip()
    combined_error = host_error or '; '.join(dict.fromkeys(iface_errors))

    return {
        'host_code': str(raw_host.get('host') or '').strip()[:255],
        'display_name': str(raw_host.get('name') or raw_host.get('host') or '').strip()[:255],
        'primary_ip': primary_ip[:64],
        'interfaces_json': normalized_interfaces,
        'host_groups': group_names,
        'host_tags': normalized_tags,
        'zabbix_inventory_type': inventory_type,
        'device_type': device_type,
        'device_type_source': device_type_source[:64],
        'monitoring_status': monitoring_status,
        'availability': availability,
        'connectivity_status': connectivity_status,
        'connectivity_source': connectivity_source[:120],
        'icmpping_value': icmpping_value[:32],
        'last_check_at': last_check_at,
        'availability_error': combined_error,
    }


def _epoch_to_datetime(clock_value) -> datetime:
    try:
        ts = int(clock_value)
    except (TypeError, ValueError):
        return timezone.now()
    return datetime.fromtimestamp(ts, tz=dt_timezone.utc)


def _fan_out_notifications(alert: NetworkAlert, notification_type: str, active_users: list) -> None:
    """Create per-user notifications safely without duplicates."""
    if not active_users:
        return
    existing_user_ids = set(
        UserAlertNotification.objects.filter(
            alert=alert,
            notification_type=notification_type,
            user_id__in=[u.pk for u in active_users],
        ).values_list('user_id', flat=True)
    )
    objs = [
        UserAlertNotification(
            user=u,
            alert=alert,
            notification_type=notification_type,
        )
        for u in active_users
        if u.pk not in existing_user_ids
    ]
    if objs:
        UserAlertNotification.objects.bulk_create(objs)


def sync_zabbix_inventory(*, user=None, client: ZabbixClient | None = None) -> ZabbixSyncStatus:
    """
    Synchronize monitored hosts, active problems, and alert problem/recovery lifecycle
    from the Zabbix JSON-RPC server. Never generates alerts or false recoveries on API errors.
    """
    actor = user if getattr(user, 'is_authenticated', False) else None
    api_version = ''
    try:
        zbx = client or ZabbixClient()
        api_version = zbx.get_api_version()
        raw_hosts = zbx.fetch_hosts(api_version=api_version)
        raw_icmp_by_host = zbx.fetch_icmp_items()
        raw_problems, trigger_hosts_map = zbx.fetch_active_problems(limit=1000)
    except ZabbixConfigurationError as exc:
        logger.warning('Zabbix sync configuration error: %s', exc)
        return ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.CONFIG_ERROR,
            message=str(exc),
            synced_by=actor,
        )
    except ZabbixAuthenticationError as exc:
        logger.warning('Zabbix sync authentication error (API %s): %s', api_version or 'unknown', exc)
        return ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.AUTH_ERROR,
            api_version=api_version[:32],
            message=str(exc),
            synced_by=actor,
        )
    except ZabbixConnectionError as exc:
        logger.warning('Zabbix sync connection error: %s', exc)
        return ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.UNAVAILABLE,
            api_version=api_version[:32],
            message=str(exc),
            synced_by=actor,
        )
    except ZabbixAPIError as exc:
        logger.warning('Zabbix sync API error (API %s): %s', api_version or 'unknown', exc)
        return ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.API_ERROR,
            api_version=api_version[:32],
            message=str(exc),
            synced_by=actor,
        )

    now = timezone.now()
    alert_settings = AlertNotificationSettings.get_solo()
    active_users = list(User.objects.filter(is_active=True))

    existing_hosts_by_zbx_id = {
        h.zabbix_host_id: h
        for h in ZabbixHost.objects.all()
    }
    existing_mappings = {
        m.zabbix_host.zabbix_host_id: m
        for m in ZabbixHostMapping.objects.select_related('zabbix_host')
    }
    gateway_lookup = _build_inventory_gateway_lookup()
    device_lookup = _build_device_inventory_lookup()

    seen_host_ids: set[str] = set()
    host_by_zbx_id: dict[str, ZabbixHost] = {}

    for raw_host in raw_hosts:
        zbx_host_id = str(raw_host.get('hostid') or '').strip()
        if not zbx_host_id:
            continue
        seen_host_ids.add(zbx_host_id)
        mapping_obj = existing_mappings.get(zbx_host_id)
        existing_host = existing_hosts_by_zbx_id.get(zbx_host_id)
        meta = _extract_host_metadata(
            raw_host,
            existing_host_pk=existing_host.pk if existing_host else None,
            host_items=raw_icmp_by_host.get(zbx_host_id),
            manual_device_type=mapping_obj.device_type if mapping_obj else '',
            gateway_lookup=gateway_lookup,
            device_lookup=device_lookup,
            preferred_site_id=mapping_obj.site_location_id if mapping_obj else None,
            preferred_inventory_id=mapping_obj.inventory_record_id if mapping_obj else None,
        )
        host_obj, _ = ZabbixHost.objects.update_or_create(
            zabbix_host_id=zbx_host_id,
            defaults={
                **meta,
                'active_problem_count': 0,
                'latest_problem_summary': '',
                'latest_problem_severity': None,
                'latest_problem_at': None,
                'last_synced_at': now,
            },
        )
        host_by_zbx_id[zbx_host_id] = host_obj

    if seen_host_ids:
        ZabbixHost.objects.exclude(zabbix_host_id__in=seen_host_ids).delete()
    else:
        ZabbixHost.objects.all().delete()

    # Reload mappings cleanly for synced hosts
    hosts_with_mappings = {
        h.pk: h
        for h in ZabbixHost.objects.select_related(
            'inventory_mapping',
            'inventory_mapping__site_location',
            'inventory_mapping__inventory_record',
        ).filter(pk__in=[h.pk for h in host_by_zbx_id.values()])
    }

    ZabbixProblem.objects.all().delete()
    problems_by_host_pk: dict[int, list[ZabbixProblem]] = {}
    active_problem_event_ids: set[str] = {
        str(raw_prob.get('eventid') or '').strip()
        for raw_prob in raw_problems
        if str(raw_prob.get('eventid') or '').strip()
    }

    # Resolve recovered ACTIVE alerts first so an immediate subsequent outage on the same
    # router is never obscured by a prior resolved incident.
    missing_active_alerts = list(
        NetworkAlert.objects.select_related('zabbix_host')
        .filter(status=NetworkAlert.Status.ACTIVE)
        .exclude(zabbix_event_id__in=active_problem_event_ids)
    )
    if missing_active_alerts:
        try:
            recoveries = zbx.fetch_event_recoveries([a.zabbix_event_id for a in missing_active_alerts])
        except (ZabbixConnectionError, ZabbixAPIError, ZabbixAuthenticationError) as exc:
            # Never fabricate recovery events if Zabbix recovery check fails
            logger.warning('Zabbix recovery lookup failed during sync: %s', exc)
            recoveries = {}

        for alert in missing_active_alerts:
            rec_info = recoveries.get(alert.zabbix_event_id)
            if not rec_info:
                continue
            resolved_dt = _epoch_to_datetime(rec_info.get('r_clock')) if rec_info.get('r_clock') else now
            if resolved_dt < alert.detected_at:
                resolved_dt = alert.detected_at
            alert.status = NetworkAlert.Status.RESOLVED
            alert.zabbix_recovery_event_id = rec_info['r_eventid']
            alert.resolved_at = resolved_dt
            alert.downtime_seconds = max(0, int((resolved_dt - alert.detected_at).total_seconds()))
            alert.save(
                update_fields=[
                    'status',
                    'zabbix_recovery_event_id',
                    'resolved_at',
                    'downtime_seconds',
                    'updated_at',
                ]
            )
            if alert.zabbix_host is not None and alert.zabbix_host.device_type == ZabbixHost.DeviceType.ROUTER:
                _fan_out_notifications(alert, UserAlertNotification.NotificationType.RECOVERY, active_users)

    for raw_prob in raw_problems:
        event_id = str(raw_prob.get('eventid') or '').strip()
        trigger_id = str(raw_prob.get('objectid') or '').strip()
        if not event_id:
            continue

        linked_hosts = trigger_hosts_map.get(trigger_id) or []
        target_host = None
        for th in linked_hosts:
            hid = str(th.get('hostid') or '').strip()
            if hid in host_by_zbx_id:
                target_host = hosts_with_mappings.get(host_by_zbx_id[hid].pk, host_by_zbx_id[hid])
                break
        if target_host is None:
            continue

        try:
            severity = max(0, min(5, int(raw_prob.get('severity', 0))))
        except (TypeError, ValueError):
            severity = 0

        problem_name = str(raw_prob.get('name') or 'Active problem')[:500]
        occurred_at = _epoch_to_datetime(raw_prob.get('clock'))

        problem = ZabbixProblem.objects.create(
            event_id=event_id,
            zabbix_host=target_host,
            name=problem_name,
            severity=severity,
            acknowledged=str(raw_prob.get('acknowledged', '0')) == '1',
            occurred_at=occurred_at,
        )
        problems_by_host_pk.setdefault(target_host.pk, []).append(problem)

        if is_relevant_network_alert(
            problem_name,
            severity,
            target_host,
            critical_min_severity=alert_settings.critical_min_severity,
        ):
            site_loc, inv_rec = _resolve_router_alert_context(
                target_host,
                gateway_lookup=gateway_lookup,
                device_lookup=device_lookup,
            )

            category = classify_alert_category(
                problem_name,
                severity,
                target_host,
                critical_min_severity=alert_settings.critical_min_severity,
            )

            # Key each incident strictly by unique Zabbix event_id to prevent duplicates
            # while keeping every router and incident independent.
            alert = NetworkAlert.objects.filter(zabbix_event_id=event_id).first()
            if alert is None:
                alert = NetworkAlert.objects.create(
                    zabbix_event_id=event_id,
                    zabbix_host=target_host,
                    device_name=target_host.display_name,
                    host_code=target_host.host_code,
                    ip_address=target_host.primary_ip,
                    site_location=site_loc,
                    inventory_record=inv_rec,
                    problem_description=problem_name,
                    severity=severity,
                    alert_category=category,
                    status=NetworkAlert.Status.ACTIVE,
                    detected_at=occurred_at,
                )
                _fan_out_notifications(alert, UserAlertNotification.NotificationType.PROBLEM, active_users)
            else:
                # Sync inventory mapping if newly mapped after initial alert detection
                updated_fields = []
                if alert.zabbix_host_id != target_host.pk:
                    alert.zabbix_host = target_host
                    updated_fields.append('zabbix_host')
                if alert.site_location_id is None and site_loc is not None:
                    alert.site_location = site_loc
                    updated_fields.append('site_location')
                if alert.inventory_record_id is None and inv_rec is not None:
                    alert.inventory_record = inv_rec
                    updated_fields.append('inventory_record')
                if updated_fields:
                    alert.save(update_fields=updated_fields)

                # Ensure any active user without a notification yet for this newly classified router receives it once
                if alert.status == NetworkAlert.Status.ACTIVE and active_users:
                    existing_user_ids = set(
                        UserAlertNotification.objects.filter(
                            alert=alert,
                            notification_type=UserAlertNotification.NotificationType.PROBLEM,
                        ).values_list('user_id', flat=True)
                    )
                    missing_users = [u for u in active_users if u.pk not in existing_user_ids]
                    if missing_users:
                        _fan_out_notifications(alert, UserAlertNotification.NotificationType.PROBLEM, missing_users)

    for host_obj in host_by_zbx_id.values():
        host_problems = problems_by_host_pk.get(host_obj.pk, [])
        if host_problems:
            host_problems.sort(key=lambda p: (p.occurred_at, p.severity), reverse=True)
            latest = host_problems[0]
            host_obj.active_problem_count = len(host_problems)
            host_obj.latest_problem_summary = latest.name
            host_obj.latest_problem_severity = latest.severity
            host_obj.latest_problem_at = latest.occurred_at
            host_obj.save(
                update_fields=[
                    'active_problem_count',
                    'latest_problem_summary',
                    'latest_problem_severity',
                    'latest_problem_at',
                ]
            )

    eligible_hosts = [
        h
        for h in host_by_zbx_id.values()
        if h.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED
    ]
    total_hosts = len(eligible_hosts)
    connected_hosts = sum(
        1
        for h in eligible_hosts
        if h.connectivity_status == ZabbixHost.ConnectivityStatus.CONNECTED
    )
    disconnected_hosts = sum(
        1
        for h in eligible_hosts
        if h.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED
    )
    problem_count = sum(len(host_probs) for host_probs in problems_by_host_pk.values())

    return ZabbixSyncStatus.objects.create(
        status=ZabbixSyncStatus.Status.CONNECTED,
        api_version=api_version[:32],
        message=(
            f'Synchronized {total_hosts} monitored device(s) '
            f'({connected_hosts} connected, {disconnected_hosts} disconnected) '
            f'and {problem_count} active problem(s).'
        ),
        total_hosts=total_hosts,
        available_hosts=connected_hosts,
        unavailable_hosts=disconnected_hosts,
        problem_count=problem_count,
        synced_by=actor,
    )


def ensure_periodic_zabbix_sync(user=None) -> ZabbixSyncStatus | None:
    """
    Cooldown-protected backend synchronization entry point used when portal clients poll
    for notifications. Prevents multiple tabs/users from flooding the Zabbix API.
    """
    if not (settings.ZABBIX_API_URL and settings.ZABBIX_API_TOKEN):
        return None

    alert_settings = AlertNotificationSettings.get_solo()
    if not alert_settings.auto_poll_enabled:
        return None

    latest = ZabbixSyncStatus.objects.first()
    if latest is not None:
        elapsed = (timezone.now() - latest.synced_at).total_seconds()
        if elapsed < alert_settings.poll_interval_seconds:
            return None

    if not _ZABBIX_SYNC_LOCK.acquire(blocking=False):
        return None
    try:
        latest_after_lock = ZabbixSyncStatus.objects.first()
        if latest_after_lock is not None:
            elapsed = (timezone.now() - latest_after_lock.synced_at).total_seconds()
            if elapsed < alert_settings.poll_interval_seconds:
                return None
        return sync_zabbix_inventory(user=user)
    finally:
        _ZABBIX_SYNC_LOCK.release()


def acknowledge_network_alert(alert: NetworkAlert, user, note: str = '') -> NetworkAlert:
    """
    Record acknowledgement of a NetworkAlert without resolving/closing the Zabbix problem.
    """
    if not alert.is_acknowledged:
        alert.is_acknowledged = True
        alert.acknowledged_by = user
        alert.acknowledged_at = timezone.now()
    if note:
        alert.acknowledgement_note = note.strip()[:255]
    alert.save(update_fields=['is_acknowledged', 'acknowledged_by', 'acknowledged_at', 'acknowledgement_note', 'updated_at'])
    return alert


def serialize_notification_item(notif: UserAlertNotification, *, can_acknowledge: bool = False) -> dict:
    """Serialize a UserAlertNotification safely for router alert popups and Notification Center."""
    alert = notif.alert
    site = alert.site_location
    inv = alert.inventory_record
    is_recovery = notif.notification_type == UserAlertNotification.NotificationType.RECOVERY

    if is_recovery:
        tone = 'recovery'
    elif alert.alert_category == NetworkAlert.Category.CRITICAL:
        tone = 'critical'
    else:
        tone = 'warning'

    return {
        'notification_id': str(notif.pk),
        'alert_id': str(alert.pk),
        'notification_type': notif.notification_type,
        'connectivity_label': 'Connected' if is_recovery else 'Disconnected',
        'tone': tone,
        'severity': alert.get_severity_display(),
        'severity_code': alert.severity,
        'device_name': alert.device_name,
        'circuit_id': inv.connection_name if inv else None,
        'ip_address': alert.ip_address or '—',
        'division': site.division if site else 'Unmapped',
        'area_office': site.area_office if site else 'Unmapped',
        'district': site.district if site else 'Unmapped',
        'site_name': site.site_name if site else 'Unmapped Site',
        'has_site_mapping': site is not None,
        'problem_description': alert.problem_description,
        'detected_at': timezone.localtime(alert.detected_at).strftime('%Y-%m-%d %H:%M:%S'),
        'resolved_at': timezone.localtime(alert.resolved_at).strftime('%Y-%m-%d %H:%M:%S') if alert.resolved_at else None,
        'downtime_display': alert.downtime_display,
        'status': alert.get_status_display(),
        'status_code': alert.status,
        'is_acknowledged': alert.is_acknowledged,
        'acknowledged_by': alert.acknowledged_by.username if alert.acknowledged_by_id else None,
        'is_read': notif.is_read,
        'can_acknowledge': can_acknowledge and alert.status == NetworkAlert.Status.ACTIVE and not alert.is_acknowledged,
        'detail_url': reverse('monitoring:alert_detail', args=[alert.pk]),
        'acknowledge_url': reverse('monitoring:alert_acknowledge', args=[alert.pk]),
        'read_url': reverse('monitoring:notification_read', args=[notif.pk]),
    }


POPUP_BATCH_LIMIT = 4
NOTIFICATION_CENTER_FEED_LIMIT = 30
DEFAULT_POPUP_MAX_AGE_MINUTES = 60


def _get_popup_max_age_minutes() -> int:
    raw = getattr(settings, 'ALERT_POPUP_MAX_AGE_MINUTES', DEFAULT_POPUP_MAX_AGE_MINUTES)
    try:
        return max(5, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_POPUP_MAX_AGE_MINUTES


def _sanitize_sync_error_message(message: str) -> str:
    clean = (message or '').strip()
    token = getattr(settings, 'ZABBIX_API_TOKEN', '') or ''
    if token and token in clean:
        clean = clean.replace(token, '[REDACTED]')
    return clean[:240]


def expire_stale_and_orphaned_popups(
    *,
    user=None,
    max_age_minutes: int | None = None,
    now: datetime | None = None,
) -> int:
    """
    Expire only the transient popup_delivered flag for notifications that are either older
    than the popup freshness threshold or attached to deleted/non-router hosts.
    Never deletes records or alters is_read / Alert History state.
    """
    age_mins = _get_popup_max_age_minutes() if max_age_minutes is None else max(1, int(max_age_minutes))
    reference_now = now or timezone.now()
    cutoff = reference_now - timedelta(minutes=age_mins)

    qs = UserAlertNotification.objects.filter(popup_delivered=False).select_related('alert', 'alert__zabbix_host')
    if user is not None:
        qs = qs.filter(user=user)

    expire_pks = []
    for notif in qs:
        alert = notif.alert
        host = alert.zabbix_host if alert is not None else None
        is_stale = notif.created_at < cutoff
        is_orphan_or_non_router = (
            alert is None
            or host is None
            or host.device_type != ZabbixHost.DeviceType.ROUTER
        )
        if is_stale or is_orphan_or_non_router:
            expire_pks.append(notif.pk)

    if not expire_pks:
        return 0
    return UserAlertNotification.objects.filter(pk__in=expire_pks, popup_delivered=False).update(popup_delivered=True)


def expire_user_backlog_on_popup_reenable(user, *, grace_seconds: int = 300) -> int:
    """
    When a user re-enables popup notifications, expire older undelivered popup backlog
    while preserving is_read and leaving brand-new alerts eligible.
    """
    cutoff = timezone.now() - timedelta(seconds=max(0, int(grace_seconds)))
    stale_pks = list(
        UserAlertNotification.objects.filter(
            user=user,
            popup_delivered=False,
            created_at__lt=cutoff,
        ).values_list('pk', flat=True)
    )
    if not stale_pks:
        return 0
    return UserAlertNotification.objects.filter(pk__in=stale_pks, popup_delivered=False).update(popup_delivered=True)


def get_user_notifications_payload(
    user,
    *,
    trigger_sync: bool = False,
    active_popup_ids: list | None = None,
) -> dict:
    """
    Return unread count, up to 30 recent router notifications, and up to 4 FIFO undelivered
    popup events for the given user, along with sanitized sync status metadata.
    """
    if trigger_sync:
        ensure_periodic_zabbix_sync(user=user)

    expire_stale_and_orphaned_popups(user=user)

    pref = NotificationPreference.for_user(user)
    alert_settings = AlertNotificationSettings.get_solo()
    can_ack = user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER)

    base_qs = (
        UserAlertNotification.objects.select_related(
            'alert',
            'alert__zabbix_host',
            'alert__site_location',
            'alert__inventory_record',
            'alert__acknowledged_by',
        )
        .filter(
            user=user,
            alert__zabbix_host__device_type=ZabbixHost.DeviceType.ROUTER,
        )
    )

    unread_count = base_qs.filter(is_read=False).count()
    recent = [
        serialize_notification_item(n, can_acknowledge=can_ack)
        for n in base_qs[:NOTIFICATION_CENTER_FEED_LIMIT]
    ]

    clean_active_pks = []
    if active_popup_ids:
        seen_pks = set()
        for raw_id in active_popup_ids[:20]:
            parsed_id = parse_pk(raw_id)
            if parsed_id is not None and parsed_id not in seen_pks:
                seen_pks.add(parsed_id)
                clean_active_pks.append(parsed_id)

    new_popups: list[dict] = []
    pending_popup_count = 0
    overflow_popup_count = 0
    if pref.popup_enabled:
        pending_qs = base_qs.filter(popup_delivered=False).order_by('created_at', 'pk')
        pending_popup_count = pending_qs.count()
        eligible_qs = pending_qs.exclude(pk__in=clean_active_pks) if clean_active_pks else pending_qs
        eligible_count = eligible_qs.count() if clean_active_pks else pending_popup_count
        undelivered = list(eligible_qs[:POPUP_BATCH_LIMIT])
        if undelivered:
            # Leave popup_delivered=False until the browser confirms rendering/interaction via POST
            new_popups = [serialize_notification_item(n, can_acknowledge=can_ack) for n in undelivered]
        overflow_popup_count = max(0, eligible_count - len(undelivered))

    latest_sync = ZabbixSyncStatus.objects.order_by('-synced_at', '-pk').first()
    sync_error_message = ''
    if latest_sync and latest_sync.status != ZabbixSyncStatus.Status.CONNECTED:
        sync_error_message = _sanitize_sync_error_message(latest_sync.message)

    return {
        'unread_count': unread_count,
        'recent': recent,
        'new_popups': new_popups,
        'pending_popup_count': pending_popup_count,
        'overflow_popup_count': overflow_popup_count,
        'poll_interval_seconds': alert_settings.poll_interval_seconds,
        'popup_ack_url': reverse('monitoring:notification_popup_delivered'),
        'sound_enabled': pref.sound_enabled,
        'popup_enabled': pref.popup_enabled,
        'server_status': latest_sync.get_status_display() if latest_sync else 'Not Synced',
        'server_status_code': latest_sync.status if latest_sync else 'UNKNOWN',
        'sync_error_message': sync_error_message,
        'last_synced_at': timezone.localtime(latest_sync.synced_at).strftime('%Y-%m-%d %H:%M:%S') if latest_sync else None,
    }


def mark_popups_delivered(user, notification_ids: list) -> int:
    """Confirm popup delivery for the authenticated user's router notifications."""
    clean_ids = []
    for raw_id in notification_ids:
        parsed_id = parse_pk(raw_id)
        if parsed_id is not None:
            clean_ids.append(parsed_id)
    if not clean_ids:
        return 0
    matching_pks = list(
        UserAlertNotification.objects.filter(
            user=user,
            pk__in=clean_ids,
            alert__zabbix_host__device_type=ZabbixHost.DeviceType.ROUTER,
            popup_delivered=False,
        ).values_list('pk', flat=True)
    )
    if not matching_pks:
        return 0
    return UserAlertNotification.objects.filter(pk__in=matching_pks).update(popup_delivered=True)


def filter_network_alerts(
    *,
    query: str = '',
    division: str = '',
    area_office: str = '',
    district: str = '',
    site_id: str = '',
    device: str = '',
    severity: str = '',
    status_filter: str = '',
    date_from: str = '',
    date_to: str = '',
) -> QuerySet:
    """Filter persistent NetworkAlert history records safely using Django ORM."""
    queryset = NetworkAlert.objects.select_related(
        'zabbix_host',
        'site_location',
        'inventory_record',
        'acknowledged_by',
    ).all()

    clean_q = (query or '').strip()
    if clean_q:
        queryset = queryset.filter(
            Q(device_name__icontains=clean_q)
            | Q(host_code__icontains=clean_q)
            | Q(ip_address__icontains=clean_q)
            | Q(problem_description__icontains=clean_q)
            | Q(site_location__site_name__icontains=clean_q)
            | Q(site_location__division__icontains=clean_q)
            | Q(site_location__district__icontains=clean_q)
        )

    if division.strip():
        queryset = queryset.filter(site_location__division=division.strip())
    if area_office.strip():
        queryset = queryset.filter(site_location__area_office=area_office.strip())
    if district.strip():
        queryset = queryset.filter(site_location__district=district.strip())
    if site_id.strip():
        site_pk = parse_pk(site_id)
        if site_pk is not None:
            queryset = queryset.filter(site_location_id=site_pk)
    if device.strip():
        queryset = queryset.filter(
            Q(device_name__icontains=device.strip()) | Q(host_code__icontains=device.strip())
        )
    if severity.strip():
        try:
            queryset = queryset.filter(severity=int(severity.strip()))
        except ValueError:
            pass

    clean_status = (status_filter or '').strip().lower()
    if clean_status == 'active':
        queryset = queryset.filter(status=NetworkAlert.Status.ACTIVE)
    elif clean_status == 'resolved':
        queryset = queryset.filter(status=NetworkAlert.Status.RESOLVED)
    elif clean_status == 'acknowledged':
        queryset = queryset.filter(is_acknowledged=True)
    elif clean_status == 'unacknowledged':
        queryset = queryset.filter(is_acknowledged=False)

    tz = timezone.get_current_timezone()
    if date_from.strip():
        try:
            start_dt = datetime.strptime(date_from.strip(), '%Y-%m-%d')
            queryset = queryset.filter(detected_at__gte=timezone.make_aware(datetime.combine(start_dt.date(), dt_time.min), tz))
        except ValueError:
            pass
    if date_to.strip():
        try:
            end_dt = datetime.strptime(date_to.strip(), '%Y-%m-%d')
            queryset = queryset.filter(detected_at__lte=timezone.make_aware(datetime.combine(end_dt.date(), dt_time.max), tz))
        except ValueError:
            pass

    return queryset.order_by('-detected_at', '-severity')


def filter_monitored_hosts(
    *,
    query: str = '',
    division: str = '',
    area_office: str = '',
    district: str = '',
    site_id: str = '',
    device_type: str = '',
    connectivity: str = '',
    problem_severity: str = '',
    monitoring_status: str = 'ENABLED',
    availability: str = '',
    mapping_status: str = '',
) -> QuerySet:
    """Filter cached ZabbixHost records by keyword, device type, ICMP connectivity, severity, or site hierarchy."""
    queryset = ZabbixHost.objects.select_related(
        'inventory_mapping',
        'inventory_mapping__site_location',
        'inventory_mapping__inventory_record',
    ).all()

    clean_mon = (monitoring_status or '').strip().upper()
    if clean_mon in ZabbixHost.MonitoringStatus.values:
        queryset = queryset.filter(monitoring_status=clean_mon)

    clean_q = (query or '').strip()
    if clean_q:
        queryset = queryset.filter(
            Q(display_name__icontains=clean_q)
            | Q(host_code__icontains=clean_q)
            | Q(primary_ip__icontains=clean_q)
            | Q(latest_problem_summary__icontains=clean_q)
            | Q(inventory_mapping__site_location__site_name__icontains=clean_q)
            | Q(inventory_mapping__site_location__division__icontains=clean_q)
            | Q(inventory_mapping__site_location__area_office__icontains=clean_q)
            | Q(inventory_mapping__site_location__district__icontains=clean_q)
        )

    if division.strip():
        queryset = queryset.filter(inventory_mapping__site_location__division=division.strip())
    if area_office.strip():
        queryset = queryset.filter(inventory_mapping__site_location__area_office=area_office.strip())
    if district.strip():
        queryset = queryset.filter(inventory_mapping__site_location__district=district.strip())
    if site_id.strip():
        site_pk = parse_pk(site_id)
        if site_pk is not None:
            queryset = queryset.filter(inventory_mapping__site_location_id=site_pk)
    if device_type in ZabbixHost.DeviceType.values:
        queryset = queryset.filter(device_type=device_type)
    if connectivity in ZabbixHost.ConnectivityStatus.values:
        queryset = queryset.filter(connectivity_status=connectivity)
    if availability in ZabbixHost.AvailabilityStatus.values:
        queryset = queryset.filter(availability=availability)

    clean_sev = (problem_severity or '').strip().lower()
    if clean_sev == 'active':
        queryset = queryset.filter(active_problem_count__gt=0)
    elif clean_sev == 'none':
        queryset = queryset.filter(active_problem_count=0)
    elif clean_sev.isdigit():
        matching_host_ids = list(
            ZabbixProblem.objects.filter(severity=int(clean_sev)).values_list('zabbix_host_id', flat=True)
        )
        queryset = queryset.filter(pk__in=matching_host_ids)

    if mapping_status == 'mapped':
        queryset = queryset.filter(inventory_mapping__site_location__isnull=False)
    elif mapping_status == 'unmapped':
        queryset = queryset.filter(
            Q(inventory_mapping__isnull=True) | Q(inventory_mapping__site_location__isnull=True)
        )

    return queryset.order_by('-active_problem_count', '-latest_problem_severity', 'display_name')


def get_monitoring_dashboard_summary() -> dict:
    """
    Compute deduplicated server-side aggregations across registered DeviceInventory assets
    and synced ZabbixHost records, keeping registered device totals separate from Zabbix
    connectivity status so unmonitored devices (such as unmanaged switches) are never
    misclassified as disconnected.
    """
    latest_sync = ZabbixSyncStatus.objects.first()
    last_successful_sync = ZabbixSyncStatus.objects.filter(
        status=ZabbixSyncStatus.Status.CONNECTED
    ).first()

    all_hosts = list(
        ZabbixHost.objects.select_related(
            'inventory_mapping',
            'inventory_mapping__site_location',
            'registered_device',
        ).all()
    )
    enabled_hosts = [h for h in all_hosts if h.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED]
    disabled_hosts = len(all_hosts) - len(enabled_hosts)
    total_monitored_devices = len(enabled_hosts)

    connected_hosts = sum(1 for h in enabled_hosts if h.connectivity_status == ZabbixHost.ConnectivityStatus.CONNECTED)
    disconnected_hosts = sum(1 for h in enabled_hosts if h.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED)
    unknown_connectivity_hosts = sum(1 for h in enabled_hosts if h.connectivity_status == ZabbixHost.ConnectivityStatus.UNKNOWN)
    known_connectivity_total = connected_hosts + disconnected_hosts

    # Map ZabbixHosts by pk and normalized IP for deduplicated linking with DeviceInventory
    hosts_by_pk = {h.pk: h for h in all_hosts}
    unlinked_hosts_by_ip: dict[str, ZabbixHost] = {}
    for h in all_hosts:
        if getattr(h, 'registered_device', None) is not None:
            continue
        for ip_str in _extract_host_ip_candidates(h.primary_ip, h.interfaces_json):
            if ip_str not in unlinked_hosts_by_ip:
                unlinked_hosts_by_ip[ip_str] = h

    registered_devices = list(
        DeviceInventory.objects.select_related(
            'site_location',
            'inventory_record',
            'zabbix_host',
        ).order_by('device_type', 'device_name')
    )
    registered_total_devices = len(registered_devices)

    # Device Type Connectivity Breakdown covers registered DeviceInventory records ONLY:
    #   Connected + Disconnected + Not Monitored == Total Registered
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

    claimed_unlinked_host_pks: set[int] = set()
    for dev in registered_devices:
        linked_host = hosts_by_pk.get(dev.zabbix_host_id) if dev.zabbix_host_id else None
        if linked_host is None and not getattr(dev, 'is_unmanaged', False) and dev.ip_address:
            norm_ip = _normalize_ip(dev.ip_address)
            if norm_ip:
                candidate_host = unlinked_hosts_by_ip.get(norm_ip)
                if candidate_host is not None and candidate_host.pk not in claimed_unlinked_host_pks:
                    linked_host = candidate_host
                    claimed_unlinked_host_pks.add(candidate_host.pk)

        dev.linked_host = linked_host
        row = breakdown_map[dev.device_type]
        row['total_registered'] += 1

        if linked_host is not None and linked_host.monitoring_status == ZabbixHost.MonitoringStatus.ENABLED:
            if linked_host.connectivity_status == ZabbixHost.ConnectivityStatus.CONNECTED:
                row['connected'] += 1
                dev.monitoring_badge = ('Connected', 'success')
            elif linked_host.connectivity_status == ZabbixHost.ConnectivityStatus.DISCONNECTED:
                row['disconnected'] += 1
                dev.monitoring_badge = ('Disconnected', 'danger')
            else:
                row['not_monitored'] += 1
                dev.monitoring_badge = ('Not Monitored (No ICMP Data)', 'secondary')
        elif linked_host is not None:
            row['not_monitored'] += 1
            dev.monitoring_badge = ('Not Monitored (Disabled in Zabbix)', 'dark')
        else:
            row['not_monitored'] += 1
            if getattr(dev, 'is_unmanaged', False):
                dev.monitoring_badge = ('Unmanaged / Not Monitored', 'light border text-dark')
            else:
                dev.monitoring_badge = ('Not Monitored', 'light border text-dark')

    # Zabbix-only host counts (used for unclassified Zabbix host indicator only)
    zabbix_type_counts = {code: 0 for code, _ in ZabbixHost.DeviceType.choices}
    for host in enabled_hosts:
        dtype = host.device_type if host.device_type in zabbix_type_counts else ZabbixHost.DeviceType.OTHER
        zabbix_type_counts[dtype] += 1

    # Registered Device Summary totals strictly across DeviceInventory records (managed + unmanaged)
    registered_type_counts = {
        code: breakdown_map[code]['total_registered']
        for code, _ in DeviceInventory.DeviceType.choices
    }

    device_type_breakdown = [breakdown_map[code] for code, _ in DeviceInventory.DeviceType.choices]
    registered_connected_total = sum(r['connected'] for r in device_type_breakdown)
    registered_disconnected_total = sum(r['disconnected'] for r in device_type_breakdown)
    registered_not_monitored_total = sum(r['not_monitored'] for r in device_type_breakdown)

    active_problems = list(
        ZabbixProblem.objects.select_related(
            'zabbix_host',
            'zabbix_host__inventory_mapping__site_location',
        ).order_by('-severity', '-occurred_at')
    )
    problem_count = len(active_problems)
    if active_problems:
        alert_map = dict(
            NetworkAlert.objects.filter(
                zabbix_event_id__in=[p.event_id for p in active_problems]
            ).values_list('zabbix_event_id', 'pk')
        )
        for prob in active_problems:
            prob.portal_alert_id = alert_map.get(prob.event_id)

    is_stale_data = latest_sync is not None and latest_sync.status != ZabbixSyncStatus.Status.CONNECTED

    zabbix_frontend_url, zabbix_frontend_error = validate_zabbix_frontend_url(
        getattr(settings, 'ZABBIX_FRONTEND_URL', '')
    )

    return {
        'is_configured': bool(settings.ZABBIX_API_URL and settings.ZABBIX_API_TOKEN),
        'zabbix_frontend_url': zabbix_frontend_url,
        'zabbix_frontend_error': zabbix_frontend_error,
        'latest_sync': latest_sync,
        'last_successful_sync': last_successful_sync,
        'is_stale_data': is_stale_data,
        'registered_total_devices': registered_total_devices,
        'registered_devices': registered_devices,
        'total_monitored_devices': total_monitored_devices,
        'total_hosts': total_monitored_devices,
        'total_zabbix_hosts': total_monitored_devices + disabled_hosts,
        'disabled_hosts': disabled_hosts,
        'connected_hosts': connected_hosts,
        'disconnected_hosts': disconnected_hosts,
        'unknown_connectivity_hosts': unknown_connectivity_hosts,
        'known_connectivity_total': known_connectivity_total,
        # Keep compatibility aliases consistent with ICMP connectivity counts
        'available_hosts': connected_hosts,
        'unavailable_hosts': disconnected_hosts,
        'unknown_hosts': unknown_connectivity_hosts,
        'device_type_counts': registered_type_counts,
        'zabbix_type_counts': zabbix_type_counts,
        'device_type_breakdown': device_type_breakdown,
        'registered_connected_total': registered_connected_total,
        'registered_disconnected_total': registered_disconnected_total,
        'registered_not_monitored_total': registered_not_monitored_total,
        'problem_count': problem_count,
        'active_problems': active_problems,
        'latest_problems': active_problems[:50],
    }
