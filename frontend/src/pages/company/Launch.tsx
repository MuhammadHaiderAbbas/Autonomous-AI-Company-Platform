import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import {
  AppWindow, Check, ClipboardCopy, Download, ExternalLink, Eye, Globe, Hammer, Mail, Megaphone, MessageSquareReply,
  Rocket, Send, ShieldCheck, Table2, Trash2, TrendingUp, X,
} from "lucide-react";
import { api, download } from "../../lib/api";
import { useCompanyEvents } from "../../lib/events";
import {
  useAction, useBuilds, useCompany, useDrafts, useGitHub, useLaunches, useLaunchMetrics, useProducts, useSignups,
} from "../../lib/queries";
import { ago, humanize, isSimulated, plural, stripSim, when } from "../../lib/format";
import type { AppStatus, Build, Company, ContentDraft, Launch, LaunchMetrics, Product } from "../../lib/types";
import {
  Badge, Button, Card, Empty, ErrorNote, Field, List, Meter, PageHeader, SimBadge, Spinner, Stat, cx, inputClass,
} from "../../components/ui";
import { useCompanyId } from "../../components/CompanyLayout";
import { DailyColumns, shortDay } from "../../components/DailyColumns";

const STATUS_TONE: Record<string, string> = {
  planning: "queued",
  awaiting_approval: "pending",
  publishing: "queued",
  live: "running",
  revising: "queued",
  cancelled: "rejected",
  draft: "pending",
  approved: "approved",
  posted: "succeeded",
  discarded: "rejected",
};

const STATUS_LABEL: Record<string, string> = {
  planning: "Planning",
  awaiting_approval: "Awaiting your approval",
  publishing: "Publishing",
  live: "Live",
  revising: "Revising",
  cancelled: "Closed",
};

const IN_PROGRESS: Record<string, string> = {
  planning: "The growth director is planning the launch and writing the landing page.",
  awaiting_approval: "The landing page is ready. Check the preview below, then approve it to publish.",
  publishing: "Publishing to GitHub Pages. The first build usually takes a minute or two.",
  revising: "The landing page is being rewritten with your note. The live page stays up until the new one is published.",
};

const RECOMMENDATION: Record<string, { label: string; tone: string }> = {
  keep_promoting: { label: "Keep promoting", tone: "queued" },
  revise_page: { label: "Revise the page", tone: "pending" },
  build_app: { label: "Build the app", tone: "succeeded" },
  stop: { label: "Stop", tone: "failed" },
};

const CHANNEL: Record<string, string> = {
  hacker_news: "Hacker News",
  reddit: "Reddit",
  linkedin: "LinkedIn",
  x: "X",
  product_hunt: "Product Hunt",
  indie_hackers: "Indie Hackers",
  dev_to: "DEV",
};

const APP_LABEL: Record<AppStatus, string> = {
  none: "Not built yet",
  building: "Building",
  awaiting_approval: "Awaiting your approval",
  publishing: "Publishing",
  live: "Live",
};

const APP_TONE: Record<AppStatus, string | undefined> = {
  none: undefined,
  building: "queued",
  awaiting_approval: "pending",
  publishing: "queued",
  live: "running",
};

const pct = (rate: number | null | undefined) => (rate == null ? "—" : `${(rate * 100).toFixed(rate < 0.1 ? 1 : 0)}%`);
const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "").slice(0, 70);
const siteRepo = (p: Product) => `${slug(stripSim(p.name)) || "product"}-site`;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">{title}</h3>
      {children}
    </div>
  );
}

export default function LaunchPage() {
  const id = useCompanyId();
  const company = useCompany(id);
  const products = useProducts(id);
  const launches = useLaunches(id);
  const [selected, setSelected] = useState<string | null>(null);
  useCompanyEvents(id, 1); // refresh launch, drafts and company status as the agents work

  const list = launches.data ?? [];
  const launch = list.find((l) => l.id === selected) ?? list.find((l) => l.status !== "cancelled") ?? list[0];
  const byId = useMemo(() => new Map((products.data ?? []).map((p) => [p.id, p])), [products.data]);
  const launchable = (products.data ?? []).filter((p) =>
    ["built", "launched"].includes(p.status) && !list.some((l) => l.product_id === p.id && l.status !== "cancelled"));

  if (launches.isLoading || products.isLoading || company.isLoading) return <Spinner />;
  if (launches.error) return <ErrorNote error={launches.error} />;

  return (
    <div className="space-y-6">
      <PageHeader title="Launch"
        subtitle="Landing pages, waitlists and launch posts. Agents draft everything; nothing is posted or sent without you." />
      {list.length > 1 && (
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Launches">
          {list.map((l) => (
            <button key={l.id} role="tab" aria-selected={l.id === launch?.id} onClick={() => setSelected(l.id)}
              className={cx("rounded-lg px-3 py-1.5 text-sm ring-1 ring-inset transition",
                l.id === launch?.id ? "bg-slate-800 text-slate-50 ring-slate-600" : "text-slate-400 ring-slate-800 hover:text-slate-200")}>
              {stripSim(byId.get(l.product_id)?.name ?? "Product")}
              <span className="ml-2 text-xs text-slate-500">{STATUS_LABEL[l.status] ?? humanize(l.status)}</span>
            </button>
          ))}
        </div>
      )}
      {launchable.length > 0 && company.data && <StartLaunch company={company.data} products={launchable} />}
      {launch && company.data ? (
        <LaunchView key={launch.id} company={company.data} launch={launch} product={byId.get(launch.product_id)} />
      ) : launchable.length === 0 && (
        <Empty title="Nothing to launch yet">
          Once the coding agents have built a product (see Products), the growth team can publish its landing page,
          open a waitlist and draft launch posts for you to share.
        </Empty>
      )}
    </div>
  );
}

