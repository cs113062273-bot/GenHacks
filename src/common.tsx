import { useRef, useEffect, type ReactNode } from "react";
import {
  X,
  Check,
  Settings2,
  ArrowRight,
  Undo2,
} from "lucide-react";
import {
  rate,
  meets,
  selected,
  worst,
  difference,
  services,
  capacities,
  bin,
  fmtCost,
  policyName,
  type Lab,
  type Policy,
  type Result,
  type Run,
  type Frame,
} from "./engine";
import { Knobs } from "./Knobs";
import type { Settings } from "../contracts/wire";
// Never show a missed integer target as if it passed after rounding.
export const pct=(n:number)=>{
 const value=n*100;
 for(const digits of [1,2,3,4]){
  const label=value.toFixed(digits);
  if(Number(label)<=value+1e-9||!Number.isInteger(Number(label)))return label+"%";
 }
 return "<"+Math.ceil(value)+"%";
};
export const signed = (n: number) => (n > 0 ? "+" + n : "" + n);
export const planName = (mask: number) =>
  selected(mask)
    .map((x) => x.title)
    .join(" + ") || "No changes";
export const labName = (c: Lab) =>
  c.policy ? policyName(c.policy) : planName(c.mask);
export function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="inner">
        <div className="row">
          <h2>{title}</h2>
          <button className="icon" onClick={close} aria-label="Close">
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}
export function Yield({ a, b }: { a: Run; b: Run }) {
  const delta = b.result.onTime - a.result.onTime;
  return (
    <div className="yield">
      <div>On-time orders</div>
      <div className="rates">
        <strong>{pct(rate(a.result))}</strong>
        <ArrowRight size={25} />
        <strong className={delta < 0 ? "loss" : delta === 0 ? "" : "gain"}>
          {pct(rate(b.result))}
        </strong>
      </div>
      <div className="row">
        <b className={delta < 0 ? "loss" : delta === 0 ? "" : "gain"}>
          {delta === 0
            ? "No net change"
            : Math.abs(delta) +
              " " +
              (delta > 0 ? "more" : "fewer") +
              " on time"}
        </b>
        <span>
          {b.result.onTime} of {a.result.offered} orders
        </span>
      </div>
    </div>
  );
}
export function Panel({
  a,
  b,
  best,
  settings,
  setMask,
  open,
  preview,
  toggle,
  boundary,
  pending,
  replaying,
  breakPlan,
  prove,
  plan,
  setPlan,
}: {
  plan: Policy;
  setPlan: (p: Policy) => void;
  a: Run;
  b: Run;
  boundary?: ReactNode;
  // undefined while the boundary search runs, null when no breaking condition exists.
  breakPlan?: (() => void) | null;
  prove: () => void;
  pending?: boolean;
  replaying?: boolean;
  best?: Result;
  settings: Settings;
  setMask: (m: number) => void;
  open: (v: "why" | "goals" | "plans" | "orders") => void;
  preview: boolean;
  toggle: () => void;
}) {
  const r = b.result,
    good = meets(r, settings.target),
    auto = best?.mask === r.mask;
  const delta = difference(a, b);
  // Walkthrough: preview the fix, stress it until it breaks, then measure the selected configuration.
  const stage = !preview ? 0 : replaying || !good || breakPlan === null ? 2 : 1;
  const limitingWave = r.waves.findIndex(
    (w) => w.offered && rate(w) === worst(r),
  );
  return (
    <aside>
      <div className="panelBody">
        <div className="row">
          <h2>Recovery plan</h2>
          <button
            className="icon"
            aria-label="Edit target and budget"
            title="Edit target and budget"
            onClick={() => open("goals")}
          >
            <Settings2 />
          </button>
        </div>
        {pending ? (
          <div className="yield" role="status">
            On-time orders · Incident
            <div className="rates">{pct(rate(a.result))}</div>
            Testing 64 recovery plans…
          </div>
        ) : (
          <Yield a={a} b={b} />
        )}
        <button className="goal" onClick={() => open("goals")}>
          {pending ? (
            <span>Target {settings.target}% per group</span>
          ) : (
            <span className={good ? "gain" : "loss"}>
              {good ? <Check /> : <X />}
              {!good && limitingWave >= 0
                ? `Surge ${limitingWave + 1} · ${pct(worst(r))} < ${settings.target}%`
                : `${settings.target}% target ${good ? "met" : "missed"}`}
            </span>
          )}
          {pending ? (
            <span>Budget {settings.budget}</span>
          ) : (
            <span>
              {auto && good ? "Preset min." : "Cost"}{" "}
              <b>
                {fmtCost(r.cost)} / {settings.budget}
              </b>
            </span>
          )}
        </button>
        {boundary}
        <div className="row repairs">
          <h3>Settings</h3>
          {auto ? (
            <button className="link" onClick={() => open("why")}>
              Why this plan? <ArrowRight />
            </button>
          ) : best ? (
            <button className="link" onClick={() => setMask(best.mask)}>
              <Undo2 />
              Use best preset
            </button>
          ) : (
            <span>Searching…</span>
          )}
        </div>
        <Knobs plan={plan} setPlan={setPlan} budget={settings.budget} />
      </div>
      <div className="panelFoot">
        {!good && auto && (
          <button className="notice" onClick={() => open("why")}>
            No preset meets the target · {pct(worst(r))} worst rate
          </button>
        )}
        <ol className="story" aria-label="Walkthrough">
          {["Fix", "Break", "Prove"].map((v, i) => (
            <li
              key={v}
              className={i < stage ? "done" : i === stage ? "now" : ""}
            >
              <span>{i < stage ? <Check /> : i + 1}</span>
              {v}
            </li>
          ))}
        </ol>
        <button
          className="primary"
          disabled={pending || (stage === 1 && !breakPlan)}
          onClick={stage === 0 ? toggle : stage === 1 ? breakPlan! : prove}
        >
          {stage === 0
            ? "Preview recovery"
            : stage === 1
              ? breakPlan
                ? "Break this plan"
                : "Finding where it breaks…"
              : "Measure on local services"}
          <ArrowRight />
        </button>
        <button
          className="evidence"
          disabled={pending}
          onClick={() => open("orders")}
        >
          {pending ? (
            "Preparing order evidence…"
          ) : replaying && !good ? (
            "Inspect worst group misses"
          ) : (
            <>
              {delta.rescued} rescued <span>·</span> {delta.regressed} regressed
            </>
          )}
          <ArrowRight />
        </button>
      </div>
    </aside>
  );
}
export function Inspector({
  node,
  a,
  b,
  frame,
  close,
}: {
  node: number;
  a: Run;
  b: Run;
  frame: number;
  close: () => void;
}) {
  const now = a.frames[frame];
  return (
    <aside>
      <div className="panelBody">
        <div className="row">
          <h2>{services[node]}</h2>
          <button className="icon" aria-label="Close service" onClick={close}>
            <X />
          </button>
        </div>
        <p>
          {
            [
              "Accepts the incoming order.",
              "Starts both branches. An order needs both responses by its deadline.",
              "Checks availability before reading stock.",
              "Authorizes the payment before writing the ledger.",
              "Serves the inventory branch.",
              "Serves the payment branch.",
            ][node]
          }
        </p>
        <h3>At {((now.time + bin) / 1000).toFixed(2)} s</h3>
        <table>
          <thead>
            <tr>
              <th>Snapshot</th>
              <th>Incident</th>
              <th>Plan</th>
            </tr>
          </thead>
          <tbody>
            {(
              ["queues", "busy", "calls", "retry"] as (keyof Pick<
                Frame,
                "queues" | "busy" | "calls" | "retry"
              >)[]
            ).map((k, i) => (
              <tr key={k}>
                <td>
                  {
                    [
                      "Queued",
                      "Busy slots",
                      "Calls / 250 ms",
                      "Of which retries",
                    ][i]
                  }
                </td>
                <td>{now[k][node]}</td>
                <td>{b.frames[frame][k][node]}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <h3>Full run</h3>
        <table>
          <thead>
            <tr>
              <th>Work</th>
              <th>Incident</th>
              <th>Plan</th>
            </tr>
          </thead>
          <tbody>
            {[
              "Pool size",
              "Peak queue¹",
              "Rejected",
              "Skipped",
              "Avg. wait",
              "Expired work",
            ].map((label, i) => (
              <tr key={i}>
                <td>{label}</td>
                {[a, b].map((run, k) => {
                  const spans = run.orders.flatMap((o) =>
                    o.spans.filter((s) => s.node === node),
                  );
                  return (
                    <td key={k}>
                      {
                        [
                          capacities(run.result.policy)[node],
                          Math.max(...run.frames.map((w) => w.queues[node])),
                          spans.filter((s) => s.state === "rejected").length,
                          spans.filter((s) => s.state === "skipped").length,
                          spans.length
                            ? Math.round(
                                spans.reduce(
                                  (t, s) => t + s.start - s.queued,
                                  0,
                                ) / spans.length,
                              ) + " ms"
                            : "–",
                          (
                            spans.reduce(
                              (t, s) =>
                                t +
                                Math.max(
                                  0,
                                  s.end - Math.max(s.start, s.expire),
                                ),
                              0,
                            ) / 1000
                          ).toFixed(1) + " s",
                        ][i]
                      }
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <p>
          ¹ Sampled every 250 ms. Expired work counts worker time spent after
          the caller stopped waiting.
        </p>
      </div>
      <div className="panelFoot">
        <button className="primary" onClick={close}>
          Back to recovery plan
        </button>
      </div>
    </aside>
  );
}
