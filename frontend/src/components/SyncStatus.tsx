import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ExternalLink, RefreshCw } from "lucide-react";
import { ago, plural } from "../lib/format";
import { bridgeState, getDashboardSession, onBridgeChange, runnerPhase, wakeProblem, wakeRunner } from "../lib/supabase";
import { cx } from "./ui";

const PHASE = {
  working: { dot: "animate-pulse bg-emerald-400", label: "Agents working" },
  starting: { dot: "animate-pulse bg-amber-400", label: "Agents starting…" },
  asleep: { dot: "bg-slate-500", label: "Agents asleep" },
} as const;

let snapshot = bridgeState();
const subscribe = (cb: () => void) => onBridgeChange(() => {
  snapshot = bridgeState();
  cb();
});

/** Serverless mode: what the agents' runner is doing, how fresh the data is, and a way to start it now. */
export default function SyncStatus() {
  const qc = useQueryClient();
  const bridge = useSyncExternalStore(subscribe, () => snapshot);
  const session = useQuery({
    queryKey: ["serverless-session"],
    queryFn: getDashboardSession,
    refetchInterval: (q) => (q.state.data && runnerPhase(q.state.data.runner) !== "asleep" ? 8000 : 30000),
  });
  const runner = session.data?.runner;
  const phase = runner ? runnerPhase(runner) : "asleep";
  const problem = runner && phase === "asleep" ? wakeProblem(runner) : null;
  const [waking, setWaking] = useState(false);
  const [, tick] = useState(0);

  // Opening the dashboard asks for fresh data (the database ignores this while a run is under way).
  useEffect(() => {
    void wakeRunner().then(() => qc.invalidateQueries({ queryKey: ["serverless-session"] })).catch(() => {});
  }, [qc]);

  // While the runner works, and once when it finishes, reload what the screens show from its cache.
  const lastRefresh = useRef<string | null>(null);
  useEffect(() => {
    const refreshed = runner?.refreshed_at ?? null;
    if (refreshed && refreshed !== lastRefresh.current) {
      if (lastRefresh.current !== null) {
        void qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "serverless-session" });
      }
      lastRefresh.current = refreshed;
    }
  }, [runner?.refreshed_at, qc]);

  useEffect(() => {
    const timer = window.setInterval(() => tick((n) => n + 1), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const startOnGitHub = problem ? workflowUrl(runner?.run_url) : null;

  const runNow = async () => {
    if (startOnGitHub) {
      // GitHub refuses the wake-up token, so asking the database to wake the agents would only fail again.
      window.open(startOnGitHub, "_blank", "noopener");
      return;
    }
    setWaking(true);
    try {
      await wakeRunner();
      await qc.invalidateQueries({ queryKey: ["serverless-session"] });
    } finally {
      setWaking(false);
    }
  };

  return (
    <div className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-900/50 px-2.5 py-2 text-xs" data-testid="sync-status">
      <div className="flex items-center gap-2">
        <span className={cx("size-2 shrink-0 rounded-full", PHASE[phase].dot)} />
        <span className="flex-1 truncate font-medium text-slate-200">{PHASE[phase].label}</span>
        {phase === "asleep" && (
          <button onClick={runNow} disabled={waking}
            title={startOnGitHub ? "Open the Agents workflow on GitHub and press Run workflow" : "Start the agents' runner now"}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-indigo-300 hover:bg-slate-800 hover:text-indigo-200 disabled:opacity-50">
            <RefreshCw className={cx("size-3", waking && "animate-spin")} /> Run now
          </button>
        )}
      </div>
      <div className="text-slate-500">
        {bridge.waiting > 0
          ? `Waiting for the agents (${plural(bridge.waiting, "request")})…`
          : `Data from ${ago(bridge.newestData ?? runner?.refreshed_at)}`}
        {phase === "asleep" && runner?.finished_at && <> · last run {ago(runner.finished_at)}</>}
      </div>
      {problem && (
        <p className="flex gap-1.5 text-amber-300" data-testid="wake-problem">
          <AlertTriangle className="mt-0.5 size-3 shrink-0" /> <span>{problem}</span>
        </p>
      )}
      {startOnGitHub && (
        <a href={startOnGitHub} target="_blank" rel="noreferrer"
          className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
          Start the agents on GitHub (Run workflow) <ExternalLink className="size-3" />
        </a>
      )}
      {runner?.run_url && (
        <a href={runner.run_url} target="_blank" rel="noreferrer"
          className="inline-flex items-center gap-1 text-slate-500 hover:text-slate-300">
          Run log <ExternalLink className="size-3" />
        </a>
      )}
    </div>
  );
}

/** The Agents workflow's page on GitHub, where "Run workflow" starts a run by hand. */
function workflowUrl(runUrl: string | null | undefined): string | null {
  const match = runUrl?.match(/^(https:\/\/github\.com\/[^/]+\/[^/]+)\/actions\/runs\/\d+/);
  return match ? `${match[1]}/actions/workflows/agents.yml` : null;
}
