import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  createRaceCorrectionSuggestion,
  getEventRaces,
  getRaceDetail,
  getRaceResultsTable,
  getRaceStats,
  getSeriesRaces
} from "../api";
import { formatKm, formatLaps, isBackyardRace, normalizeSurfaceType } from "../lib/trends";
import {
  formatDateFull,
  formatDuration,
  formatSecondsToDuration,
  parseDurationToSeconds
} from "../lib/time";

const DISCIPLINE_OPTIONS = [
  { value: "running", label: "Hlaup" },
  { value: "biking", label: "Hjólreiðar" },
  { value: "skiing", label: "Skíði" },
  { value: "unknown", label: "Óþekkt" }
];

const RACE_TYPE_OPTIONS = [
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
  { value: "road", label: "Götuhlaup" },
  { value: "trail", label: "Utanvegahlaup" },
  { value: "unknown", label: "Óþekkt" }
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

function birtaStodu(status) {
  const normalized = String(status ?? "").trim().toLowerCase();
  if (normalized === "finished" || normalized === "lokid") {
    return "Lokið";
  }
  if (normalized === "dnf" || normalized === "did not finish" || normalized === "didnotfinish") {
    return "Hætti";
  }
  if (normalized === "dns" || normalized === "did not start" || normalized === "didnotstart") {
    return "Mætti ekki";
  }
  if (
    normalized === "dq" ||
    normalized === "dsq" ||
    normalized === "disqualified"
  ) {
    return "Ógilt";
  }
  if (normalized === "needsconfirmation" || normalized === "needs confirmation") {
    return "Óstaðfest";
  }
  return status || "-";
}

function birtaTimaEfLokid(value, status) {
  const normalized = String(status ?? "").trim().toLowerCase();
  if (normalized && normalized !== "finished" && normalized !== "lokid") {
    return "-";
  }
  return formatDuration(value);
}

function statusClassName(status) {
  const normalized = String(status ?? "").trim().toLowerCase();
  if (normalized === "" || normalized === "finished" || normalized === "lokid") {
    return "status-finished";
  }
  if (normalized === "dnf" || normalized === "did not finish" || normalized === "didnotfinish") {
    return "status-dnf";
  }
  return "status-other";
}

function sourceLabel(race) {
  const url = race?.results_url || race?.source_url;
  if (!url) {
    return "";
  }
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

function formatPercent(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  return `${Number(value).toFixed(1)}%`;
}

function formatComparisonDelta(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "Ekki tiltækt";
  }
  const absolute = Math.abs(Number(value));
  if (absolute < 0.1) {
    return "Mjög nálægt meðaltali";
  }
  if (value < 0) {
    return `${absolute.toFixed(1)}% hraðara`;
  }
  return `${absolute.toFixed(1)}% hægara`;
}

function getComparisonTone(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "neutral";
  }
  if (Math.abs(Number(value)) < 0.1) {
    return "neutral";
  }
  return value < 0 ? "faster" : "slower";
}

function formatComparisonRank(metric, cohortRaceCount) {
  if (!metric?.rank || !cohortRaceCount) {
    return "-";
  }
  return `${metric.rank}. af ${cohortRaceCount}`;
}

function DeltaCell({ value, baseline }) {
  const valueSeconds = parseDurationToSeconds(value);
  const baselineSeconds = parseDurationToSeconds(baseline);
  if (valueSeconds === null || baselineSeconds === null) {
    return <span className="ta-r cell-dash">—</span>;
  }
  const deltaSeconds = Math.round(valueSeconds - baselineSeconds);
  if (deltaSeconds === 0) {
    return <span className="ta-r cell-mono delta-slower">0:00</span>;
  }
  const faster = deltaSeconds < 0;
  return (
    <span className={`ta-r cell-mono ${faster ? "delta-faster" : "delta-slower"}`}>
      {faster ? "−" : "+"}
      {formatSecondsToDuration(Math.abs(deltaSeconds))}
    </span>
  );
}

