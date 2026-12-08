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
        from django.db import DatabaseError

        with patch('apps.core.views.connection.cursor', side_effect=DatabaseError('db down')):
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
