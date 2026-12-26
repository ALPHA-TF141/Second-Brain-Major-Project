#!/usr/bin/env python3
"""
Download the LongMemEval dataset and verify its SHA-256.

    python backend/scripts/download_longmemeval.py            # longmemeval_s_cleaned (277 MB)
    python backend/scripts/download_longmemeval.py oracle     # longmemeval_oracle (15 MB)

Files go to backend/data/longmemeval/ (git-ignored). The revision is pinned so
that results stay comparable if the upstream repository changes.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
BASE_URL = f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{REVISION}"
FILES = {
    "s": ("longmemeval_s_cleaned.json", "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"),
    "oracle": ("longmemeval_oracle.json", "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"),
}
DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "longmemeval"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(variant: str, target_dir: Path, base_url: str = BASE_URL) -> Path:
    name, expected = FILES[variant]
    target = target_dir / name
    if target.exists() and sha256(target) == expected:
        print(f"{target}: already downloaded, checksum OK")
        return target
    target_dir.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    url = f"{base_url.rstrip('/')}/{name}"
    print(f"downloading {url}")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(partial, "wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        received, shown = 0, 0
        for block in iter(lambda: response.read(1 << 20), b""):
            handle.write(block)
            digest.update(block)
            received += len(block)
            if total and received * 10 // total > shown:
                shown = received * 10 // total
                print(f"  {shown * 10}%", flush=True)
    if digest.hexdigest() != expected:
        partial.unlink()
        raise SystemExit(f"checksum mismatch for {name}: got {digest.hexdigest()}, expected {expected}")
    partial.replace(target)
    print(f"{target}: checksum OK")
    return target


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("variant", nargs="?", choices=sorted(FILES), default="s")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--base-url", default=BASE_URL, help="a mirror serving the same files")
    args = parser.parse_args(argv)
    download(args.variant, args.dir, args.base_url)


if __name__ == "__main__":
    sys.exit(main())
