from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

User = get_user_model()


class HomeMenuTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='admin_staff',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='net_engineer',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='readonly_viewer',
            password=self.password,
            role=User.Role.VIEWER,
        )
        self.superuser_legacy = User.objects.create_user(
            username='legacy_super',
            password=self.password,
            is_superuser=True,
            is_staff=True,
            role=User.Role.VIEWER,
        )

    def test_unauthenticated_users_cannot_access_protected_pages(self):
        protected_routes = (
            'core:home',
            'inventory:search',
            'monitoring:dashboard',
            'reports:dashboard',
            'portal_admin:user_list',
            'portal_admin:audit_logs',
        )
        login_url = reverse('accounts:login')
        for route_name in protected_routes:
            target_url = reverse(route_name)
            response = self.client.get(target_url)
            self.assertRedirects(response, f'{login_url}?next={target_url}')

    def test_main_menu_displays_correct_username_and_role_for_all_roles(self):
        cases = (
            (self.admin_user, 'admin_staff', 'Admin'),
            (self.engineer_user, 'net_engineer', 'Network Engineer'),
            (self.viewer_user, 'readonly_viewer', 'Viewer'),
            (self.superuser_legacy, 'legacy_super', 'Admin'),
        )
        for user, expected_username, expected_role in cases:
            self.client.force_login(user)
            response = self.client.get(reverse('core:home'))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, expected_username)
            self.assertContains(response, expected_role)

    def test_main_menu_renders_three_feature_cards_and_navigation_without_device_stats(self):
        self.client.force_login(self.engineer_user)
        response = self.client.get(reverse('core:home'))
        self.assertEqual(response.status_code, 200)

        # Navigation links & feature card links via Django URL names
        self.assertContains(response, reverse('core:home'))
        self.assertContains(response, reverse('inventory:search'))
        self.assertContains(response, reverse('monitoring:dashboard'))
        self.assertContains(response, reverse('reports:dashboard'))
        self.assertContains(response, reverse('accounts:logout'))

        self.assertContains(response, 'Search')
        self.assertContains(response, 'Monitor')
        self.assertContains(response, 'Reports')

        # Main menu must NOT display online/offline device statistics
        body = response.content.decode('utf-8').lower()
        self.assertNotIn('online devices', body)
        self.assertNotIn('offline devices', body)

    def test_feature_card_routes_render_for_authenticated_users(self):
        self.client.force_login(self.engineer_user)
        for route_name in ('inventory:search', 'monitoring:dashboard', 'reports:dashboard'):
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, reverse('core:home'))


class HealthAndAdminToggleTests(TestCase):
    def test_health_endpoint_returns_ok_without_login(self):
        response = self.client.get(reverse('core:health'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'status': 'ok', 'database': 'ok'})

    def test_health_endpoint_returns_503_on_database_error(self):
        from unittest.mock import patch
        from django.db import DatabaseError, connection

        target_attr = (
            'apps.core.views.connection.ensure_connection'
            if connection.vendor == 'mongodb'
            else 'apps.core.views.connection.cursor'
        )
        with patch(target_attr, side_effect=DatabaseError('db down')):
            response = self.client.get(reverse('core:health'))
        self.assertEqual(response.status_code, 503)
        self.assertJSONEqual(response.content, {'status': 'error', 'database': 'unavailable'})

    def test_django_admin_route_respects_environment_toggle(self):
        import importlib
        from django.test import override_settings
        from django.urls import clear_url_caches
        import config.urls as root_urls

        try:
            with override_settings(DJANGO_ADMIN_ENABLED=False):
                clear_url_caches()
                importlib.reload(root_urls)
                disabled_resp = self.client.get('/admin/')
                self.assertEqual(disabled_resp.status_code, 404)
                portal_admin_resp = self.client.get(reverse('portal_admin:user_list'))
                self.assertEqual(portal_admin_resp.status_code, 302)

            with override_settings(DJANGO_ADMIN_ENABLED=True, DJANGO_ADMIN_URL='admin/'):
                clear_url_caches()
                importlib.reload(root_urls)
                enabled_resp = self.client.get('/admin/login/')
                self.assertEqual(enabled_resp.status_code, 200)
        finally:
            clear_url_caches()
            importlib.reload(root_urls)


class MongoDBBackendCompatibilityTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='mongo_admin',
            password='EdlSecurePass!2026',
            role=User.Role.ADMIN,
        )

    def test_mongodb_backend_uses_test_database_and_objectid_primary_keys(self):
        from bson import ObjectId
        from django.db import connection
        from apps.core.db_utils import is_mongodb, parse_pk

        self.assertTrue(is_mongodb())
        self.assertEqual(connection.vendor, 'mongodb')
        self.assertTrue(connection.settings_dict['NAME'].startswith('test_'))
        self.assertIsInstance(self.admin_user.pk, ObjectId)
        self.assertEqual(parse_pk(str(self.admin_user.pk)), self.admin_user.pk)
        self.assertIsNone(parse_pk('1'))
        self.assertIsNone(parse_pk('invalid-object-id'))

    def test_objectid_url_routing_rejects_integer_pks_with_404(self):
        from apps.inventory.models import NetworkInventory, SiteLocation
        from apps.inventory.services import log_inventory_action

        site = SiteLocation.objects.create(
            division='Division 03',
            area_office='Horana',
            district='Kalutara',
            site_name='Mongo Test Site',
        )
        inv = NetworkInventory.objects.create(
            site_location=site,
            division='Division 03',
            area_office='Horana',
            district='Kalutara',
            site_name='Mongo Test Site',
            connection_name='Mongo Fiber 01',
            provider='SLT',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.238.55.0/24',
        )
        audit = log_inventory_action(
            action='CREATED',
            user=self.admin_user,
            record=inv,
        )
        self.assertEqual(audit.record_id_snapshot, str(inv.pk))

        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.get(reverse('inventory:detail', args=[inv.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('locations:detail', args=[site.pk])).status_code, 200)
        self.assertEqual(self.client.get('/inventory/1/').status_code, 404)
        self.assertEqual(self.client.get('/locations/1/').status_code, 404)
        self.assertEqual(self.client.get('/monitoring/alerts/1/').status_code, 404)
        self.assertEqual(self.client.get('/portal-admin/users/1/edit/').status_code, 404)

    def test_alert_notification_settings_singleton_without_integer_pk(self):
        from bson import ObjectId
        from apps.monitoring.models import AlertNotificationSettings

        solo = AlertNotificationSettings.get_solo()
        self.assertIsInstance(solo.pk, ObjectId)

        second = AlertNotificationSettings(poll_interval_seconds=45, auto_poll_enabled=False)
        second.save()
        self.assertEqual(second.pk, solo.pk)
        self.assertEqual(AlertNotificationSettings.objects.count(), 1)
        self.assertEqual(AlertNotificationSettings.get_solo().poll_interval_seconds, 45)
