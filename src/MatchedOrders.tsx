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
            Separate audit · Payment &amp; email · Seed {raw.seed}. Four
            40-second runs share the same carts and arrival schedule. Faults can
            land on different calls.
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