function StartLaunch({ company, products }: { company: Company; products: Product[] }) {
  const github = useGitHub();
  const [productId, setProductId] = useState(products[0].id);
  const product = products.find((p) => p.id === productId) ?? products[0];
  const [email, setEmail] = useState("");
  const [repo, setRepo] = useState(() => siteRepo(products[0]));
  const [owner, setOwner] = useState("");
  const [goal, setGoal] = useState("");
  const start = useAction((body: object) => api<Launch>(`/companies/${company.id}/launches`, { method: "POST", body }), company.id);

  if (github.data && !github.data.connected) {
    return (
      <div className="rounded-lg border border-dashed border-slate-700 p-4 text-sm text-slate-400">
        <Rocket className="mb-2 size-5 text-indigo-300" />
        {stripSim(product.name)} is built and ready to launch.{" "}
        <Link to="/integrations" className="text-indigo-300 hover:text-indigo-200">Connect GitHub</Link> so the growth
        team can publish its landing page with GitHub Pages.
      </div>
    );
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    start.mutate({
      product_id: product.id, contact_email: email.trim(), repo_name: repo.trim() || siteRepo(product),
      repo_owner: owner.trim() || null, signup_goal: goal ? Number(goal) : null,
    });
  };
  const autoPublish = company.settings.auto_publish_site === true;
  return (
    <form onSubmit={submit} className="space-y-4 rounded-xl border border-indigo-500/30 bg-indigo-500/5 p-4">
      <div>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <Rocket className="size-4 text-indigo-300" /> Launch {stripSim(product.name)}
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-slate-400">
          The growth director plans the launch and writes a landing page with a waitlist. It is published from a new
          public repository that holds only the page; the product's code stays private. Visits and signups come back
          here. {autoPublish ? "Auto-publish is on, so the page goes live without asking." : "You approve the page before it goes live."}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {products.length > 1 && (
          <Field label="Product">
            <select className={inputClass} value={productId} onChange={(e) => {
              setProductId(e.target.value);
              const next = products.find((p) => p.id === e.target.value);
              if (next) setRepo(siteRepo(next));
            }}>
              {products.map((p) => <option key={p.id} value={p.id}>{stripSim(p.name)}</option>)}
            </select>
          </Field>
        )}
        <Field label="Contact email (public)" hint="Shown on the page and its privacy notice for data requests">
          <input type="email" required className={inputClass} value={email} maxLength={254} autoComplete="email"
            placeholder="hello@yourdomain.com" onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Site repository">
          <input className={inputClass + " font-mono"} value={repo} maxLength={100} pattern="[A-Za-z0-9._\-]+"
            onChange={(e) => setRepo(e.target.value)} />
        </Field>
        <Field label="Organisation (optional)" hint="Leave empty for your own account">
          <input className={inputClass + " font-mono"} value={owner} maxLength={100} pattern="[A-Za-z0-9\-]+"
            onChange={(e) => setOwner(e.target.value)} />
        </Field>
        <Field label="Signup goal (optional)" hint="Leave empty to use the agents' target">
          <input type="number" min={1} max={1000000} className={inputClass} value={goal}
            onChange={(e) => setGoal(e.target.value)} />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" busy={start.isPending}><Rocket className="size-4" /> Start launch</Button>
        <span className="text-xs text-slate-500">Uses the company's AI budget. Publishing on GitHub Pages is free for public repositories.</span>
      </div>
      <ErrorNote error={start.error} />
    </form>
  );
}

