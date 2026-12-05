#!/usr/bin/env node
// `pnpm dev`: runs the agent service (Python, via uv) and the web app together.
// Both get the same random AGENT_TOKEN, so only this web app can talk to this agent.
// Ctrl+C stops both; if either one exits, the other is stopped too.
//
// 4 Dec (M5): first `wera prepare` once (migrate, seed, settle runs a dead process left running), then
// three processes: the agent API ([agent], one worker, no reload — restart by hand), the schedule in its
// own process ([sched], `wera scheduler`) and the web app ([web]). The agent and the scheduler get
// WERA_PREPARED=1 and WERA_SCHEDULER=external, so neither redoes the start-up steps and only one runs jobs.

import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const port = process.env.AGENT_PORT || "8787";
const env = {
  ...process.env,
  AGENT_TOKEN: process.env.AGENT_TOKEN || randomBytes(24).toString("hex"),
  AGENT_PORT: port,
  AGENT_URL: `http://127.0.0.1:${port}`,
};

if (spawnSync("uv", ["--version"], { stdio: "ignore" }).status !== 0) {
  console.error("WERA's agent service needs uv (https://docs.astral.sh/uv/). Install it, then run `pnpm dev` again.");
  process.exit(1);
}

// The root .env.local is read by the agent itself, but Next.js only reads env files inside apps/web, so
// the web process would never see the sign-in settings. Pass it the browser-safe ones only: the
// NEXT_PUBLIC_ keys, hosted mode and the public URL. Provider keys stay with the agent (SEC-04).
const WEB_KEYS = /^(NEXT_PUBLIC_.+|WERA_HOSTED|WERA_PUBLIC_URL)$/;

function readRootEnv() {
  const values = {};
  let text = "";
  try {
    text = readFileSync(new URL("../.env.local", import.meta.url), "utf8");
  } catch {
    return values; // no local file: the defaults apply
  }
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const at = line.indexOf("=");
    const key = line.slice(0, at).trim();
    let value = line.slice(at + 1).trim();
    if (/^(['"]).*\1$/.test(value)) value = value.slice(1, -1);
    values[key] = value; // the last line wins, as in dotenv
  }
  return values;
}

const webEnv = Object.fromEntries(Object.entries(readRootEnv()).filter(([key]) => WEB_KEYS.test(key)));

const children = [];
let stopping = false;

function start(name, color, command, args, cwd, childEnv = env) {
  const child = spawn(command, args, { cwd, env: childEnv, stdio: ["ignore", "pipe", "pipe"] });
  const tag = `\x1b[${color}m[${name}]\x1b[0m `;
  for (const stream of [child.stdout, child.stderr]) {
    let buffer = "";
    stream.on("data", (chunk) => {
      buffer += chunk;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) process.stdout.write(tag + line + "\n");
    });
  }
  child.on("exit", (code) => {
    if (!stopping) {
      console.log(`${tag}exited (${code ?? "signal"}), stopping WERA.`);
      stop(code ?? 1);
    }
  });
  children.push(child);
}

function stop(code = 0) {
  stopping = true;
  for (const child of children) if (child.exitCode === null) child.kill("SIGTERM");
  setTimeout(() => process.exit(code), 300);
}

process.on("SIGINT", () => stop(0));
process.on("SIGTERM", () => stop(0));

// 4 Dec (M5): the one-time start-up steps, before anything serves. Its output is prefixed like the rest.
function prepare() {
  return new Promise((resolve) => {
    const child = spawn("uv", ["run", "--project", "services/agent", "wera", "prepare"], {
      cwd: root,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const tag = "\x1b[33m[prep]\x1b[0m ";
    for (const stream of [child.stdout, child.stderr]) {
      let buffer = "";
      stream.on("data", (chunk) => {
        buffer += chunk;
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) process.stdout.write(tag + line + "\n");
      });
      stream.on("end", () => buffer && process.stdout.write(tag + buffer + "\n"));
    }
    child.on("error", () => resolve(1));
    child.on("exit", (code) => resolve(code ?? 1));
  });
}

const prepared = await prepare();
if (prepared !== 0) {
  console.error(`\`wera prepare\` failed (${prepared}); WERA didn't start.`);
  process.exit(prepared);
}
if (stopping) process.exit(0); // Ctrl+C during prepare

const agentEnv = { ...env, WERA_PREPARED: "1", WERA_SCHEDULER: "external", AGENT_WORKERS: "1" };
start("agent", "32", "uv", ["run", "--project", "services/agent", "wera", "serve"], root, agentEnv);
start("sched", "35", "uv", ["run", "--project", "services/agent", "wera", "scheduler"], root, agentEnv);
start(
  "web",
  "36",
  process.execPath,
  [fileURLToPath(new URL("../apps/web/node_modules/next/dist/bin/next", import.meta.url)), "dev"],
  new URL("../apps/web/", import.meta.url),
  { ...env, ...webEnv },
);
