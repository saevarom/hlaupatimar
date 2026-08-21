from collections import defaultdict

from django.core.management.base import BaseCommand

from races.models import Race, RaceSeries


class Command(BaseCommand):
    help = (
        "Group recurring races into series by normalized name (year stripped). "
        "Only groups names that recur across at least --min-editions distinct years. "
        "Races already assigned to a series are left untouched unless --overwrite is set."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be grouped without saving anything.',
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
            help='Also reassign races that already belong to a series.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        min_editions = max(2, options['min_editions'])
        overwrite = options['overwrite']

        races = list(
            Race.objects.filter(discipline='running')
            .values('id', 'name', 'date', 'series_id')
            .order_by('date')
        )

        groups = defaultdict(list)
        for race in races:
            key = RaceSeries.build_key(race['name'])
            if key:
                groups[key].append(race)

        series_created = 0
        races_assigned = 0
        groups_matched = 0

        for key, group in sorted(groups.items()):
            years = {race['date'].year for race in group if race['date']}
            if len(years) < min_editions:
                continue
            groups_matched += 1

            pending = [
                race for race in group
                if overwrite or race['series_id'] is None
            ]

            newest = max(group, key=lambda race: race['date'])
            display_name = RaceSeries.strip_year(newest['name']) or newest['name']

            if dry_run:
                self.stdout.write(
                    f"[dry-run] {display_name!r} (key={key!r}): "
                    f"{len(group)} race(s) across {len(years)} year(s), "
                    f"{len(pending)} to assign"
                )
                continue

            if not pending:
                continue

            series, created = RaceSeries.objects.get_or_create(
                key=key,
                defaults={'name': display_name},
            )
            if created:
                series_created += 1

            # update() bypasses Race.save() so grouping does not re-trigger inference
            races_assigned += Race.objects.filter(
                id__in=[race['id'] for race in pending]
            ).update(series=series)

        if dry_run:
            self.stdout.write(self.style.SUCCESS(
                f"Dry run: {groups_matched} series group(s) found among {len(races)} races."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"Done: {groups_matched} group(s) matched, "
                f"{series_created} series created, {races_assigned} race(s) assigned."
            ))