function LaunchView({ company, launch, product }: { company: Company; launch: Launch; product?: Product }) {
  const id = company.id;
  const live = launch.published_at !== null && launch.status !== "cancelled";
  const busy = company.status === "running";
  const drafts = useDrafts(id, launch.id, busy);
  const [revising, setRevising] = useState(false);
  const [note, setNote] = useState("");
  const review = useAction(() => api(`/companies/${id}/launches/${launch.id}/review`, { method: "POST" }), id);
  const revise = useAction((body: object) => api(`/companies/${id}/launches/${launch.id}/revise`, { method: "POST", body }), id);
  const cancel = useAction(() => api(`/companies/${id}/launches/${launch.id}/cancel`, { method: "POST" }), id);
  const sim = isSimulated(launch.landing_copy.headline) || isSimulated(launch.plan.positioning);

  const submitRevision = (e: FormEvent) => {
    e.preventDefault();
    revise.mutate({ note }, { onSuccess: () => { setRevising(false); setNote(""); } });
  };
  const close = () => {
    const text = launch.published_at
      ? "Close the waitlist? The public page stays up, but new signups are refused. Signups you already have are kept."
      : "Cancel this launch? Nothing has been published yet.";
    if (window.confirm(text)) cancel.mutate(undefined);
  };

  return (
    <div className="space-y-6">
      <Card
        title={
          <span className="flex flex-wrap items-center gap-2">
            <Globe className="size-4 text-slate-400" /> {stripSim(product?.name ?? "Landing page")}
            <Badge tone={STATUS_TONE[launch.status]}>{STATUS_LABEL[launch.status] ?? humanize(launch.status)}</Badge>
            <SimBadge show={sim} />
          </span>
        }
        action={launch.status !== "cancelled" && (
          <Button variant="ghost" onClick={close} busy={cancel.isPending} className="text-rose-300 hover:text-rose-200">
            {launch.published_at ? "Close waitlist" : "Cancel launch"}
          </Button>
        )}
      >
        <div className="space-y-4">
          <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div className="min-w-0">
              <dt className="text-xs text-slate-500">Landing page</dt>
              <dd className="truncate">
                {launch.site_url ? (
                  <a href={launch.site_url} target="_blank" rel="noreferrer" className="flex min-w-0 items-center gap-1 text-indigo-300 hover:text-indigo-200">
                    <span className="truncate">{launch.site_url.replace(/^https?:\/\//, "")}</span> <ExternalLink className="size-3.5 shrink-0" />
                  </a>
                ) : <span className="text-slate-500">Not published yet</span>}
              </dd>
            </div>
            <div className="min-w-0">
              <dt className="text-xs text-slate-500">Site repository (public)</dt>
              <dd className="truncate font-mono text-[13px]">
                {launch.repo_url ? (
                  <a href={launch.repo_url} target="_blank" rel="noreferrer" className="text-indigo-300 hover:text-indigo-200">{launch.repo_full_name}</a>
                ) : <span className="text-slate-500">{launch.requested_repo_name ?? "—"}</span>}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">{launch.closed_at ? "Closed" : "Published"}</dt>
              <dd className="text-slate-300">{launch.closed_at ? when(launch.closed_at) : launch.published_at ? when(launch.published_at) : "—"}</dd>
            </div>
            <div className="min-w-0">
              <dt className="text-xs text-slate-500">Public contact</dt>
              <dd className="truncate text-slate-300">{launch.contact_email}</dd>
            </div>
          </dl>
          {IN_PROGRESS[launch.status] && (
            <p className="flex items-center gap-2 rounded-lg bg-sky-500/10 px-3 py-2 text-sm text-sky-200 ring-1 ring-inset ring-sky-500/20">
              <span className="size-2 shrink-0 animate-pulse rounded-full bg-sky-400" />
              {IN_PROGRESS[launch.status]}
              {launch.status === "awaiting_approval" && <Link to="/approvals" className="ml-auto whitespace-nowrap text-sky-100 underline">Open approvals</Link>}
            </p>
          )}
          {launch.warnings.map((w) => (
            <p key={w} className="rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-200 ring-1 ring-inset ring-amber-500/20">{w}</p>
          ))}
          {live && (
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => review.mutate(undefined)} busy={review.isPending} disabled={busy}>
                <TrendingUp className="size-4" /> Review results
              </Button>
              {launch.status === "live" && (
                <Button variant="secondary" onClick={() => setRevising((v) => !v)} disabled={busy}>Revise landing page</Button>
              )}
              {busy && <span className="self-center text-xs text-slate-500">Agents are working; actions unlock when they finish.</span>}
            </div>
          )}
          {revising && (
            <form onSubmit={submitRevision} className="space-y-2">
              <Field label="What should change?" hint="The growth director rewrites the copy with your note, then it goes through approval again unless auto-publish is on.">
                <textarea className={inputClass} rows={3} minLength={3} maxLength={2000} required value={note}
                  placeholder="e.g. Lead with the Slack alerts; the FAQ should say pricing isn't final."
                  onChange={(e) => setNote(e.target.value)} />
              </Field>
              <div className="flex gap-2">
                <Button type="submit" busy={revise.isPending}>Ask for a revision</Button>
                <Button type="button" variant="ghost" onClick={() => setRevising(false)}>Cancel</Button>
              </div>
            </form>
          )}
          <ErrorNote error={review.error || revise.error || cancel.error} />
        </div>
      </Card>

      {launch.published_at && <Results company={company} launch={launch} />}
      {launch.published_at && <ShipCard company={company} launch={launch} product={product} />}
      {launch.review.summary && <ReviewCard launch={launch} />}
      {launch.published_at && <Signups company={company} launch={launch} />}
      <Drafts companyId={id} launchId={launch.id} drafts={drafts.data} loading={drafts.isLoading} error={drafts.error} />
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        {launch.plan.positioning && <PlanCard launch={launch} />}
        {launch.landing_copy.headline && <Preview companyId={id} launch={launch} />}
      </div>
    </div>
  );
}

function Results({ company, launch }: { company: Company; launch: Launch }) {
  const [days, setDays] = useState(30);
  const [table, setTable] = useState(false);
  const metrics = useLaunchMetrics(company.id, launch.id, days);
  const m = metrics.data;
  const app = launch.app_published_at !== null;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Visits" value={(m?.visits ?? launch.visits).toLocaleString("en-GB")} hint={m ? `${plural(m.days_live, "day")} live` : undefined} />
        <Stat label="Signups" value={(m?.signups ?? launch.signups).toLocaleString("en-GB")}
          hint={m && m.messages > 0 ? `${plural(m.messages, "message")}, ${m.unanswered_messages} unanswered` : undefined} />
        <Stat label="Conversion" value={pct(m?.conversion_rate)} hint="Signups per visit" />
        <GoalTile company={company} launch={launch} metrics={m} />
      </div>
      <Card
        title="Daily activity"
        action={
          <div className="flex items-center gap-2">
            <select aria-label="Time range" className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
              value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={90}>Last 90 days</option>
            </select>
            <Button variant="ghost" className="px-2 py-1 text-xs" aria-pressed={table} onClick={() => setTable((t) => !t)}>
              <Table2 className="size-3.5" /> {table ? "Chart" : "Table"}
            </Button>
          </div>
        }
      >
        {!m ? <Spinner /> : table ? (
          <div className="max-h-80 overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-slate-900 text-left text-xs text-slate-500">
                <tr>
                  <th className="py-1.5 font-medium">Day</th><th className="py-1.5 text-right font-medium">Visits</th>
                  <th className="py-1.5 text-right font-medium">Signups</th>
                  {app && <th className="py-1.5 text-right font-medium">App opens</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800 tabular-nums text-slate-300">
                {[...m.by_day].reverse().map((d) => (
                  <tr key={d.day}>
                    <td className="py-1.5">{shortDay(d.day)}</td><td className="py-1.5 text-right">{d.visits}</td>
                    <td className="py-1.5 text-right">{d.signups}</td>
                    {app && <td className="py-1.5 text-right">{d.app_opens}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className={cx("grid gap-8 pt-3 lg:grid-cols-2", app && "xl:grid-cols-3")}>
            <DailyColumns title="Visits" unit={["visit", "visits"]} data={m.by_day.map((d) => ({ day: d.day, value: d.visits }))} />
            <DailyColumns title="Signups" unit={["signup", "signups"]} data={m.by_day.map((d) => ({ day: d.day, value: d.signups }))} />
            {app && <DailyColumns title="App opens" unit={["open", "opens"]} data={m.by_day.map((d) => ({ day: d.day, value: d.app_opens }))} />}
          </div>
        )}
        <p className="mt-4 text-xs text-slate-500">
          {app ? "Visits and app opens are" : "Visits are"} counted without cookies and skipped for browsers that send
          Do Not Track or Global Privacy Control, so they are a lower bound.
        </p>
      </Card>
      {m && m.by_source.length > 0 && (
        <Card title="Where visitors came from">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[420px] text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr>
                  <th className="pb-2 font-medium">Source</th>
                  <th className="pb-2 text-right font-medium">Visits</th>
                  <th className="pb-2 text-right font-medium">Signups</th>
                  <th className="pb-2 text-right font-medium">Conversion</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800 tabular-nums text-slate-300">
                {m.by_source.map((s) => (
                  <tr key={s.source}>
                    <td className="py-2 font-mono text-[13px] text-slate-200">{s.source}</td>
                    <td className="py-2 text-right">{s.visits.toLocaleString("en-GB")}</td>
                    <td className="py-2 text-right">{s.signups.toLocaleString("en-GB")}</td>
                    <td className="py-2 text-right">{pct(s.conversion_rate)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-xs text-slate-500">Sources come from the tracked links in each launch post (<span className="font-mono">?utm_source=</span>) and the referring site.</p>
        </Card>
      )}
    </div>
  );
}

function ShipCard({ company, launch, product }: { company: Company; launch: Launch; product?: Product }) {
  const id = company.id;
  const builds = useBuilds(id);
  const metrics = useLaunchMetrics(id, launch.id, 30);
  const [changing, setChanging] = useState(false);
  const [brief, setBrief] = useState("");
  const start = useAction((body: object) => api<Build>(`/companies/${id}/launches/${launch.id}/app`, { method: "POST", body }), id);
  const status = launch.app_status;
  const live = launch.app_published_at !== null;
  const busy = company.status === "running";
  const build = builds.data?.find((b) => b.id === launch.app_build_id);
  const merged = build?.plan.filter((i) => i.status === "done").length ?? 0;
  const reached = launch.signups >= launch.signup_goal;
  const name = stripSim(product?.name ?? "the product");
  const repo = build?.repo_full_name ?? builds.data?.find((b) => b.product_id === launch.product_id && b.repo_full_name)?.repo_full_name;
  const autoShip = company.settings.auto_publish_app === true;
  const m = metrics.data;

  const buildApp = () => {
    if (!reached && !window.confirm(
      `The waitlist has ${launch.signups} of its ${launch.signup_goal} signup goal. Reaching it is the evidence that ` +
      "people want this app. Build it anyway?")) return;
    start.mutate({ override: !reached });
  };
  const requestChange = (e: FormEvent) => {
    e.preventDefault();
    start.mutate({ brief: brief.trim() }, { onSuccess: () => { setChanging(false); setBrief(""); } });
  };

  const progress: Partial<Record<AppStatus, ReactNode>> = {
    building: (
      <>
        The engineers are {live ? "changing" : "building"} the app in <span className="font-mono">web/</span>
        {build && build.plan.length > 0 ? `: ${merged} of ${plural(build.plan.length, "pull request")} merged.` : ", starting with a plan."}
        <Link to={`/companies/${id}/products`} className="ml-auto whitespace-nowrap text-sky-100 underline">Pull requests</Link>
      </>
    ),
    awaiting_approval: (
      <>
        The app {live ? "update " : ""}is built and every pull request passed CI and review. Approve it to publish.
        <Link to="/approvals" className="ml-auto whitespace-nowrap text-sky-100 underline">Open approvals</Link>
      </>
    ),
    publishing: <>Publishing to GitHub Pages and checking that the app opens. This usually takes a minute or two.</>,
  };

  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          <AppWindow className="size-4 text-slate-400" /> {name} app
          <Badge tone={APP_TONE[status]}>{live && status !== "live" ? `Live · ${APP_LABEL[status].toLowerCase()}` : APP_LABEL[status]}</Badge>
        </span>
      }
    >
      <div className="space-y-4">
        {progress[status] && (
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg bg-sky-500/10 px-3 py-2 text-sm text-sky-200 ring-1 ring-inset ring-sky-500/20">
            <span className="size-2 shrink-0 animate-pulse rounded-full bg-sky-400" />
            {progress[status]}
          </p>
        )}

        {live && (
          <>
            <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
              <div className="min-w-0">
                <dt className="text-xs text-slate-500">App</dt>
                <dd className="truncate">
                  {launch.app_url && (
                    <a href={launch.app_url} target="_blank" rel="noreferrer" className="flex min-w-0 items-center gap-1 text-indigo-300 hover:text-indigo-200">
                      <span className="truncate">{launch.app_url.replace(/^https?:\/\//, "")}</span> <ExternalLink className="size-3.5 shrink-0" />
                    </a>
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Shipped</dt>
                <dd className="text-slate-300">{when(launch.app_published_at)}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Last updated</dt>
                <dd className="text-slate-300">{launch.app_updated_at && launch.app_updated_at !== launch.app_published_at ? when(launch.app_updated_at) : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Opens</dt>
                <dd className="tabular-nums text-slate-300">
                  {(m?.app_opens ?? launch.app_opens).toLocaleString("en-GB")}
                  {m && m.app_days_live > 0 && <span className="text-slate-500"> in {plural(m.app_days_live, "day")}</span>}
                </dd>
              </div>
            </dl>
            {m && m.app_sources.length > 0 && (
              <div>
                <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">Where app opens came from</h3>
                <ul className="flex flex-wrap gap-2 text-sm">
                  {m.app_sources.map((s) => (
                    <li key={s.source} className="rounded-md bg-slate-950/60 px-2 py-1 ring-1 ring-inset ring-slate-800">
                      <span className="font-mono text-[13px] text-slate-200">{s.source}</span>
                      <span className="ml-2 tabular-nums text-slate-400">{s.opens.toLocaleString("en-GB")}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {status === "live" && !changing && (
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" onClick={() => setChanging(true)} disabled={busy}><Hammer className="size-4" /> Request a change</Button>
                {busy && <span className="text-xs text-slate-500">Agents are working; this unlocks when they finish.</span>}
              </div>
            )}
            {changing && (
              <form onSubmit={requestChange} className="space-y-2">
                <Field label="What should change in the app?"
                  hint={`The engineers make it in new pull requests, then ${autoShip ? "the update ships automatically (Settings)" : "you approve the update before it ships"}.`}>
                  <textarea className={inputClass} rows={3} minLength={3} maxLength={2000} required value={brief}
                    placeholder="e.g. Let people undo a delete for a few seconds; show the total at the top."
                    onChange={(e) => setBrief(e.target.value)} />
                </Field>
                <div className="flex gap-2">
                  <Button type="submit" busy={start.isPending}>Ask the engineers</Button>
                  <Button type="button" variant="ghost" onClick={() => setChanging(false)}>Cancel</Button>
                </div>
              </form>
            )}
          </>
        )}

        {!live && status === "none" && (
          <>
            <p className="max-w-3xl text-sm text-slate-400">
              The engineers build {name} as a browser app: it runs in each visitor's browser and keeps their data there,
              so there is no server to run or pay for. They write it in <span className="font-mono">web/</span> of
              {repo ? <span className="font-mono text-slate-300"> {repo}</span> : " the product repository"} through the
              same pull requests, CI and reviews, and it is published at{" "}
              <span className="font-mono text-slate-300">{(launch.site_url ?? "").replace(/^https?:\/\//, "")}app/</span>{" "}
              {autoShip ? "as soon as it is merged (automatic shipping is on in Settings)" : "once you approve it"}. The
              landing page then gets an “Open the app” button, and an invitation to the waitlist is drafted for you to send.
            </p>
            {launch.status === "live" ? (
              <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
                <div className="w-full max-w-xs">
                  <div className="flex justify-between text-xs text-slate-400">
                    <span>Waitlist</span>
                    <span className="tabular-nums">{launch.signups.toLocaleString("en-GB")} / {launch.signup_goal.toLocaleString("en-GB")}</span>
                  </div>
                  <div className="mt-1"><Meter value={launch.signups} max={launch.signup_goal} tone="good" /></div>
                </div>
                <Button variant={reached ? "primary" : "secondary"} onClick={buildApp} busy={start.isPending} disabled={busy}>
                  <Hammer className="size-4" /> {reached ? "Build the app" : "Build it anyway"}
                </Button>
                <span className="text-xs text-slate-500">
                  {busy ? "Agents are working; this unlocks when they finish." : reached
                    ? "The signup goal is reached. Uses the company's AI budget."
                    : "Building waits for the signup goal, the evidence that people want it."}
                </span>
              </div>
            ) : (
              <p className="text-sm text-slate-500">The app can be built while the waitlist is open.</p>
            )}
          </>
        )}

        {(live || status !== "none") && (
          <p className="flex items-start gap-2 text-xs text-slate-500">
            <ShieldCheck className="mt-px size-3.5 shrink-0 text-slate-500" />
            Every page of the app is published under a security policy ACOS writes: it can load only its own files and
            cannot send what people type to any server. Only an anonymous open count comes back here.
          </p>
        )}
        <ErrorNote error={start.error} />
      </div>
    </Card>
  );
}

function GoalTile({ company, launch, metrics }: { company: Company; launch: Launch; metrics?: LaunchMetrics }) {
  const [editing, setEditing] = useState(false);
  const [goal, setGoal] = useState(String(launch.signup_goal));
  const save = useAction((value: number) => api(`/companies/${company.id}/launches/${launch.id}`, { method: "PATCH", body: { signup_goal: value } }), company.id);
  const signups = metrics?.signups ?? launch.signups;
  const reached = signups >= launch.signup_goal;
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
      <div className="flex items-center justify-between">
        <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Signup goal</div>
        {!editing && <button className="text-xs text-indigo-300 hover:text-indigo-200" onClick={() => setEditing(true)}>Edit</button>}
      </div>
      {editing ? (
        <form className="mt-1 flex gap-2" onSubmit={(e) => {
          e.preventDefault();
          save.mutate(Number(goal), { onSuccess: () => setEditing(false) });
        }}>
          <input type="number" min={1} max={1000000} required aria-label="Signup goal" className={inputClass + " py-1"}
            value={goal} onChange={(e) => setGoal(e.target.value)} />
          <Button type="submit" className="px-2" busy={save.isPending} aria-label="Save goal"><Check className="size-4" /></Button>
          <Button type="button" variant="ghost" className="px-2" aria-label="Cancel" onClick={() => setEditing(false)}><X className="size-4" /></Button>
        </form>
      ) : (
        <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-50">
          {signups.toLocaleString("en-GB")}<span className="text-base font-normal text-slate-500"> / {launch.signup_goal.toLocaleString("en-GB")}</span>
        </div>
      )}
      <div className="mt-2"><Meter value={signups} max={launch.signup_goal} tone="good" /></div>
      <div className={cx("mt-1 text-xs", reached ? "text-emerald-400" : "text-slate-400")}>
        {launch.app_published_at ? "The app is live" : reached ? "Goal reached: the case for building the app is real" : "Building the app waits for this goal"}
      </div>
      <ErrorNote error={save.error} />
    </div>
  );
}

function ReviewCard({ launch }: { launch: Launch }) {
  const r = launch.review;
  const rec = RECOMMENDATION[r.recommendation ?? ""] ?? { label: humanize(r.recommendation ?? "—"), tone: "" };
  return (
    <Card title={
      <span className="flex flex-wrap items-center gap-2">
        <TrendingUp className="size-4 text-slate-400" /> Latest review
        <Badge tone={rec.tone}>{rec.label}</Badge>
        <SimBadge show={isSimulated(r.summary)} />
      </span>
    } action={<span className="text-xs text-slate-500">{r.reviewer} · {ago(r.reviewed_at)}</span>}>
      <div className="space-y-4">
        <p className="text-sm text-slate-200">{stripSim(r.summary)}</p>
        <p className="text-sm text-slate-400">{stripSim(r.assessment)}</p>
        {r.metrics && (
          <p className="text-xs text-slate-500">Based on {plural(r.metrics.visits, "visit")} and {plural(r.metrics.signups, "signup")} at the time of the review.</p>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Section title="Next actions"><List items={r.next_actions?.map(stripSim)} /></Section>
          <Section title="Copy suggestions"><List items={r.copy_suggestions?.map(stripSim)} /></Section>
        </div>
      </div>
    </Card>
  );
}

function Signups({ company, launch }: { company: Company; launch: Launch }) {
  const signups = useSignups(company.id, launch.id);
  const remove = useAction((sid: string) => api(`/companies/${company.id}/launches/${launch.id}/signups/${sid}`, { method: "DELETE" }), company.id);
  const reply = useAction(() => api(`/companies/${company.id}/launches/${launch.id}/support`, { method: "POST" }), company.id);
  const [exportError, setExportError] = useState<unknown>(null);
  const rows = signups.data ?? [];
  const unanswered = rows.filter((s) => s.message && s.reply_status === "none").length;
  const exportCsv = () => {
    setExportError(null);
    download(`/companies/${company.id}/launches/${launch.id}/signups.csv`, `waitlist-${slug(launch.repo_full_name ?? "launch")}.csv`)
      .catch(setExportError);
  };
  return (
    <Card
      title={<span className="flex items-center gap-2"><Mail className="size-4 text-slate-400" /> Waitlist <span className="text-xs font-normal text-slate-500">{rows.length}</span></span>}
      action={
        <div className="flex flex-wrap gap-2">
          {unanswered > 0 && launch.status !== "cancelled" && (
            <Button variant="secondary" className="px-2.5 py-1 text-xs" busy={reply.isPending} disabled={company.status === "running"}
              onClick={() => reply.mutate(undefined)}>
              <MessageSquareReply className="size-3.5" /> Draft replies ({unanswered})
            </Button>
          )}
          {rows.length > 0 && (
            <Button variant="ghost" className="px-2.5 py-1 text-xs" onClick={exportCsv}><Download className="size-3.5" /> CSV</Button>
          )}
        </div>
      }
    >
      {signups.isLoading ? <Spinner /> : rows.length === 0 ? (
        <p className="text-sm text-slate-500">No signups yet. Share the launch posts below to send people to the page.</p>
      ) : (
        <div className="max-h-[28rem] overflow-auto">
          <table className="w-full min-w-[560px] text-sm">
            <thead className="sticky top-0 bg-slate-900 text-left text-xs text-slate-500">
              <tr>
                <th className="pb-2 font-medium">Email</th>
                <th className="pb-2 font-medium">Message</th>
                <th className="pb-2 font-medium">Source</th>
                <th className="pb-2 font-medium">Joined</th>
                <th className="pb-2"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800 align-top text-slate-300">
              {rows.map((s) => (
                <tr key={s.id}>
                  <td className="py-2 pr-3 font-mono text-[13px] text-slate-200">{s.email}</td>
                  <td className="max-w-xs py-2 pr-3">
                    {s.message ? <span className="whitespace-pre-wrap break-words">{s.message}</span> : <span className="text-slate-600">—</span>}
                    {s.reply_status !== "none" && <span className="ml-2"><Badge tone={s.reply_status === "replied" ? "succeeded" : "pending"}>{humanize(s.reply_status)}</Badge></span>}
                  </td>
                  <td className="py-2 pr-3 font-mono text-[13px] text-slate-400">{s.source || "direct"}</td>
                  <td className="whitespace-nowrap py-2 pr-3 text-slate-400" title={when(s.created_at)}>{ago(s.created_at)}</td>
                  <td className="py-2 text-right">
                    <button aria-label={`Delete ${s.email}`} title="Delete (for example after a removal request)"
                      className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-rose-300"
                      onClick={() => window.confirm(`Delete ${s.email} and any reply drafted for them?`) && remove.mutate(s.id)}>
                      <Trash2 className="size-4" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">
        Addresses are never sent to AI models: the support agent sees messages only. Delete an address here when
        someone asks to be removed.
      </p>
      <ErrorNote error={remove.error || reply.error || exportError} />
    </Card>
  );
}

function Drafts({ companyId, launchId, drafts, loading, error }: {
  companyId: string; launchId: string; drafts?: ContentDraft[]; loading: boolean; error: unknown;
}) {
  const [showClosed, setShowClosed] = useState(false);
  if (loading) return null;
  const all = drafts ?? [];
  const visible = all.filter((d) => showClosed || (d.status !== "posted" && d.status !== "discarded"));
  const closed = all.length - all.filter((d) => d.status !== "posted" && d.status !== "discarded").length;
  const posts = visible.filter((d) => d.kind === "launch_post");
  const replies = visible.filter((d) => d.kind === "support_reply");
  const invites = visible.filter((d) => d.kind === "app_invite");
  if (all.length === 0) return null;
  return (
    <Card
      title={<span className="flex items-center gap-2"><Megaphone className="size-4 text-slate-400" /> Drafts to send</span>}
      action={closed > 0 && (
        <button className="text-xs text-slate-400 hover:text-slate-200" onClick={() => setShowClosed((v) => !v)}>
          {showClosed ? "Hide" : "Show"} posted and discarded ({closed})
        </button>
      )}
    >
      <p className="mb-4 text-sm text-slate-400">
        Nothing here is posted or sent automatically. Edit a draft, copy it, post it yourself, then mark it posted
        (adding the post's link helps the next review).
      </p>
      <ErrorNote error={error} />
      <div className="space-y-6">
        {invites.length > 0 && (
          <Section title="Invitation to the waitlist">
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">{invites.map((d) => <DraftCard key={d.id} companyId={companyId} launchId={launchId} draft={d} />)}</div>
          </Section>
        )}
        {posts.length > 0 && (
          <Section title="Launch posts">
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">{posts.map((d) => <DraftCard key={d.id} companyId={companyId} launchId={launchId} draft={d} />)}</div>
          </Section>
        )}
        {replies.length > 0 && (
          <Section title="Replies to waitlist messages">
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">{replies.map((d) => <DraftCard key={d.id} companyId={companyId} launchId={launchId} draft={d} />)}</div>
          </Section>
        )}
        {visible.length === 0 && <p className="text-sm text-slate-500">Every draft has been posted or discarded.</p>}
      </div>
    </Card>
  );
}

function DraftCard({ companyId, launchId, draft }: { companyId: string; launchId: string; draft: ContentDraft }) {
  const [title, setTitle] = useState(draft.title);
  const [body, setBody] = useState(draft.body);
  const [postedUrl, setPostedUrl] = useState("");
  const [marking, setMarking] = useState(false);
  const [copied, setCopied] = useState(false);
  useEffect(() => { setTitle(draft.title); setBody(draft.body); }, [draft.title, draft.body]);
  const update = useAction((patch: object) => api(`/companies/${companyId}/launches/${launchId}/drafts/${draft.id}`, { method: "PATCH", body: patch }), companyId);
  const open = draft.status === "draft" || draft.status === "approved";
  const dirty = title !== draft.title || body !== draft.body;
  const reply = draft.kind === "support_reply";
  const invite = draft.kind === "app_invite";
  const email = reply || invite;
  const copy = async () => {
    const text = [title, body].filter(Boolean).join("\n\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      window.prompt("Copy the draft:", text);
    }
  };
  const edits = dirty ? { title, body } : {};
  return (
    <article className="flex min-w-0 flex-col gap-3 rounded-lg bg-slate-950/50 p-3 ring-1 ring-slate-800">
      <header className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-slate-100">{reply ? "Reply" : invite ? "Email" : CHANNEL[draft.channel] ?? humanize(draft.channel)}</span>
        {draft.target && <span className="truncate text-xs text-slate-400">{reply ? `to ${draft.recipient ?? "a deleted signup"}` : draft.target}</span>}
        <span className="ml-auto flex items-center gap-1.5">
          <SimBadge show={isSimulated(draft.body) || isSimulated(draft.title)} />
          <Badge tone={STATUS_TONE[draft.status]}>{humanize(draft.status)}</Badge>
        </span>
      </header>
      {reply && draft.recipient && (
        <p className="text-xs text-slate-500">Send from your own email to <span className="font-mono text-slate-300">{draft.recipient}</span>.</p>
      )}
      {invite && (
        <p className="text-xs text-slate-500">
          Send from your own email with the waitlist in BCC, so people don't see each other's addresses. The CSV button
          in the Waitlist card downloads them.
        </p>
      )}
      {(draft.title || open) && (
        <input aria-label="Title" className={inputClass} value={title} readOnly={!open} maxLength={300}
          placeholder={email ? "Subject" : "Title (if the channel has one)"} onChange={(e) => setTitle(e.target.value)} />
      )}
      <textarea aria-label="Body" className={inputClass + " min-h-40 font-[inherit] leading-relaxed"} value={body} readOnly={!open}
        maxLength={20000} onChange={(e) => setBody(e.target.value)} />
      {draft.notes && <p className="text-xs text-slate-400"><span className="font-medium text-slate-300">Notes: </span>{stripSim(draft.notes)}</p>}
      {draft.link && !reply && <p className="truncate font-mono text-xs text-slate-500" title="Tracked link">{draft.link}</p>}
      {draft.posted_url && (
        <a href={draft.posted_url} target="_blank" rel="noreferrer" className="flex min-w-0 items-center gap-1 text-xs text-indigo-300 hover:text-indigo-200">
          <span className="truncate">{draft.posted_url}</span> <ExternalLink className="size-3 shrink-0" />
        </a>
      )}
      {open && marking && (
        <form className="flex flex-wrap gap-2" onSubmit={(e) => {
          e.preventDefault();
          update.mutate({ ...edits, status: "posted", ...(postedUrl.trim() ? { posted_url: postedUrl.trim() } : {}) },
            { onSuccess: () => setMarking(false) });
        }}>
          <input type="url" aria-label="Link to the post" className={inputClass + " min-w-0 flex-1"} value={postedUrl}
            placeholder={email ? "Optional" : "Link to your post (optional)"} pattern="https?://\S+" onChange={(e) => setPostedUrl(e.target.value)} />
          <Button type="submit" busy={update.isPending}><Send className="size-4" /> Mark {email ? "sent" : "posted"}</Button>
          <Button type="button" variant="ghost" onClick={() => setMarking(false)}>Cancel</Button>
        </form>
      )}
      <footer className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" className="px-2.5 py-1 text-xs" onClick={copy}>
          {copied ? <Check className="size-3.5" /> : <ClipboardCopy className="size-3.5" />} {copied ? "Copied" : "Copy"}
        </Button>
        {open && dirty && (
          <Button variant="secondary" className="px-2.5 py-1 text-xs" busy={update.isPending} onClick={() => update.mutate(edits)}>Save edits</Button>
        )}
        {draft.status === "draft" && (
          <Button variant="secondary" className="px-2.5 py-1 text-xs" busy={update.isPending} onClick={() => update.mutate({ ...edits, status: "approved" })}>Approve</Button>
        )}
        {open && !marking && (
          <Button className="px-2.5 py-1 text-xs" onClick={() => setMarking(true)}>Mark {email ? "sent" : "posted"}</Button>
        )}
        {open && (
          <Button variant="ghost" className="ml-auto px-2.5 py-1 text-xs text-slate-400" busy={update.isPending}
            onClick={() => update.mutate({ status: "discarded" })}>Discard</Button>
        )}
        {!open && (
          <span className="text-xs text-slate-500">{draft.status === "posted" ? `Marked ${email ? "sent" : "posted"} ${ago(draft.posted_at)}` : "Discarded"}</span>
        )}
        {!open && (
          <Button variant="ghost" className="ml-auto px-2.5 py-1 text-xs text-slate-400" busy={update.isPending}
            onClick={() => update.mutate({ status: "draft" })}>Reopen</Button>
        )}
      </footer>
      <ErrorNote error={update.error} />
    </article>
  );
}

function PlanCard({ launch }: { launch: Launch }) {
  const p = launch.plan;
  return (
    <Card title={<span className="flex items-center gap-2"><Rocket className="size-4 text-slate-400" /> Launch plan <SimBadge show={isSimulated(p.positioning)} /></span>}>
      <div className="space-y-5">
        <Section title="Positioning"><p className="text-sm text-slate-300">{stripSim(p.positioning)}</p></Section>
        <div className="grid gap-5 sm:grid-cols-2">
          <Section title="Audience"><p className="text-sm text-slate-300">{stripSim(p.target_audience)}</p></Section>
          <Section title="Key message"><p className="text-sm text-slate-300">{stripSim(p.key_message)}</p></Section>
        </div>
        {p.channels && p.channels.length > 0 && (
          <Section title="Channels">
            <ul className="space-y-2">
              {p.channels.map((c, i) => (
                <li key={i} className="rounded-lg bg-slate-950/50 p-3 text-sm">
                  <span className="font-medium text-slate-200">{CHANNEL[c.channel] ?? humanize(c.channel)}</span>
                  <span className="ml-2 text-slate-400">{stripSim(c.target)}</span>
                  <p className="mt-1 text-slate-400">{stripSim(c.rationale)}</p>
                </li>
              ))}
            </ul>
          </Section>
        )}
        <div className="grid gap-5 sm:grid-cols-2">
          <Section title="30-day targets">
            <p className="text-sm tabular-nums text-slate-300">{(p.visit_goal ?? 0).toLocaleString("en-GB")} visits · {(p.signup_goal ?? 0).toLocaleString("en-GB")} signups</p>
          </Section>
          <Section title="Success criteria"><List items={p.success_criteria?.map(stripSim)} /></Section>
        </div>
        <Section title="Risks"><List items={p.risks?.map(stripSim)} /></Section>
      </div>
    </Card>
  );
}

function Preview({ companyId, launch }: { companyId: string; launch: Launch }) {
  const [show, setShow] = useState(launch.status === "awaiting_approval");
  const preview = useQuery({
    queryKey: ["company", companyId, "launch-preview", launch.id, launch.updated_at],
    queryFn: () => api<{ html: string }>(`/companies/${companyId}/launches/${launch.id}/preview`),
    enabled: show,
  });
  return (
    <Card
      title={<span className="flex items-center gap-2"><Eye className="size-4 text-slate-400" /> Landing page preview</span>}
      action={<Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => setShow((s) => !s)}>{show ? "Hide" : "Show"}</Button>}
    >
      {!show ? (
        <p className="text-sm text-slate-400">
          “{stripSim(launch.landing_copy.headline)}” — open the preview to read the whole page as visitors will see it.
        </p>
      ) : preview.isLoading ? <Spinner /> : preview.error ? <ErrorNote error={preview.error} /> : (
        <div className="space-y-2">
          {/* No scripts, forms or same-origin access inside the frame: the preview is display only. */}
          <iframe title="Landing page preview" sandbox="" srcDoc={preview.data?.html}
            className="h-[640px] w-full rounded-lg bg-white ring-1 ring-slate-700" />
          <p className="text-xs text-slate-500">The form is inactive in the preview. {launch.site_url ? "The live page may lag behind by a minute after a change." : ""}</p>
        </div>
      )}
    </Card>
  );
}
