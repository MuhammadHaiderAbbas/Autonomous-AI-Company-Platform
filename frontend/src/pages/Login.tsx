import { useEffect, useState, type FormEvent } from "react";
import { api, DEFAULT_SERVER, getServer, normaliseServer, PAGES_BUILD, setServer, setToken } from "../lib/api";
import { ArrowLeft, Bot, Server, TriangleAlert } from "lucide-react";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Field, inputClass } from "../components/ui";

export default function Login() {
  const { signIn } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [registration, setRegistration] = useState<{ open: boolean; code_required: boolean } | null>(null);
  // The GitHub Pages build has no server of its own: the owner points it at their ACOS server once.
  const [server, setServerState] = useState(getServer);
  const [editingServer, setEditingServer] = useState(PAGES_BUILD && !getServer());
  useEffect(() => {
    if (editingServer) return;
    api<{ open: boolean; code_required: boolean }>("/auth/registration").then(setRegistration).catch(() => setRegistration(null));
  }, [server, editingServer]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(email, password, mode, code);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const connected = (url: string) => {
    setServer(url);
    setToken(null);
    setServerState(url);
    setEditingServer(false);
  };

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">
        {PAGES_BUILD && (
          <a href="../" className="mb-6 inline-flex items-center gap-1.5 text-sm text-slate-400 hover:text-slate-200">
            <ArrowLeft className="size-4" /> ACOS homepage
          </a>
        )}
        <div className="mb-8 flex flex-col items-center text-center">
          <div className="flex size-12 items-center justify-center rounded-2xl bg-indigo-600/20 ring-1 ring-indigo-500/40">
            <Bot className="size-6 text-indigo-300" />
          </div>
          <h1 className="mt-4 text-xl font-semibold text-slate-50">ACOS</h1>
          <p className="mt-1 text-sm text-slate-400">Autonomous Company Operating System</p>
        </div>
        {editingServer ? (
          <ConnectServer current={server} onConnected={connected} onCancel={server ? () => setEditingServer(false) : undefined} />
        ) : (<>
        {PAGES_BUILD && (
          <div className="mb-3 space-y-2">
            <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-sm">
              <Server className="size-4 shrink-0 text-slate-500" />
              <span className="shrink-0 text-slate-500">Server</span>
              <span className="min-w-0 flex-1 truncate font-medium text-slate-200" title={server}>{hostOf(server)}</span>
              <button className="shrink-0 text-indigo-300 hover:text-indigo-200" onClick={() => setEditingServer(true)}>Change</button>
            </div>
            {DEFAULT_SERVER && server !== DEFAULT_SERVER && (
              <div className="flex gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
                <span>
                  This isn't the server this dashboard was set up for ({hostOf(DEFAULT_SERVER)}). Only sign in if you
                  chose {hostOf(server)} yourself.{" "}
                  <button className="underline" onClick={() => { setServer(null); setServerState(getServer()); }}>
                    Use {hostOf(DEFAULT_SERVER)}
                  </button>
                </span>
              </div>
            )}
          </div>
        )}
        <form onSubmit={submit} className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
          <Field label="Email">
            <input className={inputClass} type="email" autoComplete="email" required value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field label="Password" hint={mode === "register" ? "At least 10 characters." : undefined}>
            <input className={inputClass} type="password" required minLength={mode === "register" ? 10 : undefined}
              autoComplete={mode === "login" ? "current-password" : "new-password"} value={password}
              onChange={(e) => setPassword(e.target.value)} />
          </Field>
          {mode === "register" && registration?.code_required && (
            <Field label="Registration code" hint="Set by whoever deployed this platform (REGISTRATION_CODE).">
              <input className={inputClass + " font-mono"} type="password" required autoComplete="off" value={code}
                onChange={(e) => setCode(e.target.value)} />
            </Field>
          )}
          <ErrorNote error={error} />
          <Button type="submit" busy={busy} className="w-full">
            {mode === "login" ? "Sign in" : "Create owner account"}
          </Button>
        </form>
        {PAGES_BUILD && (
          <p className="mt-4 text-center text-xs leading-relaxed text-slate-500">
            You stay signed in until you close or reload this page. Product apps published on GitHub Pages share this
            web address, so the dashboard doesn't store your sign-in here.
          </p>
        )}
        {(mode === "register" || registration?.open !== false) && <p className="mt-4 text-center text-sm text-slate-500">
          {mode === "login" ? "First time here? " : "Already have an account? "}
          <button className="text-indigo-300 hover:text-indigo-200" onClick={() => setMode(mode === "login" ? "register" : "login")}>
            {mode === "login" ? "Create the owner account" : "Sign in"}
          </button>
        </p>}
        </>)}
      </div>
    </div>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** Ask for the ACOS server's address and check it answers from this origin (which needs CORS on the server). */
function ConnectServer({ current, onConnected, onCancel }: {
  current: string; onConnected: (url: string) => void; onCancel?: () => void;
}) {
  const [value, setValue] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const connect = async (e: FormEvent) => {
    e.preventDefault();
    const url = normaliseServer(value);
    if (!url) {
      setError("Enter the server's web address, for example https://acos-api.onrender.com");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // A free Render server that has been asleep can take about a minute to answer.
      const res = await fetch(`${url}/api/v1/health`, { signal: AbortSignal.timeout(90_000) });
      const body = await res.json().catch(() => null);
      if (!res.ok || body?.status !== "ok") throw new Error("not ACOS");
      onConnected(url);
    } catch (err) {
      setError(err instanceof Error && err.message === "not ACOS"
        ? `${hostOf(url)} answered, but it isn't an ACOS server. Check the address.`
        : `Couldn't reach ACOS at ${hostOf(url)}. Check the address and that the server is running, and that its `
          + `CORS_ORIGINS setting includes ${window.location.origin}.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={connect} className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
      <div>
        <h2 className="text-sm font-semibold text-slate-100">Connect to your ACOS server</h2>
        <p className="mt-1 text-sm text-slate-400">
          This dashboard runs in your browser. Your companies, agents and data live on your own ACOS server.
        </p>
      </div>
      <Field label="Server address" hint="Where you deployed ACOS, such as your Render web service.">
        <input className={inputClass} type="text" inputMode="url" autoComplete="url" required autoFocus
          placeholder="https://acos-api.onrender.com" value={value} onChange={(e) => setValue(e.target.value)} />
      </Field>
      {error && <ErrorNote error={error} />}
      <div className="flex gap-2">
        <Button type="submit" busy={busy} className="flex-1">{busy ? "Connecting…" : "Connect"}</Button>
        {onCancel && <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>}
      </div>
      <p className="text-xs leading-relaxed text-slate-500">
        No server yet? Follow the{" "}
        <a className="text-indigo-300 hover:text-indigo-200" target="_blank" rel="noreferrer"
          href="https://github.com/MuhammadHaiderAbbas/Autonomous-AI-Company-Platform/blob/main/docs/DEPLOY.md">
          deployment guide
        </a>{" "}
        to run one on Render's free tier. The address is saved in this browser only.
      </p>
    </form>
  );
}
