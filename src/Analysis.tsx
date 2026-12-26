import { prefer, variants, type Stress } from "./robust";
import { download } from "./Sandbox";
import { useState, useEffect } from "react";
import {
  ArrowRight,
  ArrowLeft,
  Check,
  ChevronRight,
  Search,
} from "lucide-react";
import {
  meets,
  rate,
  wave,
  services,
  difference,
  selected,
  type Run,
  type Order,
  type Result,
} from "./engine";
import { Modal, pct, planName, Yield } from "./common";
import type { Settings, Input } from "../contracts/wire";

export function Plans({
  input,
  list,
  settings,
  b,
  choose,
  goals,
  probe,
}: {
  probe: (c: Input, m: number) => void;
  list: Result[];
  settings: Settings;
  input: Input;
  b: Run;
  choose: (m: number) => void;
  goals: () => void;
}) {
  const [filter, setFilter] = useState("All"),
    [sort, setSort] = useState("Recommended");
  const [scenario, setScenario] = useState<Stress>();
  const [testing, setTesting] = useState(false),
    [rows, setRows] = useState<Stress[]>([]),
    [err, setErr] = useState(false);
  useEffect(() => {
    if (!testing) return;
    setErr(false);
    setRows([]);
    const worker = new Worker(new URL("./robust.worker.ts", import.meta.url), {
      type: "module",
    });
    worker.onmessage = (e) => setRows((values) => values.concat(e.data));
    worker.onerror = () => {
      setErr(true);
      setTesting(false);
    };
    worker.postMessage({ input, plans: list, target: settings.target });
    return () => worker.terminate();
  }, [testing, input, list, settings]);
  const ready = testing && rows.length === list.length && list.length > 0;
  const find = (r: Result) => rows.find((v) => v.mask === r.mask)!;
  const rs = list.filter(
    (r) =>
      filter === "All" ||
      (filter === "Meeting target"
        ? meets(r, settings.target)
        : selected(r.mask).length === 1),
  );
  if (sort === "Cost") rs.sort((a, b) => a.cost - b.cost);
  if (sort === "On-time orders") rs.sort((a, b) => b.onTime - a.onTime);
  if (sort === "Stress test" && ready)
    rs.sort((a, b) => prefer(find(a), find(b)));
  const waves = (r: Result, i: number) =>
    r.waves[i].offered ? pct(rate(r.waves[i])) : "–";
  return (
    <section className="page">
      <div className="row">
        <div>
          <h1>Compare plans</h1>
          <p>
            {list.length} of 64 preset combinations within budget. The{" "}
            {settings.target}% target applies overall and to each nonempty
            surge.
          </p>
        </div>
        <div className="row">
          <button className="outline" onClick={goals}>
            Edit target & budget
          </button>
          <button
            className="primary"
            disabled={!list.length}
            onClick={() => {
              setTesting(!testing);
              setSort(testing ? "Recommended" : "Stress test");
              setFilter("All");
            }}
          >
            {!testing
              ? "Stress-test plans"
              : ready
                ? "Exit stress test"
                : "Stop · " + rows.length + " / " + list.length}
          </button>
        </div>
      </div>
      {err && <p role="alert">Stress test failed. Try again.</p>}
      {testing && (
        <div className="stressInfo" role="status">
          <div>
            <b>{ready ? "Eight scenarios per plan" : "Testing plans…"}</b> ·{" "}
            {input.arrivals ? "Fixed arrivals" : "Base traffic ±10%"} · Payment
            and stock time ±15% · New seeds
          </div>
          {ready && (
            <button
              className="link"
              onClick={() =>
                download("reflow-stress-plans.json", {
                  source: "simulation",
                  input,
                  settings,
                  rows,
                })
              }
            >
              Export stress results
            </button>
          )}
        </div>
      )}
      <div className="row filters">
        <div className="seg">
          {["All", "Meeting target", "Single changes"].map((v) => (
            <button
              key={v}
              aria-pressed={filter === v}
              onClick={() => setFilter(v)}
            >
              {v}
            </button>
          ))}
        </div>
        <label>
          Sort by{" "}
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            <option>Recommended</option>
            {testing && <option>Stress test</option>}
            <option>Cost</option>
            <option>On-time orders</option>
          </select>
        </label>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Interventions</th>
              <th>Cost</th>
              <th>On time</th>
              <th>Surge 1</th>
              <th>Surge 2</th>
              {ready ? (
                <>
                  <th>Stress pass</th>
                  <th>Tail¹</th>
                  <th>Mean</th>
                </>
              ) : (
                <>
                  <th>Retries</th>
                  <th title="Worker-seconds after timeout">Expired work</th>
                  <th>p95¹</th>
                </>
              )}
              <th>Target</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rs.map((r) => (
              <tr
                key={r.mask}
                className={r.mask === b.result.mask ? "chosen" : ""}
              >
                <td>
                  <button className="plain" onClick={() => choose(r.mask)}>
                    {planName(r.mask)}
                    {r.mask === b.result.mask && (
                      <b className="tag">Selected</b>
                    )}
                  </button>
                </td>
                <td>{r.cost}</td>
                <td>
                  <b>{pct(rate(r))}</b>
                </td>
                <td>{waves(r, 0)}</td>
                <td>{waves(r, 1)}</td>
                {ready ? (
                  <>
                    <td>
                      <button
                        className="link detail"
                        onClick={() => setScenario(find(r))}
                      >
                        {find(r).passed} / 8 <ChevronRight />
                      </button>
                    </td>
                    <td>{pct(find(r).tail)}</td>
                    <td>{pct(find(r).mean)}</td>
                  </>
                ) : (
                  <>
                    <td>{r.retries}</td>
                    <td>{(r.orphanMs / 1000).toFixed(1)} s</td>
                    <td>{r.p95Ms === null ? "–" : r.p95Ms + " ms"}</td>
                  </>
                )}
                <td>
                  {meets(r, settings.target) ? (
                    <span className="gain">
                      <Check />
                      Met
                    </span>
                  ) : (
                    "Missed"
                  )}
                </td>
                <td>
                  <button
                    aria-label={"Inspect plan " + r.mask}
                    className="icon"
                    onClick={() => choose(r.mask)}
                  >
                    <ChevronRight />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!rs.length && (
          <p>
            {list.length
              ? "No matching plan. Change the filter or adjust the budget."
              : "Searching all 64 combinations…"}
          </p>
        )}
      </div>
      {scenario && (
        <Modal
          title="Replay a stress case"
          close={() => setScenario(undefined)}
        >
          <p>
            {planName(scenario.mask)}. Pick a row to open its exact workload
            with this plan applied.
          </p>
          <table>
            <thead>
              <tr>
                <th>{input.arrivals ? "Schedule" : "Orders / s"}</th>
                <th>Payment</th>
                <th>Stock</th>
                <th>Worst rate</th>
                <th>Replay</th>
              </tr>
            </thead>
            <tbody>
              {variants(input).map((v, i) => (
                <tr key={i}>
                  <td>{v.arrivals ? "Fixed" : v.rate}</td>
                  <td>{v.payment} ms</td>
                  <td>{v.stock} ms</td>
                  <td>
                    <b
                      className={
                        scenario.values[i] + 1e-9 >= settings.target / 100
                          ? "gain"
                          : "loss"
                      }
                    >
                      {pct(scenario.values[i])}
                    </b>
                  </td>
                  <td>
                    <button
                      className="link"
                      aria-label={"Replay case " + (i + 1)}
                      onClick={() => probe(v, scenario.mask)}
                    >
                      Open <ArrowRight />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Modal>
      )}
      {ready ? (
        <p>
          ¹ Tail averages the two lowest worst-cohort rates. Mean weights
          scenarios equally. Rank by passes, then cost at 7+ passes, then tail
          and mean. Target shows the original run.
        </p>
      ) : (
        <p>
          ¹ Only on-time orders contribute to p95. A lower value can hide more
          missed orders. Expired work sums worker time across services.
        </p>
      )}
    </section>
  );
}
function Waterfall({
  order,
  deadline,
  max,
  title,
}: {
  order: Order;
  deadline: number;
  max: number;
  title: string;
}) {
  const x = (v: number) => (100 * v) / max + "%";
  return (
    <section className="waterfall">
      <div className="row">
        <h3>{title}</h3>
        <strong className={order.done ? "gain" : "loss"}>
          {order.done ? order.done - order.at + " ms" : "Missed"}
        </strong>
      </div>
      <div className="ruler">
        <span>0</span>
        <span>{max} ms</span>
      </div>
      {order.spans
        .slice()
        .sort((a, b) => a.queued - b.queued)
        .map((s, i) => (
          <div className="spanRow" key={i}>
            <span>
              {services[s.node]}
              {s.attempt ? " #" + (s.attempt + 1) : ""}
            </span>
            <div
              title={`Entered +${s.queued - order.at} ms · waited ${s.start - s.queued} ms · worked ${s.end - s.start} ms · cutoff +${s.expire - order.at} ms`}
            >
              <div className="cut" style={{ left: x(deadline) }} />
              <div
                className="wait"
                style={{
                  left: x(s.queued - order.at),
                  width: x(s.start - s.queued),
                }}
              />
              <div
                className={"work " + s.state}
                style={{
                  left: x(s.start - order.at),
                  width: x(s.end - s.start),
                }}
              />
            </div>
            <small>
              {s.state === "ok" ? s.end - order.at + " ms" : s.state}
            </small>
          </div>
        ))}
    </section>
  );
}
export function Orders({
  initialOrder,
  target,
  replaying,
  restore,
  a,
  b,
  deadline,
  show,
  options,
  success,
  choose,
}: {
  initialOrder?: number;
  options: Result[];
  target: number;
  replaying?: boolean;
  restore?: () => void;
  success: Uint8Array[];
  choose: (m: number) => void;
  a: Run;
  b: Run;
  deadline: number;
  show: (idx: number) => void;
}) {
  const diff = difference(a, b);
  const groups = [b.result, ...b.result.waves];
  const worst = groups.reduce(
    (low, g, i) => (g.offered && rate(g) < rate(groups[low]) ? i : low),
    0,
  );
  const affected = groups[worst];
  const gap = Math.ceil((affected.offered * target) / 100) - affected.onTime;
  const groupName = worst ? "Surge " + worst : "All orders";
  const [filter, setFilter] = useState(
      initialOrder !== undefined
        ? "All"
        : replaying && gap > 0
          ? "Worst group misses"
          : replaying && b.result.offered > b.result.onTime
            ? "Missed with plan"
            : diff.rescued
              ? "Rescued"
              : "All",
    ),
    [query, setQuery] = useState(""),
    [index, setIndex] = useState(initialOrder ?? -1);
  useEffect(() => {
    if (initialOrder !== undefined)
      document
        .querySelector(".orderItem[aria-pressed=true]")
        ?.scrollIntoView({ block: "center" });
  }, [initialOrder]);
  const get = (i: number) =>
    a.orders[i].done
      ? b.orders[i].done
        ? "On time"
        : "Regressed"
      : b.orders[i].done
        ? "Rescued"
        : "Missed";
  const matches = a.orders.filter(
    (o) =>
      (filter === "All" ||
        (filter === "Missed with plan" && b.orders[o.id].done === null) ||
        (filter === "Worst group misses" &&
          b.orders[o.id].done === null &&
          (worst === 0 || wave(o.at) === worst - 1)) ||
        (filter === "Missed by all presets" &&
          options.length &&
          !options.some((r) => success[r.mask][o.id])) ||
        get(o.id) === filter) &&
      String(o.id + 1).includes(query.trim().replace("#", "")),
  );
  const order = matches.find((o) => o.id === index) ?? matches[0];
  const alternatives = order
    ? options
        .filter((r) => success[r.mask][order.id])
        .sort((x, y) => x.cost - y.cost)
    : [];
  const after = order && b.orders[order.id];
  const max = order
    ? 100 *
      Math.ceil(
        Math.max(
          deadline,
          ...order.spans.concat(after.spans).map((s) => s.end - order.at),
        ) / 100,
      )
    : 0;
  return (
    <section className="page orders">
      <div className="row">
        <div>
          <div className="row">
            <h1>Order evidence</h1>
            {restore && (
              <button className="link" onClick={restore}>
                Restore original
              </button>
            )}
          </div>
          {replaying && gap > 0 ? (
            <p>
              <b className="loss">
                {groupName} · {gap} {gap === 1 ? "order" : "orders"} short
              </b>{" "}
              · {affected.onTime}/{affected.offered} on time (
              {(rate(affected) * 100).toFixed(2)}%). The {target}% target
              requires {affected.onTime + gap}.
            </p>
          ) : (
            <p>
              Same arrival times and service draws. {diff.rescued} rescued,{" "}
              {diff.regressed} regressed.
            </p>
          )}
        </div>
        <Yield a={a} b={b} />
      </div>
      <div className="orderGrid">
        <div className="list">
          <label className="search">
            <Search />
            <input
              type="search"
              aria-label="Order number"
              placeholder="Order #123…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <div className="row">
            <select
              value={filter}
              aria-label="Order outcome"
              onChange={(e) => setFilter(e.target.value)}
            >
              {[
                "All",
                "Rescued",
                "Regressed",
                "Missed with plan",
                "Worst group misses",
                "Missed",
                "On time",
                "Missed by all presets",
              ].map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
            {matches.length}&nbsp;{matches.length === 1 ? "order" : "orders"}
          </div>
          <div className="scroll" key={query + filter}>
            {matches.map((o) => (
              <button
                className="orderItem"
                key={o.id}
                onClick={() => setIndex(o.id)}
                aria-pressed={o.id === order.id}
              >
                <b>#{o.id + 1}</b>
                <span>{(o.at / 1000).toFixed(3)} s</span>
                <ChevronRight />
              </button>
            ))}
          </div>
        </div>
        {order ? (
          <div className="trace">
            <div className="row">
              <h2>
                Order #{order.id + 1} · {get(order.id)}
              </h2>
              <button className="outline" onClick={() => show(order.id)}>
                <ArrowLeft />
                Locate on map
              </button>
            </div>
            <p>
              Arrived at {(order.at / 1000).toFixed(3)} s. Both branches must
              finish within {deadline} ms.
            </p>
            {after.done === null && options.length > 0 && (
              <div className="stressInfo orderOption">
                {alternatives.length ? (
                  <>
                    <span>
                      {alternatives.length} of {options.length} eligible presets
                      get this order through. Cheapest option ·{" "}
                      {planName(alternatives[0].mask)}
                    </span>
                    <button
                      className="link"
                      onClick={() => choose(alternatives[0].mask)}
                    >
                      View plan <ArrowRight />
                    </button>
                  </>
                ) : (
                  "This order misses its deadline in every preset within budget."
                )}
              </div>
            )}
            <div className="waves">
              <Waterfall
                order={order}
                {...{ deadline, max }}
                title="Incident"
              />
              <Waterfall
                order={after}
                {...{ deadline, max }}
                title="With plan"
              />
            </div>
            <div className="legend">
              <span>Waiting</span>
              <span>Service</span>
              <span>Late or failed</span>
              <span>Deadline</span>
            </div>
            <details>
              <summary>Attempt timings</summary>
              <table>
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Service</th>
                    <th>Try</th>
                    <th>Queue entry</th>
                    <th>Wait</th>
                    <th>Work</th>
                    <th>Cutoff</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {[order, after].map((o, j) =>
                    o.spans.map((s, i) => (
                      <tr key={j + "-" + i}>
                        <td>{j ? "Plan" : "Incident"}</td>
                        <td>{services[s.node]}</td>
                        <td>{s.attempt + 1}</td>
                        <td>+{s.queued - o.at} ms</td>
                        <td>{s.start - s.queued} ms</td>
                        <td>{s.end - s.start} ms</td>
                        <td>+{s.expire - o.at} ms</td>
                        <td>{s.state}</td>
                      </tr>
                    )),
                  )}
                </tbody>
              </table>
            </details>
          </div>
        ) : (
          <div>
            <h2>No matching orders</h2>
            <button
              className="link"
              onClick={() => {
                setQuery("");
                setFilter("All");
              }}
            >
              Show all orders <ArrowRight />
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
