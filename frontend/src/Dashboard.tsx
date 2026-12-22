import { useRef, useState } from "react";
import {
  ArrowDown, ChevronLeft, ChevronRight, CircleCheck, CircleDashed,
  ChevronDown, CircleX, Clock3, Inbox, Layers, Monitor, Plus, RefreshCw, Trash2, TriangleAlert, X,
} from "lucide-react";
import { isPage, isSummary, labels, pageUrl, statuses, type Filter, type Page } from "./jobs";
import { JobDialog } from "./JobDialog";
import type { Change, WriteResult } from "./jobWrites";
import mark from "./mark.svg";
import { useRead } from "./useRead";

// Use the same words and icons on the filters and on each row. Color is
// supplementary so the state stays clear without it.
const filters: Filter[] = ["ALL", ...statuses];
const icons = {
  ALL: Layers, PENDING: Clock3, RUNNING: CircleDashed, COMPLETED: CircleCheck, FAILED: CircleX,
};

const date = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const clock = new Intl.DateTimeFormat("en-GB", { timeStyle: "medium", timeZone: "UTC" });

function Timestamp({ value }: { value: string }) {
  const instant = new Date(value);
  return <time dateTime={value}>{date.format(instant)} <span>{clock.format(instant)}</span></time>;
}

type TableProps = {
  page: Page;
  loading: boolean;
  onEdit: (action: Change) => void;
};

