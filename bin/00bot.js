#!/usr/bin/env node

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const packageRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const packageJson = JSON.parse(readFileSync(join(packageRoot, "package.json"), "utf8"));

if (args.length === 0 || args[0] === "--help" || args[0] === "-h") {
  console.log(`00bot-harness

Usage:
  00bot <bot-command> [options]
  00bot gate <delivery-command> [options]

Bot commands:
  doctor, init, list, design, probe, run, routine-check, transcript-check,
  lessons, export, audit, skills, auto, autopilot, factory, evolve, deliver, ui,
  tick, schedule, capture, verify

FactGate commands:
  init, check, status, version, acceptance, repair, review

Quick start:
  00bot doctor                                   check your setup and get next steps
  00bot design --from "triage new issues hourly" --dry-run
                                                 draft a bot from one sentence
  00bot probe <bot>                              verify a bot (names and prefixes work)
  00bot auto --goal "..."                        preview host vs. Factory dispatch without model calls
  00bot factory --workspace . --goal "..."       plan, build in parallel, verify and review
  00bot audit bugs --workspace .                 find new bug candidates without running project code
  00bot audit bugs --challenge                   prepare a read-only counter-review
  00bot verify bootstrap --json                  draft a project verification recipe without running it
  00bot verify plan --recipe checks.json         inspect checks before approving a run
  00bot audit ui http://localhost:3000           check desktop and mobile
  00bot audit ui --project ./mini                check the DevTools simulator
  00bot audit ui --app android --device SERIAL   check the current app screen
  00bot audit quality --diff-base main           hold new code to the standard
  00bot audit anatomy --target scene.png --json  prepare a visual review of hands and proportions
  00bot skills route --task "audit security"     choose one bounded Skill without loading all bodies
  00bot skills context --task "audit security"   load the selected Skill capsule within a char budget
  00bot evolve --workspace . --scan-only         check for reproducible failures
  00bot deliver --run-id ID --merge-branch NAME  fast-forward a local branch to a reviewed candidate
  00bot ui --workspace .                         open the local software factory console
  00bot tick --workspace .                       run one queued goal and due routines
  00bot schedule print --cron --workspace .      print a scheduling template
  00bot capture run --plan login.json            screenshot and video each step
  00bot list --json                              any command can emit raw JSON

Run 00bot <command> --help for options, or 00bot gate --help for FactGate.`);
  process.exit(0);
}

if (args[0] === "--version" || args[0] === "-V") {
  console.log(`00bot-harness ${packageJson.version}`);
  process.exit(0);
}

const isGateCommand = new Set(["gate", "factgate"]).has(args[0]);
const executable = isGateCommand
  ? join(packageRoot, "dist", "cli.js")
  : join(packageRoot, "runtime", "harness.py");
const commandArgs = isGateCommand ? args.slice(1) : args;

if (isGateCommand && !existsSync(executable)) {
  console.error("FactGate is not built. Run `pnpm build` from the 00bot-harness package root.");
  process.exit(1);
}

const command = isGateCommand ? process.execPath : "python3";
const interpreterFlags = args.find(arg => !arg.startsWith("-")) === "audit" ? ["-B"] : [];
const result = spawnSync(command, [...interpreterFlags, executable, ...commandArgs], { stdio: "inherit" });

if (result.error) {
  console.error(result.error.message);
  process.exit(1);
}

process.exit(result.status ?? 1);
