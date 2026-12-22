import { isJob, isObject, labels, statuses, type Job, type Status } from "./jobs.ts";

// The "kind" field tells TypeScript which other fields are required.
// For example, a delete needs an existing job and has no status to set.
export type Change =
  | { kind: "create"; name: string }
  | { kind: "status"; job: Job; status: Status }
  | { kind: "delete"; job: Job };

export type WriteResult = {
  kind: "saved" | "invalid" | "warning";
  message: string;
};

// Count Unicode code points like Django. A single emoji can use two JS code units.
export function nameError(name: string) {
  if (!name.trim()) return "Enter a job name.";
  if (Array.from(name.trim()).length > 255) return "Use at most 255 characters.";
  return "";
}

function send(change: Change) {
  const options = {
    signal: AbortSignal.timeout(15_000),
    redirect: "error" as const,
  };
  if (change.kind === "delete") {
    return fetch(`/api/jobs/${change.job.id}/`, { ...options, method: "DELETE" });
  }

  // Use the dashboard PATCH route. The expectation is the status from the
  // row the user opened, even if another writer changes it during editing.
  const creating = change.kind === "create";
  return fetch(creating ? "/api/jobs/" : `/api/jobs/${change.job.id}/`, {
    ...options,
    method: creating ? "POST" : "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(creating
      ? { name: change.name.trim() }
      : { status: change.status, expected_status: change.job.current_status }),
  });
}

export async function saveJob(change: Change): Promise<WriteResult> {
  // A write may have committed even if its response was lost. Never retry it.
  const target = change.kind === "create" ? "job creation" : `the change to job #${change.job.id}`;
  const unknown: WriteResult = {
    kind: "warning",
    message: `Couldn’t confirm ${target}. Check the latest jobs before trying again.`,
  };

  try {
    const response = await send(change);
    if (change.kind === "delete" && response.status === 204) {
      // A successful DELETE has no JSON body.
      return { kind: "saved", message: `Deleted job #${change.job.id} and its history.` };
    }
    if (response.status === 404 && change.kind !== "create") {
      return { kind: "warning", message: `Job #${change.job.id} no longer exists.` };
    }

    const data: unknown = await response.json();
    if (response.status === 409 && change.kind === "status") {
      const details = isObject(data) ? data.details : null;
      const current = isObject(details) && statuses.find(status => status === details.current_status);
      const reason = current ? `is now ${labels[current]}` : "changed while you were editing";
      return { kind: "warning", message: `Job #${change.job.id} ${reason}. Your change wasn’t applied.` };
    }
    if (response.status === 400 && isObject(data)) {
      const names = isObject(data.details) ? data.details.name : null;
      const message = Array.isArray(names) && typeof names[0] === "string" ? names[0] : data.message;
      return { kind: "invalid", message: typeof message === "string" ? message : "Check your input." };
    }

    if (!isJob(data)) return unknown;
    if (change.kind === "create" && response.status === 201 && data.current_status === "PENDING") {
      return { kind: "saved", message: `Created job #${data.id} as Pending.` };
    }
    if (change.kind === "status" && response.status === 200
        && data.id === change.job.id && data.current_status === change.status) {
      return { kind: "saved", message: `Job #${data.id} is now ${labels[data.current_status]}.` };
    }
    return unknown;
  } catch {
    return unknown;
  }
}
