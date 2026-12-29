#!/usr/bin/env python3
# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Link Flutter engine jars from the Gradle cache into a local Maven repo."""

import pathlib
import sys


def main() -> int:
    stamp, cache_s, dest_s = sys.argv[1:]
    rev = pathlib.Path(stamp).read_text().strip()
    cache, dest = pathlib.Path(cache_s), pathlib.Path(dest_s)
    if dest.exists():
        for child in sorted(dest.rglob("*"), reverse=True):
            if child.is_symlink() or child.is_file():
                child.unlink()
    found = False
    if cache.is_dir():
        for art in cache.iterdir():
            if not art.is_dir():
                continue
            ver = art / f"1.0.0-{rev}"
            if not ver.is_dir():
                continue
            out = dest / "io" / "flutter" / art.name / f"1.0.0-{rev}"
            out.mkdir(parents=True, exist_ok=True)
            for sha in ver.iterdir():
                if not sha.is_dir():
                    continue
                for src in sha.iterdir():
                    if src.suffix not in {".jar", ".pom"}:
                        continue
                    link = out / src.name
                    if link.is_symlink() or link.exists():
                        link.unlink()
                    link.symlink_to(src.resolve())
                    found = True
                    if src.suffix == ".jar":
                        (out / f"{src.name}.sha1").write_text(sha.name + "\n")
    if not found:
        print(f"no cached Flutter engine jars for {rev}; Gradle will download them")
        return 0
    print(f"seeded Flutter engine {rev} from the Gradle cache")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
