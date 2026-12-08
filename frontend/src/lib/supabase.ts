// Serverless mode (docs/SERVERLESS.md): no ACOS server. The owner signs in with Supabase Auth, the dashboard reads API
// responses that the agents' runner (a GitHub Actions workflow) cached in the database, and changes are left for
// the runner to carry out. Everything goes through a few database functions (backend migration 0005).
import { ApiError, describe } from "./errors";

export const SUPABASE_URL = (import.meta.env.VITE_SUPABASE_URL ?? "").replace(/\/+$/, "");
export const SUPABASE_KEY: string = import.meta.env.VITE_SUPABASE_KEY ?? "";
export const SERVERLESS = Boolean(SUPABASE_URL && SUPABASE_KEY);

interface Session {
  access_token: string;
  refresh_token: string;
  expires_at: number; // seconds since the epoch
  email: string;
}

// Kept in memory only: the dashboard shares its web address with apps the agents publish (see api.ts).
let session: Session | null = null;

function headers(token?: string): Record<string, string> {
  const h: Record<string, string> = { apikey: SUPABASE_KEY, "Content-Type": "application/json" };
  // Legacy anon keys are JWTs and go in Authorization too; new publishable keys must not.
  const bearer = token ?? (SUPABASE_KEY.startsWith("eyJ") ? SUPABASE_KEY : undefined);
  if (bearer) h.Authorization = `Bearer ${bearer}`;
  return h;
}

function authError(body: Record<string, unknown> | null, fallback: string): string {
  const text = body && (body.msg ?? body.error_description ?? body.message ?? body.error);
  return friendly(typeof text === "string" && text ? text : fallback);
}

/** Supabase Auth's terse messages, said so that the reader knows what to do next. */
function friendly(message: string): string {
  const m = message.toLowerCase();
  if (m.includes("invalid login credentials")) {
    return "Wrong email or password. If you forgot your password, use \"Forgot password?\" below.";
  }
  if (m.includes("email not confirmed")) {
    return "Confirm your email first: open the link in the email Supabase sent you, then sign in.";
  }
  if (m.includes("rate limit")) {
    return "Supabase has sent as many emails as it allows for now (its built-in email service sends only a few an " +
      "hour). Wait an hour, then try again.";
  }
  if (m.includes("invalid or has expired") || m.includes("otp_expired")) {
    return "That email link was already used or has expired: each link works once. Sign in with your password, or " +
      "use \"Forgot password?\" to get a new link.";
  }
  if (m.includes("same_password") || m.includes("should be different")) {
    return "Choose a password that is different from your old one.";
  }
  return message;
}

function keep(data: Record<string, unknown>): Session {
  const expiresIn = Number(data.expires_in ?? 3600);
  const user = (data.user ?? {}) as { email?: string };
  session = {
    access_token: String(data.access_token),
    refresh_token: String(data.refresh_token ?? ""),
    expires_at: Number(data.expires_at ?? Math.floor(Date.now() / 1000) + expiresIn),
    email: user.email ?? "",
  };
  return session;
}

