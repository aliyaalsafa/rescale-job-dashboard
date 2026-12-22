# Rescale Job Dashboard and MCP Server

This project will let people manage computational jobs in a dashboard and let an AI agent work with the same jobs through the Model Context Protocol (MCP).

**Status** — Planning only. The application, containers, and Make targets are pending.

**PostgreSQL is required** for jobs and their status history. The backend may use Python, Go, or Java.

## Build, run, and test

The clean-machine prerequisites are Make, Docker, Docker Compose v2, and Bash. Docker Compose will run PostgreSQL, so reviewers won't need a separate database installation.

| Task | Planned command | Details to add after verification |
| --- | --- | --- |
| Run tests from a fresh checkout | `make test` | Explain how the test environment starts and how the MCP client exercises the tools without an LLM or API key. |
| Build the images | `make build` | Document any first-build steps. |
| Start the stack | `make up` | Describe how to tell when the services are ready. |
| Load sample jobs | To be chosen | Describe the sample data and what happens on a second run. |
| Stop the stack | `make stop` | State what persists. |
| Clean up | `make clean` | Identify any data this removes. |

**Local dashboard URL** — Add the verified URL and a quick check using the sample jobs.

## Connect an agent and install the skill

### MCP connection

Add the agent name, configuration location, exact working configuration, and a check that the agent can see the tools.

### Skill installation and example

Give the skill path and installation steps. Include a prompt for the chosen task and the result to expect on the sample data.

## MCP design

### Tools and results

List each tool, its inputs, the data it can access, and an example response. Explain how it reports invalid requests and missing jobs.

### Write permissions and safeguards

Describe exactly what each write can change, what it cannot change, and why. Explain how the server handles untrusted input and how the tests verify the safeguards.

## Performance with millions of jobs

- **Dashboard** — Explain how much data loads at once and how users reach more jobs.
- **REST API** — Describe query limits, ordering, and how the API finds each job's latest status.
- **MCP** — Show exactly what the agent receives for “all jobs,” including any limits, how it knows whether the result is complete, and how it can get more detail.

## Time spent and AI usage

Record total time spent. Link the session transcripts or recordings and highlight a request, a check, and any correction that followed. Verify that reviewers can open the repository and evidence without requesting access.

## Remaining work

List unfinished requirements, known limitations, and what to tackle next. Keep optional enhancements separate from required work.

See [DECISIONS.md](DECISIONS.md) for design choices and alternatives.
