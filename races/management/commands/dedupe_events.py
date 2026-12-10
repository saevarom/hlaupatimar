"""
Remove duplicate Timataka events created when an event page changed form.

Discovery stored `/slug/urslit/` while an event page had no race links and
the bare `/slug` once it had them, and matched on the exact stored URL. An
event first seen before its results went up was therefore discovered a second
time afterwards, with its own copy of the races and results.

This command groups events by `ScrapingService.timataka_event_key`, keeps one
event per group and deletes the others, but only when every race of a
duplicate is redundant:

- the kept event has a race with the same results URL (ignoring scheme and
  `www.`) and at least as many results, or
- every one of the race's results (bib and finish time) is already stored on
  the kept event. This covers an event first saved as a single race at
  `/urslit/` and later rediscovered with one race per distance.

A duplicate with pending correction suggestions is never deleted. Anything
else is reported and left alone.
"""

from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

import re

from races.models import Event, Race, RaceCorrectionSuggestion, Result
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
            kept_result_keys = self._result_keys(Result.objects.filter(race__event=keep))
            self.stdout.write(f"{key}: keeping event {keep.id} ({keep.url})")

            for duplicate in events:
                if duplicate.id == keep.id:
                    continue

                problem = self._why_not_safe(duplicate, kept_results, kept_result_keys)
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
    def _url_key(results_url):
        """Results URL without scheme or `www.`, so both host spellings match."""
        return re.sub(r'^https?://(?:www\.)?', '', (results_url or '').strip(), flags=re.IGNORECASE).lower()

    @classmethod
    def _results_by_url(cls, event):
        """Result counts for an event's races, keyed by normalised results URL."""
        counts = defaultdict(int)
        for row in (
            Race.objects.filter(event=event)
            .values('results_url')
            .annotate(result_count=Count('results'))
        ):
            counts[cls._url_key(row['results_url'])] += row['result_count']
        return counts

    @staticmethod
    def _result_keys(results):
        """Identity of each result: bib (or runner name when there is no bib) and finish time."""
        return {
            (bib or name, finish_time)
            for bib, name, finish_time in results.values_list('bib_number', 'runner__name', 'finish_time')
        }

    def _choose_event_to_keep(self, events):
        """Prefer the event with the most results, then the event-page URL, then the oldest."""
        def sort_key(event):
            total_results = sum(self._results_by_url(event).values())
            is_event_page = not event.url.rstrip('/').lower().endswith(('/urslit', '/raslisti'))
            return (-total_results, not is_event_page, event.id)

        return sorted(events, key=sort_key)[0]

    def _why_not_safe(self, duplicate, kept_results, kept_result_keys):
        """Return a reason the duplicate must be kept, or '' when it is redundant."""
        pending = RaceCorrectionSuggestion.objects.filter(race__event=duplicate).count()
        if pending:
            return f"it has {pending} correction suggestions"

        for race in Race.objects.filter(event=duplicate).annotate(result_count=Count('results')).order_by('id'):
            url_key = self._url_key(race.results_url)
            if url_key and url_key in kept_results and kept_results[url_key] >= race.result_count:
                continue

            if race.result_count:
                missing = self._result_keys(Result.objects.filter(race=race)) - kept_result_keys
                if not missing:
                    continue
                return (
                    f"its race {race.id} ({race.results_url}) has {len(missing)} of "
                    f"{race.result_count} results that are not on the kept event"
                )

            return f"its race {race.id} ({race.results_url}) is not on the kept event"
        return ''
