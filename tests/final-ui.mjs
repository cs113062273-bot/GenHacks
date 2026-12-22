// Standalone smoke test on the production bundle. No API or live testbed required.
import { chromium } from "playwright";
import { preview } from "vite";
import assert from "node:assert/strict";
import { readFileSync, mkdirSync } from "node:fs";
const doc = JSON.parse(readFileSync("docs/ob-loop.json"));
const browser = await chromium.launch({ channel: "chrome" });
const server = await preview({
  preview: { host: "127.0.0.1", port: 5408, strictPort: true },
});
try {
  const p = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.method() === "POST") errors.push("Unexpected POST");
  });
  p.setDefaultTimeout(20000);
  mkdirSync(".work", { recursive: true });
  const shot = async (name) => {
    await p.evaluate(() => document.fonts.ready);
    await p.mouse.move(1, 1);
    await p.waitForTimeout(230); // Let focus and active-state color transitions settle.
    await p.screenshot({ path: ".work/final-" + name + ".png" });
  };
  const click = (name) => p.getByRole("button", { name }).first().click();
  await p.goto("http://127.0.0.1:5408/");
  await p.locator(".boundary:enabled").waitFor();
  await shot("lab");
  await click(/Break this plan/);
  await p.getByText("94.95%", { exact: true }).first().waitFor();
  const stress = p.getByRole("slider", {name:"Stress level"});
  await stress.press("Home");
  await p.getByText("23 pass", {exact:true}).waitFor();
  await stress.press("End");
  await p.getByText("22 miss", {exact:true}).waitFor();
  await shot("boundary");
  await click(/Replay a missed draw/);
  await click("Inspect worst group misses");
  assert.equal(
    await p.getByLabel("Order outcome").inputValue(),
    "Worst group misses",
  );
  assert.ok((await p.locator(".orderItem").count()) > 0);
  await shot("orders");
  await click("Restore original");
  await p.locator(".boundary:enabled").waitFor();
  await p.getByRole("link", { name: "Real system" }).click();
  await p.getByText("191 / 202", { exact: true }).first().waitFor();
  await shot("boutique");
  await click(/Follow the same 813 carts/);
  const [zip] = await Promise.all([
    p.waitForEvent("download"),
    p.getByRole("link", {name:/Download all four/}).click(),
  ]);
  assert.ok(readFileSync(await zip.path()).equals(readFileSync("docs/evidence/ob-matched.zip")));
  await click("Regressed · 9");
  assert.equal(await p.locator(".matchedRows tbody tr").count(), 9);
  await shot("matched");
  await p.getByLabel("Comparison", { exact: true }).selectOption("3");
  assert.equal(await p.locator(".matchedRows tbody tr").count(), 38);
  await p.keyboard.press("Escape");
  await click(/Repair under stress, run 1/);
  assert.match(
    await p.locator(".obSplit").first().innerText(),
    /All cart sizes met target/,
  );
  await click(/Catalog & currency/);
  await click(/No action, run 1/);
  assert.match(
    await p.locator(".obSplit").first().innerText(),
    /46 cart setup failures/,
  );
  await p.setViewportSize({ width: 1280, height: 800 });
  await click(/Shipping & payment Prediction/);
  await p.getByText("176 / 186", { exact: true }).first().waitFor();
  await shot("shipping");
  await click(/Original plan, run 2/);
  assert.match(await p.locator(".obSplit").first().innerText(), /291 \/ 307/);
  const [download] = await Promise.all([
    p.waitForEvent("download"),
    p.getByRole("link", { name: "Run data" }).click(),
  ]);
  assert.deepEqual(JSON.parse(readFileSync(await download.path())), doc);
  const rows = p.locator(".obLedger .scroll tbody tr");
  assert.equal(await rows.count(), 5);
  await click(/Held out ·/);
  assert.equal(await rows.count(), 40);
  await click(/All ·/);
  assert.equal(await rows.count(), 66);
  await rows.last().click();
  assert.ok(
    (await p.locator(".obLedger .obInspect").innerText()).includes(
      doc.runs.at(-1).id,
    ),
  );
  for (const [width, height] of [
    [1120, 720],
    [1280, 800],
    [1440, 900],
    [1920, 1080],
  ]) {
    await p.setViewportSize({ width, height });
    assert.ok(
      await p
        .locator("section.real")
        .evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
    );
  }
  assert.deepEqual(errors, []);
  console.log(
    "Lab replay → missed orders → restore, 3 incidents, 5/40/66 filters and exact export passed.",
  );
} finally {
  await browser.close();
  await server.close();
}
