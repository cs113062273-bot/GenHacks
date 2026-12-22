import { useMemo, useRef, useState } from "react";
import { ArrowRight, MousePointer2 } from "lucide-react";
import { bin, type Run, type Order } from "./engine";

function result(order: Order) {
  return order.done === null ? "Missed" : order.done - order.at + " ms";
}

export function OrderLegend({
  run,
  pinned,
  open,
}: {
  run: Run;
  pinned?: number;
  open: (id: number) => void;
}) {
  return (
    <>
      {pinned === undefined ? (
        <span className="traceHint">
          <MousePointer2 /> Select an order
        </span>
      ) : (
        <button className="link" onClick={() => open(pinned)}>
          Order #{pinned + 1} <ArrowRight />
        </button>
      )}
      <span className="outcomes missed">
        <b>{run.result.offered - run.result.onTime}</b> missed
      </span>
      <span className="outcomes">
        <b>{run.result.onTime}</b> on time
      </span>
    </>
  );
}

// Stable bin and row for each arrival. Changing the plan only changes the outcome.
export function OrderReplay({
  a,
  b,
  preview,
  index,
  seek,
  open,
  w,
  h,
  pinned,
}: {
  a: Run;
  b: Run;
  preview: boolean;
  index: number;
  seek: (i: number) => void;
  pinned?: number;
  open: (id: number) => void;
  w: number;
  h: number;
}) {
  const columns = useMemo(() => {
    const groups = a.frames.map(() => [] as Order[]);
    a.orders.forEach((o) => groups[Math.floor(o.at / bin)].push(o));
    return groups;
  }, [a]);
  const run = preview ? b : a;
  const [hover, setHover] = useState<number>();
  const [row, setRow] = useState<number>();
  const start = useRef<number | undefined>(undefined);
  const step = (w - 32) / columns.length,
    base = h - 24;
  const max = Math.max(1, ...columns.map((c) => c.length));
  const pitch = Math.max(
    0.01,
    Math.min(step, (base - (h > 120 ? 21 : 7)) / max),
  );
  const left = (i: number) => 16 + step * i;
  const selected =
    row === undefined
      ? (hover ?? pinned)
      : columns[index][Math.min(row, columns[index].length - 1)]?.id;
  const order = selected === undefined ? undefined : a.orders[selected];
  const column = order ? Math.floor(order.at / bin) : index;
  const dense = pitch < 2.4;
  const hit = (e: React.PointerEvent<HTMLInputElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return columns[Math.floor((e.clientX - r.left) / step)]?.[
      Math.floor((base - e.clientY + r.top) / pitch)
    ];
  };
  const marks = useMemo(
    () =>
      columns.map((orders, i) => {
        return (
          <g key={i} style={{ transitionDelay: i * 4 + "ms" }}>
            {orders.map(({ id }, j) => {
              const ok = run.orders[id].done !== null;
              return (
                <rect
                  key={id}
                  x={left(i) + 0.9}
                  y={base - (j + 1) * pitch}
                  width={step - 1.8}
                  height={dense ? pitch : pitch * 0.79}
                  rx={dense ? 0 : ok ? pitch * 0.43 : 1.1}
                  fill={ok ? "#069e86" : "#f65b24"}
                />
              );
            })}
          </g>
        );
      }),
    [run, columns, dense, w, h],
  );
  return (
    <>
      <svg className="arrivalGrid" width={w} height={h} aria-hidden>
        {[16, 56].map((i, j) => (
          <g key={i}>
            <rect
              x={left(i)}
              width={step * 24}
              y={0}
              height={Math.max(0, base)}
              fill="#f2f6f9"
              rx={4}
            />
            {h > 120 && (
              <text x={left(i) + 7} y={14}>
                Surge {j + 1}
              </text>
            )}
          </g>
        ))}
        {Array.from({ length: 13 }, (_, i) => (
          <text key={i} x={left(i * 8)} y={h - 4} textAnchor="middle">
            {2 * i}s
          </text>
        ))}
        {marks}
        <path
          d={`M${left(index + 1)} 0 V${base + 2}`}
          stroke="#192e44"
          strokeWidth={2}
        />
        <circle cx={left(index + 1)} cy={3} r={4} fill="#192e44" />
        {order && (
          <rect
            x={left(column)}
            y={base - (columns[column].indexOf(order) + 1) * pitch - 1}
            rx={2}
            width={step}
            height={Math.max(pitch + 1, 3)}
            stroke="#13283d"
            strokeWidth={2}
            fill="none"
          />
        )}
      </svg>
      <input
        className="orderSeek"
        type="range"
        min={0}
        max={columns.length - 1}
        value={index}
        aria-label="Replay time"
        aria-description="Use left and right to seek, up and down to select an order, Enter to inspect."
        aria-valuetext={
          ((index + 1) * bin) / 1000 +
          " seconds" +
          (order && row !== undefined
            ? ", order " +
              (order.id + 1) +
              ", " +
              result(order) +
              " to " +
              result(b.orders[order.id])
            : "")
        }
        onChange={(e) => seek(+e.target.value)}
        onPointerDown={(e) => {
          start.current = e.clientX;
          setRow(undefined);
        }}
        onPointerMove={(e) => {
          if (
            start.current !== undefined &&
            Math.abs(start.current - e.clientX) > 3
          )
            start.current = NaN;
          setRow(undefined);
          setHover(e.buttons ? undefined : hit(e)?.id);
        }}
        onPointerLeave={() => setHover(undefined)}
        onPointerUp={(e) => {
          const pick = hit(e);
          if (
            pick &&
            start.current !== undefined &&
            Math.abs(start.current - e.clientX) <= 3
          )
            open(pick.id);
          start.current = undefined;
        }}
        onBlur={() => setRow(undefined)}
        onKeyDown={(e) => {
          setHover(undefined);
          if (e.key === "ArrowUp" || e.key === "ArrowDown") {
            e.preventDefault();
            const last = columns[index].length - 1;
            setRow((r) =>
              r === undefined
                ? 0
                : Math.max(
                    0,
                    Math.min(
                      last,
                      Math.min(last, r) + (e.key === "ArrowUp" ? 1 : -1),
                    ),
                  ),
            );
          }
          if (e.key === "Enter") {
            const pick = order ?? columns[index][0];
            if (pick) open(pick.id);
          }
          if (e.key === "Escape") {
            setRow(undefined);
            setHover(undefined);
            seek(index);
          }
        }}
      />
      {order && (hover !== undefined || row !== undefined) && (
        <div
          className="orderTip"
          style={{ left: Math.max(126, Math.min(w - 126, left(column + 0.5))) }}
        >
          <div className="row">
            <b>Order #{order.id + 1}</b>
            <small>{(order.at / 1000).toFixed(3)} s</small>
          </div>
          <div className="row">
            <span>Incident</span>
            <ArrowRight />
            <span>With plan</span>
          </div>
          <div className="row">
            {[order, b.orders[order.id]].map((o, i) => (
              <b key={i} className={o.done === null ? "loss" : "gain"}>
                {result(o)}
              </b>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
