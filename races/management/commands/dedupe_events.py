"""
Remove duplicate Timataka events created when an event page changed form.

Discovery stored `/slug/urslit/` while an event page had no race links and
the bare `/slug` once it had them, and matched on the exact stored URL. An
event first seen before its results went up was therefore discovered a second
time afterwards, with its own copy of the races and results.

This command groups events by `ScrapingService.timataka_event_key`, keeps one
event per group and deletes the others, but only when every race of a
duplicate also exists on the kept event (same results URL) with at least as
many results. Anything else is reported and left alone.
"""

from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

from races.models import Event, Race
from races.services import ScrapingService


class Command(BaseCommand):
    help = 'Remove duplicate Timataka events that differ only by event-page vs results-page URL.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be deleted without deleting',
        )
        parser.add_argument(
            '--event-ids',
            nargs='+',
            type=int,
            help='Only consider groups that contain one of these event IDs',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        only_ids = set(options.get('event_ids') or [])

        groups = defaultdict(list)
        for event in Event.objects.exclude(source='corsa.is').only('id', 'name', 'url', 'date').order_by('id'):
            key = ScrapingService.timataka_event_key(event.url)
            if key:
                groups[key].append(event)

        deleted_events = 0
        deleted_results = 0
        skipped = 0

        for key, events in sorted(groups.items()):
            if len(events) < 2:
                continue
            if only_ids and not only_ids.intersection(event.id for event in events):
                continue

            keep = self._choose_event_to_keep(events)
            kept_results = self._results_by_url(keep)
            self.stdout.write(f"{key}: keeping event {keep.id} ({keep.url})")

            for duplicate in events:
                if duplicate.id == keep.id:
                    continue

                problem = self._why_not_safe(duplicate, kept_results)
                if problem:
                    skipped += 1
                    self.stdout.write(
                        self.style.WARNING(f"  skipping event {duplicate.id} ({duplicate.url}): {problem}")
                    )
                    continue

                result_count = sum(self._results_by_url(duplicate).values())
                race_count = Race.objects.filter(event=duplicate).count()
                self.stdout.write(
                    f"  {'would delete' if dry_run else 'deleting'} event {duplicate.id} "
                    f"({duplicate.url}): {race_count} races, {result_count} results"
                )
                if not dry_run:
                    with transaction.atomic():
                        duplicate.delete()
                deleted_events += 1
                deleted_results += result_count

        verb = 'Would delete' if dry_run else 'Deleted'
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {deleted_events} duplicate events ({deleted_results} duplicate results); "
                f"skipped {skipped}"
            )
        )

    @staticmethod
    def _results_by_url(event):
        """Result counts for an event's races, keyed by results URL."""
        counts = defaultdict(int)
        for row in (
            Race.objects.filter(event=event)
            .values('results_url')
            .annotate(result_count=Count('results'))
        ):
            counts[row['results_url']] += row['result_count']
        return counts

    def _choose_event_to_keep(self, events):
        """Prefer the event with the most results, then the event-page URL, then the oldest."""
        def sort_key(event):
            total_results = sum(self._results_by_url(event).values())
            is_event_page = not event.url.rstrip('/').lower().endswith(('/urslit', '/raslisti'))
            return (-total_results, not is_event_page, event.id)

        return sorted(events, key=sort_key)[0]

    def _why_not_safe(self, duplicate, kept_results):
        """Return a reason the duplicate must be kept, or '' when it is redundant."""
        duplicate_results = self._results_by_url(duplicate)
        for results_url, result_count in duplicate_results.items():
            if not results_url:
                if result_count:
                    return "it has a race with results but no results URL"
                continue
            if results_url not in kept_results:
                return f"its race {results_url} is not on the kept event"
            if kept_results[results_url] < result_count:
                return (
                    f"its race {results_url} has more results "
                    f"({result_count}) than the kept event's ({kept_results[results_url]})"
                )
        return ''
