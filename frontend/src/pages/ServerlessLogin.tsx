import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, Bot, KeyRound, LoaderCircle } from "lucide-react";
import { useAuth } from "../lib/auth";
import { PAGES_BUILD } from "../lib/api";
import {
  claimOwner,
  currentEmail,
  getDashboardSession,
  runnerPhase,
  signInWithPassword,
  signOutLocally,
  signUp,
  type DashboardSession,
} from "../lib/supabase";
import { Button, ErrorNote, Field, inputClass } from "../components/ui";

/** Sign-in for serverless mode: a Supabase Auth account, linked once to ACOS with the registration code. */
export default function ServerlessLogin() {
  const { adopt } = useAuth();
  const [step, setStep] = useState<"sign-in" | "link">("sign-in");
  const [session, setSession] = useState<DashboardSession | null>(null);
  const [error, setError] = useState<unknown>(null);

  // The dashboard's own "token" is only a signed-in flag here: requests use the Supabase session (lib/supabase.ts).
  const check = useCallback(async () => {
    const s = await getDashboardSession();
    setSession(s);
    if (s.linked) adopt("supabase");
    else setStep("link");
    return s;
  }, [adopt]);

  const signedIn = async () => {
    setError(null);
    await check();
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
        {step === "sign-in" ? (
          <SignIn onSignedIn={signedIn} />
        ) : (
          <LinkAccount session={session} onCheck={check} error={error}
            onSignOut={() => { signOutLocally(); setSession(null); setStep("sign-in"); }} />
        )}
        <p className="mt-4 text-center text-xs leading-relaxed text-slate-500">
          This ACOS has no server: your data is in Supabase and the agents run on GitHub Actions. You stay signed in
          until you close or reload this page.
        </p>
      </div>
    </div>
  );
}

function SignIn({ onSignedIn }: { onSignedIn: () => Promise<void> }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "register") {
        const s = await signUp(email, password);
        if (!s) {  // the project asks new accounts to confirm their email first
          setNotice("Check your inbox for a confirmation email, confirm your address, then sign in here.");
          setMode("login");
          return;
        }
        await onSignedIn();
      } else {
        await signInWithPassword(email, password);
        await onSignedIn();
      }
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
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
        {notice && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200">{notice}</div>
        )}
        <ErrorNote error={error} />
        <Button type="submit" busy={busy} className="w-full">
          {mode === "login" ? "Sign in" : "Create account"}
        </Button>
      </form>
      <p className="mt-4 text-center text-sm text-slate-500">
        {mode === "login" ? "First time here? " : "Already have an account? "}
        <button className="text-indigo-300 hover:text-indigo-200" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(null); }}>
          {mode === "login" ? "Create an account" : "Sign in"}
        </button>
      </p>
    </>
  );
}

function LinkAccount({ session, onCheck, onSignOut, error: outerError }: {
  session: DashboardSession | null;
  onCheck: () => Promise<DashboardSession>;
  onSignOut: () => void;
  error: unknown;
}) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(outerError);
  const claim = session?.claim;
  const waiting = claim?.status === "pending";

  // While the runner checks the code, look again every few seconds.
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => {
      void onCheck().catch(setError);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [waiting, onCheck]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await claimOwner(code);
      await onCheck();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const phase = session ? runnerPhase(session.runner) : "asleep";
  return (
    <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
      <div>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <KeyRound className="size-4 text-indigo-300" /> Link your account
        </h2>
        <p className="mt-1 text-sm text-slate-400">
          Signed in as <span className="text-slate-200">{session?.email || currentEmail()}</span>. Enter the
          registration code to become this ACOS's owner. It is in Supabase Vault as{" "}
          <span className="font-mono text-slate-300">acos_registration_code</span> (or the REGISTRATION_CODE repository
          secret, if you set one).
        </p>
      </div>
      {waiting ? (
        <div className="flex gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-3 text-sm text-slate-300">
          <LoaderCircle className="mt-0.5 size-4 shrink-0 animate-spin text-indigo-300" />
          <span>
            Checking the code. The agents' runner does this on GitHub Actions
            {phase === "working" ? ", which is running now."
              : ", which starts within a few minutes, or at its next scheduled run if the dashboard cannot wake it."}
          </span>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          {claim?.status === "rejected" && <ErrorNote error={claim.error} />}
          <Field label="Registration code">
            <input className={inputClass + " font-mono"} type="password" required autoComplete="off" value={code}
              onChange={(e) => setCode(e.target.value)} />
          </Field>
          <ErrorNote error={error} />
          <Button type="submit" busy={busy} className="w-full">Link account</Button>
        </form>
      )}
      <button className="text-sm text-slate-500 hover:text-slate-300" onClick={onSignOut}>Use another account</button>
    </div>
  );
}
