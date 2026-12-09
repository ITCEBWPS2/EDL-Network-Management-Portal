from decimal import Decimal

from django.core.management.base import BaseCommand

from apps.inventory.models import NetworkInventory, SiteLocation

SAMPLE_RECORDS = [
    {
        'division': 'Metro Grid (Sample)',
        'area_office': 'North Metro',
        'district': 'Colombo Demo',
        'site_name': 'Demo Substation Alpha',
        'connection_name': 'Primary MPLS Link Alpha',
        'provider': 'SampleNet Fiber',
        'connection_type': NetworkInventory.ConnectionType.MPLS,
        'ip_range': '192.168.10.0/24',
        'gateway_ip': '192.168.10.1',
        'address': '100 Sample Grid Avenue, Demo Sector 1',
        'latitude': Decimal('6.927079'),
        'longitude': Decimal('79.861244'),
        'description': '[Sample Data] Demonstration /24 substation LAN allocation for CIDR lookup testing.',
    },
    {
        'division': 'Metro Grid (Sample)',
        'area_office': 'North Metro',
        'district': 'Colombo Demo',
        'site_name': 'Demo SCADA Relay A1',
        'connection_name': 'SCADA Telemetry Fiber A1',
        'provider': 'SampleNet Fiber',
        'connection_type': NetworkInventory.ConnectionType.FIBER,
        'ip_range': '192.168.10.16/28',
        'gateway_ip': '192.168.10.17',
        'address': 'Bay 4, Demo Substation Alpha, Demo Sector 1',
        'latitude': Decimal('6.931200'),
        'longitude': Decimal('79.864500'),
        'description': '[Sample Data] Overlapping /28 SCADA subnet inside 192.168.10.0/24 for specificity testing.',
    },
    {
        'division': 'Metro Grid (Sample)',
        'area_office': 'North Metro',
        'district': 'Colombo Demo',
        'site_name': 'Demo RTU Control Rack',
        'connection_name': 'RTU Uplink Fiber 01',
        'provider': 'DemoTel Carrier',
        'connection_type': NetworkInventory.ConnectionType.FIBER,
        'ip_range': '192.168.10.24/30',
        'gateway_ip': '192.168.10.25',
        'address': 'Control Room Rack B, Demo Substation Alpha',
        'latitude': Decimal('6.927500'),
        'longitude': Decimal('79.862100'),
        'description': '[Sample Data] Overlapping /30 point-to-point subnet inside /28 and /24 (most specific match for 192.168.10.25).',
    },
    {
        'division': 'Western Grid (Sample)',
        'area_office': 'Coastal North',
        'district': 'Gampaha Demo',
        'site_name': 'Demo Regional Hub West',
        'connection_name': 'Western Core Backbone Ring',
        'provider': 'DemoTel Carrier',
        'connection_type': NetworkInventory.ConnectionType.FIBER,
        'ip_range': '10.200.0.0/16',
        'gateway_ip': '10.200.0.1',
        'address': '45 Coastal Transmission Rd, Gampaha Demo Zone',
        'latitude': Decimal('7.091700'),
        'longitude': Decimal('79.999400'),
        'description': '[Sample Data] Regional /16 supernet demonstration record.',
    },
    {
        'division': 'Western Grid (Sample)',
        'area_office': 'Coastal North',
        'district': 'Gampaha Demo',
        'site_name': 'Demo Distribution Yard B',
        'connection_name': 'Distribution Broadband Backup B',
        'provider': 'SampleLink Telecom',
        'connection_type': NetworkInventory.ConnectionType.BROADBAND,
        'ip_range': '10.200.40.0/24',
        'gateway_ip': '10.200.40.1',
        'address': 'Plot 12, Industrial Park Demo, Gampaha',
        'latitude': Decimal('7.084200'),
        'longitude': Decimal('80.012300'),
        'description': '[Sample Data] /24 distribution yard subnet overlapping 10.200.0.0/16.',
    },
    {
        'division': 'Western Grid (Sample)',
        'area_office': 'Coastal North',
        'district': 'Gampaha Demo',
        'site_name': 'Demo Feeder Switchgear B2',
        'connection_name': 'Feeder Automation Fiber B2',
        'provider': 'SampleNet Fiber',
        'connection_type': NetworkInventory.ConnectionType.FIBER,
        'ip_range': '10.200.40.64/26',
        'gateway_ip': '10.200.40.65',
        'address': 'Feeder Bay 2, Industrial Park Demo, Gampaha',
        'latitude': Decimal('7.086100'),
        'longitude': Decimal('80.014800'),
        'description': '[Sample Data] /26 feeder automation subnet overlapping /24 and /16.',
    },
    {
        'division': 'Southern Grid (Sample)',
        'area_office': 'Harbor Zone',
        'district': 'Galle Demo',
        'site_name': 'Demo Coastal Switching Station',
        'connection_name': 'Harbor ADSL Link 02',
        'provider': 'SkyWave Demo',
        'connection_type': NetworkInventory.ConnectionType.ADSL,
        'ip_range': '172.24.15.0/24',
        'gateway_ip': '172.24.15.1',
        'address': '88 Lighthouse Pier Rd, Galle Demo',
        'latitude': Decimal('6.053500'),
        'longitude': Decimal('80.221000'),
        'description': '[Sample Data] ADSL backhaul demonstration record.',
    },
    {
        'division': 'Central Hill (Sample)',
        'area_office': 'Highland East',
        'district': 'Kandy Demo',
        'site_name': 'Demo Hilltop Repeater',
        'connection_name': 'Highland LTE Failover Link',
        'provider': 'MobileGrid Demo',
        'connection_type': NetworkInventory.ConnectionType.LTE,
        'ip_range': '172.24.88.0/27',
        'gateway_ip': '172.24.88.1',
        'address': 'Ridge Tower 3, Peradeniya Demo Hill',
        'latitude': Decimal('7.290600'),
        'longitude': Decimal('80.633700'),
        'description': '[Sample Data] Cellular failover demonstration record.',
    },
    {
        'division': 'Eastern Grid (Sample)',
        'area_office': 'Lagoon Basin',
        'district': 'Batticaloa Demo',
        'site_name': 'Demo Metering Depot East',
        'connection_name': 'AMI Collector Broadband Circuit',
        'provider': 'SampleLink Telecom',
        'connection_type': NetworkInventory.ConnectionType.BROADBAND,
        'ip_range': '198.51.100.0/26',
        'gateway_ip': '198.51.100.1',
        'address': '19 Lagoon Causeway, Batticaloa Demo',
        'latitude': Decimal('7.710200'),
        'longitude': Decimal('81.692400'),
        'description': '[Sample Data] RFC 5737 documentation CIDR block for demonstration testing.',
    },
    {
        'division': 'Northern Grid (Sample)',
        'area_office': 'Peninsula Sector',
        'district': 'Jaffna Demo',
        'site_name': 'Demo Solar Feeder Station',
        'connection_name': 'Solar Telemetry MPLS Uplink',
        'provider': 'SampleNet Fiber',
        'connection_type': NetworkInventory.ConnectionType.MPLS,
        'ip_range': '203.0.113.128/25',
        'gateway_ip': '203.0.113.129',
        'address': 'Solar Park Gate 2, Jaffna Demo',
        'latitude': Decimal('9.661500'),
        'longitude': Decimal('80.025500'),
        'description': '[Sample Data] RFC 5737 documentation CIDR block for demonstration testing.',
    },
    {
        'division': 'Metro Grid (Sample)',
        'area_office': 'South Metro',
        'district': 'Colombo Demo',
        'site_name': 'Demo IPv6 Test Lab',
        'connection_name': 'IPv6 Readiness Lab Link',
        'provider': 'SampleNet Fiber',
        'connection_type': NetworkInventory.ConnectionType.FIBER,
        'ip_range': '2001:db8:ed10::/48',
        'gateway_ip': '2001:db8:ed10::1',
        'address': 'Engineering Test Lab, Demo Sector 5',
        'latitude': None,
        'longitude': None,
        'description': '[Sample Data] RFC 3849 IPv6 documentation prefix (unmapped coordinates example).',
    },
]


class Command(BaseCommand):
    help = 'Load fictional demonstration NetworkInventory and SiteLocation records for testing.'

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0

        for item in SAMPLE_RECORDS:
            data = dict(item)
            lat = data.pop('latitude', None)
            lon = data.pop('longitude', None)

            site, _ = SiteLocation.objects.update_or_create(
                division=data['division'],
                area_office=data['area_office'],
                district=data['district'],
                site_name=data['site_name'],
                defaults={
                    'full_address': data['address'],
                    'latitude': lat,
                    'longitude': lon,
                    'is_sample': True,
                },
            )

            defaults = {**data, 'site_location': site, 'is_sample': True}
            _, created = NetworkInventory.objects.update_or_create(
                ip_range=data['ip_range'],
                site_name=data['site_name'],
                connection_name=data['connection_name'],
                defaults=defaults,
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Sample network inventory ready ({created_count} created, {updated_count} updated).'
            )
        )
