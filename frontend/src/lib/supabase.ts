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
  return typeof text === "string" && text ? text : fallback;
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

async function authCall(path: string, body: object, token?: string): Promise<Record<string, unknown>> {
  let res: Response;
  try {
    res = await fetch(`${SUPABASE_URL}/auth/v1/${path}`, { method: "POST", headers: headers(token), body: JSON.stringify(body) });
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

/** Create a Supabase Auth account. Returns null when the project asks people to confirm their email first. */
export async function signUp(email: string, password: string): Promise<Session | null> {
  // The confirmation email links back here (when Supabase allows this address; otherwise to its Site URL).
  const back = encodeURIComponent(window.location.origin + window.location.pathname);
  const data = await authCall(`signup?redirect_to=${back}`, { email, password });
  return data.access_token ? keep(data) : null;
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

/** What the runner is doing, as the dashboard shows it. */
export function runnerPhase(r: RunnerState): "working" | "starting" | "asleep" {
  const now = Date.parse(r.now);
  const age = (t: string | null) => (t ? now - Date.parse(t) : Infinity);
  if (age(r.heartbeat_at) < 45_000) return "working";
  const woken = age(r.woken_at);
  const startedSince = r.started_at && r.woken_at && Date.parse(r.started_at) >= Date.parse(r.woken_at);
  if (woken < 5 * 60_000 && !startedSince && !wakeProblem(r)) return "starting";
  return "asleep";
}

/** Why the dashboard cannot start the runner, if it cannot: then changes wait for GitHub's schedule. */
export function wakeProblem(r: RunnerState): string | null {
  const wake = r.wake;
  if (!wake) return null;
  if (!wake.token) {
    return "No wake-up token is set, so the agents start only on GitHub's schedule, which can take hours. " +
      "Add one: docs/SERVERLESS.md, step 5.";
  }
  // Only the answer to the latest call counts, and only if no run has started since (a run means it worked).
  if (!wake.at || (r.started_at && Date.parse(r.started_at) >= Date.parse(wake.at))) return null;
  const fix = "Replace acos_dispatch_token in Supabase Vault (docs/SERVERLESS.md, step 5).";
  if (wake.status === 401) return `GitHub rejected the wake-up token: it expired or was revoked. ${fix}`;
  if (wake.status === 403 || wake.status === 404) {
    return `The wake-up token can't start this repository's workflows: it needs Actions: Read and write on this ` +
      `repository. ${fix}`;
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
