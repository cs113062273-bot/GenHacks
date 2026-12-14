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
  capabilities,
  FAST_CONFIRMS,
  FAST_TRIALS,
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
    signal: AbortSignal.timeout(
      path === "runs" && method === "POST" ? 30000 : 6000,
    ),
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
  const parsed = job.safeParse(raw);
  if (!parsed.success) {
    const issue = parsed.error.issues.find((i) => i.code === "custom");
    if (issue) throw Error(issue.message);
    throw parsed.error;
  }
  const j = parsed.data,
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
    (r.policy === "paired"
      ? r.trials !== 1
      : r.policy === "fast"
        ? j.trials.some(
            (t) =>
              t.mask !== j.trials[0].mask ||
              (j.decision?.verdict === "supported" &&
                [t.candidate, ...t.candidate.waves].some(
                  (g) =>
                    g.offered > 0 &&
                    g.onTime * 100 < g.offered * r.settings.target,
                )),
          )
        : r.trials < 3) ||
    (j.decision && cost(j.decision.mask) > r.settings.budget) ||
    (j.decision &&
      j.trials.some(
        (t) => t.phase === "confirm" && t.mask !== j.decision?.mask,
      )) ||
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

function progressText(report: Job) {
  if (report.request.policy !== "fast") return report.message;
  return report.message.replace(
    /^Round ([145]) of 5 · confirm · /,
    (_, round) =>
      round === "1"
        ? "Ranking plans · "
        : `Confirmation ${Number(round) - 3} of 2 · `,
  );
}

function matchReports(reports: Job[]): [Job, Job] {
  const search = reports.find((r) => r.request.policy === "search");
  const fast = reports.find((r) => r.request.policy === "fast");
  if (
    !search ||
    !fast ||
    search.id === fast.id ||
    reports.some((r) => r.status !== "completed" || !r.decision)
  ) {
    throw Error(
      "Select one completed Adaptive search and one completed Fast check report.",
    );
  }
  // Zod has already normalized field order. Compare the full requested
  // configuration, including the actual arrival schedule and seed.
  if (
    JSON.stringify({ ...search.request, policy: "fast" }) !==
    JSON.stringify(fast.request)
  ) {
    throw Error(
      "Reports must use the same workload, seed, requested plan, budget, target and five-round schedule.",
    );
  }
  return [search, fast];
}

function ReportComparison({
  pair,
  selected,
  choose,
}: {
  pair: [Job, Job];
  selected: Job;
  choose: (report: Job) => void;
}) {
  const samePlan = pair[0].decision!.mask === pair[1].decision!.mask;
  return (
    <section className="runComparison" aria-label="Compare reports">
      <p>
        {samePlan ? "Same selected plan" : "Different selected plans"} ·
        Separate measurements
      </p>
      <div>
        {pair.map((run) => (
          <button
            key={run.id}
            type="button"
            aria-pressed={selected.id === run.id}
            onClick={() => choose(run)}
          >
            <b>
              {run.request.policy === "search"
                ? "Adaptive search"
                : "Fast check"}
            </b>
            <span>
              {run.trials.length} recorded pairs · {run.decision!.verdict}
            </span>
            {!samePlan && <span>{planName(run.decision!.mask)}</span>}
          </button>
        ))}
      </div>
    </section>
  );
}

async function runnerPolicies() {
  try {
    return capabilities.parse(await api("capabilities")).policies;
  } catch {
    return [];
  }
}

// v1 reports contain raw counts, not quality flags. Surface the observation
// without inferring whether the runner admitted it as evidence.
function lowestSearchRate(search: Trial[], mask: number, target: number) {
  return search
    .flatMap((t) => {
      const arms = [];
      if (t.mask === mask) arms.push({ role: "Plan", counts: t.candidate });
      if (mask === 0) arms.push({ role: "Incident", counts: t.baseline });
      return arms.flatMap(({ role, counts }) =>
        // Prefer a named surge when it ties the overall rate.
        [...counts.waves, counts].map(({ offered, onTime }, i) => ({
          index: t.index,
          role,
          group: i < counts.waves.length ? `Surge ${i + 1}` : "All orders",
          offered,
          onTime,
          short: Math.ceil((target * offered) / 100) - onTime,
        })),
      );
    })
    .filter((x) => x.offered > 0 && x.short > 0)
    .sort((a, b) => rate(a) - rate(b))[0];
}

