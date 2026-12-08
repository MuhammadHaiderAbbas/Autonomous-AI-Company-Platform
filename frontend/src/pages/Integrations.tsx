import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlarmClock, CreditCard, GitBranch } from "lucide-react";
import { api } from "../lib/api";
import {
  SERVERLESS, getDashboardSession, runnerRepository, setWakeToken, wakeProblem, wakeTokenState,
} from "../lib/supabase";
import { keys, useGitHub, useStripe } from "../lib/queries";
import type { GitHubIntegration, StripeIntegration } from "../lib/types";
import { when } from "../lib/format";
import { Badge, Button, Card, ErrorNote, Field, PageHeader, Spinner, inputClass } from "../components/ui";

const FINE_GRAINED = [
  ["Administration", "Read and write", "create a repository for each product"],
  ["Contents", "Read and write", "push branches and commits"],
  ["Pull requests", "Read and write", "open, update and merge pull requests"],
  ["Workflows", "Read and write", "add the CI workflow when a repository is created"],
  ["Checks", "Read-only", "read CI results"],
  ["Actions", "Read-only", "read CI logs so agents can fix failures"],
  ["Pages", "Read and write", "publish each product's landing page with GitHub Pages"],
] as const;

const STRIPE_PERMISSIONS = [
  ["Products", "Write", "create the product each offer sells"],
  ["Prices", "Write", "create the offer's one-time price"],
  ["Payment Links", "Write", "create the Buy link, and switch it off when you stop selling"],
  ["Checkout Sessions", "Read", "read completed, paid checkouts: this is where revenue comes from"],
  ["Refunds", "Read", "take refunds off revenue"],
  ["Disputes", "Read", "take chargebacks off revenue"],
] as const;

