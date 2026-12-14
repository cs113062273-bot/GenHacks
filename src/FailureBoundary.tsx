import { useEffect, useState } from "react";
import { Download, Play, Check, ChevronRight } from "lucide-react";
import type { Config, Input } from "../contracts/wire";
import { Modal, planName } from "./common";
import { download } from "./Sandbox";
import { initial } from "./engine";
import measured from "../docs/evidence/seed-271/boundary.json";

type Pair = (typeof measured.pairs)[number];
// Earlier testbed pairs for the lab's opening case, shown only when the lab holds exactly that case.
function evidenceFor(c: Config, x: number[] | undefined) {
  const same =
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
export const boundaryKey = (c: Config) =>
  JSON.stringify([c.input, c.mask, c.settings.target]);

// One worker per configuration: the plan's boundary first, then every plan's margin for the frontier.
export function useBoundary(c: Config | undefined) {
  const [state, setState] = useState<BoundaryState>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!c) return;
    const key = boundaryKey(c);
    setFailed(false);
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
        mask: c.mask,
        target: c.settings.target,
      });
      cleanup = () => w.terminate();
    }, 400);
    let cleanup = () => clearTimeout(id);
    return () => cleanup();
  }, [c && boundaryKey(c)]);
  return {
    state: c && state?.key === boundaryKey(c) ? state : undefined,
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
      onClick={open}
      disabled={!b}
      aria-haspopup="dialog"
    >
      <span>Failure boundary</span>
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
                  ? `Risk at ${w.short}`
                  : "Multiple factors"}
      </b>
      <ChevronRight />
    </button>
  );
}

export function BoundaryDialog({
  config: c,
  state,
  close,
  replay,
  use,
}: {
  config: Config;
  state: BoundaryState;
  close: () => void;
  replay: (input: Input) => void;
  use: (mask: number) => void;
}) {
  const b = state.boundary,
    cx = b.counterexample,
    target = c.settings.target;
  const changes = cx ? describe(c.input, cx.x) : [];
  const evidence = evidenceFor(c, cx?.x);
  return (
    <Modal title="Failure boundary" close={close}>
      <h3>{planName(c.mask)}</h3>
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
              ? "Combined stress test"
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
          {state.replay && (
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
                Worst cohort of the plan arm in pairs measured for this case on
                rounds that no trial, label or planning draw uses. Source:
                docs/evidence/seed-271/boundary.json.
              </small>
            </div>
          )}
        </div>
      )}
      {!cx && <p>No tested condition caused 90% of draws to miss.</p>}
      {cx && state.front && (
        <div className="boundaryFix">
          <b>{state.repair ? "Repair found" : "No qualifying repair"}</b>
          {state.repair ? (
            <>
              <p>
                {planName(state.repair.mask)} costs {state.repair.cost} points
                {state.repair.cost > c.settings.budget ? " (over budget)" : ""}.
                It passes {draws(state.repair.base)}/24 at the original load and{" "}
                {draws(state.repair.atCounterexample)}/24 under stress.
              </p>
              {state.repair.cost <= c.settings.budget && (
                <button
                  className="link"
                  onClick={() => use(state.repair!.mask)}
                >
                  Use repair <ChevronRight />
                </button>
              )}
            </>
          ) : (
            <p>
              None of the 64 plans passes at least 22 of 24 draws at both loads.
            </p>
          )}
          <a className="link" href="#real" onClick={close}>
            See repairs measured on Online Boutique <ChevronRight />
          </a>
        </div>
      )}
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
          <table>
            <thead>
              <tr>
                <th>Plan</th>
                <th>Cost</th>
                <th>Draws met</th>
                <th>Most draws miss once</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {state.front
                .filter((h) => h.base >= 0.5)
                .map((h) => (
                  <tr key={h.mask}>
                    <td>{planName(h.mask)}</td>
                    <td>{h.cost}</td>
                    <td>{draws(h.base)} / 24</td>
                    <td>
                      {h.margin === null
                        ? "No joint break found"
                        : h.margin === 0
                          ? "Already"
                          : uniformText(c.input, h.margin)}
                    </td>
                    <td>
                      {h.mask === c.mask ? (
                        <span className="gain">
                          <Check />
                          Current
                        </span>
                      ) : (
                        <button className="link" onClick={() => use(h.mask)}>
                          Use
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </>
      )}
      <p className="stressInfo">
        Simulation over 24 planning draws that no measured trial uses. The
        stress box worsens traffic and surges up to 50%, surge latencies up to
        60% and errors up to 12 points. A breaking change is a constructed
        condition, not a forecast of how often it occurs. Replay it, then run
        the selected plan on Sandbox to measure it on the local testbed.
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
            repair: state.repair ?? null,
          })
        }
      >
        <Download />
        Export boundary
      </button>
    </Modal>
  );
}