function barWidth(value, maxValue) {
  if (!maxValue || maxValue <= 0) {
    return "0%";
  }
  const ratio = Math.max(0, Math.min(1, Number(value) / Number(maxValue)));
  return `${(ratio * 100).toFixed(1)}%`;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function getPercentileExplanation(label) {
  const match = String(label || "").match(/^P(\d{1,2})$/i);
  if (!match) {
    return "Percentíll sem sýnir hlutfallslega stöðu innan hlaupsins.";
  }
  const percentile = Number(match[1]);
  const fasterOrEqual = Math.max(0, Math.min(100, percentile));
  const slower = 100 - fasterOrEqual;
  return `${label}: ${fasterOrEqual}% hlaupara voru jafnhraðir eða hraðari, ${slower}% voru hægari.`;
}

function formatDisciplineLabel(value) {
  return DISCIPLINE_OPTIONS.find((option) => option.value === value)?.label ?? "Óþekkt";
}

function formatRaceTypeLabel(value) {
  return RACE_TYPE_OPTIONS.find((option) => option.value === value)?.label ?? "Annað";
}

export default function RacePage({
  raceId,
  focusedRunnerId,
  onBack,
  onOpenRace,
  onOpenRunner
}) {
  const [race, setRace] = useState(null);
  const [stats, setStats] = useState(null);
  const [results, setResults] = useState([]);
  const [eventRaces, setEventRaces] = useState([]);
  const [seriesRaces, setSeriesRaces] = useState([]);
  const [comparisonScope, setComparisonScope] = useState("similar");
  const [loading, setLoading] = useState(true);
  const [statsLoading, setStatsLoading] = useState(true);
  const [resultsLoading, setResultsLoading] = useState(true);
  const [error, setError] = useState("");
  const [statsError, setStatsError] = useState("");
  const [resultsError, setResultsError] = useState("");
  const [selectedGender, setSelectedGender] = useState("");
  const [suggestionForm, setSuggestionForm] = useState({
    suggested_surface_type: "",
    suggested_distance_km: "",
    suggested_discipline: "",
    suggested_race_type: "",
    comment: "",
    submitter_name: "",
    submitter_email: ""
  });
  const [suggestionSubmitting, setSuggestionSubmitting] = useState(false);
  const [suggestionError, setSuggestionError] = useState("");
  const [suggestionSuccess, setSuggestionSuccess] = useState("");
  const [suggestionModalOpen, setSuggestionModalOpen] = useState(false);
  const resultsTableRef = useRef(null);
  const lastScrollKeyRef = useRef("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError("");
      try {
        const [raceData, eventRacesData, seriesRacesData] = await Promise.all([
          getRaceDetail(raceId),
          getEventRaces(raceId),
          getSeriesRaces(raceId)
        ]);

        if (!cancelled) {
          setRace(raceData);
          setEventRaces(eventRacesData);
          setSeriesRaces(seriesRacesData);
          if (!raceData.series_id) {
            setComparisonScope("similar");
          }
        }

      } catch (loadError) {
        if (!cancelled) {
          setError(loadError.message || "Ekki tókst að sækja hlaup og úrslit.");
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [raceId]);

  useEffect(() => {
    let cancelled = false;

    async function loadStats() {
      setStatsLoading(true);
      setStatsError("");
      setStats(null);
      try {
        const statsData = await getRaceStats(raceId, {
          gender: selectedGender || undefined,
          compareTo: comparisonScope === "series" ? "series" : undefined
        });
        if (!cancelled) {
          setStats(statsData);
        }
      } catch (statsLoadError) {
        if (!cancelled) {
          setStatsError(statsLoadError.message || "Ekki tókst að sækja tölfræði.");
        }
      } finally {
        if (!cancelled) {
          setStatsLoading(false);
        }
      }
    }

    loadStats();
    return () => {
      cancelled = true;
    };
  }, [raceId, selectedGender, comparisonScope]);

  useEffect(() => {
    setSuggestionForm({
      suggested_surface_type: "",
      suggested_distance_km: "",
      suggested_discipline: "",
      suggested_race_type: "",
      comment: "",
      submitter_name: "",
      submitter_email: ""
    });
    setSuggestionError("");
    setSuggestionSuccess("");
    setSuggestionModalOpen(false);
  }, [raceId]);

  useEffect(() => {
    if (!suggestionModalOpen) {
      return undefined;
    }

    function handleKeyDown(event) {
      if (event.key === "Escape") {
        setSuggestionModalOpen(false);
      }
    }

    document.body.classList.add("modal-open");
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.classList.remove("modal-open");
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [suggestionModalOpen]);

  useEffect(() => {
    let cancelled = false;

    async function loadResults() {
      setResultsLoading(true);
      setResultsError("");
      try {
        const pageSize = 500;
        const maxRows = 20000;
        let offset = 0;
        let allRows = [];

        while (offset < maxRows) {
          const page = await getRaceResultsTable(raceId, {
            gender: selectedGender || undefined,
            limit: pageSize,
            offset
          });

          allRows = [...allRows, ...page];

          if (cancelled || page.length < pageSize) {
            break;
          }

          offset += pageSize;
        }

        if (!cancelled) {
          setResults(allRows);
        }
      } catch (loadError) {
        if (!cancelled) {
          setResults([]);
          setResultsError(loadError.message || "Ekki tókst að sækja úrslit.");
        }
      } finally {
        if (!cancelled) {
          setResultsLoading(false);
        }
      }
    }

    loadResults();
    return () => {
      cancelled = true;
    };
  }, [raceId, selectedGender]);

  const focusedMatches = useMemo(() => {
    const focused = String(focusedRunnerId || "").trim();
    if (!focused) {
      return () => false;
    }
    return (row) =>
      focused === String(row.runner_id || "") ||
      focused === String(row.runner_stable_id || "");
  }, [focusedRunnerId]);

  const hasChipTimes = useMemo(
    () => results.some((row) => row.chip_time),
    [results]
  );

  useEffect(() => {
    const focused = String(focusedRunnerId || "").trim();
    if (!focused || loading || !results.length) {
      return;
    }

    const scrollKey = `${raceId}:${focused}`;
    if (lastScrollKeyRef.current === scrollKey) {
      return;
    }

    const table = resultsTableRef.current;
    if (!table) {
      return;
    }

    const highlightedRow = table.querySelector(".row-highlight");
    if (!highlightedRow) {
      return;
    }

    highlightedRow.scrollIntoView({ behavior: "smooth", block: "center" });
    lastScrollKeyRef.current = scrollKey;
  }, [focusedRunnerId, loading, raceId, results]);

  if (loading) {
    return (
      <div className="page">
        <p className="quiet">Hleð hlaupi...</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="page">
        <p className="error">{error}</p>
        <button className="btn-secondary" onClick={onBack} type="button" style={{ marginTop: 16 }}>
          ← Til baka
        </button>
      </div>
    );
  }

  if (!race) {
    return null;
  }

  const surface = normalizeSurfaceType(race.surface_type);
  // Backyard ultra: laps decide the ranking and the longest time wins, so
  // everything that reads times as "faster is better" is left out.
  const isBackyard = isBackyardRace(race.race_type);
  const lapStats = stats?.lap_stats ?? null;
  const formatLapCount = (value) =>
    value === null || value === undefined
      ? "—"
      : Number(value).toLocaleString("is-IS", { maximumFractionDigits: 1 });
  const subXBuckets = stats?.sub_x_buckets ?? [];
  const hasAverageRace =
    Boolean(stats?.comparison) &&
    subXBuckets.some((bucket) => bucket.average_percentage != null);
  // Bars and average markers share one scale so they can be compared directly.
  const maxSubXPercentage = subXBuckets.reduce(
    (maxValue, bucket) =>
      Math.max(
        maxValue,
        bucket.percentage ?? 0,
        hasAverageRace ? bucket.average_percentage ?? 0 : 0
      ),
    0
  );
  const genderRows = (stats?.gender_breakdown ?? []).filter((row) => (row.total ?? 0) > 0);
  const maxGenderCount = genderRows.reduce(
    (maxValue, row) => Math.max(maxValue, row.total ?? 0),
    0
  );
  const keyTimeRows = isBackyard
    ? [
        { key: "winner", label: "Flestir hringir", text: formatLapCount(lapStats?.winner) },
        { key: "average", label: "Meðaltal", text: formatLapCount(lapStats?.average) },
        { key: "p50", label: "Miðgildi", text: formatLapCount(lapStats?.median) },
        { key: "time", label: "Tími sigurvegara", value: stats?.time_stats?.winner }
      ]
    : [
        { key: "winner", label: "Besti tími", value: stats?.time_stats?.winner },
        { key: "average", label: "Meðaltími", value: stats?.time_stats?.average },
        { key: "p50", label: "Miðgildi", value: stats?.time_stats?.p50 }
      ];
  const rawPercentileMarkers = [
    { key: "p10", label: "P10", value: stats?.time_stats?.p10 },
    { key: "p25", label: "P25", value: stats?.time_stats?.p25 },
    { key: "p50", label: "P50", value: stats?.time_stats?.p50 },
    { key: "p75", label: "P75", value: stats?.time_stats?.p75 },
    { key: "p90", label: "P90", value: stats?.time_stats?.p90 }
  ];
  const percentileMarkers = rawPercentileMarkers
    .map((marker) => ({
      ...marker,
      seconds: parseDurationToSeconds(marker.value)
    }))
    .filter((marker) => marker.seconds !== null);
  const percentileMinSeconds = percentileMarkers.length
    ? Math.min(...percentileMarkers.map((marker) => marker.seconds))
    : 0;
  const percentileMaxSeconds = percentileMarkers.length
    ? Math.max(...percentileMarkers.map((marker) => marker.seconds))
    : 0;
  const percentileSpread = percentileMaxSeconds - percentileMinSeconds;
  const percentileDistribution = [...percentileMarkers]
    .sort((a, b) => a.seconds - b.seconds)
    .map((marker, index, array) => ({
      ...marker,
      position:
        percentileSpread > 0
          ? clamp(((marker.seconds - percentileMinSeconds) / percentileSpread) * 100, 8, 92)
          : (index / Math.max(1, array.length - 1)) * 100
    }));
  const percentilePosition = (key) =>
    percentileDistribution.find((marker) => marker.key === key)?.position ?? null;
  const outerBandStart = percentilePosition("p10");
  const outerBandEnd = percentilePosition("p90");
  const innerBandStart = percentilePosition("p25");
  const innerBandEnd = percentilePosition("p75");
  const overallMedian = stats?.time_stats?.p50;
  const overallAverage = stats?.time_stats?.average;
  const comparisonRows = [
    { key: "median", label: "Miðgildi", metric: stats?.comparison?.median },
    { key: "winner", label: "Sigurtími", metric: stats?.comparison?.winner }
  ];

  function updateSuggestionField(field, value) {
    setSuggestionForm((current) => ({
      ...current,
      [field]: value
    }));
  }

  async function handleSuggestionSubmit(event) {
    event.preventDefault();
    setSuggestionSubmitting(true);
    setSuggestionError("");
    setSuggestionSuccess("");

    try {
      const payload = {
        suggested_surface_type: suggestionForm.suggested_surface_type || undefined,
        suggested_distance_km:
          suggestionForm.suggested_distance_km === ""
            ? undefined
            : Number(suggestionForm.suggested_distance_km),
        suggested_discipline: suggestionForm.suggested_discipline || undefined,
        suggested_race_type: suggestionForm.suggested_race_type || undefined,
        comment: suggestionForm.comment.trim() || undefined,
        submitter_name: suggestionForm.submitter_name.trim() || undefined,
        submitter_email: suggestionForm.submitter_email.trim() || undefined
      };

      await createRaceCorrectionSuggestion(raceId, payload);
      setSuggestionSuccess("Takk. Tillagan hefur verið vistuð og bíður yfirferðar.");
      setSuggestionForm({
        suggested_surface_type: "",
        suggested_distance_km: "",
        suggested_discipline: "",
        suggested_race_type: "",
        comment: "",
        submitter_name: "",
        submitter_email: ""
      });
      setSuggestionModalOpen(false);
    } catch (submitError) {
      setSuggestionError(submitError.message || "Ekki tókst að senda tillögu.");
    } finally {
      setSuggestionSubmitting(false);
    }
  }

  const kicker = [
    formatDateFull(race.date),
    race.location,
    surface.label,
    sourceLabel(race)
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="page">
      <header className="detail-header">
        <div>
          <p className="detail-kicker">{kicker}</p>
          <h1 className="page-h1">{race.name}</h1>
        </div>
        <div className="stat-cluster">
          <div>
            <span className="stat-num">{stats?.total_results ?? results.length}</span>
            <span className="stat-label">Úrslit</span>
          </div>
          {isBackyard ? (
            <>
              <div>
                <span className="stat-num stat-num-accent">
                  {formatLapCount(lapStats?.winner ?? race.winning_laps)}
                </span>
                <span className="stat-label">Hringir sigurvegara</span>
              </div>
              <div>
                <span className="stat-num">
                  {formatDuration(stats?.time_stats?.winner ?? race.winning_time)}
                </span>
                <span className="stat-label">Tími sigurvegara</span>
              </div>
            </>
          ) : (
            <>
              <div>
                <span className="stat-num stat-num-accent">
                  {formatDuration(stats?.time_stats?.winner ?? race.winning_time)}
                </span>
                <span className="stat-label">Sigurtími</span>
              </div>
              <div>
                <span className="stat-num">{formatPercent(stats?.finish_rate)}</span>
                <span className="stat-label">Markhlutfall</span>
              </div>
            </>
          )}
        </div>
      </header>

      <div className="race-toolbar">
        <div className="seg">
          <button
            className={selectedGender === "" ? "seg-active" : ""}
            onClick={() => setSelectedGender("")}
            type="button"
          >
            Allir
          </button>
          <button
            className={selectedGender === "F" ? "seg-active" : ""}
            onClick={() => setSelectedGender("F")}
            type="button"
          >
            Konur
          </button>
          <button
            className={selectedGender === "M" ? "seg-active" : ""}
            onClick={() => setSelectedGender("M")}
            type="button"
          >
            Karlar
          </button>
        </div>
        <button
          className="btn-correction"
          type="button"
          title="Sendu inn breytingatillögu ef hlaup er rangt flokkað"
          onClick={() => setSuggestionModalOpen(true)}
        >
          Senda leiðréttingartillögu
        </button>
      </div>

      {suggestionSuccess ? <p className="success-text">{suggestionSuccess}</p> : null}

      {suggestionModalOpen && typeof document !== "undefined"
        ? createPortal(
            <div
              className="modal-backdrop"
              role="presentation"
              onClick={(event) => {
                if (event.target === event.currentTarget && !suggestionSubmitting) {
                  setSuggestionModalOpen(false);
                }
              }}
            >
              <div
                className="modal-card correction-modal"
                role="dialog"
                aria-modal="true"
                aria-labelledby="correction-modal-title"
              >
                <div className="modal-header">
                  <div>
                    <h3 id="correction-modal-title">Senda leiðréttingartillögu</h3>
                    <p className="quiet">
                      Veldu aðeins þau gildi sem ættu að breytast.
                    </p>
                  </div>
                  <button
                    className="btn-secondary"
                    type="button"
                    onClick={() => setSuggestionModalOpen(false)}
                    disabled={suggestionSubmitting}
                  >
                    Loka
                  </button>
                </div>

                <form className="correction-suggestion-form" onSubmit={handleSuggestionSubmit}>
                  <div className="correction-current-grid">
                    <div className="correction-current-item">
                      <span>Núverandi yfirborð</span>
                      <strong>{surface.label}</strong>
                    </div>
                    <div className="correction-current-item">
                      <span>Núverandi vegalengd</span>
                      <strong>
                        {isBackyard
                          ? `${formatKm(race.distance_km)} hringur`
                          : race.distance_km
                            ? `${race.distance_km} km`
                            : "-"}
                      </strong>
                    </div>
                    <div className="correction-current-item">
                      <span>Núverandi grein</span>
                      <strong>{formatDisciplineLabel(race.discipline)}</strong>
                    </div>
                    <div className="correction-current-item">
                      <span>Núverandi flokkur</span>
                      <strong>{formatRaceTypeLabel(race.race_type)}</strong>
                    </div>
                  </div>

                  <div className="correction-fields-grid">
                    <label className="field">
                      Yfirborð
                      <select
                        value={suggestionForm.suggested_surface_type}
                        onChange={(event) => updateSuggestionField("suggested_surface_type", event.target.value)}
                      >
                        <option value="">Halda óbreyttu</option>
                        {SURFACE_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="field">
                      Vegalengd (km)
                      <input
                        type="number"
                        min="0.1"
                        step="0.1"
                        inputMode="decimal"
                        value={suggestionForm.suggested_distance_km}
                        onChange={(event) => updateSuggestionField("suggested_distance_km", event.target.value)}
                        placeholder={race.distance_km ? String(race.distance_km) : "t.d. 21.1"}
                      />
                    </label>

                    <label className="field">
                      Grein
                      <select
                        value={suggestionForm.suggested_discipline}
                        onChange={(event) => updateSuggestionField("suggested_discipline", event.target.value)}
                      >
                        <option value="">Halda óbreyttu</option>
                        {DISCIPLINE_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="field">
                      Flokkur
                      <select
                        value={suggestionForm.suggested_race_type}
                        onChange={(event) => updateSuggestionField("suggested_race_type", event.target.value)}
                      >
                        <option value="">Halda óbreyttu</option>
                        {RACE_TYPE_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  <label className="field">
                    Athugasemd
                    <textarea
                      rows="4"
                      value={suggestionForm.comment}
                      onChange={(event) => updateSuggestionField("comment", event.target.value)}
                      placeholder="Hvað er rangt og hvað ætti að vera rétt?"
                    />
                  </label>

                  <div className="correction-fields-grid correction-fields-grid-contact">
                    <label className="field">
                      Nafn
                      <input
                        type="text"
                        value={suggestionForm.submitter_name}
                        onChange={(event) => updateSuggestionField("submitter_name", event.target.value)}
                        placeholder="Valfrjálst"
                      />
                    </label>

                    <label className="field">
                      Netfang
                      <input
                        type="email"
                        value={suggestionForm.submitter_email}
                        onChange={(event) => updateSuggestionField("submitter_email", event.target.value)}
                        placeholder="Valfrjálst"
                      />
                    </label>
                  </div>

                  {suggestionError ? <p className="error">{suggestionError}</p> : null}

                  <div className="correction-actions">
                    <button
                      className="btn-secondary"
                      type="button"
                      onClick={() => setSuggestionModalOpen(false)}
                      disabled={suggestionSubmitting}
                    >
                      Hætta við
                    </button>
                    <button className="btn-primary" type="submit" disabled={suggestionSubmitting}>
                      {suggestionSubmitting ? "Sendi..." : "Senda tillögu"}
                    </button>
                  </div>
                </form>
              </div>
            </div>,
            document.body
          )
        : null}

      {statsLoading ? <p className="quiet" style={{ marginTop: 24 }}>Hleð tölfræði...</p> : null}
      {statsError ? <p className="error" style={{ marginTop: 24 }}>{statsError}</p> : null}

      {stats ? (
        <>
          <div className={`stats-columns${isBackyard ? " stats-columns-single" : ""}`}>
            {isBackyard ? null : (
            <section className="card">
              <div className="comparison-head">
                <h2 className="stat-card-title">
                  {comparisonScope === "series"
                    ? "Samanburður milli ára"
                    : "Samanburður við sambærileg hlaup"}
                </h2>
                {race.series_id ? (
                  <div className="seg seg-compact">
                    <button
                      className={comparisonScope === "similar" ? "seg-active" : ""}
                      onClick={() => setComparisonScope("similar")}
                      type="button"
                    >
                      Sambærileg hlaup
                    </button>
                    <button
                      className={comparisonScope === "series" ? "seg-active" : ""}
                      onClick={() => setComparisonScope("series")}
                      type="button"
                    >
                      Önnur ár
                    </button>
                  </div>
                ) : null}
              </div>
              {stats.comparison ? (
                <>
                  <p className="stat-card-sub">
                    {stats.comparison.cohort_label}
                    {stats.comparison.gender_label ? ` · ${stats.comparison.gender_label}` : ""}
                    {" · byggt á "}
                    {stats.comparison.cohort_race_count}
                    {stats.comparison.scope === "series"
                      ? " hlaupum í sömu hlauparöð"
                      : " sambærilegum hlaupum"}
                  </p>
                  <div className="comparison-list">
                    {comparisonRows.map((row) => (
                      <div className="comparison-metric" key={row.key}>
                        <div className="comparison-metric-top">
                          <span>{row.label}</span>
                          <span
                            className={`comparison-pill comparison-pill-${getComparisonTone(
                              row.metric?.delta_from_peer_median_percentage
                            )}`}
                          >
                            {formatComparisonDelta(row.metric?.delta_from_peer_median_percentage)}
                          </span>
                        </div>
                        <div className="comparison-times">
                          <div>
                            <span className="time-num">{formatDuration(row.metric?.current)}</span>
                            <span className="time-label">Þetta hlaup</span>
                          </div>
                          <div>
                            <span className="time-num time-num-peer">
                              {formatDuration(row.metric?.peer_median)}
                            </span>
                            <span className="time-label">
                              {stats.comparison.scope === "series" ? "Dæmigert ár" : "Dæmigert hlaup"}
                            </span>
                          </div>
                        </div>
                        <p className="comparison-meta">
                          Hraðara en {formatPercent(row.metric?.faster_than_percentage)}{" "}
                          {stats.comparison.scope === "series"
                            ? "annarra ára"
                            : "sambærilegra hlaupa"}{" "}
                          · sæti{" "}
                          {formatComparisonRank(row.metric, stats.comparison.cohort_race_count)}
                        </p>
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <p className="quiet">
                  {comparisonScope === "series"
                    ? "Ekki næg gögn frá öðrum árum til að bera hlaupið saman enn."
                    : "Ekki næg sambærileg gögn til að bera hlaupið saman enn."}
                </p>
              )}
            </section>
            )}

            <section className="card">
              <h2 className="stat-card-title">
                {isBackyard ? "Dreifing hringja" : "Tímadreifing hlaupara"}
              </h2>
              <p className="stat-card-sub">
                {isBackyard
                  ? `${lapStats?.runners ?? 0} luku a.m.k. einum hring · hringurinn er ${formatKm(
                      lapStats?.lap_km ?? race.distance_km
                    )}`
                  : `${stats.finished} luku · DNF ${stats.dnf} · DNS ${stats.dns} · DQ ${stats.dq}`}
              </p>
              {hasAverageRace ? (
                <p className="dist-legend">
                  <span className="dist-legend-item">
                    <span className="dist-legend-swatch" />
                    Þetta hlaup
                  </span>
                  <span className="dist-legend-item">
                    <span className="dist-legend-marker" />
                    {stats.comparison.scope === "series"
                      ? `Meðaltal annarra ára (${stats.comparison.cohort_race_count - 1} hlaup)`
                      : `Meðalhlaup · ${stats.comparison.cohort_label} (${
                          stats.comparison.cohort_race_count - 1
                        } hlaup)`}
                  </span>
                </p>
              ) : null}
              <div className="dist-bars">
                {subXBuckets.map((bucket) => (
                  <div key={bucket.label}>
                    <div className="dist-bar-meta">
                      <span>{bucket.label}</span>
                      <span className="dist-bar-values">
                        <strong>
                          {bucket.count} · {formatPercent(bucket.percentage)}
                        </strong>
                        {hasAverageRace && bucket.average_percentage != null ? (
                          <span className="dist-bar-average">
                            meðaltal {formatPercent(bucket.average_percentage)}
                          </span>
                        ) : null}
                      </span>
                    </div>
                    <div className="bar-row">
                      <div className="bar-track">
                        <div
                          className="bar-fill"
                          style={{ width: barWidth(bucket.percentage, maxSubXPercentage) }}
                        />
                      </div>
                      {hasAverageRace && bucket.average_percentage != null ? (
                        <span
                          className="bar-average-marker"
                          style={{
                            left: barWidth(bucket.average_percentage, maxSubXPercentage)
                          }}
                          title={`Meðalhlaup: ${formatPercent(bucket.average_percentage)}`}
                        />
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
              <div className="dist-extras">
                <div>
                  <h3>Kynjaskipting</h3>
                  <div className="mini-bars">
                    {genderRows.map((row) => (
                      <div key={row.code}>
                        <div className="mini-bar-meta">
                          <span>{row.label}</span>
                          <strong>
                            {row.total} ·{" "}
                            {formatPercent(
                              stats.total_results ? (row.total / stats.total_results) * 100 : 0
                            )}
                          </strong>
                        </div>
                        <div className="bar-track-mini">
                          <div
                            className="bar-fill-mini"
                            style={{ width: barWidth(row.total, maxGenderCount) }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
                <div>
                  <h3>{isBackyard ? "Hringir" : "Lykiltímar"}</h3>
                  <div className="key-times">
                    {keyTimeRows.map((item) => (
                      <Fragment key={item.key}>
                        <span>{item.label}</span>
                        <strong>{item.text ?? formatDuration(item.value)}</strong>
                      </Fragment>
                    ))}
                  </div>
                </div>
              </div>
            </section>
          </div>

          {percentileDistribution.length && !isBackyard ? (
            <section className="card percentile-card">
              <div className="section-head">
                <h2 className="stat-card-title">Dreifing lokatíma · P10–P90</h2>
                <span className="percentile-card-hint">Hraðari ← → Hægari</span>
              </div>
              <div className="ptl-track">
                {outerBandStart !== null && outerBandEnd !== null ? (
                  <div
                    className="ptl-band-outer"
                    style={{
                      left: `${outerBandStart.toFixed(1)}%`,
                      width: `${Math.max(0, outerBandEnd - outerBandStart).toFixed(1)}%`
                    }}
                  />
                ) : null}
                {innerBandStart !== null && innerBandEnd !== null ? (
                  <div
                    className="ptl-band-inner"
                    style={{
                      left: `${innerBandStart.toFixed(1)}%`,
                      width: `${Math.max(0, innerBandEnd - innerBandStart).toFixed(1)}%`
                    }}
                  />
                ) : null}
                {percentileDistribution.map((marker) => (
                  <div
                    key={marker.key}
                    className={`ptl-tick${marker.key === "p50" ? " ptl-tick-median" : ""}`}
                    style={{ left: `${marker.position.toFixed(1)}%` }}
                    title={`${marker.label}: ${formatDuration(marker.value)}`}
                  />
                ))}
              </div>
              <div className="ptl-labels">
                {percentileDistribution.map((marker) => (
                  <div
                    className="ptl-label"
                    key={`label-${marker.key}`}
                    style={{ left: `${marker.position.toFixed(1)}%` }}
                    title={getPercentileExplanation(marker.label)}
                  >
                    <span>{marker.label}</span>
                    <strong>{formatDuration(marker.value)}</strong>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {isBackyard ? null : (
          <div className="stats-columns">
            <section className="card card-table">
              <div className="gt-head cols-age">
                <span>Aldurshópur</span>
                <span className="ta-r">Alls</span>
                <span className="ta-r">Miðgildi</span>
                <span className="ta-r">Δ Miðgildi</span>
              </div>
              {stats.age_breakdown?.map((row) => (
                <div className="gt-row gt-row-tight cols-age" key={row.label}>
                  <span>{row.label}</span>
                  <span className="ta-r cell-mono">{row.total}</span>
                  <span className="ta-r cell-mono">{formatDuration(row.median_time)}</span>
                  <DeltaCell value={row.median_time} baseline={overallMedian} />
                </div>
              ))}
            </section>

            <section className="card card-table">
              <div className="gt-head cols-clubs">
                <span>Félag</span>
                <span className="ta-r">Hlauparar</span>
                <span className="ta-r">Miðgildi</span>
                <span className="ta-r">Δ Miðgildi</span>
              </div>
              {stats.club_leaderboard?.length ? (
                stats.club_leaderboard.map((row) => (
                  <div className="gt-row gt-row-tight cols-clubs" key={row.club}>
                    <span>{row.club}</span>
                    <span className="ta-r cell-mono">{row.finishers}</span>
                    <span className="ta-r cell-mono">{formatDuration(row.median_time)}</span>
                    <DeltaCell value={row.median_time} baseline={overallMedian} />
                  </div>
                ))
              ) : (
                <p className="quiet">Engin félagagögn</p>
              )}
            </section>
          </div>
          )}
        </>
      ) : null}

      <section className="section-block">
        <div className="section-head">
          <h2 className="section-h2">
            Úrslit{" "}
            <span className="count-badge">({stats?.total_results ?? results.length})</span>
          </h2>
          {eventRaces.length || seriesRaces.length ? (
            <div className="section-head-links">
              {seriesRaces.length ? (
                <span className="cell-muted-sm">
                  Önnur ár:{" "}
                  {seriesRaces.map((seriesRace, index) => (
                    <Fragment key={seriesRace.id}>
                      {index > 0 ? " · " : null}
                      <button
                        className="link-button link-button-accent"
                        type="button"
                        title={seriesRace.name}
                        onClick={() => onOpenRace(seriesRace.id)}
                      >
                        {String(seriesRace.date).slice(0, 4)}
                      </button>
                    </Fragment>
                  ))}
                </span>
              ) : null}
              {eventRaces.length ? (
                <span className="cell-muted-sm">
                  Sama viðburði:{" "}
                  {eventRaces.map((eventRace, index) => (
                    <Fragment key={eventRace.id}>
                      {index > 0 ? " · " : null}
                      <button
                        className="link-button link-button-accent"
                        type="button"
                        onClick={() => onOpenRace(eventRace.id)}
                      >
                        {eventRace.name}
                      </button>
                    </Fragment>
                  ))}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="card card-table" ref={resultsTableRef}>
          {resultsLoading ? <p className="quiet">Hleð úrslit...</p> : null}
          {resultsError ? <p className="error">{resultsError}</p> : null}
          <div className="table-scroll">
            <div className="gt-head cols-race-results">
              <span className="ta-r">Sæti</span>
              <span>Hlaupari</span>
              <span>Kyn</span>
              <span className="ta-r">F.ár</span>
              <span>Félag</span>
              <span className="ta-r">Tími</span>
              <span className="ta-r">{isBackyard ? "Hringir" : "Flögutími"}</span>
              <span className="ta-r">{isBackyard ? "Vegalengd" : "Á eftir"}</span>
              <span>Staða</span>
            </div>
            {results.map((row) => {
              const rowIsFocused = focusedMatches(row);
              const runnerKey = row.runner_stable_id || row.runner_id;
              // Backyard ultra: all but the winner are DNFs with a time worth showing.
              const finishTime =
                isBackyard && row.laps
                  ? formatDuration(row.finish_time)
                  : birtaTimaEfLokid(row.finish_time, row.status);
              const chipTime = birtaTimaEfLokid(row.chip_time, row.status);
              const timeBehind = birtaTimaEfLokid(row.time_behind, row.status);
              return (
                <div
                  className={`gt-row gt-row-tight cols-race-results${
                    rowIsFocused ? " row-highlight" : ""
                  }`}
                  key={row.id}
                >
                  {row.position === null || row.position === undefined ? (
                    <span className="ta-r cell-dash">—</span>
                  ) : (
                    <span
                      className={`ta-r cell-mono${
                        row.position === 1 || rowIsFocused ? " cell-mono-strong" : ""
                      }`}
                      style={row.position === 1 || rowIsFocused ? { fontSize: 13 } : undefined}
                    >
                      {row.position}
                    </span>
                  )}
                  {runnerKey ? (
                    <button
                      className={`link-button${rowIsFocused ? " cell-accent" : ""}`}
                      style={rowIsFocused ? { fontWeight: 700 } : undefined}
                      type="button"
                      onClick={() => onOpenRunner(runnerKey)}
                    >
                      {row.runner_name}
                    </button>
                  ) : (
                    <span className="link-button" style={{ cursor: "default" }}>
                      {row.runner_name}
                    </span>
                  )}
                  <span className="cell-muted-sm">{birtaKyn(row.gender)}</span>
                  <span className="ta-r cell-mono">{row.birth_year ?? "—"}</span>
                  {row.club ? (
                    <span className="cell-muted-sm">{row.club}</span>
                  ) : (
                    <span className="cell-dash">—</span>
                  )}
                  {finishTime === "-" ? (
                    <span className="ta-r cell-dash">—</span>
                  ) : (
                    <span
                      className={`ta-r cell-mono${
                        row.position === 1 || rowIsFocused ? " cell-mono-strong" : ""
                      }`}
                      style={{ fontSize: 13 }}
                    >
                      {finishTime}
                    </span>
                  )}
                  {isBackyard ? (
                    <>
                      {row.laps === null || row.laps === undefined ? (
                        <span className="ta-r cell-dash">—</span>
                      ) : (
                        <span
                          className={`ta-r cell-mono${
                            row.position === 1 || rowIsFocused ? " cell-mono-strong" : ""
                          }`}
                          style={{ fontSize: 13 }}
                          title={formatLaps(row.laps)}
                        >
                          {row.laps}
                        </span>
                      )}
                      {row.distance_km ? (
                        <span className="ta-r cell-mono-muted">{formatKm(row.distance_km)}</span>
                      ) : (
                        <span className="ta-r cell-dash">—</span>
                      )}
                    </>
                  ) : (
                    <>
                      {chipTime === "-" || !row.chip_time ? (
                        <span className="ta-r cell-dash">—</span>
                      ) : (
                        <span className="ta-r cell-mono-muted">{chipTime}</span>
                      )}
                      {timeBehind === "-" ? (
                        <span className="ta-r cell-dash">—</span>
                      ) : (
                        <span className="ta-r cell-mono-muted">{timeBehind}</span>
                      )}
                    </>
                  )}
                  <span className={statusClassName(row.status)}>{birtaStodu(row.status)}</span>
                </div>
              );
            })}
          </div>
        </div>
      </section>
    </div>
  );
}
