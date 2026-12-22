import { useEffect, useState } from "react";
import { scaleLinear } from "d3-scale";
import { Check, ChevronRight } from "lucide-react";
import type { Input } from "../contracts/wire";
import {
  fmtCost,
  policyKey,
  rowCost,
  rowDetail,
  settingRows,
  type Policy,
} from "./engine";
import { levels, NEED, DRAWS, type Level } from "./synthesis";
import bench from "../docs/synthesis.json";

type State = { rows: (Level | undefined)[]; done: boolean; error?:boolean };
// Results per workload and target, kept for the session so reopening the dialog is instant. The preset
// workloads start from the benchmark's levels, which the same deterministic search produced.
const cache = new Map<string, State>(
  bench.workloads.map((w) => [
    JSON.stringify([w.input, w.target]),
    { rows: w.rows as Level[], done: true },
  ]),
);

// One worker per headroom level, as many at once as the machine allows, then one reconcile pass.
export function useHarden(input: Input, target: number) {
  const key = JSON.stringify([input, target]);
  const [state, setState] = useState<State>(
    () => cache.get(key) ?? { rows: levels.map(() => undefined), done: false },
  );
  useEffect(() => {
    const hit = cache.get(key);
    if (hit?.done) {
      setState(hit);
      return;
    }
    const rows: (Level | undefined)[] = levels.map(() => undefined);
    const spawn = () =>
      new Worker(new URL("./synthesis.worker.ts", import.meta.url), {
        type: "module",
      });
    const n = Math.max(
      1,
      Math.min(3, (navigator.hardwareConcurrency || 4) - 1),
    );
    const workers: Worker[] = [];
    let next = 0,
      left = levels.length,
      alive = true;
    const publish = (s: State) => {
      cache.set(key, s);
      if (alive) setState(s);
    };
    const feed = (w: Worker) => {
      if (next >= levels.length) return w.terminate();
      const i = next++;
      w.onmessage = ({ data }: { data: Level }) => {
        rows[i] = data;
        left--;
        publish({ rows: rows.slice(), done: false });
        if (left) feed(w);
        else {
          w.onmessage = ({ data }: { data: Level[] }) => {
            publish({ rows: data, done: true });
            w.terminate();
          };
          w.postMessage({ kind: "reconcile", input, target, rows });
        }
      };
      w.postMessage({ kind: "level", input, target, k: levels[i] });
    };
    for (let i = 0; i < n; i++) {
      const w = spawn();
      w.onerror=()=>{
        workers.forEach(worker=>worker.terminate());
        if(alive)setState({rows:rows.slice(),done:false,error:true});
      };
      workers.push(w);
      feed(w);
    }
    return () => {
      alive = false;
      workers.forEach((w) => w.terminate());
    };
  }, [key]);
  return state;
}

const W = 600,
  H = 210,
  M = { l: 44, r: 16, t: 14, b: 34 };
export const headroomText = (k: number) =>
  k
    ? `traffic, surges and latency +${k}%, errors +${(k / 5).toFixed(1).replace(".0", "")} pt`
    : "the original load";

