import { useState } from "react";
import { Link } from "react-router";
import { Eye, GitPullRequest } from "lucide-react";
import { api } from "../lib/api";
import { useAction } from "../lib/queries";
import type { Approval } from "../lib/types";
import { humanize, isSimulated, stripSim, when } from "../lib/format";
import { Badge, Button, ErrorNote, SimBadge, inputClass } from "./ui";

export default function ApprovalCard({ approval, companyName }: { approval: Approval; companyName?: string }) {
  const isBudget = approval.action_type === "budget_increase";
  const isMerge = approval.action_type === "merge_pull_request";
  const isPublish = approval.action_type === "publish_site";
  const sendsBack = isMerge || isPublish;
  const payload = approval.action_payload;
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
        <Badge tone={isBudget || sendsBack ? "pending" : "failed"}>{humanize(approval.action_type)}</Badge>
        <Badge>{approval.status}</Badge>
        <SimBadge show={isSimulated(approval.description)} />
        {companyName && (
          <Link to={`/companies/${approval.company_id}`} className="text-xs text-indigo-300 hover:text-indigo-200">{companyName}</Link>
        )}
        <span className="ml-auto text-[11px] text-slate-500">{when(approval.created_at)}</span>
      </div>
      <h3 className="mt-2 font-medium text-slate-100">{stripSim(approval.title)}</h3>
      <p className="mt-1 whitespace-pre-line text-sm text-slate-400">{stripSim(approval.description)}</p>
      {isMerge && payload.url && (
        <a href={payload.url} target="_blank" rel="noreferrer" className="mt-2 inline-flex items-center gap-1 text-sm text-indigo-300 hover:text-indigo-200">
          <GitPullRequest className="size-4" /> Review PR #{payload.number} on GitHub{payload.repo && <span className="font-mono text-xs text-slate-500">({payload.repo})</span>}
        </a>
      )}
      {isPublish && (
        <Link to={`/companies/${approval.company_id}/launch`} className="mt-2 inline-flex items-center gap-1 text-sm text-indigo-300 hover:text-indigo-200">
          <Eye className="size-4" /> Preview the landing page
        </Link>
      )}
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
            <span className="text-xs text-slate-400">{isMerge ? "Note (sent to the engineer if you request changes)" : isPublish ? "Note (what to change, if you request changes)" : "Note (optional)"}</span>
            <input className={inputClass} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
          </label>
          <Button onClick={() => decide.mutate(true)} busy={decide.isPending && decide.variables === true}>{isMerge ? "Approve and merge" : isPublish ? "Approve and publish" : "Approve"}</Button>
          <Button variant="secondary" onClick={() => decide.mutate(false)} busy={decide.isPending && decide.variables === false}
            title={isMerge ? "Send it back to the engineer with your note" : isPublish ? "Have the page rewritten with your note" : undefined}>
            {sendsBack ? "Request changes" : "Reject"}
          </Button>
        </div>
      )}
      <div className="mt-2"><ErrorNote error={decide.error} /></div>
    </article>
  );
}
