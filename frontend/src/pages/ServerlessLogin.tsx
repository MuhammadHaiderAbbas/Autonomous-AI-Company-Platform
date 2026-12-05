import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, Bot, KeyRound, LoaderCircle } from "lucide-react";
import { useAuth } from "../lib/auth";
import { PAGES_BUILD } from "../lib/api";
import {
  claimOwner,
  clearEmailLink,
  currentEmail,
  getDashboardSession,
  loadAccount,
  pendingEmailLink,
  requestPasswordReset,
  runnerPhase,
  signInWithPassword,
  signOutLocally,
  signUp,
  updatePassword,
  type DashboardSession,
} from "../lib/supabase";
import { Button, ErrorNote, Field, inputClass } from "../components/ui";

/** Sign-in for serverless mode: a Supabase Auth account, linked once to ACOS with the registration code. */
export default function ServerlessLogin() {
  const { adopt } = useAuth();
  // Opened from a password reset email: choose a new password first.
  const [step, setStep] = useState<"sign-in" | "link" | "new-password">(
    () => (pendingEmailLink()?.kind === "recovery" ? "new-password" : "sign-in"));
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

  // Opened from a confirmation email: Supabase signed the account in, so carry on as after signing in.
  useEffect(() => {
    if (pendingEmailLink()?.kind !== "signed-in") return;
    clearEmailLink();
    void loadAccount().then(check).catch((err) => { setError(err); setStep("sign-in"); });
  }, [check]);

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
        {step === "new-password" ? (
          <NewPassword onDone={async () => { clearEmailLink(); await signedIn(); }}
            onCancel={() => { clearEmailLink(); signOutLocally(); setStep("sign-in"); }} />
        ) : step === "sign-in" ? (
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
  const [mode, setMode] = useState<"login" | "register" | "reset">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  // An email link that didn't work (already used, expired...) says so here.
  const [error, setError] = useState<unknown>(() => {
    const link = pendingEmailLink();
    return link?.kind === "error" ? link.message : null;
  });
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    if (pendingEmailLink()?.kind === "error") clearEmailLink();
  }, []);

  const switchTo = (next: "login" | "register" | "reset") => {
    setMode(next);
    setError(null);
    setNotice(null);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "reset") {
        await requestPasswordReset(email);
        setNotice("If there is an account for this email, Supabase has sent it a link to choose a new password. " +
          "Open the link in this browser. It can take a few minutes, and the link works once.");
        setMode("login");
        return;
      }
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
        {mode !== "reset" && (
          <Field label="Password" hint={mode === "register" ? "At least 10 characters." : undefined}>
            <input className={inputClass} type="password" required minLength={mode === "register" ? 10 : undefined}
              autoComplete={mode === "login" ? "current-password" : "new-password"} value={password}
              onChange={(e) => setPassword(e.target.value)} />
          </Field>
        )}
        {mode === "reset" && (
          <p className="text-sm text-slate-400">We'll email you a link to choose a new password.</p>
        )}
        {notice && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200">{notice}</div>
        )}
        <ErrorNote error={error} />
        <Button type="submit" busy={busy} className="w-full">
          {mode === "login" ? "Sign in" : mode === "register" ? "Create account" : "Email me a link"}
        </Button>
        {mode === "login" && (
          <button type="button" className="w-full text-center text-sm text-slate-400 hover:text-slate-200"
            onClick={() => switchTo("reset")}>
            Forgot password?
          </button>
        )}
      </form>
      <p className="mt-4 text-center text-sm text-slate-500">
        {mode === "login" ? "First time here? " : mode === "register" ? "Already have an account? " : ""}
        <button className="text-indigo-300 hover:text-indigo-200" onClick={() => switchTo(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "Create an account" : mode === "register" ? "Sign in" : "Back to sign in"}
        </button>
      </p>
    </>
  );
}

/** After opening a password reset email: Supabase signed the account in; choose the new password. */
function NewPassword({ onDone, onCancel }: { onDone: () => Promise<void>; onCancel: () => void }) {
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [email, setEmail] = useState("");
  useEffect(() => {
    void loadAccount().then(setEmail).catch(setError);
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== again) {
      setError("The two passwords are not the same.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await updatePassword(password);
      await onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6">
      <div>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <KeyRound className="size-4 text-indigo-300" /> Choose a new password
        </h2>
        {email && <p className="mt-1 text-sm text-slate-400">For <span className="text-slate-200">{email}</span>.</p>}
      </div>
      <Field label="New password" hint="At least 10 characters.">
        <input className={inputClass} type="password" required minLength={10} autoComplete="new-password"
          value={password} onChange={(e) => setPassword(e.target.value)} />
      </Field>
      <Field label="New password again">
        <input className={inputClass} type="password" required minLength={10} autoComplete="new-password"
          value={again} onChange={(e) => setAgain(e.target.value)} />
      </Field>
      <ErrorNote error={error} />
      <Button type="submit" busy={busy} className="w-full">Save password and continue</Button>
      <button type="button" className="w-full text-center text-sm text-slate-500 hover:text-slate-300" onClick={onCancel}>
        Back to sign in
      </button>
    </form>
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
