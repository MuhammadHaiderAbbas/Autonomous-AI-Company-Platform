import { useState, type FormEvent } from "react";
import { Brain, Pin, PinOff, Search, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { useAction, useAgents, useMemories } from "../../lib/queries";
import { ago, humanize, isSimulated, plural, stripSim } from "../../lib/format";
import type { Memory, MemoryKind } from "../../lib/types";
import { Badge, Button, Card, Empty, ErrorNote, Field, SimBadge, Spinner, cx, inputClass } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

const KINDS: [MemoryKind | "", string][] = [
  ["", "All"],
  ["note", "Your notes"],
  ["feedback", "Your feedback"],
  ["decision", "Decisions"],
  ["outcome", "Outcomes"],
  ["lesson", "Lessons"],
];

const SOURCE: Record<Memory["source"], { label: string; tone: string; hint: string }> = {
  owner: { label: "You", tone: "approved", hint: "Agents follow it unless their task says otherwise." },
  platform: { label: "ACOS", tone: "queued", hint: "Recorded by the platform: a fact." },
  agent: { label: "Agent", tone: "", hint: "An agent's judgement: agents weigh it and may disagree." },
};

function AddNote({ companyId }: { companyId: string }) {
  const [form, setForm] = useState({ title: "", content: "", importance: 4, pinned: false });
  const add = useAction((body: object) => api<Memory>(`/companies/${companyId}/memory`, { method: "POST", body }), companyId);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    await add.mutateAsync(form);
    setForm({ title: "", content: "", importance: 4, pinned: false });
  };
  return (
    <Card title="Tell your agents something">
      <form onSubmit={submit} className="space-y-3">
        <p className="text-sm text-slate-500">
          A note is shown to agents whose task it is relevant to, marked as yours. Pin it to show it in every task.
          Notes are context for the agents, not settings: budgets, approvals and tools still decide what they can do.
        </p>
        <Field label="Title">
          <input className={inputClass} required minLength={2} maxLength={200} value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="Who we build for" />
        </Field>
        <Field label="Note">
          <textarea className={inputClass} required minLength={2} maxLength={2000} rows={3} value={form.content}
            onChange={(e) => setForm({ ...form, content: e.target.value })}
            placeholder="Small DevOps teams of 2-10 people. Never enterprise suites." />
        </Field>
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Importance">
            <select className={inputClass} value={form.importance}
              onChange={(e) => setForm({ ...form, importance: Number(e.target.value) })}>
              {[5, 4, 3, 2, 1].map((n) => <option key={n} value={n}>{n}{n === 5 ? " (highest)" : n === 1 ? " (lowest)" : ""}</option>)}
            </select>
          </Field>
          <label className="mb-2 flex items-center gap-2 text-sm text-slate-300">
            <input type="checkbox" className="size-4 accent-indigo-500" checked={form.pinned}
              onChange={(e) => setForm({ ...form, pinned: e.target.checked })} />
            Pin: show in every task
          </label>
          <Button type="submit" className="ml-auto" busy={add.isPending}>Add note</Button>
        </div>
        <ErrorNote error={add.error} />
      </form>
    </Card>
  );
}

