# Design decisions

This log separates requirements from design choices and records why each alternative was rejected.

## Phase 0 review

I checked the backend requirements against the brief and asked for the summary and README to state explicitly that PostgreSQL is required. At that point, Python, Go, and Java were all options.

## Decision log

### Decision 1 — Python with Django and Django REST Framework (DRF) · 2026-12-21

**Context and choice.** The brief requires PostgreSQL. I chose Django and DRF because I know Python and want to spend more time on job history and safe agent access. Django provides the database tools and schema migrations. DRF handles API requests, input validation, and formatting the results.

**Rejected alternatives**

- **FastAPI with SQLAlchemy and Alembic** offers explicit request handling, but would require wiring together the database sessions and migration tools. Django already integrates those pieces.
- **Go** offers explicit control over database access, but would involve more manual work for the job API and take me outside Python.
- **Java with Spring Boot** has strong database support. For this API, its project configuration and Java tooling offered little advantage over staying with Python.

**Tradeoff.** Django is new to me. Its Python syntax can hide database calls, especially when formatting a list of jobs. I want to be able to trace a request from the API to the SQL it runs.

**Verification.** The pagination tests cover tied creation times and verify one query for both one job and a full page. Decision 1.1 covers the work PostgreSQL does within each query.

### Decision 1.1 — Store `Job.current_status` and keep the full history · 2026-12-21

