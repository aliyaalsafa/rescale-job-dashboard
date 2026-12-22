// "as const" preserves the exact spellings. Status is the set of four values
// in this array, so a typo such as COMPLETE fails the TypeScript check.
export const statuses = ["PENDING", "RUNNING", "COMPLETED", "FAILED"] as const;
export type Status = (typeof statuses)[number];
export type Filter = "ALL" | Status;
export const labels = {
  ALL: "All jobs", PENDING: "Pending", RUNNING: "Running", COMPLETED: "Completed", FAILED: "Failed",
};
const pageSize = 25;

export type Job = {
  id: number;
  name: string;
  current_status: Status;
  created_at: string;
  updated_at: string;
};

export type Page = {
  results: Job[];
  returned_count: number;
  previous_cursor: string | null;
  next_cursor: string | null;
};

export type Summary = {
  total_jobs: number;
  by_status: Record<Status, number>;
  as_of: string;
};

export function pageUrl(filter: Filter, cursor: string | null) {
  // Cursors belong to one filter. Send Django's token back unchanged.
  const params = new URLSearchParams({ limit: String(pageSize) });
  if (filter !== "ALL") params.set("status", filter);
  if (cursor) params.set("cursor", cursor);
  return "/api/jobs/?" + params;
}

// A server response starts as unknown. Each check below narrows its type
// before React reads a field or formats a timestamp.
export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isTimestamp(value: unknown) {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

export function isJob(value: unknown): value is Job {
  return isObject(value)
    && typeof value.id === "number" && Number.isSafeInteger(value.id) && value.id > 0
    && typeof value.name === "string"
    && statuses.some(status => status === value.current_status)
    && isTimestamp(value.created_at) && isTimestamp(value.updated_at);
}

function isCursor(value: unknown) {
  return value === null || (typeof value === "string" && value.length > 0);
}

export function isPage(value: unknown): value is Page {
  return isObject(value)
    && Array.isArray(value.results) && value.results.length <= pageSize
    && value.results.every(isJob)
    && value.returned_count === value.results.length
    && isCursor(value.previous_cursor) && isCursor(value.next_cursor);
}

export function isSummary(value: unknown): value is Summary {
  if (!isObject(value) || !isObject(value.by_status) || !isTimestamp(value.as_of)) return false;
  let total = 0;
  for (const status of statuses) {
    const count = value.by_status[status];
    if (typeof count !== "number" || !Number.isSafeInteger(count) || count < 0) return false;
    total += count;
  }
  return value.total_jobs === total;
}
