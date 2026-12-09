import { createContext, useContext, useEffect, useState, type FormEvent } from "react";
import { Link, NavLink, Outlet, useParams } from "react-router-dom";
import {
  addNote,
  exportReport,
  getIncident,
  investigate,
  updateIncident,
  type CaseStatus,
  type EvidenceKind,
  type Hypothesis,
  type IncidentDetail,
  type Run,
} from "./api";
import { elapsed, formatWhen, timeTaken, SEVERITY_LABEL, STATUS_LABEL } from "./format";

function who(name: string, subject: string): string {
  return name || subject;
}

const NOTE_KINDS: { value: EvidenceKind; label: string }[] = [
  { value: "symptom", label: "Symptom" },
  { value: "log", label: "Log line" },
  { value: "timeline", label: "Timeline" },
  { value: "change", label: "Change" },
  { value: "hypothesis", label: "Hypothesis" },
];

const CONFIDENCE_LABEL = {
  low: "Low",
  medium: "Medium",
  high: "High",
} as const;

function readable(text: string): string {
  return text.replace(/confirmed root cause/gi, "hypothesis").replace(/root cause/gi, "hypothesis");
}

const KIND_LABEL: Record<EvidenceKind, string> = {
  symptom: "Symptom",
  log: "Log line",
  timeline: "Timeline",
  change: "Change",
  hypothesis: "Hypothesis",
};

type CaseState = {
  id: string;
  detail: IncidentDetail;
  now: number;
  busy: boolean;
  error: string | null;
  note: string;
  kind: EvidenceKind;
  setNote: (value: string) => void;
  setKind: (value: EvidenceKind) => void;
  running: boolean;
  onExport: () => void;
  onInvestigate: () => void;
  mark: (status: CaseStatus) => void;
  onNote: (event: FormEvent) => void;
};

const CaseData = createContext<CaseState | null>(null);

function useCase(): CaseState {
  const value = useContext(CaseData);
  if (!value) {
    throw new Error("Case screens render inside the case frame.");
  }
  return value;
}

