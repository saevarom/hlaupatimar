"""
Correct estimated corsa.is race dates from the results pages already cached.

corsa.is lists events without dates, so discovery stored an estimate (a
typical date for a few known events, otherwise 15 June). New scrapes now take
the real date from the results page; this command applies the same correction
to races scraped earlier, using their cached HTML. It makes no network
requests.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from races.models import Race
from races.services import ScrapingService


class Command(BaseCommand):
    help = 'Correct estimated corsa.is race dates from cached results pages (no network requests).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would change without saving',
        )
        parser.add_argument(
            '--race-ids',
            nargs='+',
            type=int,
            help='Only consider these race IDs',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        service = ScrapingService()

        races = Race.objects.filter(source='corsa.is').exclude(cached_html='').order_by('date', 'id')
        if options.get('race_ids'):
            races = races.filter(id__in=options['race_ids'])

        checked = 0
        changed = 0
        try:
            with transaction.atomic():
                for race in races.iterator(chunk_size=20):
                    checked += 1
                    old_date = race.date
                    new_date = service.update_corsa_race_date_from_html(race, race.cached_html)
                    if new_date is None:
                        continue
                    changed += 1
                    self.stdout.write(f"  race {race.id}: {old_date} -> {new_date}  {race.name}")

                if dry_run:
                    transaction.set_rollback(True)
        finally:
            service.corsa_scraper.close()

        verb = 'Would correct' if dry_run else 'Corrected'
        self.stdout.write(
            self.style.SUCCESS(f"{verb} {changed} of {checked} corsa races with cached pages")
        )
