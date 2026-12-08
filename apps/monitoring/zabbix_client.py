import logging
from urllib.parse import urlparse, urlunparse

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class ZabbixClientError(Exception):
    """Base exception for Zabbix JSON-RPC client failures."""


class ZabbixConfigurationError(ZabbixClientError):
    """Raised when ZABBIX_API_URL or ZABBIX_API_TOKEN is missing or malformed."""


class ZabbixAuthenticationError(ZabbixClientError):
    """Raised when Zabbix rejects the API token or lacks permissions."""


class ZabbixConnectionError(ZabbixClientError):
    """Raised on network connection errors, DNS failures, or timeouts."""


class ZabbixAPIError(ZabbixClientError):
    """Raised on malformed responses or unexpected JSON-RPC errors."""


def validate_zabbix_url(raw_url: str) -> str:
    """Validate and normalize ZABBIX_API_URL to an HTTP/HTTPS JSON-RPC endpoint."""
    url = (raw_url or '').strip()
    if not url:
        raise ZabbixConfigurationError('Zabbix API URL is not configured in environment variables.')
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        raise ZabbixConfigurationError('Zabbix API URL must be a valid http:// or https:// endpoint.')

    path = parsed.path or ''
    if path.endswith('/zabbix.php') or path.endswith('/index.php'):
        base_dir = path.rsplit('/', 1)[0]
        return urlunparse((parsed.scheme, parsed.netloc, f'{base_dir}/api_jsonrpc.php', '', '', ''))
    if path.endswith('/zabbix') or path.endswith('/zabbix/'):
        return urlunparse((parsed.scheme, parsed.netloc, f"{path.rstrip('/')}/api_jsonrpc.php", '', '', ''))
    return url


def validate_zabbix_frontend_url(raw_url: str) -> tuple[str | None, str | None]:
    """
    Validate an optional Zabbix web frontend URL from server configuration.
    Accepts only http:// or https:// URLs with a valid host and returns (url, error_message).
    """
    url = (raw_url or '').strip()
    if not url:
        return None, None
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        return None, 'Configured Zabbix frontend URL is invalid. Use a valid http:// or https:// address in server settings.'
    return url, None


