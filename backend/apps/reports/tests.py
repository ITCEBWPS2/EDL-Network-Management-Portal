from datetime import timedelta
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import PortalAuditLog
from apps.inventory.models import NetworkInventory, SiteLocation
from apps.monitoring.models import DeviceInventory, ZabbixHost

User = get_user_model()


class DeviceConnectivityReportTests(TestCase):
    def setUp(self):
        self.password = 'EdlReportsPass!2026'
        self.admin = User.objects.create_user(username='rep_admin', password=self.password, role=User.Role.ADMIN)
        self.engineer = User.objects.create_user(username='rep_eng', password=self.password, role=User.Role.ENGINEER)
        self.viewer = User.objects.create_user(username='rep_viewer', password=self.password, role=User.Role.VIEWER)

        self.site_horana = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana CSC',
            full_address='100 Main Rd, Horana',
        )
        self.site_kaduwela = SiteLocation.objects.create(
            division='Division 03',
            area_office='Kaduwela',
            district='Gampaha',
            site_name='Kaduwela Branch',
            full_address='22 New Kandy Rd, Kaduwela',
        )
        self.site_sample = SiteLocation.objects.create(
            division='Sample Division',
            area_office='Sample Area',
            district='Sample District',
            site_name='Demo Sample Site',
            is_sample=True,
        )

        self.inv_horana = NetworkInventory.objects.create(
            site_location=self.site_horana,
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana CSC',
            connection_name='Horana Fiber 01',
            provider='SLT',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.10.0.0/24',
            gateway_ip='10.10.0.1',
            created_by=self.admin,
        )
        self.inv_sample = NetworkInventory.objects.create(
            site_location=self.site_sample,
            division='Sample Division',
            area_office='Sample Area',
            district='Sample District',
            site_name='Demo Sample Site',
            connection_name='Sample Circuit',
            provider='Sample ISP',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.99.0.0/24',
            is_sample=True,
            created_by=self.admin,
        )

        now = timezone.now()
        self.zbx_router = ZabbixHost.objects.create(
            zabbix_host_id='10101',
            host_code='horana-rtr-01',
            display_name='Horana WAN Router',
            primary_ip='10.10.0.1',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
            connectivity_source='icmpping = 1',
            last_check_at=now - timedelta(minutes=2),
        )
        self.zbx_switch = ZabbixHost.objects.create(
            zabbix_host_id='10102',
            host_code='horana-sw-01',
            display_name='Horana Managed Switch',
            primary_ip='10.10.0.2',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.CONNECTED,
            connectivity_source='icmpping = 1',
            last_check_at=now - timedelta(minutes=2),
        )
        self.zbx_pc = ZabbixHost.objects.create(
            zabbix_host_id='10103',
            host_code='kaduwela-pc-01',
            display_name='Kaduwela Office PC',
            primary_ip='10.20.0.50',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            connectivity_status=ZabbixHost.ConnectivityStatus.DISCONNECTED,
            connectivity_source='icmpping = 0',
            last_check_at=now - timedelta(minutes=3),
        )

        self.dev_router = DeviceInventory.objects.create(
            device_name='Horana WAN Router',
            device_type=DeviceInventory.DeviceType.ROUTER,
            ip_address='10.10.0.1',
            site_location=self.site_horana,
            inventory_record=self.inv_horana,
            zabbix_host=self.zbx_router,
        )
        self.dev_managed_sw = DeviceInventory.objects.create(
            device_name='Horana Managed Switch',
            device_type=DeviceInventory.DeviceType.SWITCH,
            ip_address='10.10.0.2',
            site_location=self.site_horana,
            zabbix_host=self.zbx_switch,
        )
        self.dev_unmanaged_sw = DeviceInventory.objects.create(
            device_name='Horana Floor Unmanaged Switch',
            device_type=DeviceInventory.DeviceType.SWITCH,
            is_unmanaged=True,
            site_location=self.site_horana,
        )
        self.dev_pc = DeviceInventory.objects.create(
            device_name='Kaduwela Office PC',
            device_type=DeviceInventory.DeviceType.PC,
            ip_address='10.20.0.50',
            site_location=self.site_kaduwela,
            zabbix_host=self.zbx_pc,
        )
        self.dev_other = DeviceInventory.objects.create(
            device_name='Kaduwela UPS Controller',
            device_type=DeviceInventory.DeviceType.OTHER,
            ip_address='10.20.0.99',
            site_location=self.site_kaduwela,
        )
        # Sample device record (must be excluded from operational reports)
        self.dev_sample = DeviceInventory.objects.create(
            device_name='Demo Sample Router',
            device_type=DeviceInventory.DeviceType.ROUTER,
            ip_address='10.99.0.1',
            site_location=self.site_sample,
            inventory_record=self.inv_sample,
        )

    def test_unauthenticated_redirected_to_login(self):
        response = self.client.get(reverse('reports:dashboard'))
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={reverse('reports:dashboard')}")

    def test_main_reports_page_displays_unified_device_connectivity_report(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('reports:dashboard'))
        self.assertEqual(response.status_code, 200)

        # Excludes sample record; includes all 5 non-sample devices across Router, Switch, PC, Other
        self.assertEqual(response.context['total_registered'], 5)
        self.assertEqual(response.context['connected_count'], 2)
        self.assertEqual(response.context['disconnected_count'], 1)
        self.assertEqual(response.context['not_monitored_count'], 2)
        self.assertContains(response, 'All Registered Devices Connectivity Report')
        self.assertNotContains(response, 'Current-Status Snapshot')
        self.assertNotContains(response, 'Report Generated:')
        self.assertNotContains(response, 'Last Zabbix Sync:')
        self.assertContains(response, 'Horana WAN Router')
        self.assertContains(response, 'Horana Managed Switch')
        self.assertContains(response, 'Horana Floor Unmanaged Switch')
        self.assertContains(response, 'Kaduwela Office PC')
        self.assertContains(response, 'Kaduwela UPS Controller')
        self.assertNotContains(response, 'Demo Sample Router')

        # Old Network Analytics dashboard sections must not exist
        self.assertNotContains(response, 'Total Network Sites')
        self.assertNotContains(response, 'Connections by Provider')
        self.assertNotContains(response, 'Sites by Division')
        self.assertNotContains(response, 'All Registered Devices Report')

        # Viewer permissions: print allowed, CSV/PDF hidden and 403 Forbidden
        self.assertNotContains(response, reverse('reports:export_csv'))
        self.assertNotContains(response, reverse('reports:export_pdf'))
        self.assertEqual(self.client.get(reverse('reports:print')).status_code, 200)
        self.assertEqual(self.client.get(reverse('reports:export_csv')).status_code, 403)
        self.assertEqual(self.client.get(reverse('reports:export_pdf')).status_code, 403)

    def test_location_device_type_and_connectivity_filters(self):
        self.client.force_login(self.engineer)

        # Location Scope: Area Office
        area_resp = self.client.get(
            reverse('reports:dashboard'),
            {'location_scope': 'AREA_OFFICE', 'area_office': 'Horana'},
        )
        self.assertEqual(area_resp.context['total_registered'], 3)
        self.assertContains(area_resp, 'Area Office: Horana')
        self.assertNotContains(area_resp, 'Kaduwela Office PC')

        # Location Scope: District
        dist_resp = self.client.get(
            reverse('reports:dashboard'),
            {'location_scope': 'DISTRICT', 'district': 'Gampaha'},
        )
        self.assertEqual(dist_resp.context['total_registered'], 2)
        self.assertContains(dist_resp, 'District: Gampaha')
        self.assertContains(dist_resp, 'Kaduwela Office PC')
        self.assertNotContains(dist_resp, 'Horana WAN Router')

        # Location Scope: Site / Unit + Device Type = SWITCH + Connectivity = NOT_MONITORED
        combo_resp = self.client.get(
            reverse('reports:dashboard'),
            {
                'location_scope': 'SITE',
                'site': str(self.site_horana.pk),
                'device_type': 'SWITCH',
                'connectivity': 'NOT_MONITORED',
            },
        )
        self.assertEqual(combo_resp.context['total_registered'], 1)
        self.assertEqual(combo_resp.context['not_monitored_count'], 1)
        self.assertContains(combo_resp, 'Horana Floor Unmanaged Switch')
        self.assertNotContains(combo_resp, 'Horana Managed Switch')

    def test_csv_pdf_and_print_match_filtered_report_and_log_audits(self):
        self.client.force_login(self.engineer)
        params = {'location_scope': 'DISTRICT', 'district': 'Gampaha'}

        csv_resp = self.client.get(reverse('reports:export_csv'), params)
        self.assertEqual(csv_resp.status_code, 200)
        csv_body = csv_resp.content.decode('utf-8-sig')
        self.assertIn('District: Gampaha', csv_body)
        self.assertNotIn('Current-Status Snapshot', csv_body)
        self.assertNotIn('Historical Data Notice', csv_body)
        self.assertNotIn('Generated At', csv_body)
        self.assertIn('Total Registered Devices,2', csv_body)
        self.assertIn('Disconnected,1', csv_body)
        self.assertIn('Not Monitored,1', csv_body)
        self.assertIn('Kaduwela Office PC', csv_body)
        self.assertIn('Kaduwela UPS Controller', csv_body)
        self.assertNotIn('Horana WAN Router', csv_body)

        from reportlab import rl_config

        self.client.force_login(self.admin)
        prev_compression = rl_config.pageCompression
        rl_config.pageCompression = 0
        try:
            pdf_resp = self.client.get(reverse('reports:export_pdf'), params)
        finally:
            rl_config.pageCompression = prev_compression
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_resp.content.startswith(b'%PDF-'))
        pdf_text = pdf_resp.content.decode('latin1', errors='ignore')
        rendered_pdf_text = re.sub(
            r'\s+',
            ' ',
            ' '.join(
                chunk.replace(r'\(', '(').replace(r'\)', ')')
                for chunk in re.findall(r'\(((?:\\.|[^\\)])*)\)', pdf_text)
            ),
        )
        self.assertIn('District: Gampaha', rendered_pdf_text)
        self.assertNotIn('Current-Status Snapshot', pdf_text)
        self.assertNotIn('Current-Status Snapshot', rendered_pdf_text)
        self.assertNotIn('Mode: Current-Status Snapshot', pdf_text)
        self.assertIn('Kaduwela Office PC', rendered_pdf_text)
        self.assertIn('Kaduwela UPS Controller', rendered_pdf_text)
        self.assertNotIn('Horana WAN Router', rendered_pdf_text)

        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.REPORT_EXPORTED,
                actor_username='rep_eng',
                target__startswith='CSV Report (',
            ).exists()
        )
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.REPORT_EXPORTED,
                actor_username='rep_admin',
                target__startswith='PDF Report (',
            ).exists()
        )

        print_resp = self.client.get(reverse('reports:print'), params)
        self.assertEqual(print_resp.status_code, 200)
        self.assertContains(print_resp, 'Kaduwela Office PC')
        self.assertNotContains(print_resp, 'Current-Status Snapshot')
        self.assertNotContains(print_resp, 'Horana WAN Router')

    def test_legacy_devices_report_urls_redirect_safely(self):
        self.client.force_login(self.viewer)
        resp = self.client.get('/reports/devices/?device_type=SWITCH')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/reports/?device_type=SWITCH')
