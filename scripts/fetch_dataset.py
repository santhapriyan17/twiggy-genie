"""Make sure the official dataset is present at the dataset root, verified against the official archive.

Dataset root: TWIGGY_DATA_DIR, default data/source/original. The archive has one top-level folder
(twiggy_genie_v1/); its six files are extracted flat into the dataset root, unchanged.

Usage:
  python scripts/fetch_dataset.py                       # verify the files already in the dataset root
  python scripts/fetch_dataset.py --zip PATH            # extract from a local copy of the official ZIP
  python scripts/fetch_dataset.py --download            # fetch the official ZIP (used by the container start)
A ZIP is accepted only if its SHA-256 equals the pinned official hash. Nothing is downloaded without --download.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATASET_URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
DATASET_SHA256 = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
EXPECTED = {"README.md", "dishes.csv", "dishes.json", "intents.json", "restaurants.csv", "restaurants.json"}


def data_dir() -> Path:
    return Path(os.environ.get("TWIGGY_DATA_DIR") or os.environ.get("DATASET_DIR") or REPO / "data" / "source" / "original")


def members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = {Path(n).name: z.read(n) for n in z.namelist() if not n.endswith("/")}
    if set(files) != EXPECTED:
        raise SystemExit(f"unexpected archive contents: {sorted(files)}")
    return files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", type=Path, help="local copy of the official ZIP")
    parser.add_argument("--download", action="store_true", help="download the official ZIP if the files are missing")
    args = parser.parse_args()
    target = data_dir()
    present = all((target / n).is_file() for n in EXPECTED)
    local = args.zip or next(iter(sorted((REPO / "data" / "source").glob("*twiggy_genie_v1.zip"))), None)

    if present and not args.zip:
        if local and local.is_file():
            ref = members(local.read_bytes())
            bad = [n for n in sorted(EXPECTED) if (target / n).read_bytes() != ref[n]]
            if bad:
                print(f"dataset files differ from the official archive: {bad}", file=sys.stderr)
                return 1
            print(f"dataset present at {target} and identical to {local.name}")
        else:
            print(f"dataset present at {target} (no local archive to compare against)")
        return 0
    if args.zip or (local and local.is_file()):
        data = (args.zip or local).read_bytes()
    elif args.download:
        data = urllib.request.urlopen(DATASET_URL, timeout=60).read()
    else:
        print(f"dataset missing: expected {sorted(EXPECTED)} in {target}.\n"
              f"Copy the official ZIP to data/source/ and rerun, pass --zip PATH, or use --download.", file=sys.stderr)
        return 1
    digest = hashlib.sha256(data).hexdigest()
    if digest != DATASET_SHA256:
        print(f"SHA-256 mismatch: {digest} (expected {DATASET_SHA256})", file=sys.stderr)
        return 1
    target.mkdir(parents=True, exist_ok=True)
    for name, content in members(data).items():
        (target / name).write_bytes(content)
    print(f"extracted the official dataset to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
