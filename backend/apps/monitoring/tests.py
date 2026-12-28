from datetime import timedelta
from decimal import Decimal
import json
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.inventory.models import NetworkInventory, SiteLocation
from apps.monitoring.models import (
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
from apps.monitoring.services import ensure_periodic_zabbix_sync, sync_zabbix_inventory
from apps.monitoring.zabbix_client import (
    ZabbixAuthenticationError,
    ZabbixClient,
    ZabbixConfigurationError,
    ZabbixConnectionError,
    validate_zabbix_url,
)

User = get_user_model()


def _mock_rpc_response(payload: dict, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


class ZabbixIntegrationTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='mon_admin',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='mon_engineer',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='mon_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )

        self.site_a = SiteLocation.objects.create(
            division='Eastern Grid (Sample)',
            area_office='Lagoon Basin',
            district='Batticaloa Demo',
            site_name='Demo Metering Depot East',
            full_address='19 Lagoon Causeway, Batticaloa Demo',
            latitude=Decimal('7.710200'),
            longitude=Decimal('81.692400'),
        )
        self.inv_a = NetworkInventory.objects.create(
            site_location=self.site_a,
            division=self.site_a.division,
            area_office=self.site_a.area_office,
            district=self.site_a.district,
            site_name=self.site_a.site_name,
            connection_name='AMI Collector MPLS Circuit',
            provider='SampleLink Telecom',
            connection_type=NetworkInventory.ConnectionType.MPLS,
            ip_range='198.51.100.0/26',
            gateway_ip='198.51.100.1',
            address=self.site_a.full_address,
            is_sample=False,
        )

        self.site_b = SiteLocation.objects.create(
            division='Southern Grid (Sample)',
            area_office='Harbor Zone',
            district='Galle Demo',
            site_name='Demo Harbor Station',
            full_address='88 Lighthouse Pier Rd',
            latitude=Decimal('6.053500'),
            longitude=Decimal('80.221000'),
        )

    def _build_mock_session(self):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            method = json.get('method')
            if method == 'apiinfo.version':
                # apiinfo.version must not include Authorization header
                self.assertNotIn('Authorization', headers)
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.3', 'id': json['id']})
            if method == 'host.get':
                self.assertEqual(headers.get('Authorization'), 'Bearer secret-test-token')
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '10101',
                                'host': 'demo-router-east',
                                'name': 'Demo Router East 01',
                                'status': '0',
                                'available': '1',
                                'active_available': '0',
                                'error': '',
                                'interfaces': [
                                    {
                                        'interfaceid': '1',
                                        'ip': '198.51.100.2',
                                        'dns': '',
                                        'port': '161',
                                        'main': '1',
                                        'type': '2',
                                        'available': '1',
                                        'error': '',
                                    }
                                ],
                                'hostgroups': [{'groupid': '2', 'name': 'EDL Routers'}],
                            },
                            {
                                'hostid': '10102',
                                'host': 'demo-switch-galle',
                                'name': 'Demo Switch Galle 01',
                                'status': '0',
                                'available': '2',
                                'active_available': '0',
                                'error': 'SNMP timeout',
                                'interfaces': [
                                    {
                                        'interfaceid': '2',
                                        'ip': '172.24.15.2',
                                        'dns': '',
                                        'port': '161',
                                        'main': '1',
                                        'type': '2',
                                        'available': '2',
                                        'error': 'Timeout while connecting',
                                    }
                                ],
                                'hostgroups': [{'groupid': '3', 'name': 'EDL Switches'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'itemid': '30101',
                                'hostid': '10101',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '1',
                                'lastclock': '1764390100',
                                'error': '',
                            },
                            {
                                'itemid': '30102',
                                'hostid': '10102',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0',
                                'lastclock': '1764390050',
                                'error': '',
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'problem.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'eventid': '9001',
                                'objectid': '5001',
                                'name': 'Unavailable by ICMP ping',
                                'severity': '4',
                                'clock': '1764390000',
                                'acknowledged': '0',
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'triggerid': '5001',
                                'hosts': [{'hostid': '10102', 'host': 'demo-switch-galle', 'name': 'Demo Switch Galle 01'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        return session

    def test_1_valid_api_connection_and_host_retrieval(self):
        client = ZabbixClient(
            api_url='https://zabbix.example.local/api_jsonrpc.php',
            api_token='secret-test-token',
            timeout=5,
            session=self._build_mock_session(),
        )
        sync_status = sync_zabbix_inventory(user=self.admin_user, client=client)
        self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.CONNECTED)
        self.assertEqual(sync_status.api_version, '7.0.3')
        self.assertEqual(sync_status.total_hosts, 2)
        self.assertEqual(sync_status.available_hosts, 1)
        self.assertEqual(sync_status.unavailable_hosts, 1)
        self.assertEqual(sync_status.problem_count, 1)

        host_east = ZabbixHost.objects.get(zabbix_host_id='10101')
        self.assertEqual(host_east.display_name, 'Demo Router East 01')
        self.assertEqual(host_east.primary_ip, '198.51.100.2')
        self.assertEqual(host_east.availability, ZabbixHost.AvailabilityStatus.AVAILABLE)
        self.assertEqual(host_east.connectivity_status, ZabbixHost.ConnectivityStatus.CONNECTED)
        self.assertEqual(host_east.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertIsNotNone(host_east.last_check_at)
        self.assertEqual(host_east.host_groups, ['EDL Routers'])

        host_galle = ZabbixHost.objects.get(zabbix_host_id='10102')
        self.assertEqual(host_galle.availability, ZabbixHost.AvailabilityStatus.UNAVAILABLE)
        self.assertEqual(host_galle.connectivity_status, ZabbixHost.ConnectivityStatus.DISCONNECTED)
        self.assertEqual(host_galle.device_type, ZabbixHost.DeviceType.SWITCH)
        self.assertEqual(host_galle.active_problem_count, 1)
        self.assertEqual(host_galle.latest_problem_summary, 'Unavailable by ICMP ping')
        self.assertEqual(ZabbixProblem.objects.count(), 1)

    def test_2_invalid_api_url_handled_safely(self):
        with self.assertRaises(ZabbixConfigurationError):
            ZabbixClient(api_url='', api_token='abc')
        with self.assertRaises(ZabbixConfigurationError):
            ZabbixClient(api_url='ftp://invalid-scheme/api', api_token='abc')

        # Web dashboard URL should normalize cleanly to the JSON-RPC endpoint
        self.assertEqual(
            validate_zabbix_url('http://192.168.81.135:8080/zabbix/zabbix.php?action=dashboard.view&dashboardid=403'),
            'http://192.168.81.135:8080/zabbix/api_jsonrpc.php',
        )

        with override_settings(ZABBIX_API_URL='not-a-valid-url', ZABBIX_API_TOKEN='secret-token-value'):
            sync_status = sync_zabbix_inventory(user=self.admin_user)
            self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.CONFIG_ERROR)
            self.assertNotIn('secret-token-value', sync_status.message)

    def test_3_invalid_token_rejected_and_token_never_leaked(self):
        secret_token = 'super-secret-zabbix-token-98765'
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            if json.get('method') == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.3', 'id': json['id']})
            return _mock_rpc_response(
                {
                    'jsonrpc': '2.0',
                    'error': {
                        'code': -32602,
                        'message': 'Invalid params.',
                        'data': f'Not authorized: token {secret_token} rejected.',
                    },
                    'id': json['id'],
                }
            )

        session.post.side_effect = side_effect
        client = ZabbixClient(
            api_url='https://zabbix.example.local/api_jsonrpc.php',
            api_token=secret_token,
            session=session,
        )
        with self.assertRaises(ZabbixAuthenticationError) as ctx:
            client.fetch_hosts(api_version='7.0.3')
        self.assertNotIn(secret_token, str(ctx.exception))

        sync_status = sync_zabbix_inventory(user=self.admin_user, client=client)
        self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.AUTH_ERROR)
        self.assertNotIn(secret_token, sync_status.message)

    def test_4_zabbix_server_unavailable_preserves_cached_data_and_does_not_crash(self):
        # First populate cached host & mapping
        good_client = ZabbixClient(
            api_url='https://zabbix.example.local/api_jsonrpc.php',
            api_token='secret-test-token',
            session=self._build_mock_session(),
        )
        sync_zabbix_inventory(user=self.admin_user, client=good_client)
        host_east = ZabbixHost.objects.get(zabbix_host_id='10101')
        ZabbixHostMapping.objects.create(zabbix_host=host_east, site_location=self.site_a)

        # Now simulate connection failure / timeout
        failing_session = MagicMock()
        failing_session.post.side_effect = requests.Timeout('Connection timed out')
        bad_client = ZabbixClient(
            api_url='https://zabbix.example.local/api_jsonrpc.php',
            api_token='secret-test-token',
            timeout=2,
            session=failing_session,
        )
        with self.assertRaises(ZabbixConnectionError):
            bad_client.get_api_version()

        sync_status = sync_zabbix_inventory(user=self.admin_user, client=bad_client)
        self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.UNAVAILABLE)
        # Cached host and mapping remain intact
        self.assertEqual(ZabbixHost.objects.count(), 2)
        self.assertTrue(ZabbixHostMapping.objects.filter(zabbix_host=host_east).exists())

        # Dashboard renders cleanly with cached/stale snapshot notice
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Server Unavailable')
        self.assertContains(resp, 'Cached / Stale Data Notice')
        self.assertContains(resp, 'Demo Router East 01')

    def test_5_host_mapping_to_inventory_and_filters(self):
        client = ZabbixClient(
            api_url='https://zabbix.example.local/api_jsonrpc.php',
            api_token='secret-test-token',
            session=self._build_mock_session(),
        )
        sync_zabbix_inventory(user=self.admin_user, client=client)
        host_east = ZabbixHost.objects.get(zabbix_host_id='10101')

        # Engineer maps host to existing physical site and inventory connection
        self.client.force_login(self.engineer_user)
        map_url = reverse('monitoring:host_map', args=[host_east.pk])
        resp = self.client.post(
            map_url,
            {
                'site_location': self.site_a.pk,
                'inventory_record': self.inv_a.pk,
                'notes': 'Core gateway router',
            },
        )
        self.assertRedirects(resp, reverse('monitoring:host_detail', args=[host_east.pk]))
        mapping = ZabbixHostMapping.objects.get(zabbix_host=host_east)
        self.assertEqual(mapping.site_location, self.site_a)
        self.assertEqual(mapping.inventory_record, self.inv_a)

        # Duplicate mapping is prevented at model validation and DB OneToOne level
        with self.assertRaises(ValidationError):
            ZabbixHostMapping.objects.create(zabbix_host=host_east, site_location=self.site_b)

        # Dashboard division/district filters locate mapped host in Monitored Hosts table
        filtered = self.client.get(
            reverse('monitoring:dashboard'),
            {'division': 'Eastern Grid (Sample)', 'district': 'Batticaloa Demo'},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual([h.pk for h in filtered.context['page_obj']], [host_east.pk])
        self.assertContains(filtered, 'Demo Router East 01')

        # Host detail shows reused SiteLocation coordinates & Division/Subdivision/District
        detail = self.client.get(reverse('monitoring:host_detail', args=[host_east.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, '7.710200, 81.692400')
        self.assertContains(detail, 'Lagoon Basin')

    def test_6_user_permission_restrictions_and_unauthenticated_protection(self):
        host = ZabbixHost.objects.create(
            zabbix_host_id='10999',
            host_code='perm-host',
            display_name='Permission Test Host',
            primary_ip='198.51.100.9',
            availability=ZabbixHost.AvailabilityStatus.AVAILABLE,
        )
        ZabbixHostMapping.objects.create(zabbix_host=host, site_location=self.site_a)

        # Unauthenticated redirects to login
        login_url = reverse('accounts:login')
        for url in (
            reverse('monitoring:dashboard'),
            reverse('monitoring:host_detail', args=[host.pk]),
            reverse('monitoring:host_map', args=[host.pk]),
        ):
            self.assertRedirects(self.client.get(url), f'{login_url}?next={url}')

        # Viewer: read-only access, 403 on refresh/map/unmap/device-type
        self.client.force_login(self.viewer_user)
        self.assertEqual(self.client.get(reverse('monitoring:dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('monitoring:host_detail', args=[host.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse('monitoring:refresh')).status_code, 403)
        self.assertEqual(self.client.get(reverse('monitoring:host_map', args=[host.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('monitoring:host_unmap', args=[host.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('monitoring:host_device_type', args=[host.pk]), {'device_type': 'ROUTER'}).status_code,
            403,
        )

        # Network Engineer: can view and map, 403 on Admin-only unmap and device-type assignment
        self.client.force_login(self.engineer_user)
        self.assertEqual(self.client.get(reverse('monitoring:host_map', args=[host.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse('monitoring:host_unmap', args=[host.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('monitoring:host_device_type', args=[host.pk]), {'device_type': 'ROUTER'}).status_code,
            403,
        )

        # Admin: can unmap
        self.client.force_login(self.admin_user)
        unmap_resp = self.client.post(reverse('monitoring:host_unmap', args=[host.pk]))
        self.assertRedirects(unmap_resp, reverse('monitoring:host_detail', args=[host.pk]))
        self.assertFalse(ZabbixHostMapping.objects.filter(zabbix_host=host).exists())

    def test_7_open_zabbix_dashboard_card_configured_unconfigured_and_token_safety(self):
        secret_token = 'very-secret-zabbix-token-abc123'
        dashboard_url = reverse('monitoring:dashboard')

        # Unauthenticated users are redirected and cannot see the button
        anon_resp = self.client.get(dashboard_url)
        self.assertRedirects(anon_resp, f"{reverse('accounts:login')}?next={dashboard_url}")

        # Configured valid frontend URL renders "Open Zabbix Dashboard" opening in a new tab without exposing API token
        for account in (self.admin_user, self.engineer_user, self.viewer_user):
            self.client.force_login(account)
            with self.settings(
                ZABBIX_FRONTEND_URL='https://zabbix.edl.local/zabbix/',
                ZABBIX_API_TOKEN=secret_token,
            ):
                resp = self.client.get(dashboard_url)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, 'Open Zabbix Dashboard')
                self.assertContains(resp, 'href="https://zabbix.edl.local/zabbix/"')
                self.assertContains(resp, 'target="_blank"')
                self.assertContains(resp, 'rel="noopener noreferrer"')
                self.assertNotContains(resp, secret_token)

        # Unconfigured frontend URL displays friendly configuration message instead of broken link
        self.client.force_login(self.viewer_user)
        with self.settings(ZABBIX_FRONTEND_URL='', ZABBIX_API_TOKEN=secret_token):
            resp_empty = self.client.get(dashboard_url)
            self.assertEqual(resp_empty.status_code, 200)
            self.assertContains(resp_empty, 'Zabbix web interface URL is not configured.')
            self.assertContains(resp_empty, 'Frontend URL Not Configured')
            self.assertNotContains(resp_empty, 'Open Zabbix Dashboard')
            self.assertNotContains(resp_empty, secret_token)

        # Invalid URL scheme (e.g., javascript:) is rejected safely
        with self.settings(ZABBIX_FRONTEND_URL='javascript:alert(1)'):
            resp_bad = self.client.get(dashboard_url)
            self.assertEqual(resp_bad.status_code, 200)
            self.assertContains(resp_bad, 'Configured Zabbix frontend URL is invalid.')
            self.assertNotContains(resp_bad, 'Open Zabbix Dashboard')
            self.assertNotContains(resp_bad, 'javascript:alert(1)')

    def test_8_zabbix_6_0_json_rpc_auth_fallback_when_bearer_not_forwarded(self):
        secret_token = 'legacy-zabbix-60-token-abc'
        session = MagicMock()
        seen_calls = []

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            method = json.get('method')
            seen_calls.append((method, bool(headers.get('Authorization')), json.get('auth')))
            if method == 'apiinfo.version':
                self.assertNotIn('Authorization', headers)
                self.assertNotIn('auth', json)
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})

            # Simulate Zabbix 6.0 / Apache stripping Bearer header: return Not authorized unless JSON-RPC auth matches
            if json.get('auth') != secret_token:
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'error': {'code': -32602, 'message': 'Invalid params.', 'data': 'Not authorized.'},
                        'id': json['id'],
                    }
                )

            if method == 'host.get':
                self.assertIn('selectGroups', json['params'])
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '10651',
                                'host': 'Jpura_Router_01',
                                'name': 'Jpura_Router_01',
                                'status': '0',
                                'interfaces': [
                                    {'interfaceid': '39', 'ip': '10.238.216.1', 'dns': '', 'port': '10050', 'main': '1', 'type': '1', 'available': '1', 'error': ''}
                                ],
                                'groups': [{'groupid': '22', 'name': 'Jayawardhanapura Area Office'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        client = ZabbixClient(
            api_url='http://10.238.5.218/zabbix/zabbix.php',
            api_token=secret_token,
            session=session,
        )
        self.assertEqual(client.api_url, 'http://10.238.5.218/zabbix/api_jsonrpc.php')

        sync_status = sync_zabbix_inventory(user=self.admin_user, client=client)
        self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.CONNECTED)
        self.assertEqual(sync_status.api_version, '6.0.49')
        self.assertEqual(sync_status.total_hosts, 1)
        host = ZabbixHost.objects.get(zabbix_host_id='10651')
        self.assertEqual(host.host_groups, ['Jayawardhanapura Area Office'])
        # After Bearer failed once on host.get, item.get & problem.get used JSON-RPC auth directly
        self.assertEqual(
            seen_calls,
            [
                ('apiinfo.version', False, None),
                ('host.get', True, None),
                ('host.get', False, secret_token),
                ('item.get', False, secret_token),
                ('problem.get', False, secret_token),
            ],
        )

    def test_9_zabbix_6_0_invalid_token_still_fails_without_leaking_token(self):
        secret_token = 'invalid-zabbix-60-secret-xyz'
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            if json.get('method') == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            return _mock_rpc_response(
                {
                    'jsonrpc': '2.0',
                    'error': {'code': -32602, 'message': 'Invalid params.', 'data': f'Not authorized ({secret_token}).'},
                    'id': json['id'],
                }
            )

        session.post.side_effect = side_effect
        client = ZabbixClient(
            api_url='http://10.238.5.218/zabbix/api_jsonrpc.php',
            api_token=secret_token,
            session=session,
        )
        sync_status = sync_zabbix_inventory(user=self.admin_user, client=client)
        self.assertEqual(sync_status.status, ZabbixSyncStatus.Status.AUTH_ERROR)
        self.assertEqual(sync_status.api_version, '6.0.49')
        self.assertNotIn(secret_token, sync_status.message)

    def test_10_device_classification_priority_and_no_hostname_guessing(self):
        from apps.monitoring.services import classify_zabbix_device

        # Priority 1: Explicit manual device_type overrides tags, groups, and inventory
        dtype, source = classify_zabbix_device(
            manual_device_type=ZabbixHost.DeviceType.ROUTER,
            host_tags=[{'tag': 'device_type', 'value': 'PC'}],
            host_groups=['Core Switches'],
            zabbix_inventory_type='Switch',
        )
        self.assertEqual(dtype, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(source, 'Manual mapping')

        # Priority 2: Zabbix host tags override groups and inventory
        dtype, source = classify_zabbix_device(
            host_tags=[{'tag': 'device_type', 'value': 'Switch'}],
            host_groups=['Branch PCs'],
            zabbix_inventory_type='Router',
        )
        self.assertEqual(dtype, ZabbixHost.DeviceType.SWITCH)
        self.assertIn('Zabbix tag', source)

        # Priority 3: Zabbix host groups override inventory
        dtype, source = classify_zabbix_device(
            host_groups=['Office Workstations'],
            zabbix_inventory_type='Router',
        )
        self.assertEqual(dtype, ZabbixHost.DeviceType.PC)
        self.assertIn('Host group', source)

        # Priority 4: Zabbix inventory type
        dtype, source = classify_zabbix_device(
            host_groups=['Horana Area Office'],
            zabbix_inventory_type='Router',
        )
        self.assertEqual(dtype, ZabbixHost.DeviceType.ROUTER)
        self.assertIn('Zabbix inventory', source)

        # Priority 5: Location-only group with no tags/mapping -> Other / Unclassified (no hostname guessing!)
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '10701',
                                'host': 'Horana_Router_01',
                                'name': 'Horana_Router_01',
                                'status': '0',
                                'groups': [{'groupid': '2', 'name': 'Horana Area Office'}],
                                'tags': [],
                                'inheritedTags': [],
                                'inventory': {},
                                'interfaces': [{'interfaceid': '1', 'ip': '10.238.214.1', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            {
                                'hostid': '10702',
                                'host': 'CSC_Bandaragama_Pc_Arosha',
                                'name': 'CSC_Bandaragama_Pc_Arosha',
                                'status': '0',
                                'groups': [{'groupid': '3', 'name': 'CSC Bandaragama'}],
                                'tags': [{'tag': 'scope', 'value': 'branch'}],
                                'inheritedTags': [],
                                'inventory': [],
                                'interfaces': [{'interfaceid': '2', 'ip': '10.238.218.20', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        client = ZabbixClient(api_url='https://zabbix.example.local/api_jsonrpc.php', api_token='tok', session=session)
        sync_zabbix_inventory(user=self.admin_user, client=client)

        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10701').device_type, ZabbixHost.DeviceType.OTHER)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10702').device_type, ZabbixHost.DeviceType.OTHER)

    def test_11_icmp_connectivity_not_confused_with_interface_availability(self):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            # Agent interface AVAILABLE=1, NO icmpping item -> MUST remain UNKNOWN connectivity
                            {
                                'hostid': '10084',
                                'host': 'Zabbix server',
                                'name': 'Zabbix server',
                                'status': '0',
                                'available': '1',
                                'groups': [{'groupid': '4', 'name': 'Zabbix servers'}],
                                'interfaces': [{'interfaceid': '1', 'ip': '127.0.0.1', 'main': '1', 'type': '1', 'available': '1'}],
                            },
                            # Agent interface UNKNOWN=0, icmpping=1 -> MUST be CONNECTED
                            {
                                'hostid': '10651',
                                'host': 'Jpura_Router_01',
                                'name': 'Jpura_Router_01',
                                'status': '0',
                                'available': '0',
                                'groups': [{'groupid': '22', 'name': 'EDL Routers'}],
                                'interfaces': [{'interfaceid': '39', 'ip': '10.238.216.1', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            # icmpping=0 -> DISCONNECTED
                            {
                                'hostid': '10672',
                                'host': 'AMU_Arangala_Dialog_R',
                                'name': 'AMU_Arangala_Dialog_R',
                                'status': '0',
                                'available': '0',
                                'tags': [{'tag': 'device_type', 'value': 'Router'}],
                                'groups': [{'groupid': '10', 'name': 'AMU Arangala'}],
                                'interfaces': [{'interfaceid': '60', 'ip': '10.238.217.193', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            # Unsupported icmpping (state=1) -> UNKNOWN
                            {
                                'hostid': '10699',
                                'host': 'Switch_Unsup',
                                'name': 'Switch_Unsup',
                                'status': '0',
                                'available': '0',
                                'groups': [{'groupid': '30', 'name': 'Switches'}],
                                'interfaces': [{'interfaceid': '70', 'ip': '10.238.10.5', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            # Disabled host (status=1) even with icmpping=1 -> excluded from eligible totals
                            {
                                'hostid': '10799',
                                'host': 'Disabled_PC',
                                'name': 'Disabled_PC',
                                'status': '1',
                                'available': '0',
                                'groups': [{'groupid': '31', 'name': 'PCs'}],
                                'interfaces': [{'interfaceid': '71', 'ip': '10.238.10.6', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'itemid': '1', 'hostid': '10651', 'name': 'ICMP ping', 'key_': 'icmpping', 'status': '0', 'state': '0', 'lastvalue': '1', 'lastclock': '1764390000'},
                            {'itemid': '2', 'hostid': '10672', 'name': 'ICMP ping', 'key_': 'icmpping', 'status': '0', 'state': '0', 'lastvalue': '0', 'lastclock': '1764390000'},
                            {'itemid': '3', 'hostid': '10699', 'name': 'ICMP ping', 'key_': 'icmpping', 'status': '0', 'state': '1', 'lastvalue': '1', 'lastclock': '1764390000'},
                            {'itemid': '4', 'hostid': '10799', 'name': 'ICMP ping', 'key_': 'icmpping', 'status': '0', 'state': '0', 'lastvalue': '1', 'lastclock': '1764390000'},
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'problem.get':
                # Two unique active problems on the same router 10672
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'eventid': '9101', 'objectid': '5101', 'name': 'ICMP: Unavailable by ICMP ping', 'severity': '4', 'clock': '1764390000', 'acknowledged': '0'},
                            {'eventid': '9102', 'objectid': '5102', 'name': 'High ICMP ping loss', 'severity': '3', 'clock': '1764390010', 'acknowledged': '1'},
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'triggerid': '5101', 'hosts': [{'hostid': '10672', 'host': 'AMU_Arangala_Dialog_R', 'name': 'AMU_Arangala_Dialog_R'}]},
                            {'triggerid': '5102', 'hosts': [{'hostid': '10672', 'host': 'AMU_Arangala_Dialog_R', 'name': 'AMU_Arangala_Dialog_R'}]},
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        client = ZabbixClient(api_url='https://zabbix.example.local/api_jsonrpc.php', api_token='tok', session=session)
        sync_status = sync_zabbix_inventory(user=self.admin_user, client=client)

        self.assertEqual(sync_status.total_hosts, 4)  # 1 disabled host excluded from eligible total
        self.assertEqual(sync_status.available_hosts, 1)
        self.assertEqual(sync_status.unavailable_hosts, 1)
        self.assertEqual(sync_status.problem_count, 2)

        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10084').connectivity_status, ZabbixHost.ConnectivityStatus.UNKNOWN)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10651').connectivity_status, ZabbixHost.ConnectivityStatus.CONNECTED)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10672').connectivity_status, ZabbixHost.ConnectivityStatus.DISCONNECTED)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10699').connectivity_status, ZabbixHost.ConnectivityStatus.UNKNOWN)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10799').connectivity_status, ZabbixHost.ConnectivityStatus.UNKNOWN)

        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['total_monitored_devices'], 4)
        self.assertEqual(resp.context['connected_hosts'], 1)
        self.assertEqual(resp.context['disconnected_hosts'], 1)
        self.assertEqual(resp.context['unknown_connectivity_hosts'], 2)
        self.assertEqual(resp.context['disabled_hosts'], 1)
        self.assertEqual(resp.context['problem_count'], 2)
        # Connected + Disconnected + Unknown must equal Total Monitored Devices
        self.assertEqual(
            resp.context['connected_hosts'] + resp.context['disconnected_hosts'] + resp.context['unknown_connectivity_hosts'],
            resp.context['total_monitored_devices'],
        )
        self.assertContains(resp, 'Device Type Connectivity Breakdown')
        self.assertContains(resp, '?device_type=ROUTER&connectivity=DISCONNECTED#device-list')

        # Dashboard filters by device_type, connectivity, and problem_severity
        f_resp = self.client.get(reverse('monitoring:dashboard'), {'device_type': 'ROUTER', 'connectivity': 'DISCONNECTED', 'problem_severity': '4'})
        self.assertEqual([h.zabbix_host_id for h in f_resp.context['page_obj']], ['10672'])

    def test_12_admin_device_type_assignment_and_preservation_across_sync(self):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '10801',
                                'host': 'Branch_Device_01',
                                'name': 'Branch_Device_01',
                                'status': '0',
                                'groups': [{'groupid': '50', 'name': 'Horana Area Office'}],
                                'interfaces': [{'interfaceid': '80', 'ip': '10.238.214.1', 'main': '1', 'type': '1', 'available': '0'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        client = ZabbixClient(api_url='https://zabbix.example.local/api_jsonrpc.php', api_token='tok', session=session)
        sync_zabbix_inventory(user=self.admin_user, client=client)

        host = ZabbixHost.objects.get(zabbix_host_id='10801')
        self.assertEqual(host.device_type, ZabbixHost.DeviceType.OTHER)

        # Admin assigns explicit device_type = ROUTER without requiring site_location
        self.client.force_login(self.admin_user)
        assign_resp = self.client.post(
            reverse('monitoring:host_device_type', args=[host.pk]),
            {'device_type': ZabbixHost.DeviceType.ROUTER},
        )
        self.assertRedirects(assign_resp, reverse('monitoring:host_detail', args=[host.pk]))
        host.refresh_from_db()
        self.assertEqual(host.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(host.device_type_source, 'Manual mapping')

        # Network Engineer maps physical site and tries injecting device_type=PC -> ignored, Admin manual type preserved
        self.client.force_login(self.engineer_user)
        self.client.post(
            reverse('monitoring:host_map', args=[host.pk]),
            {
                'site_location': self.site_a.pk,
                'device_type': ZabbixHost.DeviceType.PC,
                'notes': 'Site map by engineer',
            },
        )
        host.refresh_from_db()
        self.assertEqual(host.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(host.mapped_site, self.site_a)

        # Subsequent Zabbix sync preserves manual device_type
        sync_zabbix_inventory(user=self.admin_user, client=client)
        host.refresh_from_db()
        self.assertEqual(host.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(host.mapped_site, self.site_a)

    def test_13_router_gateway_ip_identification_and_dashboard_cleanup(self):
        # Inventory record WITHOUT saved gateway_ip must NOT classify first usable IP as Router by assumption
        NetworkInventory.objects.create(
            site_location=self.site_b,
            division=self.site_b.division,
            area_office=self.site_b.area_office,
            district=self.site_b.district,
            site_name=self.site_b.site_name,
            connection_name='Unverified Gateway Link',
            provider='SampleLink',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='172.29.50.0/24',
            gateway_ip=None,
            is_sample=True,
        )

        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            # Matches saved inv_a.gateway_ip (198.51.100.1) with no Zabbix tags/router groups -> ROUTER
                            {
                                'hostid': '10901',
                                'host': 'site-a-node',
                                'name': 'Site A Node 01',
                                'status': '0',
                                'groups': [{'groupid': '2', 'name': 'Lagoon Basin'}],
                                'interfaces': [{'interfaceid': '1', 'ip': '198.51.100.1', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            # Matches first usable IP (172.29.50.1) of unverified inventory record (gateway_ip=None) -> OTHER
                            {
                                'hostid': '10902',
                                'host': 'site-b-node',
                                'name': 'Site B Node 01',
                                'status': '0',
                                'groups': [{'groupid': '3', 'name': 'Harbor Zone'}],
                                'interfaces': [{'interfaceid': '2', 'ip': '172.29.50.1', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                            # Unclassified host in inv_a subnet (198.51.100.25) -> stays OTHER, never guessed as PC
                            {
                                'hostid': '10903',
                                'host': 'site-a-endpoint',
                                'name': 'Site A Endpoint 25',
                                'status': '0',
                                'groups': [{'groupid': '2', 'name': 'Lagoon Basin'}],
                                'interfaces': [{'interfaceid': '3', 'ip': '198.51.100.25', 'main': '1', 'type': '1', 'available': '0'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'itemid': '91', 'hostid': '10901', 'key_': 'icmpping', 'status': '0', 'state': '0', 'lastvalue': '1', 'lastclock': '1764390000'},
                            {'itemid': '92', 'hostid': '10902', 'key_': 'icmpping', 'status': '0', 'state': '0', 'lastvalue': '0', 'lastclock': '1764390000'},
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        client = ZabbixClient(api_url='https://zabbix.example.local/api_jsonrpc.php', api_token='tok', session=session)
        sync_zabbix_inventory(user=self.admin_user, client=client)

        gw_router = ZabbixHost.objects.get(zabbix_host_id='10901')
        self.assertEqual(gw_router.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(gw_router.device_type_source, 'Inventory Gateway IP')

        # Unverified first usable IP and unused/other IPs in subnet are NOT guessed as Router or PC
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10902').device_type, ZabbixHost.DeviceType.OTHER)
        self.assertEqual(ZabbixHost.objects.get(zabbix_host_id='10903').device_type, ZabbixHost.DeviceType.OTHER)

        for account in (self.admin_user, self.engineer_user, self.viewer_user):
            self.client.force_login(account)
            resp = self.client.get(reverse('monitoring:dashboard'))
            self.assertEqual(resp.status_code, 200)
            # Unknown / No Data card & Unknown columns are removed; Breakdown reflects registered devices across 4 types
            self.assertNotContains(resp, 'Unknown / No Data')
            self.assertNotContains(resp, 'Click any count to filter the Device List below')
            self.assertNotContains(resp, '<th class="text-center">Unknown</th>')
            self.assertEqual([r['code'] for r in resp.context['device_type_breakdown']], ['ROUTER', 'SWITCH', 'PC', 'OTHER'])
            # Registered device_type_counts stay 0 when no DeviceInventory records exist; Zabbix-only counts remain separate
            self.assertEqual(resp.context['device_type_counts'][DeviceInventory.DeviceType.ROUTER], 0)
            self.assertEqual(resp.context['device_type_counts'][DeviceInventory.DeviceType.SWITCH], 0)
            self.assertEqual(resp.context['device_type_counts'][DeviceInventory.DeviceType.PC], 0)
            self.assertEqual(resp.context['zabbix_type_counts'][ZabbixHost.DeviceType.ROUTER], 1)
            self.assertEqual(resp.context['zabbix_type_counts'][ZabbixHost.DeviceType.SWITCH], 0)
            self.assertEqual(resp.context['zabbix_type_counts'][ZabbixHost.DeviceType.PC], 0)
            self.assertEqual(resp.context['connected_hosts'], 1)
            self.assertEqual(resp.context['disconnected_hosts'], 1)
            # Network Connectivity Summary contains no Unknown card or distribution label
            html = resp.content.decode('utf-8')
            connectivity_chunk = html.split('<h2 class="h6 fw-bold text-dark text-uppercase mb-0">Network Connectivity Summary</h2>')[1].split('<!-- 3. Device Type Connectivity Breakdown -->')[0]
            self.assertIn('Connected Devices', connectivity_chunk)
            self.assertIn('Disconnected Devices', connectivity_chunk)
            self.assertIn('Active Problems', connectivity_chunk)
            self.assertNotIn('Unknown', connectivity_chunk)

            # Breakdown table HTML contains Router, Switch, PC / Computer, Other rows and reconciles to registered totals
            breakdown_chunk = html.split('<h2 class="h6 fw-bold text-dark mb-0">Device Type Connectivity Breakdown</h2>')[1].split('<!-- 4. Active Network Problems -->')[0]
            self.assertIn('Router', breakdown_chunk)
            self.assertIn('Switch', breakdown_chunk)
            self.assertIn('PC / Computer', breakdown_chunk)
            self.assertIn('Other', breakdown_chunk)
            self.assertIn('Total Registered', breakdown_chunk)
            self.assertIn('Not Monitored', breakdown_chunk)
            self.assertNotIn('Other / Unclassified', breakdown_chunk)
            self.assertNotIn('Unknown', breakdown_chunk)


class NetworkAlertSystemTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='alert_admin',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='alert_engineer',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='alert_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )
        self.site_east = SiteLocation.objects.create(
            division='Eastern Grid (Sample)',
            area_office='Lagoon Basin',
            district='Batticaloa Demo',
            site_name='Demo Metering Depot East',
            full_address='19 Lagoon Causeway, Batticaloa Demo',
            latitude=Decimal('7.710200'),
            longitude=Decimal('81.692400'),
        )
        self.inv_east = NetworkInventory.objects.create(
            site_location=self.site_east,
            division=self.site_east.division,
            area_office=self.site_east.area_office,
            district=self.site_east.district,
            site_name=self.site_east.site_name,
            connection_name='AMI Collector MPLS',
            provider='SampleLink',
            connection_type=NetworkInventory.ConnectionType.MPLS,
            ip_range='198.51.100.0/26',
            gateway_ip='198.51.100.1',
            address=self.site_east.full_address,
            is_sample=False,
        )
        # Pre-create mapped ZabbixHost so initial alert links to site_east
        self.host_router = ZabbixHost.objects.create(
            zabbix_host_id='20101',
            host_code='sub01-r01',
            display_name='Sub01_R01',
            primary_ip='198.51.100.2',
            availability=ZabbixHost.AvailabilityStatus.AVAILABLE,
        )
        ZabbixHostMapping.objects.create(
            zabbix_host=self.host_router,
            site_location=self.site_east,
            inventory_record=self.inv_east,
        )

    def _client_for_state(self, *, active_problem=True, recovered=False):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            method = json.get('method')
            if method == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.31', 'id': json['id']})
            if method == 'host.get':
                avail = '2' if active_problem else '1'
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '20101',
                                'host': 'sub01-r01',
                                'name': 'Sub01_R01',
                                'status': '0',
                                'active_available': '0',
                                'error': '',
                                'interfaces': [
                                    {
                                        'interfaceid': '1',
                                        'ip': '198.51.100.2',
                                        'dns': '',
                                        'port': '161',
                                        'main': '1',
                                        'type': '2',
                                        'available': avail,
                                        'error': 'ICMP timeout' if active_problem else '',
                                    }
                                ],
                                'hostgroups': [{'groupid': '10', 'name': 'EDL Routers'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'itemid': '30101',
                                'hostid': '10101',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '1',
                                'lastclock': '1764390100',
                                'error': '',
                            },
                            {
                                'itemid': '30102',
                                'hostid': '10102',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0',
                                'lastclock': '1764390050',
                                'error': '',
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'problem.get':
                if active_problem:
                    return _mock_rpc_response(
                        {
                            'jsonrpc': '2.0',
                            'result': [
                                {
                                    'eventid': '77001',
                                    'objectid': '88001',
                                    'name': 'ICMP Ping: Unavailable by ICMP ping',
                                    'severity': '4',
                                    'clock': '1764390000',
                                    'acknowledged': '0',
                                }
                            ],
                            'id': json['id'],
                        }
                    )
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})
            if method == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'triggerid': '88001',
                                'hosts': [{'hostid': '20101', 'host': 'sub01-r01', 'name': 'Sub01_R01'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'event.get':
                eventids = json.get('params', {}).get('eventids', [])
                if '77001' in eventids:
                    return _mock_rpc_response(
                        {
                            'jsonrpc': '2.0',
                            'result': [
                                {
                                    'eventid': '77001',
                                    'r_eventid': '77002' if recovered else '0',
                                    'clock': '1764390000',
                                }
                            ],
                            'id': json['id'],
                        }
                    )
                if '77002' in eventids:
                    return _mock_rpc_response(
                        {
                            'jsonrpc': '2.0',
                            'result': [{'eventid': '77002', 'clock': '1764390300'}],
                            'id': json['id'],
                        }
                    )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        return ZabbixClient_helper(session)

    def test_1_router_becomes_unavailable_creates_alert_and_notifications(self):
        client = self._client_for_state(active_problem=True)
        sync_zabbix_inventory(user=self.admin_user, client=client)

        alert = NetworkAlert.objects.get(zabbix_event_id='77001')
        self.assertEqual(alert.status, NetworkAlert.Status.ACTIVE)
        self.assertEqual(alert.alert_category, NetworkAlert.Category.CRITICAL)
        self.assertEqual(alert.device_name, 'Sub01_R01')
        self.assertEqual(alert.ip_address, '198.51.100.2')
        self.assertEqual(alert.site_location, self.site_east)

        # Each active user receives one PROBLEM notification
        for user in (self.admin_user, self.engineer_user, self.viewer_user):
            self.assertTrue(
                UserAlertNotification.objects.filter(
                    user=user,
                    alert=alert,
                    notification_type=UserAlertNotification.NotificationType.PROBLEM,
                    is_read=False,
                ).exists()
            )

    def test_2_router_recovers_creates_recovery_notification_and_downtime(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))
        sync_zabbix_inventory(
            user=self.admin_user,
            client=self._client_for_state(active_problem=False, recovered=True),
        )

        alert = NetworkAlert.objects.get(zabbix_event_id='77001')
        self.assertEqual(alert.status, NetworkAlert.Status.RESOLVED)
        self.assertEqual(alert.zabbix_recovery_event_id, '77002')
        self.assertEqual(alert.downtime_seconds, 300)
        self.assertEqual(alert.downtime_display, '5m')
        self.assertTrue(
            UserAlertNotification.objects.filter(
                user=self.viewer_user,
                alert=alert,
                notification_type=UserAlertNotification.NotificationType.RECOVERY,
            ).exists()
        )

    def test_3_duplicate_event_is_not_duplicated(self):
        client = self._client_for_state(active_problem=True)
        sync_zabbix_inventory(user=self.admin_user, client=client)
        sync_zabbix_inventory(user=self.admin_user, client=client)

        self.assertEqual(NetworkAlert.objects.filter(zabbix_event_id='77001').count(), 1)
        self.assertEqual(
            UserAlertNotification.objects.filter(
                user=self.admin_user,
                alert__zabbix_event_id='77001',
                notification_type=UserAlertNotification.NotificationType.PROBLEM,
            ).count(),
            1,
        )

    def test_4_zabbix_api_unavailable_creates_no_false_alerts_or_recoveries(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))

        failing_session = MagicMock()
        failing_session.post.side_effect = requests.ConnectionError('Zabbix offline')
        failing_client = ZabbixClient_helper(failing_session)
        status = sync_zabbix_inventory(user=self.admin_user, client=failing_client)

        self.assertEqual(status.status, ZabbixSyncStatus.Status.UNAVAILABLE)
        alert = NetworkAlert.objects.get(zabbix_event_id='77001')
        self.assertEqual(alert.status, NetworkAlert.Status.ACTIVE)
        self.assertEqual(
            UserAlertNotification.objects.filter(
                notification_type=UserAlertNotification.NotificationType.RECOVERY
            ).count(),
            0,
        )

    def test_5_multiple_users_and_cooldown_polling(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))

        # Both Admin and Engineer log in and fetch notification feed
        self.client.force_login(self.admin_user)
        admin_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(admin_feed['unread_count'], 1)
        self.assertEqual(len(admin_feed['new_popups']), 1)

        # Without browser delivery confirmation, a retry poll still returns the popup
        admin_retry = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(admin_retry['new_popups']), 1)

        # Once the browser confirms toast rendering, subsequent polls do not re-trigger the popup
        ack_resp = self.client.post(
            admin_feed['popup_ack_url'],
            data=json.dumps({'notification_ids': [admin_feed['new_popups'][0]['notification_id']]}),
            content_type='application/json',
        )
        self.assertEqual(ack_resp.status_code, 200)
        self.assertEqual(ack_resp.json()['updated'], 1)
        admin_feed_2 = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(admin_feed_2['new_popups']), 0)

        # Engineer still receives their own popup & unread count independently
        self.client.force_login(self.engineer_user)
        eng_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(eng_feed['unread_count'], 1)
        self.assertEqual(len(eng_feed['new_popups']), 1)
        self.assertEqual(eng_feed['new_popups'][0]['site_name'], 'Demo Metering Depot East')

        # Cooldown prevents simultaneous tabs from polling Zabbix repeatedly
        with override_settings(ZABBIX_API_URL='http://192.168.81.135:8080/zabbix/api_jsonrpc.php', ZABBIX_API_TOKEN='tok'):
            with patch('apps.monitoring.services.sync_zabbix_inventory') as mock_sync:
                ensure_periodic_zabbix_sync(user=self.engineer_user)
                mock_sync.assert_not_called()

    def test_6_admin_acknowledges_alert_without_resolving_zabbix_problem(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))
        alert = NetworkAlert.objects.get(zabbix_event_id='77001')

        self.client.force_login(self.admin_user)
        resp = self.client.post(
            reverse('monitoring:alert_acknowledge', args=[alert.pk]),
            {'acknowledgement_note': 'Checking fiber uplink'},
        )
        self.assertRedirects(resp, reverse('monitoring:alert_detail', args=[alert.pk]))
        alert.refresh_from_db()
        self.assertTrue(alert.is_acknowledged)
        self.assertEqual(alert.acknowledged_by, self.admin_user)
        # Must remain ACTIVE until Zabbix reports recovery
        self.assertEqual(alert.status, NetworkAlert.Status.ACTIVE)

        # Admin can access notification settings
        self.assertEqual(self.client.get(reverse('monitoring:alert_settings')).status_code, 200)

    def test_7_network_engineer_acknowledges_alert_but_cannot_manage_settings(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))
        alert = NetworkAlert.objects.get(zabbix_event_id='77001')

        self.client.force_login(self.engineer_user)
        resp = self.client.post(
            reverse('monitoring:alert_acknowledge', args=[alert.pk]),
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        alert.refresh_from_db()
        self.assertTrue(alert.is_acknowledged)
        self.assertEqual(alert.acknowledged_by, self.engineer_user)

        self.assertEqual(self.client.get(reverse('monitoring:alert_settings')).status_code, 403)

    def test_8_viewer_cannot_acknowledge_alert_or_manage_settings_but_can_mark_read(self):
        sync_zabbix_inventory(user=self.admin_user, client=self._client_for_state(active_problem=True))
        alert = NetworkAlert.objects.get(zabbix_event_id='77001')
        viewer_notif = UserAlertNotification.objects.get(user=self.viewer_user, alert=alert)

        self.client.force_login(self.viewer_user)
        self.assertEqual(self.client.get(reverse('monitoring:alert_history')).status_code, 200)
        self.assertEqual(self.client.get(reverse('monitoring:alert_detail', args=[alert.pk])).status_code, 200)
        self.assertEqual(
            self.client.post(reverse('monitoring:alert_acknowledge', args=[alert.pk])).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse('monitoring:alert_settings')).status_code, 403)

        # Marking notification as read works for Viewer and does NOT acknowledge alert
        read_resp = self.client.post(reverse('monitoring:notification_read', args=[viewer_notif.pk]))
        self.assertEqual(read_resp.status_code, 200)
        self.assertEqual(read_resp.json()['unread_count'], 0)
        alert.refresh_from_db()
        self.assertFalse(alert.is_acknowledged)

    def test_9_notification_sound_preference_can_be_disabled(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.post(
            reverse('monitoring:notification_preferences'),
            data='{"sound_enabled": false}',
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()['sound_enabled'])

        feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertFalse(feed['sound_enabled'])
        self.assertFalse(NotificationPreference.objects.get(user=self.viewer_user).sound_enabled)

    def test_10_alert_history_filters_work(self):
        now = timezone.now()
        alert_active = NetworkAlert.objects.create(
            zabbix_event_id='91001',
            zabbix_host=self.host_router,
            device_name='Sub01_R01',
            ip_address='198.51.100.2',
            site_location=self.site_east,
            problem_description='ICMP Ping: Unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            alert_category=NetworkAlert.Category.CRITICAL,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=now - timedelta(hours=1),
        )
        alert_resolved = NetworkAlert.objects.create(
            zabbix_event_id='91002',
            device_name='Core_SW_02',
            ip_address='10.200.0.5',
            problem_description='SNMP timeout warning',
            severity=ZabbixProblem.Severity.WARNING,
            alert_category=NetworkAlert.Category.WARNING,
            status=NetworkAlert.Status.RESOLVED,
            detected_at=now - timedelta(days=5),
            resolved_at=now - timedelta(days=5) + timedelta(minutes=10),
            downtime_seconds=600,
            is_acknowledged=True,
            acknowledged_by=self.admin_user,
            acknowledged_at=now - timedelta(days=5),
        )

        self.client.force_login(self.viewer_user)
        by_div = self.client.get(reverse('monitoring:alert_history'), {'division': 'Eastern Grid (Sample)'})
        self.assertEqual([a.pk for a in by_div.context['page_obj']], [alert_active.pk])

        by_status = self.client.get(reverse('monitoring:alert_history'), {'status': 'resolved'})
        self.assertEqual([a.pk for a in by_status.context['page_obj']], [alert_resolved.pk])

        by_ack = self.client.get(reverse('monitoring:alert_history'), {'status': 'unacknowledged'})
        self.assertEqual([a.pk for a in by_ack.context['page_obj']], [alert_active.pk])

        today_str = timezone.localdate(now).strftime('%Y-%m-%d')
        by_date = self.client.get(reverse('monitoring:alert_history'), {'date_from': today_str})
        self.assertEqual([a.pk for a in by_date.context['page_obj']], [alert_active.pk])

    def test_11_alert_acknowledge_blocks_external_open_redirect(self):
        alert = NetworkAlert.objects.create(
            zabbix_event_id='91099',
            device_name='Edge_RTR_99',
            ip_address='10.200.0.99',
            problem_description='Router unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            alert_category=NetworkAlert.Category.CRITICAL,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=timezone.now(),
        )
        self.client.force_login(self.engineer_user)
        resp = self.client.post(
            reverse('monitoring:alert_acknowledge', args=[alert.pk]),
            {'acknowledgement_note': 'Checking link', 'next': 'https://evil.example/phish'},
        )
        self.assertRedirects(resp, reverse('monitoring:alert_detail', args=[alert.pk]))

    def test_12_router_only_alerts_exclude_switches_pcs_and_other_devices(self):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.31', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            # Router matched by saved Gateway IP (198.51.100.1)
                            {
                                'hostid': '20201',
                                'host': 'east-gw-node',
                                'name': 'East Gateway Node',
                                'status': '0',
                                'available': '2',
                                'interfaces': [{'interfaceid': '1', 'ip': '198.51.100.1', 'main': '1', 'type': '2', 'available': '2'}],
                                'hostgroups': [{'groupid': '10', 'name': 'Lagoon Basin'}],
                            },
                            # Switch
                            {
                                'hostid': '20202',
                                'host': 'east-sw-01',
                                'name': 'East Switch 01',
                                'status': '0',
                                'available': '2',
                                'interfaces': [{'interfaceid': '2', 'ip': '198.51.100.10', 'main': '1', 'type': '2', 'available': '2'}],
                                'hostgroups': [{'groupid': '11', 'name': 'EDL Switches'}],
                            },
                            # PC
                            {
                                'hostid': '20203',
                                'host': 'east-pc-01',
                                'name': 'East PC 01',
                                'status': '0',
                                'available': '2',
                                'interfaces': [{'interfaceid': '3', 'ip': '198.51.100.20', 'main': '1', 'type': '1', 'available': '2'}],
                                'hostgroups': [{'groupid': '12', 'name': 'Branch PCs'}],
                            },
                            # Unclassified host
                            {
                                'hostid': '20204',
                                'host': 'east-other-01',
                                'name': 'East Device 01',
                                'status': '0',
                                'available': '2',
                                'interfaces': [{'interfaceid': '4', 'ip': '198.51.100.30', 'main': '1', 'type': '1', 'available': '2'}],
                                'hostgroups': [{'groupid': '13', 'name': 'Lagoon Basin'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'problem.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'eventid': '88101', 'objectid': '601', 'name': 'ICMP: Unavailable by ICMP ping', 'severity': '4', 'clock': '1764390000', 'acknowledged': '0'},
                            {'eventid': '88102', 'objectid': '602', 'name': 'ICMP: Unavailable by ICMP ping', 'severity': '4', 'clock': '1764390000', 'acknowledged': '0'},
                            {'eventid': '88103', 'objectid': '603', 'name': 'ICMP: Unavailable by ICMP ping', 'severity': '4', 'clock': '1764390000', 'acknowledged': '0'},
                            {'eventid': '88104', 'objectid': '604', 'name': 'ICMP: Unavailable by ICMP ping', 'severity': '4', 'clock': '1764390000', 'acknowledged': '0'},
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'triggerid': '601', 'hosts': [{'hostid': '20201', 'host': 'east-gw-node', 'name': 'East Gateway Node'}]},
                            {'triggerid': '602', 'hosts': [{'hostid': '20202', 'host': 'east-sw-01', 'name': 'East Switch 01'}]},
                            {'triggerid': '603', 'hosts': [{'hostid': '20203', 'host': 'east-pc-01', 'name': 'East PC 01'}]},
                            {'triggerid': '604', 'hosts': [{'hostid': '20204', 'host': 'east-other-01', 'name': 'East Device 01'}]},
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        sync_zabbix_inventory(user=self.admin_user, client=ZabbixClient_helper(session))

        # All 4 ZabbixProblem rows are shown on dashboard, but ONLY Router creates NetworkAlert + popups
        self.assertEqual(ZabbixProblem.objects.count(), 4)
        self.assertEqual(NetworkAlert.objects.count(), 1)
        router_alert = NetworkAlert.objects.get(zabbix_event_id='88101')
        self.assertEqual(router_alert.device_name, 'East Gateway Node')
        self.assertEqual(router_alert.ip_address, '198.51.100.1')
        self.assertEqual(router_alert.inventory_record, self.inv_east)
        self.assertEqual(router_alert.site_location, self.site_east)

        # Popup notification payload contains complete router/circuit/location fields and no non-router alerts
        self.client.force_login(self.admin_user)
        feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(feed['new_popups']), 1)
        popup = feed['new_popups'][0]
        self.assertEqual(popup['device_name'], 'East Gateway Node')
        self.assertEqual(popup['circuit_id'], 'AMI Collector MPLS')
        self.assertEqual(popup['ip_address'], '198.51.100.1')
        self.assertEqual(popup['division'], 'Eastern Grid (Sample)')
        self.assertEqual(popup['area_office'], 'Lagoon Basin')
        self.assertEqual(popup['district'], 'Batticaloa Demo')
        self.assertEqual(popup['site_name'], 'Demo Metering Depot East')
        self.assertIn('Unavailable by ICMP ping', popup['problem_description'])
        self.assertTrue(popup['detected_at'])
        self.client.post(
            feed['popup_ack_url'],
            data=json.dumps({'notification_ids': [popup['notification_id']]}),
            content_type='application/json',
        )

        # Legacy or non-router UserAlertNotification entries are also excluded from popup feed
        pc_host = ZabbixHost.objects.get(zabbix_host_id='20203')
        legacy_pc_alert = NetworkAlert.objects.create(
            zabbix_event_id='99988',
            zabbix_host=pc_host,
            device_name=pc_host.display_name,
            ip_address=pc_host.primary_ip,
            problem_description='Legacy PC alert',
            severity=ZabbixProblem.Severity.HIGH,
            alert_category=NetworkAlert.Category.CRITICAL,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=timezone.now(),
        )
        UserAlertNotification.objects.create(
            user=self.admin_user,
            alert=legacy_pc_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            popup_delivered=False,
        )
        feed_after = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(feed_after['new_popups'], [])
        self.assertEqual(len(feed_after['recent']), 1)

        # Router recovery generates recovery notification & popup (non-router recovery does not)
        rec_session = MagicMock()

        def rec_side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.31', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '20201',
                                'host': 'east-gw-node',
                                'name': 'East Gateway Node',
                                'status': '0',
                                'available': '1',
                                'interfaces': [{'interfaceid': '1', 'ip': '198.51.100.1', 'main': '1', 'type': '2', 'available': '1'}],
                                'hostgroups': [{'groupid': '10', 'name': 'Lagoon Basin'}],
                            },
                            {
                                'hostid': '20203',
                                'host': 'east-pc-01',
                                'name': 'East PC 01',
                                'status': '0',
                                'available': '1',
                                'interfaces': [{'interfaceid': '3', 'ip': '198.51.100.20', 'main': '1', 'type': '1', 'available': '1'}],
                                'hostgroups': [{'groupid': '12', 'name': 'Branch PCs'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if m == 'event.get':
                eventids = json.get('params', {}).get('eventids', [])
                if '88101' in eventids:
                    return _mock_rpc_response(
                        {
                            'jsonrpc': '2.0',
                            'result': [
                                {'eventid': '88101', 'r_eventid': '88151', 'clock': '1764390000'},
                                {'eventid': '99988', 'r_eventid': '99989', 'clock': '1764390000'},
                            ],
                            'id': json['id'],
                        }
                    )
                if '88151' in eventids:
                    return _mock_rpc_response(
                        {
                            'jsonrpc': '2.0',
                            'result': [
                                {'eventid': '88151', 'clock': '1764390420'},
                                {'eventid': '99989', 'clock': '1764390420'},
                            ],
                            'id': json['id'],
                        }
                    )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        rec_session.post.side_effect = rec_side_effect
        sync_zabbix_inventory(user=self.admin_user, client=ZabbixClient_helper(rec_session))

        feed_rec = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(feed_rec['new_popups']), 1)
        self.assertEqual(feed_rec['new_popups'][0]['tone'], 'recovery')
        self.assertEqual(feed_rec['new_popups'][0]['connectivity_label'], 'Connected')
        self.assertEqual(feed_rec['new_popups'][0]['severity'], 'High')
        self.assertEqual(feed_rec['new_popups'][0]['status'], 'Resolved')
        self.assertEqual(feed_rec['new_popups'][0]['device_name'], 'East Gateway Node')
        self.assertEqual(feed_rec['new_popups'][0]['circuit_id'], 'AMI Collector MPLS')
        self.assertEqual(feed_rec['new_popups'][0]['downtime_display'], '7m')

        # Dashboard renders updated alerts.js cache-buster and popup ack endpoint
        dash_resp = self.client.get(reverse('monitoring:dashboard'))
        self.assertContains(dash_resp, 'alerts.js?v=20261208b')
        self.assertContains(dash_resp, reverse('monitoring:notification_popup_delivered'))
        self.assertContains(dash_resp, 'name="csrf-token"')

    def test_13_device_inventory_dedup_unmanaged_switches_and_active_router_backfill(self):
        # Create an unclassified ZabbixHost with an active ZabbixProblem (simulating live DB before classification)
        zbx_gw = ZabbixHost.objects.create(
            zabbix_host_id='30101',
            host_code='kosgama-r',
            display_name='Kosgama_Stores_Dialog_R',
            primary_ip='10.238.99.1',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.DISCONNECTED,
            device_type=ZabbixHost.DeviceType.OTHER,
            device_type_source='Unclassified',
            active_problem_count=1,
            latest_problem_summary='ICMP: Unavailable by ICMP ping',
            latest_problem_severity=ZabbixProblem.Severity.HIGH,
        )
        ZabbixProblem.objects.create(
            event_id='147401',
            zabbix_host=zbx_gw,
            name='ICMP: Unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            occurred_at=timezone.now() - timedelta(minutes=15),
        )
        zbx_pc = ZabbixHost.objects.create(
            zabbix_host_id='30102',
            host_code='awissawella-pc-105',
            display_name='Awissawella_Pc_105',
            primary_ip='10.238.198.105',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
            device_type=ZabbixHost.DeviceType.OTHER,
            device_type_source='Unclassified',
        )
        # Active problem on PC must never produce popup notifications
        ZabbixProblem.objects.create(
            event_id='147402',
            zabbix_host=zbx_pc,
            name='ICMP: Unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            occurred_at=timezone.now() - timedelta(minutes=10),
        )

        # Viewer & Network Engineer cannot register, edit, or delete DeviceInventory
        for non_admin in (self.viewer_user, self.engineer_user):
            self.client.force_login(non_admin)
            self.assertEqual(self.client.get(reverse('monitoring:device_create')).status_code, 403)
            self.assertEqual(
                self.client.post(
                    reverse('monitoring:device_create'),
                    {'device_name': 'Unauthorized SW', 'device_type': DeviceInventory.DeviceType.SWITCH},
                ).status_code,
                403,
            )

        # Admin registers Router (matching zbx_gw by IP -> auto-links & backfills active router alert!)
        self.client.force_login(self.admin_user)
        r_resp = self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'Kosgama Stores Router',
                'device_type': DeviceInventory.DeviceType.ROUTER,
                'ip_address': '10.238.99.1',
                'site_location': self.site_east.pk,
                'inventory_record': self.inv_east.pk,
                'description': 'Primary branch router',
            },
        )
        self.assertRedirects(r_resp, reverse('monitoring:dashboard'))

        zbx_gw.refresh_from_db()
        self.assertEqual(zbx_gw.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(zbx_gw.device_type_source, 'Device Inventory')

        # Existing active router problem was backfilled into NetworkAlert + popup notifications
        alert = NetworkAlert.objects.get(zabbix_event_id='147401')
        self.assertEqual(alert.site_location, self.site_east)
        self.assertEqual(alert.inventory_record, self.inv_east)
        eng_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(eng_feed['new_popups']), 1)
        self.assertEqual(eng_feed['new_popups'][0]['device_name'], 'Kosgama_Stores_Dialog_R')
        self.assertEqual(eng_feed['new_popups'][0]['circuit_id'], 'AMI Collector MPLS')

        # Confirm browser popup delivery, then second poll does not duplicate popup
        self.client.post(
            eng_feed['popup_ack_url'],
            data=json.dumps({'notification_ids': [eng_feed['new_popups'][0]['notification_id']]}),
            content_type='application/json',
        )
        self.assertEqual(self.client.get(reverse('monitoring:notification_feed')).json()['new_popups'], [])

        # Admin registers Unmanaged Switch (no IP, no Zabbix host)
        sw_resp = self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'East Yard Unmanaged Switch 01',
                'device_type': DeviceInventory.DeviceType.SWITCH,
                'ip_address': '',
                'site_location': self.site_east.pk,
                'description': '24-port unmanaged L2 switch',
            },
        )
        self.assertRedirects(sw_resp, reverse('monitoring:dashboard'))

        # Admin registers PC (matching zbx_pc by IP -> linked automatically, counted ONCE, no PC alert!)
        pc_resp = self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'Office PC 105',
                'device_type': DeviceInventory.DeviceType.PC,
                'ip_address': '10.238.198.105',
                'site_location': self.site_east.pk,
            },
        )
        self.assertRedirects(pc_resp, reverse('monitoring:dashboard'))
        zbx_pc.refresh_from_db()
        self.assertEqual(zbx_pc.device_type, ZabbixHost.DeviceType.PC)
        self.assertFalse(NetworkAlert.objects.filter(zabbix_event_id='147402').exists())

        # PC requires IP address when unlinked
        bad_pc_resp = self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'PC Without IP',
                'device_type': DeviceInventory.DeviceType.PC,
                'ip_address': '',
            },
        )
        self.assertEqual(bad_pc_resp.status_code, 200)
        self.assertContains(bad_pc_resp, 'IP Address is required for PC / Computer records.')

        # Verify deduplicated totals on Monitor Dashboard
        # Note: self.host_router (20101, OTHER) + zbx_gw (30101, ROUTER, Disconnected) + zbx_pc (30102, PC, Connected) = 3 monitored hosts
        # Registered devices = 3 (Kosgama Router, Unmanaged Switch, Office PC 105)
        dash = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(dash.context['registered_total_devices'], 3)
        self.assertEqual(dash.context['total_monitored_devices'], 3)
        # Device Summary counts registered DeviceInventory records (1 Router, 1 Unmanaged Switch, 1 PC, 0 Other)
        # and excludes the unregistered ZabbixHost (self.host_router, OTHER)
        self.assertEqual(dash.context['device_type_counts'][DeviceInventory.DeviceType.ROUTER], 1)
        self.assertEqual(dash.context['device_type_counts'][DeviceInventory.DeviceType.SWITCH], 1)
        self.assertEqual(dash.context['device_type_counts'][DeviceInventory.DeviceType.PC], 1)
        self.assertEqual(dash.context['device_type_counts'][DeviceInventory.DeviceType.OTHER], 0)
        self.assertEqual(dash.context['zabbix_type_counts'][ZabbixHost.DeviceType.OTHER], 1)
        # Unmanaged switch is Not Monitored, NEVER Disconnected
        self.assertEqual(dash.context['connected_hosts'], 1)
        self.assertEqual(dash.context['disconnected_hosts'], 1)
        breakdown = {row['code']: row for row in dash.context['device_type_breakdown']}
        self.assertEqual(breakdown['SWITCH']['total_registered'], 1)
        self.assertEqual(breakdown['SWITCH']['connected'], 0)
        self.assertEqual(breakdown['SWITCH']['disconnected'], 0)
        self.assertEqual(breakdown['SWITCH']['not_monitored'], 1)
        self.assertEqual(breakdown['ROUTER']['total_registered'], 1)
        self.assertEqual(breakdown['ROUTER']['disconnected'], 1)
        self.assertEqual(breakdown['ROUTER']['connected'], 0)
        self.assertEqual(breakdown['ROUTER']['not_monitored'], 0)
        self.assertEqual(breakdown['PC']['total_registered'], 1)
        self.assertEqual(breakdown['PC']['connected'], 1)
        self.assertEqual(breakdown['PC']['disconnected'], 0)
        self.assertEqual(breakdown['PC']['not_monitored'], 0)
        self.assertEqual(breakdown['OTHER']['total_registered'], 0)
        # Reconcile every row and grand total
        for row in dash.context['device_type_breakdown']:
            self.assertEqual(
                row['connected'] + row['disconnected'] + row['not_monitored'],
                row['total_registered'],
            )
        self.assertEqual(
            dash.context['registered_connected_total']
            + dash.context['registered_disconnected_total']
            + dash.context['registered_not_monitored_total'],
            dash.context['registered_total_devices'],
        )

        # Future Zabbix sync preserves DeviceInventory classification on zbx_gw and zbx_pc
        sync_session = MagicMock()

        def sync_side_effect(url, json=None, headers=None, timeout=None, verify=None):
            m = json.get('method')
            if m == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '7.0.31', 'id': json['id']})
            if m == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '30101',
                                'host': 'kosgama-r',
                                'name': 'Kosgama_Stores_Dialog_R',
                                'status': '0',
                                'interfaces': [{'interfaceid': '1', 'ip': '10.238.99.1', 'main': '1', 'type': '1', 'available': '0'}],
                                'hostgroups': [{'groupid': '1', 'name': 'Kosgama-Stores'}],
                            },
                            {
                                'hostid': '30102',
                                'host': 'awissawella-pc-105',
                                'name': 'Awissawella_Pc_105',
                                'status': '0',
                                'interfaces': [{'interfaceid': '2', 'ip': '10.238.198.105', 'main': '1', 'type': '1', 'available': '0'}],
                                'hostgroups': [{'groupid': '2', 'name': 'Awissawella  Area Office'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        sync_session.post.side_effect = sync_side_effect
        sync_zabbix_inventory(user=self.admin_user, client=ZabbixClient_helper(sync_session))
        zbx_gw.refresh_from_db()
        zbx_pc.refresh_from_db()
        self.assertEqual(zbx_gw.device_type, ZabbixHost.DeviceType.ROUTER)
        self.assertEqual(zbx_pc.device_type, ZabbixHost.DeviceType.PC)

        # Edit & Delete registered switch cleanly as Admin
        sw_obj = DeviceInventory.objects.get(device_name='East Yard Unmanaged Switch 01')
        self.client.post(
            reverse('monitoring:device_edit', args=[sw_obj.pk]),
            {
                'device_name': 'East Yard Unmanaged Switch Core',
                'device_type': DeviceInventory.DeviceType.SWITCH,
                'ip_address': '',
                'site_location': self.site_east.pk,
                'description': 'Updated description',
            },
        )
        sw_obj.refresh_from_db()
        self.assertEqual(sw_obj.device_name, 'East Yard Unmanaged Switch Core')
        del_resp = self.client.post(reverse('monitoring:device_delete', args=[sw_obj.pk]))
        self.assertRedirects(del_resp, reverse('monitoring:dashboard'))
        self.assertFalse(DeviceInventory.objects.filter(pk=sw_obj.pk).exists())

    def test_14_qa_breakdown_reconciliation_roles_and_zabbix_outage(self):
        from apps.monitoring.zabbix_client import ZabbixConnectionError

        # Unregistered Zabbix hosts must NOT inflate Total Registered in Device Type Connectivity Breakdown
        zbx_unreg_switch = ZabbixHost.objects.create(
            zabbix_host_id='40101',
            host_code='unreg-core-sw',
            display_name='Unregistered Core Switch',
            primary_ip='10.238.198.250',
            device_type=ZabbixHost.DeviceType.SWITCH,
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
        )
        # Validly monitored hosts to link with registered devices
        zbx_r_ok = ZabbixHost.objects.create(
            zabbix_host_id='40102',
            host_code='qa-router-ok',
            display_name='QA Router Connected',
            primary_ip='10.238.99.2',
            device_type=ZabbixHost.DeviceType.ROUTER,
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
        )
        zbx_sw_managed = ZabbixHost.objects.create(
            zabbix_host_id='40103',
            host_code='qa-sw-managed',
            display_name='QA Managed Switch 01',
            primary_ip='10.238.198.20',
            device_type=ZabbixHost.DeviceType.SWITCH,
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
        )
        zbx_sw_disabled = ZabbixHost.objects.create(
            zabbix_host_id='40104',
            host_code='qa-sw-disabled',
            display_name='QA Disabled Switch',
            primary_ip='10.238.198.21',
            device_type=ZabbixHost.DeviceType.SWITCH,
            monitoring_status=ZabbixHost.MonitoringStatus.DISABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.UNKNOWN,
        )
        zbx_pc_down = ZabbixHost.objects.create(
            zabbix_host_id='40105',
            host_code='qa-pc-down',
            display_name='QA Office PC Down',
            primary_ip='10.238.198.110',
            device_type=ZabbixHost.DeviceType.PC,
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.DISCONNECTED,
        )
        zbx_other_no_icmp = ZabbixHost.objects.create(
            zabbix_host_id='40106',
            host_code='qa-ups-unknown',
            display_name='QA Branch UPS',
            primary_ip='10.238.198.120',
            device_type=ZabbixHost.DeviceType.OTHER,
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.UNKNOWN,
        )

        # Register existing baseline + all 4 types via Admin + direct records
        self.client.force_login(self.admin_user)
        existing_router = DeviceInventory.objects.create(
            device_name='QA Connected Router',
            device_type=DeviceInventory.DeviceType.ROUTER,
            ip_address='10.238.99.2',
            site_location=self.site_east,
            zabbix_host=zbx_r_ok,
            created_by=self.admin_user,
            updated_by=self.admin_user,
        )
        # Managed Switch (linked -> Connected)
        self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'QA Managed Access Switch',
                'device_type': DeviceInventory.DeviceType.SWITCH,
                'is_unmanaged': '',
                'ip_address': '10.238.198.20',
                'site_location': self.site_east.pk,
                'zabbix_host': zbx_sw_managed.pk,
            },
        )
        # Unmanaged Switch via UI POST (no IP, is_unmanaged=True -> Not Monitored)
        self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'QA Floor Unmanaged Switch',
                'device_type': DeviceInventory.DeviceType.SWITCH,
                'is_unmanaged': 'on',
                'ip_address': '',
                'site_location': self.site_east.pk,
            },
        )
        # Disabled Zabbix Switch (linked but disabled -> Not Monitored)
        DeviceInventory.objects.create(
            device_name='QA Disabled Managed Switch',
            device_type=DeviceInventory.DeviceType.SWITCH,
            ip_address='10.238.198.21',
            site_location=self.site_east,
            zabbix_host=zbx_sw_disabled,
            created_by=self.admin_user,
        )
        # PC Down (linked & Disconnected -> Disconnected)
        DeviceInventory.objects.create(
            device_name='QA Offline Workstation',
            device_type=DeviceInventory.DeviceType.PC,
            ip_address='10.238.198.110',
            site_location=self.site_east,
            zabbix_host=zbx_pc_down,
            created_by=self.admin_user,
        )
        # Other with missing ICMP data (linked, UNKNOWN -> Not Monitored, NEVER Disconnected)
        DeviceInventory.objects.create(
            device_name='QA UPS Unit',
            device_type=DeviceInventory.DeviceType.OTHER,
            ip_address='10.238.198.120',
            site_location=self.site_east,
            zabbix_host=zbx_other_no_icmp,
            created_by=self.admin_user,
        )
        # Duplicate IP prevention check
        dup_resp = self.client.post(
            reverse('monitoring:device_create'),
            {
                'device_name': 'Duplicate Router',
                'device_type': DeviceInventory.DeviceType.ROUTER,
                'ip_address': '10.238.99.2',
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertContains(dup_resp, 'Another registered device already uses this IP address.')

        # Admin visibility & full breakdown reconciliation check
        admin_dash = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(admin_dash.status_code, 200)
        self.assertContains(admin_dash, 'Registered Device Inventory (6)')
        self.assertContains(admin_dash, '+ Register Device')
        self.assertContains(admin_dash, 'QA Floor Unmanaged Switch')
        self.assertContains(admin_dash, 'Unmanaged / Not Monitored')

        bd = {r['code']: r for r in admin_dash.context['device_type_breakdown']}
        # Router: 1 registered (Connected=1, Disconnected=0, Not Monitored=0)
        self.assertEqual(bd['ROUTER'], {'code': 'ROUTER', 'label': 'Router', 'total_registered': 1, 'connected': 1, 'disconnected': 0, 'not_monitored': 0})
        # Switch: 3 registered (1 Managed Connected, 1 Unmanaged Not Monitored, 1 Disabled Not Monitored) - unregistered Zabbix switch excluded!
        self.assertEqual(bd['SWITCH'], {'code': 'SWITCH', 'label': 'Switch', 'total_registered': 3, 'connected': 1, 'disconnected': 0, 'not_monitored': 2})
        # PC: 1 registered (Disconnected=1)
        self.assertEqual(bd['PC'], {'code': 'PC', 'label': 'PC / Computer', 'total_registered': 1, 'connected': 0, 'disconnected': 1, 'not_monitored': 0})
        # Other: 1 registered (UNKNOWN ICMP -> Not Monitored=1)
        self.assertEqual(bd['OTHER'], {'code': 'OTHER', 'label': 'Other', 'total_registered': 1, 'connected': 0, 'disconnected': 0, 'not_monitored': 1})

        self.assertEqual(admin_dash.context['registered_total_devices'], 6)
        self.assertEqual(admin_dash.context['registered_connected_total'], 2)
        self.assertEqual(admin_dash.context['registered_disconnected_total'], 1)
        self.assertEqual(admin_dash.context['registered_not_monitored_total'], 3)
        self.assertEqual(
            admin_dash.context['device_type_counts'],
            {'ROUTER': 1, 'SWITCH': 3, 'PC': 1, 'OTHER': 1},
        )

        # Network Engineer & Viewer role isolation checks
        dev_sample = DeviceInventory.objects.get(device_name='QA Floor Unmanaged Switch')
        for non_admin in (self.engineer_user, self.viewer_user):
            self.client.force_login(non_admin)
            role_dash = self.client.get(reverse('monitoring:dashboard'))
            self.assertEqual(role_dash.status_code, 200)
            self.assertContains(role_dash, 'Device Type Connectivity Breakdown')
            self.assertContains(role_dash, 'Monitored Devices')
            self.assertNotContains(role_dash, 'Registered Device Inventory')
            self.assertNotContains(role_dash, 'id="registered-devices"')
            self.assertNotContains(role_dash, '+ Register Device')
            self.assertNotContains(role_dash, 'QA Floor Unmanaged Switch')
            self.assertEqual(role_dash.context['registered_devices'], [])

            # Direct device CRUD URLs blocked with 403 Forbidden
            for url_name, url_args in (
                ('monitoring:device_create', []),
                ('monitoring:device_edit', [dev_sample.pk]),
                ('monitoring:device_delete', [dev_sample.pk]),
            ):
                resp_get = self.client.get(reverse(url_name, args=url_args))
                self.assertEqual(resp_get.status_code, 403)
                resp_post = self.client.post(reverse(url_name, args=url_args))
                self.assertEqual(resp_post.status_code, 403)

        # Simulate Zabbix API unavailable: cached Connected/Not Monitored MUST NOT become Disconnected!
        self.client.force_login(self.admin_user)
        failing_client = MagicMock()
        failing_client.get_api_version.side_effect = ZabbixConnectionError('Network unreachable')
        sync_res = sync_zabbix_inventory(user=self.admin_user, client=failing_client)
        self.assertEqual(sync_res.status, ZabbixSyncStatus.Status.UNAVAILABLE)

        after_outage = self.client.get(reverse('monitoring:dashboard'))
        self.assertTrue(after_outage.context['is_stale_data'])
        bd_outage = {r['code']: r for r in after_outage.context['device_type_breakdown']}
        self.assertEqual(bd_outage['ROUTER']['connected'], 1)
        self.assertEqual(bd_outage['ROUTER']['disconnected'], 0)
        self.assertEqual(bd_outage['SWITCH']['not_monitored'], 2)
        self.assertEqual(bd_outage['OTHER']['not_monitored'], 1)

        # Existing record ownership preserved intact
        existing_router.refresh_from_db()
        self.assertEqual(existing_router.created_by_id, self.admin_user.pk)
        self.assertEqual(existing_router.zabbix_host_id, zbx_r_ok.pk)
        self.assertTrue(ZabbixHost.objects.filter(pk=zbx_unreg_switch.pk).exists())

    def test_15_monitor_filters_exclude_sample_sites_and_reflect_new_inventory_area_offices(self):
        from apps.monitoring.forms import AlertHistoryFilterForm, DeviceInventoryForm, MonitorFilterForm, ZabbixHostMappingForm

        # Sample site & empty-area site must NOT appear; duplicate real area offices must be deduplicated
        SiteLocation.objects.create(
            division='Sample Grid',
            area_office='Sample Demo Area',
            district='Demo Dist',
            site_name='Demo Sample Site',
            is_sample=True,
        )
        SiteLocation.objects.create(
            division='Division 03',
            area_office='',
            district='Colombo',
            site_name='Blank Area Site',
            is_sample=False,
        )
        SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana Site 1',
            is_sample=False,
        )
        SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana Site 2',
            is_sample=False,
        )

        self.client.force_login(self.viewer_user)
        resp_before = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(resp_before.status_code, 200)
        area_choices = [v for v, _ in resp_before.context['filter_form'].fields['area_office'].choices if v]
        self.assertIn('Horana', area_choices)
        self.assertEqual(area_choices.count('Horana'), 1)
        self.assertNotIn('Sample Demo Area', area_choices)
        self.assertNotIn('', area_choices)
        self.assertNotContains(resp_before, 'Sample Demo Area')

        # Adding a new Inventory record automatically makes the new Area Office available in Monitor dropdown
        self.client.force_login(self.admin_user)
        self.client.post(
            reverse('inventory_manage:create'),
            {
                'division': 'Division 03',
                'area_office': 'Homagama New Area',
                'district': 'Colombo',
                'site_name': 'Homagama New Site',
                'address': 'Highlevel Rd, Homagama',
                'connection_name': 'CKT-HOM-01',
                'provider': 'SLT',
                'connection_type': NetworkInventory.ConnectionType.FIBER,
                'ip_range': '10.248.0.0/24',
                'gateway_ip': '10.248.0.1',
            },
        )
        resp_after = self.client.get(reverse('monitoring:dashboard'))
        area_after = [v for v, _ in resp_after.context['filter_form'].fields['area_office'].choices if v]
        self.assertIn('Homagama New Area', area_after)
        self.assertNotIn('Sample Demo Area', area_after)

        # Verify AlertHistoryFilterForm cascading & Mapping/Device forms exclude sample records
        ah_form = AlertHistoryFilterForm(initial={'area_office': 'Horana', 'district': 'InvalidDist'})
        self.assertEqual([v for v, _ in ah_form.fields['district'].choices if v], ['Colombo'])
        self.assertEqual(ah_form.initial['district'], '')

        map_form = ZabbixHostMappingForm(can_assign_device_type=True)
        self.assertFalse(map_form.fields['site_location'].queryset.filter(is_sample=True).exists())
        dev_form = DeviceInventoryForm()
        self.assertFalse(dev_form.fields['site_location'].queryset.filter(is_sample=True).exists())
        self.assertFalse(dev_form.fields['inventory_record'].queryset.filter(is_sample=True).exists())


def ZabbixClient_helper(session):
    from apps.monitoring.zabbix_client import ZabbixClient

    return ZabbixClient(
        api_url='https://zabbix.example.local/api_jsonrpc.php',
        api_token='secret-test-token',
        timeout=5,
        session=session,
    )


class SyncZabbixCommandTests(TestCase):
    def test_sync_zabbix_command_raises_command_error_on_failure_and_succeeds_when_connected(self):
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import CommandError, call_command

        ok_status = ZabbixSyncStatus(
            status=ZabbixSyncStatus.Status.CONNECTED,
            message='Synced 2 hosts cleanly.',
        )
        with patch('apps.monitoring.management.commands.sync_zabbix.sync_zabbix_inventory', return_value=ok_status):
            stdout = StringIO()
            call_command('sync_zabbix', stdout=stdout)
            self.assertIn('[Connected] Synced 2 hosts cleanly.', stdout.getvalue())

        err_status = ZabbixSyncStatus(
            status=ZabbixSyncStatus.Status.UNAVAILABLE,
            message='Zabbix API timed out.',
        )
        with patch('apps.monitoring.management.commands.sync_zabbix.sync_zabbix_inventory', return_value=err_status):
            with self.assertRaises(CommandError) as ctx:
                call_command('sync_zabbix')
            self.assertIn('[Server Unavailable] Zabbix API timed out.', str(ctx.exception))


class IndependentRouterPopupLifecycleTests(TestCase):
    """
    Verify independent single-router DOWN and RECOVERY popup notifications within the same
    Area Office, non-router exclusion, deferred browser delivery confirmation, and RBAC/prefs.
    """

    def setUp(self):
        self.password = 'EdlRouterTest!2026'
        self.admin_user = User.objects.create_user(
            username='rtr_admin',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='rtr_eng',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='rtr_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )
        self.site_horana = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Kalutara',
            site_name='Horana Area Office',
            is_sample=False,
        )
        self.site_kosgama = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Kosgama Stores',
            is_sample=False,
        )
        self.inv_horana = NetworkInventory.objects.create(
            site_location=self.site_horana,
            division='Division 03',
            area_office='Horana',
            district='Kalutara',
            site_name='Horana Area Office',
            connection_name='CIR-HOR-01',
            provider='SLT',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.238.214.0/24',
            gateway_ip='10.238.214.1',
            is_sample=False,
        )

    @staticmethod
    def _build_client(
        *,
        r1_down: bool = False,
        r2_down: bool = False,
        pc_down: bool = False,
        r1_recovered: bool = False,
        r2_recovered: bool = False,
    ):
        session = MagicMock()

        def side_effect(url, json=None, headers=None, timeout=None, verify=None):
            method = json.get('method')
            if method == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if method == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '5001',
                                'host': 'horana-router-01',
                                'name': 'Horana_Router_01',
                                'status': '0',
                                'available': '0',
                                'interfaces': [{'interfaceid': '1', 'ip': '10.238.214.1', 'main': '1', 'type': '1', 'available': '0'}],
                                'groups': [{'groupid': '20', 'name': 'Horana Area Office'}],
                                'tags': [{'tag': 'device_type', 'value': 'router'}],
                            },
                            {
                                'hostid': '5002',
                                'host': 'kosgama-dialog-r',
                                'name': 'Kosgama_Stores_Dialog_R',
                                'status': '0',
                                'available': '0',
                                'interfaces': [{'interfaceid': '2', 'ip': '10.238.99.1', 'main': '1', 'type': '1', 'available': '0'}],
                                'groups': [{'groupid': '20', 'name': 'Horana Area Office'}],
                                'tags': [{'tag': 'device_type', 'value': 'router'}],
                            },
                            {
                                'hostid': '5003',
                                'host': 'horana-pc-01',
                                'name': 'Horana_Area_Office_Pc_01',
                                'status': '0',
                                'available': '0',
                                'interfaces': [{'interfaceid': '3', 'ip': '10.238.214.46', 'main': '1', 'type': '1', 'available': '0'}],
                                'groups': [{'groupid': '20', 'name': 'Horana Area Office'}],
                                'tags': [{'tag': 'device_type', 'value': 'pc'}],
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'itemid': '9001',
                                'hostid': '5001',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0' if r1_down else '1',
                                'lastclock': '1764390000',
                            },
                            {
                                'itemid': '9002',
                                'hostid': '5002',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0' if r2_down else '1',
                                'lastclock': '1764390000',
                            },
                            {
                                'itemid': '9003',
                                'hostid': '5003',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0' if pc_down else '1',
                                'lastclock': '1764390000',
                            },
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'problem.get':
                probs = []
                if r1_down:
                    probs.append(
                        {
                            'eventid': '60001',
                            'objectid': '70001',
                            'name': 'ICMP: Unavailable by ICMP ping',
                            'severity': '4',
                            'clock': '1764390000',
                            'acknowledged': '0',
                        }
                    )
                if r2_down:
                    probs.append(
                        {
                            'eventid': '60002',
                            'objectid': '70002',
                            'name': 'ICMP: Unavailable by ICMP ping',
                            'severity': '4',
                            'clock': '1764390060',
                            'acknowledged': '0',
                        }
                    )
                if pc_down:
                    probs.append(
                        {
                            'eventid': '60003',
                            'objectid': '70003',
                            'name': 'ICMP: Unavailable by ICMP ping',
                            'severity': '4',
                            'clock': '1764390060',
                            'acknowledged': '0',
                        }
                    )
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': probs, 'id': json['id']})
            if method == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {'triggerid': '70001', 'hosts': [{'hostid': '5001', 'host': 'horana-router-01', 'name': 'Horana_Router_01'}]},
                            {'triggerid': '70002', 'hosts': [{'hostid': '5002', 'host': 'kosgama-dialog-r', 'name': 'Kosgama_Stores_Dialog_R'}]},
                            {'triggerid': '70003', 'hosts': [{'hostid': '5003', 'host': 'horana-pc-01', 'name': 'Horana_Area_Office_Pc_01'}]},
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'event.get':
                eventids = json.get('params', {}).get('eventids', [])
                if '60001' in eventids or '60002' in eventids:
                    res = []
                    if '60001' in eventids:
                        res.append({'eventid': '60001', 'r_eventid': '61001' if r1_recovered else '0', 'clock': '1764390000'})
                    if '60002' in eventids:
                        res.append({'eventid': '60002', 'r_eventid': '61002' if r2_recovered else '0', 'clock': '1764390060'})
                    return _mock_rpc_response({'jsonrpc': '2.0', 'result': res, 'id': json['id']})
                rec_res = []
                if '61001' in eventids:
                    rec_res.append({'eventid': '61001', 'clock': '1764390300'})
                if '61002' in eventids:
                    rec_res.append({'eventid': '61002', 'clock': '1764390420'})
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': rec_res, 'id': json['id']})
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        session.post.side_effect = side_effect
        return ZabbixClient_helper(session)

    def test_single_router_down_and_recovery_independent_of_area_office_and_other_devices(self):
        # 1. Single router goes DOWN while another router in same Area Office stays UP; non-router PC also goes DOWN
        sync_zabbix_inventory(
            user=self.admin_user,
            client=self._build_client(r1_down=True, r2_down=False, pc_down=True),
        )
        self.assertEqual(NetworkAlert.objects.count(), 1)
        alert_r1 = NetworkAlert.objects.get(zabbix_event_id='60001')
        self.assertEqual(alert_r1.device_name, 'Horana_Router_01')
        self.assertEqual(alert_r1.site_location.area_office, 'Horana')
        self.assertEqual(alert_r1.site_location, self.site_horana)
        self.assertEqual(alert_r1.status, NetworkAlert.Status.ACTIVE)

        # Repeated sync must not duplicate alert or notifications
        sync_zabbix_inventory(
            user=self.admin_user,
            client=self._build_client(r1_down=True, r2_down=False, pc_down=True),
        )
        self.assertEqual(NetworkAlert.objects.count(), 1)
        self.assertEqual(
            UserAlertNotification.objects.filter(
                user=self.admin_user,
                alert=alert_r1,
                notification_type=UserAlertNotification.NotificationType.PROBLEM,
            ).count(),
            1,
        )

        # 2. Second router in same Area Office goes DOWN independently
        sync_zabbix_inventory(
            user=self.admin_user,
            client=self._build_client(r1_down=True, r2_down=True, pc_down=True),
        )
        self.assertEqual(NetworkAlert.objects.count(), 2)
        alert_r2 = NetworkAlert.objects.get(zabbix_event_id='60002')
        self.assertEqual(alert_r2.device_name, 'Kosgama_Stores_Dialog_R')
        self.assertEqual(alert_r2.status, NetworkAlert.Status.ACTIVE)

        # Popup API returns both router DOWN alerts without consuming popup_delivered prior to confirmation
        self.client.force_login(self.admin_user)
        feed_1 = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(feed_1['new_popups']), 2)
        self.assertEqual({p['device_name'] for p in feed_1['new_popups']}, {'Horana_Router_01', 'Kosgama_Stores_Dialog_R'})
        self.assertEqual(feed_1['new_popups'][0]['area_office'], 'Horana')
        self.assertEqual(feed_1['new_popups'][0]['connectivity_label'], 'Disconnected')
        self.assertEqual(feed_1['new_popups'][0]['tone'], 'critical')
        self.assertEqual(feed_1['new_popups'][0]['severity'], 'High')
        self.assertEqual(feed_1['new_popups'][0]['status'], 'Active')

        # Unconfirmed retry still returns both popups; after browser delivery ack, they stop repeating
        self.assertEqual(len(self.client.get(reverse('monitoring:notification_feed')).json()['new_popups']), 2)
        self.client.post(
            feed_1['popup_ack_url'],
            data=json.dumps({'notification_ids': [p['notification_id'] for p in feed_1['new_popups']]}),
            content_type='application/json',
        )
        self.assertEqual(self.client.get(reverse('monitoring:notification_feed')).json()['new_popups'], [])

        # 3. First router recovers while second router remains DOWN -> ONLY first router resolves & emits RECOVERY
        sync_zabbix_inventory(
            user=self.admin_user,
            client=self._build_client(r1_down=False, r2_down=True, pc_down=True, r1_recovered=True),
        )
        alert_r1.refresh_from_db()
        alert_r2.refresh_from_db()
        self.assertEqual(alert_r1.status, NetworkAlert.Status.RESOLVED)
        self.assertEqual(alert_r1.downtime_seconds, 300)
        self.assertEqual(alert_r2.status, NetworkAlert.Status.ACTIVE)

        rec_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(rec_feed['new_popups']), 1)
        self.assertEqual(rec_feed['new_popups'][0]['notification_type'], 'RECOVERY')
        self.assertEqual(rec_feed['new_popups'][0]['connectivity_label'], 'Connected')
        self.assertEqual(rec_feed['new_popups'][0]['tone'], 'recovery')
        self.assertEqual(rec_feed['new_popups'][0]['severity'], 'High')
        self.assertEqual(rec_feed['new_popups'][0]['status'], 'Resolved')
        self.assertEqual(rec_feed['new_popups'][0]['device_name'], 'Horana_Router_01')
        self.assertEqual(rec_feed['new_popups'][0]['downtime_display'], '5m')

        # Alert History & Detail preserve Active/Resolved statuses and original High Zabbix severity
        hist_resp = self.client.get(reverse('monitoring:alert_history'))
        self.assertContains(hist_resp, 'High')
        self.assertContains(hist_resp, 'Active')
        self.assertContains(hist_resp, 'Resolved')
        det_resp = self.client.get(reverse('monitoring:alert_detail', args=[alert_r1.pk]))
        self.assertContains(det_resp, 'High')
        self.assertContains(det_resp, 'Resolved')

        # 4. Respect popup_enabled=False preference and Viewer RBAC restrictions
        self.client.force_login(self.viewer_user)
        pref_resp = self.client.post(
            reverse('monitoring:notification_preferences'),
            data=json.dumps({'popup_enabled': False}),
            content_type='application/json',
        )
        self.assertEqual(pref_resp.status_code, 200)
        viewer_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertFalse(viewer_feed['popup_enabled'])
        self.assertEqual(viewer_feed['new_popups'], [])
        self.assertEqual(len(viewer_feed['recent']), 3)
        self.assertEqual(
            self.client.post(reverse('monitoring:alert_acknowledge', args=[alert_r2.pk])).status_code,
            403,
        )

        # Engineer can still receive popups & acknowledge active second router alert
        self.client.force_login(self.engineer_user)
        eng_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(eng_feed['new_popups']), 3)
        self.assertTrue(eng_feed['new_popups'][1]['can_acknowledge'])
        ack_alert_resp = self.client.post(
            reverse('monitoring:alert_acknowledge', args=[alert_r2.pk]),
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(ack_alert_resp.status_code, 200)
        self.assertTrue(ack_alert_resp.json()['ok'])

    def test_popup_frontend_wiring_read_count_filter_and_reoutage_after_recovery(self):
        from pathlib import Path
        from django.conf import settings

        # Verify dashboard renders notification container, CSRF meta, popup ack endpoint, and alerts.js
        self.client.force_login(self.admin_user)
        dash_resp = self.client.get(reverse('monitoring:dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'id="edlNotificationCenter"')
        self.assertContains(dash_resp, 'id="edlAlertToastContainer"')
        self.assertContains(dash_resp, reverse('monitoring:notification_popup_delivered'))
        self.assertContains(dash_resp, 'id="edlSyncStatusNotice"')
        self.assertContains(dash_resp, 'id="edlNotifErrorDot"')
        self.assertContains(dash_resp, 'alerts.js?v=20261228h')

        alerts_js = (Path(settings.FRONTEND_DIR) / 'static' / 'js' / 'alerts.js').read_text(encoding='utf-8')
        self.assertIn("'Disconnected'", alerts_js)
        self.assertIn("'Connected'", alerts_js)
        self.assertIn('Router Disconnected', alerts_js)
        self.assertIn('Router Connectivity Recovered', alerts_js)
        self.assertIn('text-bg-danger', alerts_js)
        self.assertIn('text-bg-success', alerts_js)
        self.assertIn('item.severity', alerts_js)
        self.assertIn('MAX_VISIBLE_POPUPS = 4', alerts_js)
        self.assertIn('RECOVERY_AUTO_DISMISS_MS = 12000', alerts_js)
        self.assertIn('visibilitychange', alerts_js)
        self.assertNotIn('edl_shown_popup_keys', alerts_js)
        self.assertNotIn('`${item.severity} Router Alert`', alerts_js)

        # Create a legacy non-router unread notification + one real router notification
        other_host = ZabbixHost.objects.create(
            zabbix_host_id='5999',
            host_code='legacy-other',
            display_name='Legacy Other Host',
            primary_ip='10.238.250.10',
            device_type=ZabbixHost.DeviceType.OTHER,
        )
        other_alert = NetworkAlert.objects.create(
            zabbix_event_id='69991',
            zabbix_host=other_host,
            device_name='Legacy Other Host',
            ip_address='10.238.250.10',
            problem_description='ICMP: Unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=timezone.now(),
        )
        UserAlertNotification.objects.create(
            user=self.admin_user,
            alert=other_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            is_read=False,
            popup_delivered=False,
        )

        # Router goes DOWN -> alert created -> mark read returns router-only unread_count (0, ignoring OTHER)
        sync_zabbix_inventory(user=self.admin_user, client=self._build_client(r1_down=True))
        r1_alert = NetworkAlert.objects.get(zabbix_event_id='60001')
        r1_notif = UserAlertNotification.objects.get(
            user=self.admin_user,
            alert=r1_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
        )
        read_resp = self.client.post(reverse('monitoring:notification_read', args=[r1_notif.pk]))
        self.assertEqual(read_resp.status_code, 200)
        self.assertEqual(read_resp.json()['unread_count'], 0)

        # Router recovers (event 60001 -> r_event 61001) and immediately has a new outage (event 60009)
        reoutage_session = MagicMock()

        def reoutage_side_effect(url, json=None, headers=None, timeout=None, verify=None):
            method = json.get('method')
            if method == 'apiinfo.version':
                return _mock_rpc_response({'jsonrpc': '2.0', 'result': '6.0.49', 'id': json['id']})
            if method == 'host.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'hostid': '5001',
                                'host': 'horana-router-01',
                                'name': 'Horana_Router_01',
                                'status': '0',
                                'available': '0',
                                'interfaces': [{'interfaceid': '1', 'ip': '10.238.214.1', 'main': '1', 'type': '1', 'available': '0'}],
                                'groups': [{'groupid': '20', 'name': 'Horana Area Office'}],
                                'tags': [{'tag': 'device_type', 'value': 'router'}],
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'item.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'itemid': '9001',
                                'hostid': '5001',
                                'name': 'ICMP ping',
                                'key_': 'icmpping',
                                'status': '0',
                                'state': '0',
                                'lastvalue': '0',
                                'lastclock': '1764390500',
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'problem.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [
                            {
                                'eventid': '60009',
                                'objectid': '70001',
                                'name': 'ICMP: Unavailable by ICMP ping',
                                'severity': '4',
                                'clock': '1764390500',
                                'acknowledged': '0',
                            }
                        ],
                        'id': json['id'],
                    }
                )
            if method == 'trigger.get':
                return _mock_rpc_response(
                    {
                        'jsonrpc': '2.0',
                        'result': [{'triggerid': '70001', 'hosts': [{'hostid': '5001', 'host': 'horana-router-01', 'name': 'Horana_Router_01'}]}],
                        'id': json['id'],
                    }
                )
            if method == 'event.get':
                eventids = json.get('params', {}).get('eventids', [])
                if '60001' in eventids:
                    return _mock_rpc_response(
                        {'jsonrpc': '2.0', 'result': [{'eventid': '60001', 'r_eventid': '61001', 'clock': '1764390000'}], 'id': json['id']}
                    )
                if '61001' in eventids:
                    return _mock_rpc_response({'jsonrpc': '2.0', 'result': [{'eventid': '61001', 'clock': '1764390300'}], 'id': json['id']})
            return _mock_rpc_response({'jsonrpc': '2.0', 'result': [], 'id': json['id']})

        reoutage_session.post.side_effect = reoutage_side_effect
        sync_zabbix_inventory(user=self.admin_user, client=ZabbixClient_helper(reoutage_session))

        r1_alert.refresh_from_db()
        self.assertEqual(r1_alert.status, NetworkAlert.Status.RESOLVED)
        new_alert = NetworkAlert.objects.get(zabbix_event_id='60009')
        self.assertEqual(new_alert.status, NetworkAlert.Status.ACTIVE)
        feed = self.client.get(reverse('monitoring:notification_feed')).json()
        notif_types = {(p['alert_id'], p['notification_type']) for p in feed['new_popups']}
        self.assertIn((str(r1_alert.pk), 'PROBLEM'), notif_types)
        self.assertIn((str(r1_alert.pk), 'RECOVERY'), notif_types)
        self.assertIn((str(new_alert.pk), 'PROBLEM'), notif_types)

    def test_fifo_four_item_batch_drain_recent_limit_and_active_ids(self):
        router_host = ZabbixHost.objects.create(
            zabbix_host_id='8101',
            host_code='queue-router-01',
            display_name='Queue_Router_01',
            primary_ip='10.238.220.1',
            device_type=ZabbixHost.DeviceType.ROUTER,
        )
        base_time = timezone.now() - timedelta(minutes=20)
        created_notifs = []
        for idx in range(10):
            alert = NetworkAlert.objects.create(
                zabbix_event_id=f'8800{idx}',
                zabbix_host=router_host,
                device_name=f'Queue_Router_{idx:02d}',
                ip_address='10.238.220.1',
                problem_description='ICMP: Unavailable by ICMP ping',
                severity=ZabbixProblem.Severity.HIGH,
                alert_category=NetworkAlert.Category.CRITICAL,
                status=NetworkAlert.Status.ACTIVE,
                detected_at=base_time + timedelta(seconds=idx * 10),
            )
            notif = UserAlertNotification.objects.create(
                user=self.admin_user,
                alert=alert,
                notification_type=UserAlertNotification.NotificationType.PROBLEM,
                is_read=False,
                popup_delivered=False,
            )
            UserAlertNotification.objects.filter(pk=notif.pk).update(
                created_at=base_time + timedelta(seconds=idx * 10)
            )
            created_notifs.append(notif)

        self.client.force_login(self.admin_user)

        # Batch 1 returns first 4 FIFO items cleanly with overflow count = 6
        feed1 = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(feed1['new_popups']), 4)
        self.assertEqual(feed1['pending_popup_count'], 10)
        self.assertEqual(feed1['overflow_popup_count'], 6)
        self.assertEqual(
            [p['device_name'] for p in feed1['new_popups']],
            ['Queue_Router_00', 'Queue_Router_01', 'Queue_Router_02', 'Queue_Router_03'],
        )
        self.assertEqual(feed1['unread_count'], 10)

        # Passing active_ids skips currently mounted popups without marking them delivered
        active_ids_qs = ','.join(p['notification_id'] for p in feed1['new_popups'])
        feed_with_active = self.client.get(
            f"{reverse('monitoring:notification_feed')}?active_ids={active_ids_qs}"
        ).json()
        self.assertEqual(
            [p['device_name'] for p in feed_with_active['new_popups']],
            ['Queue_Router_04', 'Queue_Router_05', 'Queue_Router_06', 'Queue_Router_07'],
        )
        self.assertEqual(
            UserAlertNotification.objects.filter(user=self.admin_user, popup_delivered=False).count(),
            10,
        )

        # Acknowledge batch 1 -> batch 2 delivers items 4..7
        ack_url = reverse('monitoring:notification_popup_delivered')
        self.client.post(
            ack_url,
            data=json.dumps({'notification_ids': [p['notification_id'] for p in feed1['new_popups']]}),
            content_type='application/json',
        )
        feed2 = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(
            [p['device_name'] for p in feed2['new_popups']],
            ['Queue_Router_04', 'Queue_Router_05', 'Queue_Router_06', 'Queue_Router_07'],
        )
        self.assertEqual(feed2['pending_popup_count'], 6)
        self.assertEqual(feed2['overflow_popup_count'], 2)

        # Acknowledge batch 2 -> batch 3 delivers remaining items 8..9
        self.client.post(
            ack_url,
            data=json.dumps({'notification_ids': [p['notification_id'] for p in feed2['new_popups']]}),
            content_type='application/json',
        )
        feed3 = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(
            [p['device_name'] for p in feed3['new_popups']],
            ['Queue_Router_08', 'Queue_Router_09'],
        )
        self.assertEqual(feed3['pending_popup_count'], 2)
        self.assertEqual(feed3['overflow_popup_count'], 0)

        # Unread status remains preserved for all 10 alerts
        self.assertEqual(feed3['unread_count'], 10)

    def test_notification_center_returns_up_to_30_recent_items(self):
        router_host = ZabbixHost.objects.create(
            zabbix_host_id='8102',
            host_code='recent-router-01',
            display_name='Recent_Router_01',
            primary_ip='10.238.220.2',
            device_type=ZabbixHost.DeviceType.ROUTER,
        )
        now = timezone.now()
        for idx in range(34):
            alert = NetworkAlert.objects.create(
                zabbix_event_id=f'8810{idx}',
                zabbix_host=router_host,
                device_name=f'Recent_Router_{idx:02d}',
                ip_address='10.238.220.2',
                problem_description='ICMP: Unavailable by ICMP ping',
                severity=ZabbixProblem.Severity.HIGH,
                status=NetworkAlert.Status.ACTIVE,
                detected_at=now - timedelta(minutes=1),
            )
            UserAlertNotification.objects.create(
                user=self.admin_user,
                alert=alert,
                notification_type=UserAlertNotification.NotificationType.PROBLEM,
                is_read=False,
                popup_delivered=True,
            )

        self.client.force_login(self.admin_user)
        feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(len(feed['recent']), 30)
        self.assertEqual(feed['unread_count'], 34)

    def test_stale_orphan_and_preference_reenable_preserve_history_and_unread(self):
        router_host = ZabbixHost.objects.create(
            zabbix_host_id='8103',
            host_code='stale-router-01',
            display_name='Stale_Router_01',
            primary_ip='10.238.220.3',
            device_type=ZabbixHost.DeviceType.ROUTER,
        )
        deleted_host = ZabbixHost.objects.create(
            zabbix_host_id='8104',
            host_code='deleted-router-02',
            display_name='Deleted_Router_02',
            primary_ip='10.238.220.4',
            device_type=ZabbixHost.DeviceType.ROUTER,
        )
        now = timezone.now()

        # 1. Stale router notification (2 hours old)
        stale_alert = NetworkAlert.objects.create(
            zabbix_event_id='88201',
            zabbix_host=router_host,
            device_name='Stale_Router_01',
            ip_address='10.238.220.3',
            problem_description='Old outage',
            severity=ZabbixProblem.Severity.HIGH,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=now - timedelta(hours=2),
        )
        stale_notif = UserAlertNotification.objects.create(
            user=self.admin_user,
            alert=stale_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            is_read=False,
            popup_delivered=False,
        )
        UserAlertNotification.objects.filter(pk=stale_notif.pk).update(created_at=now - timedelta(hours=2))

        # 2. Orphaned notification (host subsequently deleted -> zabbix_host=None)
        orphan_alert = NetworkAlert.objects.create(
            zabbix_event_id='88202',
            zabbix_host=deleted_host,
            device_name='Deleted_Router_02',
            ip_address='10.238.220.4',
            problem_description='Host removed later',
            severity=ZabbixProblem.Severity.HIGH,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=now - timedelta(minutes=2),
        )
        orphan_notif = UserAlertNotification.objects.create(
            user=self.admin_user,
            alert=orphan_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            is_read=False,
            popup_delivered=False,
        )
        deleted_host.delete()

        # 3. Fresh eligible router notification (2 minutes old)
        fresh_alert = NetworkAlert.objects.create(
            zabbix_event_id='88203',
            zabbix_host=router_host,
            device_name='Fresh_Router_03',
            ip_address='10.238.220.3',
            problem_description='Current outage',
            severity=ZabbixProblem.Severity.HIGH,
            status=NetworkAlert.Status.ACTIVE,
            detected_at=now - timedelta(minutes=2),
        )
        fresh_notif = UserAlertNotification.objects.create(
            user=self.admin_user,
            alert=fresh_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            is_read=False,
            popup_delivered=False,
        )

        self.client.force_login(self.admin_user)
        feed = self.client.get(reverse('monitoring:notification_feed')).json()

        # Only fresh router alert is queued as popup; stale & orphan popups are expired safely
        self.assertEqual(len(feed['new_popups']), 1)
        self.assertEqual(feed['new_popups'][0]['notification_id'], str(fresh_notif.pk))

        stale_notif.refresh_from_db()
        orphan_notif.refresh_from_db()
        fresh_notif.refresh_from_db()
        self.assertTrue(stale_notif.popup_delivered)
        self.assertFalse(stale_notif.is_read)
        self.assertTrue(orphan_notif.popup_delivered)
        self.assertFalse(orphan_notif.is_read)
        self.assertFalse(fresh_notif.popup_delivered)
        # All NetworkAlert incident history remains intact
        self.assertEqual(NetworkAlert.objects.filter(zabbix_event_id__in=['88201', '88202', '88203']).count(), 3)

        # Re-enabling popup_enabled expires older >5m backlog without flooding while keeping <5m alert
        pref = NotificationPreference.for_user(self.engineer_user)
        pref.popup_enabled = False
        pref.save()
        eng_old = UserAlertNotification.objects.create(
            user=self.engineer_user,
            alert=fresh_alert,
            notification_type=UserAlertNotification.NotificationType.PROBLEM,
            is_read=False,
            popup_delivered=False,
        )
        UserAlertNotification.objects.filter(pk=eng_old.pk).update(created_at=now - timedelta(minutes=15))

        self.client.force_login(self.engineer_user)
        pref_resp = self.client.post(
            reverse('monitoring:notification_preferences'),
            data=json.dumps({'popup_enabled': True}),
            content_type='application/json',
        )
        self.assertEqual(pref_resp.status_code, 200)
        eng_old.refresh_from_db()
        self.assertTrue(eng_old.popup_delivered)
        self.assertFalse(eng_old.is_read)

    def test_sync_error_payload_sanitized_and_cleared_on_recovery(self):
        ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.AUTH_ERROR,
            message='Zabbix authentication failed for token SuperSecretTokenValue999',
        )
        self.client.force_login(self.admin_user)
        with override_settings(ZABBIX_API_TOKEN='SuperSecretTokenValue999'):
            err_feed = self.client.get(reverse('monitoring:notification_feed')).json()

        self.assertEqual(err_feed['server_status_code'], ZabbixSyncStatus.Status.AUTH_ERROR)
        self.assertIn('poll_interval_seconds', err_feed)
        self.assertIn('sync_error_message', err_feed)
        self.assertNotIn('SuperSecretTokenValue999', err_feed['sync_error_message'])
        self.assertIn('[REDACTED]', err_feed['sync_error_message'])

        ZabbixSyncStatus.objects.create(
            status=ZabbixSyncStatus.Status.CONNECTED,
            message='Synchronized 2 monitored device(s)',
        )
        ok_feed = self.client.get(reverse('monitoring:notification_feed')).json()
        self.assertEqual(ok_feed['server_status_code'], ZabbixSyncStatus.Status.CONNECTED)
        self.assertEqual(ok_feed['sync_error_message'], '')
