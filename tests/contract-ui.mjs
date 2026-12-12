// Test-only Playwright interception. No server, no fixture data in the app or dist.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { request, job } from "../contracts/wire.ts";
import { simulate, difference } from "../src/engine.ts";
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || "chrome",
});
try {
  const p = await browser.newPage({ viewport: { width: 1350, height: 850 } });
  p.setDefaultTimeout(5000);
  let snapshot,
    finish = false,
    posted = 0;
  const version = "reflow.v1",
    message = "Automated interface test only";
  await p.route("**/api/v1/**", async (route) => {
    const r = route.request(),
      path = new URL(r.url()).pathname;
    if (path.endsWith("/health"))
      return route.fulfill({ json: { ready: true, message, version } });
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
      const { input, mask } = snapshot.request;
      const a = simulate(input, 0),
        b = simulate(input, mask);
      const summary = ({ mask, cost, retries, ...rest }) => rest;
      snapshot.status = "completed";
      snapshot.trials = [
        {
          index: 1,
          mask,
          phase: "confirm",
          ...difference(a, b),
          baseline: summary(a.result),
          candidate: summary(b.result),
          predictedGain: null,
          gainCI: null,
          reason: message,
        },
      ];
      snapshot.decision = { mask, verdict: "inconclusive", detail: message };
    }
    await route.fulfill({ json: job.parse(snapshot) });
  });
  const click = (name) => p.getByRole("button", { name, exact: true }).click();
  await p.goto(
    (process.env.REFLOW_URL ?? "http://127.0.0.1:5173") + "/#sandbox",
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
  await p.getByText(/Measured gain/).waitFor();
  await click("Open this configuration in simulation");
  await p.getByText("Why this plan?").waitFor();
  console.log(
    "Contract UI only: start, poll, cancel, confirm, open configuration passed.",
  );
} finally {
  await browser.close();
}
