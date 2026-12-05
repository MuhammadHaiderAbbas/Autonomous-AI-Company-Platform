// Hands the ACOS agents' runner its credentials, so they never have to be copied into GitHub (docs/SERVERLESS.md).
//
// The Agents workflow asks GitHub for an OpenID Connect token, which GitHub signs and which says which repository,
// workflow, branch and event the job runs for. This function accepts the token only if GitHub signed it for this
// audience and it comes from the one workflow file, on the one branch, of the one repository named in Supabase Vault.
// Then it returns the secrets the runner needs, read from Vault.
//
// Forks have another repository id, pull requests run on another ref, and a token cannot be forged or reused for
// another audience, so only a run of the repository's own Agents workflow on its default branch gets the secrets.
// Deployed with JWT verification off: the GitHub token is the authentication.
//
// Vault entries read (all optional except the first four):
//   acos_runner_repository_id, acos_runner_workflow_ref   who may ask
//   acos_app_password, acos_secrets_key                   the database role's password, the encryption key
//   acos_registration_code                                the code the owner types once in the dashboard
//   acos_gemini_api_key, acos_groq_api_key, acos_anthropic_api_key, acos_openai_api_key   AI keys

import { createRemoteJWKSet, jwtVerify } from "npm:jose@5.9.6";
import postgres from "npm:postgres@3.4.5";

const ISSUER = "https://token.actions.githubusercontent.com";
const AUDIENCE = "acos-runner";
const JWKS = createRemoteJWKSet(new URL(`${ISSUER}/.well-known/jwks`));
const EVENTS = new Set(["schedule", "workflow_dispatch", "push"]);
const CONFIG = ["acos_runner_repository_id", "acos_runner_workflow_ref"];
const SECRETS: Record<string, string> = {
  acos_app_password: "database_password",
  acos_secrets_key: "secrets_key",
  acos_registration_code: "registration_code",
  acos_gemini_api_key: "gemini_api_key",
  acos_groq_api_key: "groq_api_key",
  acos_anthropic_api_key: "anthropic_api_key",
  acos_openai_api_key: "openai_api_key",
};
const REQUIRED = ["database_password", "secrets_key", "registration_code"];

function reply(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
  });
}

async function readVault(names: string[]): Promise<Map<string, string>> {
  const url = Deno.env.get("SUPABASE_DB_URL");
  if (!url) throw new Error("SUPABASE_DB_URL is not set");
  const sql = postgres(url, { prepare: false, max: 1, idle_timeout: 5, connect_timeout: 10 });
  try {
    const rows = await sql<{ name: string; value: string | null }[]>`
      select name, decrypted_secret as value from vault.decrypted_secrets where name = any(${names})`;
    return new Map(rows.filter((r) => r.value).map((r) => [r.name, r.value!.trim()]));
  } finally {
    await sql.end({ timeout: 5 });
  }
}

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return reply(405, { error: "POST a GitHub Actions OIDC token" });
  const token = req.headers.get("x-github-oidc-token") ?? "";
  if (!token || token.length > 8000) return reply(401, { error: "missing token" });

  let claims: Record<string, unknown>;
  try {
    ({ payload: claims } = await jwtVerify(token, JWKS, {
      issuer: ISSUER,
      audience: AUDIENCE,
      algorithms: ["RS256"],
      clockTolerance: 30,
    }));
  } catch (err) {
    console.warn("rejected token:", (err as Error).name);
    return reply(401, { error: "invalid token" });
  }

  let vault: Map<string, string>;
  try {
    vault = await readVault([...CONFIG, ...Object.keys(SECRETS)]);
  } catch (err) {
    console.error("vault read failed:", (err as Error).message);
    return reply(500, { error: "could not read the credentials" });
  }

  const repositoryId = vault.get("acos_runner_repository_id");
  const workflowRef = vault.get("acos_runner_workflow_ref");
  if (!repositoryId || !workflowRef) return reply(503, { error: "the runner is not configured in Vault" });
  const branch = workflowRef.slice(workflowRef.lastIndexOf("@") + 1);
  const problems = [
    String(claims.repository_id) !== repositoryId && "repository",
    claims.workflow_ref !== workflowRef && "workflow",
    claims.job_workflow_ref !== workflowRef && "job workflow",
    claims.ref !== branch && "branch",
    !EVENTS.has(String(claims.event_name)) && "event",
  ].filter(Boolean);
  if (problems.length) {
    console.warn("token from elsewhere:", problems.join(", "), String(claims.repository ?? ""));
    return reply(403, { error: "this workflow may not fetch the runner credentials" });
  }

  const out: Record<string, string> = {};
  for (const [name, key] of Object.entries(SECRETS)) {
    const value = vault.get(name);
    if (value) out[key] = value;
  }
  const missing = REQUIRED.filter((key) => !out[key]);
  if (missing.length) return reply(503, { error: `missing in Vault: ${missing.join(", ")}` });
  console.log("credentials sent to run", String(claims.run_id ?? ""), String(claims.event_name ?? ""));
  return reply(200, out);
});