function StripeCard() {
  const stripe = useStripe();
  const qc = useQueryClient();
  const [key, setKey] = useState("");
  const refresh = (data: StripeIntegration) => {
    qc.setQueryData(keys.stripe, data);
    void qc.invalidateQueries({ queryKey: ["company"] });
  };
  const connect = useMutation({
    mutationFn: (value: string) => api<StripeIntegration>("/integrations/stripe", { method: "PUT", body: { key: value } }),
    onSuccess: (data) => { refresh(data); setKey(""); },
  });
  const disconnect = useMutation({
    mutationFn: () => api<StripeIntegration>("/integrations/stripe", { method: "DELETE" }),
    onSuccess: refresh,
  });
  const data = stripe.data;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (key.trim()) connect.mutate(key.trim());
  };
  return (
    <Card title={<span className="flex items-center gap-2"><CreditCard className="size-4" /> Stripe</span>}
      action={data && (
        <span className="flex gap-1.5">
          {data.connected && <Badge tone={data.mode === "live" ? "running" : "queued"}>{data.mode === "live" ? "Live mode" : "Test mode"}</Badge>}
          <Badge tone={data.connected ? "approved" : "pending"}>{data.connected ? "Connected" : "Not connected"}</Badge>
        </span>
      )}>
      {stripe.isLoading ? <Spinner /> : (
        <div className="space-y-5">
          <p className="text-sm text-slate-400">
            Companies sell through Payment Links on your own Stripe account, and only after you approve each offer and
            its price. Buyers pay on Stripe's checkout page. ACOS records revenue only from what it reads back from Stripe
            with this key; agents never see the key and cannot record a payment.
          </p>
          {data?.connected && (
            <div className="flex flex-wrap items-center gap-3 rounded-lg bg-slate-950/60 p-3 text-sm">
              <span className="text-slate-300">Connected to <span className="font-medium text-slate-100">{data.account_name}</span></span>
              <span className="font-mono text-xs text-slate-500">key {data.token_hint}</span>
              <span className="text-xs text-slate-500">updated {when(data.updated_at)}</span>
              <Button variant="ghost" className="ml-auto" busy={disconnect.isPending} onClick={() => disconnect.mutate()}>Disconnect</Button>
            </div>
          )}
          {data?.connected && data.mode === "test" && (
            <p className="text-sm text-slate-400">
              Test mode: checkouts take no real money (use Stripe's test cards), and test payments are shown apart and never
              counted as revenue. Connect a live key when you are ready to sell for real.
            </p>
          )}
          {data?.warnings.map((w) => (
            <p key={w} className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">{w}</p>
          ))}
          <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
            <div className="min-w-64 flex-1">
              <Field label={data?.connected ? "Replace key" : "Restricted key"}>
                <input className={inputClass + " font-mono"} type="password" autoComplete="off" value={key}
                  placeholder="rk_test_… or rk_live_…" minLength={20} onChange={(e) => setKey(e.target.value)} />
              </Field>
            </div>
            <Button type="submit" busy={connect.isPending} disabled={key.trim().length < 20}>
              {data?.connected ? "Replace" : "Connect"}
            </Button>
          </form>
          <ErrorNote error={connect.error ?? disconnect.error} />

          <div className="space-y-2 text-sm text-slate-400">
            <h3 className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Create the key</h3>
            <p>
              In the Stripe Dashboard open <span className="text-slate-200">Developers → API keys → Create restricted key</span>{" "}
              (start in test mode), and allow only these resources, leaving everything else at None:
            </p>
            <table className="w-full text-left text-sm">
              <tbody className="divide-y divide-slate-800">
                {STRIPE_PERMISSIONS.map(([name, level, why]) => (
                  <tr key={name}>
                    <td className="py-1.5 pr-3 text-slate-200">{name}</td>
                    <td className="py-1.5 pr-3 text-slate-300">{level}</td>
                    <td className="py-1.5 text-slate-500">{why}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p>
              A secret key (<span className="font-mono text-slate-200">sk_…</span>) also works but can do anything on your
              account. Never use the publishable key. If Stripe refuses a request, the error names the permission to add.
            </p>
          </div>
        </div>
      )}
    </Card>
  );
}

const WAKE_BADGE = {
  unknown: { tone: "queued", label: "Set" },
  missing: { tone: "pending", label: "Not set" },
  working: { tone: "approved", label: "Working" },
  checking: { tone: "queued", label: "Checking…" },
  rejected: { tone: "failed", label: "Rejected by GitHub" },
} as const;

/** Serverless mode: the token that lets the dashboard start the agents (kept in Supabase Vault, not by the agents). */
function WakeTokenCard() {
  const qc = useQueryClient();
  const session = useQuery({ queryKey: ["serverless-session"], queryFn: getDashboardSession });
  const [token, setToken] = useState("");
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    mutationFn: (value: string) => setWakeToken(value),
    onSuccess: () => {
      setToken("");
      setSaved(true);
      // GitHub answers within a second or two; read it a few times.
      for (const ms of [1500, 4000, 9000]) {
        window.setTimeout(() => void qc.invalidateQueries({ queryKey: ["serverless-session"] }), ms);
      }
    },
  });
  const runner = session.data?.runner;
  const state = runner ? wakeTokenState(runner) : "unknown";
  const problem = runner ? wakeProblem(runner) : null;
  const repository = runnerRepository(runner?.run_url) ?? "this repository";
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (token.trim()) save.mutate(token.trim());
  };
  return (
    <Card title={<span className="flex items-center gap-2"><AlarmClock className="size-4" /> Wake-up token</span>}
      action={runner && <Badge tone={WAKE_BADGE[state].tone}>{WAKE_BADGE[state].label}</Badge>}>
      <div className="space-y-5" data-testid="wake-token">
        <p className="text-sm text-slate-400">
          Lets this dashboard start the agents on GitHub Actions as soon as you make a change. Without a working one,
          they start only on GitHub's schedule, which can take hours. It is kept in Supabase Vault and can only start
          the Agents workflow. It is separate from the agents' GitHub token below.
        </p>
        {saved && state === "working" && (
          <p className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200">
            GitHub accepted the token: the agents are starting.
          </p>
        )}
        {problem && (
          <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">{problem}</p>
        )}
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <div className="min-w-64 flex-1">
            <Field label={state === "missing" ? "Token" : "Replace token"}>
              <input className={inputClass + " font-mono"} type="password" autoComplete="off" value={token}
                placeholder="github_pat_…" onChange={(e) => setToken(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" busy={save.isPending} disabled={token.trim().length < 20}>Save and test</Button>
        </form>
        <ErrorNote error={save.error} />
        <div className="space-y-2 text-sm text-slate-400">
          <h3 className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Create the token</h3>
          <p>
            On GitHub open <span className="text-slate-200">Settings → Developer settings → Personal access tokens →
            Fine-grained tokens → Generate new token</span>. Set <span className="text-slate-200">Repository
            access</span> to <span className="text-slate-200">Only select repositories</span> →{" "}
            <span className="font-mono text-slate-200">{repository}</span>, and under Repository permissions set{" "}
            <span className="text-slate-200">Actions</span> to <span className="text-slate-200">Read and write</span>.
            Nothing else is needed.
          </p>
          <p>
            Regenerating a token on GitHub gives it a new value and stops the old one at once: paste the new value here.
            Changing an existing token's permissions takes effect without pasting it again.
          </p>
        </div>
      </div>
    </Card>
  );
}

export default function Integrations() {
  const github = useGitHub();
  const qc = useQueryClient();
  const [token, setToken] = useState("");
  const refresh = (data: GitHubIntegration) => qc.setQueryData(keys.github, data);
  const connect = useMutation({
    mutationFn: (value: string) => api<GitHubIntegration>("/integrations/github", { method: "PUT", body: { token: value } }),
    onSuccess: (data) => { refresh(data); setToken(""); },
  });
  const disconnect = useMutation({
    mutationFn: () => api<GitHubIntegration>("/integrations/github", { method: "DELETE" }),
    onSuccess: refresh,
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (token.trim()) connect.mutate(token.trim());
  };

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title="Integrations" subtitle="Accounts your companies' agents can use. Credentials are encrypted and never shown again." />
      {SERVERLESS && <div className="mb-6"><WakeTokenCard /></div>}
      <Card title={<span className="flex items-center gap-2"><GitBranch className="size-4" /> GitHub</span>}
        action={github.data && <Badge tone={github.data.connected ? "approved" : "pending"}>{github.data.connected ? "Connected" : "Not connected"}</Badge>}>
        {github.isLoading ? <Spinner /> : (
          <div className="space-y-5">
            <p className="text-sm text-slate-400">
              Coding agents create one repository per product under this account, push every change as a pull request,
              let GitHub Actions run the tests, and merge only after review and your approval. Nothing is built or run
              on the ACOS server itself.
              {SERVERLESS && " This is the agents' token for building products; the wake-up token above is separate."}
            </p>
            {github.data?.connected && (
              <div className="flex flex-wrap items-center gap-3 rounded-lg bg-slate-950/60 p-3 text-sm">
                <span className="text-slate-300">Connected as <span className="font-medium text-slate-100">{github.data.account_login}</span></span>
                <span className="font-mono text-xs text-slate-500">token {github.data.token_hint}</span>
                <span className="text-xs text-slate-500">updated {when(github.data.updated_at)}</span>
                <Button variant="ghost" className="ml-auto" busy={disconnect.isPending} onClick={() => disconnect.mutate()}>Disconnect</Button>
              </div>
            )}
            {github.data?.warnings.map((w) => (
              <p key={w} className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">{w}</p>
            ))}
            <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
              <div className="min-w-64 flex-1">
                <Field label={github.data?.connected ? "Replace token" : "Personal access token"}>
                  <input className={inputClass + " font-mono"} type="password" autoComplete="off" value={token}
                    placeholder="github_pat_…" minLength={20} onChange={(e) => setToken(e.target.value)} />
                </Field>
              </div>
              <Button type="submit" busy={connect.isPending} disabled={token.trim().length < 20}>
                {github.data?.connected ? "Replace" : "Connect"}
              </Button>
            </form>
            <ErrorNote error={connect.error ?? disconnect.error} />

            <div className="space-y-2 text-sm text-slate-400">
              <h3 className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Create the token</h3>
              <p>
                On GitHub open <span className="text-slate-200">Settings → Developer settings → Personal access tokens →
                Fine-grained tokens → Generate new token</span>. Choose the account (or organisation) that should own the
                product repositories, set <span className="text-slate-200">Repository access</span> to <span className="text-slate-200">All
                repositories</span> (repositories created later are only covered by this option), and give it these
                repository permissions:
              </p>
              <table className="w-full text-left text-sm">
                <tbody className="divide-y divide-slate-800">
                  {FINE_GRAINED.map(([name, level, why]) => (
                    <tr key={name}>
                      <td className="py-1.5 pr-3 text-slate-200">{name}</td>
                      <td className="py-1.5 pr-3 text-slate-300">{level}</td>
                      <td className="py-1.5 text-slate-500">{why}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                A classic token with the <span className="font-mono text-slate-200">repo</span> and{" "}
                <span className="font-mono text-slate-200">workflow</span> scopes also works, but grants more than ACOS needs.
                Set an expiry date; when it expires, paste a new token here.
              </p>
            </div>
          </div>
        )}
      </Card>
      <div className="mt-6"><StripeCard /></div>
    </div>
  );
}
