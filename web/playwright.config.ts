import { generateKeyPairSync, randomBytes } from "node:crypto";
import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

import { LEAD, STAFF, staffHash } from "./e2e/staff";

/**
 * End-to-end tests against the real stack: the MCP server, the agent API and this app, on a
 * migrated and seeded database (`make e2e` does that first). Only the model is played, from
 * the demo scripts in `config/scripted/` (LLM_MODE=scripted), so a run costs nothing.
 */

const ROOT = path.resolve(__dirname, "..");
const PORTS = { mcp: 8101, api: 8100, web: 3100 };
const API_URL = `http://127.0.0.1:${PORTS.api}`;
const WEB_URL = `http://127.0.0.1:${PORTS.web}`;

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set; run the tests with \`make e2e\``);
  return value;
}

/** Fresh keys per run; only the servers use them. The MCP server gets only the public key. */
const tokenKeys = generateKeyPairSync("ec", {
  namedCurve: "P-256",
  privateKeyEncoding: { type: "pkcs8", format: "pem" },
  publicKeyEncoding: { type: "spki", format: "pem" },
});
const sessionKey = randomBytes(32).toString("hex");

/** Settings both Python processes read; the model IDs are never called in scripted mode. */
const shared = {
  MCP_URL: `http://127.0.0.1:${PORTS.mcp}/mcp`,
  MCP_RATE_LIMIT_PER_MINUTE: "600",
  AGENT_MODE: "multi",
  ROUTER_MODEL: "scripted",
  SUPPORT_MODEL: "scripted",
  ACTIONS_MODEL: "scripted",
  ESCALATION_MODEL: "scripted",
  LLM_MODE: "scripted",
  LLM_SCRIPTS_DIR: "config/scripted",
  LLM_TIMEOUT_SECONDS: "60",
  LLM_MAX_RETRIES: "0",
  MAX_TOOL_CALLS_PER_TURN: "12",
  MAX_TOOL_CALLS_PER_CONVERSATION: "40",
  MAX_HANDOFFS_PER_TURN: "4",
  MAX_COST_PER_CONVERSATION_USD: "0.50",
  MAX_TURN_SECONDS: "60",
  APPROVAL_LEAD_MINUTES: "30",
  CONTEXT_COMPACT_TURNS: "8",
  CONTEXT_COMPACT_TOKENS: "20000",
  DAILY_BUDGET_USD: "10",
  WRITE_TOOLS_ENABLED: "true",
  AGENT_ENABLED: "true",
  MAX_MESSAGE_CHARS: "2000",
  CHAT_RATE_LIMIT_PER_MINUTE: "30",
  INJECTION_SCORE_THRESHOLD: "0.6",
  MAX_REPLY_CHARS: "1200",
  STORE_LINK_DOMAINS: '["harborandpine.example"]',
  ANTHROPIC_API_KEY: "",
  OPENAI_API_KEY: "",
};

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.spec.ts",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: WEB_URL, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      name: "mcp",
      command: "uv run python -m relay_support_agents.mcp_server",
      cwd: ROOT,
      port: PORTS.mcp,
      env: {
        ...shared,
        DATABASE_URL: required("E2E_MCP_DATABASE_URL"),
        MCP_TOKEN_PUBLIC_KEY: tokenKeys.publicKey,
      },
      reuseExistingServer: false,
      stdout: "pipe",
      timeout: 60_000,
    },
    {
      name: "api",
      command: "uv run python -m relay_support_agents.api",
      cwd: ROOT,
      url: `${API_URL}/healthz`,
      env: {
        ...shared,
        DATABASE_URL: required("E2E_API_DATABASE_URL"),
        API_URL,
        API_SESSION_KEY: sessionKey,
        MCP_TOKEN_PRIVATE_KEY: tokenKeys.privateKey,
        API_SESSION_MINUTES: "60",
        STAFF_ACCOUNTS: JSON.stringify({
          [STAFF.username]: staffHash(STAFF),
          [LEAD.username]: staffHash(LEAD),
        }),
        STAFF_LEADS: JSON.stringify([LEAD.username]),
        DEMO_PERSONAS: '["C-101", "C-104", "C-105"]',
        WEB_ORIGINS: JSON.stringify([WEB_URL]),
        CODE_DELIVERY: "demo",
      },
      reuseExistingServer: false,
      stdout: "pipe",
      timeout: 60_000,
    },
    {
      name: "web",
      command: `npm run build && npm run start -- --hostname 127.0.0.1 --port ${PORTS.web}`,
      url: WEB_URL,
      env: { NEXT_PUBLIC_API_URL: API_URL, API_URL },
      reuseExistingServer: false,
      timeout: 240_000,
    },
  ],
});
