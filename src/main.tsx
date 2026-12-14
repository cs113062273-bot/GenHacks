import { useEffect, useMemo, useState } from "react";
import schedules from "../docs/azure-windows.json";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ChevronDown,
  ChartNoAxesColumn,
  Check,
  CircleHelp,
  Download,
  FlaskConical,
  GitFork,
  Layers,
  SlidersHorizontal,
  ClipboardList,
  Server,
} from "lucide-react";
import {
  presets,
  initial,
  rank,
  simulate,
  defaults,
  bin,
  type Result,
} from "./engine";
import {
  config,
  type Config,
  type Input,
  type Settings,
} from "../contracts/wire";
import { Panel, Inspector, Modal } from "./common";
import { Orders, Plans } from "./Analysis";
import { Graph, Timeline, type Metric } from "./Graph";
import { Sandbox } from "./Sandbox";
import {
  BoundaryDialog,
  BoundarySummary,
  useBoundary,
} from "./FailureBoundary";
import { Why } from "./Why";
import { RealSystem } from "./RealSystem";
import { Editor, Export, Help } from "./Editor";
import "@fontsource-variable/manrope";
import "@fontsource-variable/ibm-plex-sans";
import "./style.css";
import "./surfaces.css";
const tabs = ["Recovery lab", "Plans", "Orders", "Sandbox", "Real system"];
const ids = ["lab", "plans", "orders", "sandbox", "real"];
const navIcons = [
  GitFork,
  ChartNoAxesColumn,
  ClipboardList,
  FlaskConical,
  Server,
];
type Dialog =
  "why" | "presets" | "goals" | "edit" | "help" | "export" | "boundary";
