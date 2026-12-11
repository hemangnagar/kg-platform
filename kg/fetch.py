"""Download a pack's public dataset (resumable), check it and unpack it."""

from __future__ import annotations

import hashlib
import tarfile
from pathlib import Path

import httpx


def fetch(pack, log=print) -> Path:
    f = pack.meta.fetch
    if not f:
        raise SystemExit(f"pack {pack.name} has nothing to fetch")
    dest_dir = pack.data_path(f.dest)
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive = dest_dir / Path(f.url).name
    part = archive.with_name(archive.name + ".part")
    if not archive.exists():
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        log(f"downloading {f.url} ({f.approx_size or 'size unknown'}) to {archive}")
        with httpx.stream("GET", f.url, headers=headers, follow_redirects=True, timeout=60) as r:
            if r.status_code not in (200, 206):
                raise SystemExit(f"download failed: HTTP {r.status_code}")
            mode = "ab" if r.status_code == 206 else "wb"
            done = have if mode == "ab" else 0
            total = int(r.headers.get("content-length", 0)) + done
            next_note = done + (50 << 20)
            with part.open(mode) as out:
                for chunk in r.iter_bytes(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    if done >= next_note:
                        log(f"  {done >> 20} MB" + (f" of {total >> 20} MB" if total else ""))
                        next_note += 50 << 20
        part.rename(archive)
    if f.sha256:
        h = hashlib.sha256()
        with archive.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != f.sha256:
            raise SystemExit(f"checksum mismatch for {archive}; delete it and fetch again")
    target = dest_dir / f.expect if f.expect else dest_dir
    if f.unpack and (not f.expect or not target.exists()):
        log(f"unpacking into {dest_dir} (this takes a few minutes)")
        with tarfile.open(archive) as tar:
            tar.extractall(dest_dir, filter="data")
    log(f"ready: {target}")
    return target
