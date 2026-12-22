import { useEffect, useRef, useState, type FormEvent } from "react";
import { AlertTriangle, Trash2 } from "lucide-react";
import { labels, statuses } from "./jobs";
import { nameError, saveJob, type Change, type WriteResult } from "./jobWrites";

type Props = {
  initial: Change;
  onCancel: () => void;
  onResult: (result: WriteResult) => void;
};

const titles = { create: "New job", status: "Change status", delete: "Delete job?" };
const buttons = { create: "Create job", status: "Save", delete: "Delete job" };

export function JobDialog({ initial, onCancel, onResult }: Props) {
  // Keep edits local until submit. Closing the dialog discards this draft.
  const [draft, setDraft] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const unchanged = draft.kind === "status" && draft.status === draft.job.current_status;

  useEffect(() => {
    // A native modal keeps keyboard navigation inside the form until it closes.
    dialog.current?.showModal();
  }, []);

  function cancel() {
    if (saving) return;
    dialog.current?.close();
    onCancel();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || unchanged) return;
    if (draft.kind === "create") {
      const problem = nameError(draft.name);
      if (problem) {
        setError(problem);
        return;
      }
    }

    setError("");
    setSaving(true);
    const result = await saveJob(draft);
    if (result.kind === "invalid") {
      // Keep the user's input so they can correct it in place.
      setSaving(false);
      setError(result.message);
      return;
    }
    dialog.current?.close();
    onResult(result);
  }

  return (
    <dialog ref={dialog} aria-labelledby="dialog-title" aria-describedby="dialog-context"
            onCancel={event => { event.preventDefault(); cancel(); }}>
      <form onSubmit={submit} aria-busy={saving}>
        <h2 id="dialog-title">{titles[draft.kind]}</h2>
        {draft.kind === "create" ? (
          <>
            <p id="dialog-context">New jobs start in Pending.</p>
            <label htmlFor="job-name">Job name</label>
            <input id="job-name" value={draft.name} disabled={saving} required
                   aria-invalid={!!error} aria-describedby={error ? "form-error" : "name-hint"}
                   onChange={event => {
                     setDraft({ kind: "create", name: event.target.value });
                     setError("");
                   }} />
            <p id="name-hint">Up to 255 characters.</p>
          </>
        ) : (
          <p id="dialog-context" className="target">
            <span>Job #{draft.job.id}</span> <bdi>{draft.job.name}</bdi>
          </p>
        )}

        {draft.kind === "status" && (
          <fieldset disabled={saving}>
            <legend>Current status: {labels[draft.job.current_status]}</legend>
            <div className="choices">
              {statuses.map(status => (
                <label key={status}>
                  <input type="radio" name="status" checked={status === draft.status}
                         onChange={() => setDraft({ ...draft, status })} />
                  {labels[status]}
                </label>
              ))}
            </div>
          </fieldset>
        )}
        {draft.kind === "delete" && (
          <p className="warning"><AlertTriangle size={18} />
            This permanently deletes the job and its entire status history.
          </p>
        )}
        {error && <p className="alert" id="form-error" role="alert">{error}</p>}

        <div className="dialog-actions">
          {/* Cancel is the first focusable control when confirming deletion. */}
          <button type="button" disabled={saving} onClick={cancel}>Cancel</button>
          <button type="submit" className={draft.kind === "delete" ? "danger" : "primary"}
                  disabled={saving || unchanged}>
            {draft.kind === "delete" && <Trash2 size={16} />}
            {saving ? "Saving…" : buttons[draft.kind]}
          </button>
        </div>
      </form>
    </dialog>
  );
}
