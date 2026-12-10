#!/usr/bin/env python3
"""
Django management command to process Race records and extract Results from their result pages.

This command fetches race result pages and extracts individual runner results,
storing them as Result records with runner information, times, and splits.
"""

import logging
from datetime import date, timedelta

import requests
from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone
from races.models import Race, Result
from races.services import ScrapingService
from races.throttle import throttled_get

logger = logging.getLogger(__name__)

# Date given to events and races whose real date could not be parsed.
UNKNOWN_DATE_PLACEHOLDER = date(2099, 12, 31)

# corsa.is result pages carry no dates, so corsa race dates are estimates and
# a "future" date does not mean the race has not been run yet.
SOURCES_WITH_ESTIMATED_DATES = ("corsa.is",)


class Command(BaseCommand):
    help = 'Process Race records and extract Results from their result pages. HTML content is cached by default for each race results page.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--race-ids',
            nargs='+',
            type=int,
            help='Specific race IDs to process (space-separated)'
        )
        parser.add_argument(
            '--limit',
            type=int,
            help='Maximum number of races to process in this run'
        )
        parser.add_argument(
            '--overwrite',
            action='store_true',
            help='Overwrite existing results for races'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be processed without actually processing'
        )
        parser.add_argument(
            '--force-refresh',
            action='store_true',
            help='Force refresh of cached HTML from web'
        )
        parser.add_argument(
            '--no-cache-html',
            action='store_true',
            help='Skip caching HTML content for race results pages (caching is enabled by default)'
        )
        parser.add_argument(
            '--include-server-errors',
            action='store_true',
            help='Include races that previously had server errors (500, 404, etc.)'
        )
        parser.add_argument(
            '--refresh-recent-days',
            type=int,
            default=1,
            help=(
                'Also revisit races on or after today minus N days even when they '
                'already have results. Default: 1'
            ),
        )

    def handle(self, *args, **options):
        self.verbosity = options.get('verbosity', 1)
        self.dry_run = options.get('dry_run', False)
        self.overwrite = options.get('overwrite', False)
        self.force_refresh = options.get('force_refresh', False)
        self.cache_html = not options.get('no_cache_html', False)  # Cache by default
        self.include_server_errors = options.get('include_server_errors', False)
        self.refresh_recent_days = max(options.get('refresh_recent_days', 1), 0)
        self.service = ScrapingService()
        
        if self.verbosity >= 1:
            self.stdout.write("Starting race results processing...")
        
        try:
            # Determine which races to process
            races_to_process = self._get_races_to_process(options)

            if self.dry_run:
                self._show_dry_run_info(races_to_process)
                return

            # Process races
            self._process_races(races_to_process)

            if self.verbosity >= 1:
                self._show_final_statistics()
        finally:
            # Stop the headless browser; a lingering playwright event loop breaks
            # Django's connection cleanup with SynchronousOnlyOperation.
            self.service.corsa_scraper.close()

    def _get_races_to_process(self, options):
        """Get the list of races to process based on command options"""
        if options.get('race_ids'):
            if self.verbosity >= 2:
                self.stdout.write(f"Processing specific races: {options['race_ids']}")
            races = Race.objects.filter(id__in=options['race_ids'])
        else:
            if self.verbosity >= 2:
                self.stdout.write("Processing all races without results")
            # Get races that don't have results yet (or all if overwrite is True)
            if self.overwrite:
                races = Race.objects.all()
            else:
                recent_cutoff = self._recent_refresh_cutoff()
                races = Race.objects.filter(
                    Q(results__isnull=True)
                    | (Q(date__gte=recent_cutoff) & ~Q(date=UNKNOWN_DATE_PLACEHOLDER))
                ).distinct()

            # A race with a known date in the future cannot have results yet.
            # Fetching those pages on every run crowded real work out of the
            # --limit window.
            races = races.exclude(
                Q(date__gt=timezone.localdate())
                & ~Q(date=UNKNOWN_DATE_PLACEHOLDER)
                & ~Q(source__in=SOURCES_WITH_ESTIMATED_DATES)
            )
        
        # Filter out races with server errors unless explicitly included
        if not self.include_server_errors and not options.get('race_ids'):
            initial_count = races.count()
            races = races.filter(has_server_error=False)
            filtered_count = races.count()
            error_races_count = initial_count - filtered_count
            
            if error_races_count > 0 and self.verbosity >= 1:
                self.stdout.write(
                    self.style.WARNING(
                        f"Skipping {error_races_count} races with known server errors. "
                        f"Use --include-server-errors to process them anyway."
                    )
                )

        if not options.get('race_ids'):
            # Favor recent races so the recurring job does not get stuck on a
            # large historical backlog of older failures.
            # Races with an unknown date sort last instead of first: the
            # placeholder is far in the future but says nothing about recency.
            races = races.annotate(
                unknown_date_last=Case(
                    When(date=UNKNOWN_DATE_PLACEHOLDER, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ).order_by('unknown_date_last', '-date', '-id')
        
        # Apply limit if specified
        if options.get('limit'):
            if self.verbosity >= 2:
                self.stdout.write(f"Limited to {options['limit']} races")
            races = races[:options['limit']]
        
        return races

    def _recent_refresh_cutoff(self):
        return timezone.localdate() - timedelta(days=self.refresh_recent_days)

    def _show_dry_run_info(self, races):
        """Show what would be processed in a dry run"""
        self.stdout.write(f"\n=== DRY RUN ===")
        self.stdout.write(f"Would process {races.count()} races:")
        
        for race in races[:10]:  # Show first 10
            result_count = Result.objects.filter(race=race).count()
            results_url = self._build_results_url(race)
            
            self.stdout.write(
                f"  {race.id}: {race.name} "
                f"({result_count} existing results) "
                f"-> {results_url}"
            )
        
        if races.count() > 10:
            self.stdout.write(f"  ... and {races.count() - 10} more races")

    def _normalize_results_url(self, url):
        if not url:
            return url

        if getattr(self, 'service', None):
            return self.service.timataka_scraper.normalize_results_page_url(url, ensure_overall=True)

        return url.replace('/raslisti/', '/urslit/')

    def _process_races(self, races):
        """Process each race to extract results"""
        total_races = races.count()
        processed_count = 0
        success_count = 0
        error_count = 0
        total_results_saved = 0
        total_results_pruned = 0
        
        for race in races:
            processed_count += 1
            
            if self.verbosity >= 2:
                self.stdout.write(
                    f"Processing race {processed_count}/{total_races}: {race.name}"
                )
            
            try:
                # Build the results URL for this race
                results_url = self._build_results_url(race)
                
                if not results_url:
                    if self.verbosity >= 2:
                        self.stdout.write(
                            self.style.WARNING(f"  Skipping: No results URL could be built")
                        )
                    continue
                
                race_total_saved = 0
                race_total_scraped = 0
                race_total_errors = 0
                
                # Clear existing results once if overwriting
                if self.overwrite:
                    existing_count = Result.objects.filter(race=race).count()
                    if existing_count > 0:
                        Result.objects.filter(race=race).delete()
                        if self.verbosity >= 2:
                            self.stdout.write(f"    Deleted {existing_count} existing results")
                
                if race.source == 'corsa.is':
                    # Corsa results come from a single page with explicit per-participant
                    # gender — no per-gender URLs, and forcing a gender would corrupt data.
                    result_stats = self._process_corsa_race(race, results_url)
                    race_total_saved += result_stats['saved']
                    race_total_scraped += result_stats['scraped']
                    race_total_errors += result_stats['errors']

                    success_count += 1
                    total_results_saved += race_total_saved

                    if self.verbosity >= 2:
                        self.stdout.write(
                            self.style.SUCCESS(
                                f"  ✓ Saved {race_total_saved} results total "
                                f"(scraped: {race_total_scraped}, errors: {race_total_errors})"
                            )
                        )

                    if race.results_url != results_url:
                        race.results_url = results_url
                        race.save()
                    continue

                # Process both male and female results by modifying the URL parameter
                gender_categories = [
                    ('male', 'cat=m'),
                    ('female', 'cat=f')
                ]
                seen_result_ids = set()
                pages_complete = True

                for gender_name, cat_param in gender_categories:
                    # Create gender-specific URL by replacing cat=overall with the gender category
                    if 'cat=overall' in results_url:
                        gender_url = results_url.replace('cat=overall', cat_param)
                    elif 'cat=' not in results_url:
                        # Add gender category if no category exists
                        separator = '&' if '?' in results_url else '?'
                        gender_url = f"{results_url}{separator}{cat_param}"
                    else:
                        # Skip if URL has different category format
                        pages_complete = False
                        continue
                    
                    if self.verbosity >= 2:
                        self.stdout.write(f"    Processing {gender_name} results: {gender_url}")
                    
                    # Fetch the results page for this gender (with caching)
                    html_content = self._fetch_results_page(gender_url, race=race)
                    
                    if not html_content:
                        if self.verbosity >= 2:
                            self.stdout.write(
                                self.style.WARNING(f"    Skipping {gender_name}: Could not fetch results page")
                            )
                        pages_complete = False
                        continue
                    
                    # Process results for this gender (skip existing check since we already cleared above)
                    result_stats = self.service.scrape_and_save_race_results(
                        html_content, 
                        race.id, 
                        overwrite=False,  # Never overwrite within the gender loop
                        gender=gender_name,
                        skip_existing_check=True  # Skip check since we already handled it above
                    )
                    
                    race_total_saved += result_stats['saved']
                    race_total_scraped += result_stats['scraped'] 
                    race_total_errors += result_stats['errors']
                    seen_result_ids.update(result_stats.get('result_ids', []))

                if pages_complete and race_total_errors == 0:
                    total_results_pruned += self._prune_stale_results(race, results_url, seen_result_ids)
                
                success_count += 1
                total_results_saved += race_total_saved
                
                if self.verbosity >= 2:
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  ✓ Saved {race_total_saved} results total "
                            f"(scraped: {race_total_scraped}, errors: {race_total_errors})"
                        )
                    )
                
                # Update race with results URL if not set (keep the original overall URL)
                if not race.results_url:
                    race.results_url = results_url
                    race.save()
                
            except Exception as e:
                error_count += 1
                logger.error(f"Error processing race {race.id} '{race.name}': {str(e)}")
                if self.verbosity >= 1:
                    self.stdout.write(
                        self.style.ERROR(f"  ✗ Error processing race '{race.name}': {str(e)}")
                    )
        
        # Show summary
        if self.verbosity >= 1:
            self.stdout.write("\nRace results processing completed!")
            self.stdout.write(f"  Races processed: {success_count}")
            self.stdout.write(f"  Total results saved: {total_results_saved}")
            self.stdout.write(f"  Stale results removed: {total_results_pruned}")
            self.stdout.write(f"  Errors: {error_count}")
            
            if error_count > 0:
                self.stdout.write(
                    self.style.WARNING(f"⚠️  {error_count} errors occurred during processing. Check logs for details.")
                )

    def _prune_stale_results(self, race, results_url, seen_result_ids):
        """
        Remove stored results the source no longer lists, after a complete re-scrape.

        The gender pages may not cover everyone, so the overall page is fetched
        (only when there is something to remove) and any row it still lists is
        kept. Returns the number of rows removed.
        """
        if not seen_result_ids:
            return 0
        if not Result.objects.filter(race=race).exclude(id__in=seen_result_ids).exists():
            return 0

        overall_html = self._fetch_results_page(results_url, race=race, force_refresh=True)
        if not overall_html:
            return 0
        try:
            overall = self.service.timataka_scraper.scrape_race_results(
                overall_html, race.id, race_date=race.date
            )
        except Exception as e:
            logger.warning(f"Not pruning race {race.id}: could not parse overall page: {str(e)}")
            return 0
        if not overall.get('results'):
            return 0

        outcome = self.service.prune_results_missing_from_source(
            race, seen_result_ids, source_rows=overall['results']
        )
        if self.verbosity >= 2 and (outcome['pruned'] or outcome['refused']):
            if outcome['refused']:
                self.stdout.write(
                    self.style.WARNING(
                        f"    Not removing {outcome['refused']} results missing from the source: too many"
                    )
                )
            else:
                self.stdout.write(f"    Removed {outcome['pruned']} results no longer listed by the source")
        return outcome['pruned']

    def _build_results_url(self, race):
        # Corsa races have their own URL scheme (results.corsa.is/<slug>/<id>/overall)
        if race.source == 'corsa.is':
            corsa_url = race.results_url or race.source_url or race.event.url
            return self.service.corsa_scraper.normalize_race_results_url(corsa_url)

        """Build the results URL for a race"""
        # Check if race already has a results_url
        if race.results_url:
            normalized_results_url = self._normalize_results_url(race.results_url)
            # If the results_url ends with /urslit/ but doesn't have race parameters,
            # it might be pointing to a directory rather than actual results
            if (normalized_results_url.endswith('/urslit/') and 
                'race=' not in normalized_results_url and 
                'cat=' not in normalized_results_url):
                # Try to build a proper results URL using the event page
                return self._build_results_url_from_event_page(race)
            return normalized_results_url
        
        # Try to build URL from event URL
        return self._build_results_url_from_event_page(race)
    
    def _build_results_url_from_event_page(self, race):
        """Build the results URL by analyzing the event page"""
        event_url = race.event.url
        
        if not event_url:
            return None
        
        # Case 1: Event URL already points to results with parameters
        normalized_event_url = self._normalize_results_url(event_url)
        if '/urslit/' in normalized_event_url and ('race=' in normalized_event_url or 'cat=' in normalized_event_url):
            return normalized_event_url
        
        # Case 2: Event URL is an event page - we need to scrape it to find race links
        try:
            # Remove /urslit/ from event URL if it's there (might be incorrectly normalized)
            clean_event_url = event_url.replace('/urslit/', '/').replace('/raslisti/', '/').rstrip('/')
            if not clean_event_url.endswith('/'):
                clean_event_url += '/'
            
            # Skip if this would create an invalid URL
            if clean_event_url.count('/urslit/') > 0:
                logger.warning(f"Skipping URL building for {event_url} - would create invalid URL")
                return event_url
            
            # Fetch the event page to look for race links
            response = throttled_get(clean_event_url, timeout=10)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'lxml')
            
            # Look for race links with parameters
            links = soup.find_all('a', href=True)
            race_links = []
            
            for link in links:
                href = link.get('href', '')
                if 'race=' in href and 'cat=overall' in href:
                    # Found a race link with overall category
                    if href.startswith('/'):
                        # Relative URL - make it absolute
                        full_url = 'https://timataka.net' + href
                    elif href.startswith('?'):
                        # Query parameters only - add to base URL
                        base_url = clean_event_url.rstrip('/')
                        full_url = base_url + '/urslit/' + href
                    elif href.startswith('urslit/'):
                        # Relative path starting with urslit/
                        base_url = clean_event_url.rstrip('/')
                        full_url = base_url + '/' + href
                    elif href.startswith('http'):
                        # Already absolute URL
                        full_url = href
                    else:
                        # Other relative URL - add to base
                        base_url = clean_event_url.rstrip('/')
                        full_url = base_url + '/' + href
                    
                    race_links.append(self._normalize_results_url(full_url))
            
            # If we found race links, return the first overall results link
            if race_links:
                return race_links[0]
            
            # No race links found - this might be a simple event page
            # Return the original event URL (which should point to results)
            return normalized_event_url
                
        except Exception as e:
            logger.error(f"Error building results URL from event page {event_url}: {str(e)}")
            # Fallback to original URL
            return event_url

    def _process_corsa_race(self, race, results_url):
        """Process a corsa race: one fetch, one pass, participant genders from the data."""
        empty = {'saved': 0, 'scraped': 0, 'errors': 0}

        html_content = self._fetch_results_page(results_url, race=race)
        if not html_content:
            if self.verbosity >= 2:
                self.stdout.write(
                    self.style.WARNING("    Skipping: Could not fetch results page")
                )
            return empty

        result_stats = self.service.scrape_and_save_race_results(
            html_content,
            race.id,
            overwrite=False,
            gender=None,
            skip_existing_check=True,
        )

        # Races cached before the results.corsa.is redesign hold a useless app
        # shell; if nothing was scraped from cache, retry once with a fresh fetch.
        if result_stats['scraped'] == 0 and not self.force_refresh:
            html_content = self._fetch_results_page(results_url, race=race, force_refresh=True)
            if html_content:
                result_stats = self.service.scrape_and_save_race_results(
                    html_content,
                    race.id,
                    overwrite=False,
                    gender=None,
                    skip_existing_check=True,
                )

        return result_stats

    def _fetch_results_page(self, url, race=None, force_refresh=None):
        """Fetch the HTML content of a results page with caching support"""
        try:
            if force_refresh is None:
                force_refresh = self.force_refresh

            # Recent races are revisited to pick up late results, but reusing
            # cached_html would just re-parse the same snapshot forever (e.g. a
            # mid-race scrape from earlier in the day). Always refetch them.
            if not force_refresh and race and race.date and race.date >= self._recent_refresh_cutoff():
                force_refresh = True

            # Use the appropriate scraper based on race source (shared service so
            # the corsa scraper reuses one headless browser across fetches)
            service = self.service
            scraper = service.get_scraper(race.source if race else 'timataka.net')

            # A single Race.cached_html cannot safely cache multiple category pages
            # (e.g. cat=m and cat=f). Only use race-level cache for overall/no-category pages.
            use_race_cache = (
                self.cache_html
                and race
                and ('cat=' not in url or 'cat=overall' in url)
            )

            if use_race_cache:
                html_content = scraper._fetch_html_with_cache(
                    url,
                    cache_obj=race,
                    force_refresh=force_refresh
                )
            elif race and race.source == 'corsa.is':
                # corsa.is blocks plain HTTP clients (Vercel bot protection);
                # the corsa scraper falls back to a headless browser as needed.
                html_content = scraper._fetch_html_with_cache(url, cache_obj=None)
            else:
                # Fetch without caching - need to make the request manually
                import requests
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
                }
                response = throttled_get(url, timeout=30, headers=headers)
                response.raise_for_status()
                html_content = response.text
            return html_content
        except Exception as e:
            logger.error(f"Error fetching results page {url}: {str(e)}")
            return None

    def _show_final_statistics(self):
        """Show final statistics about the processing"""
        total_races = Race.objects.count()
        # Count distinct race ids on the results table. DISTINCT over whole race
        # rows compares every column, including the cached page HTML, and ran
        # for minutes on the production database.
        races_with_results = Result.objects.values('race_id').distinct().count()
        total_results = Result.objects.count()
        
        self.stdout.write(f"\nFinal race results statistics:")
        self.stdout.write(f"  Total races: {total_races}")
        self.stdout.write(f"  Races with results: {races_with_results}")
        self.stdout.write(f"  Races without results: {total_races - races_with_results}")
        self.stdout.write(f"  Total results: {total_results}")
        if races_with_results > 0:
            self.stdout.write(f"  Average results per race: {total_results / races_with_results:.1f}")
