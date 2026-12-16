export type Severity = "sev1" | "sev2" | "sev3" | "sev4";
export type CaseStatus = "open" | "investigating" | "mitigated" | "resolved";
export type EvidenceKind = "symptom" | "log" | "timeline" | "change" | "hypothesis";
export type RunStatus = "queued" | "running" | "completed" | "failed";

export interface Incident {
  id: string;
  title: string;
  summary: string;
  service: string;
  severity: Severity;
  status: CaseStatus;
  started_at: string;
  created_at: string;
  updated_at: string;
  opened_by: string;
  opened_by_name: string;
  mitigated_by: string;
  mitigated_by_name: string;
  mitigated_at: string | null;
  resolved_by: string;
  resolved_by_name: string;
  resolved_at: string | null;
  related_services: string[];
}

export interface Evidence {
  id: string;
  kind: EvidenceKind;
  summary: string;
  source: string;
  recorded_at: string;
  observed_at: string | null;
}

export interface Hypothesis {
  id: string;
  run_id: string;
  role: "leading" | "alternative";
  text: string;
  confidence: "low" | "medium" | "high";
  status: "hypothesis";
  evidence_ids: string[];
  created_at: string;
}

export interface Run {
  id: string;
  status: RunStatus;
  provider: string;
  model_name: string;
  report: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  requested_by: string;
  requested_by_name: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: string | null;
}

export interface StatusChange {
  id: string;
  from_status: CaseStatus | null;
  to_status: CaseStatus;
  actor: string;
  actor_name: string;
  changed_at: string;
}

export interface TimelineEvent {
  id: string;
  kind: "change" | "error" | "other";
  summary: string;
  observed_at: string;
  evidence_id: string | null;
}

export interface ToolStep {
  id: string;
  run_id: string;
  name: string;
  arguments: string;
  status: "completed" | "failed";
  error: string;
  evidence_id: string | null;
}

export interface Approval {
  id: string;
  run_id: string;
  action: "rollback";
  target: string;
  status: "waiting";
}

export interface IncidentDetail extends Incident {
  evidence: Evidence[];
  hypotheses: Hypothesis[];
  timeline: TimelineEvent[];
  gap: string | null;
  steps: ToolStep[];
  approvals: Approval[];
  runs: Run[];
  status_changes: StatusChange[];
}

export interface NewCase {
  title: string;
  service: string;
  summary: string;
  severity: Severity;
  started_at?: string;
  related_services?: string[];
}

const TOKEN_KEY = "case-file.token";

let onUnauthorized: () => void = () => undefined;

export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler;
}

export function readToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function storeToken(token: string) {
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  sessionStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = readToken();
  const response = await fetch(path, {
    ...init,
    headers: {
      "content-type": "application/json",
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (response.status === 401 && token) {
    clearToken();
    onUnauthorized();
  }
  if (!response.ok) {
    let detail = response.statusText || "Request failed";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      detail = "The case file API is not responding.";
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export interface IncidentPage {
  cases: Incident[];
  next_before: string | null;
  next_before_id: string | null;
}

export function listIncidents(
  status?: CaseStatus,
  before?: { at: string; id: string },
): Promise<IncidentPage> {
  const params = new URLSearchParams();
  if (status) {
    params.set("status", status);
  }
  if (before) {
    params.set("before", before.at);
    params.set("before_id", before.id);
  }
  const query = params.toString();
  return request(`/api/incidents${query ? `?${query}` : ""}`);
}

export function incidentCounts(): Promise<Record<CaseStatus | "all", number>> {
  return request("/api/incidents/counts");
}

export function getIncident(id: string): Promise<IncidentDetail> {
  return request(`/api/incidents/${id}`);
}

export function createIncident(body: NewCase): Promise<Incident> {
  return request("/api/incidents", { method: "POST", body: JSON.stringify(body) });
}

export function updateIncident(
  id: string,
  body: { status?: CaseStatus; severity?: Severity; summary?: string },
): Promise<Incident> {
  return request(`/api/incidents/${id}`, { method: "PATCH", body: JSON.stringify(body) });
}

export function addNote(id: string, kind: EvidenceKind, summary: string): Promise<IncidentDetail> {
  return request(`/api/incidents/${id}/evidence`, {
    method: "POST",
    body: JSON.stringify({ kind, summary }),
  });
}

export function investigate(id: string): Promise<Run> {
  return request(`/api/incidents/${id}/investigate`, { method: "POST" });
}

export async function exportReport(id: string): Promise<string> {
  const token = readToken();
  const response = await fetch(`/api/incidents/${id}/report.md`, {
    headers: token ? { authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) {
    throw new Error("Could not export this case.");
  }
  return response.text();
}

export interface AuthConfig {
  mode: "dev" | "oidc";
  issuer?: string;
  client_id?: string;
  audience?: string;
  authorization_endpoint?: string;
  token_endpoint?: string;
}

export interface Caller {
  subject: string;
  name: string;
  services: string[];
  allows_all: boolean;
  dependencies: Record<string, string[]>;
}

export function authConfig(): Promise<AuthConfig> {
  return request("/api/auth/config");
}

export function devSignIn(subject: string, password: string): Promise<{ access_token: string }> {
  return request("/api/auth/dev/token", {
    method: "POST",
    body: JSON.stringify({ subject, password }),
  });
}

export function currentCaller(): Promise<Caller> {
  return request("/api/auth/me");
}
