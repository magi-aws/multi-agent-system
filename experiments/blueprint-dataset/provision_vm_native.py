"""Restore pinned VM-native binaries into persistent storage and scratch mirrors."""

import hashlib
import json
import os
import platform
import shutil
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


ROOT = Path("/home/ubuntu/magi-dataset-tools/terraform-v1")
TOOLS = [
    ("terraform", "1.17.2", "terraform",
     "dbfef0be43ba2117481be510d3b83a2d8cdfa6ae7ec69c5aeb04b3947956ff7e"),
    ("terraform-provider-aws", "6.36.0", "terraform-provider-aws_v6.36.0_x5",
     "6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031"),
    ("terraform-provider-archive", "2.7.1", "terraform-provider-archive_v2.7.1_x5",
     "78b1c8b92b533a3d188b7cbc7f4ef8f0d24f1973561e92aa9d7f8af39c13e050"),
]


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def request(url):
    return urlopen(Request(url, headers={"User-Agent": "MAGI-pinned-native-bootstrap"}), timeout=120)


def install(name, version, filename, expected):
    target = ROOT / "bin" / filename
    if target.exists():
        if digest(target) != expected:
            raise ValueError("Existing persistent binary pin mismatch: " + filename)
        return {"binary": str(target), "binary_sha256": expected, "reused": True}
    base = f"https://releases.hashicorp.com/{name}/{version}/"
    package_name = f"{name}_{version}_linux_amd64.zip"
    sums_url = base + f"{name}_{version}_SHA256SUMS"
    with request(sums_url) as response:
        sums = response.read(100_000)
    matches = [line.split()[0] for line in sums.decode().splitlines()
               if len(line.split()) == 2 and line.split()[1] == package_name]
    if len(matches) != 1:
        raise ValueError("Release checksum entry missing or ambiguous")
    cache = ROOT / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    package = cache / package_name
    if not package.exists():
        with request(base + package_name) as response, package.with_suffix(".partial").open("xb") as handle:
            shutil.copyfileobj(response, handle, 1024 * 1024)
        package.with_suffix(".partial").replace(package)
    if digest(package) != matches[0]:
        raise ValueError("Release archive pin mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(package) as bundle:
        if filename not in bundle.namelist():
            raise ValueError("Expected executable absent from release")
        with bundle.open(filename) as source, target.with_suffix(".incoming").open("xb") as handle:
            shutil.copyfileobj(source, handle, 1024 * 1024)
    incoming = target.with_suffix(".incoming")
    if digest(incoming) != expected:
        raise ValueError("Downloaded executable differs from the approved native pin")
    incoming.chmod(0o755)
    incoming.replace(target)
    (cache / (package_name + ".SHA256SUMS")).write_bytes(sums)
    return {"binary": str(target), "binary_sha256": expected, "archive_url": base + package_name,
            "archive_sha256": matches[0], "checksum_url": sums_url,
            "checksum_document_sha256": hashlib.sha256(sums).hexdigest(), "reused": False}


def link(path, target, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        if digest(path) != expected:
            raise ValueError("Conflicting scratch binary: " + str(path))
        return
    if path.is_symlink() and not path.exists():
        path.unlink()
    if path.exists():
        raise ValueError("Conflicting scratch path: " + str(path))
    path.symlink_to(target)


def main():
    if os.geteuid() != 1000 or Path.home() != Path("/home/ubuntu") or platform.machine() != "x86_64":
        raise ValueError("This native profile targets the authorized Linux amd64 VM user")
    ROOT.mkdir(parents=True, exist_ok=True)
    receipts = [install(*tool) for tool in TOOLS]
    link(Path("/tmp/av/bin/terraform"), ROOT / "bin/terraform", TOOLS[0][3])
    for mirror, names in [(Path("/tmp/mirror"), ["aws"]),
                          (Path("/tmp/magi-archive-271-profile-20261220/mirror"), ["aws", "archive"])]:
        for name in names:
            entry = next(tool for tool in TOOLS if tool[0] == "terraform-provider-" + name)
            leaf = mirror / "registry.terraform.io/hashicorp" / name / entry[1] / "linux_amd64" / entry[2]
            link(leaf, ROOT / "bin" / entry[2], entry[3])
    report = {"profile": "magi.vm-native.persistent.1", "receipts": receipts,
              "script_sha256": digest(Path(__file__)), "real_home_preserved": True,
              "model_calls": 0, "native_checks_executed": 0}
    with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, prefix="provenance-", suffix=".json", delete=False) as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    print(json.dumps({"status": "READY", "persistent_root": str(ROOT), "tools_verified": len(receipts)}))


if __name__ == "__main__":
    main()
