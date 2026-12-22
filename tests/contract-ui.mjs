// Test-only Playwright interception. No server, no fixture data in the app or dist.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { request, job, capabilities } from "../contracts/wire.ts";
import { readFile } from "node:fs/promises";
import { simulate, difference } from "../src/engine.ts";
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || "chrome",
});
try {
  const p = await browser.newPage({ viewport: { width: 1350, height: 850 } });
  p.setDefaultTimeout(5000);
  let snapshot,
    finish = false,
    posted = 0,
    caps = null; // null: an older runner without the capabilities route
  const version = "reflow.v1",
    message = "Automated interface test only";
  await p.route("**/api/v1/**", async (route) => {
    const r = route.request(),
      path = new URL(r.url()).pathname;
    if (path.endsWith("/health"))
      return route.fulfill({ json: { ready: true, message, version } });
    if (path.endsWith("/capabilities"))
      return caps
        ? route.fulfill({ json: capabilities.parse(caps) })
        : route.fulfill({
            status: 404,
            json: { message: "Unknown API path." },
          });
    if (path.endsWith("/runs")) {
      assert.equal(r.method(), "POST");
      const req = request.parse(r.postDataJSON());
      posted++;
      snapshot = {
        id: "test-" + posted,
        request: req,
        version,
        message,
        trials: [],
        decision: null,
        status: "running",
      };
    } else if (path.endsWith("/cancel")) {
      assert.equal(r.method(), "POST");
      snapshot.status = "cancelled";
    } else if (finish) {
      const { input, policy } = snapshot.request;
      // The fast check may lock a plan other than the requested one.
      const mask =
        policy === "fast"
          ? snapshot.request.mask === 1
            ? 2
            : 1
          : snapshot.request.mask;
      const a = simulate(input, 0),
        b = simulate(input, mask);
      const summary = ({ mask, cost, retries, policy: settings, ...rest }) => rest;
      snapshot.status = "completed";
      snapshot.trials = [1, 2]
        .slice(0, policy === "fast" ? 2 : 1)
        .map((index) => ({
          index,
          mask,
          phase: "confirm",
          ...difference(a, b),
          baseline: summary(a.result),
          candidate: summary(b.result),
          predictedGain: null,
          gainCI: null,
          reason: message,
        }));
      snapshot.decision = { mask, verdict: "inconclusive", detail: message };
    }
    await route.fulfill({ json: job.parse(snapshot) });
  });
  const click = (name) => p.getByRole("button", { name, exact: true }).click();
  await p.goto(
    (process.env.REFLOW_URL ?? "http://127.0.0.1:5173") + "/#sandbox",
  );
  // An older runner (capabilities 404) never shows the fast check.
  await p.getByText(message).first().waitFor();
  assert.equal(
    await p.getByRole("button", { name: "Fast check", exact: true }).count(),
    0,
  );
  await click("Run experiment");
  await click("Cancel experiment");
  await p.getByText(/Last experiment · cancelled/).waitFor();
  finish = true;
  await click("Selected plan only");
  await click("Run experiment");
  await p.getByText(/Last experiment · completed/).waitFor();
  await p.locator("summary").click();
  assert.equal(snapshot.request.trials, 1);
  assert.equal(snapshot.request.policy, "paired");
  const paired = structuredClone(snapshot);
  await p.getByText(/Measured gain/).waitFor();
  const grid = p.getByRole("table", { name: "Confirmation results by group" });
  assert.equal(await grid.locator("tbody tr").count(), 1);
  const fixture = structuredClone(snapshot);
  fixture.request.settings.target = 95;
  const sample = fixture.trials[0];
  for (const arm of [sample.candidate, sample.baseline]) {
    Object.assign(arm, {
      offered: 256,
      onTime: 243,
      waves: [
        { offered: 0, onTime: 0 },
        { offered: 256, onTime: 243 },
      ],
    });
  }
  sample.rescued = sample.regressed = 0;
  const upload = () =>
    p.locator("input[type=file]").setInputFiles({
      name: "test-only.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(fixture)),
    });
  await upload();
  await grid.getByText("No orders").waitFor();
  assert.equal(await grid.getByText("94.92% · 1 short").count(), 2);
  fixture.decision.mask = sample.mask === 0 ? 1 : 0;
  await upload();
  await p.getByText(/Inconsistent experiment evidence/).waitFor();
  fixture.id = "search-evidence";
  fixture.request.policy = "search";
  fixture.request.trials = 3;
  fixture.decision.mask = sample.mask;
  const prior = { ...structuredClone(sample), phase: "test" };
  sample.index = 2;
  for (const arm of [sample.candidate, sample.baseline]) {
    arm.onTime = arm.waves[1].onTime = 256;
  }
  fixture.trials = [prior, sample];
  await upload();
  const observation = p.getByRole("button", { name: /View trial/ });
  await observation.waitFor();
  assert.match(
    await observation.innerText(),
    /243\/256 on time \(94.92%\) · 1 short/,
  );
  await observation.click();
  assert.equal(await p.locator("#trial-1[open] summary:focus").count(), 1);
  // The original search arm cannot be attributed to a different decision.
  fixture.id = "changed-plan";
  fixture.decision.mask = sample.mask = 1;
  prior.mask = 2;
  await upload();
  await p.getByText("changed-plan ·", { exact: false }).waitFor();
  assert.equal(await observation.count(), 0);
  // For no change the incident arm in that same pair is the relevant evidence.
  fixture.id = "no-change";
  fixture.decision.mask = sample.mask = 0;
  await upload();
  await p.getByRole("button", { name: /Incident · Surge 2/ }).waitFor();
  // Fast check: shown only once the runner lists it.
  caps = { version, policies: ["paired", "search", "fast"] };
  await click("Check runner");
  await click("Fast check");
  await p.getByText(/Ranks every plan within the budget/).waitFor();
  const exported = p.waitForEvent("download");
  await click("Export run request");
  const sent = request.parse(
    JSON.parse(await readFile(await (await exported).path(), "utf8")),
  );
  assert.equal(sent.policy, "fast");
  assert.equal(sent.trials, 5);
  await click("Run experiment");
  await p.getByText(/Last experiment · completed/).waitFor();
  assert.equal(snapshot.request.policy, "fast");
  assert.equal(snapshot.request.trials, 5);
  assert.notEqual(snapshot.decision.mask, snapshot.request.mask);
  await p.getByText(/2 \/ 2 fast-check confirmations/).waitFor();
  await p.getByText(/Fast check · ranked across planning seeds/).waitFor();
  await p
    .getByText(/^(Added|Removed) · /)
    .first()
    .waitFor();
  assert.equal(await grid.locator("tbody tr").count(), 2);
  // Export, then import the report: the strategy survives the round trip.
  const saved = p.waitForEvent("download");
  await p.getByRole("button", { name: "Download report" }).click();
  const report = await readFile(await (await saved).path());
  await p.locator("input[type=file]").setInputFiles({
    name: "fast.json",
    mimeType: "application/json",
    buffer: report,
  });
  await p.getByText(/Imported report · completed/).waitFor();
  await p.getByText(/2 \/ 2 fast-check confirmations/).waitFor();
  // A fast report with a search trial is not a fast check.
  const mixed = JSON.parse(report.toString());
  mixed.trials[0].phase = "test";
  await p.locator("input[type=file]").setInputFiles({
    name: "mixed.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(mixed)),
  });
  await p.getByText(/Inconsistent experiment evidence/).waitFor();
  const put = async (...jobs) =>
    p.locator("input[type=file]").setInputFiles(
      jobs.map((j) => ({
        name: j.id + ".json",
        mimeType: "application/json",
        buffer: Buffer.from(JSON.stringify(j)),
      })),
    );
  // A lost pair may leave one measurement. It can never substantiate support.
  const fast = JSON.parse(report.toString());
  const partial = structuredClone(fast);
  partial.id = "partial-fast";
  partial.trials.pop();
  await put(partial);
  await p.getByText(/1 \/ 2 fast-check confirmations/).waitFor();
  partial.decision.verdict = "supported";
  await put(partial);
  await p.getByText(/Inconsistent experiment evidence/).waitFor();
  const search = structuredClone(fast);
  search.id = "reference-search";
  search.request.policy = "search";
  search.trials.unshift({ ...structuredClone(fast.trials[0]), phase: "test" });
  search.trials.forEach((trial, i) => (trial.index = i + 1));
  await put(fast, search);
  const comparison = p.getByRole("region", { name: "Compare reports" });
  await comparison.getByText(/Same selected plan/).waitFor();
  await p.getByText(/reference-search · 3 \/ 5 trials/).waitFor();
  await comparison.getByRole("button", { name: /Fast check/ }).click();
  await p.getByText(/2 \/ 2 fast-check confirmations/).waitFor();
  const downloadActive = p.waitForEvent("download");
  await click("Download report");
  assert.deepEqual(
    JSON.parse(await readFile(await (await downloadActive).path(), "utf8")),
    fast,
  );
  search.request.input.seed += 1;
  await put(search, fast);
  await p.getByText(/Reports must use the same workload/).waitFor();
  await put(fast);
  await comparison.waitFor({ state: "detached" });
  // Capabilities lost: the fast check is not silently sent as another mode.
  caps = null;
  const before = posted;
  // The server changed between selection and submit, without a manual refresh.
  await click("Run experiment");
  await p.getByText(/does not offer the fast check/).waitFor();
  assert.equal(
    await p
      .getByRole("button", { name: "Run experiment", exact: true })
      .count(),
    0,
  );
  assert.equal(posted, before);
  await click("Selected plan only");
  // Restore the original paired recommendation for the navigation check.
  Object.assign(fixture, structuredClone(paired));
  await upload();
  await p.getByText(paired.id + " ·", { exact: false }).waitFor();
  await click("Open this configuration in simulation");
  await p.getByText("Why this plan?").waitFor();
  console.log(
    "Contract UI only: start, poll, cancel, confirm, fast check gating, open configuration passed.",
  );
} finally {
  await browser.close();
}
