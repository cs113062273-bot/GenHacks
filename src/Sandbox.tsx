import { useEffect, useState } from "react";
import {
  FlaskConical,
  RefreshCw,
  Download,
  ArrowRight,
  LoaderCircle,
} from "lucide-react";
import {
  job,
  health,
  error,
  request,
  type Job,
  type Config,
  type Trial,
} from "../contracts/wire";
import { rate, worst, cost, validateConfig, type Result } from "./engine";
import { planName, pct, signed } from "./common";
export function download(name: string, data: unknown) {
  const url = URL.createObjectURL(
    new Blob(
      [typeof data === "string" ? data : JSON.stringify(data, null, 2)],
      {
        type: name.endsWith(".csv")
          ? "text/csv;charset=utf-8"
          : typeof data === "string"
            ? "text/markdown;charset=utf-8"
            : "application/json",
      },
    ),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function api(path: string, method = "GET", body?: unknown) {
  const res = await fetch("/api/v1/" + path, {
    method,
    signal: AbortSignal.timeout(6000),
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const data = await res.json().catch(() => null);
  if (!res.ok)
    throw Error(
      error.safeParse(data).data?.message ||
        "Cannot reach the local runner. Start it on port 8787 and retry.",
    );
  return data;
}
export function validateJob(raw: unknown) {
  const j = job.parse(raw),
    r = j.request;
  validateConfig(r);
  const invalid = j.trials.some((t, i) => {
    const a = t.baseline,
      b = t.candidate;
    return (
      t.index !== i + 1 ||
      t.index > r.trials ||
      a.offered !== b.offered ||
      a.waves.some((w, k) => w.offered !== b.waves[k].offered) ||
      (t.gainCI !== null &&
        (t.gainCI[0] > t.gainCI[1] || t.gainCI[0] < -1 || t.gainCI[1] > 1)) ||
      (t.predictedGain !== null && Math.abs(t.predictedGain) > 1) ||
      !a.offered ||
      [a, b].some(
        (s) =>
          s.onTime > s.offered ||
          s.waves.some((w) => w.onTime > w.offered) ||
          s.waves[0].offered + s.waves[1].offered > s.offered,
      ) ||
      t.rescued - t.regressed !== b.onTime - a.onTime ||
      t.rescued > a.offered - a.onTime ||
      t.regressed > a.onTime ||
      cost(t.mask) > r.settings.budget ||
      (r.policy === "paired" && t.mask !== r.mask)
    );
  });
  if (
    (r.policy === "paired" ? r.trials !== 1 : r.trials < 3) ||
    (j.decision && cost(j.decision.mask) > r.settings.budget) ||
    invalid ||
    (j.status === "completed" &&
      (!j.decision ||
        !j.trials.some(
          (t) => t.phase === "confirm" && t.mask === j.decision?.mask,
        ))) ||
    (j.decision &&
      j.decision.verdict === "supported" &&
      !j.trials.some(
        (t) => t.phase === "confirm" && t.mask === j.decision?.mask,
      ))
  )
    throw Error("Inconsistent experiment evidence. Check the runner output.");
  return j;
}
const message = (e: unknown) =>
  e instanceof Error && e.name !== "ZodError"
    ? e.message
    : "Unexpected response. Check the reflow.v1 contract.";
const active = (j?: Job) => j?.status === "queued" || j?.status === "running";
function Evidence({ trial: t }: { trial: Trial }) {
  return (
    <details>
      <summary>
        #{t.index} · {t.phase === "test" ? "Search" : "Confirmation"} ·{" "}
        {planName(t.mask)} <b>{signed(t.rescued - t.regressed)} on time</b>
      </summary>
      <p>{t.reason}</p>
      <table>
        <thead>
          <tr>
            <th>Paired orders</th>
            <th>On time</th>
            <th>Surge 1</th>
            <th>Surge 2</th>
            <th>Attempts</th>
            <th>p95</th>
            <th>Expired</th>
          </tr>
        </thead>
        <tbody>
          {[t.baseline, t.candidate].map((v, i) => (
            <tr key={i}>
              <td>{i ? "Plan" : "Incident"}</td>
              <td>
                {v.onTime} / {v.offered}
              </td>
              {v.waves.map((w, k) => (
                <td key={k}>{w.offered ? pct(rate(w)) : "–"}</td>
              ))}
              <td>{v.attempts}</td>
              <td>{v.p95Ms === null ? "–" : v.p95Ms.toFixed(1) + " ms"}</td>
              <td>{(v.orphanMs / 1000).toFixed(1)} s</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        {t.rescued} rescued, {t.regressed} regressed.{" "}
        {t.predictedGain !== null
          ? "Predicted gain " +
            signed(+(100 * t.predictedGain).toFixed(1)) +
            " pp. "
          : ""}
        Measured gain{" "}
        {signed(+(100 * (rate(t.candidate) - rate(t.baseline))).toFixed(1))} pp.{" "}
        {t.gainCI
          ? "95% interval " +
            t.gainCI.map((v) => (v * 100).toFixed(1)).join(" to ") +
            " pp."
          : "Interval unavailable."}
      </p>
    </details>
  );
}
export function Sandbox({
  config,
  result,
  adopt,
}: {
  config: Config;
  result: Result;
  adopt: (c: Config) => void;
}) {
  const [ready, setReady] = useState<boolean>(),
    [note, setNote] = useState("Checking local runner…"),
    [err, setErr] = useState(""),
    [busy, setBusy] = useState(false);
  const [policy, setPolicy] = useState<"paired" | "search">("search"),
    [trials, setTrials] = useState(5);
  const [id, setId] = useState(() => localStorage.getItem("reflow.job") || ""),
    [report, setReport] = useState<Job>(),
    [offline, setOffline] = useState(false);
  const [rev, setRev] = useState(0);
  const req = request.parse({
    version: "reflow.v1",
    ...config,
    policy,
    trials: policy === "paired" ? 1 : trials,
  });
  useEffect(() => {
    let live = true;
    api("health")
      .then((data) => {
        if (live) {
          const s = health.parse(data);
          setReady(s.ready);
          setNote(s.message);
        }
      })
      .catch((e) => {
        if (live) {
          setReady(false);
          setNote(message(e));
        }
      });
    return () => {
      live = false;
    };
  }, [rev]);
  useEffect(() => {
    if (!id || offline || !ready) return;
    let live = true,
      timer: number;
    const poll = async () => {
      try {
        const j = validateJob(await api("runs/" + encodeURIComponent(id)));
        if (!live) return;
        if (j.id !== id) throw Error("Mismatched run ID.");
        setReport(j);
        if (active(j)) timer = window.setTimeout(poll, 1400);
      } catch (e) {
        if (live) setErr(message(e));
      }
    };
    poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [id, ready, offline, rev]);
  async function send(cancel = false) {
    setBusy(true);
    setErr("");
    try {
      const j = validateJob(
        await api(
          cancel ? "runs/" + encodeURIComponent(id) + "/cancel" : "runs",
          "POST",
          cancel ? undefined : req,
        ),
      );
      setReport(j);
      setId(j.id);
      setOffline(false);
      localStorage.setItem("reflow.job", j.id);
      setRev((v) => v + 1);
    } catch (e) {
      setErr(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="page sandbox">
      <h1>Sandbox verification</h1>
      <p>
        Replay the same traffic against isolated local services. Each trial
        measures the incident and one plan.
      </p>
      <div className="sandboxGrid">
        <section>
          <h3>Simulation to test</h3>
          <h2>{planName(config.mask)}</h2>
          <p>
            {result.offered} orders · {pct(rate(result))} on time ·{" "}
            {pct(worst(result))} worst cohort
          </p>
          <div className="seg">
            <button
              aria-pressed={policy === "search"}
              onClick={() => setPolicy("search")}
            >
              Adaptive search
            </button>
            <button
              aria-pressed={policy === "paired"}
              onClick={() => setPolicy("paired")}
            >
              Selected plan only
            </button>
          </div>
          {policy === "search" ? (
            <label>
              Trial budget{" "}
              <select
                value={trials}
                onChange={(e) => setTrials(+e.target.value)}
              >
                {Array.from({ length: 10 }, (_, i) => (
                  <option key={i}>{i + 3}</option>
                ))}
              </select>
            </label>
          ) : (
            <p>One independent paired confirmation.</p>
          )}
          <div className="row">
            <b>
              {ready
                ? "Runner ready"
                : ready === false
                  ? "Runner offline"
                  : "Local runner"}
            </b>
            <button
              className="icon"
              aria-label="Check runner"
              onClick={() => {
                setErr("");
                setRev((v) => v + 1);
              }}
            >
              <RefreshCw />
            </button>
          </div>
          <p role="status">{note}</p>
          {ready && (!active(report) || offline) && (
            <button disabled={busy} className="primary" onClick={() => send()}>
              <FlaskConical />
              Run experiment
            </button>
          )}
          <button
            className="outline"
            onClick={() => download("reflow-request.json", req)}
          >
            <Download />
            Export run request
          </button>
          <label className="file">
            Open a runner report
            <input
              type="file"
              accept=".json"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f)
                  try {
                    const j = validateJob(JSON.parse(await f.text()));
                    setReport(j);
                    setOffline(true);
                    setErr("");
                  } catch (e) {
                    setErr(message(e));
                  }
              }}
            />
          </label>
          {offline && id && (
            <button
              className="link"
              onClick={() => {
                setOffline(false);
                setReport(undefined);
              }}
            >
              Return to last run
            </button>
          )}
          {err && (
            <p role="alert">
              {err}{" "}
              <button
                className="link"
                onClick={() => {
                  setErr("");
                  setRev((v) => v + 1);
                }}
              >
                Retry connection
              </button>
            </p>
          )}
        </section>
        <section>
          {!report ? (
            <>
              <h2>Measured results</h2>
              <p>
                Run an experiment or open its JSON report to compare predicted
                and measured gains.
              </p>
            </>
          ) : (
            <>
              <div className="row">
                <h2>
                  {offline ? "Imported report" : "Last experiment"} ·{" "}
                  {report.status}
                </h2>
                <button
                  className="icon"
                  aria-label="Download report"
                  onClick={() =>
                    download("reflow-" + report.id + ".json", report)
                  }
                >
                  <Download />
                </button>
              </div>
              <p>
                {report.id} · {report.trials.length} / {report.request.trials}{" "}
                trials · Seed {report.request.input.seed} · Target{" "}
                {report.request.settings.target}%
              </p>
              <div aria-live="polite">
                {active(report) && !offline && (
                  <LoaderCircle className="spin" />
                )}{" "}
                {report.message}
              </div>
              {active(report) && !offline && (
                <button
                  className="outline"
                  disabled={busy}
                  onClick={() => send(true)}
                >
                  Cancel experiment
                </button>
              )}
              {report.decision && (
                <>
                  <h3>
                    {report.decision.verdict.toUpperCase()} ·{" "}
                    {planName(report.decision.mask)}
                  </h3>
                  <p>{report.decision.detail}</p>
                  <button
                    className="link"
                    onClick={() =>
                      adopt({
                        input: report.request.input,
                        settings: report.request.settings,
                        mask: report.decision!.mask,
                      })
                    }
                  >
                    Open this configuration in simulation <ArrowRight />
                  </button>
                </>
              )}
              {report.trials.map((t) => (
                <Evidence key={t.index} trial={t} />
              ))}
            </>
          )}
        </section>
      </div>
    </section>
  );
}
