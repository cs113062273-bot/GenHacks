import {
  Clock3,
  Database,
  Layers,
  ListEnd,
  Minus,
  Plus,
  Repeat2,
  Server,
  TimerOff,
} from "lucide-react";
import {
  baseline,
  fmtCost,
  knobs,
  policyCost,
  rowCost,
  rowValue,
  settingRows,
  type Knob,
  type Policy,
} from "./engine";

const icons = {
  drop: TimerOff,
  timeout: Clock3,
  retries: Repeat2,
  queue: ListEnd,
  pay: Layers,
  stock: Database,
  ledger: Server,
};
// Tunable settings: each row shows the incident value, the current value and what the change costs.
export function Knobs({
  plan,
  setPlan,
  budget,
}: {
  plan: Policy;
  setPlan: (p: Policy) => void;
  budget: number;
}) {
  const fits = (p: Policy) => policyCost(p) <= budget + 1e-9;
  const tidy = (p: Policy) => (p.retries === 0 ? { ...p, jitter: false } : p);
  return (
    <div className="knobs">
      {settingRows.map(({ key, title }) => {
        const Icon = icons[key];
        const changed = rowCost(plan, key) > 1e-9;
        const points = rowCost(plan, key);
        const from = rowValue(baseline, key);
        if (key === "drop") {
          const next = { ...plan, drop: !plan.drop };
          return (
            <button
              key={key}
              className={"knob" + (changed ? " changed" : "")}
              role="switch"
              aria-checked={plan.drop}
              disabled={!plan.drop && !fits(next)}
              title={
                !plan.drop && !fits(next)
                  ? "Increase the cost budget to enable this change"
                  : "Skip queued calls whose caller already timed out"
              }
              onClick={() => setPlan(next)}
            >
              <Icon />
              <span>
                <b>{title}</b>
                <small>Skip timed-out calls in queues</small>
              </span>
              <span className="pts">{changed ? fmtCost(points) : ""}</span>
              <span className="switch" />
            </button>
          );
        }
        const k = key as Knob;
        const { min, max, step } = knobs[k];
        const move = (d: number) => tidy({ ...plan, [k]: plan[k] + d * step });
        const down = move(-1),
          up = move(1);
        return (
          <div key={key} className={"knob" + (changed ? " changed" : "")}>
            <Icon />
            <span>
              <b>{title}</b>
              {key === "retries" && plan.retries > 0 && (
                <button
                  className="backoff"
                  aria-pressed={plan.jitter}
                  disabled={!plan.jitter && !fits({ ...plan, jitter: true })}
                  onClick={() => setPlan({ ...plan, jitter: !plan.jitter })}
                  title="Backoff between retries: fixed 5 ms or jittered 10–80 ms"
                >
                  {plan.jitter ? "jittered" : "fixed"}
                </button>
              )}
              <small>
                {changed ? (
                  <>
                    {from} → <em>{rowValue(plan, key)}</em>
                  </>
                ) : (
                  from
                )}
              </small>
            </span>
            <span className="pts">{changed ? fmtCost(points) : ""}</span>
            <span className="stepper">
              <button
                aria-label={"Decrease " + title}
                disabled={plan[k] <= min || !fits(down)}
                onClick={() => setPlan(down)}
              >
                <Minus />
              </button>
              <button
                aria-label={"Increase " + title}
                disabled={plan[k] >= max || !fits(up)}
                onClick={() => setPlan(up)}
              >
                <Plus />
              </button>
            </span>
          </div>
        );
      })}
    </div>
  );
}
