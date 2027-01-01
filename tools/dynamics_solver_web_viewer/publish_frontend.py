"""Produce a static-only site from the workbench's browser entry point."""
import argparse
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil

VIEWER = Path(__file__).resolve().parent
CONTRACTS = VIEWER.parent / "dynamics_solver_contracts"


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = {"index.html": VIEWER / "index.html"}
        for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.txt"):
            self.files[Path(name).with_suffix(".txt").name] = VIEWER.parent.parent / name

    def handle_starttag(self, tag, attrs):
        attr = {"script":"src", "link":"href"}.get(tag)
        if not attr:
            return
        asset = dict(attrs).get(attr, "")
        if re.fullmatch(r"[a-zA-Z0-9_.-]+\.(js|css)", asset):
            self.files[asset] = VIEWER / asset
        elif re.fullmatch(r"\.\./dynamics_solver_contracts/(case_(schema|adapter|validator|fields|checks|preview|merge)|batch_plan)\.js", asset):
            self.files[asset[3:]] = CONTRACTS / Path(asset).name
        else:
            raise ValueError("Unregistered browser asset: " + asset)


def publish(folder):
    site = Path(folder).resolve()
    assets = Assets()
    assets.feed((VIEWER / "index.html").read_text("utf-8"))
    for name, src in assets.files.items():
        if src.resolve(strict=True).parent != src.parent or not src.is_file():
            raise ValueError("Expected regular browser asset: " + name)
    # Never merge into an existing tree: a stale copy might contain private files.
    site.mkdir(parents=True, exist_ok=False)
    for name, src in assets.files.items():
        target = site / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(src, target)
    return len(assets.files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New empty release path outside the workspace")
    args = parser.parse_args()
    print("Published browser files:", publish(args.destination))
