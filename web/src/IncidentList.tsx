import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  createIncident,
  currentCaller,
  incidentCounts,
  listIncidents,
  type CaseStatus,
  type Incident,
  type IncidentPage,
  type Severity,
} from "./api";
import { elapsed, formatWhen, SEVERITY_LABEL, STATUS_LABEL } from "./format";

const SAMPLE = {
  title: "Checkout errors after the payments deploy",
  service: "checkout-api",
  severity: "sev1" as Severity,
  summary:
    "HTTP 500s on POST /checkout climbed after payments-api 1.42.0 deployed at 14:02 UTC. Catalog still looks healthy. No database failover was announced.",
  started_at: "2026-09-22T14:02:00Z",
};

const FILTERS: Array<CaseStatus | "all"> = ["all", "open", "investigating", "mitigated", "resolved"];

function selectedStatus(value: string | null): CaseStatus | "all" {
  if (value && FILTERS.includes(value as CaseStatus | "all") && value !== "all") {
    return value as CaseStatus;
  }
  return "all";
}

function who(name: string, subject: string): string {
  return name || subject;
}

function pageCursor(page: IncidentPage): { at: string; id: string } | null {
  if (page.next_before && page.next_before_id) {
    return { at: page.next_before, id: page.next_before_id };
  }
  return null;
}

function lastActor(item: Incident): string {
  if (item.status === "resolved") {
    const name = who(item.resolved_by_name, item.resolved_by);
    return name ? `Resolved by ${name}` : "";
  }
  if (item.status === "mitigated") {
    const name = who(item.mitigated_by_name, item.mitigated_by);
    return name ? `Mitigated by ${name}` : "";
  }
  const name = who(item.opened_by_name, item.opened_by);
  return name ? `Opened by ${name}` : "";
}

