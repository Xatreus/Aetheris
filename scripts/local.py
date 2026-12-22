"""Use after installing the control-plane project with its locked dependencies."""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from sightline import cli


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs="?", default="serve", choices=["check", "serve", "lab"])
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root / "apps" / "control-plane")
    load_dotenv(root / ".env", override=False, interpolate=False)
    if os.getenv("AETHERIS_MODE", "local") != "local" or os.getenv("DATABASE_URL"):
        parser.error("Use a clean local environment without a database URL")
    if args.command == "check":
        return cli.main(["providers"])
    if args.command == "lab":
        from sightline.lab import main as lab

        return lab(["--serve"])
    import uvicorn

    uvicorn.run("sightline.main:app", host="127.0.0.1", port=8000, access_log=False)


if __name__ == "__main__":
    raise SystemExit(main())
