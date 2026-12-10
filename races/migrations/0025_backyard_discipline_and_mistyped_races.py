from django.db import migrations


def fix_backyard_races(apps, schema_editor):
    """
    Repair what 0024 left behind when it typed races by name alone.

    - A race with results but no laps on any of them was scraped from an
      ordinary results table: it is not a backyard ultra, whatever its name.
    - A backyard ultra is a running race. Races such as "Bakgarður 101" had
      no discipline, which keeps them and their events off the public site.
    """
    Race = apps.get_model('races', 'Race')
    Event = apps.get_model('races', 'Event')

    backyard = Race.objects.filter(race_type='backyard')

    mistyped_ids = list(
        backyard.filter(results__isnull=False)
        .exclude(results__laps__isnull=False)
        .values_list('id', flat=True)
        .distinct()
    )
    Race.objects.filter(id__in=mistyped_ids).update(race_type='other')

    backyard = Race.objects.filter(race_type='backyard')
    backyard.filter(discipline='unknown').update(discipline='running')
    Event.objects.filter(
        discipline='unknown',
        id__in=backyard.exclude(event__isnull=True).values_list('event_id', flat=True),
    ).update(discipline='running')


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0024_backyard_ultra'),
    ]

    operations = [
        migrations.RunPython(fix_backyard_races, migrations.RunPython.noop),
    ]
