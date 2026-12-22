# Design decisions

No implementation choices have been made yet. Record each choice when it is made, including why the alternatives were rejected.

## Phase 0 review

I checked the backend requirements against the brief and asked for the summary and README to state explicitly that PostgreSQL is required. The backend language remains open to Python, Go, or Java.

## Open questions

| Question | What to weigh |
| --- | --- |
| Which backend and frontend should we use? | Keep the PostgreSQL-backed app easy to run, explain, and extend. |
| How should status changes work? | Decide which transitions are valid, how to handle repeats, and how to order entries with equal timestamps. |
| What should an agent be allowed to change? | Choose a useful write operation and limit the damage from mistakes, retries, or untrusted job names. |
| What should “all jobs” return? | Decide when an agent needs a summary or individual records and how to make partial results clear. |
| Which skill and MCP transport should we support? | Pick a task reviewers can verify with sample data and a connection they can reproduce with their own agent. |
| How will tests start from a clean checkout? | Account for database readiness, schema setup, test isolation, and a real MCP client call. |

## Decision log

Use the following template for each decision. Move the corresponding question out of the open list once resolved.

### [Date] — [Decision title]

- **Context** — What problem or constraint prompted the choice?
- **Choice** — What did we decide, and why?
- **Rejected alternatives** — What else did we consider, and why did we pass on each option?
- **Tradeoffs** — What do we gain, and what limitation do we accept?
- **Verification** — What test or observation supports the choice? What would cause us to revisit it?
