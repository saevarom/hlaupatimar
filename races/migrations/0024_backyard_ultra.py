import django.core.validators
from django.db import migrations, models


RACE_TYPE_CHOICES = [
    ('marathon', 'Marathon'),
    ('half_marathon', 'Half Marathon'),
    ('10k', '10K'),
    ('5k', '5K'),
    ('trail', 'Trail Run'),
    ('ultra', 'Ultra Marathon'),
    ('backyard', 'Backyard Ultra'),
    ('other', 'Other'),
]

BACKYARD_LAP_KM = 6.7056


def mark_existing_backyard_races(apps, schema_editor):
    """
    Races already stored under a backyard name get the new type right away.
    Their results arrive with laps the next time the results are processed.
    """
    Race = apps.get_model('races', 'Race')
    Race.objects.filter(
        models.Q(name__icontains='bakgar') | models.Q(name__icontains='backyard')
    ).exclude(discipline__in=['biking', 'skiing']).update(
        race_type='backyard',
        distance_km=BACKYARD_LAP_KM,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0023_hide_reykjavikurmarathon_split_times'),
    ]

    operations = [
        migrations.AddField(
            model_name='result',
            name='laps',
            field=models.PositiveIntegerField(blank=True, help_text='Laps completed (backyard ultra)', null=True),
        ),
        migrations.AddField(
            model_name='result',
            name='distance_km',
            field=models.FloatField(
                blank=True,
                help_text='Distance this runner covered, when it differs per runner (backyard ultra)',
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
            ),
        ),
        migrations.AlterField(
            model_name='race',
            name='race_type',
            field=models.CharField(choices=RACE_TYPE_CHOICES, max_length=20),
        ),
        migrations.AlterField(
            model_name='race',
            name='distance_km',
            field=models.FloatField(
                help_text='Race distance. For a backyard ultra this is the length of one lap; '
                          'each result carries the distance that runner covered.',
                validators=[django.core.validators.MinValueValidator(0.1)],
            ),
        ),
        migrations.AlterField(
            model_name='racecorrectionsuggestion',
            name='current_race_type',
            field=models.CharField(choices=RACE_TYPE_CHOICES, default='other', max_length=20),
        ),
        migrations.AlterField(
            model_name='racecorrectionsuggestion',
            name='suggested_race_type',
            field=models.CharField(
                blank=True,
                choices=RACE_TYPE_CHOICES,
                help_text='Leave blank if no race type correction is being suggested.',
                max_length=20,
            ),
        ),
        migrations.RunPython(mark_existing_backyard_races, migrations.RunPython.noop),
    ]
