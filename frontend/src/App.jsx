import { useEffect, useMemo, useState } from "react";
import SearchPage from "./components/SearchPage";
import RunnerPage from "./components/RunnerPage";
import RacePage from "./components/RacePage";
import RaceListPage from "./components/RaceListPage";

function normalizeSearchFilters(filters = {}) {
  const q = typeof filters.q === "string" ? filters.q : "";
  const gender = filters.gender === "F" || filters.gender === "M" ? filters.gender : "";
  const birthYearRaw = filters.birthYear;
  const birthYear =
    birthYearRaw === null || birthYearRaw === undefined ? "" : String(birthYearRaw).trim();
  const raceQ = typeof filters.raceQ === "string" ? filters.raceQ : "";
  const raceType = typeof filters.raceType === "string" ? filters.raceType : "";
  const raceSurface = typeof filters.raceSurface === "string" ? filters.raceSurface : "";
  const raceRequireSpeed = Boolean(filters.raceRequireSpeed);
  const raceOrderOptions = new Set([
    "date_desc",
    "date_asc",
    "winning_fastest",
    "winning_slowest",
    "speed_fastest",
    "speed_slowest"
  ]);
  const raceOrder =
    typeof filters.raceOrder === "string" && raceOrderOptions.has(filters.raceOrder)
      ? filters.raceOrder
      : "date_desc";

  return {
    q,
    gender,
    birthYear,
    raceQ,
    raceType,
    raceSurface,
    raceRequireSpeed,
    raceOrder
  };
}

function normalizeRaceBrowseFilters(filters = {}) {
  const q = typeof filters.q === "string" ? filters.q : "";
  const yearRaw = filters.year;
  const year = yearRaw === null || yearRaw === undefined ? "" : String(yearRaw).trim();
  const raceType = typeof filters.raceType === "string" ? filters.raceType : "";
  const surfaceType = typeof filters.surfaceType === "string" ? filters.surfaceType : "";
  const requireSpeedIndex = Boolean(filters.requireSpeedIndex);
  const orderOptions = new Set([
    "date_desc",
    "date_asc",
    "winning_fastest",
    "winning_slowest",
    "speed_fastest",
    "speed_slowest"
  ]);
  const order =
    typeof filters.order === "string" && orderOptions.has(filters.order)
      ? filters.order
      : "date_desc";
  const pageRaw = Number(filters.page);
  const page = Number.isFinite(pageRaw) && pageRaw > 0 ? Math.floor(pageRaw) : 1;

  return { q, year, raceType, surfaceType, requireSpeedIndex, order, page };
}

function buildSearchUrl(filters = {}) {
  const normalized = normalizeSearchFilters(filters);
  const params = new URLSearchParams();

  if (normalized.q.trim()) {
    params.set("q", normalized.q.trim());
  }
  if (normalized.gender) {
    params.set("gender", normalized.gender);
  }
  if (normalized.birthYear) {
    params.set("birthYear", normalized.birthYear);
  }
  if (normalized.raceQ.trim()) {
    params.set("raceQ", normalized.raceQ.trim());
  }
  if (normalized.raceType) {
    params.set("raceType", normalized.raceType);
  }
  if (normalized.raceSurface) {
    params.set("raceSurface", normalized.raceSurface);
  }
  if (normalized.raceRequireSpeed) {
    params.set("raceHasSpeed", "1");
  }
  if (normalized.raceOrder !== "date_desc") {
    params.set("raceOrder", normalized.raceOrder);
  }

  const query = params.toString();
  return query ? `/?${query}` : "/";
}

function buildRaceBrowseUrl(filters = {}) {
  const normalized = normalizeRaceBrowseFilters(filters);
  const params = new URLSearchParams();

  if (normalized.q.trim()) {
    params.set("q", normalized.q.trim());
  }
  if (normalized.year) {
    params.set("year", normalized.year);
  }
  if (normalized.raceType) {
    params.set("raceType", normalized.raceType);
  }
  if (normalized.surfaceType) {
    params.set("surfaceType", normalized.surfaceType);
  }
  if (normalized.requireSpeedIndex) {
    params.set("requireSpeedIndex", "1");
  }
  if (normalized.order !== "date_desc") {
    params.set("order", normalized.order);
  }
  if (normalized.page > 1) {
    params.set("page", String(normalized.page));
  }

  const query = params.toString();
  return query ? `/hlaup?${query}` : "/hlaup";
}

function parseRoute(pathname, search) {
  const params = new URLSearchParams(search);
  if (pathname === "/hlaup" || pathname === "/hlaup/") {
    return {
      page: "races",
      browse: normalizeRaceBrowseFilters({
        q: params.get("q") || "",
        year: params.get("year") || "",
        raceType: params.get("raceType") || "",
        surfaceType: params.get("surfaceType") || "",
        requireSpeedIndex: params.get("requireSpeedIndex") === "1",
        order: params.get("order") || "date_desc",
        page: params.get("page") || 1
      })
    };
  }
  if (pathname.startsWith("/runner/")) {
    const rawId = pathname.replace("/runner/", "").trim();
    return { page: "runner", runnerId: decodeURIComponent(rawId) };
  }
  if (pathname.startsWith("/hlaup/")) {
    const rawId = pathname.replace("/hlaup/", "").trim();
    return {
      page: "race",
      raceId: decodeURIComponent(rawId),
      focusedRunnerId: params.get("runner") || null
    };
  }
  return {
    page: "search",
    search: normalizeSearchFilters({
      q: params.get("q") || "",
      gender: params.get("gender") || "",
      birthYear: params.get("birthYear") || "",
      raceQ: params.get("raceQ") || "",
      raceType: params.get("raceType") || "",
      raceSurface: params.get("raceSurface") || "",
      raceRequireSpeed: params.get("raceHasSpeed") === "1",
      raceOrder: params.get("raceOrder") || "date_desc"
    })
  };
}

