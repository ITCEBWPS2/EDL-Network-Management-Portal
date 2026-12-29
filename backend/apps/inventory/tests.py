from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.inventory.models import InventoryAuditLog, NetworkInventory, SiteLocation
from apps.inventory.services import search_network_inventory

User = get_user_model()


class NetworkInventorySearchTests(TestCase):
    def setUp(self):
        self.viewer = User.objects.create_user(
            username='search_viewer',
            password='EdlSecurePass!2026',
            role=User.Role.VIEWER,
        )
        self.net_24 = NetworkInventory.objects.create(
            division='Metro Grid (Sample)',
            area_office='North Metro',
            district='Colombo Demo',
            site_name='Demo Substation Alpha',
            connection_name='Primary MPLS Link Alpha',
            provider='SampleNet Fiber',
            connection_type=NetworkInventory.ConnectionType.MPLS,
            ip_range='192.168.10.0/24',
            gateway_ip='192.168.10.1',
            address='100 Sample Grid Avenue, Demo Sector 1',
            is_sample=False,
        )
        self.net_28 = NetworkInventory.objects.create(
            division='Metro Grid (Sample)',
            area_office='North Metro',
            district='Colombo Demo',
            site_name='Demo SCADA Relay A1',
            connection_name='SCADA Telemetry Fiber A1',
            provider='SampleNet Fiber',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='192.168.10.16/28',
            gateway_ip='192.168.10.17',
            address='Bay 4, Demo Substation Alpha',
            is_sample=False,
        )
        self.net_30 = NetworkInventory.objects.create(
            division='Metro Grid (Sample)',
            area_office='North Metro',
            district='Colombo Demo',
            site_name='Demo RTU Control Rack',
            connection_name='RTU Uplink ADSL 01',
            provider='DemoTel Carrier',
            connection_type=NetworkInventory.ConnectionType.ADSL,
            ip_range='192.168.10.24/30',
            gateway_ip='192.168.10.25',
            address='Control Room Rack B, Demo Substation Alpha',
            is_sample=False,
        )
        self.net_host = NetworkInventory.objects.create(
            division='Southern Grid (Sample)',
            area_office='Harbor Zone',
            district='Galle Demo',
            site_name='Demo Coastal Switching Station',
            connection_name='Harbor Broadband Link 02',
            provider='SkyWave Demo',
            connection_type=NetworkInventory.ConnectionType.BROADBAND,
            ip_range='172.24.15.99/32',
            gateway_ip='172.24.15.1',
            address='88 Lighthouse Pier Rd, Galle Demo',
            is_sample=False,
        )
        self.net_ipv6 = NetworkInventory.objects.create(
            division='Metro Grid (Sample)',
            area_office='South Metro',
            district='Colombo Demo',
            site_name='Demo IPv6 Test Lab',
            connection_name='IPv6 Readiness Lab Link',
            provider='SampleNet Fiber',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='2001:db8:ed10::/48',
            gateway_ip='2001:db8:ed10::1',
            address='Engineering Test Lab, Demo Sector 5',
            is_sample=False,
        )
        self.net_sample = NetworkInventory.objects.create(
            division='Sample Excluded Division',
            area_office='Sample Excluded Area',
            district='Sample Excluded District',
            site_name='Hidden Sample Site',
            connection_name='Hidden Sample Circuit',
            provider='HiddenSampleProvider',
            connection_type=NetworkInventory.ConnectionType.OTHER,
            ip_range='10.250.250.0/24',
            gateway_ip='10.250.250.1',
            address='Hidden Sample Address',
            is_sample=True,
        )

    def test_1_exact_ip_address_matching(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('inventory:search'), {'q': '172.24.15.99', 'search_type': 'ip'})
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.net_host.pk])
        self.assertContains(response, 'Matched IP: 172.24.15.99')

    def test_2_ip_inside_slash_24_network(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('inventory:search'), {'q': '192.168.10.100', 'search_type': 'all'})
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.net_24.pk])
        self.assertContains(response, '192.168.10.0/24')
        self.assertContains(response, 'Contains 192.168.10.100')

    def test_3_ip_inside_slash_28_network(self):
        result = search_network_inventory(query='192.168.10.20', search_type='ip')
        self.assertIsNone(result.error_message)
        self.assertEqual([r.pk for r in result.records], [self.net_28.pk, self.net_24.pk])

    def test_4_overlapping_cidr_matching(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('inventory:search'), {'q': '192.168.10.26', 'search_type': 'ip'})
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual(len(records), 3)
        self.assertTrue(response.context['search_result'].is_overlapping_match)
        self.assertContains(response, 'Most Specific')

    def test_5_most_specific_cidr_priority(self):
        result = search_network_inventory(query='192.168.10.25', search_type='ip')
        self.assertIsNone(result.error_message)
        self.assertEqual(
            [r.ip_range for r in result.records],
            ['192.168.10.24/30', '192.168.10.16/28', '192.168.10.0/24'],
        )
        self.assertTrue(result.records[0].is_most_specific)
        self.assertFalse(result.records[1].is_most_specific)

    def test_6_invalid_ip_address_input(self):
        self.client.force_login(self.viewer)
        for bad_input, search_type in (
            ('999.999.10.1', 'ip'),
            ('192.168.10.0/99', 'ip'),
            ('not-an-ip', 'ip'),
            ('192.168.10.300', 'all'),
        ):
            response = self.client.get(
                reverse('inventory:search'),
                {'q': bad_input, 'search_type': search_type},
            )
            self.assertEqual(response.status_code, 200)
            self.assertIsNotNone(response.context['search_result'].error_message)
            self.assertContains(response, 'Invalid IP / CIDR Input')

    def test_7_location_keyword_search(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse('inventory:search'),
            {'q': 'Lighthouse Pier', 'search_type': 'location'},
        )
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.net_host.pk])

    def test_8_connection_name_search(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse('inventory:search'),
            {'q': 'SCADA Telemetry Fiber', 'search_type': 'connection'},
        )
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.net_28.pk])

    def test_9_no_result_handling(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse('inventory:search'),
            {'q': 'NonExistentSubstationXYZ', 'search_type': 'all'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['search_result'].total_count, 0)
        self.assertContains(response, 'No matching network records found')

    def test_10_unauthenticated_access_protection(self):
        search_url = reverse('inventory:search')
        detail_url = reverse('inventory:detail', args=[self.net_24.pk])
        login_url = reverse('accounts:login')

        resp_search = self.client.get(search_url)
        self.assertRedirects(resp_search, f'{login_url}?next={search_url}')

        resp_detail = self.client.get(detail_url)
        self.assertRedirects(resp_detail, f'{login_url}?next={detail_url}')

    def test_ipv6_matching_and_detail_view(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse('inventory:search'),
            {'q': '2001:db8:ed10::55', 'search_type': 'ip'},
        )
        self.assertEqual(response.status_code, 200)
        records = list(response.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.net_ipv6.pk])

        detail_resp = self.client.get(reverse('inventory:detail', args=[self.net_24.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, '192.168.10.0')
        self.assertContains(detail_resp, '255.255.255.0')

    def test_model_validation_rejects_invalid_cidr_and_mismatched_gateway(self):
        invalid_cidr = NetworkInventory(
            division='Test',
            area_office='Test',
            district='Test',
            site_name='Bad CIDR Site',
            connection_name='Bad Conn',
            provider='TestNet',
            ip_range='999.10.0.0/24',
        )
        with self.assertRaises(ValidationError):
            invalid_cidr.full_clean()

        mismatched_gw = NetworkInventory(
            division='Test',
            area_office='Test',
            district='Test',
            site_name='Mismatch GW Site',
            connection_name='Mismatch Conn',
            provider='TestNet',
            ip_range='192.168.50.0/24',
            gateway_ip='2001:db8::1',
        )
        with self.assertRaises(ValidationError):
            mismatched_gw.full_clean()

    def test_search_excludes_sample_records_and_populates_dynamic_cascading_filters(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse('inventory:search'))
        self.assertEqual(resp.status_code, 200)
        # Sample record remains in DB but is excluded from search results and dropdown choices
        self.assertTrue(NetworkInventory.objects.filter(pk=self.net_sample.pk, is_sample=True).exists())
        self.assertNotContains(resp, 'HiddenSampleProvider')
        self.assertNotContains(resp, 'Hidden Sample Circuit')
        form = resp.context['form']
        self.assertNotIn('Sample Excluded Area', [v for v, _ in form.fields['area_office'].choices])
        self.assertNotIn('HiddenSampleProvider', [v for v, _ in form.fields['provider'].choices])
        self.assertNotIn('OTHER', [v for v, _ in form.fields['connection_type'].choices])

        # Area Office -> District cascading
        cascaded = self.client.get(reverse('inventory:search'), {'area_office': 'Harbor Zone', 'district': 'Colombo Demo'})
        cform = cascaded.context['form']
        self.assertEqual([v for v, _ in cform.fields['district'].choices if v], ['Galle Demo'])
        self.assertEqual(cform.initial['district'], '')

    def test_11_serial_number_search_and_ip_match_status(self):
        from apps.monitoring.models import DeviceInventory

        sdwan_rec = NetworkInventory.objects.create(
            division='Central Grid',
            area_office='Kandy Office',
            district='Kandy',
            site_name='Kandy SDWAN Hub',
            connection_name='CKT-KDY-88',
            provider='SDWAN Fiber',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.238.44.0/24',
            gateway_ip='10.238.44.1',
            provider_sdwan_serial_number='SDWAN-KDY-998877',
            is_sample=False,
        )
        DeviceInventory.objects.create(
            device_name='Kandy Core Router',
            device_type=DeviceInventory.DeviceType.ROUTER,
            ip_address='10.238.44.25',
            inventory_record=sdwan_rec,
            description='Device Serial Number: DEV-SN-445566',
        )

        self.client.force_login(self.viewer)

        # 1. Search by Provider/SDWAN Serial Number (exact and partial, all & connection modes)
        for query_term in ('SDWAN-KDY-998877', '998877', 'KDY-998'):
            for mode in ('all', 'connection'):
                resp = self.client.get(reverse('inventory:search'), {'q': query_term, 'search_type': mode})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual([r.pk for r in resp.context['page_obj']], [sdwan_rec.pk])
                self.assertContains(resp, 'Provider/SDWAN Serial Number')
                self.assertContains(resp, 'SDWAN-KDY-998877')

        # 2. Search by Device Serial Number / linked DeviceInventory without duplicates
        dev_resp = self.client.get(reverse('inventory:search'), {'q': 'DEV-SN-445566', 'search_type': 'all'})
        self.assertEqual(dev_resp.status_code, 200)
        self.assertEqual([r.pk for r in dev_resp.context['page_obj']], [sdwan_rec.pk])

        # 3. Unmatched IP must show Unmatched IP, NEVER Matched IP
        unmatched_resp = self.client.get(reverse('inventory:search'), {'q': '10.99.99.99', 'search_type': 'ip'})
        self.assertEqual(unmatched_resp.status_code, 200)
        self.assertEqual(unmatched_resp.context['search_result'].total_count, 0)
        self.assertContains(unmatched_resp, 'Unmatched IP: 10.99.99.99')
        self.assertNotContains(unmatched_resp, 'Matched IP:')

        # 4. Exact gateway IP and linked device IP show Matched IP; subnet-only IP shows IP within Subnet
        exact_gw_resp = self.client.get(reverse('inventory:search'), {'q': '10.238.44.1', 'search_type': 'ip'})
        self.assertContains(exact_gw_resp, 'Matched IP: 10.238.44.1')

        exact_dev_resp = self.client.get(reverse('inventory:search'), {'q': '10.238.44.25', 'search_type': 'ip'})
        self.assertContains(exact_dev_resp, 'Matched IP: 10.238.44.25')

        subnet_only_resp = self.client.get(reverse('inventory:search'), {'q': '10.238.44.120', 'search_type': 'ip'})
        self.assertContains(subnet_only_resp, 'IP within Subnet: 10.238.44.120')
        self.assertNotContains(subnet_only_resp, 'Matched IP:')

        # 5. Detail page rejects unrelated or invalid matched_ip query params
        bad_detail = self.client.get(reverse('inventory:detail', args=[sdwan_rec.pk]), {'matched_ip': '10.99.99.99'})
        self.assertContains(bad_detail, 'Unmatched IP: 10.99.99.99')
        self.assertNotContains(bad_detail, 'Matched IP:')

        bogus_detail = self.client.get(reverse('inventory:detail', args=[sdwan_rec.pk]), {'matched_ip': 'not-an-ip'})
        self.assertNotContains(bogus_detail, 'Matched IP:')
        self.assertNotContains(bogus_detail, 'Unmatched IP:')


class NetworkInventoryManagementTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='inv_admin',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='inv_engineer',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='inv_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )
        self.record = NetworkInventory.objects.create(
            division='Demo Division',
            area_office='Demo Area Office',
            district='Colombo',
            site_name='Demo Site 01',
            connection_name='Demo Fiber Connection',
            provider='Demo ISP',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='192.168.10.0/24',
            gateway_ip='192.168.10.1',
            address='Demo Location',
            is_sample=False,
        )
        self.other_record = NetworkInventory.objects.create(
            division='Western Division',
            area_office='Coast Sub',
            district='Gampaha',
            site_name='Demo Site 02',
            connection_name='Demo LTE Backup',
            provider='Mobile ISP',
            connection_type=NetworkInventory.ConnectionType.LTE,
            ip_range='172.24.20.0/24',
            gateway_ip='172.24.20.1',
            address='Western Road',
            is_sample=False,
        )

    def _valid_payload(self, **overrides):
        data = {
            'division': 'Demo Division',
            'area_office': 'Demo Area Office',
            'district': 'Colombo',
            'site_name': 'Demo Site 03',
            'address': '123 Grid Way',
            'latitude': '6.927079',
            'longitude': '79.861244',
            'connection_name': 'Demo MPLS Circuit',
            'provider': 'Demo ISP',
            'connection_type': NetworkInventory.ConnectionType.MPLS,
            'ip_range': '10.210.5.0/24',
            'gateway_ip': '10.210.5.1',
            'description': 'Sample circuit',
        }
        data.update(overrides)
        return data

    def test_1_admin_can_add_inventory_record_with_coordinates_and_audit(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(),
        )
        self.assertEqual(response.status_code, 302)
        created = NetworkInventory.objects.get(site_name='Demo Site 03')
        self.assertEqual(created.site_location.latitude, Decimal('6.927079'))
        self.assertEqual(created.site_location.longitude, Decimal('79.861244'))
        self.assertTrue(
            InventoryAuditLog.objects.filter(
                action=InventoryAuditLog.Action.CREATED,
                username_snapshot='inv_admin',
                record_id_snapshot=created.pk,
            ).exists()
        )

    def test_2_admin_can_edit_record_and_audit_logged(self):
        self.client.force_login(self.admin_user)
        payload = self._valid_payload(
            site_name=self.record.site_name,
            connection_name='Updated Fiber Link',
            ip_range='192.168.10.0/24',
            gateway_ip='192.168.10.254',
            latitude='6.930000',
            longitude='79.860000',
        )
        response = self.client.post(
            reverse('inventory_manage:update', args=[self.record.pk]),
            payload,
        )
        self.assertEqual(response.status_code, 302)
        self.record.refresh_from_db()
        self.assertEqual(self.record.connection_name, 'Updated Fiber Link')
        self.assertEqual(self.record.gateway_ip, '192.168.10.254')
        self.assertEqual(self.record.site_location.latitude, Decimal('6.930000'))
        self.assertTrue(
            InventoryAuditLog.objects.filter(
                action=InventoryAuditLog.Action.UPDATED,
                username_snapshot='inv_admin',
                record_id_snapshot=self.record.pk,
            ).exists()
        )

    def test_3_admin_can_delete_record_with_confirmation_and_audit(self):
        self.client.force_login(self.admin_user)
        confirm_page = self.client.get(reverse('inventory_manage:delete', args=[self.other_record.pk]))
        self.assertEqual(confirm_page.status_code, 200)
        self.assertContains(confirm_page, 'Confirm Permanent Delete')

        deleted_pk = self.other_record.pk
        del_resp = self.client.post(reverse('inventory_manage:delete', args=[deleted_pk]))
        self.assertRedirects(del_resp, reverse('inventory_manage:list'))
        self.assertFalse(NetworkInventory.objects.filter(pk=deleted_pk).exists())
        self.assertTrue(
            InventoryAuditLog.objects.filter(
                action=InventoryAuditLog.Action.DELETED,
                username_snapshot='inv_admin',
                record_id_snapshot=deleted_pk,
            ).exists()
        )

    def test_4_network_engineer_can_add_and_edit_but_cannot_delete_or_import(self):
        self.client.force_login(self.engineer_user)
        add_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(site_name='Engineer Site', ip_range='10.210.6.0/24', gateway_ip='10.210.6.1'),
        )
        self.assertEqual(add_resp.status_code, 302)
        created = NetworkInventory.objects.get(site_name='Engineer Site')

        edit_resp = self.client.post(
            reverse('inventory_manage:update', args=[created.pk]),
            self._valid_payload(
                site_name='Engineer Site',
                connection_name='Engineer Updated Link',
                ip_range='10.210.6.0/24',
                gateway_ip='10.210.6.1',
            ),
        )
        self.assertEqual(edit_resp.status_code, 302)

        # Engineer must receive 403 on delete and CSV import
        self.assertEqual(self.client.get(reverse('inventory_manage:delete', args=[created.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('inventory_manage:delete', args=[created.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('inventory_manage:import_csv')).status_code, 403)

    def test_5_viewer_has_read_only_access(self):
        self.client.force_login(self.viewer_user)

        # Viewer must not see Inventory navbar link or access any Inventory Management URL
        search_resp = self.client.get(reverse('inventory:search'))
        self.assertEqual(search_resp.status_code, 200)
        self.assertNotContains(search_resp, reverse('inventory_manage:list'))
        self.assertEqual(self.client.get(reverse('inventory:detail', args=[self.record.pk])).status_code, 200)

        for restricted_url in (
            reverse('inventory_manage:list'),
            reverse('inventory_manage:detail', args=[self.record.pk]),
            reverse('inventory_manage:create'),
            reverse('inventory_manage:update', args=[self.record.pk]),
            reverse('inventory_manage:delete', args=[self.record.pk]),
            reverse('inventory_manage:import_csv'),
            reverse('inventory_manage:export_csv'),
            reverse('inventory_manage:audit_log'),
        ):
            self.assertEqual(self.client.get(restricted_url).status_code, 403)

        # Network Engineer keeps full Inventory list/detail/edit permissions and sees navbar link
        self.client.force_login(self.engineer_user)
        eng_list = self.client.get(reverse('inventory_manage:list'))
        self.assertEqual(eng_list.status_code, 200)
        self.assertContains(eng_list, reverse('inventory_manage:list'))
        self.assertEqual(self.client.get(reverse('inventory_manage:detail', args=[self.record.pk])).status_code, 200)

    def test_6_and_7_invalid_cidr_and_gateway_and_coordinates_rejected(self):
        self.client.force_login(self.admin_user)
        bad_cidr_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(ip_range='500.0.0.0/24'),
        )
        self.assertEqual(bad_cidr_resp.status_code, 200)
        self.assertContains(bad_cidr_resp, 'Enter a valid IPv4 or IPv6 CIDR range')

        bad_gw_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(gateway_ip='999.10.10.1'),
        )
        self.assertEqual(bad_gw_resp.status_code, 200)
        self.assertContains(bad_gw_resp, 'Enter a valid IPv4 or IPv6 gateway IP address')

        bad_lat_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(latitude='95.000000', longitude='79.861244'),
        )
        self.assertEqual(bad_lat_resp.status_code, 200)
        self.assertFalse(NetworkInventory.objects.filter(site_name='Demo Site 03').exists())

    def test_8_inventory_filters_work(self):
        self.client.force_login(self.engineer_user)
        resp = self.client.get(
            reverse('inventory_manage:list'),
            {'division': 'Western Division', 'connection_type': NetworkInventory.ConnectionType.LTE},
        )
        self.assertEqual(resp.status_code, 200)
        records = list(resp.context['page_obj'])
        self.assertEqual([r.pk for r in records], [self.other_record.pk])

    def test_9_csv_import_validation_and_atomic_commit(self):
        self.client.force_login(self.admin_user)

        # Invalid row must abort entire import (no partial import)
        bad_csv = (
            'division,area_office,district,site_name,connection_name,provider,connection_type,ip_range,gateway_ip,address,latitude,longitude,description\n'
            'Demo Division,Sub A,Colombo,Valid Row Site,Conn 1,Demo ISP,Fiber,10.220.1.0/24,10.220.1.1,Loc 1,6.9,79.8,Ok\n'
            'Demo Division,Sub A,Colombo,Bad Row Site,Conn 2,Demo ISP,Fiber,999.999.1.0/24,10.220.2.1,Loc 2,200.0,79.8,Bad\n'
        ).encode('utf-8')
        bad_upload = SimpleUploadedFile('bad.csv', bad_csv, content_type='text/csv')
        bad_resp = self.client.post(reverse('inventory_manage:import_csv'), {'csv_file': bad_upload})
        self.assertEqual(bad_resp.status_code, 200)
        self.assertContains(bad_resp, 'Import aborted')
        self.assertFalse(NetworkInventory.objects.filter(site_name='Valid Row Site').exists())

        # Valid CSV -> Preview -> Confirm Import
        good_csv = (
            'division,area_office,district,site_name,connection_name,provider,connection_type,ip_range,gateway_ip,address,latitude,longitude,description\n'
            'Demo Division,Sub A,Colombo,Shared Site X,Primary Fiber X,Demo ISP,Fiber,10.220.10.0/24,10.220.10.1,10 Grid Rd,6.927079,79.861244,Row 1\n'
            'Demo Division,Sub A,Colombo,Shared Site X,Backup LTE X,Demo ISP,LTE,10.220.11.0/24,10.220.11.1,10 Grid Rd,6.927079,79.861244,Row 2\n'
        ).encode('utf-8')
        good_upload = SimpleUploadedFile('good.csv', good_csv, content_type='text/csv')
        preview_resp = self.client.post(reverse('inventory_manage:import_csv'), {'csv_file': good_upload})
        self.assertEqual(preview_resp.status_code, 200)
        self.assertContains(preview_resp, 'Import Preview')
        token = preview_resp.context['confirm_token']

        commit_resp = self.client.post(reverse('inventory_manage:import_csv'), {'confirm_token': token})
        self.assertRedirects(commit_resp, reverse('inventory_manage:list'))
        imported = NetworkInventory.objects.filter(site_name='Shared Site X')
        self.assertEqual(imported.count(), 2)
        # Verify shared SiteLocation deduplication across multiple connections at same physical site
        self.assertEqual(SiteLocation.objects.filter(site_name='Shared Site X').count(), 1)
        self.assertEqual(imported[0].site_location_id, imported[1].site_location_id)

    def test_10_csv_export_works(self):
        self.client.force_login(self.engineer_user)
        resp = self.client.get(reverse('inventory_manage:export_csv'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp['Content-Type'])
        self.assertIn('edl_network_inventory_', resp['Content-Disposition'])
        body = resp.content.decode('utf-8')
        self.assertIn('Demo Site 01', body)
        self.assertIn('192.168.10.0/24', body)

    def test_11_existing_ip_search_still_works(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('inventory:search'), {'q': '192.168.10.25', 'search_type': 'ip'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r.pk for r in resp.context['page_obj']], [self.record.pk])

    def test_12_unauthenticated_users_cannot_access_inventory_pages(self):
        login_url = reverse('accounts:login')
        for url in (
            reverse('inventory_manage:list'),
            reverse('inventory_manage:create'),
            reverse('inventory_manage:detail', args=[self.record.pk]),
            reverse('inventory_manage:update', args=[self.record.pk]),
            reverse('inventory_manage:delete', args=[self.record.pk]),
            reverse('inventory_manage:import_csv'),
            reverse('inventory_manage:export_csv'),
            reverse('inventory_manage:audit_log'),
        ):
            resp = self.client.get(url)
            self.assertRedirects(resp, f'{login_url}?next={url}')

    def test_shared_site_allows_optional_coordinates_and_rejects_out_of_range(self):
        site_no_coords = SiteLocation(
            division='Demo Division',
            area_office='Demo Area Office',
            district='Colombo',
            site_name='Unmapped Site',
        )
        site_no_coords.full_clean()

        bad_lon = SiteLocation(
            division='Demo Division',
            area_office='Demo Area Office',
            district='Colombo',
            site_name='Bad Lon Site',
            latitude=Decimal('6.9'),
            longitude=Decimal('185.0'),
        )
        with self.assertRaises(ValidationError):
            bad_lon.full_clean()

    def test_16_provider_sdwan_serial_number_and_site_name_unit_labels(self):
        self.client.force_login(self.admin_user)

        # Add Network Record form contains Provider/SDWAN Serial Number & Site Name / Unit
        add_get = self.client.get(reverse('inventory_manage:create'))
        self.assertEqual(add_get.status_code, 200)
        self.assertContains(add_get, 'Provider/SDWAN Serial Number')
        self.assertContains(add_get, 'Site Name / Unit')

        # Existing record without serial number stays blank/intact
        self.record.refresh_from_db()
        self.assertEqual(self.record.provider_sdwan_serial_number, '')

        # Create record WITHOUT Provider/SDWAN Serial Number (must remain optional)
        optional_create_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(
                site_name='Optional Serial Site',
                connection_name='CKT-OPT-01',
                ip_range='10.210.98.0/24',
                gateway_ip='10.210.98.1',
                provider_sdwan_serial_number='',
            ),
        )
        self.assertEqual(optional_create_resp.status_code, 302)
        opt_created = NetworkInventory.objects.get(connection_name='CKT-OPT-01')
        self.assertEqual(opt_created.provider_sdwan_serial_number, '')

        # Edit existing record leaving Provider/SDWAN Serial Number blank
        optional_edit_resp = self.client.post(
            reverse('inventory_manage:update', args=[opt_created.pk]),
            self._valid_payload(
                site_name=opt_created.site_name,
                connection_name=opt_created.connection_name,
                ip_range=opt_created.ip_range,
                gateway_ip=opt_created.gateway_ip,
                provider_sdwan_serial_number='',
            ),
        )
        self.assertEqual(optional_edit_resp.status_code, 302)
        opt_created.refresh_from_db()
        self.assertEqual(opt_created.provider_sdwan_serial_number, '')

        # Create record with Provider/SDWAN Serial Number
        create_resp = self.client.post(
            reverse('inventory_manage:create'),
            self._valid_payload(
                site_name='Unit Serial Site 01',
                connection_name='CKT-SN-01',
                ip_range='10.210.99.0/24',
                gateway_ip='10.210.99.1',
                provider_sdwan_serial_number='SDWAN-NEW-1122',
            ),
        )
        self.assertEqual(create_resp.status_code, 302)
        created = NetworkInventory.objects.get(connection_name='CKT-SN-01')
        self.assertEqual(created.provider_sdwan_serial_number, 'SDWAN-NEW-1122')

        # Detail view displays Provider/SDWAN Serial Number and Site Name / Unit
        detail_resp = self.client.get(reverse('inventory_manage:detail', args=[created.pk]))
        self.assertContains(detail_resp, 'Provider/SDWAN Serial Number')
        self.assertContains(detail_resp, 'SDWAN-NEW-1122')
        self.assertContains(detail_resp, 'Site Name / Unit')

        # Edit existing record that previously lacked a serial number
        edit_resp = self.client.post(
            reverse('inventory_manage:update', args=[self.record.pk]),
            self._valid_payload(
                site_name=self.record.site_name,
                connection_name=self.record.connection_name,
                ip_range=self.record.ip_range,
                gateway_ip=self.record.gateway_ip,
                provider_sdwan_serial_number='SDWAN-EDITED-3344',
            ),
        )
        self.assertEqual(edit_resp.status_code, 302)
        self.record.refresh_from_db()
        self.assertEqual(self.record.provider_sdwan_serial_number, 'SDWAN-EDITED-3344')

        # Inventory records table includes Provider/SDWAN Serial Number column with serials & em-dash fallback
        list_resp = self.client.get(reverse('inventory_manage:list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, '<th>Provider/SDWAN Serial Number</th>')
        self.assertContains(list_resp, '<code>SDWAN-EDITED-3344</code>')
        self.assertContains(list_resp, '&mdash;')


class LocationMapTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='map_admin',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='map_engineer',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='map_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )

        self.site_alpha = SiteLocation.objects.create(
            division='Metro Grid (Sample)',
            area_office='North Metro',
            district='Colombo Demo',
            site_name='Demo Substation Alpha',
            full_address='100 Sample Grid Ave',
            latitude=Decimal('6.927079'),
            longitude=Decimal('79.861244'),
        )
        # Multiple connections belonging to the same physical site
        self.conn_alpha_1 = NetworkInventory.objects.create(
            site_location=self.site_alpha,
            division=self.site_alpha.division,
            area_office=self.site_alpha.area_office,
            district=self.site_alpha.district,
            site_name=self.site_alpha.site_name,
            connection_name='Primary Fiber Alpha',
            provider='SampleNet',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='192.168.10.0/24',
            gateway_ip='192.168.10.1',
            address=self.site_alpha.full_address,
            is_sample=False,
        )
        self.conn_alpha_2 = NetworkInventory.objects.create(
            site_location=self.site_alpha,
            division=self.site_alpha.division,
            area_office=self.site_alpha.area_office,
            district=self.site_alpha.district,
            site_name=self.site_alpha.site_name,
            connection_name='Backup LTE Alpha',
            provider='MobileDemo',
            connection_type=NetworkInventory.ConnectionType.LTE,
            ip_range='192.168.11.0/24',
            gateway_ip='192.168.11.1',
            address=self.site_alpha.full_address,
            is_sample=False,
        )

        self.site_galle = SiteLocation.objects.create(
            division='Southern Grid (Sample)',
            area_office='Harbor Zone',
            district='Galle Demo',
            site_name='Demo Harbor Station',
            full_address='88 Lighthouse Rd',
            latitude=Decimal('6.053500'),
            longitude=Decimal('80.221000'),
        )
        self.conn_galle = NetworkInventory.objects.create(
            site_location=self.site_galle,
            division=self.site_galle.division,
            area_office=self.site_galle.area_office,
            district=self.site_galle.district,
            site_name=self.site_galle.site_name,
            connection_name='Harbor Broadband Link',
            provider='SkyWave Demo',
            connection_type=NetworkInventory.ConnectionType.BROADBAND,
            ip_range='172.24.15.0/24',
            gateway_ip='172.24.15.1',
            address=self.site_galle.full_address,
            is_sample=False,
        )

        self.site_unmapped = SiteLocation.objects.create(
            division='Metro Grid (Sample)',
            area_office='South Metro',
            district='Colombo Demo',
            site_name='Demo Unmapped Lab',
            full_address='Lab Building 5',
            latitude=None,
            longitude=None,
        )
        self.conn_unmapped = NetworkInventory.objects.create(
            site_location=self.site_unmapped,
            division=self.site_unmapped.division,
            area_office=self.site_unmapped.area_office,
            district=self.site_unmapped.district,
            site_name=self.site_unmapped.site_name,
            connection_name='Unmapped Lab Circuit',
            provider='SampleNet',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.230.1.0/24',
            gateway_ip='10.230.1.1',
            address=self.site_unmapped.full_address,
            is_sample=False,
        )
        self.site_sample = SiteLocation.objects.create(
            division='Sample Grid',
            area_office='Sample Excluded Office',
            district='Sample Excluded Dist',
            site_name='Sample Excluded Site',
            full_address='999 Sample Excluded Rd',
            latitude=Decimal('7.100000'),
            longitude=Decimal('80.100000'),
            is_sample=True,
        )

    def test_1_map_page_and_api_require_authentication(self):
        login_url = reverse('accounts:login')
        for url in (
            reverse('locations:map'),
            reverse('locations:api_sites'),
            reverse('locations:detail', args=[self.site_alpha.pk]),
        ):
            resp = self.client.get(url)
            self.assertRedirects(resp, f'{login_url}?next={url}')

    def test_2_valid_coordinates_appear_in_map_data_without_sensitive_ips(self):
        self.client.force_login(self.viewer_user)
        map_resp = self.client.get(reverse('locations:map'))
        self.assertEqual(map_resp.status_code, 200)
        self.assertEqual(map_resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
        self.assertContains(map_resp, 'edlLeafletMap')
        self.assertContains(map_resp, 'Location Map')
        self.assertNotContains(map_resp, 'Site Locations Directory')
        self.assertNotContains(map_resp, 'edlLocationListPanel')
        self.assertNotContains(map_resp, 'edlLocationTableBody')

        resp = self.client.get(reverse('locations:api_sites'))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['total_sites'], 3)
        self.assertEqual(data['mapped_count'], 2)
        self.assertEqual(data['unmapped_count'], 1)
        self.assertEqual(len(data['unmapped_sites']), 1)
        self.assertEqual(data['unmapped_sites'][0]['site_name'], 'Demo Unmapped Lab')

        marker_names = {m['site_name'] for m in data['markers']}
        self.assertEqual(marker_names, {'Demo Substation Alpha', 'Demo Harbor Station'})
        # Ensure sensitive network IP ranges/gateways are not leaked in map marker JSON
        for marker in data['markers']:
            self.assertNotIn('ip_range', marker)
            self.assertNotIn('gateway_ip', marker)
            self.assertIn('latitude_display', marker)
            self.assertIn('longitude_display', marker)

    def test_3_invalid_coordinates_are_excluded(self):
        # Insert invalid coordinates bypassing model clean via bulk_create
        SiteLocation.objects.bulk_create(
            [
                SiteLocation(
                    division='Metro Grid (Sample)',
                    area_office='North Metro',
                    district='Colombo Demo',
                    site_name='Corrupt Coords Site',
                    latitude=Decimal('135.000000'),
                    longitude=Decimal('79.800000'),
                )
            ]
        )
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('locations:api_sites'))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        marker_names = {m['site_name'] for m in data['markers']}
        self.assertNotIn('Corrupt Coords Site', marker_names)
        self.assertEqual(data['mapped_count'], 2)

    def test_4_sites_without_coordinates_are_not_displayed_as_markers(self):
        self.client.force_login(self.viewer_user)
        map_resp = self.client.get(reverse('locations:map'))
        self.assertEqual(map_resp.status_code, 200)
        self.assertContains(map_resp, 'missing coordinates')

        api_resp = self.client.get(reverse('locations:api_sites'))
        data = api_resp.json()
        marker_names = [m['site_name'] for m in data['markers']]
        self.assertNotIn('Demo Unmapped Lab', marker_names)

    def test_5_multiple_connections_at_same_site_do_not_create_duplicate_markers(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('locations:api_sites'), {'site_name': 'Demo Substation Alpha'})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data['markers']), 1)
        self.assertEqual(data['markers'][0]['connection_count'], 2)

    def test_6_division_removed_sample_excluded_and_dynamic_search_cascades(self):
        self.client.force_login(self.viewer_user)
        map_resp = self.client.get(reverse('locations:map'))
        self.assertEqual(map_resp.status_code, 200)
        form = map_resp.context['filter_form']
        self.assertNotIn('division', form.fields)
        self.assertNotContains(map_resp, 'id_division')
        # Sample site preserved in DB but excluded from filters, markers, and list
        self.assertTrue(SiteLocation.objects.filter(pk=self.site_sample.pk, is_sample=True).exists())
        self.assertNotContains(map_resp, 'Sample Excluded Office')
        self.assertNotContains(map_resp, 'Sample Excluded Site')

        # Unified q search across site_name, area_office, district, address updates list & markers
        q_resp = self.client.get(reverse('locations:api_sites'), {'q': 'Lighthouse'})
        q_data = q_resp.json()
        self.assertEqual(q_data['total_sites'], 1)
        self.assertEqual(q_data['markers'][0]['site_name'], 'Demo Harbor Station')
        self.assertNotIn('Sample Excluded Office', q_data['available_area_offices'])

        # Cascading Area Office -> District -> Site and invalid-child reset
        casc_resp = self.client.get(
            reverse('locations:api_sites'),
            {'area_office': 'Harbor Zone', 'district': 'Colombo Demo', 'site': str(self.site_alpha.pk)},
        )
        casc_data = casc_resp.json()
        self.assertEqual(casc_data['available_districts'], ['Galle Demo'])
        self.assertEqual([s['id'] for s in casc_data['available_sites']], [str(self.site_galle.pk)])
        self.assertEqual(casc_data['markers'][0]['site_name'], 'Demo Harbor Station')

        # Newly created Inventory record automatically reflects in Location filters
        self.client.force_login(self.admin_user)
        self.client.post(
            reverse('inventory_manage:create'),
            {
                'division': 'Division 03',
                'area_office': 'Panadura New Office',
                'district': 'Kalutara',
                'site_name': 'Panadura Grid Site',
                'address': '12 Galle Rd, Panadura',
                'latitude': '6.713200',
                'longitude': '79.902600',
                'connection_name': 'CKT-PAN-01',
                'provider': 'SLT',
                'connection_type': NetworkInventory.ConnectionType.FIBER,
                'ip_range': '10.249.0.0/24',
                'gateway_ip': '10.249.0.1',
            },
        )
        refreshed_map = self.client.get(reverse('locations:map'))
        self.assertIn(
            'Panadura New Office',
            [v for v, _ in refreshed_map.context['filter_form'].fields['area_office'].choices],
        )

    def test_7_area_office_filter_works(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('locations:api_sites'), {'area_office': 'North Metro'})
        data = resp.json()
        self.assertEqual(data['total_sites'], 1)
        self.assertEqual(data['markers'][0]['site_name'], 'Demo Substation Alpha')
        self.assertEqual(data['markers'][0]['area_office'], 'North Metro')
        self.assertIn('available_area_offices', data)
        self.assertNotIn('available_subdivisions', data)

    def test_8_district_filter_works(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('locations:api_sites'), {'district': 'Galle Demo'})
        data = resp.json()
        self.assertEqual(data['total_sites'], 1)
        self.assertEqual(data['markers'][0]['site_name'], 'Demo Harbor Station')

    def test_9_site_name_search_works(self):
        self.client.force_login(self.viewer_user)
        resp = self.client.get(reverse('locations:api_sites'), {'site_name': 'Harbor'})
        data = resp.json()
        self.assertEqual(data['total_sites'], 1)
        self.assertEqual(data['sites'][0]['site_name'], 'Demo Harbor Station')

    def test_10_viewer_cannot_modify_location_records(self):
        self.client.force_login(self.viewer_user)
        detail_resp = self.client.get(reverse('locations:detail', args=[self.site_unmapped.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertNotContains(detail_resp, 'Update Coordinates')

        edit_url = reverse('inventory_manage:update', args=[self.conn_unmapped.pk])
        self.assertEqual(self.client.get(edit_url).status_code, 403)
        self.assertEqual(self.client.post(edit_url, {}).status_code, 403)

    def test_11_authorized_users_can_access_site_details_with_grouped_connections(self):
        for user in (self.viewer_user, self.engineer_user, self.admin_user):
            self.client.force_login(user)
            resp = self.client.get(reverse('locations:detail', args=[self.site_alpha.pk]))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Demo Substation Alpha')
            self.assertContains(resp, 'Primary Fiber Alpha')
            self.assertContains(resp, 'Backup LTE Alpha')
            self.assertContains(resp, '192.168.10.0/24')
            self.assertContains(resp, '192.168.11.0/24')

    def test_12_existing_ip_search_and_inventory_management_still_work(self):
        self.client.force_login(self.engineer_user)
        search_resp = self.client.get(reverse('inventory:search'), {'q': '192.168.10.25', 'search_type': 'ip'})
        self.assertEqual(search_resp.status_code, 200)
        self.assertEqual([r.pk for r in search_resp.context['page_obj']], [self.conn_alpha_1.pk])

        inv_resp = self.client.get(reverse('inventory_manage:list'))
        self.assertEqual(inv_resp.status_code, 200)
        self.assertContains(inv_resp, 'Demo Substation Alpha')

    def test_13_area_office_terminology_across_forms_pages_and_csv(self):
        self.client.force_login(self.admin_user)

        for route in (
            reverse('inventory:search'),
            reverse('inventory_manage:list'),
            reverse('inventory_manage:create'),
            reverse('inventory_manage:detail', args=[self.conn_alpha_1.pk]),
            reverse('locations:map'),
            reverse('locations:detail', args=[self.site_alpha.pk]),
        ):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Area Office')
            self.assertNotContains(resp, 'Subdivision', msg_prefix=f'Remaining Subdivision on {route}')

        csv_resp = self.client.get(reverse('inventory_manage:export_csv'))
        self.assertEqual(csv_resp.status_code, 200)
        header_line = csv_resp.content.decode('utf-8-sig').splitlines()[0]
        self.assertIn('area_office', header_line)
        self.assertNotIn('subdivision', header_line)

        # CSV import accepts new area_office column header cleanly
        area_csv = (
            'division,area_office,district,site_name,connection_name,provider,connection_type,ip_range\n'
            'Metro Grid,Central Area Office,Colombo,Area Site Z,Area Link Z,SampleNet,Fiber,10.240.0.0/24\n'
        ).encode('utf-8')
        upload = SimpleUploadedFile('area_office.csv', area_csv, content_type='text/csv')
        preview = self.client.post(reverse('inventory_manage:import_csv'), {'csv_file': upload})
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, '<th>Area Office</th>')
        commit = self.client.post(reverse('inventory_manage:import_csv'), {'confirm_token': preview.context['confirm_token']})
        self.assertRedirects(commit, reverse('inventory_manage:list'))
        self.assertTrue(NetworkInventory.objects.filter(site_name='Area Site Z', area_office='Central Area Office').exists())

    def test_14_circuit_id_label_and_connection_type_choices(self):
        self.client.force_login(self.admin_user)

        for route in (
            reverse('inventory_manage:create'),
            reverse('inventory_manage:update', args=[self.conn_alpha_1.pk]),
            reverse('inventory_manage:detail', args=[self.conn_alpha_1.pk]),
            reverse('inventory_manage:list'),
            reverse('inventory:search'),
            reverse('locations:detail', args=[self.site_alpha.pk]),
        ):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Circuit ID / Connection Number')
            self.assertNotContains(resp, 'Connection Name', msg_prefix=f'Remaining Connection Name on {route}')

        # Exact 6 active Connection Type choices only (no Wireless, Microwave, Leased Line, or VPN)
        expected_labels = [
            'Fiber Optic',
            'ADSL',
            'MPLS',
            'LTE / 4G / 5G',
            'Broadband',
            'Other',
        ]
        self.assertEqual([label for _, label in NetworkInventory.ConnectionType.choices], expected_labels)

        create_resp = self.client.get(reverse('inventory_manage:create'))
        edit_resp = self.client.get(reverse('inventory_manage:update', args=[self.conn_alpha_1.pk]))
        for form_resp in (create_resp, edit_resp):
            for label in expected_labels:
                self.assertContains(form_resp, label)
            for retired_label in ('Leased Line', 'Wireless', 'Microwave'):
                self.assertNotContains(form_resp, f'>{retired_label}<')
            self.assertNotContains(form_resp, 'connectionTypeHelpBox')
            self.assertNotContains(form_resp, 'connection-type-help-data')
            self.assertNotContains(form_resp, 'connectionTypeMeaning')
            self.assertNotContains(form_resp, 'connectionTypeExample')
            self.assertNotContains(form_resp, 'Cellular wireless broadband connection')
            self.assertNotContains(form_resp, 'Hilltop Repeater')

        # Create/import records using the 6 supported types
        types_csv = (
            'division,area_office,district,site_name,connection_name,provider,connection_type,ip_range\n'
            'Metro Grid,North Area Office,Colombo,Branch A,CKT-ADSL-01,SLT,ADSL,10.241.0.0/24\n'
            'Metro Grid,North Area Office,Colombo,Branch B,CKT-BB-01,Dialog,Broadband,10.242.0.0/24\n'
            'Metro Grid,North Area Office,Colombo,Branch C,CKT-FBR-01,SLT,Fiber,10.243.0.0/24\n'
            'Metro Grid,North Area Office,Colombo,Branch D,CKT-OTH-01,EDL,Other,10.244.0.0/24\n'
        ).encode('utf-8')
        upload = SimpleUploadedFile('conn_types.csv', types_csv, content_type='text/csv')
        preview = self.client.post(reverse('inventory_manage:import_csv'), {'csv_file': upload})
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, '<th>Circuit ID / Connection Number</th>')
        self.client.post(reverse('inventory_manage:import_csv'), {'confirm_token': preview.context['confirm_token']})

        self.assertEqual(
            NetworkInventory.objects.get(connection_name='CKT-ADSL-01').connection_type,
            NetworkInventory.ConnectionType.ADSL,
        )
        self.assertEqual(
            NetworkInventory.objects.get(connection_name='CKT-BB-01').connection_type,
            NetworkInventory.ConnectionType.BROADBAND,
        )
        self.assertEqual(
            NetworkInventory.objects.get(connection_name='CKT-FBR-01').connection_type_label,
            'Fiber Optic',
        )
        self.assertEqual(
            NetworkInventory.objects.get(connection_name='CKT-OTH-01').connection_type,
            NetworkInventory.ConnectionType.OTHER,
        )

        # Verify legacy database values remain preserved and safely displayed without silent conversion
        legacy_record = NetworkInventory(
            division='Metro Grid',
            area_office='North Area Office',
            district='Colombo',
            site_name='Legacy Preserved Site',
            connection_name='CKT-LEGACY-VPN',
            provider='SampleTel',
            connection_type='VPN',
            ip_range='10.245.0.0/24',
        )
        NetworkInventory.objects.bulk_create([legacy_record])
        saved_legacy = NetworkInventory.objects.get(connection_name='CKT-LEGACY-VPN')
        self.assertTrue(saved_legacy.is_legacy_connection_type)
        self.assertEqual(saved_legacy.connection_type_label, 'VPN (Legacy)')
        detail_resp = self.client.get(reverse('inventory_manage:detail', args=[saved_legacy.pk]))
        self.assertContains(detail_resp, 'VPN (Legacy)')
        update_resp = self.client.get(reverse('inventory_manage:update', args=[saved_legacy.pk]))
        self.assertContains(update_resp, 'VPN (Legacy)')

    def test_15_location_map_role_based_site_directory_visibility(self):
        map_url = reverse('locations:map')
        api_url = reverse('locations:api_sites')

        # 1. Admin: Interactive map + Site Locations Directory visible and functional
        self.client.force_login(self.admin_user)
        admin_map = self.client.get(map_url)
        self.assertEqual(admin_map.status_code, 200)
        self.assertContains(admin_map, 'edlLeafletMap')
        self.assertContains(admin_map, 'Site Locations Directory')
        self.assertContains(admin_map, 'edlLocationListPanel')
        self.assertContains(admin_map, 'edlLocationTableBody')
        self.assertContains(admin_map, 'data-view-mode="split"')
        self.assertContains(admin_map, 'Demo Substation Alpha')
        self.assertContains(admin_map, 'data-zoom-site=')
        self.assertIsNotNone(admin_map.context['page_obj'])
        self.assertTrue(admin_map.context['show_site_directory'])
        admin_api = self.client.get(api_url, {'area_office': 'North Metro'})
        self.assertEqual(admin_api.status_code, 200)
        self.assertGreaterEqual(len(admin_api.json()['markers']), 1)

        # 2. Network Engineer: Interactive map + Site Locations Directory preserved and functional
        self.client.force_login(self.engineer_user)
        eng_map = self.client.get(map_url)
        self.assertEqual(eng_map.status_code, 200)
        self.assertContains(eng_map, 'edlLeafletMap')
        self.assertContains(eng_map, 'Site Locations Directory')
        self.assertContains(eng_map, 'edlLocationListPanel')
        self.assertContains(eng_map, 'edlLocationTableBody')
        self.assertContains(eng_map, 'data-view-mode="split"')
        self.assertContains(eng_map, 'Demo Substation Alpha')
        self.assertContains(eng_map, 'data-zoom-site=')
        self.assertIsNotNone(eng_map.context['page_obj'])
        self.assertTrue(eng_map.context['show_site_directory'])
        eng_api = self.client.get(api_url, {'area_office': 'North Metro'})
        self.assertEqual(eng_api.status_code, 200)
        self.assertEqual(eng_api.json()['markers'][0]['site_name'], 'Demo Substation Alpha')

        # 3. Viewer: Interactive map, filters, and API data preserved; Site Locations Directory hidden
        self.client.force_login(self.viewer_user)
        viewer_map = self.client.get(map_url)
        self.assertEqual(viewer_map.status_code, 200)
        self.assertContains(viewer_map, 'edlLeafletMap')
        self.assertContains(viewer_map, 'Interactive Site Map')
        self.assertContains(viewer_map, 'edlLocationFilterForm')
        self.assertNotContains(viewer_map, 'Site Locations Directory')
        self.assertNotContains(viewer_map, 'edlLocationListPanel')
        self.assertNotContains(viewer_map, 'edlLocationTableBody')
        self.assertNotContains(viewer_map, 'data-view-mode')
        self.assertFalse(viewer_map.context['show_site_directory'])
        self.assertIsNone(viewer_map.context['page_obj'])
        viewer_api = self.client.get(api_url)
        self.assertEqual(viewer_api.status_code, 200)
        self.assertEqual(viewer_api.json()['mapped_count'], 2)
