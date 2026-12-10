from typing import List, Dict, Optional
import logging
import math
from datetime import datetime, timedelta
import re
import unicodedata
import requests
from bs4 import BeautifulSoup
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_duration
from .scraper import TimatakaScraper, TimatakaScrapingError
from .corsa_scraper import CorsaScraper, CorsaScrapingError
from .throttle import throttled_get
from .models import (
    BACKYARD_LAP_KM, BACKYARD_RACE_TYPE, Race, Runner, RunnerAlias, Result, Split, Event
)

logger = logging.getLogger(__name__)


class ScrapingService:
    """
    Service class for handling race data scraping operations.
    
    This service provides high-level methods for scraping race data
    and integrating it with the database from multiple sources.
    """
    
    def __init__(self):
        self.timataka_scraper = TimatakaScraper()
        self.corsa_scraper = CorsaScraper()
    
    def get_scraper(self, source: str):
        """Get the appropriate scraper for the source"""
        if source == 'corsa.is':
            return self.corsa_scraper
        else:
            return self.timataka_scraper
    
    def scrape_and_save_race_results(self, html_content: str, race_id: int, 
                                   overwrite: bool = False, gender: str = None, 
                                   skip_existing_check: bool = False) -> Dict[str, int]:
        """
        Scrape race results from HTML content and save to database.
        
        Args:
            html_content: Raw HTML content from race results page
            race_id: ID of the race in database
            overwrite: Whether to overwrite existing results
            gender: Gender category for these results ('male', 'female', or None for mixed)
            skip_existing_check: Skip the check for existing results (used for gender-specific processing)
            
        Returns:
            Dict with counts: {'scraped': X, 'saved': Y, 'skipped': Z, 'errors': W}
        """
        result = {
            'scraped': 0,
            'saved': 0,
            'skipped': 0,
            'updated': 0,
            'errors': 0,
            # Rows this page accounted for, so a caller can tell which stored
            # rows the source no longer lists.
            'result_ids': [],
        }
        
        try:
            # Get the race
            race = Race.objects.get(id=race_id)
            
            # Get the appropriate scraper based on the race source
            scraper = self.get_scraper(race.source)
            
            # Scrape results data using the appropriate scraper
            if race.source == 'corsa.is':
                # For Corsa, extract results from HTML
                results_list = scraper._extract_results_from_html(html_content, race.results_url or race.source_url)
                self.update_corsa_race_date_from_html(race, html_content)
                results_data = {
                    'results_count': len(results_list),
                    'results': results_list
                }
            else:
                # For Timataka, use the existing method
                results_data = scraper.scrape_race_results(html_content, race_id, race_date=race.date)
            
            result['scraped'] = results_data['results_count']

            # The results table decides the format; a name is only a guess.
            # "Bakgarður ... - Einn hringur" is an ordinary one-lap race.
            results_format = results_data.get('format')
            if results_format == 'backyard' and not race.is_backyard:
                logger.info(f"Race '{race.name}' has a laps column, marking it as a backyard ultra")
                race.race_type = BACKYARD_RACE_TYPE
                # Race.save() sets the lap distance and the running discipline.
                race.save()
                if race.event_id:
                    self._update_event_discipline_from_races(race.event)
            elif results_format == 'standard' and race.is_backyard and results_data['results_count'] > 0:
                logger.info(f"Race '{race.name}' has no laps column, so it is not a backyard ultra")
                race.race_type = 'other'
                race.save()
            
            # Check if results already exist (unless skipping this check)
            if not skip_existing_check:
                existing_results = Result.objects.filter(race=race).count()
                if existing_results > 0 and not overwrite:
                    logger.info(f"Results for race '{race.name}' already exist, skipping")
                    result['skipped'] = result['scraped']
                    return result
            
            # Save results with transaction
            with transaction.atomic():
                if not skip_existing_check and overwrite:
                    # Delete existing results
                    existing_results = Result.objects.filter(race=race).count()
                    if existing_results > 0:
                        Result.objects.filter(race=race).delete()
                        logger.info(f"Deleted {existing_results} existing results for race '{race.name}'")
                
                # Save each result in its own savepoint. Without one, a
                # database error on a single row poisons the outer
                # transaction: every later save fails and the whole race
                # rolls back, while earlier rows were still counted as saved.
                for result_data in results_data['results']:
                    try:
                        with transaction.atomic():
                            saved_result = self._save_result_to_db(result_data, race, gender)
                        result['saved'] += 1
                        result['result_ids'].append(saved_result.id)
                    except Exception as e:
                        logger.error(f"Error saving result for '{result_data.get('name', 'Unknown')}' (gender={gender}): {str(e)}")
                        result['errors'] += 1
            
            return result
            
        except Race.DoesNotExist:
            raise TimatakaScrapingError(f"Race with ID {race_id} not found")
        except TimatakaScrapingError as e:
            logger.error(f"Scraping failed: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error in results scraping: {str(e)}")
            raise TimatakaScrapingError(f"Service error: {str(e)}")
    
    # A re-scrape may remove at most this share of a race's rows (and always
    # up to PRUNE_MIN_ALLOWED). More than that looks like a broken or partial
    # page, not like corrections, and nothing is removed.
    PRUNE_MAX_SHARE = 0.2
    PRUNE_MIN_ALLOWED = 5

    def prune_results_missing_from_source(
        self, race: Race, seen_result_ids, source_rows: Optional[List[Dict]] = None, dry_run: bool = False
    ) -> Dict[str, int]:
        """
        Remove a race's stored results that a complete re-scrape did not see.

        Sources edit results after a race: a participant is removed, given
        another bib or renamed. The importer follows such an edit on the row
        it can match, but a row the source dropped stays behind forever.
        After a re-scrape, rows that no scraped row accounted for are stale.

        Args:
            race: The race that was just re-scraped in full.
            seen_result_ids: Ids of the rows the scraped pages accounted for.
            source_rows: Scraped rows of the source's complete listing, when
                the pages behind seen_result_ids may not cover everyone (the
                Timataka gender pages). A stale row is kept if this listing
                has a row for it that no seen row accounts for.
            dry_run: Count without deleting.

        Returns:
            Dict with 'stale', 'pruned', 'kept' and 'refused' counts.
        """
        outcome = {'stale': 0, 'pruned': 0, 'kept': 0, 'refused': 0}
        seen_ids = set(seen_result_ids or [])
        if not seen_ids:
            return outcome

        rows = list(Result.objects.filter(race=race).select_related('runner').order_by('id'))
        stale = [row for row in rows if row.id not in seen_ids]
        outcome['stale'] = len(stale)
        if not stale:
            return outcome

        if source_rows is not None:
            def row_key(bib, name):
                return (str(bib or '').strip(), tuple(self._folded_name_tokens(name)))

            seen_keys = {
                row_key(row.bib_number, row.runner.name if row.runner else '')
                for row in rows if row.id in seen_ids
            }
            unaccounted = {
                row_key(source_row.get('bib') or source_row.get('bib_number'), source_row.get('name'))
                for source_row in source_rows
            } - seen_keys
            still_listed = [
                row for row in stale
                if row_key(row.bib_number, row.runner.name if row.runner else '') in unaccounted
            ]
            outcome['kept'] = len(still_listed)
            kept_ids = {row.id for row in still_listed}
            stale = [row for row in stale if row.id not in kept_ids]
            if not stale:
                return outcome

        allowed = max(self.PRUNE_MIN_ALLOWED, int(len(rows) * self.PRUNE_MAX_SHARE))
        if len(stale) > allowed:
            outcome['refused'] = len(stale)
            logger.warning(
                "Not pruning race_id=%s: %s of %s stored results are missing from the source (limit %s)",
                race.id, len(stale), len(rows), allowed,
            )
            return outcome

        for row in stale:
            logger.info(
                "Pruning result %s (race_id=%s bib=%s runner=%s): no longer listed by the source",
                row.id, race.id, row.bib_number, row.runner.name if row.runner else None,
            )
            if not dry_run:
                runner = row.runner
                row.delete()
                self._delete_runner_if_orphaned(runner)
            outcome['pruned'] += 1
        return outcome

    @staticmethod
    def _delete_runner_if_orphaned(runner: Optional[Runner]) -> bool:
        """Delete a runner profile that has no results and no alias references left."""
        if runner is None or runner.id is None:
            return False
        if Result.objects.filter(runner=runner).exists():
            return False
        if RunnerAlias.objects.filter(Q(source_runner=runner) | Q(canonical_runner=runner)).exists():
            return False
        runner.delete()
        return True

    def update_corsa_race_date_from_html(self, race: Race, html_content: str):
        """
        Replace an estimated corsa race date with what the results page shows.

        corsa.is lists events without dates, so discovery stores an estimate.
        Older results pages embed the real start date, which is used as is.
        Newer ones only say when the results were generated; a stored date
        later than that is provably wrong and is pulled back to it.

        Returns the new date when the race was changed, otherwise None.
        """
        if race.source != 'corsa.is' or not html_content:
            return None

        scraper = self.corsa_scraper
        new_date = scraper.extract_race_date_from_html(
            html_content, race.results_url or race.source_url or ''
        )
        if new_date is None:
            generated_date = scraper.extract_results_generated_date(html_content)
            if generated_date is not None and race.date and race.date > generated_date:
                new_date = generated_date

        if new_date is None or new_date == race.date:
            return None

        logger.info(
            "Corrected corsa race date: race_id=%s %s -> %s", race.id, race.date, new_date
        )
        # update() rather than save(): only the date changes, and save() would
        # re-run discipline, surface and distance inference.
        Race.objects.filter(id=race.id).update(date=new_date)
        race.date = new_date

        if race.event_id:
            earliest = (
                Race.objects.filter(event_id=race.event_id)
                .order_by('date')
                .values_list('date', flat=True)
                .first()
            )
            if earliest:
                Event.objects.filter(id=race.event_id).exclude(date=earliest).update(date=earliest)

        return new_date

    def _save_result_to_db(self, result_data: Dict, race: Race, gender: str = None) -> Result:

        """Save a single result to database"""
        # Normalize result data based on source
        normalized_data = self._normalize_result_data(result_data, race.source)
        incoming_gender = gender[0].upper() if gender else normalized_data.get('gender', '')

        # Within a race the bib is the stable identity. Runner matching can
        # drift between scrapes (e.g. a later race creates a richer profile
        # for the same name), so rebinding by runner alone would duplicate
        # the participant. Reuse the existing row for this bib instead.
        existing_by_bib = self._find_existing_result_by_bib(
            race, normalized_data.get('bib_number', ''), normalized_data['name'], normalized_data.get('year')
        )
        if existing_by_bib is not None:
            runner = existing_by_bib.runner
            if not self._names_equivalent(runner.name, normalized_data['name']):
                # The source corrected this participant's name. Follow it to
                # the profile for the new spelling, unless that profile already
                # has its own row in this race.
                respelled_runner = self._get_or_create_runner(
                    normalized_data['name'], normalized_data.get('year'), incoming_gender
                )
                if respelled_runner.id != runner.id and not (
                    Result.objects.filter(race=race, runner=respelled_runner)
                    .exclude(id=existing_by_bib.id)
                    .exists()
                ):
                    logger.info(
                        "Result %s (race_id=%s bib=%s) follows corrected name: %s -> %s",
                        existing_by_bib.id, race.id, existing_by_bib.bib_number, runner.name, respelled_runner.name,
                    )
                    existing_by_bib.runner = respelled_runner
                    existing_by_bib.save(update_fields=['runner', 'updated_at'])
                    runner = respelled_runner
        else:
            # Get or create runner
            runner = self._get_or_create_runner(
                normalized_data['name'],
                normalized_data.get('year'),
                incoming_gender
            )
            # The source can also renumber a participant. The same runner with
            # the same time under another bib is that participant, not a
            # namesake, so move the row to the new bib instead of adding one.
            existing_by_bib = self._find_result_with_changed_bib(
                race, runner, normalized_data.get('bib_number', ''), normalized_data.get('finish_time')
            )
            if existing_by_bib is not None:
                logger.info(
                    "Result %s (race_id=%s) changed bib: %s -> %s",
                    existing_by_bib.id, race.id, existing_by_bib.bib_number, normalized_data.get('bib_number', ''),
                )
                existing_by_bib.bib_number = normalized_data.get('bib_number', '')
                existing_by_bib.save(update_fields=['bib_number', 'updated_at'])

        if existing_by_bib is None:
            # Names are not unique: a second finisher with the same name but a
            # different bib is a different person and needs their own profile.
            runner = self._resolve_distinct_runner_for_bib(
                race,
                runner,
                normalized_data.get('bib_number', ''),
                normalized_data.get('year'),
                incoming_gender,
            )

        # Corsa includes explicit participant gender; reconcile stale runner gender on conflict.
        if (
            race.source == 'corsa.is'
            and incoming_gender in {'M', 'F'}
            and runner.gender
            and runner.gender != incoming_gender
        ):
            previous_gender = runner.gender
            Runner.objects.filter(id=runner.id).update(
                gender=incoming_gender,
                updated_at=timezone.now(),
            )
            runner.gender = incoming_gender
            logger.info(
                "Updated runner gender from explicit corsa data: runner_id=%s %s -> %s",
                runner.id,
                previous_gender,
                incoming_gender,
            )
        
        # Create or get result (prevent duplicates for same runner in same race)
        if existing_by_bib is not None:
            result, result_created = existing_by_bib, False
        else:
            # Reuse this runner's row only when the bibs agree or one side has
            # none; a row holding a different bib belongs to someone else and
            # must not be overwritten.
            incoming_bib = normalized_data.get('bib_number', '')
            existing_rows = list(Result.objects.filter(race=race, runner=runner).order_by('id'))
            if not self.is_placeholder_bib(incoming_bib):
                existing_rows = [
                    row for row in existing_rows
                    if row.bib_number == incoming_bib or self.is_placeholder_bib(row.bib_number)
                ]
            result = existing_rows[0] if existing_rows else None
            result_created = result is None
            if result_created:
                result = Result.objects.create(
                    race=race,
                    runner=runner,
                    bib_number=incoming_bib,
                    club=normalized_data.get('club', ''),
                    finish_time=normalized_data['finish_time'],
                    chip_time=normalized_data.get('chip_time'),
                    time_behind=normalized_data.get('time_behind'),
                    laps=normalized_data.get('laps'),
                    distance_km=normalized_data.get('distance_km'),
                    status=normalized_data.get('status', 'finished'),
                )
        
        # If result already existed, optionally update fields
        if not result_created:
            # Refresh mutable fields so repeated scrapes can fill in partial live results.
            updated = False
            if (
                not self.is_placeholder_bib(normalized_data.get('bib_number', ''))
                and self.is_placeholder_bib(result.bib_number)
            ):
                result.bib_number = normalized_data.get('bib_number', '')
                updated = True
            if normalized_data.get('club', '') and not result.club:
                result.club = normalized_data.get('club', '')
                updated = True
            if normalized_data.get('finish_time') and result.finish_time != normalized_data.get('finish_time'):
                result.finish_time = normalized_data.get('finish_time')
                updated = True
            if normalized_data.get('status') and result.status != normalized_data.get('status'):
                result.status = normalized_data.get('status')
                updated = True
            # A runner the source reclassifies as a non-finisher (e.g. scraped
            # live with a time, later moved to DNF) loses the stale times: the
            # row keeps its identity but is stored like any other non-finisher,
            # with a zero finish time and no chip time. The check is on the
            # parsed duration because a zero timedelta is falsy and would be
            # skipped by the finish_time refresh above.
            if normalized_data.get('status') in {'dnf', 'dns', 'dq'} and not self._has_duration(
                normalized_data.get('finish_time')
            ):
                if result.finish_time != timedelta(0):
                    result.finish_time = timedelta(0)
                    updated = True
                if result.chip_time is not None and not normalized_data.get('chip_time'):
                    result.chip_time = None
                    updated = True
            if normalized_data.get('chip_time') and result.chip_time != normalized_data.get('chip_time'):
                result.chip_time = normalized_data.get('chip_time')
                updated = True
            if result.time_behind != normalized_data.get('time_behind'):
                result.time_behind = normalized_data.get('time_behind')
                updated = True
            # Laps grow while a backyard ultra is still being run.
            if normalized_data.get('laps') is not None and result.laps != normalized_data.get('laps'):
                result.laps = normalized_data.get('laps')
                result.distance_km = normalized_data.get('distance_km')
                updated = True
            if updated:
                result.save()
        
        # Save splits if they exist (only if result was created or no splits exist)
        splits_data = result_data.get('splits', [])
        if splits_data and (result_created or not result.splits.exists()):
            for split_data in splits_data:
                Split.objects.get_or_create(
                    result=result,
                    split_name=split_data['location'],
                    defaults={
                        'split_time': split_data['time']
                    }
                )
        
        return result
    
    def _normalize_result_data(self, result_data: Dict, source: str) -> Dict:
        """
        Normalize result data from different sources to a common format.
        
        Args:
            result_data: Raw result data from scraper
            source: Source website ('timataka.net' or 'corsa.is')
            
        Returns:
            Normalized result data dictionary
        """
        if source == 'corsa.is':
            def _seconds_to_clock(value):
                if not isinstance(value, (int, float)):
                    return None
                if value <= 0:
                    return None
                # Race times round fractional seconds UP (World Athletics
                # convention, matches what corsa displays); truncating showed
                # times one second faster than the official result.
                total_seconds = math.ceil(value)
                hours = int(total_seconds // 3600)
                minutes = int((total_seconds % 3600) // 60)
                seconds = int(total_seconds % 60)
                return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

            def _normalize_corsa_status(raw_status):
                normalized = re.sub(r'[^a-z]', '', str(raw_status or '').lower())
                if normalized in {'didnotfinish', 'dnf'}:
                    return 'dnf'
                if normalized in {'didnotstart', 'dns'}:
                    return 'dns'
                if normalized in {'disqualified', 'dq', 'dsq'}:
                    return 'dq'
                # Corsa "NeedsConfirmation" means unverified ranking, not DNF.
                return 'finished'

            normalized_status = _normalize_corsa_status(result_data.get('status'))

            gun_seconds = result_data.get('gun_time_seconds')
            chip_seconds = result_data.get('net_time_seconds')
            finish_time = _seconds_to_clock(gun_seconds) or _seconds_to_clock(chip_seconds)
            chip_time = _seconds_to_clock(chip_seconds) or result_data.get('chip_time')

            if not finish_time:
                # Non-finishers can still be stored with explicit status and zero duration.
                if normalized_status in {'dnf', 'dns', 'dq'}:
                    finish_time = "00:00:00"
                else:
                    raise ValueError(f"Missing finish time for result '{result_data.get('name', '')}'")
            
            # Convert gender to database format (single character)
            raw_gender = result_data.get('gender', '').lower()
            if raw_gender == 'male':
                gender_code = 'M'
            elif raw_gender == 'female':
                gender_code = 'F'
            elif raw_gender == 'nonbinary':
                # Database only supports M/F, so we'll leave this blank for now
                gender_code = ''
            else:
                gender_code = ''
            
            return {
                'name': result_data.get('name', ''),
                'bib_number': result_data.get('bib_number', ''),
                'club': result_data.get('club', ''),
                'finish_time': finish_time,
                'chip_time': chip_time,
                'time_behind': result_data.get('behind_time'),
                'status': normalized_status,
                'gender': gender_code,
                'year': result_data.get('birthyear') or result_data.get('age'),
                'rank': result_data.get('rank_overall', result_data.get('rank', 0)),
            }
        else:
            # Timataka data format. Finishers carry no status; non-finishers
            # come from the separate DNF/DNS/DSQ table with one.
            raw_status = re.sub(r'[^a-z]', '', str(result_data.get('status') or '').lower())
            normalized_status = {
                'dnf': 'dnf',
                'dns': 'dns',
                'dsq': 'dq',
                'dq': 'dq',
            }.get(raw_status, 'finished')

            finish_time = result_data.get('finish_time', '')
            chip_time = result_data.get('chip_time')
            time_behind = result_data.get('time_behind')

            laps = result_data.get('laps')
            distance_km = None
            is_backyard_row = laps is not None
            if is_backyard_row:
                # Backyard ultra. By tradition only the last runner standing
                # finishes; everyone else is a DNF, as the source's Place
                # column says. A DNF here still has laps and a time, and is
                # ranked by them.
                normalized_status = 'finished' if result_data.get('rank') else 'dnf'
                distance_km = round(laps * BACKYARD_LAP_KM, 1)
                finish_time = finish_time or timedelta(0)

            if normalized_status != 'finished' and not is_backyard_row:
                # Stored like corsa non-finishers: explicit status, zero duration.
                finish_time = timedelta(0)
                chip_time = None
                time_behind = None

            raw_gender = str(result_data.get('gender') or '').strip().casefold()
            gender_code = {
                'm': 'M', 'male': 'M', 'kk': 'M', 'karl': 'M',
                'f': 'F', 'female': 'F', 'kvk': 'F', 'kona': 'F',
            }.get(raw_gender, '')

            return {
                'name': result_data.get('name', ''),
                'bib_number': result_data.get('bib', ''),
                'club': result_data.get('club', ''),
                'finish_time': finish_time,
                'chip_time': chip_time,
                'time_behind': time_behind,
                'status': normalized_status,
                # Usually empty: most Timataka tables carry no gender column
                # and the caller passes the gender of the page instead.
                'gender': gender_code,
                'year': result_data.get('year'),
                'rank': result_data.get('rank', 0),
                'laps': laps,
                'distance_km': distance_km,
            }
    
    @staticmethod
    def _has_duration(value) -> bool:
        """True when a normalized time (timedelta or clock string) is above zero."""
        if not value:
            return False
        if isinstance(value, timedelta):
            return value > timedelta(0)
        parsed = parse_duration(str(value))
        return parsed is not None and parsed > timedelta(0)

    @staticmethod
    def _normalize_runner_name(name: str) -> str:
        return re.sub(r'\s+', ' ', (name or '')).strip()

    @classmethod
    def _names_equivalent(cls, a: str, b: str) -> bool:
        return cls._normalize_runner_name(a).casefold() == cls._normalize_runner_name(b).casefold()

    @staticmethod
    def is_placeholder_bib(bib_number) -> bool:
        """
        True when a bib does not identify a participant.

        Races timed without bibs are published with an empty bib or with '0'
        on every row (62 races on production). Such a bib says nothing about
        who a row belongs to and must not be used to match rows.
        """
        digits_and_letters = re.sub(r'[^0-9a-z]', '', str(bib_number or '').casefold())
        return digits_and_letters.strip('0') == ''

    @staticmethod
    def _folded_name_tokens(name: str) -> List[str]:
        """Name tokens without case or diacritics, so 'Pétursson' equals 'Petursson'."""
        folded = (name or '').casefold()
        for source, target in (('ð', 'd'), ('þ', 'th'), ('æ', 'ae'), ('ø', 'o')):
            folded = folded.replace(source, target)
        folded = unicodedata.normalize('NFKD', folded)
        folded = ''.join(char for char in folded if not unicodedata.combining(char))
        return re.findall(r'[a-z0-9]+', folded)

    @classmethod
    def _is_respelling(cls, stored_name: str, stored_year: Optional[int], name: str, year: Optional[int]) -> bool:
        """
        True when two names on the same bib are one participant, respelled.

        Sources correct names after the race: diacritics are added, a missing
        surname is filled in, a typo is fixed. A bib can also be handed to a
        different person, so anything less than a clear respelling is treated
        as someone else.
        """
        stored = cls._folded_name_tokens(stored_name)
        incoming = cls._folded_name_tokens(name)
        if not stored or not incoming:
            return False
        if stored == incoming:
            return True

        years_known = bool(stored_year) and bool(year)
        if years_known and int(stored_year) != int(year):
            return False

        shorter, longer = sorted((stored, incoming), key=len)
        remaining = iter(longer)
        # Every token of the shorter name appears, in order, in the longer
        # one; a token may be cut short ('Jóns' for 'Jónsdóttir').
        is_abbreviation = all(
            any(candidate.startswith(token) for candidate in remaining) for token in shorter
        )
        if is_abbreviation and (years_known or len(shorter) >= 2):
            return True

        # Same birth year and first name on the same bib: a corrected typo.
        return years_known and stored[0] == incoming[0]

    def _find_existing_result_by_bib(
        self, race: Race, bib_number: str, name: str, birth_year: Optional[int] = None
    ) -> Optional[Result]:
        """Find this participant's existing result row by bib within a race."""
        if self.is_placeholder_bib(bib_number):
            return None
        candidates = list(
            Result.objects.filter(race=race, bib_number=bib_number).select_related('runner').order_by('id')
        )
        for candidate in candidates:
            if candidate.runner and self._names_equivalent(candidate.runner.name, name):
                return candidate

        respelled = [
            candidate for candidate in candidates
            if candidate.runner
            and self._is_respelling(candidate.runner.name, candidate.runner.birth_year, name, birth_year)
        ]
        return respelled[0] if len(respelled) == 1 else None

    def _find_result_with_changed_bib(
        self, race: Race, runner: Runner, bib_number: str, finish_time
    ) -> Optional[Result]:
        """Find this runner's row under another bib with the same finish time."""
        if self.is_placeholder_bib(bib_number) or not self._has_duration(finish_time):
            return None
        duration = finish_time if isinstance(finish_time, timedelta) else parse_duration(str(finish_time))
        rows = [
            row for row in Result.objects.filter(race=race, runner=runner, finish_time=duration)
            .exclude(bib_number=bib_number)
            .order_by('id')
            if not self.is_placeholder_bib(row.bib_number)
        ]
        return rows[0] if len(rows) == 1 else None

    def _resolve_distinct_runner_for_bib(
        self,
        race: Race,
        runner: Runner,
        bib_number: str,
        birth_year: Optional[int],
        gender: str = '',
    ) -> Runner:
        """
        Return a runner profile that is free to hold this bib in this race.

        Runner matching falls back to the name, so two different finishers
        with the same name resolve to the same profile. If that profile
        already holds a different bib in this race, pick another same-name
        profile that is not in the race yet, or create one.
        """
        if self.is_placeholder_bib(bib_number):
            return runner

        holds_other_bib = any(
            not self.is_placeholder_bib(other_bib)
            for other_bib in Result.objects.filter(race=race, runner=runner)
            .exclude(bib_number=bib_number)
            .values_list('bib_number', flat=True)
        )
        if not holds_other_bib:
            return runner

        if birth_year:
            # (name, birth_year) is unique, so there is no second profile to
            # use. The caller still stores a separate result row for this bib.
            return runner

        for candidate in Runner.objects.filter(name=runner.name).exclude(id=runner.id).order_by('id'):
            candidate = candidate.get_canonical_runner()
            if candidate.id == runner.id:
                continue
            if not Result.objects.filter(race=race, runner=candidate).exists():
                return candidate

        new_runner = Runner.objects.create(
            name=runner.name,
            birth_year=None,
            nationality='ISL',
            gender=gender,
        )
        logger.info(
            "Created separate runner for same-name participant: %s (race_id=%s bib=%s)",
            new_runner, race.id, bib_number,
        )
        return new_runner

    def _get_or_create_runner(self, name: str, birth_year: Optional[int], gender: str = '') -> Runner:
        """Get or create a runner by name and birth year"""
        created = False  # Initialize created variable
        name = self._normalize_runner_name(name)

        if birth_year:
            stable_id = Runner.build_stable_id(name, birth_year, gender)
            existing_runner = Runner.objects.filter(stable_id=stable_id).first()
            if existing_runner:
                if gender and not existing_runner.gender:
                    existing_runner.gender = gender
                    existing_runner.save(update_fields=['gender', 'updated_at'])
                return existing_runner.get_canonical_runner()
        
        # Try to find existing runner by name and birth year
        if birth_year:
            runner = Runner.objects.filter(name=name, birth_year=birth_year).first()
            if runner is None:
                # Sources that omitted birth years (e.g. older corsa pages)
                # created name-only profiles; adopt one instead of creating a
                # duplicate profile for the same person.
                runner = Runner.objects.filter(name=name, birth_year__isnull=True).first()
                if runner is not None:
                    runner.birth_year = birth_year
                    if gender and not runner.gender:
                        runner.gender = gender
                    runner.save()
            if runner is None:
                runner = Runner.objects.create(
                    name=name,
                    birth_year=birth_year,
                    nationality='ISL',
                    gender=gender
                )
                created = True
            elif gender and not runner.gender:
                runner.gender = gender
                runner.save()
        else:
            # Try to find by name only
            existing_runners = Runner.objects.filter(name=name)
            if existing_runners.exists():
                # If multiple runners with same name, prefer one with birth year
                runner_with_year = existing_runners.filter(birth_year__isnull=False).first()
                if runner_with_year:
                    runner = runner_with_year
                else:
                    runner = existing_runners.first()
                
                # Update gender if not set and we have gender info
                if gender and not runner.gender:
                    runner.gender = gender
                    runner.save()
                # created is already False, so no need to set it
            else:
                # Create new runner without birth year
                runner = Runner.objects.create(
                    name=name,
                    birth_year=birth_year,
                    nationality='ISL',
                    gender=gender
                )
                created = True
        
        if created:
            logger.info(f"Created new runner: {runner}")

        return runner.get_canonical_runner()
    
    def scrape_and_save_races(self, html_content: str, source_url: str = "", 
                              overwrite: bool = False) -> Dict[str, int]:
        """
        Scrape races from HTML content and save to database.
        
        Args:
            html_content: Raw HTML content from Timataka page
            source_url: Original URL for reference
            overwrite: Whether to overwrite existing races
            
        Returns:
            Dict with counts: {'scraped': X, 'saved': Y, 'skipped': Z, 'errors': W}
        """
        result = {
            'scraped': 0,
            'saved': 0,
            'skipped': 0,
            'updated': 0,
            'errors': 0
        }
        
        try:
            # Scrape race data
            races_data = self.timataka_scraper.scrape_race_data(html_content, source_url)
            result['scraped'] = len(races_data)
            
            # Save each race to database
            for race_data in races_data:
                try:
                    save_result = self._save_race_to_db(race_data, overwrite)
                    if save_result == 'saved':
                        result['saved'] += 1
                    elif save_result == 'skipped':
                        result['skipped'] += 1
                    elif save_result == 'updated':
                        result['updated'] += 1
                        
                except Exception as e:
                    logger.error(f"Error saving race '{race_data.get('name', 'Unknown')}': {str(e)}")
                    result['errors'] += 1
            
            return result
            
        except TimatakaScrapingError as e:
            logger.error(f"Scraping failed: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error in scraping service: {str(e)}")
            raise TimatakaScrapingError(f"Service error: {str(e)}")
    
    def scrape_races_only(self, html_content: str, source_url: str = "") -> List[Dict]:
        """
        Scrape races from HTML content without saving to database.
        
        Args:
            html_content: Raw HTML content from Timataka page
            source_url: Original URL for reference
            
        Returns:
            List of race dictionaries
        """
        return self.timataka_scraper.scrape_race_data(html_content, source_url)
    
    def _save_race_to_db(self, race_data: Dict, overwrite: bool = False) -> str:
        """
        Save a single race to database.
        
        Args:
            race_data: Race data dictionary
            overwrite: Whether to overwrite existing races
            
        Returns:
            String indicating result: 'saved', 'skipped', or 'updated'
        """
        # Remove fields that don't belong in the Race model
        race_data_for_db = race_data.copy()
        race_data_for_db.pop('start_time', None)
        
        # Check if race already exists
        existing_race = Race.objects.filter(
            name=race_data_for_db['name'],
            date=race_data_for_db['date']
        ).first()
        
        if existing_race:
            if overwrite:
                # Update existing race
                for field, value in race_data_for_db.items():
                    setattr(existing_race, field, value)
                existing_race.save()
                logger.info(f"Updated existing race: {existing_race.name}")
                return 'updated'
            else:
                logger.info(f"Race '{race_data_for_db['name']}' already exists, skipping")
                return 'skipped'
        else:
            # Create new race
            race = Race.objects.create(**race_data_for_db)
            logger.info(f"Created new race: {race.name}")
            return 'saved'
    
    def discover_and_save_events(self, overwrite: bool = False, force_refresh: bool = False, cache_html: bool = False, limit: int = None) -> Dict[str, int]:
        """
        Discover events from timataka.net homepage and save new ones to database.
        
        Args:
            overwrite: Whether to update existing events
            force_refresh: If True, bypass cache and fetch HTML from web
            cache_html: If True, also fetch and cache HTML content for each event page
            limit: If specified, limit the number of events to process
            
        Returns:
            Dict with counts: {'discovered': X, 'new': Y, 'existing': Z, 'errors': W}
        """
        result = {
            'discovered': 0,
            'new': 0,
            'existing': 0,
            'updated': 0,
            'errors': 0
        }
        
        try:
            # Discover events from homepage (with caching support)
            discovered_events = self.timataka_scraper.discover_races_from_homepage(force_refresh=force_refresh)
            
            # Apply limit if specified
            if limit and len(discovered_events) > limit:
                logger.info(f"Limiting processing to {limit} out of {len(discovered_events)} discovered events")
                discovered_events = discovered_events[:limit]
            
            result['discovered'] = len(discovered_events)
            
            logger.info(f"Processing {len(discovered_events)} events from timataka.net")
            
            # Process each discovered event
            for event_info in discovered_events:
                try:
                    # Check if event already exists. The stored URL may be the
                    # event page or its results page, depending on what the
                    # page looked like when it was first discovered.
                    existing_event = self._find_existing_timataka_event(event_info['url'])
                    
                    if existing_event:
                        # Check if we should update the date
                        # Convert new date to date object if needed
                        new_date = event_info['date'].date() if hasattr(event_info['date'], 'date') else event_info['date']
                        
                        should_update = False
                        update_reason = ""
                        
                        # Update if dates are different and the new date is not a mid-month default (15th)
                        if (existing_event.date != new_date and 
                              new_date and 
                              new_date.day != 15):  # 15th suggests mid-month default
                            should_update = True
                            update_reason = "more specific date"
                        # Also update if existing date is mid-month (15th) and new date is different
                        elif (existing_event.date.day == 15 and 
                              existing_event.date != new_date and 
                              new_date):
                            should_update = True
                            update_reason = "replacing mid-month default"
                        
                        if should_update:
                            old_date = existing_event.date
                            existing_event.date = new_date
                            existing_event.save()
                            result['updated'] += 1
                            logger.info(f"Updated date for event '{event_info['name']}' ({update_reason}): {old_date} -> {existing_event.date}")
                        else:
                            result['existing'] += 1
                            logger.debug(f"Event already exists with current date: {event_info['name']} ({existing_event.date})")
                        
                        # Cache HTML for existing events if requested and not already cached
                        if cache_html and not existing_event.cached_html:
                            try:
                                logger.info(f"Caching HTML for existing event: {existing_event.name}")
                                html_content = self.timataka_scraper._fetch_html_with_cache(existing_event.url, existing_event)
                                logger.info(f"Cached {len(html_content)} characters for existing event: {existing_event.name}")
                            except Exception as e:
                                logger.warning(f"Failed to cache HTML for existing event {existing_event.name}: {str(e)}")
                        
                        continue
                    
                    # Create new event record
                    with transaction.atomic():
                        event = self._create_event_from_discovery(event_info, cache_html=cache_html)
                        result['new'] += 1
                        logger.info(f"Saved new event: {event.name} ({event.date})")
                        
                except Exception as e:
                    logger.error(f"Error processing discovered event '{event_info.get('name', 'Unknown')}': {str(e)}")
                    result['errors'] += 1
            
            return result
            
        except TimatakaScrapingError as e:
            logger.error(f"Event discovery failed: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error in event discovery: {str(e)}")
            raise TimatakaScrapingError(f"Service error: {str(e)}")
    
    @staticmethod
    def timataka_event_key(url: str) -> str:
        """
        Identity of a Timataka event, independent of which page was linked.

        The event page (`/slug/`) and its results or start-list page
        (`/slug/urslit/`, `/slug/raslisti/`) are the same event. Links that
        name a specific race (`?race=N`) are kept distinct.
        """
        key = (url or '').strip()
        key = re.sub(r'^https?://(?:www\.)?', '', key, flags=re.IGNORECASE)
        base, _, query = key.partition('?')
        base = re.sub(r'/(?:urslit|raslisti)/?$', '', base.rstrip('/'), flags=re.IGNORECASE)
        base = base.rstrip('/').lower()
        race_match = re.search(r'(?:^|&)race=(\d+)', query)
        return f"{base}?race={race_match.group(1)}" if race_match else base

    def _find_existing_timataka_event(self, url: str) -> Optional[Event]:
        """
        Find the stored event for a discovered link.

        Discovery stores a normalised URL: `/urslit/` is appended while the
        event page has no race links, and the bare URL is kept once it has
        them. Matching on the exact URL therefore missed events whose page
        changed after they were first discovered, and created a duplicate.
        """
        event = Event.objects.filter(url=url).first()
        if event is not None:
            return event

        key = self.timataka_event_key(url)
        if not key:
            return None
        slug_base = key.partition('?')[0]
        candidates = Event.objects.filter(url__icontains=slug_base).exclude(source='corsa.is').order_by('id')
        for candidate in candidates:
            if self.timataka_event_key(candidate.url) == key:
                return candidate
        return None

    def _create_event_from_discovery(self, event_info: Dict, cache_html: bool = False) -> Event:

        """Create an Event object from discovered event information"""
        # Extract basic information
        name = event_info['name']
        event_date = event_info['date']
        url = event_info['url']
        
        # Normalize the URL to ensure it points to results if it's a simple event page
        normalized_url = self._normalize_event_url(url)
        
        # Convert date to date object if needed
        if event_date is None:
            # If no date was extracted, use a placeholder far in the future
            event_date = datetime(2099, 12, 31).date()
        elif hasattr(event_date, 'date'):
            event_date = event_date.date()
        
        # Create and save the event
        event = Event.objects.create(
            name=name,
            date=event_date,
            url=normalized_url,
            status='discovered',
        )
        
        # Optionally cache the HTML content of the event page
        if cache_html:
            try:
                logger.info(f"Fetching and caching HTML for event: {name}")
                html_content = self.timataka_scraper._fetch_html_with_cache(normalized_url, event)
                logger.info(f"Cached {len(html_content)} characters for event: {name}")
            except Exception as e:
                logger.warning(f"Failed to cache HTML for event {name}: {str(e)}")
        
        return event
    
    def _normalize_event_url(self, url: str) -> str:
        """
        Normalize event URLs to ensure they point to the correct page type.
        
        For complex event pages that contain race links (like tindahlaup2025),
        keep them as event pages since they contain navigation to specific race results.
        
        For simple event pages that don't contain race links (like gamlarshlaup2013), 
        append /urslit/ to make them results URLs.
        
        For URLs that are already results URLs (contain /urslit/ or have race parameters),
        leave them as-is.
        
        Args:
            url: Original event URL
            
        Returns:
            Normalized URL that points to the appropriate page
        """
        # If this is already a direct race/results URL, normalize it to the
        # canonical results-page form so we do not store start-list links.
        if '/urslit/' in url or '/raslisti/' in url or 'race=' in url:
            return self.timataka_scraper.normalize_results_page_url(url, ensure_overall=True)
        
        # If URL ends with /urslit (without trailing slash), add trailing slash
        if url.endswith('/urslit'):
            return f"{url}/"
        
        # Check if this is a complex event page by looking for race links
        try:
            response = throttled_get(url, timeout=10)
            if response.status_code == 200:
                soup = BeautifulSoup(response.content, 'lxml')
                
                # Look for race links with parameters
                links = soup.find_all('a', href=True)
                has_race_links = any('race=' in link.get('href', '') for link in links)
                
                if has_race_links:
                    # This is a complex event page with race links - keep as event page
                    return url
        except Exception:
            # If we can't check the page, fall back to simple normalization
            pass
        
        # For simple event pages, append /urslit/ to make them results URLs
        if url.endswith('/'):
            return f"{url}urslit/"
        else:
            return f"{url}/urslit/"

    def discover_and_save_corsa_events(self, overwrite: bool = False, force_refresh: bool = False, limit: int = None) -> Dict[str, int]:
        """
        Discover events from corsa.is results page and save them to database.
        
        Args:
            overwrite: Whether to update existing events
            force_refresh: If True, bypass cache and fetch HTML from web
            limit: If specified, limit the number of events to process
            
        Returns:
            Dict with counts: {'discovered': X, 'new': Y, 'existing': Z, 'errors': W}
        """
        result = {
            'discovered': 0,
            'new': 0,
            'existing': 0,
            'updated': 0,
            'errors': 0
        }
        
        try:
            # Discover events from corsa.is results page
            discovered_events = self.corsa_scraper.discover_events_from_results_page(force_refresh=force_refresh)
            
            # Apply limit if specified
            if limit and len(discovered_events) > limit:
                logger.info(f"Limiting processing to {limit} out of {len(discovered_events)} discovered events")
                discovered_events = discovered_events[:limit]
            
            result['discovered'] = len(discovered_events)
            
            logger.info(f"Processing {len(discovered_events)} events from corsa.is")
            
            # Process each discovered event and its races
            for event_info in discovered_events:
                try:
                    # For Corsa events, we process them differently since each event has multiple race URLs
                    # We create one Event record and multiple Race records for each race category
                    
                    # Check if event already exists (by name and year, since URLs are different for races)
                    existing_event = Event.objects.filter(
                        name=event_info['name'],
                        source='corsa.is'
                    ).first()
                    
                    if existing_event and not overwrite:
                        result['existing'] += 1
                        logger.debug(f"Event already exists: {event_info['name']}")
                        continue
                    
                    # Create or update event record
                    with transaction.atomic():
                        if existing_event:
                            # Update existing event
                            # Keep the stored date: the discovered one is only an
                            # estimate and may already have been replaced by the
                            # real date from a results page.
                            existing_event.status = 'discovered'  # Reset status to allow reprocessing
                            existing_event.save()
                            event = existing_event
                            result['updated'] += 1
                            logger.info(f"Updated event: {event.name}")
                        else:
                            # Create new event record
                            event = self._create_corsa_event_from_discovery(event_info)
                            result['new'] += 1
                            logger.info(f"Created new event: {event.name} ({event.date})")
                        
                        # Create/update race records for each race category in this event
                        for race_info in event_info['races']:
                            try:
                                # Savepoint: one bad race must not abort the event.
                                with transaction.atomic():
                                    self._create_or_update_corsa_race(event, race_info, overwrite)
                            except Exception as e:
                                logger.error(f"Error creating race '{race_info['name']}' for event '{event.name}': {str(e)}")
                                result['errors'] += 1
                                
                except Exception as e:
                    logger.error(f"Error processing discovered event '{event_info.get('name', 'Unknown')}': {str(e)}")
                    result['errors'] += 1
            
            return result
            
        except CorsaScrapingError as e:
            logger.error(f"Corsa event discovery failed: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error in Corsa event discovery: {str(e)}")
            raise CorsaScrapingError(f"Service error: {str(e)}")
    
    def _create_corsa_event_from_discovery(self, event_info: Dict) -> Event:
        """Create a Corsa Event object from discovered event information"""
        name = event_info['name']
        event_date = event_info['date']
        
        # For Corsa events, we use the first race URL as the primary URL
        # or create a placeholder URL
        primary_url = event_info['races'][0]['url'] if event_info['races'] else f"https://www.corsa.is/{name.lower().replace(' ', '-')}"
        
        # Create and save the event
        event = Event.objects.create(
            name=name,
            date=event_date,
            url=primary_url,
            source='corsa.is',
            status='discovered',
        )
        
        return event

    def _build_corsa_race_name(self, event_name: str, race_name: str) -> str:
        """Build a descriptive Corsa race name by prefixing with event name when needed."""
        clean_event = " ".join(str(event_name or "").split()).strip()
        clean_race = " ".join(str(race_name or "").split()).strip()

        if not clean_race:
            return clean_event or "Corsa Race"
        if not clean_event:
            return clean_race

        event_folded = clean_event.casefold()
        race_folded = clean_race.casefold()

        if race_folded == event_folded:
            return clean_race
        if race_folded.startswith(f"{event_folded} - "):
            return clean_race
        if event_folded in race_folded:
            return clean_race

        return f"{clean_event} - {clean_race}"
    
    def _create_or_update_corsa_race(self, event: Event, race_info: Dict, overwrite: bool = False):
        """Create or update a Race record from Corsa race information"""
        results_url = race_info.get('url')
        race_name = self._build_corsa_race_name(event.name, race_info.get('name', ''))

        # Check if race already exists (prefer stable URL match over name match).
        existing_race = None
        if results_url:
            existing_race = Race.objects.filter(
                event=event,
                results_url=results_url,
                source='corsa.is'
            ).first()
        if not existing_race:
            existing_race = Race.objects.filter(
                event=event,
                name=race_name,
                source='corsa.is'
            ).first()
        
        if existing_race and not overwrite:
            logger.debug(f"Race already exists: {race_name}")
            return existing_race
        
        # Extract location from event name (rough estimate)
        location = "Reykjavik"  # Default location
        if 'reykjavik' in event.name.lower():
            location = "Reykjavik"
        elif 'laugavegur' in event.name.lower():
            location = "Laugavegur"
        
        distance_km = race_info.get('distance_km')
        if not distance_km:
            distance_defaults = {
                'marathon': 42.2,
                'half_marathon': 21.1,
                '10k': 10.0,
                '5k': 5.0,
                'ultra': 50.0,
            }
            distance_km = distance_defaults.get(race_info.get('race_type'), 1.0)

        race_data = {
            'event': event,
            'name': race_name,
            'race_type': race_info['race_type'],
            'date': event.date,
            'location': location,
            'distance_km': distance_km,
            'results_url': results_url,
            'source_url': results_url,
            'source': 'corsa.is',
        }
        
        if existing_race:
            # Update existing race
            for key, value in race_data.items():
                # Keep the event link, and the date: event.date is an estimate
                # until a results page supplies the real one.
                if key not in ('event', 'date'):
                    setattr(existing_race, key, value)
            existing_race.save()
            self._update_event_discipline_from_races(event)
            logger.info(f"Updated race: {race_name}")
            return existing_race
        else:
            # Create new race
            race = Race.objects.create(**race_data)
            self._update_event_discipline_from_races(event)
            logger.info(f"Created race: {race_name} ({race.race_type})")
            return race

    def process_events_and_extract_races(self, event_ids: List[int] = None, limit: int = None, force_refresh: bool = False) -> Dict[str, int]:
        """
        Process Event records and extract individual Race records from their detail pages.
        
        Args:
            event_ids: List of specific event IDs to process. If None, processes unprocessed events.
            limit: Maximum number of events to process in this run
            force_refresh: If True, bypass cache and fetch HTML from web
            
        Returns:
            Dict with counts: {'processed': X, 'races_created': Y, 'races_updated': Z, 'errors': W}
        """
        result = {
            'processed': 0,
            'races_created': 0,
            'races_updated': 0,
            'errors': 0
        }
        
        try:
            # Get events to process
            if event_ids:
                events = Event.objects.filter(id__in=event_ids)
            else:
                # Process events that haven't been processed yet
                events = Event.objects.filter(status='discovered').order_by('date')
                
            if limit:
                events = events[:limit]
            
            logger.info(f"Processing {events.count()} events to extract races")
            
            for event in events:
                try:
                    logger.info(f"Processing event: {event.name} ({event.url})")
                    
                    # The event stays 'discovered' until it finishes. Marking it
                    # in-progress here left it stuck whenever the run was
                    # killed mid-event (e.g. the cron timeout), because only
                    # 'discovered' events are picked up again.
                    races_created_count = 0
                    races_updated_count = 0
                    
                    # Handle different sources differently
                    if event.source == 'corsa.is':
                        # For Corsa events, races are already created during discovery
                        # Just verify races exist and mark as processed
                        existing_races = Race.objects.filter(event=event).count()
                        if existing_races > 0:
                            logger.info(f"Corsa event already has {existing_races} races from discovery phase")
                            races_created_count = existing_races
                        else:
                            logger.warning(f"Corsa event has no races - may need to re-run corsa_discover_events")
                    else:
                        # For Timataka events, extract races from event URL
                        scraper = self.get_scraper(event.source)
                        
                        # Scrape races from the event URL (with caching support)
                        races_data = scraper.scrape_races_from_event_url(event.url, event_obj=event, force_refresh=force_refresh)
                        
                        # Create Race objects for each race found
                        with transaction.atomic():
                            for race_data in races_data:
                                try:
                                    # Savepoint: one bad race must not abort the event.
                                    with transaction.atomic():
                                        race, created = self._create_race_from_event_data(race_data, event)
                                    if created:
                                        races_created_count += 1
                                        logger.debug(f"Created race: {race.name}")
                                    else:
                                        races_updated_count += 1
                                        logger.debug(f"Updated race: {race.name}")
                                except Exception as e:
                                    logger.error(f"Error creating race from data {race_data}: {str(e)}")
                                    result['errors'] += 1
                    
                    # Update event status to processed
                    event.status = 'processed'
                    event.processing_error = ''
                    event.last_processed = timezone.now()
                    event.save()

                    result['processed'] += 1
                    result['races_created'] += races_created_count
                    result['races_updated'] += races_updated_count
                    logger.info(
                        f"Successfully processed event '{event.name}': "
                        f"{races_created_count} races created, {races_updated_count} races updated"
                    )
                    
                except Exception as e:
                    # Mark event as error and continue with next event
                    event.status = 'error'
                    event.processing_error = str(e)
                    event.last_processed = timezone.now()
                    event.save()
                    result['errors'] += 1
                    logger.error(f"Error processing event '{event.name}': {str(e)}")
                    
            return result
            
        except Exception as e:
            logger.error(f"Unexpected error in event processing: {str(e)}")
            raise TimatakaScrapingError(f"Service error: {str(e)}")
    
    def _extract_race_id_from_url(self, url: str) -> Optional[str]:
        """Extract `race=<id>` from a results/source URL."""
        if not url:
            return None
        match = re.search(r'(?:\?|&)race=(\d+)(?:&|$)', url)
        if not match:
            return None
        return match.group(1)

    def _find_existing_race_for_event(
        self,
        event: Event,
        name: str,
        date,
        results_url: str,
        source_url: str,
    ) -> Optional[Race]:
        """Find the best existing Race match for idempotent event reprocessing."""
        existing_races = list(Race.objects.filter(event=event).order_by('id'))

        incoming_race_id = (
            self._extract_race_id_from_url(results_url)
            or self._extract_race_id_from_url(source_url)
        )
        if incoming_race_id:
            for race in existing_races:
                existing_race_id = (
                    self._extract_race_id_from_url(race.results_url)
                    or self._extract_race_id_from_url(race.source_url)
                )
                if existing_race_id == incoming_race_id:
                    return race

        if results_url:
            exact_url_match = next(
                (race for race in existing_races if race.results_url == results_url),
                None,
            )
            if exact_url_match:
                return exact_url_match

        return next(
            (race for race in existing_races if race.name == name and race.date == date),
            None,
        )

    def _update_event_discipline_from_races(self, event: Event) -> None:
        discipline_values = list(
            Race.objects.filter(event=event)
            .exclude(discipline='unknown')
            .values_list('discipline', flat=True)
        )
        next_discipline = Event.infer_discipline_from_race_disciplines(discipline_values)
        if not next_discipline:
            return

        if event.discipline != next_discipline:
            Event.objects.filter(id=event.id).update(
                discipline=next_discipline,
                updated_at=timezone.now(),
            )
            event.discipline = next_discipline

    def _create_race_from_event_data(self, race_data: Dict, event: Event) -> tuple[Race, bool]:
        """Create or update a Race from scraped event data and link it to an Event.

        Returns:
            tuple[Race, bool]: (race, created)
        """
        # Extract race information from the scraped data
        name = race_data.get('name', 'Unknown Race')
        race_type = race_data.get('race_type', 'other')
        date = race_data.get('date')
        location = race_data.get('location', event.name)  # Fallback to event name
        distance_km = race_data.get('distance_km', 0.0)
        elevation_gain_m = race_data.get('elevation_gain_m', 0)
        organizer = race_data.get('organizer', 'Tímataka')
        
        # Convert date if needed
        if date and hasattr(date, 'date'):
            date = date.date()
        elif not date:
            # Use event date as fallback
            date = event.date

        source_url = race_data.get('source_url', event.url)
        results_url = self.timataka_scraper.normalize_results_page_url(
            race_data.get('results_url', ''),
            ensure_overall=True,
        )
        description = race_data.get('description', f"Race from event: {event.name}")
        currency = race_data.get('currency', 'ISK')

        existing_race = self._find_existing_race_for_event(
            event=event,
            name=name,
            date=date,
            results_url=results_url,
            source_url=source_url,
        )
        if existing_race:
            if existing_race.is_backyard:
                # Set from the results table, which the event page cannot contradict.
                race_type = existing_race.race_type
                distance_km = existing_race.distance_km
            elif race_type == BACKYARD_RACE_TYPE and existing_race.results.exists():
                # Backyard by name only: this race already has results from a
                # table without laps, which settled that it is not one.
                race_type = existing_race.race_type
                distance_km = existing_race.distance_km
            existing_race.name = name
            existing_race.description = description
            existing_race.race_type = race_type
            existing_race.date = date
            existing_race.location = location
            existing_race.distance_km = distance_km
            existing_race.elevation_gain_m = elevation_gain_m
            existing_race.organizer = organizer
            existing_race.currency = currency
            existing_race.source_url = source_url
            existing_race.results_url = results_url
            existing_race.save()
            self._update_event_discipline_from_races(event)
            return existing_race, False

        race = Race.objects.create(
            event=event,
            name=name,
            description=description,
            race_type=race_type,
            date=date,
            location=location,
            distance_km=distance_km,
            elevation_gain_m=elevation_gain_m,
            organizer=organizer,
            currency=currency,
            source_url=source_url,
            results_url=results_url,
        )
        self._update_event_discipline_from_races(event)
        return race, True
    
    def _create_race_from_discovery(self, race_info: Dict) -> Race:
        """Create a Race object from discovered race information"""
        # Extract basic information
        name = race_info['name']
        race_date = race_info['date']
        source_url = race_info['url']
        
        # Set default values for required fields
        race_type = 'other'  # Default, will be updated when race page is scraped
        location = 'Iceland'  # Default location
        distance_km = 0.0  # Default, will be updated when race page is scraped
        
        # Try to extract some information from the name
        if race_date is None:
            # If no date was extracted, use a placeholder far in the future
            race_date = datetime(2099, 12, 31).date()
        elif hasattr(race_date, 'date'):
            race_date = race_date.date()
        
        # Create and save the race
        race = Race.objects.create(
            name=name,
            description=f"Race discovered from timataka.net - {name}",
            race_type=race_type,
            date=race_date,
            location=location,
            distance_km=distance_km,
            elevation_gain_m=0,
            organizer='Tímataka',
            currency='ISK',
            source_url=source_url,
        )
        
        return race

    def validate_html_content(self, html_content: str) -> bool:
        """
        Validate if HTML content appears to be from a Timataka page.
        
        Args:
            html_content: Raw HTML content
            
        Returns:
            True if content appears valid for scraping
        """
        try:
            # Basic validation - check for Timataka indicators
            html_lower = html_content.lower()
            
            timataka_indicators = [
                'timataka.net',
                'tímataka',
                'ibox-content',
                'stats-label'
            ]
            
            return any(indicator in html_lower for indicator in timataka_indicators)
            
        except Exception as e:
            logger.warning(f"Error validating HTML content: {str(e)}")
            return False
    
    def get_supported_race_types(self) -> List[str]:
        """Get list of supported race types for scraping."""
        return list(self.timataka_scraper.race_type_mapping.values())
