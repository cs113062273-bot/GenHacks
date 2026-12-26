import { useEffect, useState } from "react";
import { Check, Download } from "lucide-react";
import type { Config } from "../contracts/wire";
import { actions, meets, worst, type Result } from "./engine";
import { Modal, planName, pct, signed } from "./common";
import { download } from "./Sandbox";

type Row = {
  seed: number;
  rescued: number;
  regressed: number;
  before: Result;
  after: Result;
  min: number;
};
export function Why({
  config: c,
  list,
  close,
  all,
  success,
}: {
  config: Config;
  list: Result[];
  close: () => void;
  all: Result[];
  success: Uint8Array[];
}) {
  const [rows, setRows] = useState<Row[]>([]);
  const [err, setErr] = useState(false);
  const chosen = list.find((r) => r.mask === c.mask)!;
  const cheaper = list.filter((r) => r.cost < chosen.cost),
    target = c.settings.target;
  const parts = actions.filter((_, i) => c.mask & (1 << i));
  const ablations = actions.flatMap((a, i) =>
    c.mask & (1 << i)
      ? [
          {
            label:
              parts.length === 2
                ? "Only “" + parts.find((x) => x !== a)!.title + "”"
                : "Without “" + a.title + "”",
            r: list.find((r) => r.mask === (c.mask ^ (1 << i)))!,
          },
        ]
      : [],
  );
  const base = list.find((r) => r.mask === 0)!;
  const examples = [
    ...(c.mask ? [{ label: "Incident", r: base }] : []),
    ...(ablations.length > 1 ? ablations : []),
    { label: "Selected plan", r: chosen },
  ];
  const passed = rows.filter((r) => meets(r.after, target)).length;
  const never = success[0].reduce(
    (n, _, i) => n + Number(!list.some((r) => success[r.mask][i])),
    0,
  );
  const minCost = Math.min(
    ...all.filter((r) => meets(r, target)).map((r) => r.cost),
  );
  useEffect(() => {
    const w = new Worker(new URL("./stress.worker.ts", import.meta.url), {
      type: "module",
    });
    w.onmessage = (e) => setRows(e.data);
    w.onerror = () => setErr(true);
    w.postMessage(c);
    return () => w.terminate();
  }, [c.input, c.mask]);
  return (
    <Modal title="Why this plan?" close={close}>
      <h3>{planName(c.mask)}</h3>
      <p>
        {meets(chosen, target) ? "Meets" : "Misses"} the {target}% target.{" "}
        {cheaper.length
          ? cheaper.filter((r) => meets(r, target)).length +
            " of " +
            cheaper.length +
            " cheaper preset combinations meet it."
          : "There is no cheaper preset."}
      </p>
      {!meets(chosen, target) && (
        <p className="stressInfo">
          {Number.isFinite(minCost)
            ? "The cheapest passing preset costs " + minCost + " points."
            : "Even with unlimited points, none of the 64 plans passes."}{" "}
          {never} orders miss in every preset within budget. Inspect them under
          Orders → Missed by all presets.
        </p>
      )}
      <table>
        <thead>
          <tr>
            <th>Same traffic</th>
            <th>On time</th>
            <th>vs incident</th>
            <th>Worst rate</th>
          </tr>
        </thead>
        <tbody>
          {examples.map(({ label, r }) => (
            <tr key={label}>
              <td>{label}</td>
              <td>
                {r.onTime} / {r.offered}
              </td>
              <td>
                {r === base ? (
                  "—"
                ) : (
                  <b className={r.onTime > base.onTime ? "gain" : "loss"}>
                    {signed(r.onTime - base.onTime)}
                  </b>
                )}
              </td>
              <td>{pct(worst(r))}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {ablations.length === 2 && (
        <p>
          Combined effect beyond adding the two individual changes{" "}
          <b>
            {signed(
              chosen.onTime -
                ablations[0].r.onTime -
                ablations[1].r.onTime +
                base.onTime,
            )}{" "}
            orders
          </b>
          .
        </p>
      )}
      <h3>Does it hold across seeds?</h3>
      {rows.length ? (
        <>
          <p role="status">
            <b className={passed === 12 ? "gain" : "loss"}>{passed} / 12</b>{" "}
            additional simulations meet the target with this plan fixed.{" "}
            {c.input.arrivals
              ? "The imported schedule is fixed."
              : "Arrival times vary."}{" "}
            Service times and failures are resampled.
          </p>
          <div className="seedBars">
            {rows.map((r) => (
              <div
                key={r.seed}
                title={"Seed " + r.seed + " · " + pct(r.min)}
                className={meets(r.after, target) ? "success" : ""}
                style={{ height: Math.max(3, 100 * r.min) + "%" }}
              />
            ))}
            <span style={{ bottom: target + "%" }} />
          </div>
          <details>
            <summary>Worst rate and net orders per seed</summary>
            <table>
              <thead>
                <tr>
                  <th>Seed</th>
                  <th>Worst rate</th>
                  <th>Net on time</th>
                  <th>Target</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.seed}>
                    <td>{r.seed}</td>
                    <td>{pct(r.min)}</td>
                    <td>{signed(r.rescued - r.regressed)}</td>
                    <td>
                      {meets(r.after, target) ? (
                        <span className="gain">
                          <Check />
                          Met
                        </span>
                      ) : (
                        "Missed"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
          <button
            className="link"
            onClick={() =>
              download("reflow-stress.json", {
                source: "simulation",
                version: "reflow.v1",
                config: c,
                examples,
                rows,
              })
            }
          >
            <Download />
            Export sensitivity results
          </button>
        </>
      ) : (
        <p role="status">
          {err
            ? "Seed sweep failed. Reopen to retry."
            : "Replaying 12 additional seeds…"}
        </p>
      )}
    </Modal>
  );
}