const readTab = () => Math.max(0, ids.indexOf(location.hash.slice(1)));
function restore() {
  try {
    const r = config.safeParse(
      JSON.parse(sessionStorage.getItem("workspace") || "null"),
    );
    if (r.success) return r.data;
  } catch {}
  return { input: initial, settings: defaults, mask: undefined };
}
const saved = restore();
function App() {
  const [parent, setParent] = useState<Config>();
  const [tab, setTab] = useState(readTab);
  const [input, setInput] = useState(saved.input),
    [settings, setSettings] = useState(saved.settings),
    [choice, setChoice] = useState<number | undefined>(saved.mask);
  const [batch, setBatch] = useState<{
    input: Input;
    results: Result[];
    success: Uint8Array[];
  }>();
  const [dialog, setDialog] = useState<Dialog>(),
    [focus, setFocus] = useState<number | null>(null),
    [expanded, setExpanded] = useState(false);
  const [preview, setPreview] = useState(false),
    [index, setIndex] = useState(69),
    [playing, setPlaying] = useState(false),
    [metric, setMetric] = useState<Metric>("Retries");
  const [error, setError] = useState(false);
  const list = useMemo(
    () => rank(batch?.input === input ? batch.results : [], settings),
    [batch, input, settings],
  );
  const best = list[0],
    mask = choice ?? best?.mask ?? 0;
  const a = useMemo(() => simulate(input, 0), [input]);
  const b = useMemo(() => (mask ? simulate(input, mask) : a), [a, mask, input]);
  const current = preview ? b : a;
  const c = { input, settings, mask };
  const edge = useBoundary(best && tab === 0 ? c : undefined);
  const windowIndex = useMemo(
    () =>
      input.arrivals
        ? schedules.findIndex(
            (a) =>
              a.length === input.arrivals?.length &&
              a.every((t, i) => input.arrivals![i] === t),
          )
        : -1,
    [input.arrivals],
  );
  const title =
    windowIndex >= 0
      ? "Azure traffic · " + (windowIndex + 1)
      : (presets.find((p) =>
          Object.keys(p.input).every(
            (k) => p.input[k as keyof Input] === input[k as keyof Input],
          ),
        )?.title ?? "Custom checkout");
  const navigate = (i: number) => {
    location.hash = ids[i];
    setPlaying(false);
    setExpanded(false);
    setFocus(null);
    setTab(i);
  };
  function save(input: Input, s: Settings, m?: number) {
    setParent(undefined);
    setInput(input);
    setSettings(s);
    setChoice(m);
    setDialog(undefined);
    setPreview(false);
    setFocus(null);
    setIndex(69);
    setPlaying(false);
    setExpanded(false);
  }
  const adopt = (v: Config) => {
    save(v.input, v.settings, v.mask);
    navigate(0);
  };
  const close = () => setDialog(undefined);
  const play = () => {
    if (index === a.frames.length - 1) setIndex(0);
    setPlaying((v) => !v);
  };
  useEffect(() => {
    const worker = new Worker(new URL("./search.worker.ts", import.meta.url), {
      type: "module",
    });
    setError(false);
    worker.onmessage = ({ data }) => setBatch({ input, ...data });
    worker.onerror = () => setError(true);
    worker.postMessage(input);
    return () => worker.terminate();
  }, [input]);
  useEffect(() => {
    if (best || choice !== undefined)
      sessionStorage.setItem(
        "workspace",
        JSON.stringify({ input, settings, mask }),
      );
  }, [best, choice, input, settings, mask]);
  useEffect(() => {
    const hash = () => {
      setTab(readTab());
      setPlaying(false);
      setExpanded(false);
      setFocus(null);
    };
    window.addEventListener("hashchange", hash);
    return () => window.removeEventListener("hashchange", hash);
  }, []);
  useEffect(() => {
    if (dialog) setPlaying(false);
    function key(e: KeyboardEvent) {
      if (dialog || tab !== 0) return;
      if (e.key === "Escape") {
        if (expanded) setExpanded(false);
        else setFocus(null);
      }
      if (e.code === "Space" && e.target === document.body) {
        e.preventDefault();
        play();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [dialog, tab, index, expanded]);
  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(
      () => setIndex((i) => Math.min(a.frames.length - 1, i + 1)),
      bin,
    );
    return () => clearInterval(id);
  }, [playing, a]);
  useEffect(() => {
    if (index === a.frames.length - 1) setPlaying(false);
  }, [index, a]);
  return (
    <>
      <a
        href="#main"
        className="skip"
        onClick={(e) => {
          e.preventDefault();
          document.querySelector("main")?.focus();
        }}
      >
        Skip to workspace
      </a>
      <header>
        <a className="brand" href="#lab" translate="no">
          <img src="/mark.svg" alt="" width="36" height="36" />
          Reflow
        </a>
        <nav>
          {tabs.map((v, i) => {
            const Icon = navIcons[i];
            return (
              <a
                key={v}
                href={"#" + ids[i]}
                aria-current={i === tab ? "page" : undefined}
              >
                <Icon />
                {v}
              </a>
            );
          })}
        </nav>
        <div className="spacer" />
        {tab < 3 && (
          <span className="simulation">
            <Activity />
            Simulation
          </span>
        )}
        <button
          className="icon"
          title="How it works"
          aria-label="How it works"
          onClick={() => setDialog("help")}
        >
          <CircleHelp />
        </button>
        {tab < 3 && (
          <button
            className="outline"
            disabled={!best}
            onClick={() => setDialog("export")}
          >
            <Download />
            Export
          </button>
        )}
      </header>
      <main id="main" tabIndex={-1}>
        {error && (
          <div role="alert">Plan search failed. Reload to try again.</div>
        )}
        {tab === 0 ? (
          <div className={"lab" + (expanded ? " expanded" : "")}>
            <div className="left">
              <div className="map">
                <div className="maphead">
                  <div>
                    <h1>
                      <button onClick={() => setDialog("presets")}>
                        {title}
                        <ChevronDown size={22} />
                      </button>
                    </h1>
                    <div className="sub">
                      {windowIndex >= 0 && (
                        <>
                          20× replay <span>·</span>
                        </>
                      )}
                      {parent && (
                        <button onClick={() => adopt(parent)}>
                          Restore original
                        </button>
                      )}
                      {a.result.offered} orders <span>·</span> {input.deadline}{" "}
                      ms deadline{" "}
                      <button onClick={() => setDialog("edit")}>
                        <SlidersHorizontal />
                        Edit workload
                      </button>
                    </div>
                  </div>
                  <div className="seg">
                    <button
                      aria-pressed={!preview}
                      onClick={() => setPreview(false)}
                    >
                      <i className="dot" />
                      Incident
                    </button>
                    <button
                      aria-pressed={preview}
                      onClick={() => setPreview(true)}
                    >
                      <i className="dot green" />
                      With plan
                    </button>
                  </div>
                </div>
                <Graph
                  run={current}
                  frame={current.frames[index]}
                  playing={playing}
                  focus={focus}
                  select={(v) => {
                    setFocus(v);
                    if (v !== null) setExpanded(false);
                  }}
                  expanded={expanded}
                  expand={() => setExpanded(!expanded)}
                />
              </div>
              <Timeline
                a={a}
                b={b}
                index={index}
                seek={(i) => {
                  setIndex(i);
                  setPlaying(false);
                }}
                playing={playing}
                play={play}
                metric={metric}
                setMetric={setMetric}
              />
            </div>
            {!expanded &&
              (focus === null ? (
                <Panel
                  a={a}
                  b={b}
                  best={best}
                  pending={choice === undefined && !best}
                  replaying={!!parent}
                  settings={settings}
                  setMask={(v) => {
                    setChoice(v);
                    setPreview(true);
                  }}
                  open={(v) =>
                    v === "goals" || v === "why"
                      ? setDialog(v)
                      : navigate(v === "plans" ? 1 : 2)
                  }
                  preview={preview}
                  toggle={() => setPreview(!preview)}
                  boundary={
                    <BoundarySummary
                      input={input}
                      state={edge.state}
                      failed={edge.failed}
                      open={() => setDialog("boundary")}
                    />
                  }
                />
              ) : (
                <Inspector
                  a={a}
                  b={b}
                  frame={index}
                  node={focus}
                  close={() => setFocus(null)}
                />
              ))}
          </div>
        ) : tab === 1 ? (
          <Plans
            probe={(v, m) => {
              save(v, settings, m);
              setParent(c);
              setPreview(true);
              navigate(0);
            }}
            input={input}
            key={settings.budget + "-" + settings.target}
            b={b}
            list={list}
            settings={settings}
            choose={(m) => {
              setChoice(m);
              setPreview(true);
              navigate(0);
            }}
            goals={() => setDialog("goals")}
          />
        ) : tab === 2 ? (
          <Orders
            target={settings.target}
            replaying={!!parent}
            restore={parent ? () => adopt(parent) : undefined}
            options={list}
            success={batch?.input === input ? batch.success : []}
            choose={(m) => {
              setChoice(m);
              setPreview(true);
              navigate(0);
            }}
            key={mask}
            a={a}
            b={b}
            deadline={input.deadline}
            show={(at) => {
              setIndex(Math.floor(at / bin));
              setPreview(!!parent);
              navigate(0);
            }}
          />
        ) : tab === 4 ? (
          <RealSystem />
        ) : best ? (
          <Sandbox config={c} result={b.result} adopt={adopt} />
        ) : (
          <p role="status">Preparing simulation…</p>
        )}
      </main>
      {dialog === "presets" && (
        <Modal title="Choose a workload" close={close}>
          {presets.map((p) => (
            <button
              className="preset"
              key={p.title}
              onClick={() => save(p.input, settings)}
            >
              <Layers />
              <span>
                <b>{p.title}</b>
                <small>
                  {p.input.rate} orders/s · {p.input.surge / 100}× surge ·{" "}
                  {p.input.deadline} ms deadline
                </small>
              </span>
              {p.title === title && <Check />}
            </button>
          ))}
          <button
            className="preset"
            onClick={() =>
              save({ ...initial, arrivals: schedules[23] }, settings)
            }
          >
            <Activity />
            <span>
              <b>Azure traffic</b>
              <small>
                Recorded arrival pattern at 20× · Simulated checkout
              </small>
            </span>
          </button>
          <button className="link" onClick={() => setDialog("edit")}>
            <SlidersHorizontal />
            Customize or import traffic
          </button>
        </Modal>
      )}
      {(dialog === "edit" || dialog === "goals") && (
        <Editor c={c} goals={dialog === "goals"} close={close} save={save} />
      )}
      {dialog === "export" && (
        <Export c={c} a={a} b={b} list={list} close={close} />
      )}
      {dialog === "why" && best && (
        <Why
          all={batch!.results}
          success={batch!.success}
          config={c}
          list={list}
          close={close}
        />
      )}
      {dialog === "boundary" && edge.state && (
        <BoundaryDialog
          config={c}
          state={edge.state}
          close={close}
          replay={(v) => {
            save(v, settings, mask);
            setParent(c);
            setPreview(true);
          }}
          use={(m) => {
            setChoice(m);
            setPreview(true);
            close();
          }}
        />
      )}
      {dialog === "help" && <Help close={close} />}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
