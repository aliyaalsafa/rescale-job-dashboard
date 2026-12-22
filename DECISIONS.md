# Design decisions

This log separates requirements from design choices and records why each alternative was rejected.

## Phase 0 review

I checked the backend requirements against the brief and asked for the summary and README to state explicitly that PostgreSQL is required. At that point, Python, Go, and Java were all options.

## Open questions

| Question | What to weigh |
| --- | --- |
| How will tests start from a clean checkout? | Account for database readiness, schema setup, test isolation, and a real MCP client call. |

## Decision log

### Decision 1 — Python with Django and Django REST Framework (DRF) · 2026-12-21

**Context and choice.** The brief requires PostgreSQL. I chose Django and DRF because I know Python and want to spend more time on job history and safe agent access. Django provides the database tools and schema migrations. DRF handles API requests, input validation, and formatting the results.

**Rejected alternatives**

- **FastAPI with SQLAlchemy and Alembic** offers explicit request handling, but would require wiring together the database sessions and migration tools. Django already integrates those pieces.
- **Go** offers explicit control over database access, but would involve more manual work for these four endpoints and take me outside Python.
- **Java with Spring Boot** has strong database support. For four endpoints, its project configuration and Java tooling offered little advantage over staying with Python.

**Tradeoff.** Django is new to me. Its Python syntax can hide database calls, especially when formatting a list of jobs. I want to be able to trace a request from the API to the SQL it runs.

**Planned verification.** Check that the list returns each job once with its latest status. Compare the number of database queries for one job and a full page. Decision 1.1 covers how to check the work PostgreSQL does within each query.

### Decision 1.1 — Store `Job.current_status` and keep the full history · 2026-12-21

**Status.** Approved for implementation, pending verification on seeded data.

**Choice.** Keep every status change in `JobStatus`. Store a copy of the latest status on `Job` so the dashboard can filter jobs directly and the MCP server can count current statuses without reading the history. Use the history for questions about events during a time window.

**Why the recommendation changed.** The initial comparison focused on a page of 25 jobs. Counting or filtering across millions of jobs changes the tradeoff.

- A correlated subquery can look up the latest status for just the jobs on an unfiltered page. A global count could require one history lookup for every job.
- PostgreSQL's `DISTINCT ON` can pick the latest entry per job in one ordered pass. A global count may still read the full history, which grows with every status change.

**Consistency and cost.** The stored value must match the latest history entry. Create a job and its initial `PENDING` entry in one transaction. For changes, use one shared write path that locks the job, appends the history entry, and updates the job in the same transaction. This adds work to writes. An exact global count still has to examine all jobs unless we maintain separate totals.

**Before finalizing.** Run `EXPLAIN (ANALYZE, BUFFERS)` on representative seeded PostgreSQL data for an ordinary page, a status-filtered page, counts by current status, and a 24-hour event report. Record the dataset size, rows scanned, execution time, and buffer reads. Compare the main queries with the history-based alternatives. Test rollback and concurrent changes, then verify the stored status against the latest history entry. A small demo seed alone cannot establish performance at five million jobs.

### Decision 2 — React with TypeScript, Vite, and plain CSS · 2026-12-21

**Choice.** React components will render the table, forms, and feedback. React's built-in hooks will track the visible jobs and pending actions. The browser's Fetch API will call Django. Vite will run the development server and build the frontend. Plain CSS will handle layout, focus states, and visual styling.

**Why TypeScript.** A job appears in several places. One shared description of its fields and allowed statuses lets the type checker flag mistakes such as reading `status` instead of `current_status` or sending `COMPLETE` instead of `COMPLETED`. JavaScript would require less setup, but would lose these checks. Incoming API data still needs validation at runtime.

**Alternatives considered.** Vanilla JavaScript would require manual coordination of table updates, errors, and loading states. Vue could handle the same design, with no clear advantage for these interactions. Django templates with HTMX would add HTML responses alongside the required JSON API. A separate state library or component kit adds concepts we can avoid for one dashboard.

