import { ExternalLink } from "lucide-react";
import { Link } from "react-router";
import type { Decision } from "../lib/types";
import { humanize, isSimulated, stripSim, when } from "../lib/format";
import { Badge, SimBadge } from "./ui";

export default function DecisionCard({ decision, companyName, compact }: {
  decision: Decision;
  companyName?: string;
  compact?: boolean;
}) {
  const simulated = isSimulated(decision.title) || isSimulated(decision.rationale);
  return (
    <article className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="queued">{humanize(decision.decision_type)}</Badge>
        {decision.risk_level !== "low" && <Badge tone="pending">{decision.risk_level} risk</Badge>}
        <SimBadge show={simulated} />
        {companyName && (
          <Link to={`/companies/${decision.company_id}/decisions`} className="text-xs text-indigo-300 hover:text-indigo-200">
            {companyName}
          </Link>
        )}
        <span className="ml-auto text-[11px] text-slate-500">{when(decision.created_at)}</span>
      </div>
      <h3 className="mt-2 text-sm font-medium text-slate-100">{stripSim(decision.title)}</h3>
      <p className={compact ? "mt-1 line-clamp-2 text-sm text-slate-400" : "mt-1 whitespace-pre-line text-sm text-slate-400"}>
        {stripSim(decision.rationale)}
      </p>
      {!compact && decision.evidence.length > 0 && (
        <div className="mt-3">
          <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Evidence</div>
          <ul className="mt-1 space-y-1">
            {decision.evidence.map((e) => (
              <li key={e.source_id + e.ref} className="text-sm">
                <a href={e.url} target="_blank" rel="noreferrer noopener"
                  className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
                  [{e.ref}] {e.title} <ExternalLink className="size-3" />
                </a>
                <span className="ml-2 text-xs text-slate-500">{e.provider}</span>
                {e.supports && <p className="text-xs text-slate-400">{stripSim(e.supports)}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}
