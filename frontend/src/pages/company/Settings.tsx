import { useState, type FormEvent } from "react";
import { api } from "../../lib/api";
import { useAction, useCompany, useSystemStatus } from "../../lib/queries";
import type { Company } from "../../lib/types";
import { Button, Card, ErrorNote, Field, Spinner, inputClass } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

const LIMITS = [
  ["max_research_rounds", "Research rounds per cycle", 1, 10, 3],
  ["max_tasks_per_cycle", "Tasks per cycle", 5, 200, 30],
  ["max_task_depth", "Delegation depth", 3, 50, 12],
  ["max_task_attempts", "Attempts per task", 1, 10, 3],
  ["min_opportunity_score", "Minimum opportunity score", 0, 100, 70],
  ["min_evidence_sources", "Minimum verified sources", 1, 10, 2],
  ["min_evidence_providers", "Minimum independent providers", 1, 3, 2],
  ["max_offer_price", "Highest price agents may propose (GBP)", 1, 10000, 100],
] as const;

const BUILD_LIMITS = [
  ["max_build_items", "Pull requests per build", 1, 20, 6],
  ["max_fix_attempts", "Fix attempts per pull request", 0, 10, 3],
  ["max_tasks_per_build", "Tasks per build", 10, 500, 80],
] as const;

function SettingsForm({ company }: { company: Company }) {
  const id = company.id;
  const system = useSystemStatus();
  const [name, setName] = useState(company.name);
  const [description, setDescription] = useState(company.description);
  const [objective, setObjective] = useState(company.objective);
  const [limits, setLimits] = useState<Record<string, string>>(() =>
    Object.fromEntries([...LIMITS, ...BUILD_LIMITS].map(([k, , , , d]) => [k, String(company.settings[k] ?? d)])));
  const [autoMerge, setAutoMerge] = useState(company.settings.auto_merge === true);
  const [autoPublish, setAutoPublish] = useState(company.settings.auto_publish_site === true);
  const [autoShip, setAutoShip] = useState(company.settings.auto_publish_app === true);
  const [routes, setRoutes] = useState<Record<string, string>>(() => ({
    strategic: company.settings.ai_routes?.strategic ?? "",
    economy: company.settings.ai_routes?.economy ?? "",
  }));
  const save = useAction((body: object) => api<Company>(`/companies/${id}`, { method: "PATCH", body }), id);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const ai_routes = Object.fromEntries(Object.entries(routes).filter(([, v]) => v.trim()).map(([k, v]) => [k, v.trim()]));
    save.mutate({
      name, description, objective,
      settings: { ...Object.fromEntries(Object.entries(limits).map(([k, v]) => [k, Number(v)])), ai_routes, auto_merge: autoMerge, auto_publish_site: autoPublish, auto_publish_app: autoShip },
    });
  };

  return (
    <form onSubmit={submit} className="grid gap-6 xl:grid-cols-2">
      <Card title="Company">
        <div className="space-y-3">
          <Field label="Name"><input className={inputClass} required minLength={2} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Description"><input className={inputClass} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
          <Field label="Objective" hint="Used by the CEO when the next cycle starts.">
            <textarea className={inputClass} rows={4} value={objective} onChange={(e) => setObjective(e.target.value)} />
          </Field>
        </div>
      </Card>
      <Card title="Autonomy limits">
        <p className="mb-3 text-sm text-slate-400">Agents act on their own inside these limits. Hitting one pauses the company and asks you.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {LIMITS.map(([key, label, min, max]) => (
            <Field key={key} label={label}>
              <input className={inputClass} type="number" required min={min} max={max} value={limits[key]}
                onChange={(e) => setLimits({ ...limits, [key]: e.target.value })} />
            </Field>
          ))}
        </div>
        <p className="mt-3 text-xs text-slate-500">The AI budget is changed through budget approvals, so every increase is recorded.</p>
      </Card>
      <Card title="Build limits" className="xl:col-span-2">
        <p className="mb-3 text-sm text-slate-400">
          Limits for the coding agents. When a pull request still fails after its fix attempts, the build pauses and asks you.
        </p>
        <div className="grid gap-3 sm:grid-cols-3">
          {BUILD_LIMITS.map(([key, label, min, max]) => (
            <Field key={key} label={label}>
              <input className={inputClass} type="number" required min={min} max={max} value={limits[key]}
                onChange={(e) => setLimits({ ...limits, [key]: e.target.value })} />
            </Field>
          ))}
        </div>
        <label className="mt-4 flex items-start gap-2 text-sm text-slate-300">
          <input type="checkbox" className="mt-0.5 size-4 accent-indigo-500" checked={autoMerge} onChange={(e) => setAutoMerge(e.target.checked)} />
          <span>
            Merge automatically once CI passes and the CTO approves
            <span className="block text-xs text-slate-500">Off by default: you approve every merge. Turning this on lets agents change the default branch without you.</span>
          </span>
        </label>
        <label className="mt-3 flex items-start gap-2 text-sm text-slate-300">
          <input type="checkbox" className="mt-0.5 size-4 accent-indigo-500" checked={autoPublish} onChange={(e) => setAutoPublish(e.target.checked)} />
          <span>
            Publish landing pages without asking
            <span className="block text-xs text-slate-500">Off by default: you approve each landing page (and each revision) before it goes public. Launch posts and replies are always drafts you send yourself.</span>
          </span>
        </label>
        <label className="mt-3 flex items-start gap-2 text-sm text-slate-300">
          <input type="checkbox" className="mt-0.5 size-4 accent-indigo-500" checked={autoShip} onChange={(e) => setAutoShip(e.target.checked)} />
          <span>
            Ship app updates without asking
            <span className="block text-xs text-slate-500">Off by default: you approve each version of the app before it is published. Starting an app build is always your decision, and the waitlist invitation is always a draft.</span>
          </span>
        </label>
      </Card>
      <Card title="AI model routes" className="xl:col-span-2">
        <p className="mb-3 text-sm text-slate-400">
          Override the platform defaults for this company. Comma-separated <span className="font-mono">provider:model</span> entries,
          tried in order. Leave empty to use the defaults
          {system.data && <> (strategic: <span className="font-mono">{system.data.routes.strategic?.join(", ")}</span>; economy:{" "}
            <span className="font-mono">{system.data.routes.economy?.join(", ")}</span>)</>}.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Strategic tier (CEO, product, CTO)">
            <input className={inputClass + " font-mono"} value={routes.strategic} placeholder="anthropic:claude-opus-5-5"
              onChange={(e) => setRoutes({ ...routes, strategic: e.target.value })} />
          </Field>
          <Field label="Economy tier (research, finance)">
            <input className={inputClass + " font-mono"} value={routes.economy} placeholder="anthropic:claude-haiku-5-5"
              onChange={(e) => setRoutes({ ...routes, economy: e.target.value })} />
          </Field>
        </div>
      </Card>
      <div className="flex items-center gap-3 xl:col-span-2">
        <Button type="submit" busy={save.isPending}>Save settings</Button>
        {save.isSuccess && <span className="text-sm text-emerald-300">Saved.</span>}
        <div className="flex-1"><ErrorNote error={save.error} /></div>
      </div>
    </form>
  );
}

export default function Settings() {
  const id = useCompanyId();
  const company = useCompany(id);
  if (company.isLoading) return <Spinner />;
  if (!company.data) return <ErrorNote error={company.error} />;
  return <SettingsForm key={company.data.id} company={company.data} />;
}
