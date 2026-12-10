"""
Remove duplicate Result rows created when runner matching drifted between
scrapes of the same race.

Re-parsing a race after other races created richer runner profiles for the
same names could bind a participant to a different Runner than before, and
the (race, runner) get_or_create then inserted a second row for the same
person. Within a race the bib number is the stable identity, so duplicates
are groups of results sharing a bib and an equivalent runner name. The
oldest row (the one carrying the original runner binding and history) is
kept; newer rows are deleted, along with any runner profile that is left
with no results and no alias references.

Two more kinds of duplicate come from the source editing results after the
race, before the importer learned to follow such edits. In both the newest
row is the one that matches the source today, so the older row is dropped:

- a respelled name on the same bib (added diacritics, a completed surname, a
  fixed typo, as judged by `ScrapingService._is_respelling`), with the same
  status and finish time;
- a changed bib: the same runner twice in a race under different bibs with
  the same finish time.

A bib only counts as an identity when it can be one. Placeholder bibs
('0' on every row of a race timed without bibs) and bibs shared by three or
more rows of a race (teams) are skipped by every rule.

These two rules only compare rows saved by different scrapes. Two such rows
from one scrape mean the source itself lists the participant twice, and that
is left as the source has it.

Splits of a dropped row move to the kept row when the kept row has none.
"""

import re

from django.core.management.base import BaseCommand
from django.db.models import Q

from datetime import timedelta

from races.models import Race, Result, RunnerAlias, Split
from races.services import ScrapingService


def _norm_name(name):
    return re.sub(r'\s+', ' ', (name or '')).strip().casefold()


class Command(BaseCommand):
    help = 'Remove duplicate results of one participant within a race (same bib and name, respelled name, or changed bib).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--source',
            default='corsa.is',
            help="Race source to scan (default: corsa.is). Use 'all' for every source.",
        )
        parser.add_argument(
            '--race-ids',
            nargs='+',
            type=int,
            help='Specific race IDs to scan (overrides --source)',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Report what would be deleted without changing anything',
        )

    def handle(self, *args, **options):
        self.verbosity = options.get('verbosity', 1)
        if options.get('race_ids'):
            races = Race.objects.filter(id__in=options['race_ids'])
        elif options['source'] == 'all':
            races = Race.objects.all()
        else:
            races = Race.objects.filter(source=options['source'])

        dry_run = options['dry_run']
        total_deleted_results = 0
        total_deleted_runners = 0

        for race in races.order_by('id'):
            results = list(
                Result.objects.filter(race=race)
                .exclude(bib_number='')
                .select_related('runner')
                .order_by('created_at', 'id')
            )
            bib_counts = {}
            for result in results:
                bib_counts[result.bib_number] = bib_counts.get(result.bib_number, 0) + 1
            results = [
                result for result in results
                if not ScrapingService.is_placeholder_bib(result.bib_number)
                and bib_counts[result.bib_number] < self.SHARED_BIB_ROWS
            ]

            groups = {}
            for result in results:
                # A deleted instance loses its pk; keep the id for bookkeeping.
                result.row_id = result.id
                if not result.runner:
                    continue
                key = (result.bib_number, _norm_name(result.runner.name))
                groups.setdefault(key, []).append(result)

            self._race = race
            self._dry_run = dry_run
            self._dropped = set()
            self._deleted_runners = 0

            # Same bib and equivalent name: runner matching drifted. Keep the oldest.
            for (bib, _name), rows in groups.items():
                for dupe in rows[1:]:
                    self._drop(dupe, rows[0], 'same bib and name')

            # Same bib, respelled name, same outcome: keep the newest spelling.
            by_bib = {}
            for result in results:
                if result.runner and result.row_id not in self._dropped:
                    by_bib.setdefault(result.bib_number, []).append(result)
            for rows in by_bib.values():
                self._drop_older_matches(rows, self._is_respelled_pair, 'respelled name')

            # Same runner under another bib with the same time: keep the newest bib.
            by_runner = {}
            for result in results:
                if result.runner and result.row_id not in self._dropped:
                    by_runner.setdefault(result.runner_id, []).append(result)
            for rows in by_runner.values():
                self._drop_older_matches(rows, self._is_changed_bib_pair, 'changed bib')

            race_deleted = len(self._dropped)
            total_deleted_runners += self._deleted_runners

            if race_deleted:
                total_deleted_results += race_deleted
                self.stdout.write(
                    f"race {race.id} ({race.name}): "
                    f"{'would delete' if dry_run else 'deleted'} {race_deleted} duplicate results"
                )

        self.stdout.write(
            f"{'Would delete' if dry_run else 'Deleted'} {total_deleted_results} duplicate results "
            f"and {total_deleted_runners} orphaned runner profiles."
        )

    # A bib on this many rows of one race is a team or placeholder number.
    SHARED_BIB_ROWS = 3

    # Rows saved this close together came from the same scrape.
    SAME_SCRAPE_WINDOW = timedelta(minutes=5)

    @classmethod
    def _from_different_scrapes(cls, older, newer):
        return abs(newer.created_at - older.created_at) > cls.SAME_SCRAPE_WINDOW

    @classmethod
    def _is_respelled_pair(cls, older, newer):
        return (
            cls._from_different_scrapes(older, newer)
            and older.status == newer.status
            and older.finish_time == newer.finish_time
            and ScrapingService._is_respelling(
                older.runner.name, older.runner.birth_year, newer.runner.name, newer.runner.birth_year
            )
        )

    @classmethod
    def _is_changed_bib_pair(cls, older, newer):
        return (
            cls._from_different_scrapes(older, newer)
            and older.bib_number != newer.bib_number
            and older.status == newer.status
            and older.finish_time == newer.finish_time
            and bool(older.finish_time)
            and older.finish_time > timedelta(0)
        )

    def _drop_older_matches(self, rows, is_same_participant, reason):
        """Within rows (oldest first), drop each row that a newer row supersedes."""
        for index, older in enumerate(rows):
            for newer in reversed(rows[index + 1:]):
                if newer.row_id in self._dropped:
                    continue
                if is_same_participant(older, newer):
                    self._drop(older, newer, reason)
                    break

    def _drop(self, dupe, keep, reason):
        """Delete a duplicate result, and its runner profile if nothing else uses it."""
        if self.verbosity >= 2:
            self.stdout.write(
                f"  race {self._race.id} {reason}: dropping result {dupe.row_id} "
                f"(bib {dupe.bib_number}, runner {dupe.runner_id} '{dupe.runner.name}'), "
                f"keeping result {keep.id} (bib {keep.bib_number}, runner {keep.runner_id} '{keep.runner.name}')"
            )
        dupe_runner = dupe.runner
        self._dropped.add(dupe.row_id)
        if not self._dry_run:
            if not Split.objects.filter(result=keep).exists():
                Split.objects.filter(result=dupe).update(result=keep)
            dupe.delete()

        if dupe_runner.id == keep.runner_id:
            return
        has_other_results = Result.objects.filter(runner=dupe_runner).exclude(id__in=self._dropped).exists()
        has_aliases = RunnerAlias.objects.filter(
            Q(source_runner=dupe_runner) | Q(canonical_runner=dupe_runner)
        ).exists()
        if not has_other_results and not has_aliases:
            if self.verbosity >= 2:
                self.stdout.write(f"    deleting orphaned runner {dupe_runner.id} '{dupe_runner.name}'")
            if not self._dry_run:
                dupe_runner.delete()
            self._deleted_runners += 1
