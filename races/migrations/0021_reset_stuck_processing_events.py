from django.db import migrations


def reset_stuck_events(apps, schema_editor):
    """
    Events used to be marked 'processing' while their races were extracted.
    A run killed mid-event left them in that state forever, since only
    'discovered' events are picked up. Put them back in the queue.
    """
    Event = apps.get_model('races', 'Event')
    Event.objects.filter(status='processing').update(status='discovered')


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0020_sourcevisibility'),
    ]

    operations = [
        migrations.RunPython(reset_stuck_events, migrations.RunPython.noop),
    ]
