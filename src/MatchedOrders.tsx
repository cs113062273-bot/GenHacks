import { useState } from "react";
import { ArrowRight, Download } from "lucide-react";
import { Modal } from "./common";
import raw from "../docs/evidence/ob-matched.json";

type Cart = { i: number; at: number; items: number; runs: [string, number][] };
const carts = raw.rows as Cart[];
const passes = (o: Cart, index: number) =>
  o.runs[index][0] === "OK" && o.runs[index][1] <= raw.deadline;
const cohorts = [1, 4, 7].map((lo) =>
  carts.filter((o) => o.items >= lo && o.items < lo + 3),
);
const stages = [
  "Original plan",
  "Plan under stress",
  "Repair under stress",
  "Repair without retry",
];
const rates = stages.map((_, i) =>
  Math.min(
    ...cohorts.map((c) => c.filter((o) => passes(o, i)).length / c.length),
  ),
);
const outcome = (o: Cart, i: number) =>
  passes(o, 1)
    ? passes(o, i)
      ? "Both on time"
      : "Regressed"
    : passes(o, i)
      ? "Rescued"
      : "Both missed";
const modes = ["Rescued", "Regressed", "Both missed", "Both on time"];
// One strand per changed cart. The table also includes carts with unchanged outcomes.
function ChangedCarts({
  arm,
  mode,
  select,
}: {
  arm: number;
  mode: string;
  select: (v: string) => void;
}) {
  const groups = modes
    .slice(0, 2)
    .map((name) => carts.filter((o) => outcome(o, arm) === name));
  const [saved, lost] = groups.map((group) => group.length);
  const pitch = 86 / (saved + lost);
  return (
    <div className="cartFlow">
      <div>
        <b>{saved + lost} carts changed outcome</b>
        <span>
          {saved - lost > 0 ? "+" : ""}
          {saved - lost} net on time
        </span>
        <small>Each line is one cart.</small>
      </div>
      <svg
        viewBox="0 0 580 110"
        aria-label={`${saved} switched from missed to on time and ${lost} from on time to missed.`}
        role="img"
      >
        {groups.map((group, i) => {
          const before = i ? "On time" : "Missed",
            after = i ? "Missed" : "On time";
          const from = i ? 7 : 103 - saved * pitch,
            to = i ? 103 - lost * pitch : 7;
          const label = (y: number) =>
            Math.min(96, Math.max(13, y + (group.length * pitch) / 2)) + 5;
          const color = i ? "#ec5421" : "#009876";
          return (
            <g key={i} className="bundle" onClick={() => select(modes[i])}>
              <text x={84} y={label(from)} textAnchor="end">
                {before}
              </text>
              <text x={456} y={label(to)} fill={i ? "#ad370f" : "#006e54"}>
                {group.length} {after.toLowerCase()}
              </text>
              {group.map((o, j) => {
                const dy = (j + 0.5) * pitch;
                return (
                  <path
                    key={o.i}
                    d={`M98 ${from + dy} C266 ${from + dy} 280 ${to + dy} 443 ${to + dy}`}
                    fill="none"
                    stroke={color}
                    strokeWidth={pitch * 0.78}
                    opacity={mode === modes[i] ? 1 : 0.54}
                  >
                    <title>
                      Order #{o.i + 1} · {before} → {after}
                    </title>
                  </path>
                );
              })}
            </g>
          );
        })}
      </svg>
    </div>
  );
}
export function MatchedOrders({ digest }: { digest: string | null }) {
  const [open, setOpen] = useState(false);
  const [arm, setArm] = useState(2);
  const [mode, setMode] = useState("Rescued");
  if (digest !== raw.source) return null;
  const rows = carts.filter((o) => outcome(o, arm) === mode);
  return (
    <>
      <button className="obMatched" onClick={() => setOpen(true)}>
        Follow the same {carts.length} carts <ArrowRight />
      </button>
      {open && (
        <Modal title="Matched checkout orders" close={() => setOpen(false)}>
          <p>
            Recorded audit · The same {carts.length} carts arrived on the same
            schedule in four runs. Faults could hit different calls.
          </p>
          <div className="matchedRates">
            {stages.map((name, i) => (
              <div key={i}>
                <span>{name}</span>
                <b className={rates[i] >= 0.95 ? "gain" : "loss"}>
                  {(rates[i] * 100).toFixed(2)}%
                </b>
              </div>
            ))}
          </div>
          <p>
            Worst cart group · 95% required within {raw.deadline} ms. The last
            run removes only the payment retry from the repair.
          </p>
          <div className="row">
            <h3>Compare with the stressed plan</h3>
            <select
              aria-label="Comparison"
              value={arm}
              onChange={(e) => {
                setArm(+e.target.value);
                setMode("Rescued");
              }}
            >
              {[2, 3].map((i) => (
                <option key={i} value={i}>
                  {stages[i]}
                </option>
              ))}
            </select>
          </div>
          <ChangedCarts arm={arm} mode={mode} select={setMode} />
          <div className="obTabs">
            {modes.map((v) => (
              <button
                key={v}
                aria-pressed={mode === v}
                onClick={() => setMode(v)}
              >
                {v} · {carts.filter((o) => outcome(o, arm) === v).length}
              </button>
            ))}
          </div>
          <div className="scroll matchedRows" key={mode + arm}>
            <table>
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Scheduled</th>
                  <th>Items</th>
                  <th>Stressed plan</th>
                  <th>{stages[arm]}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => (
                  <tr key={o.i}>
                    <td>#{o.i + 1}</td>
                    <td>{(o.at / 1000).toFixed(3)} s</td>
                    <td>{o.items}</td>
                    {[1, arm].map((i) => (
                      <td
                        className={passes(o, i) ? "obGood" : "obFail"}
                        key={i}
                      >
                        {o.runs[i][0]} · {o.runs[i][1].toFixed(1)} ms
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p>No orders in this group.</p>}
          </div>
          <a
            className="link"
            download="ob-matched.zip"
            href={
              new URL("../docs/evidence/ob-matched.zip", import.meta.url).href
            }
          >
            <Download />
            Download all four run records
          </a>
        </Modal>
      )}
    </>
  );
}
