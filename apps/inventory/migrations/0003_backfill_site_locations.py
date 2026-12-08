from django.db import migrations


def backfill_site_locations(apps, schema_editor):
    NetworkInventory = apps.get_model('inventory', 'NetworkInventory')
    SiteLocation = apps.get_model('inventory', 'SiteLocation')

    for record in NetworkInventory.objects.filter(site_location__isnull=True):
        site, _ = SiteLocation.objects.get_or_create(
            division=record.division,
            subdivision=record.subdivision,
            district=record.district,
            site_name=record.site_name,
            defaults={'full_address': record.address or ''},
        )
        record.site_location = site
        record.save(update_fields=['site_location'])


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0002_inventoryauditlog_sitelocation_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill_site_locations, migrations.RunPython.noop),
    ]