**Review approach.** Frontend development is outside my specialty, so I'll review the code as we build. I've asked for an explanation of each component's role and each new TypeScript feature when it first appears, including what mistake it helps catch. The dashboard should still feel polished and work well with a keyboard.

**Planned verification.** Run the TypeScript checker separately from the Vite build. Exercise creation, status changes, deletion, and API failures, including how the UI recovers after a failed request.

### MCP summary — Start with live aggregation · 2026-12-21

**Choice.** On each summary request, have PostgreSQL group jobs by `current_status` and count them in one query. Derive the total from those counts so the breakdown and total reflect the same database snapshot. The agent receives the counts without having to download pages of jobs.

**Tradeoff.** This gives exact counts at query time and keeps writes simple. Each global summary still scans all jobs or the corresponding index entries. A cache can serve stale counts, a materialized view needs refreshing, and maintaining counters adds work to every create, status change, and delete.

**When to revisit caching.** Benchmark the live query on representative seeded data using the plan checks in Decision 1.1. Measure both a single request and repeated requests. If repeated scans cause unacceptable delays or database load, compare a short-lived cache with the live baseline and decide how much staleness is acceptable.

### Decision 3 — The MCP server calls Django's REST API · 2026-12-21

**Choice.** Both the dashboard and the MCP server will call Django over HTTP. Django owns validation, status rules, and transactions. The MCP server decides which operations an agent can request through its tools and limits their inputs and outputs. It needs no PostgreSQL credentials. The transport between the agent and the MCP server is a separate decision.

**Write safety.** The dashboard can call `DELETE /api/jobs/<id>/` to remove a job and its entire status history. MCP will expose neither a delete tool nor a generic HTTP tool that could issue the same request. This limits what agents can do through MCP. Direct REST access is a separate permissions question. Decision 4 defines the limits on MCP status changes.

**Rejected alternatives**

- **Import Django services into the MCP process.** This would reuse the same Python functions and save an HTTP call. It would also require Django initialization and database credentials in the MCP container, allowing code there to bypass the API's checks.
- **Query PostgreSQL independently from MCP.** Direct SQL would give the server control over its queries. It would also create a second place to enforce status rules and keep `Job.current_status` in sync with history.

**Tradeoffs.** Each tool call depends on the backend and adds an HTTP request. If a write times out, it may already have committed. Avoid blindly retrying it. For summaries, Django will return aggregate counts in one response so MCP never needs to fetch every page.

**Planned verification.** Call an allowed write through an MCP client and check the result through REST and in the history. Verify the tool list excludes deletion, test that a delete request through MCP leaves the job intact, and separately confirm that dashboard deletion removes the job and its history.

### Decision 4 — Job schema, indexes, and status changes · 2026-12-21

**Schema.** Use two tables with generated 64-bit integer primary keys. Django assigns timestamps in UTC. A job can have many status entries.

| Table | Fields and rules |
| --- | --- |
| `Job` | `id`, `name`, `current_status`, `created_at`, `updated_at`. Trim names, reject blank names, and allow duplicate names up to 255 characters. |
| `JobStatus` | `id`, `job_id` referencing `Job`, `status_type`, `timestamp`. Append each change and remove the history when the job is deleted. For equal timestamps, the higher history ID wins. |

Use 16-character text fields for both statuses. Django and database checks will limit values to `PENDING`, `RUNNING`, `COMPLETED`, and `FAILED`. Enforce nonblank names in both layers. Text keeps the stored values readable. Job IDs distinguish runs with the same name.

**Indexes to verify on seeded data**

| Table | Index | Purpose |
| --- | --- | --- |
| `Job` | `(created_at DESC, id DESC)` | List newest jobs first with a stable order. |
| `Job` | `(current_status, created_at DESC, id DESC)` | List the newest jobs in a particular status. |
| `JobStatus` | `(job_id, timestamp DESC, id DESC)` | Fetch one job's history, newest entry first. |
| `JobStatus` | `(timestamp)` | Read events in a time window across jobs. |

