import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import type {
  Agent,
  Approval,
  AuditEvent,
  Build,
  Company,
  CompanyOverview,
  ContentDraft,
  CompanySummary,
  Decision,
  Department,
  FinanceReport,
  GitHubIntegration,
  GlobalOverview,
  Launch,
  LaunchMetrics,
  Memory,
  MemoryKind,
  Message,
  Opportunity,
  Product,
  RevenueReport,
  Signup,
  Source,
  StripeIntegration,
  SystemStatus,
  Task,
  Tool,
} from "./types";

export const keys = {
  companies: ["companies"] as const,
  company: (id: string) => ["company", id] as const,
  approvals: ["approvals"] as const,
  global: ["global"] as const,
  system: ["system"] as const,
  github: ["integrations", "github"] as const,
  stripe: ["integrations", "stripe"] as const,
};

export const useCompanies = () => useQuery({ queryKey: keys.companies, queryFn: () => api<CompanySummary[]>("/companies") });
export const useGlobalOverview = () =>
  useQuery({ queryKey: keys.global, queryFn: () => api<GlobalOverview>("/system/overview"), refetchInterval: 10000 });
export const useSystemStatus = () =>
  useQuery({ queryKey: keys.system, queryFn: () => api<SystemStatus>("/system/status"), refetchInterval: 15000 });
export const useGitHub = () =>
  useQuery({ queryKey: keys.github, queryFn: () => api<GitHubIntegration>("/integrations/github") });
export const useStripe = () =>
  useQuery({ queryKey: keys.stripe, queryFn: () => api<StripeIntegration>("/integrations/stripe") });
export const usePendingApprovals = () =>
  useQuery({ queryKey: keys.approvals, queryFn: () => api<Approval[]>("/approvals"), refetchInterval: 10000 });

function companyQuery<T>(id: string, path: string, options: { refetchInterval?: number } = {}) {
  return {
    queryKey: [...keys.company(id), path],
    queryFn: () => api<T>(`/companies/${id}${path}`),
    ...options,
  };
}

export const useCompany = (id: string) => useQuery(companyQuery<Company>(id, ""));
export const useCompanyOverview = (id: string) => useQuery(companyQuery<CompanyOverview>(id, "/overview"));
export const useAgents = (id: string) => useQuery(companyQuery<Agent[]>(id, "/agents"));
export const useDepartments = (id: string) => useQuery(companyQuery<Department[]>(id, "/departments"));
export const useTasks = (id: string) => useQuery(companyQuery<Task[]>(id, "/tasks"));
export const useOpportunities = (id: string) => useQuery(companyQuery<Opportunity[]>(id, "/opportunities"));
export const useSources = (id: string) => useQuery(companyQuery<Source[]>(id, "/sources"));
export const useDecisions = (id: string) => useQuery(companyQuery<Decision[]>(id, "/decisions"));
export const useProducts = (id: string) => useQuery(companyQuery<Product[]>(id, "/products"));
export const useBuilds = (id: string) =>
  useQuery({
    ...companyQuery<Build[]>(id, "/builds"),
    refetchInterval: (q) => (q.state.data?.some((b) => b.status === "planning" || b.status === "in_progress") ? 5000 : false),
  });
const LAUNCH_ACTIVE = ["planning", "awaiting_approval", "publishing", "revising"];
export const useLaunches = (id: string) =>
  useQuery({
    ...companyQuery<Launch[]>(id, "/launches"),
    refetchInterval: (q) => (q.state.data?.some((l) => LAUNCH_ACTIVE.includes(l.status)) ? 4000 : 30000),
  });
export const useLaunchMetrics = (id: string, launchId: string, days = 30) =>
  useQuery({ ...companyQuery<LaunchMetrics>(id, `/launches/${launchId}/metrics?days=${days}`), refetchInterval: 30000 });
export const useSignups = (id: string, launchId: string) =>
  useQuery({ ...companyQuery<Signup[]>(id, `/launches/${launchId}/signups`), refetchInterval: 30000 });
export const useDrafts = (id: string, launchId: string, poll: boolean) =>
  useQuery({ ...companyQuery<ContentDraft[]>(id, `/launches/${launchId}/drafts`), refetchInterval: poll ? 4000 : false });
export const useRevenue = (id: string) =>
  useQuery({
    ...companyQuery<RevenueReport>(id, "/revenue"),
    refetchInterval: (q) => (q.state.data?.offers.some((o) => o.status === "creating") ? 4000 : 30000),
  });
export const useTools = (id: string) => useQuery(companyQuery<Tool[]>(id, "/tools"));
export function useMemories(id: string, q: string, kind: MemoryKind | "") {
  // Fully percent-encoded (not URLSearchParams' "+"): serverless mode's cache only allows a few characters in a path.
  const encoded = encodeURIComponent(q.trim()).replace(/[!'()*]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
  const params = [encoded && `q=${encoded}`, kind && `kind=${kind}`].filter(Boolean);
  return useQuery(companyQuery<Memory[]>(id, `/memory${params.length ? `?${params.join("&")}` : ""}`));
}
export const useCompanyApprovals = (id: string) => useQuery(companyQuery<Approval[]>(id, "/approvals"));
export const useFinance = (id: string) => useQuery(companyQuery<FinanceReport>(id, "/finance"));
export const useMessages = (id: string) => useQuery(companyQuery<Message[]>(id, "/messages"));
export const useAudit = (id: string) => useQuery(companyQuery<AuditEvent[]>(id, "/audit"));

/** A mutation that refreshes everything that might have changed afterwards. */
export function useAction<TVars, TResult = unknown>(fn: (vars: TVars) => Promise<TResult>, companyId?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.companies });
      void qc.invalidateQueries({ queryKey: keys.approvals });
      void qc.invalidateQueries({ queryKey: keys.global });
      if (companyId) void qc.invalidateQueries({ queryKey: keys.company(companyId) });
      else void qc.invalidateQueries({ queryKey: ["company"] });
    },
  });
}
