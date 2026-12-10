from django.db import migrations

REASON = 'timataka.net publishes split times as final results for this event'

# Event URL fragment -> the year the event was actually held. timataka.net
# titles the 2015 and 2017 pages with the previous year.
EVENT_YEARS = {
    'timataka.net/reykjavikurmarathon2014': 2014,
    'timataka.net/reykjavikurmarathon2015': 2015,
    'timataka.net/reykjavikurmarathon2016': 2016,
    'timataka.net/reykjavikurmarathon2017': 2017,
}

# Distance and type implied by the source's own race label. Two of these races
# had their distance "corrected" to 10 km to fit the split times.
LABEL_CLASSIFICATION = {
    '21 km': (21.0, 'half_marathon'),
    '42 km': (42.0, 'marathon'),
}


def hide_split_time_races(apps, schema_editor):
    """
    The Reykjavíkurmaraþon 2014-2017 result pages on timataka.net list 5 km or
    10 km split times in the "Final" column (a 32:44 half marathon winner), and
    their 10 km pages are empty. Hide those races so the times stay out of
    runner histories and race comparisons.
    """
    Event = apps.get_model('races', 'Event')
    Race = apps.get_model('races', 'Race')

    for url_fragment, year in EVENT_YEARS.items():
        wrong_name = f'Reykjavíkurmaraþon {year - 1}'
        right_name = f'Reykjavíkurmaraþon {year}'
        for event in Event.objects.filter(url__contains=url_fragment):
            if event.name == wrong_name:
                event.name = right_name
                event.save(update_fields=['name'])

            for race in Race.objects.filter(event=event):
                update_fields = ['is_hidden', 'hidden_reason']
                race.is_hidden = True
                race.hidden_reason = REASON
                if race.name.startswith(f'{wrong_name} - '):
                    race.name = right_name + race.name[len(wrong_name):]
                    update_fields.append('name')
                label = race.name.rsplit(' - ', 1)[-1]
                if label in LABEL_CLASSIFICATION:
                    race.distance_km, race.race_type = LABEL_CLASSIFICATION[label]
                    update_fields += ['distance_km', 'race_type']
                race.save(update_fields=update_fields)


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0022_race_is_hidden'),
    ]

    operations = [
        migrations.RunPython(hide_split_time_races, migrations.RunPython.noop),
    ]
