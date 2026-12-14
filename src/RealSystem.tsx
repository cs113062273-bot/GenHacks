import { useState } from "react";
import { MatchedOrders } from "./MatchedOrders";
import counts from "../docs/evidence/ob-counts.json";
import { ArrowRight, Check, Download, X } from "lucide-react";
import loop from "../docs/ob-loop.json";

// Closed loop on an external system: Online Boutique's checkout path, run natively, with faults and
// policies applied by a sidecar mesh. Audit counts and the matched-order study are separate exhibits.

type Predicted = {
  share: number;
  worst_median: number;
  worst_p10: number;
  worst_p90: number;
};
type Measured = {
  cohorts: number[];
  n: number[];
  worst: number;
  pass: boolean;
};
type Run = {
  scenario: string;
  id: string;
  role: string;
  x: number[];
  actions: string[];
  predicted: Predicted;
  measured: Measured;
};
type Fit = {
  calls: number;
  refused: number;
  slow: number;
  extra_median_ms: number | null;
};
type Scenario = {
  title: string;
  rate: number;
  plan_actions: string[] | null;
  repair_actions: string[] | null;
  counterexample?: string[];
  boundary: { minimal: boolean; evals: number } | null;
  local?: { checked: number; violations: number };
  fit: Record<string, Fit>;
  sha256: string | null;
  posthoc_refit?: { fit_from: string; share: number; worst_median: number }[];
};
type Doc = {
  target: number;
  deadline_ms: number;
  summary: {
    runs: number;
    agree: number;
    by_role: Record<
      string,
      { runs: number; passed: number; predicted_pass: number; agree: number }
    >;
  };
  scenarios: Record<string, Scenario>;
  runs: Run[];
};
const doc = loop as unknown as Doc;

const labels: Record<string, string> = {
  "payment-email": "Payment & email",
  "catalog-currency": "Catalog & currency",
  "shipping-payment": "Shipping & payment",
};
const countsByRun: Record<
  string,
  { ok: number[]; setupFailed: number; withoutSetup?: number }
> = counts.runs;
const archivedPlans: Record<string, string> = counts.plans;
const pct = (v: number, d = 2) => (100 * v).toFixed(d) + "%";
const steps = [
  ["incident baseline", "No action"],
  ["plan at incident", "Original plan"],
  ["plan at counterexample", "Plan under stress"],
  ["repair at counterexample", "Repair under stress"],
  ["repair at incident", "Repair at original load"],
] as const;
const mismatch = (r: Run) => r.predicted.share >= 0.5 !== r.measured.pass;
const key = (r: Run) => r.scenario + "/" + r.id;
const cohortLabels = ["1–3 items", "4–6 items", "7–8 items"];
const mistakes = doc.runs.filter(mismatch);
const held = doc.runs.filter((r) => r.role.startsWith("held-out"));
const action = (s: string) =>
  s === "retry refused Charge"
    ? "Retry Charge on Unavailable"
    : s === "queue SendOrderConfirmation"
      ? "Send email asynchronously"
      : s[0].toUpperCase() + s.slice(1);
const actionText = (r: Run) =>
  r.actions.map(action).join(" + ") || "No intervention";
const changes = (s: string) =>
  s
    .replace("->", "→")
    .replace(
      "slow reads (catalog, currency, shipping)",
      "slow catalog, currency and shipping calls",
    )
    .replace(" x1.", " ×1.");
const draws = (v: number) => Math.round(v * 24);
const formatCase = (r: Run) =>
  labels[r.scenario] ?? doc.scenarios[r.scenario].title;
function Verdict({ pass }: { pass: boolean }) {
  return pass ? (
    <span className="gain">
      <Check /> meets
    </span>
  ) : (
    <span className="loss">
      <X /> misses
    </span>
  );
}