function JobTable({ page, loading, onEdit }: TableProps) {
  return (
    <table aria-label="Jobs, newest first">
      <thead>
        <tr>
          <th scope="col">Job ID</th>
          <th scope="col">Job name</th>
          <th scope="col">Status</th>
          <th scope="col" aria-sort="descending">Created (UTC) <ArrowDown size={14} /></th>
          <th scope="col">Last updated (UTC)</th>
          <th scope="col" className="actions">Actions</th>
        </tr>
      </thead>
      <tbody>
        {page.results.map(job => {
          const Icon = icons[job.current_status];
          return (
            <tr key={job.id}>
              <td className="job-id">#{job.id}</td>
              {/* Render untrusted names as text. Isolate bidirectional text from adjacent fields. */}
              <th className="job-name" scope="row"><bdi>{job.name}</bdi></th>
              <td className="job-status">
                <button className="badge" data-tone={job.current_status} disabled={loading}
                        aria-label={`${labels[job.current_status]}, change status of job #${job.id}`}
                        aria-haspopup="dialog"
                        onClick={() => onEdit({ kind: "status", job, status: job.current_status })}>
                  <Icon size={14} /> {labels[job.current_status]} <ChevronDown size={13} />
                </button>
              </td>
              <td className="created"><Timestamp value={job.created_at} /></td>
              <td className="updated"><Timestamp value={job.updated_at} /></td>
              <td className="actions">
                <button className="remove" disabled={loading} aria-haspopup="dialog"
                        aria-label={`Delete job #${job.id}`} title={`Delete job #${job.id}`}
                        onClick={() => onEdit({ kind: "delete", job })}>
                  <Trash2 size={16} />
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

// Only Django knows the next and previous positions. Page numbers would
// imply a fixed ordering across requests while the underlying jobs can change.
type PagerProps = {
  page: Page;
  onMove: (cursor: string | null) => void;
};

function Pager({ page, onMove }: PagerProps) {
  return (
    <div className="pager">
      <button disabled={!page.previous_cursor} onClick={() => onMove(page.previous_cursor)}>
        <ChevronLeft size={16} /> Previous
      </button>
      <button disabled={!page.next_cursor} onClick={() => onMove(page.next_cursor)}>
        Next <ChevronRight size={16} />
      </button>
    </div>
  );
}

export function Dashboard() {
  const [filter, setFilter] = useState<Filter>("ALL");
  const [cursor, setCursor] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [action, setAction] = useState<Change | null>(null);
  const [notice, setNotice] = useState<WriteResult | null>(null);
  const list = useRef<HTMLElement>(null);

  // Only the page URL changes on navigation. Refresh updates both requests.
  const summary = useRead("/api/jobs/summary/", isSummary, revision);
  const jobs = useRead(pageUrl(filter, cursor), isPage, revision);
  const page = jobs.data;
  const title = filter === "ALL" ? "All jobs" : labels[filter] + " jobs";

  function chooseFilter(next: Filter) {
    setNotice(null);
    setFilter(next);
    setCursor(null);
  }

  function edit(next: Change) {
    setNotice(null);
    setAction(next);
  }

  function focusResults() {
    // Return to the new results, even when the original row disappeared.
    list.current?.focus({ preventScroll: true });
    if (list.current && list.current.getBoundingClientRect().top < 0) {
      list.current.scrollIntoView();
    }
  }

  function finish(result: WriteResult) {
    if (action?.kind === "create") {
      // A new job may be hidden by a filter. Show the newest jobs even
      // after a lost reply so the user can check whether it was created.
      chooseFilter("ALL");
    }
    setAction(null);
    setNotice(result);
    // Reload after conflicts and missing replies too. A read can reconcile
    // the view without risking a second write.
    setRevision(value => value + 1);
    focusResults();
  }

  function move(next: string | null) {
    setNotice(null);
    setCursor(next);
    focusResults();
  }

  return (
    <>
      <header className="masthead">
        <div className="container">
          <div className="brand"><img src={mark} alt="" />Rescale</div>
          <span className="workspace"><Monitor size={16} /> Local workspace</span>
        </div>
      </header>

      <main className="container">
        <div className="heading">
          <h1>Job dashboard</h1>
          {summary.data && (
            <span className="as-of">Counts as of {clock.format(new Date(summary.data.as_of))} UTC</span>
          )}
          <button className="refresh" onClick={() => { setNotice(null); setRevision(revision + 1); }}
                  disabled={summary.loading || jobs.loading}>
            <RefreshCw size={16} /> <span>Refresh</span>
          </button>
          <button className="primary" aria-haspopup="dialog" onClick={() => edit({ kind: "create", name: "" })}>
            <Plus size={17} /> New job
          </button>
        </div>

        <div className="filters" role="group" aria-label="Filter by current status">
          {filters.map(status => {
            const Icon = icons[status];
            const count = status === "ALL" ? summary.data?.total_jobs : summary.data?.by_status[status];
            return (
              <button key={status} data-tone={status} aria-pressed={filter === status}
                      onClick={() => chooseFilter(status)}>
                <span className="symbol"><Icon size={21} /></span>
                <span>{labels[status]}<strong>{count?.toLocaleString("en-US") ?? "—"}</strong></span>
              </button>
            );
          })}
        </div>
        {summary.error && (
          <p className="alert" role="alert">
            <TriangleAlert size={17} /> Counts unavailable. {summary.error} Use Refresh to try again.
          </p>
        )}

        <section className="results" ref={list} tabIndex={-1} aria-labelledby="results-title">
          {notice && (
            <div className="notice" role={notice.kind === "saved" ? "status" : "alert"}>
              {notice.kind === "saved" ? <CircleCheck size={18} /> : <TriangleAlert size={18} />}
              {notice.message}
              <button aria-label="Dismiss message" onClick={() => setNotice(null)}><X size={16} /></button>
            </div>
          )}
          <div className="toolbar">
            <h2 id="results-title">{title}</h2>
            <span className="shown" role="status">
              {jobs.loading ? "Loading…" : page && `${page.returned_count} shown`}
            </span>
            {page && <Pager page={page} onMove={move} />}
          </div>
          {jobs.error ? (
            <div className="message" role="alert">
              <TriangleAlert /><strong>Couldn’t load jobs</strong>
              {jobs.error}
              <button onClick={() => setRevision(revision + 1)}>Try again</button>
            </div>
          ) : !page ? (
            <div className="message">Loading jobs…</div>
          ) : page.results.length === 0 ? (
            <div className="message">
              <Inbox />
              <strong>{cursor ? "This page is now empty" : filter === "ALL" ? "No jobs yet" : "No matching jobs"}</strong>
              {!cursor && filter !== "ALL" && <button onClick={() => chooseFilter("ALL")}>Show all jobs</button>}
            </div>
          ) : (
            <JobTable page={page} loading={jobs.loading} onEdit={edit} />
          )}
          {(cursor || page?.next_cursor) && (
            <div className="toolbar bottom">
              {cursor && <button className="first" onClick={() => move(null)}>Back to newest</button>}
              {page && page.results.length > 0 && <Pager page={page} onMove={move} />}
            </div>
          )}
        </section>
      </main>
      {action && <JobDialog initial={action} onCancel={() => setAction(null)} onResult={finish} />}
    </>
  );
}
