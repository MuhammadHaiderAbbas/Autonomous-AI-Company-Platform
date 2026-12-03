import { useDecisions } from "../../lib/queries";
import { Empty, ErrorNote, Spinner } from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";
import DecisionCard from "../../components/DecisionCard";

export default function Decisions() {
  const id = useCompanyId();
  const decisions = useDecisions(id);
  if (decisions.isLoading) return <Spinner />;
  return (
    <div className="max-w-4xl">
      <ErrorNote error={decisions.error} />
      {decisions.data?.length ? (
        <ol className="relative space-y-4 border-l border-slate-800 pl-6">
          {decisions.data.map((d) => (
            <li key={d.id} className="relative">
              <span className="absolute -left-[31px] top-4 size-2.5 rounded-full bg-indigo-400 ring-4 ring-slate-950" />
              <DecisionCard decision={d} />
            </li>
          ))}
        </ol>
      ) : <Empty title="No decisions yet">Strategy, product selection and cycle reviews are recorded here with their evidence.</Empty>}
    </div>
  );
}
