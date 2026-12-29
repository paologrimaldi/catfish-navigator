"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, type CaseDetail, type Datapoint, type Photo, type PhotoMatch, type Summary } from "@/lib/api";
import { confTone, hostOf, kindLabel, pct, prettyValue, scoreTone } from "@/lib/format";

type Tab = "profile" | "photos" | "sources";

export default function CasePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [c, setCase] = useState<CaseDetail | null>(null);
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

  async function rerun() {
    await api.run(id);
    load();
  }

  async function remove() {
    if (!confirm("Delete this check and everything found?")) return;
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
            {new Date(c.created_at).toLocaleString()} · auto-deletes{" "}
            {new Date(c.expires_at).toLocaleDateString()}
          </p>
        </div>
        <div className="actions">
          {c.status === "done" && v && (
            <>
              <a className="btn btn-ghost btn-sm" href={api.exportUrl(id, "pdf")} download>PDF</a>
              <a className="btn btn-ghost btn-sm" href={api.exportUrl(id, "json")} download>JSON</a>
            </>
          )}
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
            {v.summary && <SummaryText s={v.summary} />}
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

      {v && v.red_flags.length + v.not_checked_yet.length > 0 && (
        <section className="card">
          <h3>{v.red_flags.length ? "What stood out" : "What wasn't checked"}</h3>
          <ul className="flags">
            {v.red_flags.map((f, i) => (
              <li key={i} className={`flag flag-${f.severity}`}>
                <strong>{f.title}</strong>
                <span>{f.detail}</span>
                {f.sources && f.sources.length > 0 && (
                  <span className="small">
                    {f.sources.slice(0, 5).map((u, j) => (
                      <span key={u}>{j > 0 && ", "}<a href={u} target="_blank" rel="noreferrer noopener">{hostOf(u)}</a></span>
                    ))}
                  </span>
                )}
              </li>
            ))}
          </ul>
          {v.not_checked_yet.map((n) => <p key={n} className="hint">{n}</p>)}
        </section>
      )}

      <div className="tabs" role="tablist">
        {(["profile", "photos", "sources"] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "tab active" : "tab"} onClick={() => setTab(t)}>
            {t === "profile" ? `Profile (${c.datapoints.length})` : t === "photos" ? `Photos (${c.photos.length})` : `Sources (${c.sources.length})`}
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

      {tab === "photos" && (
        <section>
          {c.photos.length === 0 && <p className="muted">No photos were added to this check.</p>}
          {c.photos.map((p) => <PhotoCard key={p.id} caseId={c.id} p={p} />)}
        </section>
      )}
    </>
  );
}

function SummaryText({ s }: { s: Summary }) {
  const refs = Object.fromEntries(s.references.map((r) => [r.n, r]));
  return (
    <div className="summary">
      {s.paragraphs.map((p, i) => (
        <p key={i}>
          {p.text}
          {p.refs.map((n) => refs[n] && (
            <a key={n} className="ref" href={refs[n].url} target="_blank" rel="noreferrer noopener"
              title={refs[n].title ?? refs[n].url} aria-label={`Source ${n}: ${hostOf(refs[n].url)}`}>{n}</a>
          ))}
        </p>
      ))}
      <p className="caveat"><strong>How sure is this?</strong> {s.caveat}</p>
      {s.written_by !== "rules" && <p className="hint">Worded by AI from the findings below.</p>}
    </div>
  );
}

const relationTag: Record<PhotoMatch["relation"], { text: string; tone: string } | null> = {
  same: { text: "same name", tone: "tag-good" },
  partial: { text: "similar name", tone: "tag-warn" },
  other: { text: "different name", tone: "tag-bad" },
  unclear: null,
};

function PhotoCard({ caseId, p }: { caseId: string; p: Photo }) {
  const r = p.report;
  const m = r?.metadata;
  return (
    <article className="card photo">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={api.photoPreview(caseId, p.id)} alt={`Supplied photo ${p.filename}`} />
      <div className="photo-body">
        <strong>{p.filename}</strong>
        {!r || !m ? (
          <p className="muted small">Not checked yet.</p>
        ) : (
          <>
            <dl>
              <dt>Appears online</dt>
              <dd>
                {r.reverse.status !== "done" ? r.reverse.detail
                  : r.reverse.total_found === 0 ? `No copies found by ${r.reverse.providers.join(" or ")}`
                  : `${r.reverse.total_found} page${r.reverse.total_found === 1 ? "" : "s"} found` +
                    (r.reverse.total_found > r.matches.length ? `, ${r.matches.length} read` : "")}
              </dd>
              <dt>AI-generated</dt>
              <dd>
                {m.generator ? `Yes, marked by ${m.generator}`
                  : r.ai.score === null ? r.ai.detail
                  : r.ai.score >= 0.85 ? `Probably (${pct(r.ai.score)})`
                  : r.ai.score >= 0.5 ? `Unsure (${pct(r.ai.score)})`
                  : `Unlikely (${pct(r.ai.score)})`}
              </dd>
              <dt>File details</dt>
              <dd>
                {[`${m.width}×${m.height} ${m.format}`, m.camera, m.taken_at && `taken ${m.taken_at}`,
                  m.software && `saved with ${m.software}`, m.has_location && "contains a location (not read)"]
                  .filter(Boolean).join(" · ")}
              </dd>
            </dl>
            {r.matches.length > 0 && (
              <ul className="matches">
                {r.matches.map((x) => (
                  <li key={x.url}>
                    <a href={x.url} target="_blank" rel="noreferrer noopener">{x.title || x.host}</a>{" "}
                    <span className="muted small">{x.host}{x.first_seen && ` · seen ${x.first_seen}`}</span>{" "}
                    {x.stock && <span className="tag tag-bad">stock photo</span>}
                    {!x.confirmed && <span className="tag tag-warn">may be a different photo</span>}
                    {relationTag[x.relation] && (
                      <span className={`tag ${relationTag[x.relation]!.tone}`}>{relationTag[x.relation]!.text}: {x.name}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </article>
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