export function IncidentList() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const filter = selectedStatus(params.get("status"));
  const [cases, setCases] = useState<Incident[]>([]);
  const [next, setNext] = useState<{ at: string; id: string } | null>(null);
  const [counts, setCounts] = useState<Record<CaseStatus | "all", number> | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const request = useRef(0);
  const [now, setNow] = useState(() => Date.now());
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState("");
  const [service, setService] = useState("");
  const [related, setRelated] = useState("");
  const [summary, setSummary] = useState("");
  const [severity, setSeverity] = useState<Severity>("sev2");
  const [startedAt, setStartedAt] = useState("");
  const [dependencies, setDependencies] = useState<Record<string, string[]>>({});

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    currentCaller()
      .then((caller) => setDependencies(caller.dependencies || {}))
      .catch(() => setDependencies({}));
  }, []);

  useEffect(() => {
    const ticket = ++request.current;
    setLoading(true);
    setLoadingOlder(false);
    setListError(null);
    Promise.all([listIncidents(filter === "all" ? undefined : filter), incidentCounts()])
      .then(([page, totals]) => {
        if (request.current !== ticket) {
          return;
        }
        setCases(page.cases);
        setNext(pageCursor(page));
        setCounts(totals);
        setListError(null);
      })
      .catch((err: unknown) => {
        if (request.current !== ticket) {
          return;
        }
        setCases([]);
        setNext(null);
        setListError(err instanceof Error ? err.message : "Could not load cases.");
      })
      .finally(() => {
        if (request.current === ticket) {
          setLoading(false);
        }
      });
  }, [filter]);

  async function loadOlder() {
    if (!next || loadingOlder) {
      return;
    }
    const ticket = request.current;
    const cursor = next;
    const status = filter === "all" ? undefined : filter;
    setLoadingOlder(true);
    setListError(null);
    try {
      const page = await listIncidents(status, cursor);
      if (request.current !== ticket) {
        return;
      }
      setCases((current) => [...current, ...page.cases]);
      setNext(pageCursor(page));
    } catch (err: unknown) {
      if (request.current !== ticket) {
        return;
      }
      setListError(err instanceof Error ? err.message : "Could not load older cases.");
    } finally {
      if (request.current === ticket) {
        setLoadingOlder(false);
      }
    }
  }

  function chooseFilter(next: CaseStatus | "all") {
    const updated = new URLSearchParams(params);
    if (next === "all") {
      updated.delete("status");
    } else {
      updated.set("status", next);
    }
    setParams(updated);
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setFormError(null);
    try {
      const relatedServices = related
        .split(",")
        .map((item) => item.trim())
        .filter((item) => item.length > 0);
      const created = await createIncident({
        title,
        service,
        summary,
        severity,
        started_at: startedAt.trim() || undefined,
        related_services: relatedServices,
      });
      navigate(`/incidents/${created.id}`);
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : "Could not open the case.");
      setSaving(false);
    }
  }

  function suggestRelated(owner: string) {
    const names = dependencies[owner] || [];
    if (names.length) {
      setRelated(names.join(", "));
    }
  }

  function useSample() {
    setTitle(SAMPLE.title);
    setService(SAMPLE.service);
    setRelated((dependencies[SAMPLE.service] || ["payments-api"]).join(", "));
    setSummary(SAMPLE.summary);
    setSeverity(SAMPLE.severity);
    setStartedAt(SAMPLE.started_at);
  }

  const empty =
    filter === "all"
      ? "No cases yet. Open one from the form, or start from the checkout sample."
      : `No ${STATUS_LABEL[filter].toLowerCase()} cases.`;

  return (
    <main className="desk">
      <section className="panel intake-panel">
        <h1>Open a case</h1>
        <form onSubmit={onSubmit} className="intake">
          <label>
            Title
            <input value={title} onChange={(event) => setTitle(event.target.value)} required />
          </label>
          <div className="field-row">
            <label>
              Service
              <input
                value={service}
                onChange={(event) => {
                  const next = event.target.value;
                  setService(next);
                  suggestRelated(next.trim());
                }}
                required
              />
            </label>
            <label>
              Severity
              <select value={severity} onChange={(event) => setSeverity(event.target.value as Severity)}>
                {(Object.keys(SEVERITY_LABEL) as Severity[]).map((level) => (
                  <option key={level} value={level}>
                    {SEVERITY_LABEL[level]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            Related services
            <input
              value={related}
              onChange={(event) => setRelated(event.target.value)}
              placeholder="payments-api, vault"
            />
          </label>
          <label>
            Started (UTC)
            <input
              value={startedAt}
              onChange={(event) => setStartedAt(event.target.value)}
              placeholder="2026-09-22T14:02:00Z"
            />
          </label>
          <label>
            What happened
            <textarea value={summary} onChange={(event) => setSummary(event.target.value)} required rows={5} />
          </label>
          <div className="actions">
            <button type="submit" disabled={saving}>
              {saving ? "Opening" : "Open case"}
            </button>
            <button type="button" className="quiet-button" onClick={useSample}>
              Use the checkout sample
            </button>
          </div>
        </form>
        {formError ? (
          <p className="problem" role="alert">
            {formError}
          </p>
        ) : null}
      </section>
      <section className="panel" aria-busy={loading}>
        <div className="board-head">
          <h2>Cases</h2>
          <div className="filters" role="group" aria-label="Case status">
            {FILTERS.map((item) => (
              <button
                key={item}
                type="button"
                aria-pressed={filter === item}
                className="filter"
                onClick={() => chooseFilter(item)}
              >
                {item === "all" ? "All" : STATUS_LABEL[item]}
                {counts ? <span className="count">{counts[item]}</span> : null}
              </button>
            ))}
          </div>
        </div>
        {loading ? <p className="quiet board-note">Loading cases.</p> : null}
        {!loading && listError && cases.length === 0 ? (
          <p className="problem board-note" role="alert">
            {listError}
          </p>
        ) : null}
        {!loading && !listError && cases.length === 0 ? <p className="quiet board-note">{empty}</p> : null}
        {!loading && cases.length > 0 ? (
          <ul className="case-list">
            {cases.map((item) => {
              const actor = lastActor(item);
              const live = item.status === "open" || item.status === "investigating";
              return (
                <li key={item.id}>
                  <Link to={`/incidents/${item.id}`} className="case-row">
                    <span className={`rail ${item.severity} ${live ? "live" : ""}`} aria-hidden="true" />
                    <span className="case-main">
                      <span className="case-topline">
                        <span className="case-title">{item.title}</span>
                        <span className={`chip ${item.status}`}>{STATUS_LABEL[item.status]}</span>
                      </span>
                      <span className="case-meta">
                        <span className={`chip ${item.severity}`}>{SEVERITY_LABEL[item.severity]}</span>
                        <span className="meta-service">{item.service}</span>
                        <span>{formatWhen(item.started_at)}</span>
                        <span>{elapsed(item.started_at, now)}</span>
                        {actor ? <span>{actor}</span> : null}
                      </span>
                      {item.summary ? <span className="case-summary">{item.summary}</span> : null}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        ) : null}
        {!loading && listError && cases.length > 0 ? (
          <p className="problem board-note" role="alert">
            {listError}
          </p>
        ) : null}
        {!loading && next ? (
          <div className="older">
            <button type="button" className="quiet-button" onClick={loadOlder} disabled={loadingOlder}>
              {loadingOlder ? "Loading older cases" : "Older cases"}
            </button>
          </div>
        ) : null}
      </section>
    </main>
  );
}

