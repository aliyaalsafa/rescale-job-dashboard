// Node runs these with its built-in test runner. Replace only fetch for
// each test so we can check the exact method, URL, body and number of calls.
import assert from "node:assert/strict";
import test from "node:test";
import { nameError, saveJob } from "../src/jobWrites.ts";

const job = {
  id: 42, name: "Simulation", current_status: "COMPLETED",
  created_at: "2026-12-21T07:00:00Z", updated_at: "2026-12-21T08:00:00Z",
};
const edit = { kind: "status", job, status: "RUNNING" };

test("job names reject whitespace and count 255 or 256 Unicode characters after trimming", () => {
  assert.ok(nameError("  \t "));
  assert.equal(nameError("  " + "🚀".repeat(255) + "  "), "");
  assert.ok(nameError("🚀".repeat(256)));
});

test("creation sends only a trimmed name and reports the new pending ID", async t => {
  const request = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "/api/jobs/");
    assert.equal(options.method, "POST");
    assert.deepEqual(JSON.parse(options.body), { name: "Simulation" });
    return Response.json({ ...job, current_status: "PENDING" }, { status: 201 });
  });
  const result = await saveJob({ kind: "create", name: "  Simulation  " });
  assert.equal(result.kind, "saved");
  assert.match(result.message, /#42/);
  assert.equal(request.mock.callCount(), 1);
});

test("the dashboard can reopen a job with PATCH and the original expected_status", async t => {
  t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "/api/jobs/42/");
    assert.equal(options.method, "PATCH");
    assert.deepEqual(JSON.parse(options.body), { status: "RUNNING", expected_status: "COMPLETED" });
    return Response.json({ ...job, current_status: "RUNNING" });
  });
  assert.equal((await saveJob(edit)).kind, "saved");
});

test("a stale PATCH reports Django's current status and stops after one request", async t => {
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({
    code: "status_conflict", details: { expected_status: "COMPLETED", current_status: "FAILED" },
  }, { status: 409 }));
  const result = await saveJob(edit);
  assert.equal(result.kind, "warning");
  assert.match(result.message, /Failed/);
  assert.equal(request.mock.callCount(), 1);
});

test("delete targets the ID, sends no body and accepts an empty 204", async t => {
  t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "/api/jobs/42/");
    assert.equal(options.method, "DELETE");
    assert.equal(options.body, undefined);
    return new Response(null, { status: 204 });
  });
  assert.equal((await saveJob({ kind: "delete", job })).kind, "saved");
});

test("a missing job is reported without claiming a successful delete", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 404 }));
  const result = await saveJob({ kind: "delete", job });
  assert.equal(result.kind, "warning");
  assert.match(result.message, /no longer exists/);
});

test("validation errors return the name field message for correction", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({
    code: "validation_error", details: { name: ["Invalid job name."] },
  }, { status: 400 }));
  const result = await saveJob({ kind: "create", name: "Simulation" });
  assert.deepEqual(result, { kind: "invalid", message: "Invalid job name." });
});

test("a lost reply cannot cause an automatic second creation", async t => {
  const request = t.mock.method(globalThis, "fetch", async () => { throw new Error("Lost connection"); });
  const result = await saveJob({ kind: "create", name: "Simulation" });
  assert.equal(result.kind, "warning");
  assert.match(result.message, /confirm job creation/);
  assert.equal(request.mock.callCount(), 1);
});
