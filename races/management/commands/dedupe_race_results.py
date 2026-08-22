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
"""

import re

from django.core.management.base import BaseCommand
from django.db.models import Q

from races.models import Race, Result, RunnerAlias


def _norm_name(name):
    return re.sub(r'\s+', ' ', (name or '')).strip().casefold()


class Command(BaseCommand):
    help = 'Remove duplicate results (same race, bib and runner name) keeping the oldest row.'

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
            groups = {}
            for result in results:
                if not result.runner:
                    continue
                key = (result.bib_number, _norm_name(result.runner.name))
                groups.setdefault(key, []).append(result)

            race_deleted = 0
            for (bib, _name), rows in groups.items():
                if len(rows) < 2:
                    continue
                keep, dupes = rows[0], rows[1:]
                for dupe in dupes:
                    if self.verbosity >= 2:
                        self.stdout.write(
                            f"  race {race.id} bib {bib}: dropping result {dupe.id} "
                            f"(runner {dupe.runner_id} '{dupe.runner.name}'), "
                            f"keeping result {keep.id} (runner {keep.runner_id})"
                        )
                    dupe_runner = dupe.runner
                    if not dry_run:
                        dupe.delete()
                    race_deleted += 1

                    if dupe_runner.id == keep.runner_id:
                        continue
                    has_other_results = (
                        Result.objects.filter(runner=dupe_runner).exclude(id=dupe.id).exists()
                    )
                    has_aliases = RunnerAlias.objects.filter(
                        Q(source_runner=dupe_runner) | Q(canonical_runner=dupe_runner)
                    ).exists()
                    if not has_other_results and not has_aliases:
                        if self.verbosity >= 2:
                            self.stdout.write(
                                f"    deleting orphaned runner {dupe_runner.id} '{dupe_runner.name}'"
                            )
                        if not dry_run:
                            dupe_runner.delete()
                        total_deleted_runners += 1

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