export function CaseFrame() {
  const { id = "" } = useParams();
  const [detail, setDetail] = useState<IncidentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [kind, setKind] = useState<EvidenceKind>("log");
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let gone = false;
    getIncident(id)
      .then((next) => {
        if (!gone) {
          setDetail(next);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (!gone) {
          setError(err instanceof Error ? err.message : "Could not load this case.");
        }
      });
    return () => {
      gone = true;
    };
  }, [id]);

  useEffect(() => {
    const active = detail?.runs.some((run) => run.status === "queued" || run.status === "running");
    if (!active) {
      return;
    }
    const timer = window.setTimeout(() => {
      getIncident(id)
        .then((next) => setDetail(next))
        .catch(() => undefined);
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [id, detail]);

  if (!detail && !error) {
    return (
      <main className="sheet sheet-loading">
        <p className="quiet">Loading the case.</p>
      </main>
    );
  }

  if (!detail) {
    return (
      <main className="sheet">
        <p className="back">
          <Link to="/">All cases</Link>
        </p>
        <p className="problem" role="alert">
          {error}
        </p>
      </main>
    );
  }

  const running = detail.runs.some((run) => run.status === "queued" || run.status === "running");

  async function refresh() {
    setDetail(await getIncident(id));
  }

  async function onExport() {
    setBusy(true);
    setError(null);
    try {
      const text = await exportReport(id);
      const blob = new Blob([text], { type: "text/markdown" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${detail?.service ?? "case"}.md`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not export this case.");
    } finally {
      setBusy(false);
    }
  }

  async function onInvestigate() {
    setBusy(true);
    setError(null);
    try {
      await investigate(id);
      await refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not start the investigation.");
    } finally {
      setBusy(false);
    }
  }

  async function mark(status: CaseStatus) {
    setBusy(true);
    setError(null);
    try {
      await updateIncident(id, { status });
      await refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not update the case.");
    } finally {
      setBusy(false);
    }
  }

  async function onNote(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setDetail(await addNote(id, kind, note));
      setNote("");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not add the note.");
    } finally {
      setBusy(false);
    }
  }

  const live = detail.status === "open" || detail.status === "investigating";
  const age = elapsed(detail.started_at, now);
  const opener = who(detail.opened_by_name, detail.opened_by);
  const mitigator = who(detail.mitigated_by_name, detail.mitigated_by);
  const resolver = who(detail.resolved_by_name, detail.resolved_by);
  const firstNote = [...detail.runs].reverse().find((run) => run.status === "completed");
  const noteTime = firstNote ? timeTaken(firstNote.started_at, firstNote.finished_at) : "";

  return (
    <main className="sheet">
      <p className="back">
        <Link to="/">All cases</Link>
      </p>
      <header className="case-head">
        <span className={`rail ${detail.severity} ${live ? "live" : ""}`} aria-hidden="true" />
        <div className="head-copy">
          <h1>{detail.title}</h1>
          <p className="service">{detail.service}</p>
          {detail.related_services.length > 0 ? (
            <p className="service">Also {detail.related_services.join(", ")}</p>
          ) : null}
          <p className="head-status">
            <span className={`chip ${detail.severity}`}>{SEVERITY_LABEL[detail.severity]}</span>
            <span className={`chip ${detail.status}`}>{STATUS_LABEL[detail.status]}</span>
          </p>
        </div>
      </header>
      <dl className="facts">
        <div>
          <dt>Started</dt>
          <dd>{formatWhen(detail.started_at)}</dd>
        </div>
        {age ? (
          <div>
            <dt>Age</dt>
            <dd>{age}</dd>
          </div>
        ) : null}
        {opener ? (
          <div>
            <dt>Opened by</dt>
            <dd>{opener}</dd>
          </div>
        ) : null}
        {mitigator ? (
          <div>
            <dt>Mitigated by</dt>
            <dd>
              {mitigator}
              {detail.mitigated_at ? <span className="fact-when">{formatWhen(detail.mitigated_at)}</span> : null}
            </dd>
          </div>
        ) : null}
        {resolver ? (
          <div>
            <dt>Resolved by</dt>
            <dd>
              {resolver}
              {detail.resolved_at ? <span className="fact-when">{formatWhen(detail.resolved_at)}</span> : null}
            </dd>
          </div>
        ) : null}
        {noteTime ? (
          <div>
            <dt>Time to a note</dt>
            <dd>{noteTime}</dd>
          </div>
        ) : null}
      </dl>
      <p className="summary">{detail.summary}</p>
      <nav className="screens" aria-label="Case">
        <NavLink end to={`/incidents/${id}`}>
          Overview
        </NavLink>
        <NavLink to={`/incidents/${id}/steps`}>Steps</NavLink>
        <NavLink to={`/incidents/${id}/evidence`}>Evidence</NavLink>
      </nav>
      {error ? (
        <p className="problem" role="alert">
          {error}
        </p>
      ) : null}
      <CaseData.Provider
        value={{
          id,
          detail,
          now,
          busy,
          error,
          note,
          kind,
          setNote,
          setKind,
          running,
          onExport,
          onInvestigate,
          mark,
          onNote,
        }}
      >
        <Outlet />
      </CaseData.Provider>
    </main>
  );
}

export function CaseOverview() {
  const { detail, now, busy, note, kind, setNote, setKind, running, onExport, onInvestigate, mark, onNote } = useCase();
  const firstNote = [...detail.runs].reverse().find((run) => run.status === "completed");
  const noteTime = firstNote ? timeTaken(firstNote.started_at, firstNote.finished_at) : "";
  const earlier = detail.runs.slice(1).filter((run) => run.report || run.error);
  return (
    <>
      <section className="brief">
        <h2>Incident note</h2>
        {detail.runs.length === 0 ? (
          <p className="quiet">No investigation yet. Investigate to write the note.</p>
        ) : (
          <RunRecord run={detail.runs[0]} now={now} showTaken={!noteTime} />
        )}
      </section>
      <div className="actions">
        <button type="button" onClick={onInvestigate} disabled={busy || running || detail.status === "resolved"}>
          {running ? "Investigation running" : "Investigate"}
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => mark("mitigated")}
          disabled={busy || detail.status === "mitigated" || detail.status === "resolved"}
        >
          Mark mitigated
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => mark("resolved")}
          disabled={busy || detail.status === "resolved"}
        >
          Mark resolved
        </button>
        <button type="button" className="secondary" onClick={onExport} disabled={busy}>
          Export Markdown
        </button>
      </div>
      {detail.gap ? (
        <section className="screen">
          <h2>Gap</h2>
          <p className="report">{readable(detail.gap)}</p>
        </section>
      ) : null}
      <Hypotheses detail={detail} />
      <Approvals detail={detail} />
      {earlier.length > 0 ? (
        <section className="screen">
          <h2>Earlier notes</h2>
          {earlier.map((run) => (
            <RunRecord key={run.id} run={run} now={now} />
          ))}
        </section>
      ) : null}
      {detail.status_changes.length > 0 ? (
        <section className="screen">
          <h2>Status</h2>
          <ol className="timeline">
            {detail.status_changes.map((change) => (
              <li key={change.id}>
                <span className="kind">{STATUS_LABEL[change.to_status]}</span>
                <time dateTime={change.changed_at}>{formatWhen(change.changed_at)}</time>
                <p className="quiet">{who(change.actor_name, change.actor)}</p>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
      <form onSubmit={onNote} className="intake note-form">
        <h2>Add a note</h2>
        <label>
          Kind
          <select value={kind} onChange={(event) => setKind(event.target.value as EvidenceKind)}>
            {NOTE_KINDS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Note
          <textarea value={note} onChange={(event) => setNote(event.target.value)} required rows={3} />
        </label>
        <button type="submit" disabled={busy}>
          Add note
        </button>
      </form>
    </>
  );
}

export function CaseSteps() {
  const { id, detail, now, running } = useCase();
  const rows = detail.steps ?? [];
  const live = detail.runs.find((run) => run.status === "queued" || run.status === "running");
  const runningFor = live?.started_at ? elapsed(live.started_at, now) : "";
  return (
    <section className="screen">
      <h2>Steps</h2>
      {live ? (
        <p>
          This run is {live.status}
          {runningFor ? ` and has been going for ${runningFor}` : ""}. The list updates while it runs.
        </p>
      ) : (
        <p className="quiet">Each tool call, in the order it finished.</p>
      )}
      {rows.length === 0 ? (
        <p className="quiet">{running ? "No tool call has finished yet." : "No tool calls on this case."}</p>
      ) : (
        <ol className="timeline">
          {rows.map((step, index) => (
            <li key={step.id}>
              <span className="kind">{step.status === "failed" ? "Failed" : "Done"}</span>
              <p>
                {index + 1}. {step.name}
              </p>
              {step.arguments ? <p className="quiet">{step.arguments}</p> : null}
              {step.error ? <p className="problem">{step.error}</p> : null}
              {step.evidence_id ? (
                <p>
                  <Link to={`/incidents/${id}/evidence#evidence-${step.evidence_id}`}>Open the evidence</Link>
                </p>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function CaseEvidence() {
  const { detail } = useCase();
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<EvidenceKind | "all">("all");
  const cited = citedBy(detail);
  useEffect(() => {
    const hash = window.location.hash.replace(/^#/, "");
    if (!hash) {
      return;
    }
    document.getElementById(hash)?.scrollIntoView({ block: "nearest" });
  }, [detail.evidence]);
  const needle = query.trim().toLowerCase();
  const rows = [...detail.evidence]
    .filter((item) => kind === "all" || item.kind === kind)
    .filter((item) => {
      if (!needle) {
        return true;
      }
      return `${item.summary} ${item.source}`.toLowerCase().includes(needle);
    })
    .sort((left, right) => {
      const leftAt = left.observed_at || left.recorded_at;
      const rightAt = right.observed_at || right.recorded_at;
      return new Date(leftAt).getTime() - new Date(rightAt).getTime();
    });
  return (
    <>
      <section className="screen">
        <h2>Evidence</h2>
        <p className="quiet">
          {detail.evidence.length === 0
            ? "Nothing is stored yet."
            : `${rows.length} of ${detail.evidence.length} shown.`}
        </p>
        <div className="filters" role="group" aria-label="Kind">
          <button type="button" className="filter" aria-pressed={kind === "all"} onClick={() => setKind("all")}>
            All
          </button>
          {NOTE_KINDS.map((item) => (
            <button
              key={item.value}
              type="button"
              className="filter"
              aria-pressed={kind === item.value}
              onClick={() => setKind(item.value)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="intake find">
          <label>
            Find
            <input value={query} onChange={(event) => setQuery(event.target.value)} />
          </label>
        </div>
        {detail.evidence.length > 0 && rows.length === 0 ? (
          <p className="quiet">No evidence matches that filter.</p>
        ) : (
          <ol className="timeline">
            {rows.map((item) => (
              <li key={item.id} id={`evidence-${item.id}`}>
                <span className="kind">{KIND_LABEL[item.kind]}</span>
                <time dateTime={item.observed_at || item.recorded_at}>
                  {formatWhen(item.observed_at || item.recorded_at)}
                </time>
                <p className="quiet">
                  {item.source}
                  {cited.get(item.id) ? ` · ${cited.get(item.id)}` : ""}
                </p>
                <p className={item.kind === "log" ? "log-body" : undefined}>{item.summary}</p>
              </li>
            ))}
          </ol>
        )}
      </section>
      <Clock detail={detail} />
    </>
  );
}

function citedBy(detail: IncidentDetail): Map<string, string> {
  const map = new Map<string, string>();
  for (const row of detail.hypotheses ?? []) {
    const name = row.role === "alternative" ? "Cited by the alternative" : "Cited by the hypothesis";
    for (const evidenceId of row.evidence_ids) {
      const prior = map.get(evidenceId);
      map.set(evidenceId, prior && prior !== name ? `${prior}. ${name}` : name);
    }
  }
  return map;
}

function Approvals({ detail }: { detail: IncidentDetail }) {
  const rows = detail.approvals ?? [];
  if (rows.length === 0) {
    return null;
  }
  return (
    <section className="hypotheses">
      <h2>Suggested rollback</h2>
      <p className="quiet">Waiting for a person. This case does not run it.</p>
      {rows.map((row) => (
        <p key={row.id}>
          {row.action} {row.target}
        </p>
      ))}
    </section>
  );
}

function Clock({ detail }: { detail: IncidentDetail }) {
  const events = detail.timeline ?? [];
  if (events.length === 0 && !detail.gap) {
    return null;
  }
  return (
    <section className="hypotheses">
      <h2>Timeline</h2>
      {detail.gap ? <p className="report">{readable(detail.gap)}</p> : null}
      {events.length > 0 ? (
        <ol className="timeline">
          {events.map((event) => (
            <li key={event.id}>
              <span className="kind">{event.kind === "change" ? "Change" : event.kind === "error" ? "Error" : "Event"}</span>
              <time dateTime={event.observed_at}>{formatWhen(event.observed_at)}</time>
              <p className={event.kind === "error" ? "log-body" : undefined}>{event.summary}</p>
            </li>
          ))}
        </ol>
      ) : null}
    </section>
  );
}

function Hypotheses({ detail }: { detail: IncidentDetail }) {
  const rows = detail.hypotheses ?? [];
  if (rows.length === 0) {
    return null;
  }
  const evidence = new Map(detail.evidence.map((item) => [item.id, item]));
  return (
    <section className="hypotheses">
      <h2>Hypotheses</h2>
      <p className="quiet">Each row cites the evidence that supports it. Confidence follows that evidence.</p>
      {rows.map((row) => (
        <HypothesisCard key={row.id} row={row} evidence={evidence} />
      ))}
    </section>
  );
}

function HypothesisCard({
  row,
  evidence,
}: {
  row: Hypothesis;
  evidence: Map<string, IncidentDetail["evidence"][number]>;
}) {
  const cited = row.evidence_ids
    .map((id) => evidence.get(id))
    .filter((item): item is IncidentDetail["evidence"][number] => item !== undefined);
  const label = row.role === "alternative" ? "Alternative" : "Hypothesis";
  return (
    <article className="hypothesis">
      <p className="kind">
        {label} · {CONFIDENCE_LABEL[row.confidence]}
      </p>
      <p>{readable(row.text)}</p>
      {cited.length > 0 ? (
        <ul className="cites">
          {cited.map((item) => (
            <li key={item.id}>
              <p className="quiet">
                {item.source}
                {item.observed_at ? ` · Observed ${formatWhen(item.observed_at)}` : ""}
              </p>
              <p className={item.kind === "log" ? "log-body" : undefined}>{item.summary}</p>
            </li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}

function dollars(cost: string): string {
  const [whole, frac = ""] = cost.split(".");
  const trimmed = frac.replace(/0+$/, "");
  const shown = trimmed.length < 2 ? trimmed.padEnd(2, "0") : trimmed;
  return `${whole}.${shown}`;
}

function tokenCost(run: Run): string {
  if (run.input_tokens == null || run.output_tokens == null) {
    return "";
  }
  const tokens = ` ${run.input_tokens} input tokens and ${run.output_tokens} output tokens.`;
  if (!run.cost_usd) {
    return tokens;
  }
  return `${tokens} Cost $${dollars(run.cost_usd)}.`;
}

function RunRecord({ run, now, showTaken = true }: { run: Run; now: number; showTaken?: boolean }) {
  const taken = timeTaken(run.started_at, run.finished_at);
  const requester = who(run.requested_by_name, run.requested_by);
  const live = run.status === "queued" || run.status === "running";
  const runningFor = live && run.started_at ? elapsed(run.started_at, now) : "";
  const when = formatWhen(run.finished_at || run.started_at || run.created_at);
  return (
    <article className="run">
      <p className="quiet">
        {requester ? `${requester} requested this run. ` : ""}
        {run.provider
          ? `This run used ${run.provider} ${run.model_name} and is ${run.status}.`
          : `This run is ${run.status}.`}
        {tokenCost(run)}
        {runningFor ? ` Running for ${runningFor}.` : ""}
        {when ? ` ${when}.` : ""}
      </p>
      {run.error ? (
        <p className="problem" role="alert">
          {run.error}
        </p>
      ) : null}
      {run.report ? <div className="report">{readable(run.report)}</div> : null}
      {showTaken && taken ? <p className="taken">Time taken: {taken}</p> : null}
    </article>
  );
}

