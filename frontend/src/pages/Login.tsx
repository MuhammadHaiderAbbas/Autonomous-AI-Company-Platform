import { useEffect, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import { Bot } from "lucide-react";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Field, inputClass } from "../components/ui";

export default function Login() {
  const { signIn } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [registration, setRegistration] = useState<{ open: boolean; code_required: boolean } | null>(null);
  useEffect(() => {
    api<{ open: boolean; code_required: boolean }>("/auth/registration").then(setRegistration).catch(() => setRegistration(null));
  }, []);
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

  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex flex-col items-center text-center">
          <div className="flex size-12 items-center justify-center rounded-2xl bg-indigo-600/20 ring-1 ring-indigo-500/40">
            <Bot className="size-6 text-indigo-300" />
          </div>
          <h1 className="mt-4 text-xl font-semibold text-slate-50">ACOS</h1>
          <p className="mt-1 text-sm text-slate-400">Autonomous Company Operating System</p>
        </div>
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
        {(mode === "register" || registration?.open !== false) && <p className="mt-4 text-center text-sm text-slate-500">
          {mode === "login" ? "First time here? " : "Already have an account? "}
          <button className="text-indigo-300 hover:text-indigo-200" onClick={() => setMode(mode === "login" ? "register" : "login")}>
            {mode === "login" ? "Create the owner account" : "Sign in"}
          </button>
        </p>}
      </div>
    </div>
  );
}
