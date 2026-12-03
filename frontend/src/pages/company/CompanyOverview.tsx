import { Link } from "react-router";
import { AppWindow, Check, Pause, Play, Rocket, RotateCcw } from "lucide-react";
import { api } from "../../lib/api";
import { useAction, useCompanyApprovals, useCompanyOverview } from "../../lib/queries";
import { compact, humanize, isSimulated, money, stripSim } from "../../lib/format";
import type { Company } from "../../lib/types";
import { Badge, Button, Card, ErrorNote, Meter, SimBadge, Spinner, Stat, cx } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";
import ActivityFeed from "../../components/ActivityFeed";
import DecisionCard from "../../components/DecisionCard";
import ApprovalCard from "../../components/ApprovalCard";

const STAGES = [
  "founding", "planning", "research", "product_definition", "build_ready", "building", "built", "launching", "launched",
  "shipping", "shipped",
];
const LATER = ["build_ready", "built", "launching", "launched", "shipping", "shipped"];
const NEXT_STEP: Record<string, string> = { built: "Launch it", launched: "Ship the app", shipped: "See the app" };

function StageStepper({ stage }: { stage: string }) {
  const current = Math.max(0, STAGES.indexOf(stage));
  return (
    <ol className="flex flex-wrap gap-x-1 gap-y-2">
      {STAGES.map((s, i) => (
        <li key={s} className="flex items-center gap-1">
          <span className={cx(
            "flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ring-1 ring-inset",
            i < current && "bg-emerald-500/10 text-emerald-300 ring-emerald-500/30",
            i === current && "bg-indigo-500/15 text-indigo-200 ring-indigo-400/50",
            i > current && "text-slate-500 ring-slate-800",
          )}>
            {i < current && <Check className="size-3" />}
            {humanize(s)}
          </span>
          {i < STAGES.length - 1 && <span className="h-px w-3 bg-slate-700" />}
        </li>
      ))}
    </ol>
  );
}

export default function CompanyOverview() {
  const id = useCompanyId();
  const overview = useCompanyOverview(id);
  const approvals = useCompanyApprovals(id);
  const control = useAction((action: "start" | "pause" | "resume") =>
    api<Company>(`/companies/${id}/${action}`, { method: "POST", body: action === "start" ? {} : undefined }), id);

  if (overview.isLoading) return <Spinner />;
  if (!overview.data) return <ErrorNote error={overview.error} />;
  const { company: c, tasks, agents, ai, recent_decisions, latest_product } = overview.data;
  const pending = approvals.data?.filter((a) => a.status === "pending") ?? [];
  const active = (tasks.queued ?? 0) + (tasks.running ?? 0);
  const totalAgents = Object.values(agents).reduce((a, b) => a + b, 0);
  const next = typeof c.settings.suggested_next_objective === "string" ? c.settings.suggested_next_objective : null;

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-start gap-4">
          <div className="min-w-0 flex-1">
            <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Objective</div>
            <p className="mt-1 text-sm text-slate-200">{c.objective}</p>
            {c.description && <p className="mt-1 text-sm text-slate-500">{c.description}</p>}
          </div>
          <div className="flex gap-2">
            {c.status === "idle" && NEXT_STEP[c.stage] && (
              <Link to={`/companies/${c.id}/launch`}
                className="inline-flex items-center gap-2 rounded-lg bg-slate-800 px-3 py-1.5 text-sm font-medium text-slate-100 ring-1 ring-inset ring-slate-700 hover:bg-slate-700">
                {c.stage === "built" ? <Rocket className="size-4" /> : <AppWindow className="size-4" />} {NEXT_STEP[c.stage]}
              </Link>
            )}
            {c.status === "idle" && (
              <Button onClick={() => control.mutate("start")} busy={control.isPending}>
                {LATER.includes(c.stage) ? <RotateCcw className="size-4" /> : <Play className="size-4" />}
                {LATER.includes(c.stage) ? "Start next research cycle" : "Start"}
              </Button>
            )}
            {c.status === "running" && (
              <Button variant="secondary" onClick={() => control.mutate("pause")} busy={control.isPending}>
                <Pause className="size-4" /> Pause
              </Button>
            )}
            {c.status === "paused" && (
              <Button onClick={() => control.mutate("resume")} busy={control.isPending} disabled={pending.length > 0}
                title={pending.length ? "Resolve the pending approvals first" : undefined}>
                <Play className="size-4" /> Resume
              </Button>
            )}
          </div>
        </div>
        <div className="mt-4"><StageStepper stage={c.stage} /></div>
        {next && c.status === "idle" && (
          <p className="mt-4 rounded-lg bg-slate-950/60 p-3 text-sm text-slate-300">
            <span className="text-slate-500">CEO's suggested next objective: </span>{stripSim(next)} <SimBadge show={isSimulated(next)} />
          </p>
        )}
        <div className="mt-3"><ErrorNote error={control.error} /></div>
      </Card>

      {pending.length > 0 && (
        <div className="space-y-3">
          <h2 className="text-sm font-semibold text-amber-200">Waiting for your decision</h2>
          {pending.map((a) => <ApprovalCard key={a.id} approval={a} />)}
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Agents" value={totalAgents} hint={`${agents.working ?? 0} working`} tone={agents.working ? "good" : "default"} />
        <Stat label="Tasks" value={Object.values(tasks).reduce((a, b) => a + b, 0)}
          hint={`${active} active · ${tasks.failed ?? 0} failed`} tone={tasks.failed ? "warn" : "default"} />
        <Stat label="AI calls" value={ai.calls} hint={`${compact(ai.input_tokens)} in · ${compact(ai.output_tokens)} out tokens`} />
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
          <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">AI budget</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-50">{money(ai.spend)}</div>
          <div className="mt-1.5"><Meter value={Number(ai.spend)} max={Number(ai.budget)} /></div>
          <div className="mt-1 text-xs text-slate-400">{money(ai.remaining)} left of {money(ai.budget)}</div>
        </div>
      </div>

      <div className="grid gap-6 xl:grid-cols-5">
        <div className="space-y-6 xl:col-span-3">
          {latest_product && (
            <Card title="Latest product" action={<Link to="products" className="text-xs text-indigo-300 hover:text-indigo-200">Open</Link>}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-slate-100">{stripSim(latest_product.name)}</span>
                <Badge tone="running">{humanize(latest_product.status)}</Badge>
                <SimBadge show={isSimulated(latest_product.name) || isSimulated(latest_product.tagline)} />
              </div>
              <p className="mt-1 text-sm text-slate-400">{stripSim(latest_product.tagline)}</p>
            </Card>
          )}
          <Card title="Recent decisions" action={<Link to="decisions" className="text-xs text-indigo-300 hover:text-indigo-200">All</Link>}>
            {recent_decisions.length ? (
              <div className="space-y-2">{recent_decisions.map((d) => <DecisionCard key={d.id} decision={d} compact />)}</div>
            ) : (
              <p className="text-sm text-slate-500">No decisions yet. Press Start and the CEO will set the plan.</p>
            )}
          </Card>
        </div>
        <Card title="Live activity" className="xl:col-span-2">
          <ActivityFeed companyId={id} limit={20} />
        </Card>
      </div>
    </div>
  );
}
