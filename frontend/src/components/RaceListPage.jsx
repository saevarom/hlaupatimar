import { useEffect, useRef, useState } from "react";
import { browseRaces } from "../api";
import { formatDateShort, formatDuration } from "../lib/time";

const PAGE_SIZE = 50;
const ORDER_OPTIONS = [
  { value: "date_desc", label: "Nýjust fyrst" },
  { value: "date_asc", label: "Elst fyrst" },
  { value: "winning_fastest", label: "Stysti sigurtími fyrst" },
  { value: "winning_slowest", label: "Lengsti sigurtími fyrst" },
  { value: "speed_fastest", label: "Lægsti hraðastuðull fyrst" },
  { value: "speed_slowest", label: "Hæsti hraðastuðull fyrst" }
];
const RACE_TYPE_OPTIONS = [
  { value: "", label: "Allir flokkar" },
  { value: "5k", label: "5 km" },
  { value: "10k", label: "10 km" },
  { value: "half_marathon", label: "Hálft maraþon" },
  { value: "marathon", label: "Maraþon" },
  { value: "trail", label: "Utanvegahlaup" },
  { value: "ultra", label: "Ultra" },
  { value: "backyard", label: "Bakgarðshlaup" },
  { value: "other", label: "Annað" }
];
const SURFACE_OPTIONS = [
  { value: "", label: "Öll yfirborð" },
  { value: "road", label: "Gata" },
  { value: "trail", label: "Utanvega" },
  { value: "mixed", label: "Blandað" },
  { value: "unknown", label: "Óþekkt" }
];

function normalizeBrowseFilters(filters = {}) {
  const q = typeof filters.q === "string" ? filters.q : "";
  const yearRaw = filters.year;
  const year = yearRaw === null || yearRaw === undefined ? "" : String(yearRaw).trim();
  const raceType = typeof filters.raceType === "string" ? filters.raceType : "";
  const surfaceType = typeof filters.surfaceType === "string" ? filters.surfaceType : "";
  const requireSpeedIndex = Boolean(filters.requireSpeedIndex);
  const orderOptions = new Set(ORDER_OPTIONS.map((option) => option.value));
  const order =
    typeof filters.order === "string" && orderOptions.has(filters.order)
      ? filters.order
      : "date_desc";
  const pageRaw = Number(filters.page);
  const page = Number.isFinite(pageRaw) && pageRaw > 0 ? Math.floor(pageRaw) : 1;
  return { q, year, raceType, surfaceType, requireSpeedIndex, order, page };
}

