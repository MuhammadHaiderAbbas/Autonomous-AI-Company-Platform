import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { GitBranch } from "lucide-react";
import { api } from "../lib/api";
import { keys, useGitHub } from "../lib/queries";
import type { GitHubIntegration } from "../lib/types";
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
      <Card title={<span className="flex items-center gap-2"><GitBranch className="size-4" /> GitHub</span>}
        action={github.data && <Badge tone={github.data.connected ? "approved" : "pending"}>{github.data.connected ? "Connected" : "Not connected"}</Badge>}>
        {github.isLoading ? <Spinner /> : (
          <div className="space-y-5">
            <p className="text-sm text-slate-400">
              Coding agents create one repository per product under this account, push every change as a pull request,
              let GitHub Actions run the tests, and merge only after review and your approval. Nothing is built or run
              on the ACOS server itself.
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
    </div>
  );
}