export default function App() {
  const [route, setRoute] = useState(() =>
    parseRoute(window.location.pathname, window.location.search)
  );

  useEffect(() => {
    const onPopState = () =>
      setRoute(parseRoute(window.location.pathname, window.location.search));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigation = useMemo(
    () => ({
      toSearch: () => {
        window.history.pushState({}, "", "/");
        setRoute({ page: "search", search: normalizeSearchFilters() });
      },
      toRaces: (browseFilters = {}, historyMode = "push") => {
        const currentRoute = parseRoute(window.location.pathname, window.location.search);
        const mergedFilters =
          currentRoute.page === "races"
            ? normalizeRaceBrowseFilters({ ...currentRoute.browse, ...browseFilters })
            : normalizeRaceBrowseFilters(browseFilters);
        const target = buildRaceBrowseUrl(mergedFilters);
        if (historyMode === "push") {
          window.history.pushState({}, "", target);
        } else {
          window.history.replaceState({}, "", target);
        }
        setRoute({ page: "races", browse: mergedFilters });
      },
      persistSearch: (searchFilters, historyMode = "replace") => {
        const currentRoute = parseRoute(window.location.pathname, window.location.search);
        const mergedFilters =
          currentRoute.page === "search"
            ? normalizeSearchFilters({ ...currentRoute.search, ...searchFilters })
            : normalizeSearchFilters(searchFilters);
        const target = buildSearchUrl(mergedFilters);
        if (historyMode === "push") {
          window.history.pushState({}, "", target);
        } else {
          window.history.replaceState({}, "", target);
        }
        setRoute({
          page: "search",
          search: mergedFilters
        });
      },
      toRunner: (runnerId) => {
        const target = `/runner/${encodeURIComponent(runnerId)}`;
        window.history.pushState({}, "", target);
        setRoute({ page: "runner", runnerId });
      },
      toRace: (raceId, focusedRunnerId) => {
        const query = focusedRunnerId
          ? `?runner=${encodeURIComponent(focusedRunnerId)}`
          : "";
        const target = `/hlaup/${encodeURIComponent(raceId)}${query}`;
        window.history.pushState({}, "", target);
        setRoute({ page: "race", raceId: String(raceId), focusedRunnerId: focusedRunnerId || null });
      }
    }),
    []
  );

  const navBack =
    route.page === "runner"
      ? { label: "← Til baka í leit", action: navigation.toSearch }
      : route.page === "race"
        ? {
            label: "← Til baka",
            action: () => {
              if (route.focusedRunnerId) {
                navigation.toRunner(route.focusedRunnerId);
                return;
              }
              navigation.toSearch();
            }
          }
        : null;

  return (
    <div className="app-shell">
      <nav className="site-nav">
        <button className="nav-brand" onClick={navigation.toSearch} type="button">
          hlaupatímar<span className="brand-dot">.</span>
        </button>
        <button
          className={`nav-link${route.page === "search" ? " nav-link-active" : ""}`}
          onClick={navigation.toSearch}
          type="button"
        >
          Leit
        </button>
        <button
          className={`nav-link${route.page === "races" ? " nav-link-active" : ""}`}
          onClick={() => navigation.toRaces({}, "push")}
          type="button"
        >
          Öll hlaup
        </button>
        {navBack ? (
          <button className="nav-back" onClick={navBack.action} type="button">
            {navBack.label}
          </button>
        ) : null}
      </nav>

      <main>
        {route.page === "search" ? (
          <SearchPage
            initialSearch={route.search}
            onPersistSearch={navigation.persistSearch}
            onOpenRace={(raceId) => navigation.toRace(raceId, null)}
            onSelectRunner={navigation.toRunner}
            onOpenRaceList={navigation.toRaces}
          />
        ) : route.page === "races" ? (
          <RaceListPage
            initialBrowse={route.browse}
            onPersistBrowse={navigation.toRaces}
            onOpenRace={(raceId) => navigation.toRace(raceId, null)}
          />
        ) : route.page === "runner" ? (
          <RunnerPage
            runnerId={route.runnerId}
            onBack={navigation.toSearch}
            onOpenRace={(raceId) => navigation.toRace(raceId, route.runnerId)}
          />
        ) : (
          <RacePage
            raceId={route.raceId}
            focusedRunnerId={route.focusedRunnerId}
            onOpenRace={(raceId) => navigation.toRace(raceId, route.focusedRunnerId)}
            onBack={() => {
              if (route.focusedRunnerId) {
                navigation.toRunner(route.focusedRunnerId);
                return;
              }
              navigation.toSearch();
            }}
            onOpenRunner={navigation.toRunner}
          />
        )}
      </main>
    </div>
  );
}
