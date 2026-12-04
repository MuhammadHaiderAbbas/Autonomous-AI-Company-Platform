import { useState } from "react";
import { Link } from "react-router";
import { CreditCard, ExternalLink, RefreshCw, Sparkles, Square } from "lucide-react";
import { api } from "../../lib/api";
import { useCompanyEvents } from "../../lib/events";
import { useAction, useCompanyApprovals, useLaunches, useProducts, useRevenue } from "../../lib/queries";
import { ago, money, plural, stripSim, when, isSimulated } from "../../lib/format";
import type { Launch, Offer, RevenueReport, Task } from "../../lib/types";
import ApprovalCard from "../../components/ApprovalCard";
import { Badge, Button, Card, Empty, ErrorNote, Field, List, PageHeader, SimBadge, Spinner, Stat, inputClass } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";

const STATUS: Record<Offer["status"], { label: string; tone: string }> = {
  awaiting_approval: { label: "Waiting for your approval", tone: "pending" },
  creating: { label: "Creating in Stripe", tone: "queued" },
  live: { label: "On sale", tone: "running" },
  stopped: { label: "Stopped", tone: "default" },
  replaced: { label: "Replaced", tone: "default" },
  rejected: { label: "Rejected", tone: "rejected" },
};

type SyncResult = { skipped?: boolean; new_payments?: number; adjustments_changed?: number };

function syncSummary(result: SyncResult): string {
  if (result.skipped) return "Read from Stripe moments ago";
  const changes = result.adjustments_changed ?? 0;
  return `Read from Stripe just now: ${plural(result.new_payments ?? 0, "new payment")}`
    + (changes ? `, ${plural(changes, "refund or dispute update")}` : "");
}

const PAYMENT_TONE: Record<string, string> = { paid: "succeeded", refunded: "rejected", "partly refunded": "pending", disputed: "failed" };

