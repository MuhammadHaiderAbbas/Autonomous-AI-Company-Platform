import { useSystemStatus } from "../lib/queries";
import { ago } from "../lib/format";
import { Badge, Card, ErrorNote, PageHeader, Spinner } from "../components/ui";

export default function System() {
  const status = useSystemStatus();
  if (status.isLoading) return <Spinner />;
  const s = status.data;
  return (
    <div>
      <PageHeader title="System" subtitle="Platform health, AI providers and workers." />
      <ErrorNote error={status.error} />
      {s && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Platform">
            <dl className="grid grid-cols-2 gap-y-2 text-sm">
              <dt className="text-slate-400">Database</dt><dd><Badge tone={s.database === "ok" ? "running" : "failed"}>{s.database}</Badge></dd>
              <dt className="text-slate-400">Environment</dt><dd className="text-slate-200">{s.environment}</dd>
              <dt className="text-slate-400">AI mode</dt>
              <dd>{s.simulation_mode ? <Badge tone="simulated">Simulation</Badge> : <Badge tone="running">Live models</Badge>}</dd>
              <dt className="text-slate-400">Research sources</dt><dd className="text-slate-200">{s.research_providers.join(", ") || "none"}</dd>
            </dl>
          </Card>
          <Card title="AI providers">
            <ul className="space-y-1.5 text-sm">
              {s.providers.map((p) => (
                <li key={p.provider} className="flex items-center justify-between">
                  <span className="font-mono text-slate-200">{p.provider}</span>
                  <Badge tone={p.configured ? "running" : undefined}>{p.configured ? "configured" : "not configured"}</Badge>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Default model routes">
            <p className="mb-3 text-xs text-slate-500">Each tier tries these in order, falling back on errors. Companies and agents can override them.</p>
            {Object.entries(s.routes).map(([tier, chain]) => (
              <div key={tier} className="mb-2 text-sm">
                <span className="mr-2 text-slate-400">{tier}</span>
                {chain.map((r, i) => <span key={r} className="font-mono text-slate-200">{i > 0 && " → "}{r}</span>)}
              </div>
            ))}
          </Card>
          <Card title="Workers">
            {s.workers.length === 0 ? (
              <p className="text-sm text-amber-300">No worker has checked in. Tasks stay queued until one runs.</p>
            ) : (
              <ul className="space-y-1.5 text-sm">
                {s.workers.map((w) => (
                  <li key={w.worker_id} className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-slate-200">{w.worker_id}</span>
                    <span className="text-slate-500">seen {ago(w.last_seen)}</span>
                    <span className="ml-auto text-slate-400">{w.processed} tasks</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
