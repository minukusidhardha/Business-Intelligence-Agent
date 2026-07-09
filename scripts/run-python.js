/**
 * Cross-platform launcher: uses project .venv Python if present.
 */
const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");

function resolvePython() {
  const win = process.platform === "win32";
  const candidates = win
    ? [
        path.join(root, ".venv", "Scripts", "python.exe"),
        "python",
        "py",
      ]
    : [
        path.join(root, ".venv", "bin", "python"),
        "python3",
        "python",
      ];

  for (const candidate of candidates) {
    if (candidate === "python" || candidate === "python3" || candidate === "py") {
      return candidate;
    }
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return win ? "python" : "python3";
}

function runPython(args, { inheritEnv = true } = {}) {
  const python = resolvePython();
  const child = spawn(python, args, {
    cwd: root,
    stdio: "inherit",
    shell: process.platform === "win32",
    env: inheritEnv ? process.env : process.env,
  });

  child.on("exit", (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code ?? 1);
  });

  child.on("error", (err) => {
    console.error("Failed to start Python:", err.message);
    console.error("Tip: create the venv with: python -m venv .venv && .venv\\Scripts\\pip install -r requirements.txt");
    process.exit(1);
  });
}

module.exports = { root, resolvePython, runPython };

// CLI: node scripts/run-python.js script.py [args...]
if (require.main === module) {
  const args = process.argv.slice(2);
  if (!args.length) {
    console.error("Usage: node scripts/run-python.js <script.py> [args...]");
    process.exit(1);
  }
  runPython(args);
}
