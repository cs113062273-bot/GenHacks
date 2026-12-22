import { useState, useRef, useLayoutEffect, useEffect } from "react";
import {
  Box,
  Database,
  Layers,
  Maximize,
  Minimize,
  Network,
  Play,
  Pause,
  RotateCcw,
  ZoomIn,
  ZoomOut,
  ShoppingCart,
  CreditCard,
  Server,
  Repeat2,
} from "lucide-react";
import { area, line, curveMonotoneX } from "d3-shape";
import { scaleLinear } from "d3-scale";
import {
  services,
  capacities,
  bin,
  duration,
  type Run,
  type Frame,
} from "./engine";
import { OrderLegend, OrderReplay } from "./OrderReplay";
import type { createScene, Point } from "./scene";

export function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, set] = useState({ width: 900, height: 450 });
  useLayoutEffect(() => {
    const r = new ResizeObserver(([e]) =>
      set({
        width: Math.round(e.contentRect.width),
        height: Math.round(e.contentRect.height),
      }),
    );
    r.observe(ref.current!);
    return () => r.disconnect();
  }, []);
  return { ref, ...size };
}
function Render({
  w,
  h,
  points,
  size,
  depths,
  focus,
  onError,
}: {
  w: number;
  h: number;
  points: Point[];
  size: number;
  depths: number[];
  focus: number | null;
  onError: () => void;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [scene, set] = useState<ReturnType<typeof createScene>>();
  useEffect(() => {
    let active = true,
      s: typeof scene;
    import("./scene")
      .then((m) => {
        if (active) {
          s = m.createScene(ref.current!);
          set(s);
        }
      })
      .catch(() => {
        if (active) onError();
      });
    return () => {
      active = false;
      s?.dispose();
    };
  }, []);
  useLayoutEffect(() => {
    if (scene && w && h) scene.draw(w, h, points, size, depths, focus);
  }, [scene, w, h, points, size, depths, focus]);
  return <canvas aria-hidden ref={ref} className="scene" />;
}
const edges = [
  [0, 1],
  [1, 2],
  [1, 3],
  [2, 4],
  [3, 5],
];
const icons = [Network, ShoppingCart, Box, CreditCard, Database, Server];
export function Graph({
  run,
  preview,
  frame,
  playing,
  focus,
  select,
  expanded,
  expand,
}: {
  run: Run;
  preview: boolean;
  frame: Frame;
  playing: boolean;
  focus: number | null;
  select: (v: number | null) => void;
  expanded: boolean;
  expand: () => void;
}) {
  const { ref, width: w, height: h } = useSize();
  const [zoom, setZoom] = useState(1),
    [flat, setFlat] = useState(false),
    [failed, fail] = useState(false);
  const [offset, setOffset] = useState([0, 0]);
  const drag = useRef<number[]>([]);
  const planar = flat || failed;
  const size = Math.min(w / 955, h / 475, 1.36) * zoom;
  const cap = capacities(run.result.policy);
  const depths = frame.queues.map((q, i) => Math.min(6, Math.ceil(q / cap[i])));
  const pts = [
    [0.109, 0.57],
    [0.315, 0.412],
    [0.528, 0.258],
    [0.59, 0.68],
    [0.824, 0.245],
    [0.862, 0.646],
  ].map(([x, y], i) => ({
    x: w * (0.5 + (x - 0.5) * zoom) + offset[0],
    y:
      h * (0.5 + (y - 0.5) * zoom) +
      offset[1] +
      (i === 2 || i === 4
        ? planar
          ? 0
          : Math.max(0, (depths[i] - 1) * size * 8.5)
        : 0),
  }));
  const retries = [2, 3].filter(
    (i) => frame.retry[i] >= 2 && frame.retry[i] >= frame.calls[i] * 0.4,
  );
  const reset = () => {
    setZoom(1);
    setOffset([0, 0]);
  };
  return (
    <div
      className={
        "graph" + (playing ? " playing" : "") + (preview ? " planned" : "")
      }
      ref={ref}
      role="group"
      tabIndex={0}
      aria-label="Service map. Arrow keys pan, Home resets."
      onKeyDown={(event) => {
        if (event.key === "Home") {
          event.preventDefault();
          reset();
          return;
        }
        const dx =
          Number(event.key === "ArrowRight") -
          Number(event.key === "ArrowLeft");
        const dy =
          Number(event.key === "ArrowDown") - Number(event.key === "ArrowUp");
        if (!dx && !dy) return;
        event.preventDefault();
        setOffset(([x, y]) => [
          Math.max(-0.45 * w, Math.min(0.45 * w, x + dx * 35)),
          Math.max(-0.45 * h, Math.min(0.45 * h, y + dy * 35)),
        ]);
      }}
    >
      <div
        className="pan"
        onPointerDown={(e) => {
          drag.current = [e.clientX, e.clientY, ...offset];
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (drag.current.length) {
            const [x, y, a, b] = drag.current;
            setOffset([
              Math.max(-0.45 * w, Math.min(0.45 * w, e.clientX - x + a)),
              Math.max(-0.45 * h, Math.min(0.45 * h, e.clientY - y + b)),
            ]);
          }
        }}
        onPointerUp={(e) => {
          if (drag.current[0] === e.clientX && drag.current[1] === e.clientY)
            select(null);
          drag.current = [];
        }}
        onPointerCancel={() => (drag.current = [])}
      />
      <svg className="scene" width={w} height={h} aria-hidden>
        {edges.map(([i, j]) => {
          const a = pts[i],
            b = pts[j],
            hot = depths[j] >= 4;
          const dx = b.x - a.x,
            dy = b.y - a.y;
          const d = `M${a.x},${a.y} c${dx * 0.44},0 ${dx * 0.56},${dy} ${dx},${dy}`;
          const color = hot
            ? "#ff5215"
            : !frame.calls[j]
              ? "#a9b8ca"
              : preview
                ? "#009b7d"
                : "#3487c5";
          const raised = focus === i || focus === j;
          const width = Math.max(9, size * (raised ? 19 : 15));
          return (
            <g
              key={j}
              opacity={focus === null || raised ? 1 : 0.32}
              fill="none"
            >
              <path
                d={d}
                stroke="#708ca9"
                opacity=".26"
                transform={`translate(0,${5 * size})`}
                strokeWidth={width + 3}
              />
              <path d={d} stroke="#9eb1c3" strokeWidth={width + 2} />
              <path d={d} stroke="#fff" strokeWidth={width} />
              <path
                d={d}
                stroke={color}
                opacity=".29"
                strokeWidth={width - 4}
              />
              {frame.calls[j] > 0 && (
                <path
                  className="flow"
                  d={d}
                  pathLength="100"
                  strokeDasharray={frame.calls[j] > 10 ? "4 6" : "4 16"}
                  strokeDashoffset="2"
                  strokeLinecap="round"
                  stroke={color}
                  strokeWidth={width * 0.45}
                />
              )}
            </g>
          );
        })}
        {retries.map((j) => {
          const a = pts[1],
            b = pts[j],
            dir = j === 3 ? 1 : -1;
          const d = `M${a.x},${a.y} C${a.x - w * 0.19 * zoom},${a.y + dir * h * 0.28 * zoom} ${a.x + w * 0.04 * zoom},${b.y + dir * h * (j === 3 ? 0.32 : 0.2) * zoom} ${b.x},${b.y}`;
          return (
            <g
              key={j}
              opacity={focus === null || focus === 1 || focus === j ? 1 : 0.3}
              fill="none"
            >
              <path d={d} stroke="#ffd3b8" strokeWidth={8 * size} />
              <path
                className="flow"
                d={d}
                pathLength="100"
                strokeDasharray="2 3"
                strokeLinecap="round"
                stroke="#f35919"
                strokeWidth={4 * size}
              />
            </g>
          );
        })}
        {pts.map((p, i) => (
          <ellipse
            key={i}
            cx={p.x}
            cy={p.y + 7 * size}
            rx={planar ? 34 : 76 * size}
            ry={planar ? 26 : 42 * size}
            style={{ filter: "blur(10px)" }}
            opacity={depths[i] >= 4 ? 0.48 : 0.31}
            fill={depths[i] >= 4 ? "#ee6334" : "#4a6376"}
          />
        ))}
      </svg>
      {!planar && (
        <Render
          {...{ w, h, points: pts, size, depths, focus }}
          onError={() => fail(true)}
        />
      )}
      {pts.map(({ x, y }, i) => {
        const hot = depths[i] >= 4,
          Icon = icons[i],
          q = frame.queues[i];
        const above =
          (i >= 4 ? 90 : 104) * size + (planar ? 0 : depths[i] * 8.5 * size);
        return (
          <button
            className={
              "station" + (hot ? " hot" : "") + (focus === i ? " focus" : "")
            }
            key={i}
            style={{ left: x, top: y }}
            onClick={() => select(focus === i ? null : i)}
            aria-pressed={focus === i}
            aria-label={services[i] + ", " + q + " queued, inspect"}
          >
            <span
              className="hit"
              style={{
                height: above + 30 * size,
                width: 138 * size,
                top: 24 - above,
              }}
            />
            {planar && (
              <span className="flat">
                <Icon size={30} />
              </span>
            )}
            <span
              className="nodeText"
              style={{
                top: planar
                  ? 62
                  : i === 4 && depths[4] + depths[5] >= 4
                    ? -13
                    : 24 + 44 * size,
                left:
                  30 +
                  (!planar && i === 4 && depths[4] + depths[5] >= 4
                    ? Math.min(w - x - 48, 76 * size + 49)
                    : !planar && i === 2
                      ? -Math.min(58 * size, w * 0.055 * zoom)
                      : 0),
              }}
            >
              <b>{services[i]}</b>
              <span>
                <i />
                {q ? q + " queued" : frame.calls[i] * 4 + " calls/s"}
              </span>
            </span>
          </button>
        );
      })}
      {retries.map((i) => (
        <button
          key={i}
          className="retry"
          style={{
            left: pts[1].x + w * zoom * (i === 3 ? 0.052 : -0.065),
            top: pts[1].y + h * zoom * (i === 3 ? 0.403 : -0.245),
          }}
          title={services[i] + " retries in the last 250 ms"}
          onClick={() => select(i)}
        >
          <Repeat2 />
          {frame.retry[i]} retries
        </button>
      ))}
      <div className="maptools">
        {!failed && (
          <button
            onClick={() => setFlat(!flat)}
            title={flat ? "Show queue stacks" : "Switch to flat view"}
          >
            {flat ? <Layers /> : <Box />}
            {flat ? "3D" : "2D"}
          </button>
        )}
        <button
          aria-label="Zoom out"
          onClick={() => setZoom(Math.max(0.72, zoom - 0.14))}
          disabled={zoom <= 0.72}
        >
          <ZoomOut />
        </button>
        <button
          aria-label="Zoom in"
          onClick={() => setZoom(Math.min(1.7, zoom + 0.14))}
          disabled={zoom >= 1.7}
        >
          <ZoomIn />
        </button>
        <button aria-label="Reset view" onClick={reset}>
          <RotateCcw />
        </button>
        <button
          aria-label={expanded ? "Exit expanded view" : "Expand map"}
          onClick={() => {
            reset();
            expand();
          }}
        >
          {expanded ? <Minimize /> : <Maximize />}
        </button>
      </div>
      <div className="key">
        <i /> {preview ? "With plan" : "Incident"} <i className="congested" />{" "}
        Congested <span>{planar ? "" : "Layers show queue depth"}</span>
      </div>
    </div>
  );
}
export type Metric =
  "Order outcomes" | "Retries" | "On-time orders" | "Queue depth";
function series(frames: Frame[], metric: Metric) {
  return frames.map((_, i) => {
    const part = frames.slice(Math.max(0, i - 3), i + 1);
    const sum = (fn: (f: Frame) => number) =>
      part.reduce((v, f) => v + fn(f), 0);
    if (metric === "On-time orders")
      return sum((f) => f.offered)
        ? (100 * sum((f) => f.onTime)) / sum((f) => f.offered)
        : NaN;
    if (metric === "Retries")
      return sum((f) => f.retry[2] + f.retry[3]) / ((part.length * bin) / 1000);
    return frames[i].queues.reduce((a, b) => a + b);
  });
}
export function Timeline({
  a,
  b,
  index,
  seek,
  playing,
  play,
  metric,
  pinned,
  preview,
  open,
  setMetric,
}: {
  a: Run;
  b: Run;
  index: number;
  seek: (i: number) => void;
  playing: boolean;
  play: () => void;
  metric: Metric;
  pinned?: number;
  preview: boolean;
  open: (id: number) => void;
  setMetric: (v: Metric) => void;
}) {
  const { width: w, height: h, ref } = useSize();
  const orders = metric === "Order outcomes";
  const values = orders
    ? []
    : [series(a.frames, metric), series(b.frames, metric)];
  const peak = Math.max(1, ...values.flat().filter(Number.isFinite));
  const x = scaleLinear([0, duration], [42, w - 20]),
    y = scaleLinear(
      [0, metric === "On-time orders" ? 100 : peak],
      [h - 23, 10],
    ).nice(3);
  const path = line<number>()
    .defined(Number.isFinite)
    .x((_, i) => x((i + 1) * bin))
    .y((v) => y(v))
    .curve(curveMonotoneX);
  const fill = area<number>()
    .defined(Number.isFinite)
    .x((_, i) => x((i + 1) * bin))
    .y0(y(0))
    .y1((v) => y(v))
    .curve(curveMonotoneX);
  const t = (index + 1) * bin;
  return (
    <section className="timeline">
      <div className="lineheading">
        <button
          className="play"
          aria-label={playing ? "Pause replay" : "Play replay"}
          onClick={play}
        >
          {playing ? (
            <Pause fill="currentColor" />
          ) : (
            <Play fill="currentColor" />
          )}
        </button>
        <strong>
          {(t / 1000).toFixed(2)} <small>/ 24 s</small>
        </strong>
        <select
          aria-label="Timeline metric"
          value={metric}
          onChange={(e) => setMetric(e.target.value as Metric)}
        >
          <option>Order outcomes</option>
          <option value="Retries">Retries / s</option>
          <option value="On-time orders">On-time orders (%)</option>
          <option>Queue depth</option>
        </select>
        {orders ? (
          <OrderLegend run={preview ? b : a} pinned={pinned} open={open} />
        ) : (
          values.map((v, j) => (
            <span className={"series s" + j} key={j}>
              {j ? "With plan" : "Incident"}{" "}
              <b>{isFinite(v[index]) ? Math.round(v[index]) : "–"}</b>
            </span>
          ))
        )}
      </div>
      <div className="plot" ref={ref}>
        {orders ? (
          <OrderReplay
            {...{ a, b, preview, index, seek, open, w, h, pinned }}
          />
        ) : (
          <>
            <svg width={w} height={h} aria-hidden>
              <defs>
                <linearGradient id="amber" x1="0" y1="0" x2="0" y2="1">
                  <stop stopColor="#ff7848" stopOpacity=".24" />
                  <stop offset="100%" stopColor="#ff7848" stopOpacity=".02" />
                </linearGradient>
              </defs>
              {[4, 14].map((s) => (
                <rect
                  key={s}
                  x={x(s * 1000)}
                  width={x(6000) - x(0)}
                  y={5}
                  height={h - 28}
                  fill="#f6f8fa"
                />
              ))}
              {y.ticks(3).map((k) => (
                <g key={k}>
                  <text x="32" y={y(k) + 4} textAnchor="end">
                    {k}
                  </text>
                  <path
                    stroke="#d8dee4"
                    strokeDasharray="3 3"
                    d={`M42 ${y(k)} H${w - 20}`}
                  />
                </g>
              ))}
              {x.ticks(7).map((k) => (
                <text key={k} x={x(k)} y={h - 3} textAnchor="middle">
                  {k / 1000}s
                </text>
              ))}
              <path d={fill(values[0]) || ""} fill="url(#amber)" />
              {values.map((v, j) => (
                <path
                  key={j}
                  d={path(v) || ""}
                  fill="none"
                  strokeWidth="2.3"
                  stroke={j ? "#008d77" : "#f26130"}
                />
              ))}
              <path
                stroke="#273545"
                strokeWidth="1.5"
                d={`M${x(t)} 4v${h - 26}`}
              />
              {values.map(
                (v, j) =>
                  isFinite(v[index]) && (
                    <circle
                      key={j}
                      cx={x(t)}
                      cy={y(v[index])}
                      r="5"
                      stroke="white"
                      strokeWidth="2"
                      fill={j ? "#008d77" : "#f26130"}
                    />
                  ),
              )}
            </svg>
            <input
              type="range"
              min={0}
              max={a.frames.length - 1}
              value={index}
              onChange={(e) => seek(+e.target.value)}
              aria-label="Replay time"
              aria-valuetext={t / 1000 + " seconds"}
            />
          </>
        )}
      </div>
    </section>
  );
}
