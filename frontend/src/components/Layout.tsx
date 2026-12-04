import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { Bot, Building2, CheckCircle2, LayoutDashboard, LogOut, Menu, Plug, Plus, Server, X } from "lucide-react";
import { useAuth } from "../lib/auth";
import { useCompanies, usePendingApprovals, useSystemStatus } from "../lib/queries";
import { Badge, cx } from "./ui";
import CreateCompanyDialog from "./CreateCompanyDialog";
import SyncStatus from "./SyncStatus";
import { SERVERLESS } from "../lib/supabase";

const STATUS_DOT: Record<string, string> = {
  running: "bg-emerald-400",
  paused: "bg-amber-400",
  idle: "bg-slate-500",
};

function NavItem({ to, icon: Icon, label, end, badge }: {
  to: string;
  icon: typeof Bot;
  label: string;
  end?: boolean;
  badge?: number;
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cx(
          "flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm transition",
          isActive ? "bg-slate-800 text-slate-50" : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200",
        )
      }
    >
      <Icon className="size-4 shrink-0" />
      <span className="flex-1 truncate">{label}</span>
      {!!badge && <span className="rounded-full bg-amber-500/20 px-1.5 text-[11px] font-semibold text-amber-300">{badge}</span>}
    </NavLink>
  );
}

export default function Layout() {
  const { signOut } = useAuth();
  const companies = useCompanies();
  const approvals = usePendingApprovals();
  const system = useSystemStatus();
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState(false);
  const location = useLocation();
  const [lastPath, setLastPath] = useState(location.pathname);
  if (lastPath !== location.pathname) {
    setLastPath(location.pathname);
    setOpen(false);
  }

  const sidebar = (
    <nav className="flex h-full flex-col gap-6 p-3">
      <div className="flex items-center gap-2 px-2 pt-1">
        <div className="flex size-7 items-center justify-center rounded-lg bg-indigo-600/25 ring-1 ring-indigo-500/40">
          <Bot className="size-4 text-indigo-300" />
        </div>
        <div className="leading-tight">
          <div className="text-sm font-semibold text-slate-50">ACOS</div>
          <div className="text-[11px] text-slate-500">v0.5.0</div>
        </div>
      </div>
      <div className="space-y-0.5">
        <NavItem to="/" end icon={LayoutDashboard} label="Overview" />
        <NavItem to="/approvals" icon={CheckCircle2} label="Approvals" badge={approvals.data?.length} />
        <NavItem to="/integrations" icon={Plug} label="Integrations" />
        <NavItem to="/system" icon={Server} label="System" />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mb-1.5 flex items-center justify-between px-2.5">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Companies</span>
          <button onClick={() => setCreating(true)} className="rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            aria-label="New company" title="New company">
            <Plus className="size-4" />
          </button>
        </div>
        <div className="space-y-0.5">
          {companies.data?.map((c) => (
            <NavLink key={c.id} to={`/companies/${c.id}`}
              className={({ isActive }) =>
                cx("flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm transition",
                  isActive ? "bg-slate-800 text-slate-50" : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200")}>
              <Building2 className="size-4 shrink-0" />
              <span className="flex-1 truncate">{c.name}</span>
              <span className={cx("size-2 rounded-full", STATUS_DOT[c.status])} title={c.status} />
            </NavLink>
          ))}
          {companies.data?.length === 0 && <p className="px-2.5 text-xs text-slate-500">No companies yet.</p>}
        </div>
      </div>
      {SERVERLESS && <SyncStatus />}
      <button onClick={signOut} className="flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm text-slate-400 hover:bg-slate-800/60 hover:text-slate-200">
        <LogOut className="size-4" /> Sign out
      </button>
    </nav>
  );

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 border-r border-slate-800 bg-slate-950 lg:block">{sidebar}</aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-slate-800 bg-slate-950">{sidebar}</aside>
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="sticky top-0 z-30 flex items-center gap-3 border-b border-slate-800 bg-slate-950/90 px-4 py-2.5 backdrop-blur lg:hidden">
          <button onClick={() => setOpen(!open)} aria-label="Menu" className="rounded p-1 text-slate-300 hover:bg-slate-800">
            {open ? <X className="size-5" /> : <Menu className="size-5" />}
          </button>
          <span className="text-sm font-semibold text-slate-100">ACOS</span>
        </div>
        {system.data?.simulation_mode && (
          <div className="border-b border-fuchsia-500/20 bg-fuchsia-500/10 px-4 py-2 text-xs text-fuchsia-200 sm:px-8">
            <Badge tone="simulated">Simulation mode</Badge>{" "}
            No AI provider is configured, so agents produce clearly labelled simulated output at no cost. Research sources are
            still fetched live. Configure a provider to run on real models (see the README).
          </div>
        )}
        <main className="mx-auto max-w-7xl px-4 py-6 sm:px-8">
          <Outlet context={{ openCreate: () => setCreating(true) }} />
        </main>
      </div>
      {creating && <CreateCompanyDialog onClose={() => setCreating(false)} />}
    </div>
  );
}
