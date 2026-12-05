import { NavLink, Outlet, useParams } from "react-router";
import { useCompany } from "../lib/queries";
import { Badge, ErrorNote, Spinner, cx } from "./ui";
import { humanize } from "../lib/format";

const TABS = [
  ["", "Overview"],
  ["organisation", "Organisation"],
  ["tasks", "Tasks"],
  ["research", "Research"],
  ["decisions", "Decisions"],
  ["memory", "Memory"],
  ["products", "Products"],
  ["launch", "Launch"],
  ["revenue", "Revenue"],
  ["finance", "Finance"],
  ["activity", "Activity"],
  ["settings", "Settings"],
] as const;

export function useCompanyId(): string {
  const { companyId } = useParams();
  return companyId!;
}

export default function CompanyLayout() {
  const id = useCompanyId();
  const company = useCompany(id);
  if (company.isLoading) return <Spinner />;
  if (company.error) return <ErrorNote error={company.error} />;
  const c = company.data!;
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold text-slate-50">{c.name}</h1>
        <Badge>{c.status}</Badge>
        {c.pause_reason && c.status === "paused" && <Badge tone="paused">{humanize(c.pause_reason)}</Badge>}
        <span className="text-xs text-slate-500">Stage: {humanize(c.stage)}</span>
      </div>
      <div className="-mx-4 mb-6 overflow-x-auto border-b border-slate-800 px-4 sm:mx-0 sm:px-0">
        <nav className="flex gap-1">
          {TABS.map(([path, label]) => (
            <NavLink key={path} to={path ? `/companies/${id}/${path}` : `/companies/${id}`} end={!path}
              className={({ isActive }) =>
                cx("whitespace-nowrap border-b-2 px-3 py-2 text-sm transition",
                  isActive ? "border-indigo-400 text-slate-50" : "border-transparent text-slate-400 hover:text-slate-200")}>
              {label}
            </NavLink>
          ))}
        </nav>
      </div>
      <Outlet />
    </div>
  );
}