class ZabbixClient:
    """
    Server-side JSON-RPC client for Zabbix API communication.
    Reads URL, token, timeout, and TLS verification settings strictly from Django settings/env.
    """

    def __init__(
        self,
        *,
        api_url: str | None = None,
        api_token: str | None = None,
        timeout: int | None = None,
        verify_ssl: bool | None = None,
        session: requests.Session | None = None,
    ):
        self.api_url = validate_zabbix_url(settings.ZABBIX_API_URL if api_url is None else api_url)
        self._api_token = (settings.ZABBIX_API_TOKEN if api_token is None else api_token).strip()
        if not self._api_token:
            raise ZabbixConfigurationError('Zabbix API token is not configured in environment variables.')

        configured_timeout = settings.ZABBIX_REQUEST_TIMEOUT if timeout is None else timeout
        self.timeout = max(1, int(configured_timeout))
        self.verify_ssl = settings.ZABBIX_VERIFY_SSL if verify_ssl is None else bool(verify_ssl)
        self._session = session or requests.Session()
        self._request_id = 0
        self._api_version_tuple: tuple[int, int] | None = None
        self._auth_mode: str = 'bearer'

    @staticmethod
    def _parse_version_tuple(version_str: str) -> tuple[int, int] | None:
        if not version_str:
            return None
        parts = str(version_str).strip().split('.')
        try:
            return (int(parts[0]), int(parts[1]))
        except (IndexError, ValueError):
            return None

    def _supports_legacy_json_auth(self) -> bool:
        """
        Zabbix 6.0-6.2 (and Apache/CGI setups where Authorization headers are stripped)
        use JSON-RPC body `"auth"`. Zabbix 7.0+ removed `"auth"` in favor of Bearer only.
        """
        return self._api_version_tuple is None or self._api_version_tuple < (7, 0)

    def _sanitize_message(self, text: str) -> str:
        """Guarantee API tokens never appear in any error message or log."""
        if not text:
            return ''
        if self._api_token and self._api_token in text:
            return text.replace(self._api_token, '[REDACTED]')
        return text

    def _execute_rpc(
        self,
        method: str,
        params: dict | list | None = None,
        *,
        auth_mode: str | None = None,
    ):
        self._request_id += 1
        payload: dict = {
            'jsonrpc': '2.0',
            'method': method,
            'params': params if params is not None else {},
            'id': self._request_id,
        }
        headers = {'Content-Type': 'application/json-rpc'}
        if auth_mode == 'bearer':
            headers['Authorization'] = f'Bearer {self._api_token}'
        elif auth_mode == 'json_rpc_auth':
            payload['auth'] = self._api_token

        try:
            response = self._session.post(
                self.api_url,
                json=payload,
                headers=headers,
                timeout=self.timeout,
                verify=self.verify_ssl,
            )
        except requests.Timeout as exc:
            raise ZabbixConnectionError(
                f'Zabbix API request timed out after {self.timeout} second(s).'
            ) from exc
        except requests.RequestException as exc:
            raise ZabbixConnectionError(
                f'Unable to connect to Zabbix server: {self._sanitize_message(str(exc))}'
            ) from exc

        if response.status_code in {401, 403}:
            raise ZabbixAuthenticationError(
                f'Zabbix authentication failed (HTTP {response.status_code} authorization rejected). Check the API token.'
            )
        if response.status_code >= 400:
            raise ZabbixAPIError(
                f'Zabbix API endpoint returned HTTP {response.status_code}.'
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise ZabbixAPIError('Received invalid JSON response from Zabbix server.') from exc

        if not isinstance(body, dict):
            raise ZabbixAPIError('Unexpected response format from Zabbix API.')

        if 'error' in body and body['error']:
            err = body['error']
            err_msg = self._sanitize_message(str(err.get('message', 'Unknown error')))
            err_data = self._sanitize_message(str(err.get('data', '')))
            combined = f'{err_msg} {err_data}'.strip()
            lowered = combined.lower()
            if any(
                kw in lowered
                for kw in ('not authorized', 'session terminated', 're-login', 'token', 'permission', 'no permissions')
            ):
                raise ZabbixAuthenticationError(
                    f'Zabbix authentication or permission error: {combined}'
                )
            raise ZabbixAPIError(f'Zabbix API error: {combined}')

        if 'result' not in body:
            raise ZabbixAPIError('Zabbix API response did not include a result field.')

        return body['result']

    def _call(self, method: str, params: dict | list | None = None, *, authenticated: bool = True):
        if not authenticated:
            return self._execute_rpc(method, params, auth_mode=None)

        try:
            return self._execute_rpc(method, params, auth_mode=self._auth_mode)
        except ZabbixAuthenticationError as bearer_exc:
            # Zabbix 6.0 (or Apache without Authorization header forwarding) returns
            # "Not authorized." for Authorization: Bearer; fall back once to JSON-RPC "auth"
            # when API version is < 7.0 (or unknown).
            if self._auth_mode == 'bearer' and self._supports_legacy_json_auth():
                try:
                    result = self._execute_rpc(method, params, auth_mode='json_rpc_auth')
                    self._auth_mode = 'json_rpc_auth'
                    logger.info(
                        'Zabbix endpoint at %s authenticated via JSON-RPC auth parameter fallback.',
                        self.api_url,
                    )
                    return result
                except ZabbixClientError:
                    raise bearer_exc
            raise

    def get_api_version(self) -> str:
        """Retrieve Zabbix API version (unauthenticated RPC call per Zabbix spec)."""
        version = str(self._call('apiinfo.version', {}, authenticated=False))
        parsed = self._parse_version_tuple(version)
        if parsed is not None:
            self._api_version_tuple = parsed
        return version

    def fetch_hosts(self, api_version: str = '') -> list[dict]:
        """Retrieve monitored hosts with interfaces and host groups."""
        if api_version and self._api_version_tuple is None:
            self._api_version_tuple = self._parse_version_tuple(api_version)

        # Zabbix 6.2+ uses selectHostGroups; older 6.0 uses selectGroups
        use_select_groups = False
        major_minor = self._parse_version_tuple(api_version) if api_version else self._api_version_tuple
        if major_minor is not None and major_minor < (6, 2):
            use_select_groups = True

        group_param = 'selectGroups' if use_select_groups else 'selectHostGroups'
        params = {
            'output': ['hostid', 'host', 'name', 'status', 'available', 'active_available', 'error'],
            'selectInterfaces': ['interfaceid', 'ip', 'dns', 'port', 'main', 'type', 'available', 'error'],
            group_param: ['groupid', 'name'],
            'selectTags': ['tag', 'value'],
            'selectInheritedTags': ['tag', 'value'],
            'selectInventory': ['type'],
        }
        result = self._call('host.get', params, authenticated=True)
        return result if isinstance(result, list) else []

    def fetch_icmp_items(self) -> dict[str, list[dict]]:
        """
        Retrieve ICMP ping items (`icmpping*`) across monitored hosts so actual
        network reachability is evaluated independently of interface availability.
        """
        items = self._call(
            'item.get',
            {
                'output': [
                    'itemid',
                    'hostid',
                    'name',
                    'key_',
                    'status',
                    'state',
                    'lastvalue',
                    'lastclock',
                    'error',
                ],
                'search': {'key_': 'icmpping'},
                'startSearch': True,
            },
            authenticated=True,
        )
        grouped: dict[str, list[dict]] = {}
        if not isinstance(items, list):
            return grouped
        for item in items:
            hid = str(item.get('hostid') or '').strip()
            if hid:
                grouped.setdefault(hid, []).append(item)
        return grouped

    def fetch_active_problems(self, limit: int = 1000) -> tuple[list[dict], dict[str, list[dict]]]:
        """
        Retrieve latest active problems and resolve their associated trigger hosts.
        Returns (problems_list, trigger_hosts_map).
        """
        problems = self._call(
            'problem.get',
            {
                'output': ['eventid', 'objectid', 'name', 'severity', 'clock', 'acknowledged'],
                'source': 0,
                'object': 0,
                'recent': False,
                'sortfield': ['eventid'],
                'sortorder': 'DESC',
                'limit': limit,
            },
            authenticated=True,
        )
        if not isinstance(problems, list) or not problems:
            return [], {}

        trigger_ids = list({str(p['objectid']) for p in problems if p.get('objectid')})
        trigger_hosts_map: dict[str, list[dict]] = {}
        if trigger_ids:
            triggers = self._call(
                'trigger.get',
                {
                    'triggerids': trigger_ids,
                    'output': ['triggerid'],
                    'selectHosts': ['hostid', 'host', 'name'],
                },
                authenticated=True,
            )
            if isinstance(triggers, list):
                for trig in triggers:
                    tid = str(trig.get('triggerid', ''))
                    if tid:
                        trigger_hosts_map[tid] = trig.get('hosts') or []

        return problems, trigger_hosts_map

    def fetch_event_recoveries(self, event_ids: list[str]) -> dict[str, dict]:
        """
        Check Zabbix for explicit recovery events (r_eventid != '0') for previously active problem IDs.
        Returns {problem_eventid: {'r_eventid': ..., 'r_clock': ...}}.
        """
        clean_ids = [str(eid).strip() for eid in event_ids if str(eid).strip()]
        if not clean_ids:
            return {}

        events = self._call(
            'event.get',
            {
                'eventids': clean_ids,
                'output': ['eventid', 'r_eventid', 'clock'],
            },
            authenticated=True,
        )
        if not isinstance(events, list):
            return {}

        recovered_map: dict[str, str] = {}
        recovery_ids: list[str] = []
        for ev in events:
            eid = str(ev.get('eventid') or '').strip()
            r_eid = str(ev.get('r_eventid') or '0').strip()
            if eid and r_eid and r_eid != '0':
                recovered_map[eid] = r_eid
                recovery_ids.append(r_eid)

        if not recovery_ids:
            return {}

        recovery_clocks: dict[str, str] = {}
        rec_events = self._call(
            'event.get',
            {
                'eventids': list(set(recovery_ids)),
                'output': ['eventid', 'clock'],
            },
            authenticated=True,
        )
        if isinstance(rec_events, list):
            for rev in rec_events:
                rev_id = str(rev.get('eventid') or '').strip()
                if rev_id:
                    recovery_clocks[rev_id] = str(rev.get('clock') or '')

        return {
            prob_eid: {
                'r_eventid': r_eid,
                'r_clock': recovery_clocks.get(r_eid, ''),
            }
            for prob_eid, r_eid in recovered_map.items()
        }
