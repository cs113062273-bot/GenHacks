import { useEffect, useState } from "react";
import { Download, Play, Check, ChevronRight } from "lucide-react";
import type { Input } from "../contracts/wire";
import { planOf, policyKey, policyOf, type Lab, type Policy } from "./engine";
import { Repair } from "./RepairPanel";
import { Harden } from "./Harden";
import { Modal, planName, labName } from "./common";
import { download } from "./Sandbox";
import { initial, arrivals } from "./engine";
import opening from "../docs/evidence/seed-271/opening.json";
import measured from "../docs/evidence/seed-271/boundary.json";

type Pair = (typeof measured.pairs)[number];
// Earlier testbed pairs for the lab's opening case, shown only when the lab holds exactly that case.
function evidenceFor(c: Lab, x: number[] | undefined) {
  const same =
    !c.policy &&
    (Object.keys(initial) as (keyof Input)[]).every(
      (k) => JSON.stringify(c.input[k]) === JSON.stringify(initial[k]),
    ) &&
    c.settings.target === measured.target &&
    !!x &&
    x.every((v, i) => Math.abs(v - measured.x[i]) < 1e-9);
  const rows = measured.pairs.filter((p) => p.mask === c.mask);
  return same && rows.length ? rows : null;
}
import {
  describe,
  shift,
  planningSeeds,
  sentence,
  factors,
  zero,
  type Boundary,
  type Holding,
} from "./boundary";

export type BoundaryState = {
  key: string;
  boundary: Boundary;
  replay: Input | null;
  rows?: Holding[];
  front?: Holding[];
  repair?: (Holding & { atCounterexample: number }) | null;
  progress?: number;
};
export const boundaryKey = (c: Lab) =>
  JSON.stringify([c.input, c.policy ? policyKey(c.policy) : c.mask, c.settings.target]);

// One worker per configuration: the plan's boundary first, then every plan's margin for the frontier.
const openingKey = JSON.stringify([opening.input,opening.boundary.mask,opening.target]);
const openingState:BoundaryState={ key: openingKey, boundary: opening.boundary, replay:null };
export function useBoundary(c: Lab | undefined, showFrontier=false) {
  const [state, setState] = useState<BoundaryState>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!c) return;
    const key = boundaryKey(c);
    setFailed(false);
    if(key===openingKey&&!showFrontier)return;
    const id = setTimeout(() => {
      const w = new Worker(new URL("./boundary.worker.ts", import.meta.url), {
        type: "module",
      });
      w.onmessage = ({ data }) =>
        setState((s) =>
          data.kind === "boundary"
            ? { key, boundary: data.boundary, replay: data.replay }
            : s?.key !== key
              ? s
              : data.kind === "progress"
                ? { ...s, progress: data.done / data.total }
                : {
                    ...s,
                    rows: data.rows,
                    front: data.front,
                    repair: data.repair,
                    progress: 1,
                  },
        );
      w.onerror = () => setFailed(true);
      w.postMessage({
        input: c.input,
        mask: planOf(c),
        showFrontier,
        target: c.settings.target,
      });
      cleanup = () => w.terminate();
    }, 400);
    let cleanup = () => clearTimeout(id);
    return () => cleanup();
  }, [c && boundaryKey(c), showFrontier]);
  return {
    state: c && state?.key === boundaryKey(c) ? state : c&&boundaryKey(c)===openingKey?openingState:undefined,
    failed,
  };
}

const draws = (share: number) => Math.round(share * 24);
export const uniformText = (c: Input, t: number) =>
  sentence(
    describe(
      c,
      zero().map(() => t),
    ).map((d) => d.short),
  );
// The factor that breaks the plan with the smallest change on its own, in the user's units.
export function weakest(c: Input, b: Boundary) {
  let best = -1;
  b.axes.forEach((t, i) => {
    if (t !== null && (best < 0 || t < b.axes[best]!)) best = i;
  });
  if (best < 0) return null;
  return describe(
    c,
    zero().map((_, j) => (j === best ? b.axes[best]! : 0)),
  )[0];
}

export function BoundarySummary({
  input,
  state,
  failed,
  open,
}: {
  input: Input;
  state?: BoundaryState;
  failed: boolean;
  open: () => void;
}) {
  const b = state?.boundary;
  const w = b && weakest(input, b);
  return (
    <button
      className="boundary"
      title="Failure boundary"
      onClick={open}
      disabled={!b}
      aria-haspopup="dialog"
    >
      <span>
        {b?.counterexample && b.base >= 0.5
          ? "Break this plan"
          : "Failure boundary"}
      </span>
      <b
        className={
          !b ? "" : b.margin === null ? "gain" : b.margin < 0.25 ? "loss" : ""
        }
      >
        {failed
          ? "Search failed"
          : !b
            ? "Searching…"
            : b.base < 0.5
              ? `Misses on ${24 - draws(b.base)} of 24 draws`
              : b.margin === null
                ? "No joint break found"
                : w
                  ? w.short
                  : "Multiple factors"}
      </b>
      <ChevronRight />
    </button>
  );
}