function MemoryItem({ memory, companyId, agentName, searching }: {
  memory: Memory; companyId: string; agentName: (id: string | null) => string | null; searching: boolean;
}) {
  const path = `/companies/${companyId}/memory/${memory.id}`;
  const update = useAction((body: object) => api<Memory>(path, { method: "PATCH", body }), companyId);
  const forget = useAction(() => api(path, { method: "DELETE" }), companyId);
  const source = SOURCE[memory.source];
  const by = memory.source === "agent" ? agentName(memory.agent_id) : null;
  return (
    <li className={cx("rounded-xl border bg-slate-900/50 p-4", memory.pinned ? "border-indigo-500/40" : "border-slate-800")}>
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <Badge>{humanize(memory.kind)}</Badge>
        <span title={source.hint}><Badge tone={source.tone}>{by ? `${source.label}: ${by}` : source.label}</Badge></span>
        {memory.pinned && <span className="inline-flex items-center gap-1 text-indigo-300"><Pin className="size-3" /> Pinned</span>}
        <span>importance {memory.importance}</span>
        {searching && memory.similarity != null && <span>match {Math.round(memory.similarity * 100)}%</span>}
        <span className="ml-auto">{ago(memory.created_at)}</span>
      </div>
      <h3 className="mt-2 font-medium text-slate-100">
        {stripSim(memory.title)} <SimBadge show={isSimulated(memory.title) || isSimulated(memory.content)} />
      </h3>
      {memory.content && <p className="mt-1 whitespace-pre-line text-sm text-slate-300">{stripSim(memory.content)}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span>{memory.uses ? `Used in ${plural(memory.uses, "task")}, last ${ago(memory.last_used_at)}` : "Not used by an agent yet"}</span>
        <span className="ml-auto flex items-center gap-1">
          <select aria-label="Importance" className="rounded-md border border-slate-700 bg-slate-950 px-1.5 py-1 text-xs text-slate-300"
            value={memory.importance} disabled={update.isPending}
            onChange={(e) => update.mutate({ importance: Number(e.target.value) })}>
            {[5, 4, 3, 2, 1].map((n) => <option key={n} value={n}>importance {n}</option>)}
          </select>
          <Button variant="ghost" busy={update.isPending} onClick={() => update.mutate({ pinned: !memory.pinned })}>
            {memory.pinned ? <><PinOff className="size-3.5" /> Unpin</> : <><Pin className="size-3.5" /> Pin</>}
          </Button>
          <Button variant="ghost" busy={forget.isPending}
            onClick={() => { if (confirm(`Forget "${stripSim(memory.title)}"? Agents will no longer see it.`)) forget.mutate(undefined); }}>
            <Trash2 className="size-3.5" /> Forget
          </Button>
        </span>
      </div>
      <ErrorNote error={update.error ?? forget.error} />
    </li>
  );
}

export default function MemoryPage() {
  const id = useCompanyId();
  const [typed, setTyped] = useState("");
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<MemoryKind | "">("");
  const memories = useMemories(id, query, kind);
  const agents = useAgents(id);
  const agentName = (agentId: string | null) => agents.data?.find((a) => a.id === agentId)?.name ?? null;
  const list = memories.data ?? [];

  return (
    <div className="grid gap-6 xl:grid-cols-5">
      <div className="space-y-4 xl:col-span-3">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(typed); }}>
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-500" />
            <input className={cx(inputClass, "pl-9")} value={typed} maxLength={500} onChange={(e) => setTyped(e.target.value)}
              placeholder="Search the way an agent would, e.g. pricing for small teams" />
          </div>
          <Button type="submit" variant="secondary">Search</Button>
          {query && <Button type="button" variant="ghost" onClick={() => { setTyped(""); setQuery(""); }}>Clear</Button>}
        </form>
        <div className="flex flex-wrap gap-1.5">
          {KINDS.map(([key, label]) => (
            <button key={key || "all"} onClick={() => setKind(key)}
              className={cx("rounded-full px-3 py-1 text-xs ring-1 ring-inset transition",
                kind === key ? "bg-indigo-500/20 text-indigo-200 ring-indigo-500/40" : "text-slate-400 ring-slate-700 hover:text-slate-200")}>
              {label}
            </button>
          ))}
        </div>
        <ErrorNote error={memories.error} />
        {memories.isLoading ? <Spinner /> : list.length ? (
          <>
            <p className="text-xs text-slate-500">
              {query ? `${plural(list.length, "match", "matches")}, closest first` : `${plural(list.length, "memory", "memories")}, pinned first, then newest`}
            </p>
            <ul className="space-y-3">
              {list.map((m) => <MemoryItem key={m.id} memory={m} companyId={id} agentName={agentName} searching={!!query} />)}
            </ul>
          </>
        ) : query ? (
          <Empty title="Nothing close enough">Try other words. The default search matches words, not meanings.</Empty>
        ) : (
          <Empty title="Nothing remembered yet">
            Decisions, outcomes, your feedback on approvals and the lessons agents draw from reviews are kept here as the
            company works. Add a note to tell your agents something now.
          </Empty>
        )}
      </div>
      <div className="space-y-4 xl:col-span-2">
        <AddNote companyId={id} />
        <Card title="How memory works">
          <div className="space-y-2 text-sm text-slate-400">
            <div className="flex gap-2"><Brain className="mt-0.5 size-4 shrink-0 text-indigo-300" />
              <p>Before each task, an agent with the <span className="text-slate-200">Read memory</span> tool is shown
                the memories most relevant to it (and every pinned one), each marked with who wrote it.</p></div>
            <p>Every decision is remembered as it is made. Your note on an approval becomes your feedback, and a
              rejection is remembered even without a note. Agents with <span className="text-slate-200">Write memory</span> add
              lessons at the end of a review.</p>
            <p>Memory belongs to this company only. Forgetting removes the memory, not the decision or approval it came from.</p>
          </div>
        </Card>
      </div>
    </div>
  );
}
