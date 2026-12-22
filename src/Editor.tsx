import { useState } from "react";
import { Download } from "lucide-react";
import schedules from "../docs/azure-windows.json";
import {
  input,
  settings,
  type Input,
  type Config,
  type Settings,
} from "../contracts/wire";
import {
  parseCSV,
  validateConfig,
  arrivals,
  actions,
  policyCost,
  selected,
  rate,
  services,
  difference,
  fmtCost,
  rowDetail,
  rowCost,
  settingRows,
  type Lab,
  type Policy,
  type Run,
  type Result,
} from "./engine";
import { Modal, pct, labName } from "./common";
import { lab } from "./lab";
import { download } from "./Sandbox";
const fields = [
  ["rate", "Base orders / s", 5, 100],
  ["surge", "Surge load (% of base)", 100, 350],
  ["deadline", "Order deadline (ms)", 200, 1500],
  ["payment", "Surge payment time (ms)", 20, 350],
  ["stock", "Surge stock read (ms)", 10, 250],
  ["failure", "Branch failure (%)", 0, 35],
  ["seed", "Random seed", 1, 2147483647],
] as const;
export function Editor({
  c,
  goals,
  close,
  save,
}: {
  c: Config;
  goals: boolean;
  close: () => void;
  save: (input: Input, s: Settings, mask?: number, policy?: Policy) => void;
}) {
  const [arr, setArr] = useState(c.input.arrivals),
    [err, setErr] = useState("");
  return (
    <Modal title={goals ? "Target & budget" : "Edit workload"} close={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const obj = Object.fromEntries(
            [...new FormData(e.currentTarget)].map(([k, v]) => [k, Number(v)]),
          );
          if (goals) {
            const s = settings.parse(obj);
            save(c.input, s);
          } else
            save(
              input.parse({ ...c.input, ...obj, arrivals: arr }),
              c.settings,
            );
        }}
      >
        {goals ? (
          <>
            <p>
              The target applies to all orders and each nonempty surge. Plans
              meeting it are ranked by change cost, then worst on-time rate. If
              all miss, the highest worst rate wins.
            </p>
            <div className="fields">
              <label>
                On-time target (%)
                <input
                  name="target"
                  type="number"
                  required
                  min={70}
                  max={100}
                  defaultValue={c.settings.target}
                />
              </label>
              <label>
                Change budget (points)
                <input
                  name="budget"
                  type="number"
                  min={0}
                  max={10}
                  required
                  defaultValue={c.settings.budget}
                />
              </label>
            </div>
            <p>
              Each changed setting costs one point. Each added payment worker costs ½ point, stock ⅔ and ledger 1½. Updating the goal selects the best eligible preset.
            </p>
          </>
        ) : (
          <>
            <p>
              Surges run at 4–10 s and 14–20 s. Service times are means. Failure
              probability applies to each inventory and payment attempt.
            </p>
            <div className="fields">
              {fields.map(([k, v, min, max]) => (
                <label key={k}>
                  {v}
                  <input
                    name={k}
                    min={min}
                    max={max}
                    type="number"
                    required
                    defaultValue={c.input[k]}
                    disabled={!!arr && (k === "rate" || k === "surge")}
                  />
                </label>
              ))}
            </div>
            {arr && (
              <div className="row">
                <b>{arr.length} imported arrivals</b>
                <button
                  type="button"
                  className="link"
                  onClick={() => setArr(null)}
                >
                  Use generated arrivals
                </button>
              </div>
            )}
            <label className="traffic">
              Azure Functions 2021 · 20× replay{" "}
              <select
                aria-label="Azure arrival window"
                value={schedules.findIndex(
                  (a) =>
                    a.length === arr?.length && a.every((t, i) => t === arr[i]),
                )}
                onChange={(e) => setArr(schedules[+e.target.value] ?? null)}
              >
                <option value="-1">
                  {arr &&
                  !schedules.some(
                    (a) =>
                      a.length === arr.length &&
                      a.every((t, i) => t === arr[i]),
                  )
                    ? "CSV schedule"
                    : "Generated"}
                </option>
                {schedules.map((a, i) => (
                  <option value={i} key={i}>
                    Window {i + 1} · {a.length} orders
                  </option>
                ))}
              </select>
            </label>
            <small>
              Microsoft ·{" "}
              <a
                className="link"
                target="_blank"
                rel="noreferrer"
                href="https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md"
              >
                CC BY 4.0 trace
              </a>{" "}
              · Only arrival times are reused.
            </small>
            <label className="file">
              Load arrivals (.csv) or saved configuration (.json)
              <input
                type="file"
                accept=".json,.csv"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file)
                    try {
                      setErr("");
                      const raw = await file.text();
                      if (file.name.toLowerCase().endsWith(".csv"))
                        setArr(parseCSV(raw));
                      else {
                        const data = JSON.parse(raw),
                          { policy, ...wire } = lab.parse(data.config ?? data),
                          saved = validateConfig(wire);
                        if (policy && policyCost(policy) > saved.settings.budget + 1e-9)
                          throw Error("The plan exceeds its budget.");
                        save(saved.input, saved.settings, saved.mask, policy);
                      }
                    } catch (e) {
                      setErr(
                        e instanceof Error && e.message.startsWith("Use ")
                          ? e.message
                          : "Choose a valid Reflow configuration or CSV file.",
                      );
                    }
                }}
              />
            </label>
            <p>
              CSV replaces generated traffic. Use one column named{" "}
              <code>at_ms</code>, sorted from 0 to 23,999 ms. JSON opens a saved
              plan immediately.
            </p>
            {err && <p role="alert">{err}</p>}
          </>
        )}
        <div className="row buttons">
          <button className="outline" type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary">Find best plan</button>
        </div>
      </form>
    </Modal>
  );
}
export function Export({
  c,
  a,
  b,
  list,
  close,
}: {
  c: Lab;
  a: Run;
  b: Run;
  list: Result[];
  close: () => void;
}) {
  const diff = difference(a, b);
  const report = [
    "# Reflow · checkout simulation",
    "",
    labName(c),
    "",
    "This is a simulated comparison. Local service measurements are available separately in Local testbed.",
    "",
    ...(c.input.arrivals &&
    schedules.some(
      (a) =>
        a.length === c.input.arrivals!.length &&
        a.every((t, i) => t === c.input.arrivals![i]),
    )
      ? [
          "Arrival times adapted at 20× speed from Microsoft Azure Functions 2021, CC BY 4.0. https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md",
        ]
      : []),
    "Deadline " +
      c.input.deadline +
      " ms · target " +
      c.settings.target +
      "% overall and per nonempty surge · cost " +
      fmtCost(b.result.cost) +
      "/" +
      c.settings.budget +
      " points.",
    "",
    "| Run | On time | Surge 1 | Surge 2 | Branch attempts | Expired worker-ms | Successful p95 |",
    "|---|---|---|---|---|---|---|",
    ...[a.result, b.result].map((r, j) =>
      [
        "",
        j ? "Plan" : "Incident",
        r.onTime + "/" + r.offered + " (" + pct(rate(r)) + ")",
        ...r.waves.map((w) => (w.offered ? w.onTime + "/" + w.offered : "–")),
        r.attempts,
        r.orphanMs,
        r.p95Ms === null ? "–" : r.p95Ms + " ms",
        "",
      ].join(" | "),
    ),
    "",
    diff.rescued +
      " rescued, " +
      diff.regressed +
      " regressed. Each order is counted once at its original arrival.",
    "",
    ...(c.policy
      ? settingRows
          .filter((r) => rowCost(c.policy!, r.key) > 1e-9)
          .map((r) => "- " + r.title + " · " + rowDetail(c.policy!, r.key))
      : selected(c.mask).map((a) => "- " + a.title + " · " + a.note)),
    "",
    "## Reproduction",
    "",
    "Reflow v1. Save the following JSON and open it under Edit workload.",
    "",
    "~~~json",
    JSON.stringify(c),
    "~~~",
  ].join("\n");
  return (
    <Modal title="Export simulation" close={close}>
      <p>
        Include the exact input and selected plan. Imported arrival times are
        included in each file.
      </p>
      <div className="exports">
        {[
          ["Handoff summary", "reflow.md", report],
          ["Reopenable configuration", "reflow.json", c],
          [
            "Arrival schedule",
            "arrivals.csv",
            ["at_ms", ...arrivals(c.input)].join("\n"),
          ],
          [
            "Full evidence and plan ranking",
            "reflow-evidence.json",
            {
              version: "reflow.v1",
              source: "simulation",
              config: c,
              services,
              actions,
              baseline: a,
              plan: b,
              ranking: list,
            },
          ],
        ].map(([title, name, data]) => (
          <button
            className="outline"
            key={String(name)}
            onClick={() => download(String(name), data)}
          >
            <Download />
            {String(title)} <small>{String(name)}</small>
          </button>
        ))}
      </div>
    </Modal>
  );
}
export function Help({ close }: { close: () => void }) {
  return (
    <Modal title="How Reflow works" close={close}>
      <p>
        Compare ways to keep checkout orders on time through two
        traffic surges. The lab runs a discrete-event simulation in your
        browser.
      </p>
      <h3>Read the map</h3>
      <p>
        Checkout needs both inventory and payment. Each extra layer represents
        up to one worker pool of waiting calls. Orange starts above three pools.
        Select a service to see its queue and expired work. Dashed loops mark
        heavy retries. Flow marks show call activity.
      </p>
      <h3>Replay the same traffic</h3>
      <p>
        Switch between Incident and With plan to see the same orders change. In
        Order outcomes, each column covers 250 ms. Select a mark to compare both
        traces. Drag to seek or press Space to play. Use left and right to seek,
        up and down to pick an order and Enter to open it. Shaded bands mark
        surges. Queues show the end of each 250 ms bin. Retry rates and on-time
        percentages use a trailing second. Orders are grouped by arrival,
        including misses.
      </p>
      <h3>Challenge the plan</h3>
      <p>
        Tune any setting and inspect both runs in Orders. Every plan sees the
        same seeded inputs. Both branches start with 120 ms timeouts and two
        retries. Late work can still consume slots. Database calls model
        idempotent operations.
      </p>
      <p>
        Break this plan searches for a small change that defeats the plan.
        Repair the break compares the current and tuned settings on 24 new
        draws. Select a pair to replay its exact workload. Explore other stress
        levels to see how cost changes across a wider search.
      </p>
      <h3>Verify separately</h3>
      <p>
        Local testbed can measure your exact tuned plan or search the 64 preset combinations on local services. Recorded runs are available offline. A simulation winner is specific to this schedule and the
        settings searched. Use another
        seed to probe sensitivity. Real system shows recorded live runs of the
        same loop on Online Boutique, a separate open-source shop with its own
        services and actions.
      </p>
    </Modal>
  );
}
