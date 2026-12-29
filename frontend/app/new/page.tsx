"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type AttestationInfo, type Handle } from "@/lib/api";

const PLATFORMS = ["", "instagram", "tiktok", "x", "facebook", "linkedin", "snapchat", "telegram", "github",
  "gitlab", "bluesky", "reddit", "hackernews", "devto", "keybase", "other"];

const splitList = (s: string) => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);

export default function NewCase() {
  const router = useRouter();
  const [info, setInfo] = useState<AttestationInfo | null>(null);
  const [label, setLabel] = useState("");
  const [names, setNames] = useState("");
  const [aliases, setAliases] = useState("");
  const [handles, setHandles] = useState<Handle[]>([{ platform: "", handle: "" }]);
  const [urls, setUrls] = useState("");
  const [claims, setClaims] = useState({ city: "", employer: "", job_title: "", school: "", age: "", other: "" });
  const [photos, setPhotos] = useState<File[]>([]);
  const [purpose, setPurpose] = useState("dating");
  const [note, setNote] = useState("");
  const [by, setBy] = useState("");
  const [attest, setAttest] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.attestation().then(setInfo).catch((e) => setError(e.message));
  }, []);

  const setHandle = (i: number, patch: Partial<Handle>) =>
    setHandles((hs) => hs.map((h, j) => (j === i ? { ...h, ...patch } : h)));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const c = await api.createCase({
        subject_label: label,
        subject: {
          names: splitList(names),
          aliases: splitList(aliases),
          handles: handles.filter((h) => h.handle.trim()).map((h) => ({ platform: h.platform || null, handle: h.handle.trim() })),
          profile_urls: splitList(urls),
          claims: {
            city: claims.city || null,
            employer: claims.employer || null,
            job_title: claims.job_title || null,
            school: claims.school || null,
            age: claims.age ? Number(claims.age) : null,
            other: claims.other || null,
          },
        },
        purpose,
        purpose_note: note,
        attested_by: by,
        attest,
      });
      for (const p of photos) await api.uploadPhoto(c.id, p);
      await api.run(c.id);
      router.push(`/cases/${c.id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <form className="form" onSubmit={submit}>
      <h1>New check</h1>

      <fieldset>
        <legend>Who are you checking?</legend>
        <label>
          A label for this check
          <input required value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Alex from Hinge" />
        </label>
        <label>
          Names they&apos;ve used <span className="hint">comma or new line separated</span>
          <textarea rows={2} value={names} onChange={(e) => setNames(e.target.value)} placeholder="Alex Rivera" />
        </label>
        <label>
          Aliases and usernames
          <textarea rows={2} value={aliases} onChange={(e) => setAliases(e.target.value)} placeholder="alexr, alex.rivera" />
        </label>

        <div className="label">Social handles they gave you</div>
        {handles.map((h, i) => (
          <div className="row" key={i}>
            <select value={h.platform ?? ""} onChange={(e) => setHandle(i, { platform: e.target.value })} aria-label="Platform">
              {PLATFORMS.map((p) => <option key={p} value={p}>{p || "platform…"}</option>)}
            </select>
            <input value={h.handle} onChange={(e) => setHandle(i, { handle: e.target.value })} placeholder="@handle" aria-label="Handle" />
            {handles.length > 1 && (
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setHandles(handles.filter((_, j) => j !== i))}>Remove</button>
            )}
          </div>
        ))}
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setHandles([...handles, { platform: "", handle: "" }])}>
          + Add handle
        </button>

        <label>
          Public profile links <span className="hint">one per line</span>
          <textarea rows={2} value={urls} onChange={(e) => setUrls(e.target.value)} placeholder="https://…" />
        </label>

        <label>
          Photos they sent you
          <input type="file" accept="image/*" multiple onChange={(e) => setPhotos(Array.from(e.target.files ?? []))} />
          <span className="hint">Stored with this check. Reverse image search on these arrives in the next update.</span>
        </label>
      </fieldset>

      <fieldset>
        <legend>What have they told you about themselves?</legend>
        <p className="hint">We compare these against what public sources say.</p>
        <div className="grid2">
          <label>City<input value={claims.city} onChange={(e) => setClaims({ ...claims, city: e.target.value })} /></label>
          <label>Employer<input value={claims.employer} onChange={(e) => setClaims({ ...claims, employer: e.target.value })} /></label>
          <label>Job title<input value={claims.job_title} onChange={(e) => setClaims({ ...claims, job_title: e.target.value })} /></label>
          <label>School<input value={claims.school} onChange={(e) => setClaims({ ...claims, school: e.target.value })} /></label>
          <label>Age<input type="number" min={13} max={120} value={claims.age} onChange={(e) => setClaims({ ...claims, age: e.target.value })} /></label>
          <label>Anything else<input value={claims.other} onChange={(e) => setClaims({ ...claims, other: e.target.value })} /></label>
        </div>
      </fieldset>

      <fieldset className="attest">
        <legend>Why are you checking?</legend>
        <label>
          How you know them
          <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            {info && Object.entries(info.purposes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label>
          A sentence on the situation
          <textarea required minLength={10} rows={2} value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="We matched last week and they asked to move to WhatsApp." />
        </label>
        <label>
          Your name
          <input required value={by} onChange={(e) => setBy(e.target.value)} />
        </label>
        <label className="check">
          <input type="checkbox" checked={attest} onChange={(e) => setAttest(e.target.checked)} required />
          <span>{info?.text ?? "…"}</span>
        </label>
        {info && <p className="hint">This check and its results are deleted automatically after {info.retention_days} days.</p>}
      </fieldset>

      {error && <p className="error">{error}</p>}
      <button className="btn btn-primary" disabled={busy || !attest}>
        {busy ? "Starting…" : "Run check"}
      </button>
    </form>
  );
}
