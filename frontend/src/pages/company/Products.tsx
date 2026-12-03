import { useState } from "react";
import { useBuilds, useProducts } from "../../lib/queries";
import { humanize, isSimulated, money, stripSim, when } from "../../lib/format";
import type { Product } from "../../lib/types";
import { Badge, Card, Empty, ErrorNote, List, SimBadge, Spinner, cx } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";
import { BuildView, StartBuild } from "../../components/BuildPanel";

const s = (items?: string[]) => items?.map(stripSim);

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">{title}</h3>
      {children}
    </div>
  );
}

function Spec({ p }: { p: Product }) {
  const spec = p.spec;
  return (
    <div className="space-y-5">
      <Section title="Problem"><p className="text-sm text-slate-300">{stripSim(spec.problem_statement)}</p></Section>
      <Section title="Value proposition"><p className="text-sm text-slate-300">{stripSim(spec.value_proposition)}</p></Section>
      <Section title="Target users">
        <div className="grid gap-2 sm:grid-cols-2">
          {spec.target_users?.map((u) => (
            <div key={u.segment} className="rounded-lg bg-slate-950/50 p-3">
              <div className="text-sm font-medium text-slate-200">{stripSim(u.segment)}</div>
              <List items={s(u.pains)} />
            </div>
          ))}
        </div>
      </Section>
      <div className="grid gap-5 sm:grid-cols-2">
        <Section title="MVP scope"><List items={s(spec.mvp_scope)} /></Section>
        <Section title="Out of scope"><List items={s(spec.out_of_scope)} /></Section>
      </div>
      <Section title="User stories">
        <ul className="space-y-2">
          {spec.user_stories?.map((u, i) => (
            <li key={i} className="rounded-lg bg-slate-950/50 p-3 text-sm">
              <p className="text-slate-200">As {stripSim(u.as_a)}, I want {stripSim(u.i_want)}, so that {stripSim(u.so_that)}.</p>
              <List items={s(u.acceptance_criteria)} />
            </li>
          ))}
        </ul>
      </Section>
      {spec.pricing_hypothesis && (
        <Section title={`Pricing hypothesis · ${spec.pricing_hypothesis.model}`}>
          <div className="grid gap-2 sm:grid-cols-3">
            {spec.pricing_hypothesis.price_points.map((pp) => (
              <div key={pp.tier} className="rounded-lg bg-slate-950/50 p-3">
                <div className="text-sm text-slate-400">{pp.tier}</div>
                <div className="text-lg font-semibold text-slate-100">{money(pp.price_gbp_per_month, "GBP", 0)}<span className="text-xs text-slate-500">/mo</span></div>
                <List items={s(pp.includes)} />
              </div>
            ))}
          </div>
          <p className="mt-2 text-sm text-slate-400">{stripSim(spec.pricing_hypothesis.rationale)}</p>
          <p className="mt-1 text-xs text-slate-500">A hypothesis to test, not a forecast.</p>
        </Section>
      )}
      <div className="grid gap-5 sm:grid-cols-2">
        <Section title="Success metrics"><List items={s(spec.success_metrics)} /></Section>
        <Section title="Risks"><List items={s(spec.risks)} /></Section>
      </div>
    </div>
  );
}

