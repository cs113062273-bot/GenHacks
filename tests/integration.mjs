// Real end-to-end check: desktop Chrome drives the built UI against the running local runner.
// Nothing is intercepted or fulfilled: every request reaches the Python API and real Go testbed arms.
// Start the runner first (backend\start.ps1 -Background), stop measurements, then:
//   node --experimental-strip-types tests/integration.mjs
// One paired run, one fast check, one 5-round search and one cancelled search.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { request, job, health, error, capabilities } from "../contracts/wire.ts";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const BASE = process.env.REFLOW_URL ?? "http://127.0.0.1:8787";
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const checked = { health: 0, capabilities: 0, job: 0, error: 0 };

// Every API response the page receives is validated against the reflow.v1 schemas.
function watch(page, posted) {
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/api/v1/runs" && r.method() === "POST")
      posted.push(request.parse(r.postDataJSON()));
  });
  page.on("response", async (res) => {
    const u = new URL(res.url());
    if (!u.pathname.startsWith("/api/v1/")) return;
    const body = await res.json().catch(() => undefined);
    if (body === undefined) return; // navigation aborted the read
    if (!res.ok()) {
      error.parse(body);
      checked.error++;
    } else if (u.pathname === "/api/v1/health") {
      health.parse(body);
      checked.health++;
    } else if (u.pathname === "/api/v1/capabilities") {
      const caps = capabilities.parse(body);
      assert.ok(caps.policies.includes("fast") && !caps.policies.includes("guided"));
      checked.capabilities++;
    } else {
      const j = job.parse(body);
      checked.job++;
      if (u.pathname === "/api/v1/runs") assert.deepEqual(j.request, posted.at(-1));
    }
  });
}

async function call(base, path, method = "GET", body, ctype = "application/json") {
  const t0 = Date.now();
  const res = await fetch(base + "/api/v1/" + path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": ctype },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  }).catch((e) => {
    // Diagnostic only: say which request failed and how long the connection took, then fail as before.
    log("fetch failed", method, base, path, e.cause?.code ?? e.message, `after ${Date.now() - t0} ms`);
    throw e;
  });
  const data = await res.json();
  if (res.ok) {
    path === "health" ? health.parse(data) : job.parse(data);
    checked[path === "health" ? "health" : "job"]++;
  } else {
    error.parse(data);
    checked.error++;
  }
  return { status: res.status, data };
}

const click = (p, name) => p.getByRole("button", { name, exact: true }).click();
const status = (p, s, timeout) =>
  p.getByText(new RegExp(`(Last experiment|Imported report) · ${s}`)).waitFor({ timeout });