export default function Revenue() {
  const id = useCompanyId();
  const revenue = useRevenue(id);
  useCompanyEvents(id, 1); // refresh offers, approvals and payments as agents and the Stripe sync record them
  const sync = useAction(() => api<SyncResult>(`/companies/${id}/revenue/sync`, { method: "POST" }), id);
  if (revenue.isLoading) return <Spinner />;
  const r = revenue.data;
  if (!r) return <ErrorNote error={revenue.error} />;
  const selling = r.offers.some((o) => o.payment_link_url);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Revenue"
        subtitle={r.note}
        actions={selling && (
          <div className="flex items-center gap-3">
            <span className="text-xs text-slate-500" role="status">
              {sync.data ? syncSummary(sync.data) : `Read from Stripe ${ago(r.last_synced_at)}`}
            </span>
            <Button variant="secondary" busy={sync.isPending} onClick={() => sync.mutate(undefined)}>
              <RefreshCw className="size-4" /> Read now
            </Button>
          </div>
        )}
      />
      <ErrorNote error={sync.error} />
      {r.sync_errors.map((e) => (
        <p key={e} className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">
          Reading from Stripe failed: {e}
        </p>
      ))}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Revenue" value={money(r.live.net, r.currency)} tone={Number(r.live.net) > 0 ? "good" : "default"}
          hint={`Live mode, after ${money(Number(r.live.refunded) + Number(r.live.disputed), r.currency)} refunds and disputes`} />
        <Stat label="Payments" value={r.live.payments} hint={`${money(r.live.gross, r.currency)} gross`} />
        <Stat label="Test mode" value={money(r.test.net, r.currency)} hint={`${plural(r.test.payments, "test payment")}, never counted`} />
        <Stat label="Stripe" value={r.stripe.connected ? (r.stripe.mode === "live" ? "Live" : "Test") : "—"}
          tone={r.stripe.connected ? "default" : "warn"}
          hint={r.stripe.connected ? r.stripe.account_name : <Link to="/integrations" className="underline">Connect Stripe</Link>} />
      </div>

      <SellPanel report={r} />

      {r.offers.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-slate-100">Offers</h2>
          {r.offers.map((o) => <OfferCard key={o.id} offer={o} />)}
        </section>
      )}

      <Card title="Payments read from Stripe">
        {r.recent_payments.length === 0 ? (
          <p className="text-sm text-slate-500">No payments yet. They appear here after Stripe reports a completed, paid checkout.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-[11px] uppercase tracking-wider text-slate-500">
                <tr><th className="py-1.5 pr-3">Paid</th><th className="pr-3">Offer</th><th className="pr-3 text-right">Amount</th>
                  <th className="pr-3 text-right">Refunded</th><th className="pr-3 text-right">Disputed</th><th className="pr-3">Status</th><th>Mode</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {r.recent_payments.map((p) => (
                  <tr key={p.id}>
                    <td className="whitespace-nowrap py-1.5 pr-3 text-slate-300">{when(p.paid_at)}</td>
                    <td className="pr-3 text-slate-200">{stripSim(r.offers.find((o) => o.id === p.offer_id)?.name ?? "—")}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-100">{money(p.amount, p.currency)}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-400">{Number(p.refunded) ? money(p.refunded, p.currency) : "—"}</td>
                    <td className="pr-3 text-right tabular-nums text-slate-400">{Number(p.disputed) ? money(p.disputed, p.currency) : "—"}</td>
                    <td className="pr-3"><Badge tone={PAYMENT_TONE[p.status]}>{p.status}</Badge></td>
                    <td>{p.livemode ? <Badge tone="running">live</Badge> : <Badge tone="queued">test</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-3 text-xs text-slate-500">Buyers' names and email addresses stay in your Stripe account; ACOS keeps only amounts and dates.</p>
      </Card>
    </div>
  );
}

function SellPanel({ report }: { report: RevenueReport }) {
  const id = useCompanyId();
  const launches = useLaunches(id);
  const products = useProducts(id);
  const live = (launches.data ?? []).filter((l) => l.published_at && l.status !== "cancelled");
  if (!report.stripe.connected) {
    return (
      <Empty title="Connect Stripe to sell">
        Add a restricted key on the <Link to="/integrations" className="text-indigo-300 underline">Integrations</Link> page
        (start with a test key). Then the Finance Director can propose an offer for a live landing page.
      </Empty>
    );
  }
  if (launches.isLoading) return null;
  if (live.length === 0) {
    return (
      <Empty title="No live landing page yet">
        Offers are sold on a product's landing page. Launch one from the <Link to={`/companies/${id}/launch`} className="text-indigo-300 underline">Launch</Link> page first.
      </Empty>
    );
  }
  return (
    <Card title={<span className="flex items-center gap-2"><CreditCard className="size-4" /> Sell on a landing page</span>}>
      <div className="space-y-4">
        <p className="text-sm text-slate-400">
          The Finance Director proposes one offer (what the buyer gets and a one-time price, at most{" "}
          {money(report.max_offer_price, report.currency, 0)}; change this in <Link to={`/companies/${id}/settings`} className="underline">Settings</Link>).
          Nothing is sold until you approve it, and you can change the price when you do.
        </p>
        {live.map((l) => (
          <ProposeForm key={l.id} launch={l} report={report}
            productName={products.data?.find((p) => p.id === l.product_id)?.name ?? "the product"} />
        ))}
      </div>
    </Card>
  );
}

function ProposeForm({ launch, report, productName }: { launch: Launch; report: RevenueReport; productName: string }) {
  const id = useCompanyId();
  const [instructions, setInstructions] = useState("");
  // How many offers this page had when the owner asked: the proposal is "being worked on" until a new one appears.
  const [askedWith, setAskedWith] = useState<number | null>(null);
  const propose = useAction((body: { launch_id: string; instructions: string }) =>
    api<Task>(`/companies/${id}/offers`, { method: "POST", body }), id);
  const offers = report.offers.filter((o) => o.launch_id === launch.id);
  const pending = offers.find((o) => o.status === "awaiting_approval" || o.status === "creating");
  const onSale = offers.find((o) => o.status === "live");
  const working = propose.isSuccess && askedWith !== null && offers.length <= askedWith;
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium text-slate-100">{productName}</span>
        {launch.site_url && (
          <a href={launch.site_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-indigo-300 hover:text-indigo-200">
            {launch.site_url} <ExternalLink className="size-3" />
          </a>
        )}
        {onSale && <Badge tone="running">On sale: {money(onSale.price, onSale.currency)}</Badge>}
      </div>
      {pending ? (
        <p className="mt-2 text-sm text-slate-400">An offer for this page is {pending.status === "creating" ? "being created in Stripe" : "waiting for your approval below"}.</p>
      ) : working ? (
        <p className="mt-2 text-sm text-slate-400">The Finance Director is working on a proposal. It will appear below for your approval.</p>
      ) : (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); setAskedWith(offers.length); propose.mutate({ launch_id: launch.id, instructions }); }}>
          <div className="min-w-64 flex-1">
            <Field label="Instructions for the Finance Director (optional)">
              <input className={inputClass} maxLength={2000} value={instructions} placeholder="e.g. a founding-supporter offer under £20"
                onChange={(e) => setInstructions(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" busy={propose.isPending}><Sparkles className="size-4" /> {onSale ? "Propose a new offer" : "Propose an offer"}</Button>
        </form>
      )}
      <div className="mt-2"><ErrorNote error={propose.error} /></div>
    </div>
  );
}

function OfferCard({ offer }: { offer: Offer }) {
  const id = useCompanyId();
  const approvals = useCompanyApprovals(id);
  const [confirming, setConfirming] = useState(false);
  const stop = useAction(() => api<Offer>(`/companies/${id}/offers/${offer.id}/stop`, { method: "POST" }), id);
  const approval = offer.approval_id ? approvals.data?.find((a) => a.id === offer.approval_id) : undefined;
  const status = STATUS[offer.status];
  const p = offer.proposal;
  return (
    <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={status.tone}>{status.label}</Badge>
        {offer.livemode !== null && (offer.livemode ? <Badge tone="running">live mode</Badge> : <Badge tone="queued">test mode</Badge>)}
        <SimBadge show={offer.simulated || isSimulated(offer.name)} />
        <span className="ml-auto text-[11px] text-slate-500">
          {offer.live_at ? `on sale since ${when(offer.live_at)}` : `proposed ${when(offer.created_at)}`}
          {offer.stopped_at && ` · ended ${when(offer.stopped_at)}`}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-baseline justify-between gap-3">
        <h3 className="font-medium text-slate-100">{stripSim(offer.name)}</h3>
        <span className="text-lg font-semibold tabular-nums text-slate-50">{money(offer.price, offer.currency)}</span>
      </div>
      <p className="mt-1 whitespace-pre-line text-sm text-slate-400">{stripSim(offer.description)}</p>
      <p className="mt-1 text-xs text-slate-500">Button: “{offer.button_label}”{p.capped && ` · proposed at ${money(p.proposed_price ?? "0", offer.currency)}, capped at your maximum`}</p>

      {(offer.payments > 0 || offer.payment_link_url) && (
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
          <span className="text-slate-300">{plural(offer.payments, "payment")} · {money(offer.gross, offer.currency)} gross</span>
          {offer.payment_link_url && offer.status === "live" && (
            <a href={offer.payment_link_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
              Stripe checkout <ExternalLink className="size-3" />
            </a>
          )}
          {offer.sync_error && <span className="text-amber-300">Last read failed: {offer.sync_error}</span>}
        </div>
      )}

      {p.rationale && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-slate-300">Why this offer{p.proposed_by && ` (${p.proposed_by})`}</summary>
          <div className="mt-2 space-y-2">
            <p className="text-slate-400">{stripSim(p.rationale)}</p>
            <div><span className="text-xs text-slate-500">Evidence</span><List items={p.evidence?.map(stripSim)} /></div>
            <div><span className="text-xs text-slate-500">Risks</span><List items={p.risks?.map(stripSim)} /></div>
            {p.feedback && <p className="text-xs text-slate-500">Your instructions: {p.feedback}</p>}
          </div>
        </details>
      )}

      {approval && approval.status === "pending" && <div className="mt-3"><ApprovalCard approval={approval} /></div>}

      {offer.status === "live" && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {confirming ? (
            <>
              <span className="text-sm text-slate-300">Switch the Payment Link off now and remove the Buy button?</span>
              <Button variant="danger" busy={stop.isPending} onClick={() => stop.mutate(undefined)}>Stop selling</Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>Keep selling</Button>
            </>
          ) : (
            <Button variant="secondary" onClick={() => setConfirming(true)}><Square className="size-4" /> Stop selling</Button>
          )}
        </div>
      )}
      <div className="mt-2"><ErrorNote error={stop.error} /></div>
    </article>
  );
}
