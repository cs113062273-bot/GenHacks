import { useRef, useEffect, type ReactNode } from "react";
import {
  X,
  Check,
  Settings2,
  ArrowRight,
  Clock3,
  Layers,
  Repeat2,
  TimerOff,
  Database,
  Server,
  Undo2,
} from "lucide-react";
import {
  actions,
  cost,
  rate,
  meets,
  selected,
  worst,
  difference,
  services,
  capacities,
  bin,
  type Result,
  type Run,
  type Frame,
} from "./engine";
import type { Settings } from "../contracts/wire";
export const pct = (n: number) => (100 * n).toFixed(1) + "%";
export const signed = (n: number) => (n > 0 ? "+" + n : "" + n);
export const planName = (mask: number) =>
  selected(mask)
    .map((x) => x.title)
    .join(" + ") || "No changes";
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
const tools = [TimerOff, Clock3, Repeat2, Layers, Database, Server];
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
}: {
  a: Run;
  b: Run;
  boundary?: ReactNode;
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
              {settings.target}% target {good ? "met" : "missed"}
            </span>
          )}
          {pending ? (
            <span>Budget {settings.budget}</span>
          ) : (
            <span>
              {auto && good ? "Min. cost" : "Cost"}{" "}
              <b>
                {r.cost} / {settings.budget}
              </b>
            </span>
          )}
        </button>
        {boundary}
        <div className="row repairs">
          <h3>Interventions</h3>
          {auto ? (
            <button className="link" onClick={() => open("why")}>
              Why this plan? <ArrowRight />
            </button>
          ) : best ? (
            <button className="link" onClick={() => setMask(best.mask)}>
              <Undo2 />
              Use best plan
            </button>
          ) : (
            <span>Searching…</span>
          )}
        </div>
        <div>
          {actions.map(({ title, note, cost: points }, i) => {
            const Icon = tools[i],
              m = r.mask ^ (1 << i),
              on = Boolean(r.mask & (1 << i)),
              over = cost(m) > settings.budget;
            return (
              <button
                key={i}
                className="action"
                role="switch"
                aria-checked={on}
                title={
                  over ? "Increase the cost budget to enable this change" : note
                }
                disabled={over}
                onClick={() => setMask(m)}
              >
                <Icon />
                <span>
                  <b>{title}</b>
                  <small>{note}</small>
                </span>
                <span className="points" aria-label={points + " cost points"}>
                  {points}
                </span>
                <span className="switch" />
              </button>
            );
          })}
        </div>
      </div>
      <div className="panelFoot">
        {!good && auto && (
          <button className="notice" onClick={() => open("why")}>
            No plan meets the target · {pct(worst(r))} worst rate
          </button>
        )}
        <button className="primary" disabled={pending} onClick={toggle}>
          {preview ? "Show incident" : "Preview recovery"}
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
                          capacities(run.result.mask)[node],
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
