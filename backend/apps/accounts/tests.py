from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import PortalAuditLog
from apps.inventory.models import InventoryAuditLog, NetworkInventory, SiteLocation

User = get_user_model()


class AuthenticationAndRoleTests(TestCase):
    def setUp(self):
        self.password = 'EdlSecurePass!2026'
        self.admin_user = User.objects.create_user(
            username='admin_user',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.engineer_user = User.objects.create_user(
            username='engineer_user',
            password=self.password,
            role=User.Role.ENGINEER,
        )
        self.viewer_user = User.objects.create_user(
            username='viewer_user',
            password=self.password,
            role=User.Role.VIEWER,
        )
        self.super_user = User.objects.create_superuser(
            username='root_admin',
            email='root@edl.local',
            password=self.password,
        )

    def test_login_page_loads_with_required_elements(self):
        response = self.client.get(reverse('accounts:login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'EDL Network Management Portal')
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'data-password-toggle')
        self.assertContains(response, 'edl-network-bg')
        self.assertContains(response, 'Sign In to Portal')

    def test_valid_login_redirects_to_main_menu(self):
        response = self.client.post(
            reverse('accounts:login'),
            {'username': 'engineer_user', 'password': self.password},
        )
        self.assertRedirects(response, reverse('core:home'))
        self.assertIn('_auth_user_id', self.client.session)

    def test_invalid_login_is_rejected_with_error_message(self):
        response = self.client.post(
            reverse('accounts:login'),
            {'username': 'engineer_user', 'password': 'WrongPassword123!'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, 'Invalid username or password.')
        self.assertContains(response, 'is-invalid')

    def test_empty_login_submission_shows_field_validation_errors(self):
        response = self.client.post(
            reverse('accounts:login'),
            {'username': '', 'password': ''},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, 'This field is required.')

    def test_logout_requires_post_and_clears_session(self):
        self.client.force_login(self.viewer_user)
        get_response = self.client.get(reverse('accounts:logout'))
        self.assertEqual(get_response.status_code, 405)

        post_response = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(post_response, reverse('accounts:login'))
        self.assertNotIn('_auth_user_id', self.client.session)

        home_after_logout = self.client.get(reverse('core:home'))
        self.assertRedirects(home_after_logout, f"{reverse('accounts:login')}?next={reverse('core:home')}")

    def test_superuser_defaults_to_admin_role(self):
        self.assertEqual(self.super_user.role, User.Role.ADMIN)
        self.assertEqual(self.super_user.display_role, 'Admin')
        self.assertTrue(self.super_user.is_portal_admin)
        self.assertFalse(self.super_user.is_viewer)

    def test_role_helpers(self):
        self.assertTrue(self.admin_user.is_portal_admin)
        self.assertTrue(self.engineer_user.is_network_engineer)
        self.assertTrue(self.viewer_user.is_viewer)
        self.assertTrue(self.engineer_user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER))
        self.assertFalse(self.viewer_user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER))


class PortalAdministrationAndAuditTests(TestCase):
    def setUp(self):
        self.password = 'EdlAdminSecret!2026'
        self.admin_user = User.objects.create_user(
            username='portal_admin_user',
            password=self.password,
            role=User.Role.ADMIN,
            email='admin@edl.local',
        )
        self.engineer_user = User.objects.create_user(
            username='portal_eng_user',
            password=self.password,
            role=User.Role.ENGINEER,
            email='eng@edl.local',
        )
        self.viewer_user = User.objects.create_user(
            username='portal_view_user',
            password=self.password,
            role=User.Role.VIEWER,
            email='view@edl.local',
        )

    def test_non_admin_roles_receive_403_on_admin_endpoints(self):
        admin_urls = [
            reverse('portal_admin:user_list'),
            reverse('portal_admin:user_create'),
            reverse('portal_admin:user_edit', args=[self.viewer_user.pk]),
            reverse('portal_admin:user_password', args=[self.viewer_user.pk]),
            reverse('portal_admin:audit_logs'),
        ]
        for non_admin in (self.engineer_user, self.viewer_user):
            self.client.force_login(non_admin)
            for url in admin_urls:
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 403, f'{non_admin.role} unexpectedly accessed {url}')
            toggle_resp = self.client.post(reverse('portal_admin:user_toggle_active', args=[self.viewer_user.pk]))
            self.assertEqual(toggle_resp.status_code, 403)
            delete_resp = self.client.post(reverse('portal_admin:user_delete', args=[self.viewer_user.pk]))
            self.assertEqual(delete_resp.status_code, 403)

    def test_admin_can_create_edit_toggle_and_reset_password_with_audit_logs(self):
        self.client.force_login(self.admin_user)

        # Create user
        new_pw = 'CreatedStaffPass!2026'
        create_resp = self.client.post(
            reverse('portal_admin:user_create'),
            {
                'username': 'opsuser01',
                'first_name': 'Nimal',
                'last_name': 'Perera',
                'email': 'nimal@edl.local',
                'department': 'NOC',
                'role': User.Role.ENGINEER,
                'is_active': 'on',
                'password1': new_pw,
                'password2': new_pw,
            },
        )
        self.assertRedirects(create_resp, reverse('portal_admin:user_list'))
        created = User.objects.get(username='opsuser01')
        self.assertEqual(created.role, User.Role.ENGINEER)
        self.assertTrue(created.check_password(new_pw))
        create_log = PortalAuditLog.objects.filter(
            action=PortalAuditLog.Action.USER_CREATED,
            target='User "opsuser01"',
        ).first()
        self.assertIsNotNone(create_log)
        self.assertNotIn(new_pw, create_log.details)

        # Edit user and assign new role
        edit_resp = self.client.post(
            reverse('portal_admin:user_edit', args=[created.pk]),
            {
                'first_name': 'Nimal',
                'last_name': 'Perera',
                'email': 'nimal@edl.local',
                'department': 'Core Ops',
                'role': User.Role.ADMIN,
                'is_active': 'on',
            },
        )
        self.assertRedirects(edit_resp, reverse('portal_admin:user_list'))
        created.refresh_from_db()
        self.assertEqual(created.role, User.Role.ADMIN)
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.USER_ROLE_CHANGED,
                target='User "opsuser01"',
            ).exists()
        )

        # Toggle active status
        toggle_resp = self.client.post(reverse('portal_admin:user_toggle_active', args=[created.pk]))
        self.assertRedirects(toggle_resp, reverse('portal_admin:user_list'))
        created.refresh_from_db()
        self.assertFalse(created.is_active)
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.USER_STATUS_CHANGED,
                target='User "opsuser01"',
            ).exists()
        )

        # Reset password securely without logging secret
        reset_pw = 'ResetStaffPass!2026'
        pw_resp = self.client.post(
            reverse('portal_admin:user_password', args=[created.pk]),
            {'new_password1': reset_pw, 'new_password2': reset_pw},
        )
        self.assertRedirects(pw_resp, reverse('portal_admin:user_list'))
        created.refresh_from_db()
        self.assertTrue(created.check_password(reset_pw))
        pw_log = PortalAuditLog.objects.filter(
            action=PortalAuditLog.Action.USER_PASSWORD_RESET,
            target='User "opsuser01"',
        ).first()
        self.assertIsNotNone(pw_log)
        self.assertNotIn(reset_pw, pw_log.details)

    def test_admin_cannot_deactivate_own_account(self):
        self.client.force_login(self.admin_user)
        resp = self.client.post(reverse('portal_admin:user_toggle_active', args=[self.admin_user.pk]))
        self.assertRedirects(resp, reverse('portal_admin:user_list'))
        self.admin_user.refresh_from_db()
        self.assertTrue(self.admin_user.is_active)

    def test_auth_signals_record_login_logout_and_failed_login_without_passwords(self):
        wrong_pw = 'SecretWrongPassword!99'
        self.client.post(reverse('accounts:login'), {'username': 'portal_view_user', 'password': wrong_pw})
        fail_log = PortalAuditLog.objects.filter(
            action=PortalAuditLog.Action.LOGIN_FAILED,
            actor_username='portal_view_user',
        ).first()
        self.assertIsNotNone(fail_log)
        self.assertNotIn(wrong_pw, fail_log.details)

        self.client.post(reverse('accounts:login'), {'username': 'portal_view_user', 'password': self.password})
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.LOGIN,
                actor_username='portal_view_user',
            ).exists()
        )

        self.client.post(reverse('accounts:logout'))
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.LOGOUT,
                actor_username='portal_view_user',
            ).exists()
        )

    def test_admin_audit_logs_viewer_filters(self):
        self.client.force_login(self.admin_user)
        resp = self.client.get(
            reverse('portal_admin:audit_logs'),
            {'action': PortalAuditLog.Action.LOGIN, 'q': 'portal_admin_user'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Portal Audit Logs')
        self.assertContains(resp, 'portal_admin_user')

    def test_admin_can_delete_user_with_confirmation_modal_and_preserve_records(self):
        site = SiteLocation.objects.create(
            division='Central',
            area_office='Kandy Office',
            district='Kandy',
            site_name='Delete Preserve Site',
        )
        inv = NetworkInventory.objects.create(
            site_location=site,
            division='Central',
            area_office='Kandy Office',
            district='Kandy',
            site_name='Delete Preserve Site',
            connection_name='CIR-DEL-01',
            provider='ISP',
            connection_type=NetworkInventory.ConnectionType.FIBER,
            ip_range='10.99.1.0/24',
            created_by=self.engineer_user,
            updated_by=self.engineer_user,
        )
        inv_log = InventoryAuditLog.objects.create(
            inventory_record=inv,
            record_id_snapshot=inv.pk,
            record_summary=f'{inv.site_name} / {inv.connection_name}',
            action=InventoryAuditLog.Action.CREATED,
            performed_by=self.engineer_user,
            username_snapshot=self.engineer_user.username,
            details='Initial create',
        )

        self.client.force_login(self.admin_user)
        list_resp = self.client.get(reverse('portal_admin:user_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, 'edlDeleteUserModal')
        self.assertContains(list_resp, f'data-delete-username="{self.engineer_user.username}"')

        delete_resp = self.client.post(
            reverse('portal_admin:user_delete', args=[self.engineer_user.pk]),
            follow=True,
        )
        self.assertEqual(delete_resp.status_code, 200)
        self.assertFalse(User.objects.filter(pk=self.engineer_user.pk).exists())
        self.assertTrue(
            PortalAuditLog.objects.filter(
                action=PortalAuditLog.Action.USER_STATUS_CHANGED,
                target=f'User "{self.engineer_user.username}"',
                details__icontains='deleted',
            ).exists()
        )

        # Related inventory and audit records remain intact with SET_NULL
        inv.refresh_from_db()
        inv_log.refresh_from_db()
        self.assertIsNone(inv.created_by)
        self.assertIsNone(inv.updated_by)
        self.assertIsNone(inv_log.performed_by)
        self.assertEqual(inv_log.username_snapshot, 'portal_eng_user')

    def test_admin_cannot_delete_self_or_last_active_admin(self):
        self.client.force_login(self.admin_user)

        # Self-delete is blocked
        self_del = self.client.post(reverse('portal_admin:user_delete', args=[self.admin_user.pk]))
        self.assertRedirects(self_del, reverse('portal_admin:user_list'))
        self.assertTrue(User.objects.filter(pk=self.admin_user.pk).exists())

        # Demoting the last active Admin is rejected
        demote_resp = self.client.post(
            reverse('portal_admin:user_edit', args=[self.admin_user.pk]),
            {
                'first_name': '',
                'last_name': '',
                'email': '',
                'department': '',
                'role': User.Role.VIEWER,
                'is_active': 'on',
            },
        )
        self.assertEqual(demote_resp.status_code, 200)
        self.assertContains(demote_resp, 'You cannot remove the Admin role from your own account.')
        self.admin_user.refresh_from_db()
        self.assertEqual(self.admin_user.effective_role, User.Role.ADMIN)
        self.assertTrue(self.admin_user.is_active)

        from apps.accounts.views import _other_active_admins_exist
        self.assertFalse(_other_active_admins_exist(self.admin_user))

        # With a second active Admin, _other_active_admins_exist becomes True and deleting second Admin leaves self.admin_user protected
        second_admin = User.objects.create_user(
            username='admin2',
            password=self.password,
            role=User.Role.ADMIN,
        )
        self.assertTrue(_other_active_admins_exist(self.admin_user))
        del_second = self.client.post(reverse('portal_admin:user_delete', args=[second_admin.pk]))
        self.assertRedirects(del_second, reverse('portal_admin:user_list'))
        self.assertFalse(User.objects.filter(pk=second_admin.pk).exists())
        self.assertFalse(_other_active_admins_exist(self.admin_user))

    def test_deactivated_user_cannot_login(self):
        self.client.force_login(self.admin_user)
        toggle_resp = self.client.post(reverse('portal_admin:user_toggle_active', args=[self.viewer_user.pk]))
        self.assertRedirects(toggle_resp, reverse('portal_admin:user_list'))
        self.viewer_user.refresh_from_db()
        self.assertFalse(self.viewer_user.is_active)

        self.client.logout()
        login_resp = self.client.post(
            reverse('accounts:login'),
            {'username': self.viewer_user.username, 'password': self.password},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.assertFalse(login_resp.wsgi_request.user.is_authenticated)

    def test_create_user_username_validation_rules(self):
        self.client.force_login(self.admin_user)
        valid_pw = 'EdlCreatePass!2026'
        base_payload = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'test@edl.local',
            'department': 'IT',
            'role': User.Role.VIEWER,
            'is_active': 'on',
            'password1': valid_pw,
            'password2': valid_pw,
        }

        existing_short = User.objects.create_user(
            username='dupuser01',
            password=self.password,
            role=User.Role.VIEWER,
        )

        invalid_cases = [
            ('', 'Username is required.'),
            ('Abcdef12345', 'Username must not exceed 10 characters.'),
            ('user 1', 'Username can contain English letters and numbers only.'),
            ('user_1', 'Username can contain English letters and numbers only.'),
            ('user@1', 'Username can contain English letters and numbers only.'),
            (existing_short.username, 'This username is already in use.'),
        ]
        for bad_username, expected_err in invalid_cases:
            payload = dict(base_payload, username=bad_username)
            resp = self.client.post(reverse('portal_admin:user_create'), payload)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, expected_err)

        # Valid English alphanumeric username up to 10 characters succeeds
        ok_resp = self.client.post(
            reverse('portal_admin:user_create'),
            dict(base_payload, username='EdlUser09'),
        )
        self.assertRedirects(ok_resp, reverse('portal_admin:user_list'))
        self.assertTrue(User.objects.filter(username='EdlUser09').exists())

        # Existing legacy account (longer/with underscores) remains untouched and editable
        edit_legacy = self.client.post(
            reverse('portal_admin:user_edit', args=[self.viewer_user.pk]),
            {
                'first_name': 'Updated',
                'last_name': 'Viewer',
                'email': '',
                'department': 'NOC',
                'role': User.Role.VIEWER,
                'is_active': 'on',
            },
        )
        self.assertRedirects(edit_legacy, reverse('portal_admin:user_list'))
        self.viewer_user.refresh_from_db()
        self.assertEqual(self.viewer_user.username, 'portal_view_user')

    def test_simple_username_and_password_allowed_with_secure_hashing(self):
        self.client.force_login(self.admin_user)

        # Create user kasun with simple password kasun (same as username, < 10 chars, lowercase only)
        create_resp = self.client.post(
            reverse('portal_admin:user_create'),
            {
                'username': 'kasun',
                'first_name': 'Kasun',
                'last_name': 'Silva',
                'email': '',
                'department': 'NOC',
                'role': User.Role.ENGINEER,
                'is_active': 'on',
                'password1': 'kasun',
                'password2': 'kasun',
            },
        )
        self.assertRedirects(create_resp, reverse('portal_admin:user_list'))
        kasun_user = User.objects.get(username='kasun')
        self.assertEqual(kasun_user.role, User.Role.ENGINEER)
        # Stored password must be hashed, never plaintext
        self.assertNotEqual(kasun_user.password, 'kasun')
        self.assertTrue(kasun_user.password.startswith('pbkdf2_'))
        self.assertTrue(kasun_user.check_password('kasun'))

        # Admin can reset password to another simple value without complexity errors
        reset_resp = self.client.post(
            reverse('portal_admin:user_password', args=[kasun_user.pk]),
            {'new_password1': '12345', 'new_password2': '12345'},
        )
        self.assertRedirects(reset_resp, reverse('portal_admin:user_list'))
        kasun_user.refresh_from_db()
        self.assertNotEqual(kasun_user.password, '12345')
        self.assertTrue(kasun_user.check_password('12345'))

        # Newly created user can sign in with simple password and keeps RBAC boundaries
        self.client.logout()
        login_resp = self.client.post(
            reverse('accounts:login'),
            {'username': 'kasun', 'password': '12345'},
        )
        self.assertRedirects(login_resp, reverse('core:home'))
        self.assertEqual(self.client.get(reverse('portal_admin:user_list')).status_code, 403)


class LoginRateLimitTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.password = 'EdlRateLimit!2026'
        self.user = User.objects.create_user(
            username='ratelimit1',
            password=self.password,
            role=User.Role.VIEWER,
        )

    def tearDown(self):
        from django.core.cache import cache

        cache.clear()

    def test_login_rate_limit_blocks_repeated_failed_attempts_and_resets_on_success(self):
        from django.test import override_settings

        login_url = reverse('accounts:login')
        with override_settings(
            LOGIN_RATE_LIMIT_ENABLED=True,
            LOGIN_RATE_LIMIT_MAX_ATTEMPTS=3,
            LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=10,
            LOGIN_RATE_LIMIT_WINDOW_SECONDS=300,
        ):
            for _ in range(2):
                resp = self.client.post(login_url, {'username': 'ratelimit1', 'password': 'WrongPassword!'})
                self.assertEqual(resp.status_code, 200)

            third_resp = self.client.post(login_url, {'username': 'ratelimit1', 'password': 'WrongPassword!'})
            self.assertEqual(third_resp.status_code, 429)
            self.assertContains(third_resp, 'Too many failed sign-in attempts.', status_code=429)

            blocked_resp = self.client.post(login_url, {'username': 'ratelimit1', 'password': self.password})
            self.assertEqual(blocked_resp.status_code, 429)
            self.assertNotIn('_auth_user_id', self.client.session)

        from django.core.cache import cache

        cache.clear()
        with override_settings(
            LOGIN_RATE_LIMIT_ENABLED=True,
            LOGIN_RATE_LIMIT_MAX_ATTEMPTS=3,
            LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=10,
        ):
            self.client.post(login_url, {'username': 'ratelimit1', 'password': 'WrongPassword!'})
            ok_resp = self.client.post(login_url, {'username': 'ratelimit1', 'password': self.password})
            self.assertRedirects(ok_resp, reverse('core:home'))
