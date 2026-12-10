from collections import Counter, defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction

from races.models import Race, RaceSeries
from races.series_matching import cluster_races, describe_race


class Command(BaseCommand):
    help = (
        "Group recurring races into series (same race, different years). Races are "
        "matched by event name, distance and wording, tolerating sponsor changes, "
        "typos and small distance changes (see races/series_matching.py). Only groups "
        "that recur across at least --min-editions distinct years become a series. "
        "Automatically built series that turn out to be the same race are merged. "
        "Manually curated series (empty key) and their races are left untouched "
        "unless --overwrite is set."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would change without saving anything.',
        )
        parser.add_argument(
            '--min-editions',
            type=int,
            default=2,
            help='Minimum number of distinct years required to form a series (default: 2).',
        )
        parser.add_argument(
            '--overwrite',
            action='store_true',
            help='Also reassign races that belong to manually curated series.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        min_editions = max(2, options['min_editions'])
        overwrite = options['overwrite']
        verbose = options['verbosity'] >= 2

        rows = list(
            Race.objects.filter(discipline='running')
            .values('id', 'name', 'date', 'distance_km', 'series_id')
            .order_by('date', 'id')
        )
        clusters = cluster_races(
            describe_race(row, row['name'], row['date'], row['distance_km'])
            for row in rows
        )
        manual_series_ids = set(
            RaceSeries.objects.filter(key__isnull=True).values_list('id', flat=True)
        )
        series_names = dict(RaceSeries.objects.values_list('id', 'name'))

        stats = Counter()
        with transaction.atomic():
            for cluster in sorted(clusters, key=lambda cluster: cluster[0].name):
                group = [race.ref for race in cluster]
                years = {row['date'].year for row in group}
                if len(years) < min_editions:
                    continue
                stats['groups'] += 1
                self._apply_group(
                    group, years, manual_series_ids, series_names,
                    overwrite=overwrite, dry_run=dry_run, verbose=verbose, stats=stats,
                )
            if dry_run:
                transaction.set_rollback(True)

        summary = (
            f"{stats['groups']} group(s) matched among {len(rows)} races: "
            f"{stats['created']} series created, {stats['merged']} merged away, "
            f"{stats['assigned']} race(s) assigned, {stats['moved']} moved."
        )
        if stats['manual_conflicts']:
            summary += (
                f" {stats['manual_conflicts']} group(s) overlap a manually curated "
                f"series and were not merged into it."
            )
        if stats['same_year']:
            summary += (
                f" {stats['same_year']} group(s) hold several races from the same year "
                f"(run with -v 2 to list them)."
            )
        self.stdout.write(self.style.SUCCESS(("Dry run: " if dry_run else "Done: ") + summary))

    def _apply_group(self, group, years, manual_series_ids, series_names, *,
                     overwrite, dry_run, verbose, stats):
        newest = max(group, key=lambda row: (row['date'], row['id']))
        display_name = RaceSeries.strip_year(newest['name']) or newest['name']
        prefix = "[dry-run] " if dry_run else ""

        per_year = Counter(row['date'].year for row in group)
        crowded = sorted(year for year, count in per_year.items() if count > 1)
        if crowded:
            stats['same_year'] += 1
            if verbose:
                self.stdout.write(
                    f"{prefix}{display_name!r}: several races in "
                    f"{', '.join(str(year) for year in crowded)}"
                )

        series_counts = Counter(row['series_id'] for row in group if row['series_id'])
        auto_counts = {
            series_id: count for series_id, count in series_counts.items()
            if overwrite or series_id not in manual_series_ids
        }
        has_manual = any(series_id in manual_series_ids for series_id in series_counts)
        if has_manual and not overwrite and auto_counts:
            stats['manual_conflicts'] += 1

        # Races without a series follow the races they share a name with, so that
        # a manual split or merge keeps applying to future editions.
        series_by_key = defaultdict(Counter)
        for row in group:
            if row['series_id']:
                series_by_key[RaceSeries.build_key(row['name'])][row['series_id']] += 1

        def most_common(counts):
            return min(counts, key=lambda series_id: (-counts[series_id], series_id))

        target_id = most_common(auto_counts) if auto_counts else None
        fallback_id = target_id or (most_common(series_counts) if series_counts else None)

        assignments = defaultdict(list)  # series id (None = new series) -> race ids
        moved = 0
        for row in group:
            current = row['series_id']
            if current is None:
                named = series_by_key.get(RaceSeries.build_key(row['name']))
                destination = most_common(named) if named else fallback_id
                if destination in auto_counts:
                    destination = target_id
                assignments[destination].append(row['id'])
            elif current in auto_counts and current != target_id:
                assignments[target_id].append(row['id'])
                moved += 1

        if not assignments:
            return

        new_race_ids = assignments.pop(None, [])
        emptied = [series_id for series_id in auto_counts if series_id != target_id]

        if verbose or dry_run:
            assigned_count = sum(len(ids) for ids in assignments.values()) + len(new_race_ids) - moved
            target_label = series_names.get(target_id or fallback_id, display_name)
            self.stdout.write(
                f"{prefix}{target_label!r}: {len(group)} race(s) across {len(years)} year(s), "
                f"{assigned_count} to assign"
                + (f", merging {len(emptied)} other series ({moved} race(s))" if emptied else "")
                + ("" if (target_id or fallback_id) else " [new series]")
            )

        if new_race_ids:
            series = self._create_series(newest['name'], display_name)
            series_names[series.id] = series.name
            assignments[series.id].extend(new_race_ids)
            stats['created'] += 1

        # update() bypasses Race.save() so grouping does not re-trigger inference
        for series_id, race_ids in assignments.items():
            Race.objects.filter(id__in=race_ids).update(series_id=series_id)
        stats['assigned'] += sum(len(ids) for ids in assignments.values()) - moved
        stats['moved'] += moved

        for series_id in emptied:
            if not Race.objects.filter(series_id=series_id).exists():
                RaceSeries.objects.filter(id=series_id).delete()
                stats['merged'] += 1

    @staticmethod
    def _create_series(race_name, display_name):
        """Create an automatically built series with a unique, non-empty key."""
        base_key = RaceSeries.build_key(race_name) or RaceSeries.build_key(display_name) or 'series'
        key, suffix = base_key[:240], 2
        while RaceSeries.objects.filter(key=key).exists():
            key = f"{base_key[:240]} #{suffix}"
            suffix += 1
        return RaceSeries.objects.create(name=display_name[:200], key=key)