export function Harden({
  input,
  target,
  current,
  budget,
  use,
}: {
  input: Input;
  target: number;
  current: Policy;
  budget: number;
  use: (p: Policy) => void;
}) {
  const { rows, done,error } = useHarden(input, target);
  const found = rows.filter((r): r is Level => !!r);
  const tuned = found.filter((r) => r.best);
  const presetTop = found.filter((r) => r.preset).map((r) => r.k);
  const reach = (ks: number[]) => (ks.length ? Math.max(...ks) : null);
  const tunedTop = reach(tuned.map((r) => r.k));
  const pTop = reach(presetTop);
  const firstBeyond = tuned.find((r) => !r.preset)?.k;
  const [pick, setPick] = useState<number>();
  const chosen =
    found.find((r) => r.k === pick && r.best) ??
    found.find((r) => r.k === firstBeyond) ??
    tuned[tuned.length - 1];
  const held=(chosen as (Level & {heldOut?:number[]})|undefined)?.heldOut;
  const maxCost = Math.max(
    6,
    ...found.flatMap((r) => [r.cost ?? 0, r.preset?.cost ?? 0]),
  );
  const x = scaleLinear()
    .domain([0, levels[levels.length - 1]])
    .range([M.l, W - M.r]);
  const y = scaleLinear()
    .domain([0, Math.ceil(maxCost)])
    .range([H - M.b, M.t]);
  const ceiling = done
    ? found.find((r) => !r.best && r.k > (tunedTop ?? -1))?.k
    : undefined;
  
  const presetPts = found
    .filter((r) => r.preset)
    .map((r) => [r.k, r.preset!.cost] as [number, number]);
  return (
    <section className="harden">
      <div className="row">
        <h3>Cost by stress level</h3>
        <span>
          {error?"Search stopped. Reopen to retry.":done
            ? `${found.reduce((s, r) => s + r.evals, 0).toLocaleString()} candidate evaluations`
            : `Searching ${found.length}/${levels.length} levels…`}
        </span>
      </div>
      <p className="lead">
        {pTop === null
          ? "No qualifying preset found yet. "
          : `Highest stress with a qualifying preset was ${pTop ? "+" + pTop + "%" : "the original load"}. `}
        {tunedTop === null
          ? done
            ? "No tuned setting holds either."
            : ""
          : `Highest stress after tuning and probes was +${tunedTop}%.`}
      </p>
      <svg viewBox={`0 0 ${W} ${H}`} className="frontierChart" role="group" aria-label="Lowest cost found at each tested stress level">
        {y.ticks(4).map((t) => (
          <g key={t}>
            <line x1={M.l} x2={W - M.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={M.l - 8} y={y(t) + 4} textAnchor="end">
              {t}
            </text>
          </g>
        ))}
        {levels.map((k) => (
          <text key={k} x={x(k)} y={H - 12} textAnchor="middle">
            +{k}%
          </text>
        ))}
        {ceiling !== undefined && (
          <g className="ceiling">
            <rect x={x(ceiling) - 10} y={M.t} width={W - M.r - x(ceiling) + 10} height={H - M.b - M.t} />
            <text textAnchor="end" x={W-M.r} y={M.t + 14}>
              no plan found
            </text>
          </g>
        )}

        {presetPts.map(([k, v]) => (
          <circle key={"p" + k} cx={x(k)} cy={y(v)} r={4.5} className="preset" />
        ))}

        {tuned.map((r) => (
          <g key={"t" + r.k}>
            <circle
              cx={x(r.k)}
              cy={y(r.cost!)}
              r={r.k === chosen?.k ? 8 : 5.5}
              className={"tuned" + (r.k === chosen?.k ? " on" : "")}
            />
            <rect
              x={x(r.k) - 16}
              y={M.t}
              width={32}
              height={H - M.b - M.t}
              className="hit"
              role="button"
              tabIndex={0}
              aria-label={`+${r.k}%: cost ${fmtCost(r.cost!)}`}
              onClick={() => setPick(r.k)}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setPick(r.k)}
            />
          </g>
        ))}
        {found
          .filter((r) => !r.best && !done)
          .map((r) => (
            <text key={"n" + r.k} x={x(r.k)} y={H - M.b - 6} textAnchor="middle" className="axis">
              –
            </text>
          ))}
      </svg>
      <div className="hlegend">
        <span className="lt">Tuned settings</span>
        <span className="lp">Best preset combination</span>
        <span className="note">Cost points by headroom</span>
      </div>
      <p>Each level is tested separately. Gaps can occur between passing levels.</p>
      {chosen?.best && (
        <div className="hardened">
          <div className="row">
            <b>
              +{chosen.k}% · cost {fmtCost(chosen.cost!)}
            </b>
            {policyKey(chosen.best) === policyKey(current) ? (
              <span className="gain">
                <Check /> In use
              </span>
            ) : (
              <button className="link" disabled={chosen.cost!>10} onClick={() => use(chosen.best!)}>
                {chosen.cost!>10?"Above budget limit":chosen.cost! > budget + 1e-9
                  ? `Use with budget ${Math.ceil(chosen.cost! - 1e-9)}`
                  : "Use this plan"}{" "}
                <ChevronRight />
              </button>
            )}
          </div>
          <p>
            Meets the {target}% target on at least {NEED} of {DRAWS} draws at{" "}
            {chosen.k ? "the original load and with " + headroomText(chosen.k) : "the original load"}, on both sets of selection draws.
            {chosen.preset
              ? ` Lowest preset cost on the search conditions was ${fmtCost(chosen.preset.cost)}.`
              : " No preset qualified on the search conditions."}
          </p>
          {held&&<p className={held.some(n=>n<NEED)?"loss":"gain"}>
            Separate check · Original load {held[0]}/24{held.length>1&&" · Stressed "+held[1]+"/24"}{held.some(n=>n<NEED)?" · Below the 22-pass goal":""}
          </p>}
          {chosen.k > 0 && (
            <p className="attacker">
              {chosen.holes.length
                ? `The attacker broke an earlier pick at ${chosen.holes.length} other condition${chosen.holes.length > 1 ? "s" : ""} in the box; the search added ${chosen.holes.length > 1 ? "them" : "it"} and ran again. `
                : ""}
              It passed {chosen.probed} additional checks, including single-factor and mixed changes.
            </p>
          )}
          <ul>
            {settingRows
              .filter((r) => rowCost(chosen.best!, r.key) > 1e-9)
              .map((r) => (
                <li key={r.key}>
                  <span>{r.title}</span>
                  <b>{rowDetail(chosen.best!, r.key)}</b>
                </li>
              ))}
          </ul>
        </div>
      )}
    </section>
  );
}
