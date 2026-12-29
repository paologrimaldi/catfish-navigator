"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, type AuditEvent, type CaseDetail, type Datapoint } from "@/lib/api";
import { confTone, hostOf, kindLabel, pct, prettyValue, scoreTone } from "@/lib/format";

type Tab = "profile" | "sources" | "audit";

export default function CasePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [c, setCase] = useState<CaseDetail | null>(null);
  const [audit, setAudit] = useState<AuditEvent[] | null>(null);
  const [tab, setTab] = useState<Tab>("profile");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api.getCase(id).then(setCase).catch((e) => setError(e.message)), [id]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (c?.status !== "running") return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [c?.status, load]);

  useEffect(() => {
    if (tab === "audit") api.audit(id).then(setAudit).catch((e) => setError(e.message));
  }, [tab, id]);

  async function rerun() {
    await api.run(id);
    load();
  }

  async function remove() {
    if (!confirm("Delete this check and everything found? The audit log entry stays.")) return;
    await api.deleteCase(id);
    router.push("/");
  }

  if (error) return <p className="error">{error}</p>;
  if (!c) return <p className="muted">Loading…</p>;

  const v = c.verdict;
  const groups = groupBy(c.datapoints, (d) => d.label);

  return (
    <>
      <div className="case-head">
        <div>
          <h1>{c.subject_label}</h1>
          <p className="muted small">
            Checked by {c.attested_by} · {new Date(c.created_at).toLocaleString()} · auto-deletes{" "}
            {new Date(c.expires_at).toLocaleDateString()}
          </p>
        </div>
        <div className="actions">
          <button className="btn btn-ghost btn-sm" onClick={rerun} disabled={c.status === "running"}>Run again</button>
          <button className="btn btn-danger btn-sm" onClick={remove}>Delete</button>
        </div>
      </div>

      {c.status === "running" && (
        <div className="card progress">
          <div className="spinner" aria-hidden />
          <div>
            <strong>Checking public sources…</strong>
            <ul>{c.progress.map((p, i) => <li key={i}>{p}</li>)}</ul>
          </div>
        </div>
      )}
      {c.status === "failed" && <p className="error">This run failed: {c.error}</p>}

      {v && (
        <section className="verdict card">
          <div className={`score score-${scoreTone(v.score)}`}>
            <span className="score-num">{v.score}</span>
            <span className="score-of">/100</span>
          </div>
          <div className="verdict-body">
            <h2>{v.label}</h2>
            <p className="muted small">
              {v.matched_sources} of {v.total_sources} sources look like the same person.
            </p>
            <div className="claim-grid">
              {v.corroborated.map((r) => (
                <div key={r.field} className="claim claim-good">✓ {r.label}: “{r.claimed}” checks out</div>
              ))}
              {v.contradicted.map((r) => (
                <div key={r.field} className="claim claim-bad">✕ {r.label}: told you “{r.claimed}”, sources say “{r.found}”</div>
              ))}
              {v.unverified.map((r) => (
                <div key={r.field} className="claim">? {r.label}: “{r.claimed}” not found either way</div>
              ))}
            </div>
          </div>
        </section>
      )}

      {v && v.red_flags.length > 0 && (
        <section className="card">
          <h3>Red flags</h3>
          <ul className="flags">
            {v.red_flags.map((f, i) => (
              <li key={i} className={`flag flag-${f.severity}`}>
                <strong>{f.title}</strong>
                <span>{f.detail}</span>
              </li>
            ))}
          </ul>
          {v.not_checked_yet.map((n) => <p key={n} className="hint">{n}</p>)}
        </section>
      )}

      <div className="tabs" role="tablist">
        {(["profile", "sources", "audit"] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "tab active" : "tab"} onClick={() => setTab(t)}>
            {t === "profile" ? `Profile (${c.datapoints.length})` : t === "sources" ? `Sources (${c.sources.length})` : "Audit log"}
          </button>
        ))}
      </div>

      {tab === "profile" && (
        <section>
          {c.datapoints.length === 0 && c.status === "done" && <p className="muted">Nothing found that matches this person.</p>}
          {Object.entries(groups).map(([label, dps]) => (
            <div key={label} className="dp-group">
              <h4>{label}</h4>
              {dps.map((d) => <DatapointRow key={d.id} d={d} />)}
            </div>
          ))}
        </section>
      )}

      {tab === "sources" && (
        <ul className="sources">
          {c.sources.map((s) => (
            <li key={s.id} className="card source">
              <div className="source-head">
                <a href={s.url} target="_blank" rel="noreferrer noopener">{s.title || hostOf(s.url)}</a>
                <span className={`pill pill-${confTone(s.match_score)}`}>{pct(s.match_score)} same person</span>
              </div>
              <div className="muted small">{kindLabel[s.kind] ?? s.kind} · {hostOf(s.url)} · source reliability {pct(s.reliability)}</div>
              {s.match_rationale && <p className="small">{s.match_rationale}</p>}
              {s.excerpt && <p className="excerpt">{s.excerpt}</p>}
            </li>
          ))}
        </ul>
      )}

      {tab === "audit" && (
        <table className="audit">
          <thead><tr><th>Time</th><th>Who</th><th>Action</th><th>Detail</th></tr></thead>
          <tbody>
            {audit?.map((e, i) => (
              <tr key={i} className={e.allowed ? "" : "refused"}>
                <td>{new Date(e.ts).toLocaleTimeString()}</td>
                <td>{e.actor}</td>
                <td>{e.action}</td>
                <td><code>{summarize(e.detail)}</code></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function DatapointRow({ d }: { d: Datapoint }) {
  const [open, setOpen] = useState(false);
  const tone = confTone(d.confidence);
  return (
    <div className="dp">
      <button className="dp-main" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="dp-value">
          {prettyValue(d.value)}
          {d.claim_check === "corroborates" && <span className="tag tag-good">matches what they said</span>}
          {d.claim_check === "contradicts" && <span className="tag tag-bad">contradicts what they said</span>}
        </span>
        <span className="conf">
          <span className="bar"><span className={`fill fill-${tone}`} style={{ width: pct(d.confidence) }} /></span>
          <span className="conf-num">{pct(d.confidence)}</span>
        </span>
      </button>
      {open && (
        <div className="dp-detail">
          <p className="small">{d.rationale}</p>
          <ul>
            {d.evidence.map((e, i) => (
              <li key={i} className="small">
                <a href={e.url} target="_blank" rel="noreferrer noopener">{hostOf(e.url)}</a>{" "}
                <span className="muted">({kindLabel[e.kind] ?? e.kind}, {pct(e.match_score)} same person, weight {pct(e.weight)})</span>
                {e.snippet && <q>{e.snippet}</q>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function groupBy<T>(xs: T[], key: (x: T) => string): Record<string, T[]> {
  return xs.reduce<Record<string, T[]>>((acc, x) => {
    (acc[key(x)] ??= []).push(x);
    return acc;
  }, {});
}

function summarize(d: Record<string, unknown>): string {
  if (typeof d.url === "string") return `${d.url}${d.status ? ` → ${d.status}` : ""}${d.reason ? ` (${d.reason})` : ""}`;
  return JSON.stringify(d).slice(0, 160);
}
