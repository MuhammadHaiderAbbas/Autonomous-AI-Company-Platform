import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { AppWindow, ExternalLink, GitPullRequest, Hammer } from "lucide-react";
import { api } from "../lib/api";
import { useAction, useGitHub } from "../lib/queries";
import { humanize, isSimulated, plural, stripSim, when } from "../lib/format";
import type { Build, Product, PullRequest } from "../lib/types";
import { Badge, Button, ErrorNote, Field, Meter, SimBadge, inputClass } from "./ui";

const TONE: Record<string, string> = {
  planning: "queued",
  in_progress: "running",
  in_review: "running",
  completed: "succeeded",
  done: "succeeded",
  cancelled: "rejected",
  failed: "failed",
  merged: "succeeded",
  ci_running: "queued",
  ci_passed: "succeeded",
  ci_failed: "failed",
  changes_requested: "blocked",
  awaiting_approval: "pending",
};

const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "").slice(0, 80);

export function StartBuild({ companyId, product }: { companyId: string; product: Product }) {
  const github = useGitHub();
  const [repo, setRepo] = useState(slug(stripSim(product.name)) || "product");
  const [owner, setOwner] = useState("");
  const [isPrivate, setPrivate] = useState(true);
  const start = useAction((body: object) => api<Build>(`/companies/${companyId}/builds`, { method: "POST", body }), companyId);

  if (github.data && !github.data.connected) {
    return (
      <div className="rounded-lg border border-dashed border-slate-700 p-4 text-sm text-slate-400">
        <Hammer className="mb-2 size-5 text-indigo-300" />
        This product is ready to build. <Link to="/integrations" className="text-indigo-300 hover:text-indigo-200">Connect GitHub</Link>{" "}
        so the coding agents can create its repository and open pull requests.
      </div>
    );
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    start.mutate({ product_id: product.id, repo_name: repo || null, repo_owner: owner || null, private: isPrivate });
  };
  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-indigo-500/30 bg-indigo-500/5 p-4">
      <div>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100"><Hammer className="size-4 text-indigo-300" /> Build this product</h3>
        <p className="mt-1 text-sm text-slate-400">
          The CTO plans the work as small pull requests and creates the repository with CI. The software engineer writes each
          one with tests; CI must pass and the CTO must approve before you are asked to merge.
          {github.data?.account_login && <> Repositories are created as <span className="text-slate-200">{github.data.account_login}</span>.</>}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Repository name">
          <input className={inputClass + " font-mono"} value={repo} maxLength={100} pattern="[A-Za-z0-9._\-]+"
            onChange={(e) => setRepo(e.target.value)} />
        </Field>
        <Field label="Organisation (optional)" hint="Leave empty for your own account">
          <input className={inputClass + " font-mono"} value={owner} maxLength={100} pattern="[A-Za-z0-9\-]+"
            onChange={(e) => setOwner(e.target.value)} />
        </Field>
        <label className="flex items-center gap-2 self-center pt-4 text-sm text-slate-300">
          <input type="checkbox" checked={isPrivate} onChange={(e) => setPrivate(e.target.checked)} className="size-4 accent-indigo-500" />
          Private repository
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" busy={start.isPending}>Start build</Button>
        <span className="text-xs text-slate-500">Uses the company's AI budget. You approve every merge unless auto-merge is on in Settings.</span>
      </div>
      <ErrorNote error={start.error} />
    </form>
  );
}

function PullRequestRow({ pr }: { pr: PullRequest }) {
  const review = pr.review ?? {};
  return (
    <div className="mt-2 rounded-lg bg-slate-950/60 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <GitPullRequest className="size-4 text-slate-500" />
        {pr.url ? (
          <a href={pr.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
            #{pr.number} {stripSim(pr.title)} <ExternalLink className="size-3" />
          </a>
        ) : <span className="text-slate-200">{stripSim(pr.title)}</span>}
        <Badge tone={TONE[pr.status]}>{humanize(pr.status)}</Badge>
        <span className="text-xs text-slate-500">CI: {pr.ci_url ? <a href={pr.ci_url} target="_blank" rel="noreferrer" className="hover:text-slate-300">{pr.ci_status}</a> : pr.ci_status}</span>
        {pr.fix_attempts > 0 && <span className="text-xs text-amber-300">{plural(pr.fix_attempts, "fix", "fixes")}</span>}
        <span className="ml-auto font-mono text-[11px] text-slate-500">{pr.branch}</span>
      </div>
      {review.summary && (
        <p className="mt-2 text-slate-400">
          <span className="text-slate-500">Review by {review.reviewer}: </span>{stripSim(review.summary)}
        </p>
      )}
      {review.issues && review.issues.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-xs text-slate-400">
          {review.issues.map((i, n) => (
            <li key={n}><Badge tone={i.severity === "blocker" ? "failed" : i.severity === "major" ? "pending" : undefined}>{i.severity}</Badge>{" "}
              <span className="font-mono">{i.file}</span> {stripSim(i.description)}</li>
          ))}
        </ul>
      )}
      {pr.ci_status === "failure" && pr.ci_summary && (
        <details className="mt-2">
          <summary className="cursor-pointer text-xs text-rose-300">CI log excerpt</summary>
          <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded bg-black/40 p-2 font-mono text-[11px] text-slate-400">{pr.ci_summary}</pre>
        </details>
      )}
    </div>
  );
}