Keep Django's default `job_id` index as well. It overlaps with the history index and adds storage and write overhead, but removing it would add configuration without a measured benefit. Use the benchmarks in Decision 1.1 before finalizing the index choices.

**One Django function, two policies.** The regular REST API and dashboard allow any change between recognized statuses so reviewers can edit a job freely. The MCP write tool can only advance a job. It cannot move backward, reopen a `COMPLETED` or `FAILED` job, or switch between those outcomes. Django selects the policy and enforces it in the same function for both paths. Keep the transition rules out of the frontend and MCP server.

**Status update order**

1. Start a transaction and lock the job row. Read the current status under that lock.
2. When supplied, compare `expected_status` with the locked row's status. Decision 5 makes this field mandatory for MCP and optional for regular PATCH requests. On mismatch, return `409 Conflict` without writing, even if the requested target already matches the job.
3. If the target already equals the current status after the check, report success without changing `updated_at` or appending history.
4. Check the caller's transition policy. Reject a disallowed change without writing.
5. Append the new history entry and update `current_status` and `updated_at` together. Commit both or roll back both.

**Tradeoff.** A lock serializes writers, but a caller may have read the job much earlier. Comparing `expected_status` catches a different current value without adding a version field. It cannot detect a change away from the expected state and back again. A version counter would catch that case at the cost of another field to maintain.

**Planned verification.** Exercise every transition through both paths. Test equal timestamps, repeated requests, and competing writes from the same starting status. Check that a mismatched expectation returns 409, that denied writes leave history untouched, and that the stored status always matches the latest entry.

### Decision 5 — Cursor pagination and separate status endpoints · 2026-12-21

**Pagination.** Use cursors for `GET /api/jobs/`, ordered by `created_at` descending and then `id` descending. The ID breaks ties when jobs share a creation time. Continue from the last position and reset the cursor when filters change. Page requests do not need a global count. The summary query handles totals separately.

**Tradeoff.** Page numbers and offsets allow jumping to an arbitrary page, but deep pages make PostgreSQL process skipped rows. Cursors support next and previous navigation. Results remain live, so a status change can move a job into or out of a filtered list between requests.

**Status changes.** Both routes call the shared Django function in Decision 4. The route determines the policy. The caller cannot select a policy through an input field.

| Route | `expected_status` | Allowed changes |
| --- | --- | --- |
| `PATCH /api/jobs/<id>/` | Optional | Any recognized status, including reopening a finished job. A reviewer can send just `status`. |
| `POST /api/jobs/<id>/advance/` | Required | Only `PENDING → RUNNING`, `RUNNING → COMPLETED`, or `RUNNING → FAILED`. |

The MCP tool calls only the advance route for writes. It cannot skip the running step, move backward, or change a terminal outcome. A missing or invalid expectation on this route fails validation before any write. For either route, a valid expectation that differs from the locked row returns `409 Conflict`. A plain PATCH still takes the lock but can overwrite a change made since the caller last read the job.

**Alternatives.** Requiring an expectation on every PATCH would complicate manual review. Making it optional for MCP would let an agent act on stale data without a check. A caller-supplied role could select the wrong policy. Separate service credentials could enforce access across endpoints, but would require a broader authentication design. The dedicated route limits what the MCP tool can request. It does not restrict anyone who can independently call the regular API.

**Planned verification.** Page through jobs with equal creation times and check for omissions and duplicates on a fixed dataset. Test PATCH with and without an expectation, a missing expectation on advance, competing writes, and every allowed and rejected transition. Verify that failed requests leave both tables unchanged.

### Decision 6 — Official Python MCP SDK, Streamable HTTP, and five tools · 2026-12-21

**Choice.** Run the MCP server as its own Compose service. The official Python SDK supports both the server and the test client. Streamable HTTP lets a reviewer's agent and our integration tests connect to the running service by URL. The MCP server calls Django over REST.

