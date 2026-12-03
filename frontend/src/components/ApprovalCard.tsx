import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { useAction } from "../lib/queries";
import type { Approval } from "../lib/types";
import { humanize, isSimulated, stripSim, when } from "../lib/format";
import { Badge, Button, ErrorNote, SimBadge, inputClass } from "./ui";

export default function ApprovalCard({ approval, companyName }: { approval: Approval; companyName?: string }) {
  const isBudget = approval.action_type === "budget_increase";
  const [amount, setAmount] = useState(approval.action_payload.proposed_increase ?? "");
  const [note, setNote] = useState("");
  const decide = useAction((approve: boolean) =>
    api<Approval>(`/approvals/${approval.id}/${approve ? "approve" : "reject"}`, {
      method: "POST",
      body: { note: note || null, amount: approve && isBudget && amount ? amount : null },
    }),
  );
  const pending = approval.status === "pending";

  return (
    <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={isBudget ? "pending" : "failed"}>{humanize(approval.action_type)}</Badge>
        <Badge>{approval.status}</Badge>
        <SimBadge show={isSimulated(approval.description)} />
        {companyName && (
          <Link to={`/companies/${approval.company_id}`} className="text-xs text-indigo-300 hover:text-indigo-200">{companyName}</Link>
        )}
        <span className="ml-auto text-[11px] text-slate-500">{when(approval.created_at)}</span>
      </div>
      <h3 className="mt-2 font-medium text-slate-100">{stripSim(approval.title)}</h3>
      <p className="mt-1 whitespace-pre-line text-sm text-slate-400">{stripSim(approval.description)}</p>
      {approval.resolution_note && <p className="mt-2 text-sm text-slate-400">Note: {approval.resolution_note}</p>}
      {pending && (
        <div className="mt-4 flex flex-wrap items-end gap-2">
          {isBudget && (
            <label className="w-32">
              <span className="text-xs text-slate-400">Increase (GBP)</span>
              <input className={inputClass} type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </label>
          )}
          <label className="min-w-40 flex-1">
            <span className="text-xs text-slate-400">Note (optional)</span>
            <input className={inputClass} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
          </label>
          <Button onClick={() => decide.mutate(true)} busy={decide.isPending && decide.variables === true}>Approve</Button>
          <Button variant="secondary" onClick={() => decide.mutate(false)} busy={decide.isPending && decide.variables === false}>
            Reject
          </Button>
        </div>
      )}
      <div className="mt-2"><ErrorNote error={decide.error} /></div>
    </article>
  );
}