export default function RaceListPage({ initialBrowse, onPersistBrowse, onOpenRace }) {
  const [query, setQuery] = useState(initialBrowse?.q || "");
  const [year, setYear] = useState(initialBrowse?.year || "");
  const [raceType, setRaceType] = useState(initialBrowse?.raceType || "");
  const [surfaceType, setSurfaceType] = useState(initialBrowse?.surfaceType || "");
  const [requireSpeedIndex, setRequireSpeedIndex] = useState(Boolean(initialBrowse?.requireSpeedIndex));
  const [order, setOrder] = useState(initialBrowse?.order || "date_desc");
  const [pageData, setPageData] = useState({
    items: [],
    total: 0,
    limit: PAGE_SIZE,
    offset: 0,
    has_next: false,
    has_previous: false
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const requestRef = useRef(0);

  useEffect(() => {
    const normalized = normalizeBrowseFilters(initialBrowse);
    setQuery(normalized.q);
    setYear(normalized.year);
    setRaceType(normalized.raceType);
    setSurfaceType(normalized.surfaceType);
    setRequireSpeedIndex(normalized.requireSpeedIndex);
    setOrder(normalized.order);

    const requestId = requestRef.current + 1;
    requestRef.current = requestId;

    async function load() {
      setLoading(true);
      setError("");
      try {
        const response = await browseRaces({
          q: normalized.q.trim() || undefined,
          year: normalized.year ? Number(normalized.year) : undefined,
          race_type: normalized.raceType || undefined,
          surface_type: normalized.surfaceType || undefined,
          require_speed_index: normalized.requireSpeedIndex || undefined,
          order_by: normalized.order,
          limit: PAGE_SIZE,
          offset: (normalized.page - 1) * PAGE_SIZE
        });
        if (requestRef.current === requestId) {
          setPageData(response);
        }
      } catch (loadError) {
        if (requestRef.current === requestId) {
          setError(loadError.message || "Ekki tókst að sækja hlaup.");
          setPageData({
            items: [],
            total: 0,
            limit: PAGE_SIZE,
            offset: 0,
            has_next: false,
            has_previous: false
          });
        }
      } finally {
        if (requestRef.current === requestId) {
          setLoading(false);
        }
      }
    }

    void load();
  }, [initialBrowse]);

  const currentPage = Math.max(1, Math.floor((pageData.offset || 0) / PAGE_SIZE) + 1);

  function updateBrowse(nextFilters, historyMode = "push") {
    onPersistBrowse?.(normalizeBrowseFilters(nextFilters), historyMode);
  }

  function onSubmit(event) {
    event.preventDefault();
    updateBrowse({ q: query, year, raceType, surfaceType, requireSpeedIndex, order, page: 1 }, "push");
  }

  function clearFilters() {
    setQuery("");
    setYear("");
    setRaceType("");
    setSurfaceType("");
    setRequireSpeedIndex(false);
    setOrder("date_desc");
    updateBrowse(
      {
        q: "",
        year: "",
        raceType: "",
        surfaceType: "",
        requireSpeedIndex: false,
        order: "date_desc",
        page: 1
      },
      "push"
    );
  }

  function goToPage(nextPage) {
    updateBrowse({ q: query, year, raceType, surfaceType, requireSpeedIndex, order, page: nextPage }, "push");
  }

  return (
    <div className="page">
      <header>
        <h1 className="page-h1">Öll hlaup í tímaröð</h1>
        <p className="page-intro">
          Hraðastuðull er reiknaður fyrir 5 km, 10 km, hálfmaraþon og maraþon á vegi/blönduðu
          yfirborði. 100 er dæmigert sambærilegt hlaup — lægra er hraðara.
        </p>
      </header>

      <section className="card browse-filter-card">
        <form className="browse-filter-form" onSubmit={onSubmit}>
          <label className="field">
            Nafn eða staður
            <input
              type="search"
              placeholder="Prófaðu: Reykjavíkurmaraþon, Mosfellsbær..."
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <label className="field">
            Ár
            <input
              type="number"
              min="1900"
              max="2100"
              placeholder="2025"
              value={year}
              onChange={(event) => setYear(event.target.value)}
            />
          </label>
          <label className="field">
            Flokkur
            <select
              value={raceType}
              onChange={(event) => {
                const nextRaceType = event.target.value;
                setRaceType(nextRaceType);
                updateBrowse(
                  {
                    q: query,
                    year,
                    raceType: nextRaceType,
                    surfaceType,
                    requireSpeedIndex,
                    order,
                    page: 1
                  },
                  "push"
                );
              }}
            >
              {RACE_TYPE_OPTIONS.map((option) => (
                <option key={option.value || "all"} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Yfirborð
            <select
              value={surfaceType}
              onChange={(event) => {
                const nextSurfaceType = event.target.value;
                setSurfaceType(nextSurfaceType);
                updateBrowse(
                  {
                    q: query,
                    year,
                    raceType,
                    surfaceType: nextSurfaceType,
                    requireSpeedIndex,
                    order,
                    page: 1
                  },
                  "push"
                );
              }}
            >
              {SURFACE_OPTIONS.map((option) => (
                <option key={option.value || "all"} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Röðun
            <select
              value={order}
              onChange={(event) => {
                const nextOrder = event.target.value;
                setOrder(nextOrder);
                updateBrowse(
                  {
                    q: query,
                    year,
                    raceType,
                    surfaceType,
                    requireSpeedIndex,
                    order: nextOrder,
                    page: 1
                  },
                  "push"
                );
              }}
            >
              {ORDER_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button className="btn-primary" type="submit" disabled={loading}>
            {loading ? "Sæki..." : "Sía"}
          </button>
          <button className="btn-secondary btn-secondary-muted" type="button" onClick={clearFilters}>
            Hreinsa
          </button>
        </form>
        <label className="check-line">
          <input
            type="checkbox"
            checked={requireSpeedIndex}
            onChange={(event) => {
              const nextRequireSpeed = event.target.checked;
              setRequireSpeedIndex(nextRequireSpeed);
              updateBrowse(
                {
                  q: query,
                  year,
                  raceType,
                  surfaceType,
                  requireSpeedIndex: nextRequireSpeed,
                  order,
                  page: 1
                },
                "push"
              );
            }}
          />
          Sleppa hlaupum án hraðastuðuls
        </label>
      </section>

      {error ? <p className="error">{error}</p> : null}

      <section className="card browse-results-card">
        <div className="table-scroll">
          <div className="gt-head cols-browse">
            <span>Dagsetning</span>
            <span className="ta-r">Sigurtími</span>
            <span className="ta-r" title="Hraðastuðull">
              Hraðast.
            </span>
            <span>Hlaup</span>
            <span className="ta-r">Vegalengd</span>
            <span>Staður</span>
          </div>
          {pageData.items.map((race) => (
            <div className="gt-row cols-browse" key={race.id}>
              <span className="cell-date">{formatDateShort(race.date)}</span>
              {race.winning_time ? (
                <span className="ta-r cell-mono-strong">{formatDuration(race.winning_time)}</span>
              ) : (
                <span className="ta-r cell-dash">—</span>
              )}
              <span className="ta-r">
                {race.speed_index !== null && race.speed_index !== undefined ? (
                  <span
                    className={`pill ${race.speed_index < 100 ? "pill-fast" : "pill-slow"}`}
                    title={
                      race.speed_delta_percentage !== null && race.speed_delta_percentage !== undefined
                        ? Math.abs(Number(race.speed_delta_percentage)) < 0.05
                          ? "Dæmigert sambærilegt hlaup"
                          : `${Math.abs(Number(race.speed_delta_percentage)).toFixed(1)}% ${
                              Number(race.speed_delta_percentage) < 0 ? "hraðara" : "hægara"
                            } en dæmigert sambærilegt hlaup`
                        : "Ekki tiltækt"
                    }
                  >
                    {Number(race.speed_index).toFixed(1)}
                  </span>
                ) : (
                  <span className="cell-dash">—</span>
                )}
              </span>
              <button className="link-button" onClick={() => onOpenRace(race.id)} type="button">
                {race.name}
              </button>
              {race.race_type === "backyard" ? (
                <span className="ta-r cell-mono" title="Hringir sigurvegara í bakgarðshlaupi">
                  {race.winning_laps ? `${race.winning_laps} hr.` : "—"}
                </span>
              ) : (
                <span className="ta-r cell-mono">
                  {race.distance_km ? `${race.distance_km} km` : "—"}
                </span>
              )}
              <span className="cell-muted">{race.location || "—"}</span>
            </div>
          ))}
        </div>
        {!loading && !pageData.items.length ? (
          <p className="quiet">Engin hlaup fundust fyrir þessa síu.</p>
        ) : null}
      </section>

      <div className="pagination-row">
        <button
          className="btn-secondary"
          type="button"
          disabled={loading || !pageData.has_previous}
          onClick={() => goToPage(Math.max(1, currentPage - 1))}
        >
          ← Fyrri síða
        </button>
        <span className="pagination-count">
          {pageData.total > 0
            ? `${pageData.offset + 1}–${Math.min(pageData.offset + pageData.limit, pageData.total)} af ${pageData.total}`
            : "0 niðurstöður"}
        </span>
        <button
          className="btn-secondary"
          type="button"
          disabled={loading || !pageData.has_next}
          onClick={() => goToPage(currentPage + 1)}
        >
          Næsta síða →
        </button>
      </div>
    </div>
  );
}
