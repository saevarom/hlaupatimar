import { useEffect, useMemo, useState } from "react";
import { getRunnerDetail } from "../api";
import TrendChart from "./TrendChart";
import {
  buildTrends,
  formatKm,
  formatLaps,
  getPersonalBest,
  getSurfaceCategories,
  isBackyardRace,
  normalizeSurfaceType
} from "../lib/trends";
import {
  formatDateShort,
  formatDuration,
  formatSecondsToDuration
} from "../lib/time";

const DISTANCE_FILTER_ORDER = {
  "5k": 0,
  "10k": 1,
  half: 2,
  marathon: 3,
  ultra: 4,
  other: 5
};

function birtaKyn(gender) {
  if (gender === "F") {
    return "Kona";
  }
  if (gender === "M") {
    return "Karl";
  }
  return "Óþekkt";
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

function birtaMillitimaLabel(split) {
  const name = String(split?.name || "").trim() || "Millitími";
  const distance = Number(split?.distance_km);
  if (Number.isFinite(distance) && distance > 0) {
    return `${name} (${distance} km)`;
  }
  return name;
}

function SplitsCell({ splits }) {
  const items = Array.isArray(splits) ? splits : [];
  if (!items.length) {
    return <span className="cell-dash">—</span>;
  }

  return (
    <details className="splits-details">
      <summary>{items.length} millitímar</summary>
      <span className="splits-list">
        {items.map((split, index) => (
          <span key={`${split.name || "split"}-${split.distance_km || "na"}-${index}`}>
            {birtaMillitimaLabel(split)} — {formatDuration(split.time)}
          </span>
        ))}
      </span>
    </details>
  );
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

export default function RunnerPage({ runnerId, onBack, onOpenRace }) {
  const [runner, setRunner] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedSurface, setSelectedSurface] = useState(null);
  const [selectedCategory, setSelectedCategory] = useState(null);
  const [ultraOnly, setUltraOnly] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError("");
      try {
        const response = await getRunnerDetail(runnerId);
        if (!cancelled) {
          setRunner(response);
        }
      } catch (loadError) {
        if (!cancelled) {
          setError(loadError.message || "Ekki tókst að sækja upplýsingar um hlaupara.");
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
  }, [runnerId]);

  const trends = useMemo(() => {
    if (!runner?.race_history) {
      return [];
    }
    return buildTrends(runner.race_history);
  }, [runner]);

  const surfaceOptions = useMemo(() => {
    const visibleTrends = ultraOnly
      ? trends.filter((trend) => trend.category.key === "ultra")
      : trends;
    const countsBySurface = {};
    visibleTrends.forEach((trend) => {
      countsBySurface[trend.surface.key] =
        (countsBySurface[trend.surface.key] || 0) + trend.points.length;
    });

    return getSurfaceCategories()
      .filter((surface) => countsBySurface[surface.key] > 0)
      .map((surface) => ({
        ...surface,
        raceCount: countsBySurface[surface.key]
      }));
  }, [trends, ultraOnly]);

  useEffect(() => {
    if (!surfaceOptions.length) {
      setSelectedSurface(null);
      return;
    }
    setSelectedSurface((current) => {
      const exists = surfaceOptions.some((surface) => surface.key === current);
      if (exists) {
        return current;
      }
      const road = surfaceOptions.find((surface) => surface.key === "road");
      return road ? road.key : surfaceOptions[0].key;
    });
  }, [surfaceOptions]);

  const filteredTrends = useMemo(() => {
    if (!selectedSurface) {
      return [];
    }
    return trends
      .filter((trend) => trend.surface.key === selectedSurface)
      .filter((trend) => (ultraOnly ? trend.category.key === "ultra" : true))
      .sort((a, b) => {
        const aOrder = DISTANCE_FILTER_ORDER[a.category.key] ?? Number.MAX_SAFE_INTEGER;
        const bOrder = DISTANCE_FILTER_ORDER[b.category.key] ?? Number.MAX_SAFE_INTEGER;
        if (aOrder !== bOrder) {
          return aOrder - bOrder;
        }
        return a.category.label.localeCompare(b.category.label, "is");
      });
  }, [trends, selectedSurface, ultraOnly]);

  useEffect(() => {
    if (!filteredTrends.length) {
      setSelectedCategory(null);
      return;
    }
    setSelectedCategory((current) => {
      const exists = filteredTrends.some((trend) => trend.category.key === current);
      if (exists) {
        return current;
      }

      const trendWithMostResults = filteredTrends.reduce((best, trend) =>
        trend.points.length > best.points.length ? trend : best
      );
      return trendWithMostResults.category.key;
    });
  }, [filteredTrends]);

  const selectedTrend = useMemo(
    () => filteredTrends.find((trend) => trend.category.key === selectedCategory) ?? null,
    [filteredTrends, selectedCategory]
  );

  const personalBest = useMemo(
    () => getPersonalBest(selectedTrend?.points ?? []),
    [selectedTrend]
  );

  const allResults = useMemo(
    () => {
      const history = [...(runner?.race_history ?? [])];
      const filteredHistory = ultraOnly
        ? history.filter((race) => Number(race.distance_km) > 43.5)
        : history;
      return filteredHistory.sort(
        (a, b) => new Date(b.race_date).getTime() - new Date(a.race_date).getTime()
      );
    },
    [runner, ultraOnly]
  );

  const hasChipTimes = useMemo(
    () => allResults.some((race) => race.chip_time),
    [allResults]
  );

  const splitsByRaceKey = useMemo(() => {
    const map = new Map();
    (runner?.race_history ?? []).forEach((race) => {
      const fallbackKey = `${race.race_date || ""}|${race.race_name || ""}`;
      if (race.race_id !== null && race.race_id !== undefined) {
        map.set(`id:${race.race_id}`, race.splits ?? []);
      }
      if (!map.has(`fallback:${fallbackKey}`)) {
        map.set(`fallback:${fallbackKey}`, race.splits ?? []);
      }
    });
    return map;
  }, [runner]);

  const getSplitsForPoint = (point) => {
    if (point?.raceId !== null && point?.raceId !== undefined) {
      return splitsByRaceKey.get(`id:${point.raceId}`) ?? [];
    }
    return splitsByRaceKey.get(`fallback:${point?.date || ""}|${point?.raceName || ""}`) ?? [];
  };

  if (loading) {
    return (
      <div className="page">
        <p className="quiet">Hleð hlaupara...</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="page">
        <p className="error">{error}</p>
        <button className="btn-secondary" onClick={onBack} type="button" style={{ marginTop: 16 }}>
          ← Til baka í leit
        </button>
      </div>
    );
  }

  if (!runner) {
    return null;
  }

  const isPersonalBestRace = (raceId, date, name) => {
    if (!personalBest) {
      return false;
    }
    if (
      personalBest.raceId !== null &&
      personalBest.raceId !== undefined &&
      raceId !== null &&
      raceId !== undefined
    ) {
      return String(personalBest.raceId) === String(raceId);
    }
    return personalBest.date === date && personalBest.raceName === name;
  };

  const trendYears = selectedTrend
    ? [...selectedTrend.points]
        .map((point) => new Date(point.dateValue).getFullYear())
        .filter((yearValue) => Number.isFinite(yearValue))
    : [];
  const trendYearRange = trendYears.length
    ? `${Math.min(...trendYears)}–${Math.max(...trendYears)}`
    : "";

  return (
    <div className="page">
      <header className="detail-header">
        <div>
          <h1 className="page-h1">{runner.name}</h1>
          <div className="tag-row">
            <span className="tag">{birtaKyn(runner.gender)}</span>
            <span className="tag mono">
              {runner.birth_year ? `F. ${runner.birth_year}` : "Óþekkt fæðingarár"}
            </span>
            {runner.nationality ? <span className="tag">{runner.nationality}</span> : null}
          </div>
        </div>
        <div className="stat-cluster">
          <div>
            <span className="stat-num">{runner.total_races}</span>
            <span className="stat-label">Hlaup alls</span>
          </div>
          <div>
            <span className="stat-num">{filteredTrends.length}</span>
            <span className="stat-label">Vegalengdir</span>
          </div>
          <div>
            <span className="stat-num stat-num-accent">
              {personalBest ? formatSecondsToDuration(personalBest.finishSeconds) : "—"}
            </span>
            <span className="stat-label">
              Besti tími{selectedTrend ? ` · ${selectedTrend.category.label}` : ""}
            </span>
          </div>
        </div>
      </header>

      <div className="seg-row">
        <div className="seg">
          <button
            className={ultraOnly ? "" : "seg-active"}
            onClick={() => setUltraOnly(false)}
            type="button"
          >
            Öll hlaup
          </button>
          <button
            className={ultraOnly ? "seg-active" : ""}
            onClick={() => setUltraOnly(true)}
            type="button"
          >
            Aðeins ofurhlaup
          </button>
        </div>

        {surfaceOptions.length ? (
          <div className="seg">
            {surfaceOptions.map((surface) => (
              <button
                key={surface.key}
                className={surface.key === selectedSurface ? "seg-active" : ""}
                onClick={() => setSelectedSurface(surface.key)}
                type="button"
              >
                {surface.label} · {surface.raceCount}
              </button>
            ))}
          </div>
        ) : null}

        {filteredTrends.length ? (
          <div className="seg">
            {filteredTrends.map((trend) => (
              <button
                key={`${trend.surface.key}-${trend.category.key}`}
                className={trend.category.key === selectedCategory ? "seg-active" : ""}
                onClick={() => setSelectedCategory(trend.category.key)}
                type="button"
              >
                {trend.category.label} · {trend.points.length}
              </button>
            ))}
          </div>
        ) : null}
      </div>

      {selectedTrend ? (
        <section className="card trend-card">
          <div className="trend-card-head">
            <h2>
              Þróun · {selectedTrend.surface.label} · {selectedTrend.category.label}
            </h2>
            <span className="trend-card-meta">
              {selectedTrend.points.length} hlaup
              {trendYearRange ? ` · ${trendYearRange}` : ""} · miðlína og 10–90% bil
            </span>
          </div>
          <TrendChart
            points={selectedTrend.points}
            title={`Þróun · ${selectedTrend.surface.label} · ${selectedTrend.category.label}`}
          />
        </section>
      ) : (
        <p className="quiet" style={{ marginTop: 24 }}>
          Ekki tókst að búa til þróunargraf úr tiltækum vegalengd- og tímagögnum.
        </p>
      )}

      {selectedTrend ? (
        <section className="section-block">
          <h2 className="section-h2">
            Úrslit · {selectedTrend.surface.label} · {selectedTrend.category.label}
          </h2>
          <div className="card card-table">
            <div className="table-scroll">
              <div className="gt-head cols-runner-filtered">
                <span>Dagsetning</span>
                <span>Hlaup</span>
                <span className="ta-r">Tími</span>
                <span>Millitímar</span>
                <span>Staða</span>
              </div>
              {[...selectedTrend.points]
                .sort((a, b) => b.dateValue - a.dateValue)
                .slice(0, 30)
                .map((point, index) => {
                  const isPersonalBestRow = isPersonalBestRace(
                    point.raceId,
                    point.date,
                    point.raceName
                  );
                  return (
                    <div
                      className="gt-row cols-runner-filtered"
                      key={`${point.dateValue}-${point.raceName}-${index}`}
                    >
                      <span className="cell-date">{formatDateShort(point.date)}</span>
                      {point.raceId ? (
                        <button
                          className="link-button"
                          type="button"
                          onClick={() => onOpenRace(point.raceId)}
                        >
                          {point.raceName}
                        </button>
                      ) : (
                        <span className="link-button" style={{ cursor: "default" }}>
                          {point.raceName}
                        </span>
                      )}
                      <span
                        className={`ta-r ${
                          isPersonalBestRow ? "cell-mono-strong cell-accent" : "cell-mono-md"
                        }`}
                      >
                        {formatSecondsToDuration(point.finishSeconds)}
                      </span>
                      <SplitsCell splits={getSplitsForPoint(point)} />
                      <span className={statusClassName(point.status)}>
                        {birtaStodu(point.status)}
                      </span>
                    </div>
                  );
                })}
            </div>
          </div>
        </section>
      ) : null}

      <section className="section-block">
        <h2 className="section-h2">
          Öll úrslit <span className="count-badge">({allResults.length})</span>
        </h2>
        <div className="card card-table">
          <div className="table-scroll">
            <div className="gt-head cols-runner-all">
              <span>Dagsetning</span>
              <span>Hlaup</span>
              <span>Yfirborð</span>
              <span className="ta-r">Vegalengd</span>
              <span className="ta-r">Tími</span>
              {hasChipTimes ? <span className="ta-r">Flögutími</span> : <span />}
              <span>Staða</span>
            </div>
            {allResults.map((race, index) => {
              const isPersonalBestRow = isPersonalBestRace(
                race.race_id,
                race.race_date,
                race.race_name
              );
              // Backyard ultra: all but the winner are DNFs with a time worth showing.
              const finishTime =
                isBackyardRace(race.race_type) && race.laps
                  ? formatDuration(race.finish_time)
                  : birtaTimaEfLokid(race.finish_time, race.status);
              const chipTime = birtaTimaEfLokid(race.chip_time, race.status);
              return (
                <div
                  className={`gt-row cols-runner-all${isPersonalBestRow ? " row-highlight" : ""}`}
                  key={`${race.race_date}-${race.race_name}-${index}`}
                >
                  <span className="cell-date">{formatDateShort(race.race_date)}</span>
                  {race.race_id ? (
                    <button
                      className="link-button"
                      type="button"
                      onClick={() => onOpenRace(race.race_id)}
                    >
                      {race.race_name}
                    </button>
                  ) : (
                    <span className="link-button" style={{ cursor: "default" }}>
                      {race.race_name}
                    </span>
                  )}
                  <span className="cell-muted-sm">{normalizeSurfaceType(race.surface_type).label}</span>
                  {isBackyardRace(race.race_type) ? (
                    <span className="ta-r cell-mono" title={formatLaps(race.laps)}>
                      {race.laps ? formatKm(race.distance_km) : "—"}
                    </span>
                  ) : (
                    <span className="ta-r cell-mono">
                      {race.distance_km ? `${race.distance_km} km` : "—"}
                    </span>
                  )}
                  {finishTime === "-" ? (
                    <span className="ta-r cell-dash">—</span>
                  ) : (
                    <span
                      className={`ta-r ${
                        isPersonalBestRow ? "cell-mono-strong cell-accent" : "cell-mono-md"
                      }`}
                    >
                      {finishTime}
                    </span>
                  )}
                  {chipTime === "-" || !race.chip_time ? (
                    <span className="ta-r cell-dash">—</span>
                  ) : (
                    <span className="ta-r cell-mono-muted">{chipTime}</span>
                  )}
                  <span className={statusClassName(race.status)}>
                    {birtaStodu(race.status)}
                    {isPersonalBestRow ? " · PB" : ""}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      </section>
    </div>
  );
}