export function BuildView({ companyId, build }: { companyId: string; build: Build }) {
  const active = build.status === "planning" || build.status === "in_progress";
  const cancel = useAction(() => api<Build>(`/companies/${companyId}/builds/${build.id}/cancel`, { method: "POST" }), companyId);
  const done = build.plan.filter((i) => i.status === "done").length;
  const prsByItem = new Map<number, PullRequest[]>();
  build.pull_requests.forEach((pr) => prsByItem.set(pr.item_index, [...(prsByItem.get(pr.item_index) ?? []), pr]));

  return (
    <div className="space-y-4 rounded-lg border border-slate-800 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          {build.kind === "web_app" ? <AppWindow className="size-4 text-indigo-300" /> : <Hammer className="size-4 text-indigo-300" />}
          {build.kind === "web_app" ? (build.brief ? "App change" : "App build") : "Build"}
        </h3>
        <Badge tone={TONE[build.status]}>{humanize(build.status)}</Badge>
        {build.stack && <Badge>{build.stack}</Badge>}
        <Badge>{build.private ? "private" : "public"}</Badge>
        <SimBadge show={isSimulated(build.summary)} />
        {build.repo_url && (
          <a href={build.repo_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-mono text-xs text-indigo-300 hover:text-indigo-200">
            {build.repo_full_name} <ExternalLink className="size-3" />
          </a>
        )}
        <span className="ml-auto text-xs text-slate-500">started {when(build.created_at)}</span>
        {active && (
          <Button variant="ghost" busy={cancel.isPending}
            onClick={() => { if (confirm("Cancel this build? The repository and any open pull requests stay on GitHub.")) cancel.mutate(undefined); }}>
            Cancel build
          </Button>
        )}
      </div>
      {build.brief && (
        <p className="rounded-lg bg-slate-950/60 px-3 py-2 text-sm text-slate-300"><span className="text-slate-500">Your request: </span>{build.brief}</p>
      )}
      {build.summary && <p className="text-sm text-slate-400">{stripSim(build.summary)}</p>}
      {build.kind === "web_app" && (
        <p className="text-xs text-slate-500">
          The browser app lives in <span className="font-mono">web/</span> of the product repository; agents may change nothing else.
          You approve shipping it on the <Link to={`/companies/${companyId}/launch`} className="text-indigo-300 hover:text-indigo-200">Launch</Link> page.
        </p>
      )}
      {build.plan.length > 0 ? (
        <>
          <div className="flex items-center gap-3">
            <div className="flex-1"><Meter value={done} max={build.plan.length} tone="good" /></div>
            <span className="text-xs tabular-nums text-slate-400">{done}/{build.plan.length} merged</span>
          </div>
          <ol className="space-y-3">
            {build.plan.map((item, i) => (
              <li key={i} className="rounded-lg border border-slate-800/80 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-slate-200">{i + 1}. {stripSim(item.title)}</span>
                  <Badge tone={TONE[item.status]}>{humanize(item.status)}</Badge>
                </div>
                <p className="mt-1 text-sm text-slate-400">{stripSim(item.description)}</p>
                {(prsByItem.get(i) ?? []).map((pr) => <PullRequestRow key={pr.id} pr={pr} />)}
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p className="text-sm text-slate-500">{active ? "The CTO is planning the build and creating the repository…" : "No plan was made."}</p>
      )}
      <ErrorNote error={cancel.error} />
    </div>
  );
}