function ArchitectureView({ p }: { p: Product }) {
  const a = p.architecture;
  if (!a.summary) return <p className="text-sm text-slate-500">The CTO has not produced an architecture yet.</p>;
  return (
    <div className="space-y-5">
      <p className="text-sm text-slate-300">{stripSim(a.summary)}</p>
      <Section title="Components">
        <div className="grid gap-2 sm:grid-cols-2">
          {a.components?.map((c) => (
            <div key={c.name} className="rounded-lg bg-slate-950/50 p-3">
              <div className="text-sm font-medium text-slate-200">{stripSim(c.name)}</div>
              <div className="text-xs text-indigo-300">{c.technology}</div>
              <p className="mt-1 text-sm text-slate-400">{stripSim(c.responsibility)}</p>
            </div>
          ))}
        </div>
      </Section>
      <Section title="Data model">
        <div className="grid gap-2 sm:grid-cols-3">
          {a.data_entities?.map((d) => (
            <div key={d.name} className="rounded-lg bg-slate-950/50 p-3">
              <div className="font-mono text-sm text-slate-200">{d.name}</div>
              <div className="mt-1 font-mono text-xs text-slate-400">{d.fields.join(", ")}</div>
            </div>
          ))}
        </div>
      </Section>
      <Section title="API">
        <ul className="space-y-1 text-sm">
          {a.api_endpoints?.map((e) => (
            <li key={e.method + e.path} className="flex flex-wrap gap-2">
              <span className="w-14 font-mono text-xs text-emerald-300">{e.method}</span>
              <span className="font-mono text-xs text-slate-200">{e.path}</span>
              <span className="text-xs text-slate-400">{stripSim(e.purpose)}</span>
            </li>
          ))}
        </ul>
      </Section>
      <div className="grid gap-5 sm:grid-cols-2">
        <Section title="Infrastructure">
          <p className="text-sm text-slate-300">{stripSim(a.infrastructure)}</p>
          {a.estimated_monthly_cost_gbp !== undefined && (
            <p className="mt-1 text-sm text-slate-400">Estimated running cost: {money(a.estimated_monthly_cost_gbp)}/month</p>
          )}
        </Section>
        <Section title="Security"><List items={s(a.security_considerations)} /></Section>
      </div>
      <Section title="Build plan">
        <ol className="space-y-2">
          {a.build_plan?.map((m, i) => (
            <li key={m.name} className="rounded-lg bg-slate-950/50 p-3">
              <div className="text-sm font-medium text-slate-200">{i + 1}. {stripSim(m.name)}</div>
              <List items={s(m.deliverables)} />
            </li>
          ))}
        </ol>
      </Section>
      <Section title="Open questions"><List items={s(a.open_questions)} /></Section>
    </div>
  );
}

export default function Products() {
  const id = useCompanyId();
  const products = useProducts(id);
  const builds = useBuilds(id);
  const [view, setView] = useState<"spec" | "architecture">("spec");
  if (products.isLoading) return <Spinner />;
  if (!products.data?.length) {
    return (
      <>
        <ErrorNote error={products.error} />
        <Empty title="No products yet">
          A product is defined once the CEO selects an opportunity that meets the evidence bar. When its specification
          and architecture are ready, you can have the coding agents build it in a GitHub repository.
        </Empty>
      </>
    );
  }
  return (
    <div className="space-y-6">
      {products.data.map((p) => (
        <Card key={p.id}
          title={<span className="flex flex-wrap items-center gap-2">{stripSim(p.name)} <Badge tone="running">{humanize(p.status)}</Badge>
            <SimBadge show={isSimulated(p.name) || isSimulated(p.tagline)} /></span>}
          action={<span className="text-xs text-slate-500">{when(p.created_at)}</span>}>
          <p className="mb-4 text-sm text-slate-400">{stripSim(p.tagline)}</p>
          {(() => {
            const mine = builds.data?.filter((b) => b.product_id === p.id) ?? [];
            const latest = mine.find((b) => b.kind !== "web_app");
            const app = mine.find((b) => b.kind === "web_app" && b.status !== "cancelled");
            const showLatest = latest && latest.status !== "cancelled";
            return (
              <div className="mb-5 space-y-3">
                {app && <BuildView companyId={id} build={app} />}
                {showLatest && <BuildView companyId={id} build={latest} />}
                {p.status === "ready_for_build" && !showLatest && <StartBuild companyId={id} product={p} />}
                {latest?.status === "cancelled" && (
                  <p className="text-xs text-slate-500">The last build was cancelled {when(latest.completed_at)}
                    {latest.repo_full_name && <> (repository {latest.repo_full_name} was kept)</>}.</p>
                )}
              </div>
            );
          })()}
          <div className="mb-4 flex gap-1">
            {(["spec", "architecture"] as const).map((v) => (
              <button key={v} onClick={() => setView(v)}
                className={cx("rounded-full px-3 py-1 text-sm ring-1 ring-inset", view === v ? "bg-slate-800 text-slate-100 ring-slate-600" : "text-slate-400 ring-slate-800")}>
                {v === "spec" ? "Product spec" : "Architecture"}
              </button>
            ))}
          </div>
          {view === "spec" ? <Spec p={p} /> : <ArchitectureView p={p} />}
        </Card>
      ))}
    </div>
  );
}
