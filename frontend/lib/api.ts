export type Handle = { platform: string | null; handle: string };
export type Claims = {
  city?: string | null;
  employer?: string | null;
  job_title?: string | null;
  school?: string | null;
  age?: number | null;
  other?: string | null;
};
export type Subject = {
  names: string[];
  aliases: string[];
  handles: Handle[];
  profile_urls: string[];
  claims: Claims;
};

export type CaseSummary = {
  id: string;
  subject_label: string;
  status: "created" | "running" | "done" | "failed";
  created_at: string;
  expires_at: string;
  score: number | null;
  label: string | null;
};

export type Evidence = {
  source_id: string;
  url: string;
  kind: string;
  collector: string;
  match_score: number;
  snippet: string | null;
  weight: number;
};

export type Datapoint = {
  id: string;
  field: string;
  label: string;
  value: string;
  confidence: number;
  rationale: string;
  claim_check: "corroborates" | "contradicts" | null;
  evidence: Evidence[];
};

export type Source = {
  id: string;
  collector: string;
  kind: string;
  url: string;
  title: string | null;
  reliability: number;
  match_score: number;
  match_rationale: string | null;
  excerpt: string | null;
};

export type ClaimRow = { field: string; label: string; claimed: string; found?: string; confidence?: number };
export type RedFlag = { severity: "high" | "medium" | "low"; title: string; detail: string; sources?: string[] };

export type Summary = {
  written_by: string; // "rules" or the AI provider's name
  paragraphs: { text: string; refs: number[] }[];
  caveat: string;
  references: { n: number; url: string; title: string | null }[];
};

export type Verdict = {
  summary?: Summary; // missing on checks run before summaries existed
  score: number;
  label: string;
  matched_sources: number;
  total_sources: number;
  corroborated: ClaimRow[];
  contradicted: ClaimRow[];
  unverified: ClaimRow[];
  red_flags: RedFlag[];
  not_checked_yet: string[];
};

export type PhotoMatch = {
  url: string;
  host: string;
  title: string | null;
  confirmed: boolean;
  first_seen: string | null;
  stock: boolean;
  name: string | null;
  relation: "same" | "partial" | "other" | "unclear";
};
type CheckState = { status: "done" | "skipped" | "failed"; detail: string | null };
export type PhotoReport = {
  metadata: {
    format: string; width: number; height: number; camera: string | null; software: string | null;
    taken_at: string | null; has_location: boolean; generator: string | null;
  };
  ai: CheckState & { score: number | null };
  reverse: CheckState & { providers: string[]; total_found: number };
  matches: PhotoMatch[];
};
export type Photo = { id: string; filename: string; report: PhotoReport | null };

export type CaseDetail = CaseSummary & {
  subject: Subject;
  purpose: string;
  purpose_note: string;
  attested_by: string;
  attested_at: string;
  progress: string[];
  error: string | null;
  photos: Photo[];
  verdict: Verdict | null;
  datapoints: Datapoint[];
  sources: Source[];
};

export type AttestationInfo = { text: string; purposes: Record<string, string>; retention_days: number };

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (res.status === 401 && path !== "/auth/login") {
    window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname)}`);
    return new Promise(() => {}); // the page is on its way out
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) {
        msg = Array.isArray(body.detail)
          ? body.detail.map((d: { msg: string }) => d.msg.replace(/^Value error, /, "")).join("; ")
          : String(body.detail);
      }
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export type User = { email: string };

export const api = {
  me: () => call<User>("/auth/me"),
  signUp: (email: string, password: string) => call<User>("/auth/signup", json({ email, password })),
  logIn: (email: string, password: string) => call<User>("/auth/login", json({ email, password })),
  logOut: () => call<void>("/auth/logout", { method: "POST" }),
  exportUrl: (id: string, format: "pdf" | "json") => `/api/cases/${id}/export.${format}`,
  attestation: () => call<AttestationInfo>("/attestation"),
  listCases: () => call<CaseSummary[]>("/cases"),
  getCase: (id: string) => call<CaseDetail>(`/cases/${id}`),
  photoPreview: (id: string, photoId: string) => `/api/cases/${id}/photos/${photoId}/preview`,
  createCase: (body: unknown) => call<CaseSummary>("/cases", json(body)),
  run: (id: string) => call<CaseSummary>(`/cases/${id}/run`, { method: "POST" }),
  deleteCase: (id: string) => call<void>(`/cases/${id}`, { method: "DELETE" }),
  uploadPhoto: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return call<{ id: string }>(`/cases/${id}/photos`, { method: "POST", body: fd });
  },
};
