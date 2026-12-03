import { useCompanies, usePendingApprovals } from "../lib/queries";
import { Empty, ErrorNote, PageHeader, Spinner } from "../components/ui";
import ApprovalCard from "../components/ApprovalCard";

export default function Approvals() {
  const approvals = usePendingApprovals();
  const companies = useCompanies();
  const names = Object.fromEntries((companies.data ?? []).map((c) => [c.id, c.name]));
  return (
    <div>
      <PageHeader title="Approvals"
        subtitle="Agents act on their own within their limits. Anything beyond them (more budget, a failed task, research that found nothing strong enough) waits for you here." />
      <ErrorNote error={approvals.error} />
      {approvals.isLoading ? <Spinner /> : approvals.data?.length ? (
        <div className="space-y-3">
          {approvals.data.map((a) => <ApprovalCard key={a.id} approval={a} companyName={names[a.company_id]} />)}
        </div>
      ) : (
        <Empty title="Nothing waiting for you">Your companies are working within their limits.</Empty>
      )}
    </div>
  );
}