const h = await call(BASE, "health");
assert.equal(h.data.ready, true, "runner must be ready: " + h.data.message);
assert.equal((await call(BASE, "health")).data.message.includes("busy"), false, "runner is busy");

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });
const posted = [];
try {
  const ctx = await browser.newContext({ viewport: { width: 1350, height: 900 }, acceptDownloads: true });
  const p = await ctx.newPage();
  p.setDefaultTimeout(15000);
  watch(p, posted);
  await p.goto(BASE + "/#sandbox");
  await p.getByText("Runner ready", { exact: true }).waitFor();
  assert.equal(await p.getByRole("button", { name: "Adaptive search" }).getAttribute("aria-pressed"), "true");
  await p.getByRole("button", { name: "Fast check", exact: true }).waitFor();

  // 1. Paired confirmation of the selected plan.
  log("paired run");
  await click(p, "Selected plan only");
  await click(p, "Run experiment");
  await status(p, "(queued|running)");
  await status(p, "completed", 240000);
  const pid = await p.evaluate(() => localStorage.getItem("reflow.job"));
  let j = (await call(BASE, "runs/" + pid)).data;
  assert.deepEqual(j.request, posted.at(-1));
  assert.equal(j.request.policy, "paired");
  assert.equal(j.trials.length, 1);
  assert.equal(j.trials[0].mask, j.request.mask);
  assert.ok(j.decision);
  await p.locator("summary").first().click();
  await p.getByText(/Measured gain/).first().waitFor();
  log("paired", j.id, j.decision.verdict, j.trials[0].baseline.onTime, "->", j.trials[0].candidate.onTime);

  log("fast check");
  await click(p, "Fast check");
  await click(p, "Run experiment");
  await status(p, "(queued|running)", 60000);
  const fid = await p.evaluate(() => localStorage.getItem("reflow.job"));
  assert.notEqual(fid, pid);
  await status(p, "completed", 360000);
  const fast = (await call(BASE, "runs/" + fid)).data;
  assert.deepEqual(fast.request, posted.at(-1));
  assert.equal(fast.request.policy, "fast");
  assert.equal(fast.request.trials, 5);
  assert.deepEqual(fast.trials.map(t => t.index), [1, 2]);
  assert.ok(fast.trials.every(t => t.phase === "confirm" && t.mask === fast.decision.mask));
  await p.getByText(/2 \/ 2 fast-check confirmations/).waitFor();
  assert.equal(await p.getByRole("table", { name: "Confirmation results by cohort" }).locator("tbody tr").count(), 2);
  log("fast", fid, fast.decision.verdict, fast.decision.mask);

  // 2. Five-round adaptive search, with a page reload mid-run that must resume polling the same job.
  log("search, 5 rounds");
  await click(p, "Adaptive search");
  await p.getByLabel("Trial budget").selectOption("5");
  await click(p, "Run experiment");
  await status(p, "running", 60000);
  const sid = await p.evaluate(() => localStorage.getItem("reflow.job"));
  await p.getByText(/#1 ·/).waitFor({ timeout: 240000 });
  await p.reload();
  // The report line, not the status line that also names a busy run: this proves polling resumed.
  await p.getByText(`${sid} ·`).waitFor();
  await status(p, "running");
  await status(p, "completed", 900000);
  j = (await call(BASE, "runs/" + sid)).data;
  assert.equal(j.request.policy, "search");
  assert.equal(j.request.trials, 5);
  // trials is an upper bound: the planner may stop exploring early, but the last two trials are always
  // confirmations of the decided plan and indexes stay consecutive.
  assert.ok(j.trials.length >= 3 && j.trials.length <= 5, `trials ${j.trials.length}`);
  assert.deepEqual(j.trials.map((t) => t.index), j.trials.map((_, i) => i + 1));
  assert.ok(j.trials.slice(-2).every((t) => t.phase === "confirm" && t.mask === j.decision.mask));
  assert.deepEqual(j.request, posted.at(-1));
  log("search", sid, j.decision.verdict, j.trials.map((t) => `${t.phase}:${t.mask}`).join(" "));

  // 3. Export the report and the run request, then import the report back.
  const [dl] = await Promise.all([p.waitForEvent("download"), p.getByRole("button", { name: "Download report" }).click()]);
  const exported = JSON.parse(await readFile(await dl.path(), "utf8"));
  assert.deepEqual(job.parse(exported), job.parse(j));
  const [dr] = await Promise.all([p.waitForEvent("download"), click(p, "Export run request")]);
  request.parse(JSON.parse(await readFile(await dr.path(), "utf8")));
  await p.locator('input[type="file"]').setInputFiles(await dl.path());
  await status(p, "completed");
  await p.getByText("Imported report · completed").waitFor();
  await click(p, "Return to last run");
  await p.getByText("Last experiment · completed").waitFor();

  // 4. Cancel a running search; the job must stay cancelled and the testbed processes must end.
  log("cancel");
  await click(p, "Run experiment");
  await status(p, "running", 60000);
  const cid = await p.evaluate(() => localStorage.getItem("reflow.job"));
  await p.waitForTimeout(8000);
  await click(p, "Cancel experiment");
  await status(p, "cancelled", 30000);
  await p.waitForTimeout(40000); // longer than one arm: a late result must not overwrite the cancellation
  j = (await call(BASE, "runs/" + cid)).data;
  assert.equal(j.status, "cancelled");
  assert.equal(j.decision, null);
  const again = await call(BASE, "runs/" + cid + "/cancel", "POST");
  assert.equal(again.status, 200);
  assert.equal(again.data.status, "cancelled");
  const hh = (await call(BASE, "health")).data;
  assert.equal(hh.message.includes("busy"), false);

  // 5. Rejected requests and unknown IDs (HTTP, validated against the error schema).
  const base = posted[0];
  assert.equal((await call(BASE, "runs", "POST", { ...base, policy: "fast", trials: 2 })).status, 422);
  assert.equal((await call(BASE, "runs", "POST", { ...base, policy: "guided", trials: 5 })).status, 422);
  const over = structuredClone(base);
  over.mask = 63; // cost 10
  over.settings.budget = 5;
  assert.equal((await call(BASE, "runs", "POST", over)).status, 422);
  const unsorted = structuredClone(base);
  unsorted.input.arrivals = [500, 100, 200];
  assert.equal((await call(BASE, "runs", "POST", unsorted)).status, 422);
  const late = structuredClone(base);
  late.input.arrivals = [0, 24000];
  assert.equal((await call(BASE, "runs", "POST", late)).status, 422);
  assert.equal((await call(BASE, "runs", "POST", "{bad json")).status, 422);
  assert.equal((await call(BASE, "runs/run-00000000-000000-none")).status, 404);
  assert.equal((await call(BASE, "runs/run-00000000-000000-none/cancel", "POST")).status, 404);
  await p.evaluate(() => localStorage.setItem("reflow.job", "run-00000000-000000-none"));
  await p.reload();
  await p.getByRole("alert").getByText(/Unknown run ID/).waitFor();
  log("rejections passed");
  await ctx.close();

  // 6. A runner whose testbed cannot start: own child server on another port, UI shows offline, POST gets 503.
  log("service cannot start");
  const py = join(root, ".venv", "Scripts", "python.exe");
  const child = spawn(py, ["-m", "reflow", "serve", "--dist"], {
    cwd: join(root, "backend"),
    env: { ...process.env, REFLOW_PORT: "8788", REFLOW_LAB: join(root, "backend", ".tools", "bin", "missing-lab.exe"), PYTHONPATH: join(root, "backend") },
    stdio: "ignore",
  });
  try {
    const B2 = "http://127.0.0.1:8788";
    for (let i = 0; i < 60; i++) {
      try {
        await fetch(B2 + "/api/v1/health");
        break;
      } catch {
        await new Promise((r) => setTimeout(r, 500));
      }
    }
    const h2 = await call(B2, "health");
    assert.equal(h2.data.ready, false);
    assert.equal((await call(B2, "runs", "POST", base)).status, 503);
    const p2 = await browser.newPage();
    watch(p2, []);
    await p2.goto(B2 + "/#sandbox");
    await p2.getByText("Runner offline").waitFor();
    await p2.getByText(/Testbed binary missing/).waitFor();
    assert.equal(await p2.getByRole("button", { name: "Run experiment" }).count(), 0);
  } finally {
    child.kill();
  }
  log("schemas checked:", JSON.stringify(checked));
  assert.ok(checked.capabilities > 0);
  console.log("Integration passed: paired, fast, 5-round search with reload, export/import, cancel, rejections, offline runner.");
} finally {
  await browser.close();
}
