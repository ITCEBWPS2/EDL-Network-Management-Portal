from django.core.management.base import BaseCommand, CommandError

from apps.monitoring.models import ZabbixSyncStatus
from apps.monitoring.services import sync_zabbix_inventory


class Command(BaseCommand):
    help = 'Synchronize monitored hosts and active problems from the configured Zabbix server.'

    def handle(self, *args, **options):
        status = sync_zabbix_inventory()
        summary = f'[{status.get_status_display()}] {status.message}'
        if status.status == ZabbixSyncStatus.Status.CONNECTED:
            self.stdout.write(self.style.SUCCESS(summary))
            return

        raise CommandError(summary)
