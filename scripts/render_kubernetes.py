"""Render immutable, separate migration and application bundles. No cluster access."""

import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "infra" / "kubernetes"
PLACEHOLDER = "aetheris.invalid/control-plane:replace"


def render(image):
    if not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}", image
    ):
        raise ValueError("Use a registry, repository and immutable SHA-256 image digest")
    result = {}
    for name, path, count in [("migration", ROOT / "migration", 1), ("runtime", ROOT, 3)]:
        bundle = subprocess.run(
            ["kubectl", "kustomize", str(path)],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
        if bundle.count(PLACEHOLDER) != count:
            raise ValueError("Check every image reference before deployment")
        result[name] = bundle.replace(PLACEHOLDER, image)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    bundles = render(args.image)
    args.destination.mkdir(parents=True, exist_ok=False)
    for stage, text in bundles.items():
        (args.destination / (stage + ".yaml")).write_text(text, encoding="utf-8")