**Tool scope.** Publish the [tool descriptions and annotations](README.md#tools-and-results) through MCP discovery. Mark `list_jobs`, `get_job`, `get_job_summary`, and `get_job_activity` with `readOnlyHint=true` and use only read endpoints for them. Mark `advance_job` with `readOnlyHint=false`. It is the only write. Keep job names as untrusted data, including when they resemble instructions.

**Report tool contract.** Hosts may add a server prefix to tool names. Use the names discovered on the configured Rescale jobs server.

| Tool | Inputs | Required outputs |
| --- | --- | --- |
| `get_job_summary` | None | `as_of` (UTC observation time), `total_jobs`, and `by_status` (current job counts) |
| `get_job_activity` | `hours` only, default 24 | `window_start` and `window_end` (UTC timestamps), `events` (counts by status), `distinct_jobs_failed`, `recent_failures`, and `recent_failures_truncated` |

Compute the activity bounds once per call. Use the same inclusive start and exclusive end for all counts and examples. Return both bounds as output only. The summary and activity calls may run at different times, so the summary's `as_of` describes only the current snapshot.

**Alternatives.** With stdio each client would need a command to launch the server. HTTP fits our running Compose stack but adds a listening port, so keep the published port local and validate request origins. A second language or a hand-written MCP implementation adds work for a team already using Python. Mirroring REST would expose unnecessary writes. A minimal list-and-advance pair would force the agent to page through jobs to answer aggregate questions.

**Recent failures for the report.** Prefer adding a capped list to the existing activity result over a sixth tool. Filtering the current list by `FAILED` misses jobs that recovered and can include old failures outside the window. Django should compute the full counts and the examples from the same window and database snapshot. Group failure events by job ID, keep each job's latest failure, sort newest first with job ID as a tie-breaker, then take up to 10. Apply the limit only to the examples. Fetch names and current statuses together for those jobs. The cap limits the response size, while the aggregate still needs to examine the relevant history.

**One step per request.** Each `advance_job` call targets one job and sends at most one request to `/advance/`. A conflict ends the attempt. Never substitute a new `expected_status` and retry. For an instruction to complete a pending job, obtain confirmation for the intermediate step under Decision 7. If approved, move only to `RUNNING` and stop. Completion requires a separate instruction.

**Enforcement and verification.** The server can reject a skip in one call. Two individually legal calls do not reveal whether the user approved both. Verify discovery and annotations when connecting the agent. Use the test split in Decision 7 to distinguish server checks from observed agent behavior.

### Decision 7 — Untrusted names, write confirmation, and testing · 2026-12-21

**Job names.** Keep the full stored name for REST and the dashboard. Across MCP list, detail, and activity results, expose only `untrusted_job_name` and `name_truncated` for the name. Replace line breaks and unsafe controls with spaces, remove bidirectional formatting controls, preserve ordinary Unicode, then cap the result at 80 characters. Set the flag when truncation occurs. This limits exposure but cannot prevent prompt injection. Keyword stripping can miss paraphrases and damage legitimate names. Omitting all names would make the health report harder to use.

**Targets.** Only one positive `job_id` may identify a write target. Reject names and arrays as selectors. Two jobs can share a name or an 80-character prefix, and one page cannot establish uniqueness. If the user provided only a name, resolve the ID with them before seeking approval for a change.

**Confirmation.** Every MCP write requires approval for the job ID, current status, and new status. When the host is known to present all three and require approval, use that prompt alone. If the prompt is missing, incomplete, or uncertain, the tool description instructs the agent to ask once in chat and wait for explicit approval. Always honor host controls. A refusal or no response means no write. Read tools need no additional confirmation under this policy.

**Enforcement limits.** The host can block a dispatch. Tool descriptions guide the agent and cannot enforce a decision. Django validates the transition and expected status but has no evidence of human intent. A model-supplied `confirmed` flag would offer no proof. A separate approval service would add infrastructure beyond this local take-home.

**Uncertain writes.** After a timeout, use one read-only `get_job` check if possible. Report what is observable and leave the original outcome unconfirmed. Never automatically repeat the write. A new attempt requires fresh confirmation.

**Verification split.** The [planned `make test` suite](README.md#automated-tests) covers an instruction in a job name, invalid transitions, a stale-status 409, and input validation through an MCP client, plus a small sanitizer unit test. [Real-agent evaluations](EVALS.md) cover agent choices, host prompts, and timeout handling. Earlier verification notes also include development checks and benchmarks outside `make test`.

### Decision 8 — Read-only health report and repeatable sample data · 2026-12-21

**Status.** Design approved. The [skill](skills/job-health-report/SKILL.md) and [Codex installation steps](README.md#install-the-skill-in-codex-cli) are documented. Seed execution, live agent checks, and benchmarks await implementation.

**Skill.** Use the two read tools in Decision 6 for requests such as “health report”, “show recent job failures”, and “how are my jobs doing?” Never propose changing any job. A failure investigation would require logs we do not store. A lifecycle demo would introduce writes into a reporting task.

**Report format.** Lead with the UTC activity interval and failure events versus distinct jobs. Follow with a status table separating current counts from 24-hour events, then a failures table with names in Markdown code spans. Limit recovery claims to the displayed jobs. End with a one-line caveat about truncation or the difference between current and historical failures.

**One rolling window.** The server determines the end of the report. The activity tool accepts only `hours`. A caller-selected end time and a second clock mode would complicate validation and testing. Capture one UTC reference instant per seed. Keep all recent events 1 to 8 hours before it and all older events at least 48 hours before it. The untouched data gives stable counts and example order for 16 hours after that instant. Reseeding refreshes the timestamps.

**Verified design totals.** The [sample mix](EVALS.md#sample-mix) has 117,000 older jobs and 3,000 recent jobs. The older jobs contribute 351,000 history entries and the recent ones contribute 7,806, for 358,806 entries in total. Job 83 belongs to the 1,200 older failed jobs. Ten recent jobs remain failed. Jobs 71 and 72 recovered, and job 71 failed twice. That gives 1,210 currently failed jobs and 13 recent failures across 12 distinct jobs.

**Seed and reseed safeguards**

1. `make seed` loads an empty database and leaves existing data alone. `make reseed` must first print the target database, the number of jobs and history entries it would delete, and a warning that this includes manual entries. Refuse to delete anything unless `CONFIRM=1` is supplied. With confirmation, print the same warning before deleting.
2. Make replacement and loading one transaction. Assign deterministic IDs and populate both tables in batches with Django's `bulk_create`. Keep the ID sequences ready for subsequent user-created records. Batching is easier to review than a separate PostgreSQL loader. Row-by-row inserts would add avoidable overhead.
3. The bulk load bypasses our normal status-change function. Before committing, check **every job** against its newest history entry ordered by timestamp and then ID, both descending. Include jobs with no history in the check. Roll back on any missing history, mismatch, or incorrect count. A failed replacement must preserve the previous data.
4. After commit, run `VACUUM ANALYZE` on both tables. Print the seed reference time, expected and observed totals by status, job and history counts, distinct recent failures, recent example IDs, and both integrity-check counts. Report any maintenance failure separately from the committed load.

**Performance.** The default dataset has 120,000 jobs. Keep a five-million-job scale run optional and separate from `make test`. Publish results in the README only for runs we actually measured.

## Template for future decisions

Use the following template for each decision. Move the corresponding question out of the open list once resolved.

### [Date] — [Decision title]

- **Context** — What problem or constraint prompted the choice?
- **Choice** — What did we decide, and why?
- **Rejected alternatives** — What else did we consider, and why did we pass on each option?
- **Tradeoffs** — What do we gain, and what limitation do we accept?
- **Verification** — What test or observation supports the choice? What would cause us to revisit it?
