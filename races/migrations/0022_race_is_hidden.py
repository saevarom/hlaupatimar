from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('races', '0021_reset_stuck_processing_events'),
    ]

    operations = [
        migrations.AddField(
            model_name='race',
            name='hidden_reason',
            field=models.CharField(blank=True, help_text='Why the race is hidden (shown in admin only).', max_length=255),
        ),
        migrations.AddField(
            model_name='race',
            name='is_hidden',
            field=models.BooleanField(db_index=True, default=False, help_text='Hide this race and its results from all public endpoints.'),
        ),
    ]
