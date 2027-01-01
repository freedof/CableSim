"""Build an audited, reproducible plugin seed. Only the installer invokes npm."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


VERSION = "1.19.6"
SOURCE = Path(__file__).resolve().with_name("plugin")
FILES = ("package.json", "package-lock.json")
LICENSES = {"MIT", "ISC", "Apache-2.0", "(AFL-2.1 OR BSD-3-Clause)"}
# Pin the complete installed tree, not a checksum supplied beside the archive.
EXPECTED = "9be6b3fdf7ce9073a9999c0553ea289f71d5a3764e2614342a0a0f455c013b41"


class PluginError(RuntimeError):
    pass


def location():
    base = os.environ.get("WORKBENCH_ASSISTANT_BUNDLE_DIR")
    if not base:
        base = Path(os.environ["LOCALAPPDATA"] if os.name == "nt" else
                    os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share") / "freedof/CableSim/plugins"
    if not Path(base).is_absolute():
        raise PluginError("WORKBENCH_ASSISTANT_BUNDLE_DIR must be absolute")
    return Path(base) / f"plugin-{VERSION}-{EXPECTED[:12]}.zip"


def inputs():
    data = {name: (SOURCE/name).read_bytes().replace(b"\r\n", b"\n") for name in FILES}
    spec = json.loads(data[FILES[0]])
    packages = json.loads(data[FILES[1]])["packages"]
    if (spec["dependencies"] != {"@opencode-ai/plugin": VERSION} or
            packages[""]["dependencies"] != spec["dependencies"] or
            packages["node_modules/@opencode-ai/plugin"]["version"] != VERSION):
        raise PluginError("Plugin and executable versions must match")
    for path, pkg in packages.items():
        if path and not (pkg.get("license") in LICENSES and pkg.get("integrity", "").startswith("sha512-")
                         and pkg.get("resolved", "").startswith("https://registry.npmjs.org/")):
            raise PluginError("Review license, registry and integrity: " + path)
    return data, packages


def build(root):
    data, packages = inputs()
    for name, content in data.items():
        (root/name).write_bytes(content)
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise PluginError("Install Node.js and npm first")
    flags = ["--registry=https://registry.npmjs.org", "--ignore-scripts", "--fetch-retries=1"]
    # Separate audit: a missing advisory response must not silently count as success.
    subprocess.run([npm, "audit", "--audit-level=high", *flags], cwd=root, check=True, timeout=600)
    subprocess.run([npm, "ci", "--no-audit", "--no-fund", "--no-bin-links", "--omit=optional", *flags],
                   cwd=root, check=True, timeout=600)
    for name, pkg in packages.items():
        if not name or pkg.get("optional"):
            continue
        installed = json.loads((root/name/"package.json").read_bytes())
        if installed["version"] != pkg["version"]:
            raise PluginError("Version mismatch: " + name)
    # Do not ship npm's host-specific hidden lock, executable links or native accelerators.
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
            name = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise PluginError("Unexpected link: " + name)
            if path.is_file() and name != "node_modules/.package-lock.json":
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o444) << 16
                archive.writestr(info, path.read_bytes())
    return output.getvalue()


def verified(content):
    digest = hashlib.sha256(content).hexdigest()
    if digest != EXPECTED:
        raise PluginError("Unexpected plugin bundle SHA-256: " + digest)
    return content


def read_bundle():
    try:
        return verified(location().read_bytes())
    except OSError as exc:
        raise PluginError("Cannot read installed plugin bundle") from exc


def install():
    dest = location()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        root = Path(folder)
        content = verified(build(root))
        tmp = root/"verified.zip"
        tmp.write_bytes(content)
        if os.name != "nt":
            tmp.chmod(0o444)
        os.replace(tmp, dest)


def seed(home):
    """Materialize only verified files inside this session's private profile."""
    content = read_bundle()
    config = home/"config"
    target = config/"opencode"
    try:
        config.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config) as folder:
            staging = Path(folder)/"opencode"
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                archive.extractall(staging)
            if target.exists():
                # Only the standalone diagnostic can reuse its own old profile.
                raise PluginError("A fresh assistant profile is required")
            staging.rename(target)
    except OSError as exc:
        raise PluginError("Cannot prepare private assistant profile") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "check", "repair"))
    action = parser.parse_args().action
    try:
        if action != "check":
            install()
        read_bundle()
        print("Verified", location().name, EXPECTED)
    except (PluginError, OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        sys.exit(f"Plugin {action} failed: {exc}")


if __name__ == "__main__":
    main()
