import { useAudit } from "../../lib/queries";
import { Card, Empty, ErrorNote, Spinner } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";
import ActivityFeed, { EventRow } from "../../components/ActivityFeed";

export default function Activity() {
  const id = useCompanyId();
  const audit = useAudit(id);
  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <Card title="Live">
        <ActivityFeed companyId={id} limit={40} />
      </Card>
      <Card title="Audit log">
        <p className="mb-2 text-xs text-slate-500">Append-only: the database rejects any change or deletion of entries.</p>
        <ErrorNote error={audit.error} />
        {audit.isLoading ? <Spinner /> : audit.data?.length ? (
          <ul className="divide-y divide-slate-800/80">{audit.data.map((e) => <EventRow key={e.id} event={e} />)}</ul>
        ) : <Empty title="No entries" />}
      </Card>
    </div>
  );
}
