from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import PortalAuditLog
from apps.inventory.models import NetworkInventory, SiteLocation
from apps.monitoring.models import ZabbixHost, ZabbixHostMapping, ZabbixProblem

User = get_user_model()


class ReportsModuleTests(TestCase):
    def setUp(self):
        self.password = 'EdlReportsPass!2026'
        self.admin = User.objects.create_user(username='rep_admin', password=self.password, role=User.Role.ADMIN)
        self.engineer = User.objects.create_user(username='rep_eng', password=self.password, role=User.Role.ENGINEER)
        self.viewer = User.objects.create_user(username='rep_viewer', password=self.password, role=User.Role.VIEWER)

        # Actual EDL Division 03 sites
        self.site_horana = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana CSC',
            full_address='100 Main Rd, Horana',
        )
        self.site_no_circuit = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Area office Horana',
            full_address='102 Main Rd, Horana',
        )
        self.site_kaduwela = SiteLocation.objects.create(
            division='Division 03',
            area_office='Kaduwela',
            district='Gampaha',
            site_name='Kaduwela Branch',
            full_address='22 New Kandy Rd, Kaduwela',
        )

        # Sample / demo sites (must stay in DB but be excluded from Reports)
        self.site_sample = SiteLocation.objects.create(
            division='Western Grid (Sample)',
            area_office='Coastal North',
            district='Gampaha Demo',
            site_name='Demo Regional Hub West',
            full_address='99 Demo Ave, Gampaha',
        )
        self.site_div03_sample = SiteLocation.objects.create(
            division='Division 03',
            area_office='Avissawella',
            district='Ratnapura',
            site_name='Sample Only Div03 Depot',
            full_address='15 Sample Lane',
        )
        # Out-of-scope real division site (must stay excluded from Division 03 Reports)
        self.site_other_div = SiteLocation.objects.create(
            division='Central',
            area_office='Highland',
            district='Kandy',
            site_name='Kandy Sub',
            full_address='22 Peradeniya Rd, Kandy',
        )

        # Real Division 03 circuits
        self.conn_slt = NetworkInventory.objects.create(
            site_location=self.site_horana,
            division='Division 03',
            area_office='Horana',
            district='Colombo',
            site_name='Horana CSC',
            connection_name='Horana Core Fiber',
            provider='SLT',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.10.0.0/24',
            gateway_ip='10.10.0.1',
            created_by=self.admin,
        )
        self.conn_dialog = NetworkInventory.objects.create(
            site_location=self.site_kaduwela,
            division='Division 03',
            area_office='Kaduwela',
            district='Gampaha',
            site_name='Kaduwela Branch',
            connection_name='Kaduwela Backup LTE',
            provider='Dialog',
            connection_type=NetworkInventory.ConnectionType.LTE,
            ip_range='10.20.0.0/24',
            gateway_ip='10.20.0.1',
            created_by=self.admin,
        )
        # Sample / demo circuits & out-of-scope circuit
        self.conn_sample = NetworkInventory.objects.create(
            site_location=self.site_sample,
            division='Western Grid (Sample)',
            area_office='Coastal North',
            district='Gampaha Demo',
            site_name='Demo Regional Hub West',
            connection_name='Demo Feeder Link',
            provider='DemoTel Carrier',
            connection_type=NetworkInventory.ConnectionType.ADSL,
            ip_range='10.30.0.0/24',
            gateway_ip='10.30.0.1',
            is_sample=True,
            created_by=self.admin,
        )
        self.conn_div03_sample = NetworkInventory.objects.create(
            site_location=self.site_div03_sample,
            division='Division 03',
            area_office='Avissawella',
            district='Ratnapura',
            site_name='Sample Only Div03 Depot',
            connection_name='Sample Div03 Circuit',
            provider='SampleNet Fiber',
            connection_type=NetworkInventory.ConnectionType.MPLS,
            ip_range='10.31.0.0/24',
            gateway_ip='10.31.0.1',
            is_sample=True,
            created_by=self.admin,
        )
        self.conn_other_div = NetworkInventory.objects.create(
            site_location=self.site_other_div,
            division='Central',
            area_office='Highland',
            district='Kandy',
            site_name='Kandy Sub',
            connection_name='Kandy Regional Fiber',
            provider='Mobitel',
            connection_type=NetworkInventory.ConnectionType.BROADBAND,
            ip_range='10.40.0.0/24',
            gateway_ip='10.40.0.1',
            created_by=self.admin,
        )
        # Backdate Kaduwela connection for date range filter testing
        NetworkInventory.objects.filter(pk=self.conn_dialog.pk).update(
            created_at=timezone.now() - timedelta(days=30),
        )

        # Monitored Zabbix hosts & problems (2 in Division 03 + 1 mapped to sample record)
        self.host_up = ZabbixHost.objects.create(
            zabbix_host_id='10101',
            host_code='edl-horana-rtr',
            display_name='Horana Core Router',
            primary_ip='10.10.0.1',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            availability=ZabbixHost.AvailabilityStatus.AVAILABLE,
        )
        ZabbixHostMapping.objects.create(
            zabbix_host=self.host_up,
            site_location=self.site_horana,
            inventory_record=self.conn_slt,
            mapped_by=self.admin,
        )

        self.host_down = ZabbixHost.objects.create(
            zabbix_host_id='10102',
            host_code='edl-kaduwela-rtr',
            display_name='Kaduwela Branch Router',
            primary_ip='10.20.0.1',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            availability=ZabbixHost.AvailabilityStatus.UNAVAILABLE,
        )
        ZabbixHostMapping.objects.create(
            zabbix_host=self.host_down,
            site_location=self.site_kaduwela,
            inventory_record=self.conn_dialog,
            mapped_by=self.admin,
        )

        self.host_sample = ZabbixHost.objects.create(
            zabbix_host_id='10103',
            host_code='demo-west-rtr',
            display_name='Demo Sample Router',
            primary_ip='10.30.0.1',
            monitoring_status=ZabbixHost.MonitoringStatus.ENABLED,
            availability=ZabbixHost.AvailabilityStatus.UNAVAILABLE,
        )
        ZabbixHostMapping.objects.create(
            zabbix_host=self.host_sample,
            site_location=self.site_sample,
            inventory_record=self.conn_sample,
            mapped_by=self.admin,
        )

        ZabbixProblem.objects.create(
            event_id='9001',
            zabbix_host=self.host_down,
            name='Router unavailable by ICMP ping',
            severity=ZabbixProblem.Severity.HIGH,
            occurred_at=timezone.now() - timedelta(minutes=10),
        )
        ZabbixProblem.objects.create(
            event_id='9002',
            zabbix_host=self.host_sample,
            name='Sample demo router unreachable',
            severity=ZabbixProblem.Severity.HIGH,
            occurred_at=timezone.now() - timedelta(minutes=5),
        )

    def test_unauthenticated_redirected_to_login(self):
        response = self.client.get(reverse('reports:dashboard'))
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={reverse('reports:dashboard')}")

    def test_reports_dashboard_excludes_sample_data_and_enforces_division_03_scope(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('reports:dashboard'))
        self.assertEqual(response.status_code, 200)

        # Sample & out-of-scope DB records remain intact
        self.assertEqual(SiteLocation.objects.count(), 6)
        self.assertEqual(NetworkInventory.objects.filter(is_sample=True).count(), 2)

        # Reports KPIs strictly reflect Division 03 non-sample data (including site without NetworkInventory)
        self.assertEqual(response.context['total_sites'], 3)
        self.assertEqual(response.context['total_connections'], 2)
        self.assertEqual(response.context['total_inventory_devices'], 2)
        self.assertEqual(response.context['total_monitored_hosts'], 2)
        self.assertEqual(response.context['available_hosts'], 1)
        self.assertEqual(response.context['unavailable_hosts'], 1)
        self.assertEqual(response.context['active_problems_count'], 1)
        self.assertFalse(response.context['can_export'])

        # Charts & tables exclude sample/out-of-scope entries
        self.assertEqual(response.context['chart_data']['divisions'], {'labels': ['Division 03'], 'values': [3]})
        self.assertEqual(set(response.context['chart_data']['providers']['labels']), {'SLT', 'Dialog'})
        self.assertNotIn('DemoTel Carrier', response.content.decode('utf-8'))
        self.assertNotIn('SampleNet Fiber', response.content.decode('utf-8'))
        self.assertNotIn('Sample demo router unreachable', response.content.decode('utf-8'))
        self.assertNotIn('Kandy Regional Fiber', response.content.decode('utf-8'))
        self.assertContains(response, 'Horana Core Fiber')
        self.assertContains(response, 'Router unavailable by ICMP ping')
        self.assertNotContains(response, reverse('reports:export_csv'))
        self.assertNotContains(response, reverse('reports:export_pdf'))

    def test_reports_dropdown_options_and_cascading_dependencies(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('reports:dashboard'))
        self.assertEqual(response.status_code, 200)
        form = response.context['filter_form']

        # 1. Division filter removed from form and HTML
        self.assertNotIn('division', form.fields)
        self.assertNotContains(response, 'id_division')
        self.assertContains(response, 'Division 03 Scope')

        # 2. Area Office only includes actual non-sample Division 03 Area Offices
        area_values = [v for v, _ in form.fields['area_office'].choices if v]
        self.assertEqual(area_values, ['Horana', 'Kaduwela'])

        # 3. Provider excludes sample/demo and out-of-scope providers
        provider_values = [v for v, _ in form.fields['provider'].choices if v]
        self.assertEqual(provider_values, ['Dialog', 'SLT'])

        # 4. Connection Type shows only types used by non-sample Division 03 NetworkInventory
        conn_type_choices = [(v, lbl) for v, lbl in form.fields['connection_type'].choices if v]
        self.assertEqual(
            conn_type_choices,
            [('FIBER', 'Fiber Optic'), ('LTE', 'LTE / 4G / 5G')],
        )

        # 5. Actual sites without NetworkInventory remain available in Site dropdown & hierarchy JSON
        site_labels = [lbl for v, lbl in form.fields['site'].choices if v]
        self.assertIn('Area office Horana (Colombo)', site_labels)
        self.assertEqual(len(site_labels), 3)
        hierarchy = response.context['site_hierarchy_data']
        self.assertEqual(
            sorted(item['site_name'] for item in hierarchy),
            ['Area office Horana', 'Horana CSC', 'Kaduwela Branch'],
        )
        self.assertIn('id="report-site-hierarchy"', response.content.decode('utf-8'))

        # 6. Dependent cascading: Area Office -> District -> Site
        horana_resp = self.client.get(reverse('reports:dashboard'), {'area_office': 'Horana'})
        horana_form = horana_resp.context['filter_form']
        self.assertEqual([v for v, _ in horana_form.fields['district'].choices if v], ['Colombo'])
        self.assertEqual(
            [lbl for v, lbl in horana_form.fields['site'].choices if v],
            ['Area office Horana (Colombo)', 'Horana CSC (Colombo)'],
        )

        # Valid Area Office + District + Site selection is preserved
        valid_combo = self.client.get(
            reverse('reports:dashboard'),
            {'area_office': 'Horana', 'district': 'Colombo', 'site': str(self.site_no_circuit.pk)},
        )
        combo_form = valid_combo.context['filter_form']
        self.assertEqual(combo_form.initial['district'], 'Colombo')
        self.assertEqual(combo_form.initial['site'], str(self.site_no_circuit.pk))
        self.assertEqual(valid_combo.context['total_sites'], 1)

        # Invalid District/Site after Area Office change are reset cleanly
        mismatched = self.client.get(
            reverse('reports:dashboard'),
            {'area_office': 'Kaduwela', 'district': 'Colombo', 'site': str(self.site_horana.pk)},
        )
        mismatch_form = mismatched.context['filter_form']
        self.assertEqual([v for v, _ in mismatch_form.fields['district'].choices if v], ['Gampaha'])
        self.assertEqual([lbl for v, lbl in mismatch_form.fields['site'].choices if v], ['Kaduwela Branch (Gampaha)'])
        self.assertEqual(mismatch_form.initial['district'], '')
        self.assertEqual(mismatch_form.initial['site'], '')

    def test_report_filters_narrow_metrics_and_details(self):
        self.client.force_login(self.engineer)
        response = self.client.get(
            reverse('reports:dashboard'),
            {'area_office': 'Horana', 'provider': 'SLT', 'connection_type': 'FIBER'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_sites'], 1)
        self.assertEqual(response.context['total_connections'], 1)
        self.assertEqual(response.context['available_hosts'], 1)
        self.assertEqual(response.context['unavailable_hosts'], 0)
        self.assertEqual(response.context['active_problems_count'], 0)
        self.assertContains(response, 'Horana Core Fiber')
        self.assertNotContains(response, 'Kaduwela Backup LTE')

        # Attempting to inject ?division=Central cannot escape Division 03 scope
        escaped_resp = self.client.get(reverse('reports:dashboard'), {'division': 'Central'})
        self.assertNotContains(escaped_resp, 'Kandy Regional Fiber')

    def test_date_range_filter_filters_connections(self):
        self.client.force_login(self.engineer)
        today_str = timezone.localdate().strftime('%Y-%m-%d')
        response = self.client.get(
            reverse('reports:dashboard'),
            {'date_from': today_str, 'date_to': today_str},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_connections'], 1)
        self.assertContains(response, 'Horana Core Fiber')
        self.assertNotContains(response, 'Kaduwela Backup LTE')

    def test_viewer_forbidden_from_csv_and_pdf_exports(self):
        self.client.force_login(self.viewer)
        csv_resp = self.client.get(reverse('reports:export_csv'))
        pdf_resp = self.client.get(reverse('reports:export_pdf'))
        self.assertEqual(csv_resp.status_code, 403)
        self.assertEqual(pdf_resp.status_code, 403)

    def test_engineer_can_export_filtered_csv_and_excludes_sample_data(self):
        self.client.force_login(self.engineer)
        all_csv = self.client.get(reverse('reports:export_csv'))
        self.assertEqual(all_csv.status_code, 200)
        all_body = all_csv.content.decode('utf-8-sig')
        self.assertIn('Horana Core Fiber', all_body)
        self.assertIn('Kaduwela Backup LTE', all_body)
        self.assertNotIn('DemoTel Carrier', all_body)
        self.assertNotIn('SampleNet Fiber', all_body)
        self.assertNotIn('Kandy Regional Fiber', all_body)

        resp = self.client.get(reverse('reports:export_csv'), {'area_office': 'Kaduwela'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp['Content-Type'])
        body = resp.content.decode('utf-8-sig')
        self.assertIn('Kaduwela Backup LTE', body)
        self.assertNotIn('Horana Core Fiber', body)
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.REPORT_EXPORTED,
                actor_username='rep_eng',
                target__startswith='CSV Report (',
            ).exists()
        )

    def test_admin_can_export_pdf_and_excludes_sample_data(self):
        from reportlab import rl_config

        self.client.force_login(self.admin)
        prev_compression = rl_config.pageCompression
        rl_config.pageCompression = 0
        try:
            resp = self.client.get(reverse('reports:export_pdf'))
        finally:
            rl_config.pageCompression = prev_compression
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF-'))

        pdf_text = resp.content.decode('latin1', errors='ignore')
        self.assertIn('Division 03', pdf_text)
        self.assertIn('SLT', pdf_text)
        self.assertIn('Dialog', pdf_text)
        self.assertNotIn('DemoTel Carrier', pdf_text)
        self.assertNotIn('SampleNet Fiber', pdf_text)
        self.assertNotIn('Sample demo router unreachable', pdf_text)
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.REPORT_EXPORTED,
                actor_username='rep_admin',
                target__startswith='PDF Report (',
            ).exists()
        )

    def test_printable_report_view_renders_with_filters_and_excludes_sample_data(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse('reports:print'), {'district': 'Colombo'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Network Inventory &amp; Monitoring Report')
        self.assertContains(resp, 'Horana Core Fiber')
        self.assertNotContains(resp, 'Kaduwela Backup LTE')
        self.assertNotContains(resp, 'Sample Div03 Circuit')

    def test_reports_dashboard_paginates_connections_and_sets_security_headers(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse('reports:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('connections_page_obj', resp.context)
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertContains(resp, 'Area Office')
        self.assertNotContains(resp, 'Subdivision')

        filtered = self.client.get(reverse('reports:dashboard'), {'area_office': 'Horana'})
        self.assertContains(filtered, 'Area Office: Horana')
        self.assertNotContains(filtered, 'Subdivision:')
        self.assertContains(filtered, 'Circuit ID / Connection Number')

        self.client.force_login(self.engineer)
        csv_resp = self.client.get(reverse('reports:export_csv'))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('Circuit ID / Connection Number', csv_resp.content.decode('utf-8-sig'))

    def test_reports_clear_filters_button_resets_filters_without_modifying_records(self):
        self.client.force_login(self.viewer)
        filtered = self.client.get(
            reverse('reports:dashboard'),
            {'area_office': 'Horana', 'district': 'Colombo', 'provider': 'SLT', 'connection_type': 'FIBER'},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.context['total_connections'], 1)
        self.assertContains(filtered, 'id="edlReportsClearFiltersBtn"')
        self.assertContains(filtered, f'href="{reverse("reports:dashboard")}"')
        self.assertContains(filtered, 'Horana Core Fiber')
        self.assertNotContains(filtered, 'Kaduwela Backup LTE')

        # Following the Clear Filters target restores full non-sample Division 03 connections without deleting DB rows
        cleared = self.client.get(reverse('reports:dashboard'))
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.context['total_connections'], 2)
        self.assertEqual(cleared.context['total_sites'], 3)
        self.assertEqual(cleared.context['active_filter_labels'], [])
        self.assertEqual(cleared.context['filter_form'].initial['area_office'], '')
        self.assertEqual(cleared.context['filter_form'].initial['district'], '')
        self.assertEqual(cleared.context['filter_form'].initial['site'], '')
        self.assertContains(cleared, 'Horana Core Fiber')
        self.assertContains(cleared, 'Kaduwela Backup LTE')
        self.assertEqual(NetworkInventory.objects.filter(is_sample=False, division='Division 03').count(), 2)
        self.assertEqual(NetworkInventory.objects.filter(is_sample=True).count(), 2)
