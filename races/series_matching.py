"""
Grouping of recurring races into series (same race, different years).

Race names look like "<event> <year> - <race part>", and both halves drift over
the years: sponsors come and go ("Fjölnishlaup Olís"), the article is dropped
("Hjartadagshlaup" / "Hjartadagshlaupið"), route details are added to the race
part ("13 km" -> "13 KM: Hljóðaklettar - Ásbyrgi") and courses are remeasured
(23 km -> 24 km). Exact name matching splits such a race into several series.

Matching therefore works in two steps:

1. Events are linked into families across years by their normalized name
   (spacing, definite article, extra sponsor words, typos).
2. Inside a family, identically named races are grouped outright. Groups are
   then merged, most certain rule first, when they plausibly are the same
   race: same distance and wording under another event name, same distance
   with compatible wording, same wording with a changed distance, or a small
   distance change.

A merge only happens when it is unambiguous: the groups never share a year, are
held at the same time of year, agree on any numbers in the name ("nr. 3",
"12-13 ára") and every group involved is compatible with every other one.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from statistics import median
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

YEAR_RE = re.compile(r'\b(?:19|20)\d{2}\b')
# A season such as "2025-2026" counts as one year marker.
YEAR_SPAN_RE = re.compile(r'\b(?:19|20)\d{2}(?:[-/–](?:19|20)\d{2})?\b')
DISTANCE_RE = re.compile(r'\b\d+(?:\.\d+)?\s*km\b')

STOP_WORDS = frozenset({'a', 'i', 'og', 'of', 'the', 'x', 'boði', 'and', 'nr'})
# Words in the race part that say nothing about which race it is.
GENERIC_WORDS = frozenset({'km', 'hlaup', 'hlaupið', 'run', 'race', 'm', 'ca', 'results', 'urslit'})
ARTICLE_SUFFIXES = ('inn', 'ið', 'in', 'an')

MIN_FAMILY_NAME_LENGTH = 9
TYPO_RATIO = 0.9
TYPO_TOKEN_RATIO = 0.75
MAX_DAY_OF_YEAR_GAP = 30
CLOSE_DISTANCE_RATIO = 0.08
MAX_REWORDED_DISTANCE_RATIO = 1.5


def normalize(text: str) -> str:
    """Casefold, strip diacritics and years, unify decimals and distance units."""
    text = unicodedata.normalize('NFKD', (text or '').casefold())
    text = ''.join(char for char in text if not unicodedata.combining(char))
    text = YEAR_SPAN_RE.sub(' ', text)
    text = re.sub(r'(?<=\d),(?=\d)', '.', text)
    text = re.sub(r'(?<=\d)\s*(?:km|k)\b', ' km', text)
    # Keep dots only inside decimals.
    text = re.sub(r'(?<!\d)\.|\.(?!\d)', ' ', text)
    text = re.sub(r'[^\w.]+', ' ', text, flags=re.UNICODE)
    return re.sub(r'\s+', ' ', text).strip()


def _stem(token: str) -> str:
    """Drop the Icelandic definite article so "hlaupið" and "hlaup" compare equal."""
    for suffix in ARTICLE_SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 6:
            return token[:-len(suffix)]
    return token


def _tokens(text: str) -> List[str]:
    return [_stem(token) for token in normalize(text).split() if token not in STOP_WORDS]


def split_name(name: str) -> Tuple[str, str]:
    """Split a race name into (event part, race part) at the year, else at " - "."""
    name = name or ''
    match = YEAR_SPAN_RE.search(name)
    if match:
        return name[:match.start()], name[match.end():]
    if ' - ' in name:
        event_part, race_part = name.split(' - ', 1)
        return event_part, race_part
    return name, ''


def event_key(event_part: str) -> str:
    """Normalized event name: no leading edition ordinal ("105."), stop words or articles."""
    without_ordinal = re.sub(r'^\s*\d+\.\s*', '', event_part or '')
    return ' '.join(_tokens(without_ordinal))


def canonical_distance(distance_km: Optional[float]) -> float:
    distance = float(distance_km or 0)
    if 41.9 <= distance <= 42.3:
        return 42.2
    if 20.9 <= distance <= 21.2:
        return 21.1
    return round(distance, 1)


def _has_digit(token: str) -> bool:
    return any(char.isdigit() for char in token)


def _is_number(token: str) -> bool:
    return bool(re.fullmatch(r'\d+(?:\.\d+)?', token))


@dataclass
class RaceInfo:
    """A race reduced to what matching needs. `ref` is whatever the caller wants back."""

    ref: object
    name: str
    race_date: date
    distance: float
    event_key: str
    wording: Tuple[str, ...]
    marks: FrozenSet[str]
    family: str = ''

    @property
    def year(self) -> int:
        return self.race_date.year


def describe_race(ref: object, name: str, race_date: date, distance_km: Optional[float]) -> RaceInfo:
    event_part, race_part = split_name(name)
    # Plain numbers in the event name ("... nr. 3") identify the race rather
    # than the event, so they become marks and the event key stays comparable.
    key_tokens = event_key(event_part).split()
    key = ' '.join(token for token in key_tokens if not _is_number(token))
    event_tokens = set(key_tokens)

    # Distances stated in the name are already covered by distance_km.
    race_text = DISTANCE_RE.sub(' ', normalize(race_part))
    wording: List[str] = []
    marks: Set[str] = {token for token in key_tokens if _is_number(token)}
    for token in race_text.split():
        if token in STOP_WORDS or token in GENERIC_WORDS:
            continue
        token = _stem(token)
        if _has_digit(token):
            marks.add(token)
        elif token not in event_tokens and token not in wording:
            wording.append(token)

    return RaceInfo(
        ref=ref,
        name=name,
        race_date=race_date,
        distance=canonical_distance(distance_km),
        event_key=key,
        wording=tuple(wording),
        marks=frozenset(marks),
    )


# --- step 1: event families -------------------------------------------------

def _numbers(tokens: Iterable[str]) -> Set[str]:
    return {token for token in tokens if _has_digit(token)}


def _is_typo(a_tokens: Sequence[str], b_tokens: Sequence[str]) -> bool:
    a_joined, b_joined = ''.join(a_tokens), ''.join(b_tokens)
    if min(len(a_joined), len(b_joined)) < MIN_FAMILY_NAME_LENGTH:
        return False
    if abs(len(a_joined) - len(b_joined)) > 3:
        return False
    matcher = SequenceMatcher(None, a_joined, b_joined)
    if matcher.quick_ratio() < TYPO_RATIO or matcher.ratio() < TYPO_RATIO:
        return False
    if len(a_tokens) == len(b_tokens):
        # Same shape: every word must itself be a near match, so that
        # "... RR" / "... TT" or "nóvember" / "desember" stay apart.
        for a_token, b_token in zip(sorted(a_tokens), sorted(b_tokens)):
            if a_token != b_token and SequenceMatcher(None, a_token, b_token).ratio() < TYPO_TOKEN_RATIO:
                return False
    return True


def same_event(a_key: str, b_key: str) -> bool:
    """Whether two normalized event names refer to the same recurring event."""
    if a_key == b_key:
        return True
    a_tokens, b_tokens = a_key.split(), b_key.split()
    if not a_tokens or not b_tokens:
        return False
    if _numbers(a_tokens) != _numbers(b_tokens):
        return False
    if ''.join(a_tokens) == ''.join(b_tokens):
        return True
    a_set, b_set = set(a_tokens), set(b_tokens)
    small, big = (a_set, b_set) if len(a_set) <= len(b_set) else (b_set, a_set)
    if small < big and len(''.join(small)) >= MIN_FAMILY_NAME_LENGTH:
        return True
    return _is_typo(a_tokens, b_tokens)


def build_families(keys: Iterable[str]) -> Dict[str, str]:
    """Map every event key to a representative key of its family."""
    keys = sorted(set(keys))
    parent = {key: key for key in keys}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for index, a_key in enumerate(keys):
        for b_key in keys[index + 1:]:
            if find(a_key) != find(b_key) and same_event(a_key, b_key):
                parent[find(b_key)] = find(a_key)

    return {key: find(key) for key in keys}


# --- step 2: races within a family ------------------------------------------

@dataclass
class _Group:
    races: List[RaceInfo]
    distances: Set[float] = field(default_factory=set)
    wordings: Set[Tuple[str, ...]] = field(default_factory=set)
    marks: Set[FrozenSet[str]] = field(default_factory=set)

    def __post_init__(self):
        for race in self.races:
            self.distances.add(race.distance)
            self.wordings.add(race.wording)
            if race.marks:
                self.marks.add(race.marks)

    @property
    def years(self) -> Set[int]:
        return {race.year for race in self.races}

    @property
    def day_of_year(self) -> float:
        return median(race.race_date.timetuple().tm_yday for race in self.races)

    def absorb(self, other: '_Group') -> None:
        self.races.extend(other.races)
        self.distances |= other.distances
        self.wordings |= other.wordings
        self.marks |= other.marks


def _wording_compatible(a: _Group, b: _Group) -> bool:
    """Empty wording matches anything; otherwise one wording must contain the other."""
    for a_wording in a.wordings:
        for b_wording in b.wordings:
            a_set, b_set = set(a_wording), set(b_wording)
            if not a_set or not b_set or a_set <= b_set or b_set <= a_set:
                return True
    return False


def _same_wording(a: _Group, b: _Group) -> bool:
    return any(wording and wording in b.wordings for wording in a.wordings)


def _marks_compatible(a: _Group, b: _Group) -> bool:
    return not a.marks or not b.marks or bool(a.marks & b.marks)


def _same_season(a: _Group, b: _Group) -> bool:
    gap = abs(a.day_of_year - b.day_of_year)
    return min(gap, 365 - gap) <= MAX_DAY_OF_YEAR_GAP


def _distance_gap(a: _Group, b: _Group) -> Optional[float]:
    """Smallest relative gap between known distances, None if either is unknown."""
    gaps = [
        abs(a_distance - b_distance) / max(a_distance, b_distance)
        for a_distance in a.distances if a_distance > 0
        for b_distance in b.distances if b_distance > 0
    ]
    return min(gaps) if gaps else None


def _basic_compatible(a: _Group, b: _Group) -> bool:
    return not (a.years & b.years) and _marks_compatible(a, b) and _same_season(a, b)


def _same_race_other_event_name(a: _Group, b: _Group) -> bool:
    """Same distance and identical wording; only the event name differs."""
    return _distance_gap(a, b) == 0 and bool(a.wordings & b.wordings)


def _same_distance(a: _Group, b: _Group) -> bool:
    return _distance_gap(a, b) == 0 and _wording_compatible(a, b)


def _reworded_distance(a: _Group, b: _Group) -> bool:
    if not _same_wording(a, b):
        return False
    gap = _distance_gap(a, b)
    # gap is relative to the longer distance; compare as longer / shorter.
    return gap is None or (gap < 1 and 1 / (1 - gap) <= MAX_REWORDED_DISTANCE_RATIO)


def _close_distance(a: _Group, b: _Group) -> bool:
    gap = _distance_gap(a, b)
    return gap is not None and gap <= CLOSE_DISTANCE_RATIO and _wording_compatible(a, b)


def _merge_pass(groups: List[_Group], rule) -> List[_Group]:
    """
    Merge groups linked by `rule`. A connected set of groups is merged only when
    every pair in it is compatible; otherwise there is more than one way to pair
    them up (e.g. "5 km" against both "5 km opinn flokkur" and "5 km
    grunnskólanemar") and the whole set is left alone.
    """
    while True:
        def linked(a: _Group, b: _Group) -> bool:
            return _basic_compatible(a, b) and rule(a, b)

        neighbours = defaultdict(set)
        for i, a in enumerate(groups):
            for j in range(i + 1, len(groups)):
                if linked(a, groups[j]):
                    neighbours[i].add(j)
                    neighbours[j].add(i)
        if not neighbours:
            return groups

        seen: Set[int] = set()
        merged_any = False
        absorbed: Set[int] = set()
        for start in sorted(neighbours):
            if start in seen:
                continue
            component, stack = [], [start]
            seen.add(start)
            while stack:
                node = stack.pop()
                component.append(node)
                for other in neighbours[node] - seen:
                    seen.add(other)
                    stack.append(other)
            component.sort()
            is_clique = all(
                b in neighbours[a]
                for index, a in enumerate(component)
                for b in component[index + 1:]
            )
            if not is_clique:
                continue
            target = groups[component[0]]
            for other in component[1:]:
                target.absorb(groups[other])
                absorbed.add(other)
            merged_any = True

        if not merged_any:
            return groups
        groups = [group for index, group in enumerate(groups) if index not in absorbed]


def cluster_races(races: Iterable[RaceInfo]) -> List[List[RaceInfo]]:
    """Group races into candidate series. Every race ends up in exactly one cluster."""
    races = list(races)
    families = build_families(race.event_key for race in races)
    by_family: Dict[str, Dict[tuple, List[RaceInfo]]] = defaultdict(lambda: defaultdict(list))
    for race in races:
        race.family = families.get(race.event_key, race.event_key)
        # Only identically named races are grouped outright; everything else,
        # including a changed event name, has to pass the guarded merges below.
        by_family[race.family][(race.event_key, race.distance, race.wording, race.marks)].append(race)

    clusters: List[List[RaceInfo]] = []
    for family in sorted(by_family):
        groups = [_Group(members) for _, members in sorted(by_family[family].items())]
        if family:
            for rule in (_same_race_other_event_name, _same_distance, _reworded_distance, _close_distance):
                groups = _merge_pass(groups, rule)
        clusters.extend(group.races for group in groups)
    return clusters
