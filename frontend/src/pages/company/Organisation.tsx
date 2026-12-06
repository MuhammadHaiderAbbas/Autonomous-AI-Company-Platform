import { useState, type FormEvent } from "react";
import { Bot, Crown, Plus, Wrench } from "lucide-react";
import { api } from "../../lib/api";
import { useAction, useAgents, useDepartments, useMessages, useTools } from "../../lib/queries";
import { ago, humanize, isSimulated, stripSim } from "../../lib/format";
import type { Agent, Tool } from "../../lib/types";
import { Badge, Button, Card, ErrorNote, Field, List, SimBadge, Spinner, cx, inputClass } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

function AgentNode({ agent, selected, onSelect }: { agent: Agent; selected: boolean; onSelect: () => void }) {
  return (
    <button onClick={onSelect}
      className={cx("w-full rounded-lg border p-3 text-left transition",
        selected ? "border-indigo-500/60 bg-indigo-500/10" : "border-slate-800 bg-slate-950/40 hover:border-slate-700")}>
      <div className="flex items-center gap-2">
        {agent.level === "executive" ? <Crown className="size-4 text-amber-300" /> : <Bot className="size-4 text-indigo-300" />}
        <span className="font-medium text-slate-100">{agent.name}</span>
        <span className="ml-auto"><Badge>{agent.status}</Badge></span>
      </div>
      <div className="mt-0.5 text-xs text-slate-400">{agent.title}</div>
      <div className="mt-2 flex gap-3 text-[11px] text-slate-500">
        <span>{agent.model_tier} model</span>
        <span>{agent.tasks_completed} done</span>
        {agent.tasks_failed > 0 && <span className="text-amber-400">{agent.tasks_failed} failed</span>}
      </div>
    </button>
  );
}

const RISK_TONE: Record<Tool["risk"], string> = { low: "", medium: "pending", high: "failed" };

