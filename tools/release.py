"""Sync a new black_hole version into this repo, commit and tag it.

Usage:  python tools/release.py [workspace]
workspace defaults to F:/desktop/substance-node-workflows/blender_addons.
It copies <workspace>/black_hole (no __pycache__) over ./black_hole, puts
<workspace>/dist/black_hole_<version>.zip in ./releases (keeping only the latest),
commits "黑洞能源 <version>" and tags v<version>. Push it with GitHub Desktop.
"""
import ast
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WS = sys.argv[1] if len(sys.argv) > 1 else r"F:\desktop\substance-node-workflows\blender_addons"


def version(addon):
    with open(os.path.join(addon, "__init__.py"), encoding="utf-8") as f:
        for node in ast.parse(f.read()).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "bl_info":
                return ".".join(str(v) for v in ast.literal_eval(node.value)["version"])
    raise SystemExit("bl_info not found")


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True, text=True).stdout


def main():
    src = os.path.join(WS, "black_hole")
    ver = version(src)
    if f"v{ver}" in git("tag").split():
        raise SystemExit(f"v{ver} is already tagged; bump bl_info version first.")
    zip_src = os.path.join(WS, "dist", f"black_hole_{ver}.zip")
    if not os.path.isfile(zip_src):
        raise SystemExit(f"missing {zip_src}; run package.py black_hole first.")
    dst = os.path.join(REPO, "black_hole")
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    rel = os.path.join(REPO, "releases")
    os.makedirs(rel, exist_ok=True)
    for f in os.listdir(rel):
        if f.startswith("black_hole_") and f.endswith(".zip"):
            os.remove(os.path.join(rel, f))
    shutil.copy2(zip_src, rel)
    git("add", "-A", "black_hole", "releases")
    git("commit", "-m", f"黑洞能源 {ver}")
    git("tag", "-a", f"v{ver}", "-m", f"黑洞能源 {ver}")
    print(f"committed and tagged v{ver}; push with GitHub Desktop (include tags).")


if __name__ == "__main__":
    main()
