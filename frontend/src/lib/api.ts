import { ApiError, describe } from "./errors";
import { cachedGet, SERVERLESS, sendChange } from "./supabase";

const TOKEN_KEY = "acos.token";
const SERVER_KEY = "acos.server";

/** True in the build published on GitHub Pages, where the dashboard and the API live on different hosts. */
export const PAGES_BUILD = import.meta.env.VITE_PAGES === "true";

/** The server this build was made for (the ACOS_URL repository variable for the Pages build), if any. */
export const DEFAULT_SERVER = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");

/** The ACOS server this dashboard talks to: one chosen on the sign-in page, else the one it was built for. */
export function getServer(): string {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(SERVER_KEY);
  } catch {
    /* storage unavailable */
  }
  return (saved || DEFAULT_SERVER).replace(/\/+$/, "");
}

export function setServer(url: string | null): void {
  try {
    if (url) localStorage.setItem(SERVER_KEY, url.replace(/\/+$/, ""));
    else localStorage.removeItem(SERVER_KEY);
  } catch {
    /* storage unavailable */
  }
}

/** Normalise what someone typed as a server address; null when it isn't an http(s) URL. */
export function normaliseServer(input: string): string | null {
  const raw = input.trim();
  if (!raw) return null;
  try {
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    return url.origin + url.pathname.replace(/\/+$/, "").replace(/\/api\/v1$/, "");
  } catch {
    return null;
  }
}

const base = () => getServer() + "/api/v1";

// On GitHub Pages the dashboard shares its web origin with every product app the agents publish there, and those apps
// run code written by AI. Anything in localStorage or sessionStorage would be readable by them, so that build keeps the
// sign-in token in memory only: reloading the page signs you out.
// Serverless mode keeps its Supabase session in memory for the same reason (lib/supabase.ts).
const MEMORY_ONLY = PAGES_BUILD || SERVERLESS;
let memoryToken: string | null = null;
if (MEMORY_ONLY) {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable */
  }
}

export function getToken(): string | null {
  if (MEMORY_ONLY) return memoryToken;
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return memoryToken;
  }
}

export function setToken(token: string | null): void {
  memoryToken = token;
  if (MEMORY_ONLY) return;
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: the session lasts until reload */
  }
}

export { ApiError, describe };

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  if (SERVERLESS) {
    const method = init.method ?? "GET";
    return method === "GET" ? cachedGet<T>(path) : sendChange<T>(method, path, init.body);
  }
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(base() + path, {
    method: init.method ?? "GET",
    headers,
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
  });
  if (res.status === 401 && token) {
    setToken(null);
    window.dispatchEvent(new Event("acos:logout"));
  }
  if (!res.ok) {
    let message = res.statusText;
    try {
      message = describe((await res.json()).detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** Stream server-sent events with the auth header (EventSource cannot send headers). */
export async function streamEvents(
  path: string,
  onEvent: (data: unknown) => void,
  signal: AbortSignal,
  onOpen?: () => void,
): Promise<void> {
  const token = getToken();
  const res = await fetch(base() + path, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    signal,
  });
  if (!res.ok || !res.body) throw new ApiError(res.status, "Event stream unavailable");
  onOpen?.();
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    let index: number;
    while ((index = buffer.indexOf("\n\n")) !== -1) {
      const chunk = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      const data = chunk
        .split("\n")
        .filter((line) => line.startsWith("data: "))
        .map((line) => line.slice(6))
        .join("\n");
      if (data) onEvent(JSON.parse(data));
    }
  }
}

/** Download a file from the API with the auth header (a plain link cannot send it). */
export async function download(path: string, filename: string): Promise<void> {
  let blob: Blob;
  if (SERVERLESS) {
    blob = new Blob([await cachedGet<string>(path)], { type: "text/csv" });
  } else {
    const token = getToken();
    const res = await fetch(base() + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) throw new ApiError(res.status, res.statusText || "Download failed");
    blob = await res.blob();
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
