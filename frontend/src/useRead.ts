import { useEffect, useState } from "react";

// T stands for the result we expect, either a Page or a Summary.
type Result<T> = {
  url: string;
  revision: number;
  data?: T;
  error?: string;
};

export function useRead<T>(url: string, valid: (data: unknown) => data is T, revision: number) {
  const [result, setResult] = useState<Result<T>>();

  useEffect(() => {
    // Changing the filter, page or refresh counter retires the old request.
    // A late reply must never put the previous filter's rows on screen.
    const controller = new AbortController();
    const timeout = AbortSignal.timeout(15_000);

    async function load() {
      try {
        const response = await fetch(url, {
          signal: AbortSignal.any([controller.signal, timeout]),
        });
        if (controller.signal.aborted) return;
        if (!response.ok) {
          setResult({ url, revision, error: `The API returned HTTP ${response.status}.` });
          return;
        }
        const data: unknown = await response.json();
        if (controller.signal.aborted) return;
        if (valid(data)) {
          setResult({ url, revision, data });
        } else {
          setResult({ url, revision, error: "The API returned unexpected data." });
        }
      } catch {
        if (controller.signal.aborted) return;
        const error = timeout.aborted ? "The request timed out." : "Could not read the API response.";
        setResult({ url, revision, error });
      }
    }

    load();
    return () => controller.abort();
  }, [url, valid, revision]);

  // Keep matching data visible during a refresh, but never reuse data from
  // another URL. Each request has its own loading and error state.
  const current = result?.url === url ? result : undefined;
  const loading = current?.revision !== revision;
  return { data: current?.data, error: loading ? undefined : current?.error, loading };
}
