import { chromium } from "playwright";
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { config, request } from "../contracts/wire.ts";
const root = process.env.REFLOW_URL ?? "http://127.0.0.1:5173";
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || "chrome",
  headless: true,
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.setDefaultTimeout(6000);
const btn = (name) => page.getByRole("button", { name, exact: true });
const click = (name) => btn(name).click();
const see = (text) => page.getByText(text, { exact: false }).first().waitFor();
const tab = (name) => page.getByRole("link", { name, exact: true }).click();
const snap = async (name) => {
  await page.mouse.move(1, 1);
  await page.waitForTimeout(750);
  await page.screenshot({ path: (process.env.REFLOW_SHOTS ?? "docs/screens") + "/" + name + ".png" });
};
const getFile = async (action) => {
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    action(),
  ]);
  return await readFile(await download.path());
};
try {
  await mkdir(process.env.REFLOW_SHOTS ?? "docs/screens", { recursive: true });
  await page.goto(root);
  await see("Why this plan?");
  await page.locator("canvas").waitFor();
  await page.locator(".boundary:enabled").waitFor({ timeout: 20000 });
  await snap("lab");
  await click("Why this plan?");
  await see("additional simulations");
  console.log(await page.locator("dialog").innerText());
  await snap("sensitivity");
  await page.keyboard.press("Escape");
  await click("Preview recovery");
  await snap("recovered");
  const cursor = page.getByLabel("Replay time");
  await cursor.press("ArrowUp");
  const order = await page.locator(".orderTip b").first().innerText();
  await cursor.press("Enter");
  await see(order + " ·");
  await page.locator(".orderItem[aria-pressed=true]").waitFor();
  await click("Locate on map");
  await btn(order).waitFor();
  await page.keyboard.press("Escape");
  await click("Incident");
  await page.getByRole("button", { name: /Payment, .*inspect/ }).click();
  await see("Busy slots");
  await snap("inspect");
  await click("Close service");
  await click("Play replay");
  await page.waitForTimeout(530);
  await click("Pause replay");
  await page.getByLabel("Replay time").press("Home");
  await see("0.25");
  await page.getByLabel("Timeline metric").selectOption("Queue depth");
  await click("Zoom in");
  await click("Reset view");
  await click("2D");
  await click("3D");
  await click("Expand map");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Increase Attempt timeout" }).click();
  await click("Use best preset");
  await tab("Plans");
  await click("Stress-test plans");
  await see("Eight scenarios per plan");
  await snap("stress");
  await page.locator(".detail").first().click();
  await click("Replay case 3");
  await click("Restore original");
  await tab("Plans");
  await click("Single changes");
  await snap("plans");
  await page.locator(".plain").first().click();
  await click("Use best preset");
  await tab("Orders");
  await page.getByLabel("Order number").fill("100");
  await see("Order #100");
  await snap("orders");
  await click("Locate on map");
  await click("Edit target and budget");
  await page.locator("input[name=budget]").fill("0");
  await click("Find best plan");
  await see("No preset meets");
  await click("Edit target and budget");
  await page.locator("input[name=budget]").fill("5");
  await click("Find best plan");
  await click("Export");
  const buf = await getFile(() =>
    page.getByText("Reopenable configuration").click(),
  );
  config.parse(JSON.parse(buf));
  await click("Close");
  await click("Edit workload");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "bad.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("at_ms\n400\n0"),
    });
  await see("Use 1–4,500");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "schedule.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("at_ms\n400\n600\n18000"),
    });
  await click("Find best plan");
  await see("3 orders");
  await click("Edit workload");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "config.json",
      mimeType: "application/json",
      buffer: buf,
    });
  await see("Why this plan?");
  await page.route("**/api/v1/**",route=>route.fulfill({status:503,json:{message:"Testing offline"}}));
  await tab("Local testbed");
  await see("Runner offline");
  const req = await getFile(() => click("Export run request"));
  request.parse(JSON.parse(req));
  await snap("sandbox");
  await tab("Recovery lab");
  await page.setViewportSize({ width: 1280, height: 720 });
  await click("Checkout retry storm");
  await page.getByText("Inventory bottleneck").click();
  await see("Why this plan?");
  await page.getByLabel("Timeline metric").selectOption("Order outcomes");
  await snap("inventory");
  await click("Inventory bottleneck");
  await page.getByText("Healthy checkout").click();
  await see("No net change");
  await see("Why this plan?");
  await click("Healthy checkout");
  await page.getByText("Checkout retry storm").click();
  await see("Why this plan?");
  await snap("compact");
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.getByLabel("Timeline metric").selectOption("On-time orders");
  await snap("wide");
  await click("Checkout retry storm");
  await page.getByText("Azure traffic", { exact: true }).click();
  await see("595 orders");
  await see("Why this plan?");
  await click("Edit workload");
  await page.getByLabel("Azure arrival window").selectOption("18");
  await click("Find best plan");
  await see("2329 orders");
  await see("Why this plan?");
  await click("Why this plan?");
  await see("additional simulations");
  await snap("limit");
  assert.deepEqual(errors, []);
  console.log("Desktop lab flow passed.");
} finally {
  await browser.close();
}
