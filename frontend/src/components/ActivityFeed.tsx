import { Bot, Settings2, User } from "lucide-react";
import { useCompanyEvents } from "../lib/events";
import { ago, isSimulated, stripSim } from "../lib/format";
import type { AuditEvent } from "../lib/types";
import { SimBadge, cx } from "./ui";
import { SERVERLESS } from "../lib/supabase";

const ICONS = { agent: Bot, user: User, system: Settings2 };
const TONE: Record<string, string> = {
  agent: "text-indigo-300 bg-indigo-500/10 ring-indigo-500/30",
  user: "text-sky-300 bg-sky-500/10 ring-sky-500/30",
  system: "text-slate-300 bg-slate-500/10 ring-slate-500/30",
};

export function EventRow({ event }: { event: AuditEvent }) {
  const Icon = ICONS[event.actor_type] ?? Settings2;
  const failed = /failed|paused|exhausted|retry/.test(event.action);
  return (
    <li className="flex gap-3 py-2.5">
      <span className={cx("mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full ring-1", TONE[event.actor_type])}>
        <Icon className="size-3.5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
          <span className="font-medium text-slate-100">{event.actor_name}</span>
          <span className={cx("font-mono text-[11px]", failed ? "text-amber-400" : "text-slate-500")}>{event.action}</span>
          <span className="ml-auto text-[11px] text-slate-500" title={event.created_at}>{ago(event.created_at)}</span>
        </div>
        <p className="mt-0.5 break-words text-sm text-slate-400">
          {stripSim(event.summary)} <SimBadge show={isSimulated(event.summary)} />
        </p>
      </div>
    </li>
  );
}

export default function ActivityFeed({ companyId, limit = 25, maxHeight = "max-h-[40rem]" }: {
  companyId: string;
  limit?: number;
  maxHeight?: string;
}) {
  const { events, connected } = useCompanyEvents(companyId, limit);
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-xs text-slate-500">
        <span className={cx("size-2 rounded-full", connected ? "animate-pulse bg-emerald-400" : "bg-slate-600")} />
        {connected ? (SERVERLESS ? "Synced" : "Live") : "Reconnecting…"}
      </div>
      {events.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-500">No activity yet.</p>
      ) : (
        <ul className={cx("-mr-2 divide-y divide-slate-800/80 overflow-y-auto pr-2", maxHeight)}>
          {events.map((e) => (
            <EventRow key={e.id} event={e} />
          ))}
        </ul>
      )}
    </div>
  );
}
