#!/usr/bin/env python3
"""Derive cache identities from the exact native configuration and workspace."""
import hashlib
import json
import os
from pathlib import Path

import build


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def keys(config, workspace, runner, native_inputs, smoke_inputs):
    # CMake/Ninja and Cargo fingerprints contain absolute paths. Never restore
    # compiled outputs into another workspace or runner family.
    location = {"workspace": str(workspace), "runner": runner}
    icu = digest([location, build.icu_configuration(config)])
    native = digest([location, config, native_inputs])
    return {
        "icu": icu,
        "native": native,
        "smoke": digest([native, smoke_inputs]),
        "downloads": digest([build.ICU_SHA256, build.DIRENT_SHA256]),
        "llvm": build.LLVM_REVISION,
    }


def main():
    build.LADYBIRD_REVISION = os.environ["REVISION"]
    target = build.host_target()
    if target != os.environ["TARGET"]:
        raise SystemExit(f"runner target {target} does not match {os.environ['TARGET']}")
    config = build.configuration(target, build.toolchain(target))
    identities = keys(
        config, build.REPOSITORY.resolve(), os.environ["RUNNER_FAMILY"],
        os.environ["NATIVE_INPUTS"], os.environ["SMOKE_INPUTS"],
    )
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        for name, value in identities.items():
            print(f"{name}={value}", file=output)


if __name__ == "__main__":
    main()
