import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Loader2 } from "lucide-react";

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}

export function Card({ children, className, title, action }: {
  children: ReactNode;
  className?: string;
  title?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className={cx("rounded-xl border border-slate-800 bg-slate-900/60", className)}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
          <h2 className="text-sm font-semibold text-slate-100">{title}</h2>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone = "default" }: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "good" | "warn" | "bad";
}) {
  const toneClass = { default: "text-slate-400", good: "text-emerald-400", warn: "text-amber-400", bad: "text-rose-400" }[tone];
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-50">{value}</div>
      {hint && <div className={cx("mt-0.5 text-xs", toneClass)}>{hint}</div>}
    </div>
  );
}

const BADGE_TONES: Record<string, string> = {
  running: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  working: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  succeeded: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  approved: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  selected: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  qualifies: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  queued: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  pending: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  paused: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  blocked: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  failed: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
  rejected: "bg-rose-500/10 text-rose-300/80 ring-rose-500/20",
  simulated: "bg-fuchsia-500/15 text-fuchsia-300 ring-fuchsia-500/30",
};

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  const key = tone ?? (typeof children === "string" ? children : "");
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset",
        BADGE_TONES[key] ?? "bg-slate-500/15 text-slate-300 ring-slate-500/30",
      )}
    >
      {children}
    </span>
  );
}

export function SimBadge({ show }: { show: boolean }) {
  return show ? <Badge tone="simulated">Simulated</Badge> : null;
}

export function Button({ variant = "primary", busy, className, children, ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "ghost"; busy?: boolean }) {
  const styles = {
    primary: "bg-indigo-600 text-white hover:bg-indigo-500 disabled:bg-indigo-600/50",
    secondary: "bg-slate-800 text-slate-100 hover:bg-slate-700 ring-1 ring-inset ring-slate-700",
    danger: "bg-rose-600/90 text-white hover:bg-rose-500",
    ghost: "text-slate-300 hover:bg-slate-800",
  }[variant];
  return (
    <button
      {...props}
      disabled={props.disabled || busy}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-60",
        styles,
        className,
      )}
    >
      {busy && <Loader2 className="size-4 animate-spin" />}
      {children}
    </button>
  );
}

export function Meter({ value, max, tone }: { value: number; max: number; tone?: "good" | "warn" | "bad" }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  const auto = pct > 90 ? "bad" : pct > 70 ? "warn" : "good";
  const color = { good: "bg-emerald-500", warn: "bg-amber-500", bad: "bg-rose-500" }[tone ?? auto];
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800" role="meter" aria-valuenow={pct}>
      <div className={cx("h-full rounded-full transition-all", color)} style={{ width: `${pct}%` }} />
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-800 px-6 py-10 text-center">
      <div className="text-sm font-medium text-slate-300">{title}</div>
      {children && <div className="mx-auto mt-1 max-w-md text-sm text-slate-500">{children}</div>}
    </div>
  );
}

export function Spinner() {
  return (
    <div className="flex justify-center py-16 text-slate-500">
      <Loader2 className="size-6 animate-spin" />
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-200">
      {error instanceof Error ? error.message : String(error)}
    </div>
  );
}

export function List({ items, empty = "None" }: { items?: string[]; empty?: string }) {
  if (!items?.length) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300 marker:text-slate-600">
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="text-xs font-medium text-slate-400">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

export const inputClass =
  "w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500";

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold text-slate-50">{title}</h1>
        {subtitle && <div className="mt-1 text-sm text-slate-400">{subtitle}</div>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Json({ value }: { value: unknown }) {
  return (
    <pre className="max-h-96 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-300 ring-1 ring-slate-800">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
