import { Link, useOutletContext } from "react-router";
import { Building2, Plus } from "lucide-react";
import { useCompanies, useGlobalOverview } from "../lib/queries";
import { humanize, money } from "../lib/format";
import { Badge, Button, Card, Empty, ErrorNote, Meter, PageHeader, Spinner, Stat } from "../components/ui";
import DecisionCard from "../components/DecisionCard";

export default function Overview() {
  const { openCreate } = useOutletContext<{ openCreate: () => void }>();
  const overview = useGlobalOverview();
  const companies = useCompanies();
  if (overview.isLoading || companies.isLoading) return <Spinner />;
  const o = overview.data;
  const names = Object.fromEntries((companies.data ?? []).map((c) => [c.id, c.name]));
  const total = Object.values(o?.companies ?? {}).reduce((a, b) => a + b, 0);
  const activeTasks = (o?.tasks.queued ?? 0) + (o?.tasks.running ?? 0);

  return (
    <div>
      <PageHeader title="Owner overview" subtitle="Every company you own, at a glance."
        actions={<Button onClick={openCreate}><Plus className="size-4" /> New company</Button>} />
      <ErrorNote error={overview.error ?? companies.error} />
      {o && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Stat label="Companies" value={total} hint={`${o.companies.running ?? 0} running · ${o.companies.paused ?? 0} paused`} />
          <Stat label="AI agents" value={o.agents.total} hint={`${o.agents.working} working now`} tone={o.agents.working ? "good" : "default"} />
          <Stat label="Active tasks" value={activeTasks} hint={`${o.tasks.succeeded ?? 0} done · ${o.tasks.failed ?? 0} failed`} />
          <Stat label="AI spend" value={money(o.ai_spend)} hint="Across all companies" />
          <Stat label="Revenue" value={money(o.revenue, o.revenue_currency)}
            hint={Number(o.revenue_test) > 0 ? `Read from Stripe · ${money(o.revenue_test, o.revenue_currency)} test, not counted` : "Read from Stripe"} />
        </div>
      )}
      {o && o.pending_approvals > 0 && (
        <Link to="/approvals" className="mt-4 block rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200 hover:bg-amber-500/15">
          {o.pending_approvals} approval{o.pending_approvals === 1 ? "" : "s"} waiting for you. Affected companies stay paused until you decide.
        </Link>
      )}

      <div className="mt-6 grid gap-6 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <h2 className="mb-3 text-sm font-semibold text-slate-200">Companies</h2>
          {companies.data?.length === 0 ? (
            <Empty title="No companies yet">
              Create a company and press Start. Its AI CEO plans the work, the research director gathers live market
              evidence, and the team turns the best-evidenced opportunity into a product specification and build plan.
              <div className="mt-4"><Button onClick={openCreate}><Plus className="size-4" /> New company</Button></div>
            </Empty>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {companies.data?.map((c) => (
                <Link key={c.id} to={`/companies/${c.id}`}
                  className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 transition hover:border-slate-700 hover:bg-slate-900">
                  <div className="flex items-center gap-2">
                    <Building2 className="size-4 text-slate-500" />
                    <span className="truncate font-medium text-slate-100">{c.name}</span>
                    <span className="ml-auto"><Badge>{c.status}</Badge></span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    Stage: {humanize(c.stage)}
                    {c.status === "paused" && c.pause_reason ? ` · ${humanize(c.pause_reason)}` : ""}
                  </div>
                  <div className="mt-3 grid grid-cols-4 gap-2 text-center">
                    {[["Agents", c.agent_count], ["Active", c.active_tasks], ["Approvals", c.pending_approvals], ["Products", c.product_count]].map(
                      ([label, n]) => (
                        <div key={label as string} className="rounded-lg bg-slate-950/60 py-1.5">
                          <div className="text-sm font-semibold tabular-nums text-slate-100">{n}</div>
                          <div className="text-[10px] uppercase tracking-wide text-slate-500">{label}</div>
                        </div>
                      ),
                    )}
                  </div>
                  <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
                    <span>AI budget</span>
                    <span className="tabular-nums">{money(c.ai_spend)} / {money(c.ai_budget_limit)}</span>
                  </div>
                  <div className="mt-1.5"><Meter value={Number(c.ai_spend)} max={Number(c.ai_budget_limit)} /></div>
                </Link>
              ))}
            </div>
          )}
        </div>
        <Card title="Latest decisions">
          {o?.recent_decisions.length ? (
            <div className="space-y-2">
              {o.recent_decisions.map((d) => (
                <DecisionCard key={d.id} decision={d} companyName={names[d.company_id]} compact />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">Decisions your AI executives make appear here, with their evidence.</p>
          )}
        </Card>
      </div>
    </div>
  );
}
