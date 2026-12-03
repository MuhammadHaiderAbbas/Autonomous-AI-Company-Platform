import { useState } from "react";

/** The single series colour for magnitude columns (validated against the dark card surface). */
export const SERIES = "#338ced";

export function shortDay(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
}

/** A round upper bound with an integer midpoint, so gridlines read as whole counts. */
function niceMax(max: number): number {
  if (max <= 2) return 2;
  const step = 10 ** Math.floor(Math.log10(max));
  for (const m of [1, 2, 4, 5, 6, 8, 10]) if (m * step >= max && (m * step) % 2 === 0) return m * step;
  return 10 * step;
}

/**
 * Daily counts as thin columns on one baseline: hairline grid, rounded data ends, and a tooltip on hover or
 * keyboard focus (value first, then the day). Each column's hit area is the full plot height.
 */
export function DailyColumns({ title, unit, data }: {
  title: string;
  unit: [string, string];
  data: { day: string; value: number }[];
}) {
  const [active, setActive] = useState<number | null>(null);
  const top = niceMax(Math.max(0, ...data.map((d) => d.value)));
  const total = data.reduce((sum, d) => sum + d.value, 0);
  const label = (n: number) => `${n.toLocaleString("en-GB")} ${n === 1 ? unit[0] : unit[1]}`;
  const point = active !== null ? data[active] : null;
  const edge = active === null ? "center" : active < 3 ? "left" : active > data.length - 4 ? "right" : "center";

  return (
    <figure className="min-w-0">
      <figcaption className="mb-3 flex items-baseline justify-between gap-2">
        <span className="text-sm font-medium text-slate-200">{title}</span>
        <span className="text-xs tabular-nums text-slate-500">{label(total)} in {data.length} days</span>
      </figcaption>
      <div className="flex gap-2">
        <div className="relative h-32 w-6 shrink-0 text-right text-[11px] tabular-nums text-slate-500" aria-hidden>
          <span className="absolute right-0 top-0 -translate-y-1/2">{top}</span>
          <span className="absolute right-0 top-1/2 -translate-y-1/2">{top / 2}</span>
          <span className="absolute bottom-0 right-0 translate-y-1/2">0</span>
        </div>
        <div className="relative h-32 min-w-0 flex-1">
          <div className="pointer-events-none absolute inset-0" aria-hidden>
            <div className="absolute inset-x-0 top-0 border-t border-slate-800" />
            <div className="absolute inset-x-0 top-1/2 border-t border-slate-800" />
            <div className="absolute inset-x-0 bottom-0 border-t border-slate-700" />
          </div>
          <div className="relative flex h-full items-end gap-[2px]" role="list" aria-label={title}
            onMouseLeave={() => setActive(null)}>
            {data.map((d, i) => (
              <div key={d.day} role="listitem" tabIndex={0} aria-label={`${shortDay(d.day)}: ${label(d.value)}`}
                className="flex h-full min-w-0 flex-1 cursor-default items-end justify-center rounded-sm outline-none focus-visible:bg-slate-800/60"
                onMouseEnter={() => setActive(i)} onFocus={() => setActive(i)} onBlur={() => setActive(null)}>
                {d.value > 0 && (
                  <div className="w-full max-w-6 rounded-t-[4px] transition-opacity"
                    style={{
                      height: `${Math.max(2, (d.value / top) * 100)}%`,
                      background: SERIES,
                      opacity: active === null || active === i ? 1 : 0.55,
                    }} />
                )}
              </div>
            ))}
          </div>
          {point && active !== null && (
            <div role="status"
              className="pointer-events-none absolute -top-2 z-10 whitespace-nowrap rounded-md bg-slate-950 px-2 py-1 text-xs shadow-lg ring-1 ring-slate-700"
              style={edge === "left" ? { left: 0, transform: "translateY(-100%)" }
                : edge === "right" ? { right: 0, transform: "translateY(-100%)" }
                : { left: `${((active + 0.5) / data.length) * 100}%`, transform: "translate(-50%, -100%)" }}>
              <span className="font-semibold tabular-nums text-slate-50">{label(point.value)}</span>
              <span className="ml-1.5 text-slate-400">{shortDay(point.day)}</span>
            </div>
          )}
        </div>
      </div>
      {data.length > 0 && (
        <div className="ml-8 mt-1.5 flex justify-between text-[11px] tabular-nums text-slate-500" aria-hidden>
          <span>{shortDay(data[0].day)}</span>
          {data.length > 2 && <span>{shortDay(data[Math.floor(data.length / 2)].day)}</span>}
          <span>{shortDay(data[data.length - 1].day)}</span>
        </div>
      )}
    </figure>
  );
}