function DecisionEvidence({ report }: { report: Job }) {
  const { decision, request, trials } = report;
  if (!decision) return null;
  const { mask, verdict } = decision;
  const added = mask & ~request.mask;
  const removed = request.mask & ~mask;
  const search = trials.filter((t) => t.phase === "test");
  const seen = search.filter((t) => mask === 0 || t.mask === mask).length;
  const checks = trials.filter((t) => t.phase === "confirm" && t.mask === mask);
  const target = request.settings.target;
  const low =
    verdict === "inconclusive" && lowestSearchRate(search, mask, target);
  return (
    <section className="decisionEvidence" aria-label="Decision evidence">
      <div className="decisionTitle" data-verdict={verdict}>
        <strong>{verdict}</strong>
        <span>{planName(mask)}</span>
      </div>
      {request.policy !== "paired" && (
        <div className="planDelta">
          {added !== 0 && <span>Added · {planName(added)}</span>}
          {removed !== 0 && <span>Removed · {planName(removed)}</span>}
          {mask === request.mask && <span>Kept the requested plan</span>}
          <span>
            {request.policy === "fast"
              ? "Fast check · ranked across planning seeds · no exploration"
              : seen
                ? `Measured in ${seen} of ${search.length} search pairs`
                : "No search measurement recorded for this plan"}
          </span>
        </div>
      )}
      <table aria-label="Confirmation results by cohort">
        <thead>
          <tr>
            <th scope="col">Target {target}%</th>
            <th scope="col">All orders</th>
            <th scope="col">Surge 1</th>
            <th scope="col">Surge 2</th>
            <th scope="col">Net on time</th>
          </tr>
        </thead>
        <tbody>
          {checks.map((t) => (
            <tr key={t.index}>
              <th scope="row">Confirm #{t.index}</th>
              {[t.candidate, ...t.candidate.waves].map(
                ({ onTime, offered }, i) => {
                  if (!offered) return <td key={i}>No orders</td>;
                  const needed = Math.ceil((target * offered) / 100);
                  const short = needed - onTime;
                  return (
                    <td key={i} className={short > 0 ? "belowTarget" : ""}>
                      {onTime}/{offered}
                      <span>
                        {((100 * onTime) / offered).toFixed(2)}%
                        {short > 0 && ` · ${short} short`}
                      </span>
                    </td>
                  );
                },
              )}
              <td>
                {signed(t.rescued - t.regressed)}
                <span>{t.regressed} regressed</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {low && (
        <button
          type="button"
          className="searchObservation"
          aria-controls={`trial-${low.index}`}
          onClick={() => {
            const row = document.getElementById(`trial-${low.index}`);
            if (!(row instanceof HTMLDetailsElement)) return;
            row.open = true;
            row.querySelector("summary")?.focus({ preventScroll: true });
            row.scrollIntoView({ block: "center" });
          }}
        >
          <b>
            Search #{low.index} · {low.role} · {low.group}
          </b>
          <span>
            {low.onTime}/{low.offered} on time ({(100 * rate(low)).toFixed(2)}%)
            · {low.short} short
          </span>
          <span>
            View trial <ArrowRight aria-hidden="true" size={16} />
          </span>
        </button>
      )}
      <p>{decision.detail}</p>
    </section>
  );
}

function Evidence({ trial: t }: { trial: Trial }) {
  return (
    <details id={`trial-${t.index}`}>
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
  const [policy, setPolicy] = useState<"paired" | "search" | "fast">("search"),
    [trials, setTrials] = useState(5),
    // Policies the runner lists; null until known. An older runner has no
    // capabilities route, so the fast check stays hidden.
    [offered, setOffered] = useState<string[] | null>(null);
  const fastOk = offered?.includes("fast") ?? false;
  const [id, setId] = useState(() => localStorage.getItem("reflow.job") || ""),
    [report, setReport] = useState<Job>(),
    [comparison, setComparison] = useState<[Job, Job]>(),
    [offline, setOffline] = useState(false);
  const [rev, setRev] = useState(0);
  const req = request.parse({
    version: "reflow.v1",
    ...config,
    policy,
    trials: policy === "paired" ? 1 : policy === "fast" ? FAST_TRIALS : trials,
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
    runnerPolicies().then((policies) => {
      if (live) setOffered(policies);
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
      if (!cancel && req.policy === "fast") {
        const policies = await runnerPolicies();
        setOffered(policies);
        if (!policies.includes("fast")) return;
      }
      const j = validateJob(
        await api(
          cancel ? "runs/" + encodeURIComponent(id) + "/cancel" : "runs",
          "POST",
          cancel ? undefined : req,
        ),
      );
      setReport(j);
      setId(j.id);
      setComparison(undefined);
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
            {fastOk && (
              <button
                aria-pressed={policy === "fast"}
                onClick={() => setPolicy("fast")}
              >
                Fast check
              </button>
            )}
            <button
              aria-pressed={policy === "paired"}
              onClick={() => setPolicy("paired")}
            >
              Selected plan only
            </button>
          </div>
          {policy === "fast" ? (
            fastOk ? (
              <p className="fastNote">
                Ranks every plan within the budget across 24 planning seeds. The
                top plan may differ from your selection. Only two paired
                confirmations count. Skipping exploration can miss a failure.
              </p>
            ) : (
              <p role="alert">
                This runner does not offer the fast check. Choose another mode.
              </p>
            )
          ) : policy === "search" ? (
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
          {ready &&
            (!active(report) || offline) &&
            (policy !== "fast" || fastOk) && (
              <button
                disabled={busy}
                className="primary"
                onClick={() => send()}
              >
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
            Open a report or compare two
            <input
              type="file"
              accept=".json"
              multiple
              disabled={busy}
              onChange={async (e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                if (files.length)
                  try {
                    if (files.length > 2)
                      throw Error("Select at most two reports.");
                    const reports = await Promise.all(
                      files.map(async (f) =>
                        validateJob(JSON.parse(await f.text())),
                      ),
                    );
                    const pair =
                      reports.length === 2 ? matchReports(reports) : undefined;
                    setComparison(pair);
                    setReport(pair?.[0] ?? reports[0]);
                    setOffline(true);
                    setErr("");
                  } catch (e) {
                    setErr(message(e));
                  }
              }}
            />
            <span className="compareHint">
              Choose search and fast reports from the same workload.
            </span>
          </label>
          {offline && id && (
            <button
              className="link"
              onClick={() => {
                setOffline(false);
                setReport(undefined);
                setComparison(undefined);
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
              {offline && comparison && (
                <ReportComparison
                  pair={comparison}
                  selected={report}
                  choose={setReport}
                />
              )}
              <p>
                {report.id} · {report.trials.length} /{" "}
                {report.request.policy === "fast"
                  ? `${FAST_CONFIRMS} fast-check confirmations`
                  : `${report.request.trials} trials`}{" "}
                · Seed {report.request.input.seed} · Target{" "}
                {report.request.settings.target}%
              </p>
              {!report.decision && (
                <div aria-live="polite">
                  {active(report) && !offline && (
                    <LoaderCircle className="spin" />
                  )}{" "}
                  {progressText(report)}
                </div>
              )}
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
                  <DecisionEvidence report={report} />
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
                <Evidence key={`${report.id}-${t.index}`} trial={t} />
              ))}
            </>
          )}
        </section>
      </div>
    </section>
  );
}
