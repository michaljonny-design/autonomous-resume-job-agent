"""Cross-platform, local bootstrap. Run from a downloaded or cloned repository."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv


def main():
    parser=argparse.ArgumentParser(description="Create a local environment and install the job agent.")
    action=parser.add_mutually_exclusive_group()
    action.add_argument("--init",action="store_true",help="Launch guided private resume and preferences setup.")
    action.add_argument("--demo",action="store_true",help="Run the fictional, offline demo after installation.")
    args=parser.parse_args()
    if sys.version_info < (3,11):
        parser.error("Python 3.11 or newer is required.")
    root=Path(__file__).resolve().parents[1]
    environment=root/".venv"
    interpreter=environment/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    try:
        if not interpreter.is_file():
            print("Creating .venv...",flush=True)
            venv.EnvBuilder(with_pip=True).create(environment)
        subprocess.run([str(interpreter),"-m","pip","install","-r",str(root/"requirements.txt")],cwd=root,check=True)
        if args.init or args.demo:
            return subprocess.run([str(interpreter),"-m","src.main","init" if args.init else "demo"],cwd=root).returncode
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Setup failed ({type(exc).__name__}). Check your Python installation and internet access.",file=sys.stderr)
        return 1
    python=".venv\\Scripts\\python.exe" if os.name=="nt" else ".venv/bin/python"
    print(f"\nInstalled. From the project folder, run:\n  {python} -m src.main init\n  {python} -m src.main validate\n  {python} -m src.main autopilot")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
