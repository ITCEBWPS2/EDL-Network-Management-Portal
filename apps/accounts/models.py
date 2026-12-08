from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class PortalUserManager(UserManager):
    """Ensure superusers created via CLI or scripts default to the Admin portal role."""

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('role', self.model.Role.ADMIN)
        return super().create_superuser(username, email=email, password=password, **extra_fields)


class User(AbstractUser):
    """
    Custom portal user with explicit role-based access control (RBAC).
    """

    class Role(models.TextChoices):
        ADMIN = 'ADMIN', 'Admin'
        ENGINEER = 'ENGINEER', 'Network Engineer'
        VIEWER = 'VIEWER', 'Viewer'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.VIEWER,
        help_text='Determines portal permissions across search, inventory, monitoring, and reports.',
    )
    department = models.CharField(max_length=100, blank=True)

    objects = PortalUserManager()

    @property
    def effective_role(self) -> str:
        if self.is_superuser:
            return self.Role.ADMIN
        if self.role in self.Role.values:
            return self.role
        return self.Role.VIEWER

    @property
    def display_role(self) -> str:
        return self.Role(self.effective_role).label

    @property
    def is_portal_admin(self) -> bool:
        return self.effective_role == self.Role.ADMIN

    @property
    def is_network_engineer(self) -> bool:
        return not self.is_superuser and self.role == self.Role.ENGINEER

    @property
    def is_viewer(self) -> bool:
        return not self.is_superuser and self.role == self.Role.VIEWER

    def has_any_role(self, *roles: str) -> bool:
        if self.is_superuser:
            return True
        return self.effective_role in roles

    def __str__(self) -> str:
        return f'{self.username} ({self.display_role})'