async function authCall(path: string, body: object | null, token?: string, method = "POST"): Promise<Record<string, unknown>> {
  let res: Response;
  try {
    res = await fetch(`${SUPABASE_URL}/auth/v1/${path}`, {
      method, headers: headers(token), body: body === null ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Couldn't reach Supabase. Check your connection and try again.");
  }
  const data = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (!res.ok) throw new ApiError(res.status, authError(data, res.statusText || "Sign-in failed"));
  return data ?? {};
}

export async function signInWithPassword(email: string, password: string): Promise<Session> {
  return keep(await authCall("token?grant_type=password", { email, password }));
}

/** This page's address, where Supabase's emails link back to. Supabase must allow it (Authentication → URL
 * Configuration → Redirect URLs); otherwise its links go to the project's Site URL, which may be another app. */
function here(): string {
  return encodeURIComponent(window.location.origin + window.location.pathname);
}

/** Create a Supabase Auth account. Returns null when the project asks people to confirm their email first. */
export async function signUp(email: string, password: string): Promise<Session | null> {
  const data = await authCall(`signup?redirect_to=${here()}`, { email, password });
  return data.access_token ? keep(data) : null;
}

/** Email a link that opens this page signed in, to choose a new password. Supabase answers the same whether or not
 * the address has an account. */
export async function requestPasswordReset(email: string): Promise<void> {
  await authCall(`recover?redirect_to=${here()}`, { email });
}

/** Set a new password for the signed-in account (after opening a password reset link). */
export async function updatePassword(password: string): Promise<void> {
  await authCall("user", { password }, await accessToken(), "PUT");
}

export type EmailLink =
  | { kind: "recovery" } // signed in from a password reset email: choose a new password
  | { kind: "signed-in" } // signed in from a confirmation (or other) email
  | { kind: "error"; message: string }; // the link didn't work

let emailLink: EmailLink | null = null;

/** What the email link this page was opened from did, until the sign-in page has dealt with it. */
export function pendingEmailLink(): EmailLink | null {
  return emailLink;
}

export function clearEmailLink(): void {
  emailLink = null;
}

/**
 * Supabase's email links come back to this page with the result in the address: a session after the "#", or an
 * error. Take it out of the address before the router reads it (the Pages build routes with the "#" too), and keep
 * the session. Call once, before the app renders.
 */
export function takeEmailLink(): void {
  emailLink = readEmailLink();
}

function readEmailLink(): EmailLink | null {
  if (!SERVERLESS) return null;
  const hash = new URLSearchParams(window.location.hash.replace(/^#\/?/, ""));
  const query = new URLSearchParams(window.location.search);
  const found = hash.has("access_token") || hash.has("error") || hash.has("error_description") ||
    query.has("error_description");
  if (!found) return null;
  window.history.replaceState(null, "", window.location.pathname);
  const error = hash.get("error_description") ?? query.get("error_description") ?? hash.get("error");
  if (error) return { kind: "error", message: friendly(`${error} ${hash.get("error_code") ?? ""}`.trim()) };
  keep({
    access_token: hash.get("access_token"),
    refresh_token: hash.get("refresh_token"),
    expires_in: hash.get("expires_in"),
    expires_at: hash.get("expires_at") ?? undefined,
  });
  return hash.get("type") === "recovery" ? { kind: "recovery" } : { kind: "signed-in" };
}

/** Fill in the signed-in account's email (a session from an email link doesn't carry it). */
export async function loadAccount(): Promise<string> {
  const user = await authCall("user", null, await accessToken(), "GET");
  if (session) session.email = typeof user.email === "string" ? user.email : session.email;
  return session?.email ?? "";
}

export function signOutLocally(): void {
  const token = session?.access_token;
  session = null;
  if (token) void fetch(`${SUPABASE_URL}/auth/v1/logout`, { method: "POST", headers: headers(token) }).catch(() => {});
}

export function currentEmail(): string {
  return session?.email ?? "";
}

let refreshing: Promise<void> | null = null;

async function accessToken(): Promise<string> {
  if (!session) throw new ApiError(401, "Sign in first");
  if (session.expires_at - 60 < Date.now() / 1000) {
    refreshing ??= authCall("token?grant_type=refresh_token", { refresh_token: session.refresh_token })
      .then((data) => void keep(data))
      .catch(() => {
        session = null;
        window.dispatchEvent(new Event("acos:logout"));
      })
      .finally(() => (refreshing = null));
    await refreshing;
    if (!session) throw new ApiError(401, "Your session ended. Sign in again.");
  }
  return session.access_token;
}

/** Call one of ACOS's database functions. They answer {ok: false, status, error} instead of an HTTP error. */
export async function rpc<T>(name: string, body: object = {}): Promise<T> {
  const token = await accessToken();
  let res: Response;
  try {
    res = await fetch(`${SUPABASE_URL}/rest/v1/rpc/${name}`, { method: "POST", headers: headers(token), body: JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "Couldn't reach Supabase. Check your connection and try again.");
  }
  const data = (await res.json().catch(() => null)) as (Record<string, unknown> & { ok?: boolean }) | null;
  if (!res.ok || !data) {
    if (res.status === 401) window.dispatchEvent(new Event("acos:logout"));
    throw new ApiError(res.status, authError(data, "Supabase didn't accept the request"));
  }
  if (data.ok === false) {
    const status = Number(data.status ?? 500);
    if (status === 401) window.dispatchEvent(new Event("acos:logout"));
    throw new ApiError(status, String(data.error ?? "Request failed"));
  }
  return data as T;
}

export interface RunnerState {
  heartbeat_at: string | null;
  woken_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  refreshed_at: string | null;
  run_url: string;
  now: string;
  /** The latest wake-up call to GitHub (linked accounts, when the project's setup SQL has acos_ops.wake_status()). */
  wake?: WakeStatus | null;
}

export interface WakeStatus {
  token: boolean; // a wake-up token is in Supabase Vault
  at: string | null; // when the latest wake-up call was sent
  status: number | null; // GitHub's answer, once it came (pg_net keeps answers for 6 hours)
  error: string | null; // why the call failed without an answer (a timeout...)
}

export interface DashboardSession {
  email: string;
  linked: boolean;
  claim: { status: "pending" | "linked" | "rejected"; error: string; created_at: string } | null;
  runner: RunnerState;
}

export const getDashboardSession = () => rpc<DashboardSession>("acos_dashboard_session");
export const claimOwner = (code: string) => rpc<{ linked: boolean }>("acos_dashboard_claim", { code });
export const wakeRunner = () => rpc<{ woken: boolean }>("acos_dashboard_wake");
/** Store a new wake-up token (in Supabase Vault) and try it at once: GitHub's answer shows in the session. */
export const setWakeToken = (token: string) => rpc<{ ok: true }>("acos_dashboard_wake_token", { token });

/** The repository the agents run in, from the latest run's URL ("owner/name"). */
export function runnerRepository(runUrl: string | null | undefined): string | null {
  return runUrl?.match(/^https:\/\/github\.com\/([^/]+\/[^/]+)\/actions\/runs\/\d+/)?.[1] ?? null;
}

/** Whether the wake-up token works, as far as GitHub's latest answer shows. */
export function wakeTokenState(r: RunnerState): "unknown" | "missing" | "working" | "checking" | "rejected" {
  const wake = r.wake;
  if (!wake) return "unknown";
  if (!wake.token) return "missing";
  // GitHub's answer decides: runs also start on the schedule, by hand or from the previous run, without the token.
  if (wake.status !== null) return wake.status >= 200 && wake.status < 300 ? "working" : "rejected";
  if (!wake.error && wake.at && Date.parse(r.now) - Date.parse(wake.at) < 60_000) return "checking";
  return "unknown";
}

/** What the runner is doing, as the dashboard shows it. */
export function runnerPhase(r: RunnerState): "working" | "starting" | "asleep" {
  const now = Date.parse(r.now);
  const age = (t: string | null) => (t ? now - Date.parse(t) : Infinity);
  if (age(r.heartbeat_at) < 45_000) return "working";
  const woken = age(r.woken_at);
  const startedSince = r.started_at && r.woken_at && Date.parse(r.started_at) >= Date.parse(r.woken_at);
  // A run that handed over to the next one set woken_at after the latest wake-up call: that run starts without the
  // wake-up token, so it is on its way whatever GitHub said about the token.
  const handedOver = r.woken_at && r.wake?.at && Date.parse(r.woken_at) > Date.parse(r.wake.at);
  if (woken < 5 * 60_000 && !startedSince && (handedOver || !wakeProblem(r))) return "starting";
  return "asleep";
}

/** Why the dashboard cannot start the runner, if it cannot: then changes wait for GitHub's schedule. */
export function wakeProblem(r: RunnerState): string | null {
  const wake = r.wake;
  if (!wake) return null;
  if (!wake.token) {
    return "No wake-up token is set, so the agents start only on GitHub's schedule, which can take hours. " +
      "Add one on the Integrations page.";
  }
  if (!wake.at) return null;
  // GitHub's answer to the latest call counts even after a run has started: runs also start on the schedule, by
  // hand or from the previous run. A call that got no answer (a timeout) counts only until a run has started.
  const runSince = r.started_at && Date.parse(r.started_at) >= Date.parse(wake.at);
  if (wake.status === null && runSince) return null;
  if (wake.status === 401) {
    return "GitHub rejected the wake-up token: it expired, was regenerated or was revoked. Paste the new one on " +
      "the Integrations page (Wake-up token). Until then, start the agents on GitHub.";
  }
  if (wake.status === 403 || wake.status === 404) {
    return "GitHub won't let the wake-up token start the agents: it needs this repository and Actions: Read and " +
      "write. Change that on GitHub (Settings → Developer settings → Fine-grained tokens; no need to paste it " +
      "again), or paste a token that has it on the Integrations page. Until then, start the agents on GitHub.";
  }
  if (wake.status !== null && (wake.status < 200 || wake.status >= 300)) {
    return `GitHub answered ${wake.status} to the wake-up call. The agents start on GitHub's schedule instead.`;
  }
  if (wake.status === null && wake.error) {
    return `The wake-up call to GitHub failed (${wake.error}). The agents start on GitHub's schedule instead.`;
  }
  return null;
}

// --- reading and changing through the runner -------------------------------------------------------------------

type Listener = () => void;
const listeners = new Set<Listener>();
let waiting = 0; // changes and first reads waiting for the runner
let newestData: string | null = null; // when the newest cached response the dashboard showed was fetched

export function onBridgeChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function bridgeState(): { waiting: number; newestData: string | null } {
  return { waiting, newestData };
}

function changed(): void {
  listeners.forEach((l) => l());
}

function track<T>(work: Promise<T>): Promise<T> {
  waiting += 1;
  changed();
  return work.finally(() => {
    waiting -= 1;
    changed();
  });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const READ_TIMEOUT_MS = 4 * 60_000;
const CHANGE_TIMEOUT_MS = 6 * 60_000;
const NOT_RUNNING =
  "The agents' runner hasn't picked this up yet. It runs on GitHub Actions, which can take a few minutes to start; " +
  "check the repository's Agents workflow if this keeps happening.";

function parse(status: number, contentType: string, body: string | null): unknown {
  if (status === 204 || body === null || body === "") return undefined;
  if (contentType.includes("json")) return JSON.parse(body);
  return body;
}

function failure(status: number, contentType: string, body: string | null): ApiError {
  let message = "Request failed";
  try {
    const parsed = parse(status, contentType, body) as { detail?: unknown } | undefined;
    message = describe(parsed?.detail);
  } catch {
    /* not JSON */
  }
  return new ApiError(status, message);
}

interface Cached {
  pending: boolean;
  status?: number;
  content_type?: string;
  body?: string | null;
  refreshed_at?: string;
}

/** A GET through the runner's cache (waits for the runner the first time a path is asked for). */
export async function cachedGet<T>(path: string): Promise<T> {
  let result = await rpc<Cached>("acos_dashboard_get", { path });
  if (result.pending) {
    result = await track((async () => {
      void wakeRunner().catch(() => {});
      const deadline = Date.now() + READ_TIMEOUT_MS;
      let delay = 1500;
      for (;;) {
        await sleep(delay);
        const next = await rpc<Cached>("acos_dashboard_get", { path });
        if (!next.pending) return next;
        if (Date.now() > deadline) throw new ApiError(408, NOT_RUNNING);
        delay = Math.min(delay * 1.3, 5000);
      }
    })());
  }
  if (result.refreshed_at && (!newestData || result.refreshed_at > newestData)) {
    newestData = result.refreshed_at;
    changed();
  }
  const status = result.status ?? 500;
  const contentType = result.content_type ?? "";
  if (status >= 400) throw failure(status, contentType, result.body ?? null);
  return parse(status, contentType, result.body ?? null) as T;
}

/** A change (POST, PUT, PATCH, DELETE) carried out by the runner; resolves with the API's answer. */
export function sendChange<T>(method: string, path: string, body?: unknown): Promise<T> {
  return track((async () => {
    const { id } = await rpc<{ id: string }>("acos_dashboard_send", { method, path, body: body ?? null });
    const deadline = Date.now() + CHANGE_TIMEOUT_MS;
    let delay = 1000;
    for (;;) {
      await sleep(delay);
      const r = await rpc<{ done: boolean; status: number | null; body: string | null }>("acos_dashboard_result", { id });
      if (r.done) {
        const status = r.status ?? 500;
        if (status >= 400) throw failure(status, "application/json", r.body);
        return parse(status, "application/json", r.body) as T;
      }
      if (Date.now() > deadline) throw new ApiError(408, NOT_RUNNING + " Your change is saved and will still be carried out.");
      delay = Math.min(delay * 1.3, 4000);
    }
  })());
}
