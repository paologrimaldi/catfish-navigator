"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type CaseSummary } from "@/lib/api";
import { scoreTone } from "@/lib/format";

export default function Home() {
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listCases().then(setCases).catch((e) => setError(e.message));
  }, []);

  return (
    <>
      <section className="hero">
        <h1>Is this person who they say they are?</h1>
        <p className="muted">
          Add what you know about someone you&apos;re talking to: names, handles, profiles, and what they&apos;ve told you.
          We check public sources and show what lines up, what doesn&apos;t, and how sure we are about each finding.
        </p>
        <Link href="/new" className="btn btn-primary">Start a check</Link>
      </section>

      <h2>Your checks</h2>
      {error && <p className="error">Couldn&apos;t load checks: {error}</p>}
      {cases && cases.length === 0 && <p className="muted">No checks yet.</p>}
      <ul className="case-list">
        {cases?.map((c) => (
          <li key={c.id}>
            <Link href={`/cases/${c.id}`} className="case-row">
              <span className="case-title">{c.subject_label}</span>
              <span className="muted small">{new Date(c.created_at).toLocaleString()}</span>
              {c.score != null ? (
                <span className={`pill pill-${scoreTone(c.score)}`}>{c.score} · {c.label}</span>
              ) : (
                <span className="pill">{c.status}</span>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}
