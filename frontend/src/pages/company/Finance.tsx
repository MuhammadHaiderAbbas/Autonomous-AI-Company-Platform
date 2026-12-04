import { Link } from "react-router";
import { useFinance } from "../../lib/queries";
import { ago, compact, money } from "../../lib/format";
import { Badge, Card, ErrorNote, Meter, Spinner, Stat } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

export default function Finance() {
  const id = useCompanyId();
  const finance = useFinance(id);
  if (finance.isLoading) return <Spinner />;
  const f = finance.data;
  if (!f) return <ErrorNote error={finance.error} />;
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="AI budget" value={money(f.budget)} />
        <Stat label="Actual spend" value={money(f.actual_spend)} hint="Recorded per model call" />
        <Stat label="Remaining" value={money(f.remaining)} tone={Number(f.remaining) <= 0 ? "bad" : "good"}
          hint={Number(f.remaining) <= 0 ? "Exhausted" : "Available"} />
        <Stat label="Revenue" value={money(f.revenue.live.net, f.currency)}
          hint={<Link to={`/companies/${id}/revenue`} className="underline">{Number(f.revenue.test.payments) > 0
            ? `${money(f.revenue.test.net, f.currency)} in test mode, not counted` : "Read from Stripe"}</Link>} />
      </div>
      <div><Meter value={Number(f.actual_spend)} max={Number(f.budget)} /></div>
      <p className="text-sm text-slate-400">{f.note}</p>

      <Card title="Spend by agent and model">
        {f.by_agent_model.length === 0 ? <p className="text-sm text-slate-500">No model calls yet.</p> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-[11px] uppercase tracking-wider text-slate-500">
                <tr><th className="py-1.5 pr-3">Agent</th><th className="pr-3">Model</th><th className="pr-3 text-right">Calls</th>
                  <th className="pr-3 text-right">Tokens in / out</th><th className="text-right">Cost</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {f.by_agent_model.map((r) => (
                  <tr key={`${r.agent}-${r.provider}-${r.model}`}>
                    <td className="py-1.5 pr-3 text-slate-200">{r.agent ?? "—"}</td>
                    <td className="pr-3 font-mono text-xs text-slate-300">{r.provider}:{r.model}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-300">{r.calls}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-300">{compact(r.input_tokens)} / {compact(r.output_tokens)}</td>
                    <td className="text-right tabular-nums text-slate-100">{money(r.cost, f.currency, 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Recent model calls">
        {f.recent_calls.length === 0 ? <p className="text-sm text-slate-500">No model calls yet.</p> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-[11px] uppercase tracking-wider text-slate-500">
                <tr><th className="py-1.5 pr-3">Purpose</th><th className="pr-3">Model</th><th className="pr-3 text-right">Tokens</th>
                  <th className="pr-3 text-right">Latency</th><th className="pr-3 text-right">Cost</th><th className="pr-3">Result</th><th>When</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {f.recent_calls.map((c) => (
                  <tr key={c.id}>
                    <td className="py-1.5 pr-3 font-mono text-xs text-slate-200">{c.purpose}</td>
                    <td className="pr-3 font-mono text-xs text-slate-300">{c.provider}:{c.model}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-300">{compact(c.input_tokens + c.output_tokens)}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-400">{(c.latency_ms / 1000).toFixed(1)}s</td>
                    <td className="pr-3 text-right tabular-nums text-slate-100">{money(c.cost, f.currency, 4)}</td>
                    <td className="pr-3">{c.success ? <Badge tone="succeeded">ok</Badge> : <span title={c.error ?? ""}><Badge tone="failed">error</Badge></span>}</td>
                    <td className="whitespace-nowrap text-xs text-slate-500">{ago(c.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