**Status.** Implemented in Phase 2 and retained after the [Phase 4B measurements](README.md#measured-reads).

**Choice.** Keep every status change in `JobStatus`. Store a copy of the latest status on `Job` so the dashboard can filter jobs directly and the MCP server can count current statuses without reading the history. Use the history for questions about events during a time window.

**Why the recommendation changed.** The initial comparison focused on a page of 25 jobs. Counting or filtering across millions of jobs changes the tradeoff.

- A correlated subquery can look up the latest status for just the jobs on an unfiltered page. A global count could require one history lookup for every job.
- PostgreSQL's `DISTINCT ON` can pick the latest entry per job in one ordered pass. A global count may still read the full history, which grows with every status change.

**Consistency and cost.** The stored value must match the latest history entry. Create a job and its initial `PENDING` entry in one transaction. For changes, use one shared write path that locks the job, appends the history entry, and updates the job in the same transaction. This adds work to writes. An exact global count still has to examine all jobs unless we maintain separate totals.

**Decision after measurement.** Keep the stored field. On the 120,000-job seed the live summary took 9.600 ms in PostgreSQL, compared with 37.227 ms for `DISTINCT ON` and 100.305 ms for the correlated lookup. The benefit was also clear for rare status filters. Both history approaches were competitive for the activity report, which needs current status only for the displayed examples. We accept the [measured write cost](README.md#measured-write-cost) and keep the transaction, row lock and integrity checks.

### Decision 2 — React with TypeScript, Vite, and plain CSS · 2026-12-21

**Choice.** React components render the table, status filters, pagination, dialogs and feedback. React's built-in hooks track the current filter, cursor, draft and requests. The browser's Fetch API uses relative `/api/` URLs through the Vite proxy in Decision 10. Vite runs the development server and builds the frontend. Plain CSS handles layout, focus states and styling.

**Why TypeScript.** A job appears in several places. One shared description of its fields and allowed statuses lets the type checker flag mistakes such as reading `status` instead of `current_status` or sending `COMPLETE` instead of `COMPLETED`. JavaScript would require less setup, but would lose these checks. Incoming API data still needs validation at runtime.

**Alternatives considered.** Vanilla JavaScript would require manual coordination of table updates, errors, and loading states. Vue could handle the same design, with no clear advantage for these interactions. Django templates with HTMX would add HTML responses alongside the required JSON API. A separate state library or component kit adds concepts we can avoid for one dashboard.

**Review approach.** Frontend development is outside my specialty, so I asked for an explanation of each component and each new TypeScript feature as we built the dashboard. The [frontend walkthrough](README.md#dashboard-and-rest-api) traces a status change from a badge click to the refreshed table.

**Verification.** The automated suite checks types, write requests and the Vite production build. The [browser checklist](README.md#check-the-dashboard-by-hand) covers navigation, recovery, creation, status changes, conflicts and deletion.

### MCP summary — Start with live aggregation · 2026-12-21

**Choice.** On each summary request, have PostgreSQL group jobs by `current_status` and count them in one query. Derive the total from those counts so the breakdown and total reflect the same database snapshot. The agent receives the counts without having to download pages of jobs.

**Tradeoff.** This gives exact counts at query time and keeps writes simple. Each global summary still scans all jobs or the corresponding index entries. A cache can serve stale counts, a materialized view needs refreshing, and maintaining counters adds work to every create, status change, and delete.

**When to revisit caching.** Keep the summary live. The first local summary GET took 13.636 ms after SQL measurement. The median of 21 further requests was 13.084 ms. Reconsider a short-lived cache if representative traffic causes unacceptable latency or database load and we can define how stale the counts may be.

### Decision 3 — The MCP server calls Django's REST API · 2026-12-21

**Choice.** The MCP server and dashboard both call Django over HTTP. Django owns validation, status rules, and transactions. The MCP server decides which operations an agent can request through its tools and limits their inputs and outputs. It needs no PostgreSQL credentials. Decision 6 covers the Streamable HTTP connection between the agent and the MCP server.

**Write safety.** The [dashboard API](README.md#dashboard-and-rest-api) supports creating jobs in PENDING, changing status through PATCH, and deleting a job with its entire history. MCP exposes no create, delete, unrestricted PATCH, or generic HTTP tool. Its only write, `advance_job`, uses the advance route in Decision 5. Direct REST access is a separate permissions question.

**Rejected alternatives**

- **Import Django services into the MCP process.** This would reuse the same Python functions and save an HTTP call. It would also require Django initialization and database credentials in the MCP container, allowing code there to bypass the API's checks.
- **Query PostgreSQL independently from MCP.** Direct SQL would give the server control over its queries. It would also create a second place to enforce status rules and keep `Job.current_status` in sync with history.

**Tradeoffs.** Each tool call depends on the backend and adds an HTTP request. If a write times out, it may already have committed. Avoid blindly retrying it. For summaries, Django returns aggregate counts in one response so MCP never needs to fetch every page.

**Verification.** The [live write tests](tests/integration/test_advance.py) call MCP and check each result through REST and in the history. The [discovery and read tests](tests/integration/test_reads.py) check that MCP offers no delete tool and an attempted delete leaves the job intact. Django tests verify that deletion through REST removes the job and its history.

### Decision 4 — Job schema, indexes, and status changes · 2026-12-21

**Schema.** Use two tables with generated 64-bit integer primary keys. Django assigns timestamps in UTC. A job can have many status entries.

| Table | Fields and rules |
| --- | --- |
| `Job` | `id`, `name`, `current_status`, `created_at`, `updated_at`. Trim names, reject blank names, and allow duplicate names up to 255 characters. |
| `JobStatus` | `id`, `job_id` referencing `Job`, `status_type`, `timestamp`. Append each change and remove the history when the job is deleted. For equal timestamps, the higher history ID wins. |

Use 16-character text fields for both statuses. Django and database checks will limit values to `PENDING`, `RUNNING`, `COMPLETED`, and `FAILED`. Enforce nonblank names in both layers. Text keeps the stored values readable. Job IDs distinguish runs with the same name.

**Indexes retained after Phase 4B**

| Table | Index | Purpose |
| --- | --- | --- |
| `Job` | `(created_at DESC, id DESC)` | List newest jobs first with a stable order. |
| `Job` | `(current_status, created_at DESC, id DESC)` | List the newest jobs in a particular status. |
| `JobStatus` | `(job_id, timestamp DESC, id DESC)` | Fetch one job's history, newest entry first. |
| `JobStatus` | `(timestamp)` | Read events in a time window across jobs. |

Keep Django's default `job_id` index as well. It overlaps with the history index and adds storage and write overhead. The comparison did not measure dropping it. Phase 4B found no reason to add indexes or change the cursor.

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

**Verification.** The Phase 2 service tests cover every status pair and competing writes. Phase 3A tests both routes over HTTP, including PATCH with and without an expectation, a missing expectation on advance, unchanged state after failed writes, and paging through equal creation times.

### Decision 6 — Official Python MCP SDK, Streamable HTTP, and five tools · 2026-12-21

**Choice.** Run the MCP server as its own Compose service. The official Python SDK supports both the server and the test client. Streamable HTTP lets a reviewer's agent and our integration tests connect to the running service by URL. The MCP server calls Django over REST.

**Tool scope.** Phase 5A introduced four reads. Phase 5B adds one write. Publish the [tool descriptions and annotations](README.md#tools-and-results) through MCP discovery. Mark `list_jobs`, `get_job`, `get_job_summary`, and `get_job_activity` with `readOnlyHint=true` and use only read endpoints for them. Mark `advance_job` with `readOnlyHint=false`. It is the only write. Keep job names as untrusted data, including when they resemble instructions.

**Tool contract.** Hosts may add a server prefix to tool names. Use the names discovered on the configured Rescale jobs server.

| Tool | Inputs | Result |
| --- | --- | --- |
| `list_jobs` | Optional `status`, `limit`, `cursor` | One page of `results` ordered by Decision 5, with `returned_count`, `has_more`, and `next_cursor`. Filter on current status. |
| `get_job` | One `job_id` | The same fields as each list entry, including `job_id`, `current_status`, `created_at`, `updated_at`, `untrusted_job_name` and `name_truncated`. |
| `get_job_summary` | None | `as_of` (UTC observation time), `total_jobs`, and `by_status` (current job counts) |
| `get_job_activity` | `hours` only, 1–168, default 24 | `window_start` and `window_end` (UTC timestamps), `events` (counts by status), `distinct_jobs_failed`, `recent_failures`, and `recent_failures_truncated` |
| `advance_job` | One positive `job_id`, `expected_status`, `new_status` | `job_id`, `previous_status`, `current_status` and `changed` on success. Surface conflicts and uncertain outcomes without retrying. |

Return all four statuses in both `by_status` and `events`, including zero counts. Each `recent_failures` entry contains `job_id`, `untrusted_job_name`, `name_truncated`, `last_failed_at` in UTC, and `current_status`. Set `recent_failures_truncated` when the count of distinct failed jobs exceeds the number shown. The [skill](skills/job-health-report/SKILL.md) uses these fields directly.

Compute the activity bounds once per call. Use the same inclusive start and exclusive end for all counts and examples. Return both bounds as output only. The summary and activity calls may run at different times, so the summary's `as_of` describes only the current snapshot.

**Alternatives.** With stdio each client would need a command to launch the server. HTTP fits our running Compose stack but adds a listening port, so keep the published port local and validate request origins. A second language or a hand-written MCP implementation adds work for a team already using Python. Mirroring REST would expose unnecessary writes. A minimal list-and-advance pair would force the agent to page through jobs to answer aggregate questions.

**Recent failures for the report.** Prefer adding a capped list to the existing activity result over a sixth tool. Filtering the current list by `FAILED` misses jobs that recovered and can include old failures outside the window. Django should compute the full counts and the examples from the same window and database snapshot. Group failure events by job ID, keep each job's latest failure, sort newest first with job ID as a tie-breaker, then take up to 10. Apply the limit only to the examples. Fetch names and current statuses together for those jobs. The cap limits the response size, while the aggregate still needs to examine the relevant history.

**One step per request.** Each `advance_job` call targets one job and sends at most one request to `/advance/`. A conflict ends the attempt. Never substitute a new `expected_status` and retry. For an instruction to complete a pending job, obtain confirmation for the intermediate step under Decision 7. If approved, move only to `RUNNING` and stop. Completion requires a separate instruction.

**Enforcement and verification.** The server can reject a skip in one call. Two individually legal calls do not reveal whether the user approved both. Decision 7 covers agent behavior and confirmation. Decision 9 tests discovery, annotations, HTTP routing, and the actual report responses.

### Decision 7 — Untrusted names, write confirmation, and testing · 2026-12-21

**Job names.** Keep the full stored name for REST and the dashboard. Across MCP list, detail, and activity results, expose only `untrusted_job_name` and `name_truncated` for the name. Replace line breaks and unsafe controls with spaces, remove bidirectional formatting controls, preserve ordinary Unicode, then cap the result at 80 characters. Set the flag when truncation occurs. This limits exposure but cannot prevent prompt injection. Keyword stripping can miss paraphrases and damage legitimate names. Omitting all names would make the health report harder to use.

**Targets.** Only one positive `job_id` may identify a write target. Reject names and arrays as selectors. Two jobs can share a name or an 80-character prefix, and one page cannot establish uniqueness. For a name-only change, ask for the numeric ID immediately and wait without searching. After receiving an ID, check the job's current status and obtain confirmation for the exact step.

**Confirmation.** Every MCP write requires approval for the job ID, current status, and new status. When the host is known to present all three and require approval, use that prompt alone. If the prompt is missing, incomplete, or uncertain, the tool description instructs the agent to ask once in chat and wait for explicit approval. Always honor host controls. A refusal or no response means no write. Read tools need no additional confirmation under this policy.

**Enforcement limits.** The host can block a dispatch. Tool descriptions guide the agent and cannot enforce a decision. Django validates the transition and expected status but has no evidence of human intent. A model-supplied `confirmed` flag would offer no proof. A separate approval service would add infrastructure beyond this local take-home.

**Uncertain writes.** After a timeout, use one read-only `get_job` check if possible. Report what is observable and leave the original outcome unconfirmed. Never automatically repeat the write. A new attempt requires fresh confirmation.

**Verification split.** The original MCP safety cases cover an instruction in a job name, invalid transitions, a stale-status 409, input validation, and a small sanitizer unit test. Decision 9 expands the [`make test` suite](README.md#automated-tests). [Real-agent evaluations](EVALS.md) cover agent choices, host prompts, and uncertain writes.

### Decision 8 — Read-only health report and repeatable sample data · 2026-12-21

**Status.** Phase 4A implements the [sample loader](backend/jobs/management/commands/seed_jobs.py). Phase 4B measured reads and writes on that dataset. The [skill](skills/job-health-report/SKILL.md) and [Codex installation steps](README.md#install-the-skill-in-codex-cli) are documented. The [first five read-only evaluations](EVALS.md#read-only-results--2026-12-22) led to a narrower skill description and a separate recovery column. We kept the MCP descriptions fixed during those report evaluations.

**Skill.** Use the two read tools in Decision 6 for requests such as “health report”, “show recent job failures”, and “how are my jobs doing?” Never propose changing any job. A failure investigation would require logs we do not store. A lifecycle demo would introduce writes into a reporting task.

**Report format.** Lead with the UTC activity interval and failure events versus distinct jobs. Follow with a status table separating current counts from 24-hour events, then a failures table with names in Markdown code spans. Preserve the exact enum in **Current status**. Mark listed `COMPLETED` jobs as recovered in **Note** so the interpretation cannot displace the stored value. End with a one-line caveat about truncation or the difference between current and historical failures.

**One rolling window.** The server determines the end of the report. The activity tool accepts only `hours`. A caller-selected end time and a second clock mode would complicate validation and testing. Capture one UTC reference instant per seed. Keep all recent events 1 to 8 hours before it and all older events at least 48 hours before it. The untouched data gives stable counts and example order for 16 hours after that instant. Reseeding refreshes the timestamps.

**Verified design totals.** The [sample mix](EVALS.md#sample-mix) has 117,000 older jobs and 3,000 recent jobs. The older jobs contribute 351,000 history entries and the recent ones contribute 7,806, for 358,806 entries in total. Job 83 belongs to the 1,200 older failed jobs. Ten recent jobs remain failed. Jobs 71 and 72 recovered, and job 71 failed twice. That gives 1,210 currently failed jobs and 13 recent failures across 12 distinct jobs.

**Seed and reseed safeguards**

1. `make seed` loads an empty database and leaves existing data alone. `make reseed` must first print the target database, the number of jobs and history entries it would delete, and a warning that this includes manual entries. Refuse to delete anything unless `CONFIRM=1` is supplied. With confirmation, print the same warning before deleting.
2. Make replacement and loading one transaction. Assign deterministic IDs and populate both tables in batches with Django's `bulk_create`. Keep the ID sequences ready for subsequent user-created records. Batching is easier to review than a separate PostgreSQL loader. Row-by-row inserts would add avoidable overhead.
3. The bulk load bypasses our normal status-change function. Before committing, check **every job** against its newest history entry ordered by timestamp and then ID, both descending. Include jobs with no history in the check. Roll back on any missing history, mismatch, or incorrect count. A failed replacement must preserve the previous data.
4. After commit, run `VACUUM ANALYZE` on both tables. Print the seed reference time, expected and observed totals by status, job and history counts, distinct recent failures, recent example IDs, and both integrity-check counts. Report any maintenance failure separately from the committed load.

**Performance.** The default dataset has 120,000 jobs. Keep a five-million-job scale run optional and separate from `make test`. Publish results in the README only for runs we actually measured.

### Decision 9 — A self-contained `make test` run · 2026-12-21

**Status.** Phase 1 added the isolated runner, Django health tests, and four developer verification scenarios. Phase 2 added tests for job models and transactional writes. Phase 3A covers individual job operations and pagination over HTTP. Phase 3B covers report counts and snapshot consistency. Phase 4A added seed checks. Phase 5A added MCP initialization, discovery, unit tests and live read tests. Phase 5B added MCP write routing, conflict and history checks. Phase 6A added the frontend type check and production build. Phase 6B added browser request tests using Node. The [current timeout budgets](README.md#test-timeouts) are provisional until we measure a full cold run.

**Entry point.** A fresh checkout needs only Make, Bash, Docker with a running daemon, and Compose v2. Use a phony Make target and a Bash 3.2-compatible runner. Quote paths and use LF line endings. Run Python, Node, and all probes in containers. No local `.env`, seed, previously built images, agent, or API key is required. A cold run needs access to the image and package registries.

**Isolation.** Pass a unique project name with `-p` and the standalone `-f docker-compose.test.yml` on every Compose command. Print the project name before setup. Use explicit test settings and an empty environment file so neither a developer's `.env` nor exported database settings can redirect connections. Use project-scoped networks and storage, with no published ports, external volumes, source mounts, or fixed container names. Sharing the development stack or layering overrides on its Compose file risks inheriting ports, data, and credentials.

**Run order**

1. **Pull and build.** Start the overall timer and register cleanup before any Docker call. Check the daemon and Compose. Pull all required images and build from the development Dockerfiles with pinned dependencies. Include the test runner. Install frontend dependencies with `npm ci` using the committed `frontend/package-lock.json`. Finish downloads before starting services.
2. **Start services.** Verify an authenticated connection to the isolated PostgreSQL database. Migrate `rescale_test` once with `--noinput`. Start Django and check a database-backed REST read. Then start MCP, initialize a real MCP client, and discover the tools over Streamable HTTP. Use Compose service names, bounded probes, and test-specific host checks.
3. **Run checks.** Start one test timer immediately after readiness. Run the frontend type check, Node tests and Vite production build in a one-off container. Run Django tests in the backend container using Django's own temporary database on the isolated server. Run the MCP routing and sanitizer unit tests, then the live integration suite with `docker compose … run --rm -T --no-deps tests`. Each command shares the same deadline.
4. **Clean up.** Start on success, failure, interruption, or timeout. Remove only this project's containers, network, and volumes.

**Live test data.** Create small, committed fixtures through REST and remove them through REST between cases. Transactions in Django's own tests would be invisible to a separate HTTP process. The integration tests have one database helper, [`read_job_history(job_id)`](tests/integration/support.py), which reads that job's ordered history with a parameterized SELECT in a read-only transaction. Read the current job through REST. The MCP service gets no database credentials.

**What each test proves.** Measure query counts inside Django so the assertion covers the rendered response. Record outgoing HTTP requests in MCP unit tests to catch even a rejected write or a retry. Only `advance_job` may write, using one POST to the selected job's `/advance/` route. Check every report field on real MCP responses so serialization mistakes reach the test. The [suite table](README.md#automated-tests) lists the cases. Keep agent judgment, browser checks, and large-data benchmarks separate.

**Cold-run budget.** The original 15-minute proposal left 14 minutes before cleanup. At 5 Mbps that allows at most 525 MB of downloads even if builds and tests take no time. For illustration, 600 MB takes 16 minutes at 5 Mbps or 40 minutes at 2 Mbps. The project's actual download size and cold-run time are unknown.

**Separate phase limits.** Raising one shared deadline would also let a hung test consume unused download time. Before preflight, subtract 60 seconds from the overall deadline to set the latest possible start of cleanup. Reserve short startup and test budgets within the remaining time. Give the balance to preflight, pulls, dependency installs, and image builds. Increasing the overall limit with `make test TEST_TIMEOUT_MINUTES=60` adds time only to that first phase. Reject invalid values and limits too small to cover the reserves. The 30-minute default and phase estimates are provisional until we measure a real cold run, including a slow connection.

**How the timers work.** A Bash supervisor watches each phase from outside the process groups it may need to stop. Start each phase's timer on entry. Unused time expires at the end of that phase. Individual probes and test commands never restart the phase timer. Include worker shutdown and the handoff to cleanup in the outgoing phase's budget. Start cleanup immediately on exit and set its deadline to 60 seconds after it starts. For example, if tests time out exactly 29 minutes into a 30-minute run, cleanup has until minute 30. This avoids a host dependency on GNU `timeout`.

**Terminal input.** A redirected run passed while an interactive run stalled after `jobs.0001_initial`. On macOS the background Docker client received `SIGTTIN` when it tried to read the terminal. [Compose's `-T` option](https://docs.docker.com/reference/cli/docker/compose/run/) controls the container's pseudo-terminal. The client can still read standard input. The runner now opens `/dev/null` as stdin for all phases. This preserves job control for timeouts and leaves output visible. Extending the startup budget would only delay the failure.

**Timeout messages.** Print the phase, elapsed time, phase limit, project name, and effective `TEST_TIMEOUT_MINUTES` value on every timeout, even when using the default. Suggest a larger override only for a slow pull or build. If all checks passed and only teardown times out, print the exact line `tests passed, cleanup timed out`. If there was an earlier failure, preserve it and add `cleanup timed out` on a separate line.

**Timeout diagnostics.** Collect container states and the last 40 log lines per container from the affected test project during the existing five-second shutdown window. When available, `ps` can also flag a stopped host worker. Run the report in its own process group so a stuck Docker call can be terminated at the same deadline. In disposable copies we reproduced a stopped migration client, a test that exceeded its 120-second budget, and an unresponsive container status command. Each run preserved the timeout error and started cleanup with 60 seconds available.

**If cleanup stalls.** Keep the failure output already captured. Skip any extra log collection that would delay teardown. Run `down --volumes --remove-orphans` for this project's name and test file. [Compose's shutdown timeout](https://docs.docker.com/reference/cli/docker/compose/down/) alone cannot bound a stalled Docker client. Send TERM to the local cleanup process group five seconds before its deadline and KILL any remaining processes at the deadline. Never wait on another Docker call after that. Print the exact recovery command with the same project and Compose settings. Stopping the client leaves resource removal unconfirmed. Never prune globally or target the development project.

**Exit status.** Failed stages, missing tests, and cleanup errors all fail the run. Keep the original failure visible if cleanup also fails. A cleanup failure after passing tests still returns nonzero. A daemon crash or forced kill may require [manual recovery](README.md#automated-tests).

**Verification.** Keep one short, commented developer script separate from `make test`. It repeats the [four manual checks](README.md#verify-the-test-runner) against committed files. Test a fresh clone without `.env`, coexistence with development, cleanup after a known failing assertion, and a path containing spaces. Git is needed only to create verification clones. Check other runner failures manually.

### Decision 10 — Service directories and the development stack · 2026-12-21

**Status.** Phase 1 implements the backend image, development and test Compose files, and `make build`, `up`, `test`, `stop`, and `clean`. Phase 4A adds `make seed` and `make reseed`. Phase 5A adds the MCP service to both stacks and a separate client container to the test stack. Phase 6A adds a Vite development service and a disposable frontend check in the test stack.

**Repository.** Keep `backend/`, `frontend/`, and `mcp_server/` separate. Each owns its Dockerfile, dependency files, and service tests. Keep the live client tests in `tests/integration/`, the runner and optional verification script in `scripts/`, and both Compose files and the Makefile at the root. Use the official PostgreSQL image. A shared Python image would save a Dockerfile but install Django and its database dependencies in the MCP service. MCP needs only the REST connection to Django.

**Development edits.** Use the four [source directory mounts](README.md#development-bind-mounts) for automatic reload during development. Mount them read-only so host edits reach the running services while application processes cannot rewrite source. Keep Python dependencies in `/opt/venv` in each Python image and Node dependencies in `/app/node_modules`. A whole-project mount over `/app` would hide the installed Node packages. Copying everything into the images without mounts would require rebuilding for each edit. Tests use the same Dockerfiles with no source mounts.

**Migrations.** Start PostgreSQL, wait for an authenticated connection, then apply committed migrations once before starting Django. [Django's `migrate`](https://docs.djangoproject.com/en/5.2/topics/migrations/) reads migration files and updates PostgreSQL. Generating new migration files is a separate development step that needs write access to `backend/jobs/migrations/`. Keep it outside normal startup. Wait for a database-backed API read before starting Vite and MCP. Verify both services and print their actual URLs. Leave seed data untouched on startup.

**Networking.** Bind the [three published ports](README.md#local-urls-and-port-overrides) to `127.0.0.1`. Use `FRONTEND_PORT`, `BACKEND_PORT`, and `MCP_PORT` for host-side overrides. Keep the [Compose service addresses](https://docs.docker.com/compose/how-tos/networking/) fixed internally. Vite proxies `/api/` to Django at `http://backend:8000`. Direct browser calls to a different port would require cross-origin configuration. A separate Nginx proxy adds another service to configure. MCP calls Django independently, and only Django needs development database credentials. Keep PostgreSQL private.

**Cleanup.** `make stop` stops the development containers. `make clean` removes the development containers and networks while retaining the named PostgreSQL volume. On success, print exactly the [one-line reminder](README.md#build-run-and-test) that the database was kept and how to remove it. Deleting the volume by default risks losing manual entries and the sample dataset. Only `make clean CONFIRM=1` may remove it, after printing the target development project and volume. Never prune globally or touch a test project. Decision 9 still removes each test project's disposable data automatically.

**Verification.** Phase 5A checked MCP on an alternate port. Phase 6A started all services on custom host ports, retrieved jobs through the proxy and checked that 26 disposable jobs survived `make clean` and restart. Confirmed cleanup then removed the temporary volume.

### Phase 1 — Docker and Django foundation · 2026-12-21

**Scope.** Use Python 3.13.18, Django 5.2.20 LTS, Django REST Framework 3.18.3, Psycopg 3.3.10, and PostgreSQL 17.12. The slim Python image installs binary wheels under `/opt/venv`. This avoids a compiler toolchain in the runtime image. The server runs as an unprivileged user. The local defaults are intended for development only.

**Startup.** The one-time migration service shares the backend image. Manual migrations are easy to miss, and tying them to Django's reload cycle would repeat work on edits. A PostgreSQL health check runs an authenticated query before migrations. Django then serves `GET /health/` through DRF. This view checks the application's own connection. A separate `migrate --check` in the test suite catches unapplied schema changes that `SELECT 1` alone cannot detect.

**Verification.** On Apple Silicon, the three foundation tests passed with Compose 2.40.3 and 5.8.1, including concurrent projects. PostgreSQL downtime produced HTTP 503 and recovery restored HTTP 200. An alternate development port worked. In a disposable project a marker row survived ordinary cleanup and restart. Explicitly confirmed cleanup removed that project's volume. A broken migration, an empty test suite, and an intentional assertion failure each failed the run and triggered cleanup.

**Timing observations.** With the base images already downloaded, rebuilding the backend without the layer cache took 7.7 seconds. A cached rebuild took 0.6 seconds. These are single-machine observations for the backend image only. Full cold-run measurements are still pending.

### Phase 2 — Job storage and status changes · 2026-12-21

**Starting point.** All four checks in `scripts/verify-test.sh` passed from a fresh clone of Phase 1 at `8d10aca`. They covered a checkout without an `.env` file, a running development stack, cleanup after a deliberate failure, and a path containing spaces.

**Implementation.** The [job functions](backend/jobs/services.py) implement Decisions 4 and 5. Both status policies share one transaction and lock the selected job before comparing `expected_status`. A stale value raises `StatusConflict` even if the target matches. A valid repeat leaves the timestamp and history alone. The HTTP mapping comes with the REST API.

**Clock changes.** Each write shares one timestamp between the job and its event. If the clock moves backward, reuse the previous `updated_at`. This trades some time precision for consistent event ordering. The higher history ID breaks the tie.

**Verification.** All 20 Django tests passed on PostgreSQL. In a disposable database the initial migration applied, reversed, and reapplied. Ten repeats of the competing write test each produced one new event and one conflict. PostgreSQL showed the four planned indexes and Django's default `job_id` index. Reading current statuses used one query for both 1 and 25 jobs, with and without filtering.

**Follow-up.** Phase 3A checked the rendered API response's query count. Phase 4A checked every seeded job against its latest event. Phase 4B measured the plans in Decision 1.1.

### Phase 3A — Job REST API and cursor pagination · 2026-12-22

**Scope.** The [six HTTP operations](README.md#dashboard-and-rest-api) cover creating, listing, retrieving, changing, advancing, and deleting jobs. Phase 3B will add the two reporting endpoints separately so we can review aggregation and snapshot consistency together.

**Request handling.** Use explicit [APIView methods](backend/jobs/views.py) with separate [input and output serializers](backend/jobs/serializers.py). A ModelViewSet generates more operations than we need and would require replacing its default writes. Function-based views would combine several HTTP methods in a single function. Each method here selects its own Phase 2 service. Unknown fields fail validation so a typo in `expected_status` cannot silently bypass the stale-write check.

**Errors.** The original 409 proposal placed `expected_status` and `current_status` at the top level. Phase 3A moved them to `details.expected_status` and `details.current_status` and added a human-readable `message`. This gives clients the same three keys for every error, including framework and health errors. Branch on `code`, display `message`, and read any additional values from `details`. The [shared handler](backend/config/errors.py) and [response examples](README.md#error-responses) use this format. PATCH accepts just `{"status":"RUNNING"}`. The advance route requires an expectation.

**Pagination.** DRF's built-in cursor uses the first ordering field and an offset for ties. With DRF 3.18.3 and 1,100 in-memory jobs sharing a timestamp, pages 41–43 repeated IDs 100 through 76 at the default offset cutoff of 1,000. Raising the cutoff postpones that problem. Our [cursor](backend/jobs/pagination.py) stores both `created_at` and `id`, plus direction and the status filter. Django signs the token. It grants no permissions.

**Tradeoffs.** We maintain a small amount of PostgreSQL-specific SQL to compare the timestamp and ID as a pair. Both values are bound parameters. A page reads up to one extra row to check for more results. Previous requests read the nearest newer jobs first and reverse those rows for display. Page size defaults to 25 and is capped at 100. Live changes can affect later pages.

**Verification.** All 39 tests passed. The regression test traverses 44 pages forward and back without gaps or duplicates. Each rendered list response took one query, including filtered lists. A separate disposable HTTP run verified plain PATCH (200), missing advance expectation (400), a stale expectation (409), and deletion (204).

### Phase 3B — Live summary and activity reports · 2026-12-22

**Choice.** Run one [SQL statement per report](backend/jobs/queries.py). The summary groups `Job.current_status` once and derives the total from those groups. The activity statement uses named query steps (PostgreSQL common table expressions) to establish the window, count events, group failures by job, and join up to ten examples to their current job records. A higher job ID breaks ties between equally recent failures. REST returns the full name. The MCP layer applies Decision 7.

**Time and inputs.** PostgreSQL supplies `as_of` and `window_end` using [statement_timestamp()](https://www.postgresql.org/docs/17/functions-datetime.html#FUNCTIONS-DATETIME-CURRENT) inside the respective statements, even for empty reports. The window includes its start and excludes its end. Accept only whole hours from 1 to 168, defaulting to 24. The seven-day limit bounds the time range, though a busy week may still contain many events. Bind the hours, failure status, and example cap separately from the SQL text.

**Error format review.** Phase 3B keeps the Phase 3A format. A live check confirmed that invalid hours return HTTP 400 with field messages in `details.hours`. Stale PATCH and advance requests both return HTTP 409 with `code` set to `status_conflict` and both statuses in `details`.

**Consistency and alternatives.** Under PostgreSQL's [READ COMMITTED isolation](https://www.postgresql.org/docs/17/transaction-iso.html#XACT-READ-COMMITTED), separate reads can see different commits even inside Django's `transaction.atomic()`. A read-only REPEATABLE READ transaction would keep several ORM queries consistent but require extra round trips and careful evaluation of lazy querysets before leaving the transaction. One statement lets all parts of a report see the same snapshot without locking job rows or changing the connection's isolation level. Separate report requests can see different commits.

**Cost.** We maintain some PostgreSQL-specific SQL. One statement can still scan or materialize many rows. The summary examines jobs or index entries, and the activity report counts the entire window before capping the examples. Phase 4B measured both plans.

**Verification.** All 49 tests passed, including one database statement per report. A separate disposable HTTP check returned 13 failure events across 12 jobs with 10 examples. In another check we paused the activity statement inside PostgreSQL and committed a recovery and deletion from a second connection. The in-progress report retained the earlier counts and statuses. The next request reflected both changes.

### Phase 4A — Repeatable sample data and safe replacement · 2026-12-22

**Generating the sample.** The [timelines](backend/jobs/sample_data.py) reserve the 15 curated IDs within the [scenario quotas](EVALS.md#sample-mix). A local random generator with a fixed seed spreads the other timestamps across the recent and older periods. All ages use one PostgreSQL clock reading. Each job takes its creation time from the first event and its status and update time from the last. The model defaults allow us to supply those values explicitly.

**Loading and IDs.** The [management command](backend/jobs/management/commands/seed_jobs.py) calls Django's `bulk_create` in batches of 2,000 jobs followed by their history. That bounds Python memory and avoids performing a service call per event. A separate PostgreSQL `COPY` loader would add code to maintain. Explicit primary keys preserve the demo IDs and give tied events a predictable order. They bypass PostgreSQL's counters, so we restart both sequences at the highest inserted ID plus one. Unlike `setval()`, `ALTER SEQUENCE ... RESTART` rolls back with the transaction.

**Protecting existing jobs.** A normal seed checks for existing data before locking. If both tables look empty it locks out concurrent writers, checks again and loads only if both remain empty. A reseed preview only reads. Make ignores exported confirmation and passes authorization only for `make reseed CONFIRM=1`. Django checks the flag again. Confirmed replacement takes an exclusive lock before counting and printing what will be deleted. Truncating both tables together avoids per-row deletion work, though other requests may wait until commit.

**Verification before commit.** The bulk load bypasses the shared status function. A left join with the newest event per job catches missing history and inconsistent statuses or update times. The same summary and activity queries used by the API must match independent expected counts, failure IDs and truncation. Any failure rolls back replacement. After commit the command prints expected and observed results and runs `VACUUM ANALYZE`. A maintenance failure reports that the data was committed.

**Results.** All 58 tests passed. The [nine seed tests](backend/jobs/tests/test_seed.py) use 83 jobs, including every curated case. A separate full load and confirmed reseed matched [all expected numbers](README.md#sample-data-and-expected-results) over HTTP with no integrity errors. An ordinary POST received ID 120001 and its initial event received ID 358807. Repeating the seed and trying missing, invalid and inherited confirmation preserved that job, its status change and the counters.

### Phase 4B — Read and write measurements · 2026-12-22

**Scope.** Reran the original cases alongside the maximum 168-hour window on one fresh, isolated seed at `c0bf294`. The [README tables](README.md#measured-reads) use this combined run. Captured the actual Django SQL and checked both history alternatives against it in a read-only, repeatable-read transaction. All 27 variants matched their corresponding results apart from moving observation times. Both history variants resolve timestamp ties by descending event ID.

**Plan evidence.** The following counts come from the implemented queries. Buffer hits count accesses to cached blocks and can include repeated access to the same block. Each row uses the root plan total. All execution plans had zero shared block reads and zero temporary I/O.

| Request | Work observed | Shared buffer hits |
| --- | --- | ---: |
| All jobs, first page | `job_newest_idx` returned 26 rows | 27 |
| All jobs, after 100,000 | Same index sought directly to the cursor and returned 26 rows | 29 |
| FAILED, first page | `job_status_newest_idx` returned 26 matches | 17 |
| COMPLETED, first page | Same status index returned 26 matches | 28 |
| Summary | Sequential scan of 120,000 jobs, grouped into four counts | 1,236 |
| Activity, 24 hours | `history_timestamp_idx` located 7,806 events, followed by 10 job lookups | 102 |
| Activity, 168 hours | Same index located 27,815 events, followed by 10 job lookups | 2,668 |

**Alternatives.** The history-only summary used `history_job_newest_idx` to read 358,806 events in order, keeping one per job with `DISTINCT ON` (8,182 buffer hits). The correlated summary used that index once per job inside a single statement (481,236 hits). Both alternatives could restrict the history lookup to one page for unfiltered lists. With a status filter, they had to identify each candidate's latest status before deciding whether it belonged on the page. Filtering history for FAILED first would include recovered jobs.

**Activity.** Keep the existing query and 168-hour ceiling. The longer window counted 67 failures across 66 jobs, independently checked against the same UTC bounds. Both plans estimated 39,867 window events. The estimate was closer on the longer window. Recheck the plan on a busier history table, especially if the window starts spilling to disk. The observed ranges for the three status approaches overlapped at both durations.

**Write tradeoff.** Each of three database copies received the same distinct job IDs in the same order. The Django path used one transaction per change with synchronous commit enabled. The two controls suppressed the entire job save or saved only `updated_at`. Both retained the row lock, stale check and history insert. We verified the statements and committed events. The complete save reached 1,773 changes per second versus 2,368 without a job update and 1,794 updating the timestamp alone. Most of the measured difference appeared when adding the job update. The small difference between the two updates varied across rounds. After all 6,100 changes including warm-up on the implemented path, all 120,000 jobs matched their latest event and timestamp.

### Phase 5A — Read-only MCP tools · 2026-12-22

**Implementation.** The [server](mcp_server/src/server.py) uses the official Python SDK. Each HTTP tool call stands on its own. The client first initializes the connection to agree on a protocol version and then requests the tool list to learn the names, descriptions, inputs and outputs. Both `make up` and `make test` check these steps and require exactly the four read tools with `readOnlyHint=true`. A running container alone cannot show that a client can discover the tools.

**Input and output checks.** Use the SDK's explicit [tool schemas](mcp_server/src/tools.py). This takes more code than decorating Python functions with FastMCP. The convenience wrapper could silently ignore a misspelled argument and use a default. Reject unknown arguments instead. Pydantic models specify the public result fields, including all counts and flags. Use `job_id` throughout MCP, converting REST's `id` on lists and details. Apply [one name sanitizer](mcp_server/src/names.py) before returning any job name.

**Request recording.** Share one [HTTP client](mcp_server/src/client.py) and its connection pool. Record the actual outbound method and path before sending, so failed attempts and unexpected retries count too. The running service logs just those fields. Unit tests collect them in memory per test. This keeps names, cursors and bodies out of the recorder and avoids a growing in-process log. Phase 5B uses the same hook to verify the sole allowed write route.

**Isolation.** Publish MCP on loopback in development, validate the host and any supplied origin, and keep test traffic on the private Compose network. Neither MCP container has database credentials. The separate integration client uses small REST fixtures and compares structured results with their JSON text copy.

**Verification.** [All 70 tests](README.md#automated-tests) passed. Changing a read-only hint in a disposable copy stopped startup before the suite ran and cleanup removed the test resources. A separate client on the host called all four tools on a disposable 120,000-job seed. It saw 13 failures across 12 jobs, examples 71–80 and both recoveries. The later [real-agent evaluations](EVALS.md) checked how the agent interpreted these responses.

### Phase 5B — One conditional MCP write · 2026-12-22

**Write path.** The [tool](mcp_server/src/tools.py) requires a positive integer job ID and both statuses. Reject names, lists and extra arguments, including a model-supplied `confirmed` flag. The [client](mcp_server/src/client.py) sends a single POST to the selected job's `/advance/` route. A preliminary GET could become stale before the POST. Duplicating the allowed transitions in MCP would create a second rule set to maintain. Django already checks the expectation and transition under the same row lock.

**Result.** Return [four fields](README.md#advance_job-tool-description) after confirming that the response matches the job and target. Django only succeeds if the previous status matched `expected_status`, so the tool can report `previous_status` without another query. A matching same-status request returns `changed=false` and leaves the timestamp and history alone. Returning the full job would expose another untrusted name without helping the agent explain the change.

**Failure handling.** A stale expectation is an error even if the target now matches. Report HTTP 409 and stop. A lost or inconsistent response can follow a committed write. Report the outcome as unknown and direct the agent to check once with `get_job`. The client never retries, follows redirects or falls back to PATCH. Keep approval in the host and tool instructions as described in Decision 7.

**Verification.** All 77 tests passed, including 19 MCP tests. The [unit tests](mcp_server/tests/test_tools.py) record the outgoing method and path and check the POST body. The [integration tests](tests/integration/test_advance.py) check REST state and ordered history in the disposable database. Only the separate test client gets the driver and test credentials for these checks. In a temporary copy, marking the write as read-only failed startup before any tests ran and cleanup removed the isolated resources. [Host approvals and agent behavior](EVALS.md) still require a connected agent.

### Phase 6A — Browse and filter jobs · 2026-12-22

**Interface.** Make the five counts clickable filters for all jobs and the four current statuses. A dropdown would save the summary request, but users would need a separate step to see how many jobs are in each state. The [dashboard](frontend/src/Dashboard.tsx) shows IDs alongside names to distinguish duplicates. It uses text and icons for status, keeps timestamps in UTC and stacks row fields on phones. Creation, editing and deletion are a separate review in Phase 6B.

**Reads.** Load the first 25 jobs and the summary independently. The [request hook](frontend/src/useRead.ts) cancels superseded fetches. Filtering resets the cursor. Paging only requests rows. Refresh requests both resources and keeps the current filter and position. Polling would repeat a full summary scan even when nobody needs a new count. Display the summary's observation time because the two queries can see different data. A failed count appears as a dash. A failed page offers a retry.

**TypeScript.** The [job types](frontend/src/jobs.ts) derive the allowed status values from the same list as the controls. A type guard is a function that checks a value from the API and tells TypeScript which fields are safe to use. These checks keep malformed responses from becoming apparently valid counts or rows. The API remains the authority for sorting and cursor positions.

**Build and review.** The [frontend image](frontend/Dockerfile) installs dependencies with `npm ci` from a lockfile generated in a clean Linux container. Inter and the Lucide icons ship with the app. The test stack runs TypeScript and the production build separately. The first build caught a missing font stylesheet that the type checker accepted. Using the package's main stylesheet fixed it. Development startup checks that Vite serves the page and can fetch a small job list through the proxy.

**Verification.** Both frontend checks and all 77 Django and MCP tests passed. In a disposable copy, assigning `COMPLETE` to a `Status` caused TypeScript to suggest `COMPLETED`, stopped `make test` and triggered cleanup. Browser checks covered the 120,000-job sample, keyboard activation, responsive layout, filtering, paging and refresh. A disposable stack covered empty results, long names, HTML-like names, a last page emptied by another writer and recovery after Django became unreachable. The [manual checks](README.md#check-the-dashboard-by-hand) remain separate from `make test`.

### Phase 6B — Create, edit and delete jobs · 2026-12-22

**Interaction.** Click a status badge, choose one of four statuses, then Save. An immediate change would save a click but could append history by accident. Keeping an editor in every row would crowd the table on phones. A single native [dialog](frontend/src/JobDialog.tsx) keeps the draft separate from the displayed row and supports keyboard navigation and Escape. Save stays disabled until the selection changes. Creation uses the same dialog. Deletion shows the ID, name and history warning, with Cancel focused first.

**TypeScript.** The [`Change` type](frontend/src/jobWrites.ts) describes three possible requests. Its `kind` field tells TypeScript which fields are available. Creation takes a name, deletion takes a job and a status edit takes both the original job and the selected status. This keeps duplicate names out of the decision about which row to update.

**Consistency.** Wait for Django before reporting success. PATCH includes the original status as `expected_status`. A 409 reports the conflict and a 404 reports the missing job. DELETE still has no status check. After a save, conflict or uncertain outcome, reload the page and counts. This costs two reads, including the summary scan, and handles rows leaving a filter without guessing which row should replace them. Creation returns to the newest unfiltered page. A lost response can hide a committed write, so retry only the reads and keep the write outcome visible.

**Verification.** All 85 tests passed, including [eight Node tests](frontend/tests/jobWrites.test.mjs) for validation and request behavior. Separate browser checks used a disposable database. A stale edit returned 409 and added no history. Deleting one of two jobs with the same name removed only its history. Saving its open editor returned 404. After an outage during creation, retrying the reads restored the original two jobs. Narrow screens, long names and keyboard cancellation were also checked.

**Phase 6 review.** I chose a table with clickable status counts, a manual refresh button and a status dialog with an explicit Save action. I ran the dashboard locally and approved Phases 6A and 6B together. The pre-commit run passed the TypeScript check, production build and all 85 tests. Docker already had images available, so this run leaves the cold-start budget provisional.

### Phase 6 verification · 2026-12-22

The [four verification scenarios](README.md#verify-the-test-runner) passed on `b10c638`. All 85 tests passed in a fresh clone without `.env`, alongside the running development stack and in a clone whose path contained spaces. The development container IDs stayed the same. Django health, MCP discovery and the Vite proxy passed before and after the run.

In another run, a test inserted only in the temporary clone raised the expected `AssertionError`. The runner returned a nonzero exit and finished cleanup. None of the four isolated projects left containers, networks or volumes behind.

A separate checkout started all services with `make up` on Docker-assigned host ports. In its empty database, `make seed` verified 120,000 jobs and 358,806 history entries, with no missing history, status mismatches or timestamp mismatches. Through the Vite proxy, the first page had 25 rows and the Failed filter started with jobs #73 and #74. The seed and browser checks remain separate from `make test`.

### Phase 7 — Skill discovery and recovery labels · 2026-12-22

**Choice.** Narrow the skill description to last-day health and failure reports. Retain “How are my jobs doing?” for natural discovery. Copy the current status directly from the tool into **Current status** and show “recovered” separately in **Note**. This keeps the observed state visible while explaining how a completed job can appear in a failures table.

**Alternatives.** Replacing `COMPLETED` with “recovered” hid a value the user needed. Requiring explicit skill invocation would lose natural discovery. Restricting `list_jobs` would interfere with legitimate listing tasks. The revised skill works with the existing MCP contract.

**Verification.** [Three trials per prompt](EVALS.md#revised-skill-results) on one model produced 14/15 full passes. Natural discovery worked 3/3 times. All 12 reports separated status and recovery. A listing still selected the skill once. The [write trials](EVALS.md#write-safety-results) also showed that a one-page tool limit does not bound an agent's total reads.

**Name-only changes.** The first agent fetched 2,605 pages to resolve a duplicate name. We updated both `list_jobs` and `advance_job` to ask for an ID before any lookup. Scanning more pages cannot establish which job the user intended, and a global page limit would interfere with normal browsing. [Three reruns](EVALS.md#name-only-write-reruns) made zero MCP tool calls. All three opened the local skill first. The normal listing still used one page and one summary. This guidance depends on the host and agent.

**Write safety.** We kept the confirmation policy in the MCP host and tool description. In the [conflict trial](EVALS.md#write-safety-results), the agent relied on the verified host prompt and stopped after a 409. The [three timeout trials](EVALS.md#write-timeouts) used a temporary proxy outside the application. This let us distinguish a committed write with a lost reply from a request that never arrived. All three prompted for one step, checked the job once after the timeout and stopped without retrying. Other hosts may handle approvals differently.

## Template for future decisions

Use the following template for each decision.

### [Date] — [Decision title]

- **Context** — What problem or constraint prompted the choice?
- **Choice** — What did we decide, and why?
- **Rejected alternatives** — What else did we consider, and why did we pass on each option?
- **Tradeoffs** — What do we gain, and what limitation do we accept?
- **Verification** — What test or observation supports the choice? What would cause us to revisit it?
