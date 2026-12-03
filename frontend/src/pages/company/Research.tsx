import { useState } from "react";
import { CheckCircle2, ExternalLink, XCircle } from "lucide-react";
import { useOpportunities, useSources } from "../../lib/queries";
import { ago, humanize, isSimulated, plural, stripSim } from "../../lib/format";
import type { Opportunity } from "../../lib/types";
import { Badge, Empty, ErrorNote, List, SimBadge, Spinner, cx } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

function Rating({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <div className="flex justify-between text-[11px] text-slate-400"><span>{humanize(label)}</span><span className="tabular-nums">{value}</span></div>
      <div className="mt-0.5 h-1 overflow-hidden rounded-full bg-slate-800">
        <div className="h-full rounded-full bg-indigo-400" style={{ width: `${value}%` }} />
      </div>
    </div>
  );
}

function OpportunityCard({ o }: { o: Opportunity }) {
  const score = Number(o.score);
  const simulated = isSimulated(o.title) || isSimulated(o.problem);
  return (
    <article className={cx("rounded-xl border bg-slate-900/60 p-4", o.status === "selected" ? "border-emerald-500/40" : "border-slate-800")}>
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge>{o.status}</Badge>
            {o.qualifies ? <Badge tone="qualifies">meets evidence bar</Badge> : <Badge tone="failed">does not qualify</Badge>}
            <SimBadge show={simulated} />
            <span className="text-xs text-slate-500">{o.category} · round {o.research_round}</span>
          </div>
          <h3 className="mt-2 font-medium text-slate-100">{stripSim(o.title)}</h3>
        </div>
        <div className="text-right">
          <div className={cx("text-2xl font-semibold tabular-nums", score >= 70 ? "text-emerald-300" : "text-slate-300")}>{score.toFixed(1)}</div>
          <div className="text-[11px] text-slate-500">score / 100</div>
        </div>
      </div>
      <p className="mt-2 text-sm text-slate-300">{stripSim(o.problem)}</p>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
        <div><dt className="text-[11px] uppercase tracking-wider text-slate-500">Customer</dt><dd className="text-slate-300">{stripSim(o.target_customer)}</dd></div>
        <div><dt className="text-[11px] uppercase tracking-wider text-slate-500">MVP</dt><dd className="text-slate-300">{stripSim(o.mvp_description)}</dd></div>
      </dl>
      <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-4">
        {Object.entries(o.ratings).map(([k, v]) => <Rating key={k} label={k} value={v} />)}
      </div>
      <div className="mt-3 flex flex-wrap gap-3 text-xs text-slate-400">
        <span>{plural(o.verified_source_count, "verified source")}</span>
        <span>{plural(o.distinct_providers, "independent provider")}</span>
        <span>{o.mvp_feasible ? "MVP feasible" : "MVP not feasible"}</span>
      </div>
      {o.disqualification_reasons.length > 0 && (
        <ul className="mt-2 space-y-0.5">
          {o.disqualification_reasons.map((r) => (
            <li key={r} className="flex items-center gap-1.5 text-xs text-amber-300"><XCircle className="size-3.5" />{r}</li>
          ))}
        </ul>
      )}
      {o.qualifies && o.disqualification_reasons.length === 0 && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-emerald-300"><CheckCircle2 className="size-3.5" />Passes every evidence rule</p>
      )}
      <details className="mt-3">
        <summary className="cursor-pointer text-sm text-slate-400 hover:text-slate-200">Evidence ({o.evidence.length}), risks and assumptions</summary>
        <ul className="mt-2 space-y-1.5">
          {o.evidence.map((e) => (
            <li key={e.source_id + e.ref} className="text-sm">
              <a href={e.url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
                [{e.ref}] {e.title} <ExternalLink className="size-3" />
              </a>
              <span className="ml-2 text-xs text-slate-500">{e.provider}</span>
              {e.supports && <p className="text-xs text-slate-400">{stripSim(e.supports)}</p>}
            </li>
          ))}
        </ul>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div><div className="mb-1 text-[11px] uppercase tracking-wider text-slate-500">Critical risks</div><List items={o.critical_risks.map(stripSim)} /></div>
          <div><div className="mb-1 text-[11px] uppercase tracking-wider text-slate-500">Assumptions</div><List items={o.assumptions.map(stripSim)} /></div>
        </div>
        {o.uncertainty && <p className="mt-2 text-xs text-slate-400">Uncertainty: {stripSim(o.uncertainty)}</p>}
      </details>
    </article>
  );
}

export default function Research() {
  const id = useCompanyId();
  const opportunities = useOpportunities(id);
  const sources = useSources(id);
  const [tab, setTab] = useState<"opportunities" | "sources">("opportunities");
  if (opportunities.isLoading) return <Spinner />;
  const ops = [...(opportunities.data ?? [])].sort(
    (a, b) => Number(b.status === "selected") - Number(a.status === "selected") || Number(b.score) - Number(a.score));

  return (
    <div>
      <p className="mb-4 max-w-3xl text-sm text-slate-400">
        Agents may only cite sources the platform fetched itself. The platform, not the agent, computes each score and
        checks the evidence rules: enough verified sources from enough independent providers, a clear customer, a
        feasible MVP and no critical risks.
      </p>
      <div className="mb-4 flex gap-1">
        {(["opportunities", "sources"] as const).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={cx("rounded-full px-3 py-1 text-sm ring-1 ring-inset", tab === t ? "bg-slate-800 text-slate-100 ring-slate-600" : "text-slate-400 ring-slate-800")}>
            {humanize(t)} <span className="text-slate-500">{t === "opportunities" ? ops.length : sources.data?.length ?? 0}</span>
          </button>
        ))}
      </div>
      <ErrorNote error={opportunities.error ?? sources.error} />
      {tab === "opportunities" ? (
        ops.length ? <div className="grid gap-4 xl:grid-cols-2">{ops.map((o) => <OpportunityCard key={o.id} o={o} />)}</div>
          : <Empty title="No opportunities yet">The research director proposes opportunities after each research round.</Empty>
      ) : sources.data?.length ? (
        <div className="overflow-hidden rounded-xl border border-slate-800">
          <ul className="divide-y divide-slate-800">
            {sources.data.map((s) => (
              <li key={s.id} className="p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge>{s.provider}</Badge>
                  <a href={s.url} target="_blank" rel="noreferrer noopener" className="inline-flex min-w-0 items-center gap-1 text-sm text-indigo-300 hover:text-indigo-200">
                    <span className="truncate">{s.title}</span> <ExternalLink className="size-3 shrink-0" />
                  </a>
                  <span className="ml-auto text-[11px] text-slate-500">fetched {ago(s.fetched_at)}</span>
                </div>
                {s.snippet && <p className="mt-1 line-clamp-2 text-sm text-slate-400">{s.snippet}</p>}
                <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-slate-500">
                  <span>query: {s.query}</span>
                  {Object.entries(s.metrics).map(([k, v]) => <span key={k}>{humanize(k)}: {String(v)}</span>)}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : <Empty title="No sources yet">Sources are fetched live from public developer communities during research.</Empty>}
    </div>
  );
}
