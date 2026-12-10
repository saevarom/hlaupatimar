from django.db import migrations
from django.db.models import Max


def apply_backyard_dnf_convention(apps, schema_editor):
    """
    By tradition only the last runner standing finishes a backyard ultra;
    everyone else is a DNF. Results were first stored as finished for anyone
    who completed a lap. The winner is the one runner with the most laps; if
    several share the top, nobody outlasted the others and there is no winner.
    """
    Race = apps.get_model('races', 'Race')
    Result = apps.get_model('races', 'Result')

    for race_id in Race.objects.filter(race_type='backyard').values_list('id', flat=True):
        lapped = Result.objects.filter(race_id=race_id, laps__isnull=False)
        top_laps = lapped.aggregate(top=Max('laps'))['top']
        if not top_laps:
            continue
        leaders = list(lapped.filter(laps=top_laps).values_list('id', flat=True))
        winner_ids = leaders if len(leaders) == 1 else []
        lapped.exclude(id__in=winner_ids).exclude(status='dnf').update(status='dnf')
        Result.objects.filter(id__in=winner_ids).exclude(status='finished').update(status='finished')


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0025_backyard_discipline_and_mistyped_races'),
    ]

    operations = [
        migrations.RunPython(apply_backyard_dnf_convention, migrations.RunPython.noop),
    ]
