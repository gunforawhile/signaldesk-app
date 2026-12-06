"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

type Issue = {
  id: string;
  service: string;
  fingerprint: string;
  sample_message: string;
  occurrence_count: number;
  first_seen: string;
  last_seen: string;
  status: "open" | "resolved";
};

type EventRecord = {
  event_id: string;
  issue_id: string | null;
  service: string;
  message: string;
  occurred_at: string | null;
  environment: string;
  received_at: string;
};

type Note = {
  id: string;
  issue_id: string;
  body: string;
  author: string;
  created_at: string;
};

type Deployment = {
  id: string;
  service: string;
  version: string;
  commit_sha: string | null;
  deployed_at: string;
};

type IssueDetail = { issue: Issue; events: EventRecord[]; notes: Note[]; deployments: Deployment[] };
type EventBucket = { bucket_start: string; count: number };

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) {
    const message = await response.text();
    throw new Error(message || `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  }).format(new Date(value));
}

export default function Home() {
  const [issues, setIssues] = useState<Issue[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IssueDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const [noteText, setNoteText] = useState("");
  const [savingNote, setSavingNote] = useState(false);
  const [query, setQuery] = useState("");
  const [live, setLive] = useState(false);
  const [detailRevision, setDetailRevision] = useState(0);
  const [eventBuckets, setEventBuckets] = useState<EventBucket[]>([]);

  const loadIssues = useCallback(async () => {
    try {
      setError("");
      const data = await api<Issue[]>("/v1/issues?limit=100");
      setIssues(data);
      setSelectedId((current) => current && data.some((issue) => issue.id === current)
        ? current : data[0]?.id ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the SignalDesk API.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadEventVolume = useCallback(async () => {
    try {
      const data = await api<EventBucket[]>("/v1/metrics/events");
      setEventBuckets(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load event volume.");
    }
  }, []);

  useEffect(() => { void loadIssues(); }, [loadIssues]);
  useEffect(() => { void loadEventVolume(); }, [loadEventVolume]);

  useEffect(() => {
    const stream = new EventSource("/api/backend/v1/stream");
    stream.onopen = () => setLive(true);
    stream.onmessage = (event) => {
      const data = JSON.parse(event.data) as Issue[];
      setIssues(data);
      setSelectedId((current) => current && data.some((issue) => issue.id === current)
        ? current : data[0]?.id ?? null);
      setDetailRevision((revision) => revision + 1);
      setLoading(false);
      void loadEventVolume();
    };
    stream.onerror = () => setLive(false);
    return () => stream.close();
  }, [loadEventVolume]);

  useEffect(() => {
    if (!selectedId) { setDetail(null); return; }
    let active = true;
    setDetailLoading(true);
    api<IssueDetail>(`/v1/issues/${selectedId}`)
      .then((data) => { if (active) setDetail(data); })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load this issue.");
      })
      .finally(() => { if (active) setDetailLoading(false); });
    return () => { active = false; };
  }, [selectedId, detailRevision]);

  async function changeStatus() {
    if (!detail) return;
    const status = detail.issue.status === "open" ? "resolved" : "open";
    try {
      const updated = await api<Issue>(`/v1/issues/${detail.issue.id}`, {
        method: "PATCH", body: JSON.stringify({ status }),
      });
      setDetail((current) => current ? { ...current, issue: updated } : current);
      setIssues((current) => current.map((issue) => issue.id === updated.id ? updated : issue));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the issue.");
    }
  }

  async function addNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!detail || !noteText.trim()) return;
    setSavingNote(true);
    try {
      await api<Note>(`/v1/issues/${detail.issue.id}/notes`, {
        method: "POST", body: JSON.stringify({ body: noteText.trim(), author: "You" }),
      });
      setNoteText("");
      const refreshed = await api<IssueDetail>(`/v1/issues/${detail.issue.id}`);
      setDetail(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the note.");
    } finally {
      setSavingNote(false);
    }
  }

  const openCount = issues.filter((issue) => issue.status === "open").length;
  const eventCount = issues.reduce((sum, issue) => sum + issue.occurrence_count, 0);
  const filtered = issues.filter((issue) =>
    `${issue.service} ${issue.sample_message}`.toLowerCase().includes(query.toLowerCase()));
  const chartIssues = [...issues].sort((a, b) => b.occurrence_count - a.occurrence_count).slice(0, 5);
  const maxOccurrences = Math.max(1, ...chartIssues.map((issue) => issue.occurrence_count));
  const maxHourlyEvents = Math.max(1, ...eventBuckets.map((bucket) => bucket.count));
  const chartPoints = eventBuckets.map((bucket, index) => {
    const x = eventBuckets.length <= 1 ? 300 : (index / (eventBuckets.length - 1)) * 600;
    const y = 138 - (bucket.count / maxHourlyEvents) * 112;
    return `${x},${y}`;
  }).join(" ");
  const possibleRegression = detail?.deployments
    .flatMap((deployment) => detail.events
      .map((event) => ({
        deployment,
        minutesAfter: (new Date(event.received_at).getTime() - new Date(deployment.deployed_at).getTime()) / 60_000,
      }))
      .filter((item) => item.minutesAfter >= 0 && item.minutesAfter <= 60))
    .sort((a, b) => a.minutesAfter - b.minutesAfter)[0];

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">S</span><span>signaldesk</span></div>
        <div className="workspace-label">WORKSPACE</div>
        <button className="project-switch"><span className="project-dot" /> Demo workspace <span className="chevron">⌄</span></button>
        <div className="nav-label">OBSERVE</div>
        <div className="nav-item active"><span>▦</span> Incidents <span className="nav-count">{openCount}</span></div>
        <div className="nav-item muted"><span>⌁</span> Event stream</div>
        <div className="sidebar-bottom"><div className="avatar">Y</div><div><strong>Your workspace</strong><small>Local development</small></div><span className="more">•••</span></div>
      </aside>

      <section className="main-area">
        <header className="topbar"><div className="breadcrumbs">Workspace <span>/</span> Incidents</div><div className="top-actions"><span className={`live-pill ${live ? "connected" : "disconnected"}`}><i /> {live ? "Live updates on" : "Reconnecting…"}</span><button className="icon-button" onClick={() => void loadIssues()} aria-label="Refresh issues">↻</button></div></header>
        <div className="content">
          <div className="page-heading"><div><div className="eyebrow">OPERATIONS OVERVIEW</div><h1>Incidents</h1><p className="subtitle">Track errors, understand what changed, and keep your team in sync.</p></div><button className="button button-outline" onClick={() => void loadIssues()}>↻ <span>Refresh</span></button></div>

          {error && <div className="alert"><strong>Couldn’t complete that request.</strong><span>{error}</span><button onClick={() => setError("")} aria-label="Dismiss">×</button></div>}

          <div className="stats-grid">
            <article className="stat-card"><div className="stat-label">Open incidents <span className="stat-icon rose">!</span></div><div className="stat-value">{loading ? "—" : openCount}</div><div className="stat-foot">Needs investigation</div></article>
            <article className="stat-card"><div className="stat-label">Events recorded <span className="stat-icon blue">⌁</span></div><div className="stat-value">{loading ? "—" : eventCount}</div><div className="stat-foot">Across {issues.length} grouped issues</div></article>
            <article className="stat-card"><div className="stat-label">Resolved <span className="stat-icon green">✓</span></div><div className="stat-value">{loading ? "—" : issues.filter((issue) => issue.status === "resolved").length}</div><div className="stat-foot">Issues marked resolved</div></article>
            <article className="stat-card uptime-card"><div className="stat-label">Ingestion API <span className="stat-icon green">↗</span></div><div className="stat-value small-value"><span className="healthy-dot" /> Operational</div><div className="stat-foot">Local service · port 8000</div></article>
          </div>

          <section className="volume-card"><div className="volume-heading"><div><h2>Events over the last 24 hours</h2><p>Hourly event volume · timestamps shown in your local time</p></div><span className="live-caption"><i /> LIVE</span></div>{eventBuckets.length ? <><svg className="event-chart" viewBox="0 0 600 160" role="img" aria-label="Line chart showing event counts for each of the last 24 hours"><line x1="0" y1="138" x2="600" y2="138" className="chart-axis" /><line x1="0" y1="82" x2="600" y2="82" className="chart-gridline" /><line x1="0" y1="26" x2="600" y2="26" className="chart-gridline" /><polyline points={chartPoints} className="chart-line" />{eventBuckets.map((bucket, index) => { const x = eventBuckets.length <= 1 ? 300 : (index / (eventBuckets.length - 1)) * 600; const y = 138 - (bucket.count / maxHourlyEvents) * 112; return <circle key={bucket.bucket_start} cx={x} cy={y} r="3" className="chart-point"><title>{formatTime(bucket.bucket_start)} · {bucket.count} events</title></circle>; })}</svg><div className="chart-labels"><span>{eventBuckets[0] ? formatTime(eventBuckets[0].bucket_start) : ""}</span><span>Events per hour</span><span>{eventBuckets.at(-1) ? formatTime(eventBuckets.at(-1)!.bucket_start) : ""}</span></div></> : <div className="chart-empty">Hourly counts will appear as events arrive.</div>}</section>
          <section className="volume-card issue-volume-card"><div className="volume-heading"><div><h2>Event volume by issue</h2><p>Top issues by total occurrences</p></div></div>{chartIssues.length ? <div className="volume-bars">{chartIssues.map((issue) => <div className="volume-row" key={issue.id}><span className="volume-name" title={issue.sample_message}>{issue.sample_message}</span><div className="volume-track"><div className="volume-fill" style={{ width: `${Math.max(5, (issue.occurrence_count / maxOccurrences) * 100)}%` }} /></div><strong>{issue.occurrence_count}</strong></div>)}</div> : <div className="chart-empty">Events will appear here when your API receives them.</div>}</section>

          <div className="section-heading"><div><h2>Issue inbox</h2><p>Grouped errors from your services</p></div><div className="search-box"><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search issues" aria-label="Search issues" /></div></div>

          <div className="work-grid">
            <section className="panel issue-panel">
              <div className="panel-title"><span>Active issues</span><span className="count-badge">{filtered.length}</span></div>
              {loading ? <div className="empty-state">Loading issues…</div> : filtered.length === 0 ? <div className="empty-state"><div className="empty-icon">✓</div><strong>{issues.length ? "No matching issues" : "You’re all caught up"}</strong><span>{issues.length ? "Try another search." : "Send an event to your API and it will appear here."}</span></div> : filtered.map((issue) => (
                <button key={issue.id} className={`issue-row ${selectedId === issue.id ? "selected" : ""}`} onClick={() => setSelectedId(issue.id)}>
                  <span className={`issue-indicator ${issue.status}`} />
                  <span className="issue-row-copy"><strong>{issue.sample_message}</strong><small>{issue.service} <span>·</span> {formatTime(issue.last_seen)}</small></span>
                  <span className="occurrence-count">{issue.occurrence_count}×</span>
                </button>
              ))}
            </section>

            <section className="panel detail-panel">
              {!selectedId ? <div className="empty-state detail-empty"><div className="empty-icon">⌁</div><strong>Select an issue</strong><span>Choose an incident to inspect its history.</span></div> : detailLoading && !detail ? <div className="empty-state">Loading incident…</div> : detail ? <>
                <div className="detail-header"><div><div className="detail-kicker"><span className={`status-dot ${detail.issue.status}`} />{detail.issue.status === "open" ? "OPEN INCIDENT" : "RESOLVED"}<span className="detail-separator">·</span>{detail.issue.service}</div><h2>{detail.issue.sample_message}</h2><p>First seen {formatTime(detail.issue.first_seen)} <span>·</span> Last seen {formatTime(detail.issue.last_seen)}</p></div><button className={`button ${detail.issue.status === "open" ? "button-resolve" : "button-reopen"}`} onClick={() => void changeStatus()}>{detail.issue.status === "open" ? "✓ Resolve" : "↺ Reopen"}</button></div>
                <div className="detail-meta"><div><small>Occurrences</small><strong>{detail.issue.occurrence_count}</strong></div><div><small>Environment</small><strong>{detail.events[0]?.environment ?? "—"}</strong></div><div><small>Issue ID</small><strong className="mono">{detail.issue.id.slice(0, 8)}…</strong></div></div>
                {possibleRegression && <div className="correlation-hint"><span className="correlation-icon">↗</span><div><strong>Possible deployment link</strong><p>An event for this issue arrived {possibleRegression.minutesAfter < 1 ? "less than a minute" : `${Math.floor(possibleRegression.minutesAfter)} minutes`} after version {possibleRegression.deployment.version} was released. Timing is a clue, not proof.</p></div></div>}
                <div className="detail-section"><div className="subheading"><h3>Event timeline</h3><span>{detail.events.length} recent events</span></div>{detail.events.length ? <div className="timeline">{detail.events.map((item) => <article className="timeline-item" key={item.event_id}><span className="timeline-marker" /><div className="timeline-body"><div className="timeline-top"><strong>{item.environment} event</strong><time>{formatTime(item.received_at)}</time></div><p>{item.message}</p><small>Event {item.event_id.slice(0, 8)} · received by SignalDesk</small></div></article>)}</div> : <div className="empty-inline">No linked events yet.</div>}</div>
                <div className="detail-section deploy-section"><div className="subheading"><h3>Deployments nearby</h3><span>Same service · within 24 hours</span></div>{detail.deployments.length ? detail.deployments.map((deployment) => <article className="deployment-card" key={deployment.id}><span className="deploy-icon">↥</span><div><div className="timeline-top"><strong>Released {deployment.version}</strong><time>{formatTime(deployment.deployed_at)}</time></div><small>{deployment.service}{deployment.commit_sha ? ` · commit ${deployment.commit_sha.slice(0, 10)}` : ""}</small></div></article>) : <div className="empty-inline">No deployment markers near this issue.</div>}</div>
                <div className="detail-section notes-section"><div className="subheading"><h3>Investigation notes</h3><span>{detail.notes.length} notes</span></div><form className="note-form" onSubmit={(event) => void addNote(event)}><textarea value={noteText} onChange={(event) => setNoteText(event.target.value)} placeholder="Share an observation or investigation update…" maxLength={4000} rows={2} /><div className="note-form-footer"><span>Notes are saved with this incident.</span><button className="button button-primary" disabled={savingNote || !noteText.trim()}>{savingNote ? "Saving…" : "Add note"}</button></div></form>{detail.notes.map((note) => <article className="note-item" key={note.id}><div className="note-avatar">{note.author.slice(0, 1).toUpperCase()}</div><div><div className="note-author"><strong>{note.author}</strong><time>{formatTime(note.created_at)}</time></div><p>{note.body}</p></div></article>)}</div>
              </> : null}
            </section>
          </div>
          <footer className="footer-note"><span>SignalDesk</span><span>Incident data is stored locally in your PostgreSQL database.</span></footer>
        </div>
      </section>
    </main>
  );
}