function Pressure({
  config,
  x,
  replay,
}: {
  config: Lab;
  x: number[];
  replay: (input: Input,plan?:Policy) => void;
}) {
  const [level, setLevel] = useState(10);
  const [columns, setColumns] = useState<number[][]>([]);
  const [error, setError] = useState(false);
  const key = boundaryKey(config);
  useEffect(() => {
    const worker = new Worker(
      new URL("./pressure.worker.ts", import.meta.url),
      { type: "module" },
    );
    worker.onmessage = ({ data }) =>
      setColumns((old) => {
        const next = old.slice();
        next[data.step] = data.rates;
        return next;
      });
    worker.onerror = () => setError(true);
    worker.postMessage({ config, x });
    return () => worker.terminate();
  }, [key, JSON.stringify(x)]);
  if (error)
    return <p>Stress sweep unavailable. See the computed boundary below.</p>;
  const column = columns[level];
  const passed = (v: number) => v * 100 + 1e-9 >= config.settings.target;
  const misses = column?.filter((v) => !passed(v)).length;
  const change = x.map((v) => (v * level) / 10);
  const text = describe(config.input, change)
    .filter((d) => d.from !== d.to)
    .map((d) => d.short)
    .join(" · ");
  const worst = column?.indexOf(Math.min(...column));
  return (
    <div className="stressPair"><section className="pressure">
      <div className="row">
        <h3>Turn up the pressure</h3>
        <span role="status">
          {column ? (
            <>
              <b className="gain">{24 - misses} pass</b> ·{" "}
              <b className="loss">{misses} miss</b>
            </>
          ) : (
            "Simulating…"
          )}
        </span>
      </div>
      <p>
        24 planning draws. Select a column to replay its worst run.
      </p>
      <div className="sweep" role="group" aria-label="Stress levels">
        {Array.from({ length: 11 }, (_, k) => (
          <button
            key={k}
            aria-pressed={level === k}
            aria-label={
              `Stress step ${k} of 10` +
              (columns[k] ? `, ${columns[k].filter(passed).length} pass` : "")
            }
            onClick={() => setLevel(k)}
          >
            {Array.from({ length: 24 }, (_, j) => (
              <i
                key={j}
                className={
                  !columns[k] ? "" : passed(columns[k][j]) ? "pass" : "miss"
                }
              />
            ))}
          </button>
        ))}
      </div>
      <input
        aria-label="Stress level"
        type="range"
        min={0}
        max={10}
        value={level}
        onChange={(e) => setLevel(+e.target.value)}
      />
      <div className="row">
        <small>Original load</small>
        <small>Breaking change</small>
      </div>
      <p>{text || "Original workload"}</p>
      <button
        className="primary"
        disabled={!column}
        onClick={() => {
          const s = shift(config.input, change);
          replay({
            ...s,
            arrivals: arrivals(s),
            seed: planningSeeds(config.input.seed)[worst],
          });
        }}
      >
        <Play />
        {misses ? "Replay a missed draw" : "Replay the lowest passing draw"}
        {column && " · " + (column[worst] * 100).toFixed(2) + "% worst group"}
      </button>
    </section>
    <Repair config={config} x={x} step={level} replay={replay}/></div>
  );
}