function AgentTools({ agent, companyId }: { agent: Agent; companyId: string }) {
  const registry = useTools(companyId);
  const update = useAction((tools: string[] | null) =>
    api<Agent>(`/companies/${companyId}/agents/${agent.id}`, { method: "PATCH", body: { tools } }), companyId);
  const granted = new Set(agent.tools);
  const toggle = (key: string) => {
    const next = granted.has(key) ? agent.tools.filter((t) => t !== key) : [...agent.tools, key];
    update.mutate(next);
  };
  return (
    <div className="mt-4">
      <div className="mb-1 flex items-center gap-2 text-[11px] font-medium uppercase tracking-wider text-slate-500">
        <Wrench className="size-3.5" /> Tools
        <span className="normal-case tracking-normal text-slate-500">
          {agent.tools_customised ? "· set by you" : "· the role's defaults"}
        </span>
        {agent.tools_customised && (
          <button className="ml-auto normal-case tracking-normal text-indigo-300 hover:text-indigo-200 disabled:opacity-50"
            disabled={update.isPending} onClick={() => update.mutate(null)}>
            Reset to defaults
          </button>
        )}
      </div>
      <p className="mb-2 text-xs text-slate-500">
        Work that needs a tool this agent does not have stops and comes to you as an approval, whatever its prompt says.
      </p>
      <ErrorNote error={update.error ?? registry.error} />
      {registry.isLoading ? <Spinner /> : (
        <ul className="space-y-1.5">
          {(registry.data ?? []).map((tool) => (
            <li key={tool.key}>
              <label className="flex cursor-pointer items-start gap-2.5 rounded-lg bg-slate-950/40 p-2 hover:bg-slate-950/70">
                <input type="checkbox" className="mt-0.5 size-4 accent-indigo-500" checked={granted.has(tool.key)}
                  disabled={update.isPending} onChange={() => toggle(tool.key)} />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-2 text-sm text-slate-200">
                    {tool.name}
                    {tool.risk !== "low" && <Badge tone={RISK_TONE[tool.risk]}>{tool.risk} risk</Badge>}
                  </span>
                  <span className="block text-xs text-slate-500">{tool.description}</span>
                  {tool.task_kinds.length > 0 && (
                    <span className="mt-0.5 block text-[11px] text-slate-600">Needed for: {tool.task_kinds.join(", ")}</span>
                  )}
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function AgentDetail({ agent, companyId, agents }: { agent: Agent; companyId: string; agents: Agent[] }) {
  const messages = useMessages(companyId);
  const update = useAction((body: object) => api<Agent>(`/companies/${companyId}/agents/${agent.id}`, { method: "PATCH", body }), companyId);
  const name = (id: string | null) => agents.find((a) => a.id === id)?.name ?? "Owner";
  const mine = (messages.data ?? []).filter((m) => m.sender_agent_id === agent.id || m.recipient_agent_id === agent.id).slice(0, 12);
  return (
    <Card title={`${agent.name} · ${agent.title}`}
      action={agent.level !== "executive" && (
        <Button variant="secondary" busy={update.isPending}
          onClick={() => {
            if (agent.status === "disabled") return update.mutate({ status: "idle" });
            const director = agent.level === "director";
            if (window.confirm(`Disable ${agent.name}?\n\n${director
              ? `Work that needs the ${agent.title} stops until you enable it again: a cycle that needs it pauses and asks you.`
              : `${agent.name} stops taking new tasks until you enable it again.`}`)) {
              update.mutate({ status: "disabled" });
            }
          }}>
          {agent.status === "disabled" ? "Enable" : "Disable"}
        </Button>
      )}>
      <ErrorNote error={update.error} />
      <dl className="grid grid-cols-2 gap-y-1.5 text-sm">
        <dt className="text-slate-400">Role</dt><dd className="font-mono text-slate-200">{agent.role}</dd>
        <dt className="text-slate-400">Reports to</dt><dd className="text-slate-200">{agent.manager_id ? name(agent.manager_id) : "Owner"}</dd>
        <dt className="text-slate-400">Model</dt><dd className="font-mono text-slate-200">{agent.model_route ?? `${agent.model_tier} tier`}</dd>
        <dt className="text-slate-400">Token limit / task</dt><dd className="text-slate-200">{agent.max_tokens_per_task.toLocaleString()}</dd>
        <dt className="text-slate-400">Last active</dt><dd className="text-slate-200">{ago(agent.last_active_at)}</dd>
      </dl>
      <div className="mt-4">
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wider text-slate-500">Responsibilities</div>
        <List items={agent.responsibilities} />
      </div>
      <AgentTools agent={agent} companyId={companyId} />
      <details className="mt-4">
        <summary className="cursor-pointer text-sm text-slate-400 hover:text-slate-200">System prompt</summary>
        <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-950 p-3 text-xs text-slate-300 ring-1 ring-slate-800">{agent.system_prompt}</pre>
      </details>
      <div className="mt-4">
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wider text-slate-500">Recent messages</div>
        {mine.length === 0 ? <p className="text-sm text-slate-500">None yet.</p> : (
          <ul className="space-y-2">
            {mine.map((m) => {
              const text = String(m.payload.summary ?? m.payload.title ?? m.payload.objective ?? m.payload.error ?? "");
              return (
                <li key={m.id} className="rounded-lg bg-slate-950/50 p-2 text-sm">
                  <div className="flex flex-wrap gap-2 text-xs text-slate-500">
                    <span>{name(m.sender_agent_id)} → {name(m.recipient_agent_id)}</span>
                    <Badge>{humanize(m.message_type)}</Badge>
                    <span className="ml-auto">{ago(m.created_at)}</span>
                  </div>
                  {text && <p className="mt-1 line-clamp-3 text-slate-300">{stripSim(text)} <SimBadge show={isSimulated(text)} /></p>}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Card>
  );
}

function AddAgent({ companyId, agents, onDone }: { companyId: string; agents: Agent[]; onDone: () => void }) {
  const [form, setForm] = useState({
    name: "", title: "", role: "", department_key: "technology", manager_id: agents.find((a) => a.role === "cto")?.id ?? "",
    model_tier: "economy", instructions: "", responsibilities: "",
  });
  const create = useAction((body: object) => api<Agent>(`/companies/${companyId}/agents`, { method: "POST", body }), companyId);
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    await create.mutateAsync({
      ...form, manager_id: form.manager_id || null,
      responsibilities: form.responsibilities.split("\n").map((s) => s.trim()).filter(Boolean),
    });
    onDone();
  };
  return (
    <Card title="Add an agent">
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <p className="text-sm text-slate-500 sm:col-span-2">
          The built-in pipelines assign work to the founding roles, to the software engineer during a build, and to
          the growth team (growth director and support specialist) during a launch. Extra agents are recorded in the
          organisation for future phases.
        </p>
        <Field label="Name"><input className={inputClass} required value={form.name} onChange={set("name")} /></Field>
        <Field label="Title"><input className={inputClass} required minLength={2} value={form.title} onChange={set("title")} placeholder="Backend Developer" /></Field>
        <Field label="Role key" hint="lowercase_with_underscores">
          <input className={inputClass} required pattern="[a-z][a-z0-9_]{1,59}" value={form.role} onChange={set("role")} placeholder="backend_developer" />
        </Field>
        <Field label="Department key">
          <input className={inputClass} required pattern="[a-z][a-z0-9_]{1,49}" value={form.department_key} onChange={set("department_key")} />
        </Field>
        <Field label="Reports to">
          <select className={inputClass} value={form.manager_id} onChange={set("manager_id")}>
            <option value="">Owner</option>
            {agents.map((a) => <option key={a.id} value={a.id}>{a.name} ({a.title})</option>)}
          </select>
        </Field>
        <Field label="Model tier">
          <select className={inputClass} value={form.model_tier} onChange={set("model_tier")}>
            <option value="economy">Economy</option>
            <option value="strategic">Strategic</option>
          </select>
        </Field>
        <div className="sm:col-span-2">
          <Field label="Instructions"><textarea className={inputClass} required minLength={10} rows={3} value={form.instructions} onChange={set("instructions")} /></Field>
        </div>
        <div className="sm:col-span-2">
          <Field label="Responsibilities" hint="One per line"><textarea className={inputClass} rows={3} value={form.responsibilities} onChange={set("responsibilities")} /></Field>
        </div>
        <div className="sm:col-span-2"><ErrorNote error={create.error} /></div>
        <div className="flex justify-end gap-2 sm:col-span-2">
          <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
          <Button type="submit" busy={create.isPending}>Add agent</Button>
        </div>
      </form>
    </Card>
  );
}

export default function Organisation() {
  const id = useCompanyId();
  const agents = useAgents(id);
  const departments = useDepartments(id);
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  if (agents.isLoading || departments.isLoading) return <Spinner />;
  const list = agents.data ?? [];
  const ceo = list.find((a) => a.role === "ceo") ?? list.find((a) => a.level === "executive");
  const current = list.find((a) => a.id === selected) ?? ceo;

  return (
    <div className="grid gap-6 xl:grid-cols-5">
      <div className="space-y-4 xl:col-span-3">
        <ErrorNote error={agents.error ?? departments.error} />
        {ceo && (
          <div className="mx-auto max-w-xs">
            <AgentNode agent={ceo} selected={current?.id === ceo.id} onSelect={() => setSelected(ceo.id)} />
          </div>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          {(departments.data ?? []).filter((d) => d.key !== "executive").map((d) => {
            const members = list.filter((a) => a.department_id === d.id);
            return (
              <div key={d.id} className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
                <div className="mb-2">
                  <div className="text-sm font-semibold text-slate-200">{d.name}</div>
                  <div className="text-xs text-slate-500">{d.description}</div>
                </div>
                <div className="space-y-2">
                  {members.map((a) => <AgentNode key={a.id} agent={a} selected={current?.id === a.id} onSelect={() => setSelected(a.id)} />)}
                  {members.length === 0 && <p className="text-xs text-slate-500">No agents.</p>}
                </div>
              </div>
            );
          })}
        </div>
        {adding ? <AddAgent companyId={id} agents={list} onDone={() => setAdding(false)} /> : (
          <Button variant="secondary" onClick={() => setAdding(true)}><Plus className="size-4" /> Add agent</Button>
        )}
      </div>
      <div className="xl:col-span-2">{current && <AgentDetail agent={current} companyId={id} agents={list} />}</div>
    </div>
  );
}
