import { useState, type FormEvent } from "react";
import { api } from "../../lib/api";
import { useAction, useAgents, useTasks } from "../../lib/queries";
import { ago, isSimulated, stripSim, when } from "../../lib/format";
import type { Task } from "../../lib/types";
import { Badge, Button, Card, Empty, ErrorNote, Field, Json, List, SimBadge, Spinner, cx, inputClass } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

const FILTERS = ["all", "queued", "running", "succeeded", "failed", "blocked", "cancelled"] as const;

function AssignResearch({ companyId }: { companyId: string }) {
  const [categories, setCategories] = useState("");
  const [questions, setQuestions] = useState("");
  const create = useAction((body: object) => api<Task>(`/companies/${companyId}/tasks`, { method: "POST", body }), companyId);
  const split = (s: string, sep: RegExp) => s.split(sep).map((x) => x.trim()).filter(Boolean);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    await create.mutateAsync({ kind: "research.discover", focus_categories: split(categories, /,/).slice(0, 6),
      key_questions: split(questions, /\n/).slice(0, 10) });
    setCategories("");
    setQuestions("");
  };
  return (
    <Card title="Ask the research team">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Focus categories" hint="Comma separated, up to 6. E.g. developer tools, cybersecurity">
          <input className={inputClass} required value={categories} onChange={(e) => setCategories(e.target.value)} />
        </Field>
        <Field label="Key questions (optional)" hint="One per line">
          <textarea className={inputClass} rows={2} value={questions} onChange={(e) => setQuestions(e.target.value)} />
        </Field>
        <ErrorNote error={create.error} />
        <Button type="submit" busy={create.isPending}>Queue research task</Button>
        <p className="text-xs text-slate-500">Runs when the company is running. The CEO evaluates the findings like any other research.</p>
      </form>
    </Card>
  );
}

function TaskDetail({ task, agentName, companyId }: { task: Task; agentName: (id: string | null) => string; companyId: string }) {
  const cancel = useAction(() => api<Task>(`/companies/${companyId}/tasks/${task.id}/cancel`, { method: "POST" }), companyId);
  const summary = typeof task.output.summary === "string" ? task.output.summary : null;
  return (
    <Card title={stripSim(task.title)}
      action={(task.status === "queued" || task.status === "blocked") && (
        <Button variant="secondary" busy={cancel.isPending} onClick={() => cancel.mutate()}>Cancel</Button>
      )}>
      <ErrorNote error={cancel.error} />
      <dl className="grid grid-cols-2 gap-y-1.5 text-sm">
        <dt className="text-slate-400">Kind</dt><dd className="font-mono text-slate-200">{task.kind}</dd>
        <dt className="text-slate-400">Status</dt><dd><Badge>{task.status}</Badge></dd>
        <dt className="text-slate-400">Assigned to</dt><dd className="text-slate-200">{agentName(task.assigned_agent_id)}</dd>
        <dt className="text-slate-400">Created by</dt><dd className="text-slate-200">{task.created_by_agent_id ? agentName(task.created_by_agent_id) : "Owner"}</dd>
        <dt className="text-slate-400">Attempts</dt><dd className="text-slate-200">{task.attempts} / {task.max_attempts}</dd>
        <dt className="text-slate-400">Depth</dt><dd className="text-slate-200">{task.depth}</dd>
        <dt className="text-slate-400">Started</dt><dd className="text-slate-200">{when(task.started_at)}</dd>
        <dt className="text-slate-400">Completed</dt><dd className="text-slate-200">{when(task.completed_at)}</dd>
      </dl>
      {task.objective && <p className="mt-3 text-sm text-slate-300">{stripSim(task.objective)}</p>}
      {task.acceptance_criteria.length > 0 && (
        <div className="mt-3">
          <div className="mb-1 text-[11px] font-medium uppercase tracking-wider text-slate-500">Acceptance criteria</div>
          <List items={task.acceptance_criteria.map(stripSim)} />
        </div>
      )}
      {task.error && <div className="mt-3"><ErrorNote error={task.error} /></div>}
      {summary && (
        <p className="mt-3 rounded-lg bg-slate-950/60 p-3 text-sm text-slate-300">{stripSim(summary)} <SimBadge show={isSimulated(summary)} /></p>
      )}
      <details className="mt-3">
        <summary className="cursor-pointer text-sm text-slate-400 hover:text-slate-200">Input</summary>
        <div className="mt-2"><Json value={task.input} /></div>
      </details>
      <details className="mt-2">
        <summary className="cursor-pointer text-sm text-slate-400 hover:text-slate-200">Output</summary>
        <div className="mt-2"><Json value={task.output} /></div>
      </details>
    </Card>
  );
}

export default function Tasks() {
  const id = useCompanyId();
  const tasks = useTasks(id);
  const agents = useAgents(id);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [selected, setSelected] = useState<string | null>(null);
  if (tasks.isLoading) return <Spinner />;
  const agentName = (aid: string | null) => agents.data?.find((a) => a.id === aid)?.name ?? "—";
  const all = tasks.data ?? [];
  const shown = filter === "all" ? all : all.filter((t) => t.status === filter);
  const current = all.find((t) => t.id === selected);

  return (
    <div className="grid gap-6 xl:grid-cols-5">
      <div className="xl:col-span-3">
        <ErrorNote error={tasks.error} />
        <div className="mb-3 flex flex-wrap gap-1">
          {FILTERS.map((f) => {
            const n = f === "all" ? all.length : all.filter((t) => t.status === f).length;
            return (
              <button key={f} onClick={() => setFilter(f)}
                className={cx("rounded-full px-2.5 py-1 text-xs ring-1 ring-inset transition",
                  filter === f ? "bg-slate-800 text-slate-100 ring-slate-600" : "text-slate-400 ring-slate-800 hover:text-slate-200")}>
                {f} <span className="text-slate-500">{n}</span>
              </button>
            );
          })}
        </div>
        {shown.length === 0 ? <Empty title="No tasks">Tasks appear here when the CEO starts delegating.</Empty> : (
          <div className="overflow-hidden rounded-xl border border-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-900/80 text-left text-[11px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-3 py-2 font-medium">Task</th>
                  <th className="hidden px-3 py-2 font-medium sm:table-cell">Agent</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="hidden px-3 py-2 font-medium md:table-cell">Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {shown.map((t) => (
                  <tr key={t.id} onClick={() => setSelected(t.id)}
                    className={cx("cursor-pointer transition", selected === t.id ? "bg-indigo-500/10" : "hover:bg-slate-900/60")}>
                    <td className="px-3 py-2">
                      <div className="text-slate-100">{stripSim(t.title)}</div>
                      <div className="font-mono text-[11px] text-slate-500">{t.kind}</div>
                    </td>
                    <td className="hidden px-3 py-2 text-slate-300 sm:table-cell">{agentName(t.assigned_agent_id)}</td>
                    <td className="px-3 py-2"><Badge>{t.status}</Badge></td>
                    <td className="hidden px-3 py-2 text-slate-400 md:table-cell">{ago(t.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <div className="space-y-6 xl:col-span-2">
        {current ? <TaskDetail task={current} agentName={agentName} companyId={id} /> : (
          <p className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-500">Select a task to see its input, output and history.</p>
        )}
        <AssignResearch companyId={id} />
      </div>
    </div>
  );
}
