import { useEffect, useMemo, useRef, useState } from "react";
import { getLatestEvents, searchRaces, searchRunners } from "../api";
import { formatDateDayMonth, formatDateWithWeekday, formatDuration } from "../lib/time";

const SEARCH_MODES = [
  { value: "runners", label: "Hlauparar" },
  { value: "races", label: "Hlaup" }
];

function initialSearchMode(search) {
  const hasRunnerCriteria =
    (search?.q || "").trim().length > 0 || search?.gender || search?.birthYear;
  const hasRaceCriteria =
    (search?.raceQ || "").trim().length > 0 ||
    search?.raceType ||
    search?.raceSurface ||
    search?.raceRequireSpeed;
  return hasRaceCriteria && !hasRunnerCriteria ? "races" : "runners";
}

const GENDER_SEGMENTS = [
  { value: "", label: "Öll" },
  { value: "F", label: "Konur" },
  { value: "M", label: "Karlar" }
];

function birtaKyn(gender) {
  if (gender === "F") {
    return "Kona";
  }
  if (gender === "M") {
    return "Karl";
  }
  return "-";
}

export default function SearchPage({
  initialSearch,
  onPersistSearch,
  onOpenRace,
  onSelectRunner,
  onOpenRaceList
}) {
  const [searchMode, setSearchMode] = useState(() => initialSearchMode(initialSearch));
  const [q, setQ] = useState(initialSearch?.q || "");
  const [gender, setGender] = useState(initialSearch?.gender || "");
  const [birthYear, setBirthYear] = useState(initialSearch?.birthYear || "");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState([]);
  const [hasSearched, setHasSearched] = useState(false);
  const [latestEvents, setLatestEvents] = useState([]);
  const [latestEventsLoading, setLatestEventsLoading] = useState(true);
  const [latestEventsError, setLatestEventsError] = useState("");
  const requestRef = useRef(0);
  const raceRequestRef = useRef(0);
  const syncingFromRouteRef = useRef(false);
  const [raceQuery, setRaceQuery] = useState(initialSearch?.raceQ || "");
  const [raceType, setRaceType] = useState(initialSearch?.raceType || "");
  const [raceSurface, setRaceSurface] = useState(initialSearch?.raceSurface || "");
  const [raceRequireSpeed, setRaceRequireSpeed] = useState(Boolean(initialSearch?.raceRequireSpeed));
  const [raceOrder, setRaceOrder] = useState(initialSearch?.raceOrder || "date_desc");
  const [raceLoading, setRaceLoading] = useState(false);
  const [raceError, setRaceError] = useState("");
  const [raceResults, setRaceResults] = useState([]);
  const [hasRaceSearched, setHasRaceSearched] = useState(false);

  const canSearch = useMemo(
    () => q.trim().length > 0 || gender || birthYear,
    [q, gender, birthYear]
  );
  const canSearchRaces = useMemo(
    () =>
      raceQuery.trim().length > 0 ||
      raceType.length > 0 ||
      raceSurface.length > 0 ||
      raceRequireSpeed,
    [raceQuery, raceType, raceSurface, raceRequireSpeed]
  );

  async function runSearchWithFilters(
    filters,
    { historyMode = "replace", persistHistory = true } = {}
  ) {
    const searchFilters = {
      q: (filters?.q || "").trim(),
      gender: filters?.gender || "",
      birthYear: filters?.birthYear || ""
    };
    const hasCriteria =
      searchFilters.q.length > 0 || searchFilters.gender || searchFilters.birthYear;

    if (!hasCriteria) {
      return;
    }

    if (persistHistory) {
      onPersistSearch?.(
        {
          ...searchFilters,
          raceQ: raceQuery.trim(),
          raceType,
          raceSurface,
          raceRequireSpeed,
          raceOrder
        },
        historyMode
      );
    }

    const requestId = requestRef.current + 1;
    requestRef.current = requestId;

    setLoading(true);
    setError("");
    setHasSearched(true);

    try {
      const runners = await searchRunners({
        q: searchFilters.q,
        gender: searchFilters.gender,
        birth_year: searchFilters.birthYear ? Number(searchFilters.birthYear) : undefined,
        limit: 50
      });
      if (requestRef.current === requestId) {
        setResults(runners);
      }
    } catch (fetchError) {
      if (requestRef.current === requestId) {
        setError(fetchError.message || "Ekki tókst að leita að hlaupurum.");
        setResults([]);
      }
    } finally {
      if (requestRef.current === requestId) {
        setLoading(false);
      }
    }
  }

  async function runSearch(historyMode = "replace") {
    await runSearchWithFilters(
      { q, gender, birthYear },
      { historyMode, persistHistory: true }
    );
  }

  async function onSubmit(event) {
    event.preventDefault();
    await runSearch("push");
  }

  useEffect(() => {
    if (syncingFromRouteRef.current) {
      return undefined;
    }

    if (q.trim().length < 3) {
      return undefined;
    }

    const timeoutId = setTimeout(() => {
      void runSearch("replace");
    }, 350);

    return () => clearTimeout(timeoutId);
  }, [q, gender, birthYear]);

  useEffect(() => {
    const nextQ = initialSearch?.q || "";
    const nextGender = initialSearch?.gender || "";
    const nextBirthYear = initialSearch?.birthYear || "";
    const nextRaceQ = initialSearch?.raceQ || "";
    const nextRaceType = initialSearch?.raceType || "";
    const nextRaceSurface = initialSearch?.raceSurface || "";
    const nextRaceRequireSpeed = Boolean(initialSearch?.raceRequireSpeed);
    const nextRaceOrder = initialSearch?.raceOrder || "date_desc";

    syncingFromRouteRef.current = true;
    setQ(nextQ);
    setGender(nextGender);
    setBirthYear(nextBirthYear);
    setRaceQuery(nextRaceQ);
    setRaceType(nextRaceType);
    setRaceSurface(nextRaceSurface);
    setRaceRequireSpeed(nextRaceRequireSpeed);
    setRaceOrder(nextRaceOrder);
    setError("");
    setResults([]);
    setHasSearched(false);
    setRaceError("");
    setRaceResults([]);
    setHasRaceSearched(false);

    const hasRunnerCriteria =
      nextQ.trim().length > 0 || nextGender.length > 0 || nextBirthYear.length > 0;
    const hasRaceCriteria =
      nextRaceQ.trim().length > 0 || nextRaceType || nextRaceSurface || nextRaceRequireSpeed;

    if (hasRaceCriteria && !hasRunnerCriteria) {
      setSearchMode("races");
    } else if (hasRunnerCriteria && !hasRaceCriteria) {
      setSearchMode("runners");
    }

    if (!hasRunnerCriteria && !hasRaceCriteria) {
      syncingFromRouteRef.current = false;
      return;
    }

    const tasks = [];
    if (hasRunnerCriteria) {
      tasks.push(
        runSearchWithFilters(
          { q: nextQ, gender: nextGender, birthYear: nextBirthYear },
          { historyMode: "replace", persistHistory: false }
        )
      );
    }
    if (hasRaceCriteria) {
      tasks.push(
        runRaceSearchWithQuery(nextRaceQ, {
          raceType: nextRaceType,
          raceSurface: nextRaceSurface,
          raceRequireSpeed: nextRaceRequireSpeed,
          raceOrder: nextRaceOrder,
          historyMode: "replace",
          persistHistory: false
        })
      );
    }

    void Promise.allSettled(tasks).finally(() => {
      syncingFromRouteRef.current = false;
    });
  }, [
    initialSearch?.q,
    initialSearch?.gender,
    initialSearch?.birthYear,
    initialSearch?.raceQ,
    initialSearch?.raceType,
    initialSearch?.raceSurface,
    initialSearch?.raceRequireSpeed,
    initialSearch?.raceOrder
  ]);

  async function runRaceSearchWithQuery(
    queryValue,
    {
      raceType: nextRaceType = raceType,
      raceSurface: nextRaceSurface = raceSurface,
      raceRequireSpeed: nextRaceRequireSpeed = raceRequireSpeed,
      raceOrder: nextRaceOrder = raceOrder,
      historyMode = "replace",
      persistHistory = true
    } = {}
  ) {
    const query = (queryValue || "").trim();
    if (!query && !nextRaceType && !nextRaceSurface && !nextRaceRequireSpeed) {
      return;
    }

    if (persistHistory) {
      onPersistSearch?.(
        {
          q: q.trim(),
          gender,
          birthYear,
          raceQ: query,
          raceType: nextRaceType,
          raceSurface: nextRaceSurface,
          raceRequireSpeed: nextRaceRequireSpeed,
          raceOrder: nextRaceOrder
        },
        historyMode
      );
    }

    const requestId = raceRequestRef.current + 1;
    raceRequestRef.current = requestId;

    setRaceLoading(true);
    setRaceError("");
    setHasRaceSearched(true);

    try {
      const races = await searchRaces({
        q: query || undefined,
        race_type: nextRaceType || undefined,
        surface_type: nextRaceSurface || undefined,
        require_speed_index: nextRaceRequireSpeed || undefined,
        order_by: nextRaceOrder,
        limit: 30
      });
      if (raceRequestRef.current === requestId) {
        setRaceResults(races);
      }
    } catch (loadError) {
      if (raceRequestRef.current === requestId) {
        setRaceError(loadError.message || "Ekki tókst að leita að hlaupi.");
        setRaceResults([]);
      }
    } finally {
      if (raceRequestRef.current === requestId) {
        setRaceLoading(false);
      }
    }
  }

  async function runRaceSearch(historyMode = "replace") {
    await runRaceSearchWithQuery(raceQuery, { historyMode, persistHistory: true });
  }

  async function onRaceSubmit(event) {
    event.preventDefault();
    await runRaceSearch("push");
  }

  useEffect(() => {
    if (syncingFromRouteRef.current) {
      return undefined;
    }

    const hasCriteria = raceQuery.trim().length > 0 || raceType || raceSurface || raceRequireSpeed;
    if (!hasCriteria || (raceQuery.trim().length > 0 && raceQuery.trim().length < 3)) {
      return undefined;
    }

    const timeoutId = setTimeout(() => {
      void runRaceSearch("replace");
    }, 350);

    return () => clearTimeout(timeoutId);
  }, [raceQuery, raceType, raceSurface, raceRequireSpeed, raceOrder]);

  useEffect(() => {
    let cancelled = false;

    async function loadLatestEvents() {
      setLatestEventsLoading(true);
      setLatestEventsError("");
      try {
        const events = await getLatestEvents({ limit: 24 });
        if (!cancelled) {
          setLatestEvents(events);
        }
      } catch (loadError) {
        if (!cancelled) {
          setLatestEventsError(loadError.message || "Ekki tókst að sækja nýjustu viðburði.");
          setLatestEvents([]);
        }
      } finally {
        if (!cancelled) {
          setLatestEventsLoading(false);
        }
      }
    }

    loadLatestEvents();
    return () => {
      cancelled = true;
    };
  }, []);

  const upcomingEvents = useMemo(
    () =>
      [...latestEvents]
        .filter((event) => event.is_upcoming)
        .sort((a, b) => new Date(a.date).getTime() - new Date(b.date).getTime()),
    [latestEvents]
  );

  const recentEvents = useMemo(
    () =>
      [...latestEvents]
        .filter((event) => !event.is_upcoming)
        .sort((a, b) => new Date(b.date).getTime() - new Date(a.date).getTime()),
    [latestEvents]
  );

  return (
    <div className="page page-home">
      <header className="home-header">
        <h1 className="page-h1 page-h1-hero">Finndu hlaupara og skoðaðu úrslit yfir tíma</h1>
      </header>

      <section className="card card-pad-lg home-search-card">
        <div className="seg home-search-tabs" role="tablist" aria-label="Leita að">
          {SEARCH_MODES.map((mode) => (
            <button
              key={mode.value}
              type="button"
              role="tab"
              aria-selected={searchMode === mode.value}
              className={searchMode === mode.value ? "seg-active" : ""}
              onClick={() => setSearchMode(mode.value)}
            >
              {mode.label}
            </button>
          ))}
        </div>

        {searchMode === "runners" ? (
          <>
            <form className="home-search-form" onSubmit={onSubmit}>
              <label className="field">
                Nafn
                <input
                  type="search"
                  placeholder="Prófaðu: Anna, Jón, Guðrún..."
                  value={q}
                  onChange={(event) => setQ(event.target.value)}
                />
              </label>

              <div className="field">
                Kyn
                <div className="seg seg-lg">
                  {GENDER_SEGMENTS.map((segment) => (
                    <button
                      key={segment.value || "all"}
                      type="button"
                      className={gender === segment.value ? "seg-active" : ""}
                      onClick={() => setGender(segment.value)}
                    >
                      {segment.label}
                    </button>
                  ))}
                </div>
              </div>

              <label className="field">
                Fæðingarár
                <input
                  type="number"
                  min="1900"
                  max="2026"
                  placeholder="1988"
                  value={birthYear}
                  onChange={(event) => setBirthYear(event.target.value)}
                />
              </label>

              <button className="btn-primary" type="submit" disabled={!canSearch || loading}>
                {loading ? "Leita..." : "Leita"}
              </button>
            </form>

            {error ? <p className="error">{error}</p> : null}

            {hasSearched ? (
              <div className="home-results">
                <div className="gt-head cols-runners">
                  <span>Nafn</span>
                  <span title="Fæðingarár">F.ár</span>
                  <span>Kyn</span>
                  <span className="ta-r">Hlaup</span>
                  <span />
                </div>
                {results.map((runner) => {
                  const runnerKey = runner.stable_id || runner.id;
                  return (
                    <div className="gt-row cols-runners" key={runnerKey}>
                      <button
                        className="link-button"
                        onClick={() => onSelectRunner(runnerKey)}
                        type="button"
                      >
                        {runner.name}
                      </button>
                      <span className="cell-mono-md">{runner.birth_year ?? "-"}</span>
                      <span className="cell-muted">{birtaKyn(runner.gender)}</span>
                      <span className="ta-r cell-mono-md">{runner.total_races}</span>
                      <button
                        className="link-button link-button-accent ta-r"
                        onClick={() => onSelectRunner(runnerKey)}
                        type="button"
                      >
                        Skoða →
                      </button>
                    </div>
                  );
                })}
                {!loading && results.length === 0 ? (
                  <p className="quiet">Enginn hlaupari fannst fyrir þessa leit.</p>
                ) : null}
              </div>
            ) : null}
          </>
        ) : (
          <>
            <form className="home-search-form home-search-form-race" onSubmit={onRaceSubmit}>
              <label className="field">
                Hlaup
                <input
                  type="search"
                  placeholder="Prófaðu: Reykjavíkurmaraþon, vetrarhlaup..."
                  value={raceQuery}
                  onChange={(event) => setRaceQuery(event.target.value)}
                />
              </label>

              <button
                className="btn-primary"
                type="submit"
                disabled={!canSearchRaces || raceLoading}
              >
                {raceLoading ? "Leita..." : "Leita"}
              </button>
            </form>

            {raceError ? <p className="error">{raceError}</p> : null}

            {hasRaceSearched ? (
              <div className="home-results">
                <div className="gt-head cols-latest">
                  <span>Dags.</span>
                  <span>Hlaup</span>
                  <span className="ta-r">Sigurtími</span>
                </div>
                {raceResults.map((race) => (
                  <div className="gt-row cols-latest" key={race.id}>
                    <span className="cell-date">{formatDateDayMonth(race.date)}</span>
                    <button
                      className="link-button"
                      onClick={() => onOpenRace(race.id)}
                      type="button"
                    >
                      {race.name}
                    </button>
                    {race.winning_time ? (
                      <span className="ta-r cell-mono-strong" style={{ fontSize: 15 }}>
                        {formatDuration(race.winning_time)}
                      </span>
                    ) : (
                      <span className="ta-r cell-dash">—</span>
                    )}
                  </div>
                ))}
                {!raceLoading && raceResults.length === 0 ? (
                  <p className="quiet">Engin hlaup fundust fyrir þessa leit.</p>
                ) : null}
              </div>
            ) : null}
          </>
        )}
      </section>

      <div className="home-columns">
        <section>
          <div className="section-head">
            <h2 className="section-h2">Nýjustu úrslit</h2>
            <button
              className="section-head-link"
              onClick={() => onOpenRaceList?.({ page: 1 }, "push")}
              type="button"
            >
              Öll hlaup →
            </button>
          </div>
          {latestEventsLoading ? <p className="quiet">Sæki nýjustu viðburði...</p> : null}
          {latestEventsError ? <p className="error">{latestEventsError}</p> : null}
          {!latestEventsLoading && !latestEventsError ? (
            <div className="latest-list" style={{ marginTop: 14 }}>
              {recentEvents.slice(0, 10).map((event) => (
                <div className="gt-row cols-latest" key={event.id}>
                  <span className="cell-date">{formatDateDayMonth(event.date)}</span>
                  {event.has_results && event.preview_race_id ? (
                    <button
                      className="link-button"
                      onClick={() => onOpenRace(event.preview_race_id)}
                      type="button"
                    >
                      {event.name}
                    </button>
                  ) : (
                    <span className="link-button" style={{ cursor: "default" }}>
                      {event.name}
                    </span>
                  )}
                  {event.winning_time ? (
                    <span className="ta-r cell-mono-strong" style={{ fontSize: 15 }}>
                      {formatDuration(event.winning_time)}
                    </span>
                  ) : (
                    <span className="ta-r cell-dash">—</span>
                  )}
                </div>
              ))}
              {!recentEvents.length ? (
                <p className="quiet">Engin nýleg úrslit fundust.</p>
              ) : null}
            </div>
          ) : null}
        </section>

        <aside>
          <h2 className="section-h2">Næstu viðburðir</h2>
          {!latestEventsLoading && !latestEventsError ? (
            <div className="event-card-list">
              {upcomingEvents.map((event) => (
                <article className="card-sm" key={event.id}>
                  <span className="event-card-kicker">{formatDateWithWeekday(event.date)}</span>
                  <h3 className="event-card-title">
                    {event.has_results && event.preview_race_id ? (
                      <button
                        className="link-button"
                        onClick={() => onOpenRace(event.preview_race_id)}
                        type="button"
                      >
                        {event.name}
                      </button>
                    ) : (
                      event.name
                    )}
                  </h3>
                  <p className="event-card-meta">
                    {event.race_count ?? 0} vegalengdir
                    {event.source ? ` · ${event.source}` : ""}
                  </p>
                </article>
              ))}
              {!upcomingEvents.length ? (
                <p className="quiet">Engir væntanlegir viðburðir fundust.</p>
              ) : null}
            </div>
          ) : null}
        </aside>
      </div>
    </div>
  );
}
