#!/bin/bash
# Install a non-overlapping hourly, per-user launchd job. No secrets in plist.
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] || { echo "macOS only"; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" && -f "$ROOT/data/master_resume.local.json" ]] || { echo "Create .venv and install your private master first."; exit 1; }
[[ $# -eq 0 || ( $# -eq 1 && "$1" == --submit ) ]] || { echo "Usage: $0 [--submit]"; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/output/autopilot"
LABEL="local.resume-job-agent.autopilot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
"$PY" - "$ROOT" "$PLIST" "${1:-}" <<'PY'
import pathlib,plistlib,sys
root,plist,flag=sys.argv[1:]
args=[root+"/.venv/bin/python","-m","src.main","autopilot"]
if flag=="--submit":
    args.append(flag)
with open(plist,"wb") as f:
    plistlib.dump({"Label":"local.resume-job-agent.autopilot","ProgramArguments":args,
        "WorkingDirectory":root,"StartInterval":3600,"RunAtLoad":True,
        "StandardOutPath":root+"/output/autopilot/launchd.log",
        "StandardErrorPath":root+"/output/autopilot/launchd-error.log"},f)
PY
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed hourly job. Mode: ${1:-prepare-only}. Logs: $ROOT/output/autopilot/"