function Scatter({ runs, target }: { runs: Run[]; target: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 560,
    H = 380,
    L = 56,
    B = 44,
    T = 14,
    R = 16;
  const lo =
    Math.floor(
      20 *
        Math.min(
          ...runs.flatMap((r) => [r.measured.worst, r.predicted.worst_p10]),
          target - 0.05,
        ),
    ) / 20;
  const sx = (v: number) => L + ((v - lo) / (1 - lo)) * (W - L - R),
    sy = (v: number) => H - B - ((v - lo) / (1 - lo)) * (H - B - T);
  const ticks = [];
  for (let v = lo; v <= 1.0001; v += 0.05) ticks.push(v);
  const h = hover === null ? null : runs[hover];
  return (
    <figure className="obScatter">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width={W}
        height={H}
        role="img"
        aria-label="Predicted against measured worst-cohort on-time share for every live run"
      >
        {ticks.map((v) => (
          <g key={v} className="grid">
            <line x1={sx(v)} x2={sx(v)} y1={T} y2={H - B} />
            <line x1={L} x2={W - R} y1={sy(v)} y2={sy(v)} />
            <text x={sx(v)} y={H - B + 18} textAnchor="middle">
              {Math.round(100 * v)}
            </text>
            <text x={L - 8} y={sy(v) + 4} textAnchor="end">
              {Math.round(100 * v)}
            </text>
          </g>
        ))}
        <line className="diag" x1={sx(lo)} y1={sy(lo)} x2={sx(1)} y2={sy(1)} />
        <line
          className="target"
          x1={sx(target)}
          x2={sx(target)}
          y1={T}
          y2={H - B}
        />
        <line
          className="target"
          x1={L}
          x2={W - R}
          y1={sy(target)}
          y2={sy(target)}
        />
        <text
          className="axis"
          x={(L + W - R) / 2}
          y={H - 6}
          textAnchor="middle"
        >
          Predicted worst cohort, median of 24 draws (%)
        </text>
        <text
          className="axis"
          transform={`translate(14 ${(T + H - B) / 2}) rotate(-90)`}
          textAnchor="middle"
        >
          Measured worst cohort (%)
        </text>
        {runs.map((r, i) => (
          <g
            key={r.scenario + r.id}
            onMouseEnter={() => setHover(i)}
            onMouseLeave={() => setHover(null)}
          >
            <line
              className="range"
              x1={sx(r.predicted.worst_p10)}
              x2={sx(r.predicted.worst_p90)}
              y1={sy(r.measured.worst)}
              y2={sy(r.measured.worst)}
            />
            <circle
              className={
                "dot" +
                (mismatch(r) ? " wrong" : "") +
                (hover === i ? " on" : "")
              }
              cx={sx(r.predicted.worst_median)}
              cy={sy(r.measured.worst)}
              r={hover === i ? 6 : 4.5}
            />
            <circle
              cx={sx(r.predicted.worst_median)}
              cy={sy(r.measured.worst)}
              r={12}
              fill="transparent"
            />
          </g>
        ))}
      </svg>
      {h && (
        <div
          className="tip"
          style={
            sx(h.predicted.worst_median) > W / 2
              ? {
                  right: W - sx(h.predicted.worst_median) + 14,
                  top: sy(h.measured.worst) - 10,
                }
              : {
                  left: sx(h.predicted.worst_median) + 14,
                  top: sy(h.measured.worst) - 10,
                }
          }
        >
          <b>{doc.scenarios[h.scenario].title}</b>
          <span>{h.role}</span>
          <span>
            Predicted {pct(h.predicted.worst_median)} (10–90%:{" "}
            {pct(h.predicted.worst_p10)}–{pct(h.predicted.worst_p90)})
          </span>
          <span>Measured {pct(h.measured.worst)}</span>
        </div>
      )}
      <figcaption>
        Each dot is a 40-second run. Orange marks a wrong pass/fail prediction.
        The bar spans the 10th to 90th percentile of the prediction over 24
        draws. Dashed lines mark the {Math.round(100 * target)}% target. The
        diagonal is perfect agreement.
      </figcaption>
    </figure>
  );
}

function RunDetail({ run: r }: { run: Run }) {
  const { n } = r.measured;
  const stored =
    archivedPlans[r.scenario] === doc.scenarios[r.scenario].sha256
      ? countsByRun[key(r)]
      : undefined;
  const record =
    stored &&
    stored.ok.every((ok, i) => Math.round(n[i] * r.measured.cohorts[i]) === ok)
      ? stored
      : undefined;
  const observed =
    record?.ok ??
    n.map((total, i) => Math.round(total * r.measured.cohorts[i]));
  const rates = n.map((v, i) => observed[i] / v);
  const low = rates.indexOf(Math.min(...rates));
  const deficit = Math.ceil(doc.target * n[low]) - observed[low];
  return (
    <div className="obInspect">
      <div className="row">
        <b>{formatCase(r)}</b>
        <span>{r.id}</span>
      </div>
      <h3 className={r.measured.pass ? "gain" : "loss"}>
        {r.measured.pass
          ? "All cart sizes met target"
          : cohortLabels[low] +
            " · " +
            deficit +
            " " +
            (deficit === 1 ? "order" : "orders") +
            " short"}
      </h3>
      <table>
        <thead>
          <tr>
            <th>Cart size</th>
            <th>On time</th>
            <th>Rate</th>
          </tr>
        </thead>
        <tbody>
          {n.map((total, i) => (
            <tr key={i} className={i === low ? "obLow" : ""}>
              <td>{cohortLabels[i]}</td>
              <td>
                {observed[i]} / {total}
              </td>
              <td className={rates[i] < doc.target ? "obFail" : ""}>
                {pct(rates[i])}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        {draws(r.predicted.share)} of 24 draws passed. The predicted median was{" "}
        <b>{pct(r.predicted.worst_median)}</b>.{" "}
        {mismatch(r) && <strong className="loss">Prediction missed.</strong>}
      </p>
      {record && record.setupFailed > 0 && (
        <p className="obFail">
          {record.setupFailed} cart setup failures included. Excluding them
          gives {pct(record.withoutSetup!)} in the worst group.
        </p>
      )}
      <p className="obAction">{actionText(r)}</p>
      {r.actions.includes("retry refused Charge") && (
        <p className="obCaution">
          Lab only · Payment retries can duplicate a charge if the response is
          lost.
        </p>
      )}
    </div>
  );
}

function StagePlot({
  runs,
  selected,
  select,
}: {
  runs: Run[];
  selected: Run;
  select: (r: Run) => void;
}) {
  const low =
    Math.floor(
      Math.min(...runs.map((r) => r.measured.worst), doc.target - 0.05) * 20,
    ) / 20;
  const pos = (n: number) => ((n - low) / (1 - low)) * 100 + "%";
  return (
    <div className="obPlot">
      <div className="obStage obTitles">
        <span>Worst cart group</span>
        <div>
          <span>{pct(low, 0)}</span>
          <strong style={{ left: pos(doc.target) }}>
            {pct(doc.target, 0)}
          </strong>
          <span>100%</span>
        </div>
        <span>Run 1</span>
        <span>Run 2</span>
      </div>
      {steps.map(([role, label]) => {
        const rs = runs.filter((r) => r.role === role);
        if (!rs.length) return null;
        const values = rs.map((r) => r.measured.worst);
        return (
          <div
            key={role}
            className={"obStage" + (rs.includes(selected) ? " picked" : "")}
          >
            <button onClick={() => select(rs[0])}>{label}</button>
            <div className="obTrack" aria-hidden="true">
              <span className="obThreshold" style={{ left: pos(doc.target) }} />
              <span
                className="obSpread"
                style={{
                  left: pos(Math.min(...values)),
                  right: "calc(100% - " + pos(Math.max(...values)) + ")",
                }}
              />
              {rs.map((r, i) => (
                <i
                  key={i}
                  className={r.measured.pass ? "ok" : ""}
                  style={{
                    left: pos(r.measured.worst),
                    top: i ? "57%" : "43%",
                  }}
                />
              ))}
            </div>
            {rs.map((r, i) => (
              <button
                aria-label={
                  label + ", run " + (i + 1) + ", " + pct(r.measured.worst)
                }
                aria-pressed={r === selected}
                key={r.id}
                className={r.measured.pass ? "gain" : "loss"}
                onClick={() => select(r)}
              >
                {pct(r.measured.worst)}
              </button>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function RunTable() {
  const [filter, setFilter] = useState("Misses");
  const rows =
    filter === "Misses" ? mistakes : filter === "Held out" ? held : doc.runs;
  const [focus, setFocus] = useState<Run>();
  const selected = focus && rows.includes(focus) ? focus : rows[0];
  return (
    <div className="obLedger">
      <div className="row">
        <h2>Run inspector</h2>
        <div className="seg">
          {["Misses", "Held out", "All"].map((s, i) => (
            <button
              key={s}
              aria-pressed={filter === s}
              onClick={() => {
                setFilter(s);
                setFocus(undefined);
              }}
            >
              {i === 0 ? "Wrong predictions" : s} ·{" "}
              {[mistakes, held, doc.runs][i].length}
            </button>
          ))}
        </div>
      </div>
      <div className="obSplit">
        <div className="scroll" key={filter}>
          <table>
            <thead>
              <tr>
                <th>Incident</th>
                <th>Run</th>
                <th>Draws met</th>
                <th>Median</th>
                <th>Measured</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr
                  key={key(r)}
                  onClick={() => setFocus(r)}
                  className={selected === r ? "chosen" : ""}
                >
                  <td>
                    <button
                      aria-pressed={selected === r}
                      onClick={() => setFocus(r)}
                    >
                      {formatCase(r)}
                    </button>
                  </td>
                  <td>{r.id}</td>
                  <td>{draws(r.predicted.share)}/24</td>
                  <td>{pct(r.predicted.worst_median)}</td>
                  <td>
                    {pct(r.measured.worst)} <Verdict pass={r.measured.pass} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {selected && <RunDetail run={selected} />}
      </div>
    </div>
  );
}

export function RealSystem() {
  const names = Object.keys(doc.scenarios);
  const [selected, select] = useState(
    doc.runs.find((r) => r.role === "plan at counterexample") ?? doc.runs[0],
  );
  if (!selected)
    return <section className="page">No measurements in this report.</section>;
  const name = selected.scenario,
    sc = doc.scenarios[name];
  const runs = doc.runs.filter(
    (r) => r.scenario === name && !r.role.startsWith("held-out"),
  );
  const original = runs.filter((r) => r.role === "plan at incident");
  const broken = runs.filter((r) => r.role === "plan at counterexample");
  const repaired = runs.filter((r) => r.role === "repair at counterexample");
  const count = (rs: Run[]) => rs.filter((r) => r.measured.pass).length;
  const refit = sc.posthoc_refit;
  const isBroken = original.length > 0 && count(original) === 0;
  const recovered = repaired.length > 0 && count(repaired) === repaired.length;
  return (
    <section className="page real">
      <div className="obContent">
        <div className="row">
          <div>
            <div className="obEyebrow">
              Online Boutique · Recorded gRPC experiments
            </div>
            <h1>Can the checkout plan survive a worse incident?</h1>
          </div>
          <a
            className="outline"
            href={new URL("../docs/ob-loop.json", import.meta.url).href}
            download="ob-loop.json"
          >
            <Download />
            Run data
          </a>
        </div>
        <p className="lead">
          Seven local services, injected faults. Each cart group needs{" "}
          {pct(doc.target, 0)} of orders to succeed within {doc.deadline_ms} ms.
        </p>
        <div className="obTabs">
          {names.map((n) => (
            <button
              key={n}
              aria-pressed={n === name}
              onClick={() => {
                const items = doc.runs.filter((r) => r.scenario === n);
                select(
                  items.find(
                    (r) => mismatch(r) && r.role === "plan at incident",
                  ) ??
                    items.find((r) => r.role === "plan at counterexample") ??
                    items[0],
                );
              }}
            >
              {labels[n] ?? doc.scenarios[n].title}
              {doc.runs.some((r) => r.scenario === n && mismatch(r)) && (
                <span className="obFlag">Prediction errors</span>
              )}
            </button>
          ))}
        </div>
        <div className="obFinding" aria-live="polite">
          <MatchedOrders digest={sc.sha256} />
          <h2>
            {isBroken
              ? "The plan already failed at the original load."
              : recovered &&
                  broken.length === 2 &&
                  !count(broken) &&
                  original.length === 2 &&
                  count(original) === 2
                ? "The plan passed twice, broke under stress, then recovered."
                : sc.title}
          </h2>
          <p>
            {isBroken && !sc.repair_actions
              ? "No repair in the tested set met the model’s criteria."
              : original[0] && actionText(original[0])}
            {!isBroken && repaired[0] && (
              <>
                {" "}
                <ArrowRight /> <b>Added</b>{" "}
                {repaired[0].actions
                  .filter((s) => !original[0].actions.includes(s))
                  .map(action)
                  .join(" + ")}
              </>
            )}
          </p>
        </div>
        <div className="obSplit">
          <div>
            <StagePlot runs={runs} selected={selected} select={select} />
            <div className="obShift">
              <b>What changed under stress</b>
              <p>
                {sc.counterexample?.map(changes).join(" · ") ??
                  "No stress condition recorded."}
              </p>
            </div>
          </div>
          <RunDetail run={selected} />
        </div>
        <details className="obMethods" key={name}>
          <summary>
            How the plan was chosen · {sc.rate} orders/s · One 40-second
            observation
          </summary>
          <p>
            Reflow fits delays and refusals from call records and a fault-free
            calibration. It selects the cheapest action set with at least 22
            passes in 24 draws. The repair must also pass that test under
            stress. The search checks one grid step down per active factor.
            Measurements use different seeds for every run.
          </p>
          <p>
            Slow calls by method —{" "}
            {Object.entries(sc.fit)
              .filter(([, v]) => v.slow > 0)
              .map(([k, v]) => k + " " + pct(v.slow, 1))
              .join(", ")}
            .
          </p>
          {refit && (
            <p>
              After measurement, fitting on each no-action run gave{" "}
              {refit
                .slice(1)
                .map((r) => draws(r.share))
                .join(" and ")}{" "}
              passes out of 24, compared with {draws(refit[0].share)} in the
              frozen forecast. These diagnostics did not change the plan.
            </p>
          )}
          <p>
            Payment retries were tested with injected pre-dispatch refusals. A
            general Unavailable response cannot establish that payment was never
            processed. Do not deploy this retry policy on a payment provider.
          </p>
          <p>
            Plan SHA-256 <code>{sc.sha256}</code>
          </p>
          {sc.sha256 === archivedPlans[name] && (
            <a
              className="link"
              href={
                new URL("../docs/evidence/ob-checkout.zip", import.meta.url)
                  .href
              }
              download="ob-checkout.zip"
            >
              <Download />
              Original audit data · Frozen plans, calibration and filtered logs
            </a>
          )}
        </details>
        <div className="obRule" />
        <div className="obCalibration">
          <Scatter runs={doc.runs} target={doc.target} />
          <div>
            <h2>
              {doc.summary.agree} of {doc.runs.length} predictions matched
            </h2>
            <p>
              Each run measures the worst of three cart groups. A forecast
              passes when at least half of the 24 simulated workloads pass.
            </p>
            <p>
              <b>
                {held.filter((r) => !mismatch(r)).length} of {held.length}
              </b>{" "}
              matched on held-out runs. The same eight stress settings were
              reused across incidents. These runs share three fitted models.
            </p>
            <p className="obFail">
              {mistakes.filter((r) => r.measured.pass).length} predicted misses
              actually passed. {mistakes.filter((r) => !r.measured.pass).length}{" "}
              predicted passes failed.
            </p>
            <p>
              New workloads change both cart contents and arrival times. Run
              numbers do not identify matched orders.
            </p>
          </div>
        </div>
        <RunTable />
      </div>
    </section>
  );
}