export function BoundaryDialog({
  config: c,
  state,
  close,
  replay,
  use,
}: {
  config: Lab;
  state: BoundaryState;
  close: () => void;
  replay: (input: Input,plan?:Policy) => void;
  use: (plan: number | Policy) => void;
}) {
  const [explore,setExplore]=useState(false);
  const b = state.boundary,
    cx = b.counterexample,
    target = c.settings.target;
  const changes = cx ? describe(c.input, cx.x) : [];
  const evidence = evidenceFor(c, cx?.x);
  return (
    <Modal title="Failure boundary" close={close}>
      <h3>{labName(c)}{state.key===openingKey&&" · Saved simulation"}</h3>
      {cx && changes.length > 0 && (
        <Pressure config={c} x={cx.x} replay={replay} />
      )}
      <p>
        At the original load, <b>{draws(b.base)} of 24</b> draws meet the{" "}
        {target}% target.
      </p>
      {b.base >= 0.5 && weakest(c.input, b) && (
        <p>
          Changing only <b>{weakest(c.input, b)?.short}</b> makes a majority of
          draws miss. The combined test below looks for at least 90% misses.
        </p>
      )}
      {cx && (
        <div className="counterexample">
          <h3>
            {changes.length
              ? "Breaking change"
              : "Failure at the original load"}
          </h3>
          {changes.length ? (
            <ul>
              {changes.map((d) => (
                <li key={d.key}>
                  <span>{d.title}</span>
                  <b>{d.text}</b>
                </li>
              ))}
            </ul>
          ) : (
            <p>No change is needed: the plan already misses on most draws.</p>
          )}
          <p>
            <b className="loss">{24 - draws(cx.share)} of 24 draws miss</b> the
            target there.{" "}
            {changes.length > 0 &&
              (b.minimal
                ? "Reducing any changed factor by one input step brings misses below 90%."
                : "The budget ran out before every smaller step was checked.")}
          </p>
          {state.replay && changes.length === 0 && (
            <button className="outline" onClick={() => replay(state.replay!)}>
              <Play />
              Replay a missed draw in the lab
            </button>
          )}
          {evidence && (
            <div className="measured">
              <h4>Measured on the local testbed</h4>
              <table>
                <thead>
                  <tr>
                    <th>Condition</th>
                    <th>Round</th>
                    <th>Predicted</th>
                    <th>Measured</th>
                  </tr>
                </thead>
                <tbody>
                  {evidence.map((p: Pair) => (
                    <tr key={p.role + p.round}>
                      <td>
                        {p.role === "plan@incident"
                          ? "As specified"
                          : "Breaking change"}
                      </td>
                      <td>{p.round}</td>
                      <td>{(100 * p.predicted).toFixed(2)}%</td>
                      <td>
                        <span
                          className={
                            p.measured + 1e-9 >= target / 100 ? "gain" : "loss"
                          }
                        >
                          {(100 * p.measured).toFixed(2)}%
                          {p.quality ? "" : " (quality failed)"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <small>
                Worst group of the plan arm in pairs measured for this case on
                rounds that no trial, label or planning draw uses. Source:
                docs/evidence/seed-271/boundary.json.
              </small>
            </div>
          )}
        </div>
      )}
      {!cx && <p>No tested condition caused 90% of draws to miss.</p>}
      <details className="presetDetails" onToggle={e=>setExplore(e.currentTarget.open)}><summary>Explore other stress levels and costs</summary>{explore&&<Harden
        input={c.input}
        target={target}
        current={c.policy ?? policyOf(c.mask)}
        budget={c.settings.budget}
        use={use}
      />}</details>
      <a className="link toReal" href="#real" onClick={close}>
        See a separate experiment on Online Boutique <ChevronRight />
      </a>
      <details className="presetDetails">
        <summary>Preset combinations under stress</summary>
      <h3>Headroom of each factor alone</h3>
      <table>
        <thead>
          <tr>
            <th>Factor</th>
            <th>Most draws miss at</th>
          </tr>
        </thead>
        <tbody>
          {factors.map((f, i) => {
            const t = b.axes[i];
            const x = zero().map((_, j) => (j === i ? (t ?? 1) : 0));
            const d = describe(c.input, x)[0];
            return (
              <tr key={f.key}>
                <td>{d?.title ?? f.title}</td>
                <td>
                  {t === null
                    ? `No break found at ${d?.text ?? "the limit"}`
                    : (d?.text ?? "No change")}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h3>What more headroom costs</h3>
      {!state.front ? (
        <p role="status">
          Searching all 64 plans… {Math.round(100 * (state.progress ?? 0))}%
        </p>
      ) : (
        <>
          <table className="frontier">
            <thead>
              <tr>
                <th>Plan · most draws miss once</th>
                <th>Cost</th>
                <th>Draws met</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {state.front
                .filter((h) => h.base >= 0.5)
                .map((h) => (
                  <tr key={h.mask}>
                    <td>
                      <b>{planName(h.mask)}</b>
                      <small>
                        {h.margin === null
                          ? "No joint break found"
                          : h.margin === 0
                            ? "Already misses"
                            : uniformText(c.input, h.margin)}
                      </small>
                    </td>
                    <td>{h.cost}</td>
                    <td>{draws(h.base)} / 24</td>
                    <td>
                      {h.mask === c.mask && !c.policy ? (
                        <span className="gain">
                          <Check />
                          Current
                        </span>
                      ) : (
                        <button className="link" disabled={h.cost>10} onClick={() => use(h.mask)}>
                          {h.cost>10?"Over limit":h.cost>c.settings.budget?"Raise to "+h.cost+" & use":"Use"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </>
      )}
      </details>
      <p className="stressInfo">
        The sweep uses 24 planning draws. The repair must pass at least 22 of 24 at both loads on each of two selection sets. Its paired check uses separate rounds 501–524. Green passes, orange misses. The default pair starts at the current plan’s lowest rate. Traffic and surges can rise up to
        50%, surge latencies up to 60% and errors up to 12 points. A breaking
        change is a stress test, not a forecast.
      </p>
      <button
        className="link"
        onClick={() =>
          download("reflow-boundary.json", {
            source: "simulation",
            version: "reflow.v1",
            config: c,
            boundary: b,
            frontier: state.front ?? null,
            presetRepair: state.repair ?? null,
          })
        }
      >
        <Download />
        Export boundary
      </button>
    </Modal>
  );
}
