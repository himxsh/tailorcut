#!/usr/bin/env node
// Thin launcher: Tailorcut is a Python package (PyPI: tailorcut). This runs the same version
// through uvx (preferred) or pipx, so `npx tailorcut ...` and `npx tailorcut mcp` just work.
"use strict";
const { spawnSync, spawn } = require("node:child_process");
const VERSION = require("../package.json").version;
const args = process.argv.slice(2);

function has(cmd) {
  const probe = process.platform === "win32" ? "where" : "which";
  return spawnSync(probe, [cmd], { stdio: "ignore" }).status === 0;
}

let cmd, cmdArgs;
if (has("uvx")) {
  cmd = "uvx";
  cmdArgs = ["--from", `tailorcut==${VERSION}`, "tailorcut", ...args];
} else if (has("pipx")) {
  cmd = "pipx";
  cmdArgs = ["run", "--spec", `tailorcut==${VERSION}`, "tailorcut", ...args];
} else {
  console.error(
    "tailorcut needs Python 3.12+ with uv (recommended) or pipx.\n" +
    "  Install uv:  curl -LsSf https://astral.sh/uv/install.sh | sh\n" +
    "  Or:          pip install tailorcut"
  );
  process.exit(1);
}

const child = spawn(cmd, cmdArgs, { stdio: "inherit" });
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
child.on("exit", (code, signal) => (signal ? process.kill(process.pid, signal) : process.exit(code ?? 1)));
