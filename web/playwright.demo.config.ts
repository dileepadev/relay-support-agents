import { defineConfig, type PlaywrightTestConfig } from "@playwright/test";

import base from "./playwright.config";
import { VIEW } from "./demo/stage";

/**
 * Records the demo video (`make demo-video`): the end-to-end stack from `playwright.config.ts`
 * (real servers, scripted model, no cost), played slowly, with video on. The demo also resets
 * the store from the Ops view, so the API gets the owner connection the reset needs.
 */

const resetUrl = process.env.DEMO_RESET_DATABASE_URL;
if (!resetUrl) throw new Error("DEMO_RESET_DATABASE_URL is not set; record with `make demo-video`");

type Server = Exclude<PlaywrightTestConfig["webServer"], undefined | unknown[]>;

const servers = (base.webServer as Server[]).map((server) =>
  server.name === "api" ? { ...server, env: { ...server.env, DEMO_RESET_DATABASE_URL: resetUrl } } : server,
);

export default defineConfig({
  ...base,
  testDir: "./demo",
  outputDir: "./demo-results/raw",
  reporter: "list",
  use: { ...base.use, trace: "off", video: { mode: "on", size: VIEW } },
  projects: [{ name: "chromium", use: { browserName: "chromium", viewport: VIEW } }],
  webServer: servers,
});
