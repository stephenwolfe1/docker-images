#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Build, tag and push the images under images/<dir>/.

Each image folder holds a Dockerfile and an image.yaml describing the image:
its name, the repositories it's pushed to, its tags and its platforms.
images/defaults.yaml supplies anything an image.yaml leaves out. See the
README for the fields.

Images are picked by name, with --all, or with --changed (the default): the
folders with changes between --base and --head in git.

  scripts/images.py list
  scripts/images.py select --changed --base origin/develop
  scripts/images.py tags actions-runner
  scripts/images.py build actions-runner --load
  scripts/images.py build --changed --base "$BEFORE" --push --cache registry
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
IMAGES_DIR = ROOT / "images"
DEFAULTS_FILE = IMAGES_DIR / "defaults.yaml"
META_FILE = "image.yaml"
HADOLINT_CONFIG = ROOT / ".hadolint.yaml"
HADOLINT_IMAGE = os.environ.get("HADOLINT_IMAGE", "hadolint/hadolint:v2.15.0")

# Changes to these rebuild every image when --tooling-all is given (pull
# requests use it, so a change to the build itself gets tested on every image).
TOOLING = ("scripts/images.py", "Makefile", ".github/workflows/images.yml", ".hadolint.yaml")

FIELDS = {
    "name": str,
    "description": str,
    "version": str,
    "platforms": list,
    "repositories": list,
    "tags": list,
    "build_args": dict,
    "context": str,
    "dockerfile": str,
    "target": str,
    "push": bool,
}
PLACEHOLDERS = {"name", "version", "major", "minor", "sha", "date"}
# A tag built from {version} names one release: it's never moved once pushed.
IMMUTABLE = "{version}"
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
PLATFORM_RE = re.compile(r"^[a-z0-9]+/[a-z0-9]+(/[a-z0-9]+)?$")
ZERO_SHA = re.compile(r"^0+$")


class Error(Exception):
    pass


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def git(*args: str, check: bool = True) -> str:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise Error(f"git {' '.join(args)}: {res.stderr.strip()}")
    return res.stdout.strip() if res.returncode == 0 else ""


# ---- metadata ----


@dataclass
class Image:
    dir: str
    name: str
    description: str = ""
    version: str = ""
    platforms: list[str] = field(default_factory=list)
    repositories: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    build_args: dict[str, str] = field(default_factory=dict)
    context: str = "."
    dockerfile: str = "Dockerfile"
    target: str = ""
    push: bool = True

    @property
    def path(self) -> Path:
        return IMAGES_DIR / self.dir

    @property
    def context_path(self) -> Path:
        return (self.path / self.context).resolve()

    @property
    def dockerfile_path(self) -> Path:
        return (self.path / self.dockerfile).resolve()


def read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise Error(f"{path.relative_to(ROOT)}: {e}") from e
    if not isinstance(data, dict):
        raise Error(f"{path.relative_to(ROOT)}: expected a mapping at the top level")
    return data


def check_fields(data: dict, where: str) -> None:
    for key, value in data.items():
        if key not in FIELDS:
            raise Error(f"{where}: unknown field {key!r} (known: {', '.join(sorted(FIELDS))})")
        want = FIELDS[key]
        if not isinstance(value, want):
            raise Error(f"{where}: {key} should be a {want.__name__}, not {type(value).__name__}")


def image_dirs() -> list[str]:
    if not IMAGES_DIR.is_dir():
        return []
    return sorted(p.name for p in IMAGES_DIR.iterdir()
                  if p.is_dir() and ((p / "Dockerfile").exists() or (p / META_FILE).exists()))


def load(dir_name: str) -> Image:
    path = IMAGES_DIR / dir_name
    meta = path / META_FILE
    where = f"images/{dir_name}/{META_FILE}"
    if not path.is_dir():
        raise Error(f"no image folder images/{dir_name}")
    if not meta.exists():
        raise Error(f"{where} is missing")
    defaults = read_yaml(DEFAULTS_FILE) if DEFAULTS_FILE.exists() else {}
    check_fields(defaults, "images/defaults.yaml")
    defaults.pop("name", None)  # a shared name makes no sense
    data = read_yaml(meta)
    check_fields(data, where)
    merged = {**defaults, **data}

    img = Image(dir=dir_name, name=merged.pop("name", dir_name), **merged)
    img.build_args = {str(k): str(v) for k, v in img.build_args.items()}
    validate(img, where)
    return img


def validate(img: Image, where: str) -> None:
    if not re.fullmatch(r"[a-z0-9]+([._-][a-z0-9]+)*", img.name):
        raise Error(f"{where}: name {img.name!r} isn't a valid image name (lowercase letters, digits, . _ -)")
    if not img.dockerfile_path.exists():
        raise Error(f"{where}: dockerfile {img.dockerfile} not found")
    if not img.context_path.is_dir():
        raise Error(f"{where}: context {img.context} isn't a folder")
    if not img.platforms:
        raise Error(f"{where}: no platforms (set them here or in images/defaults.yaml)")
    for p in img.platforms:
        if not isinstance(p, str) or not PLATFORM_RE.match(p):
            raise Error(f"{where}: platform {p!r} should look like linux/amd64")
    if img.push and not img.repositories:
        raise Error(f"{where}: no repositories to push to (or set push: false)")
    for r in img.repositories:
        if not isinstance(r, str) or "/" not in r or ":" in r.split("/")[-1] or "@" in r:
            raise Error(f"{where}: repository {r!r} should be registry/namespace/name, without a tag")
        unknown = set(re.findall(r"{(\w+)}", r)) - {"name"}
        if unknown:
            raise Error(f"{where}: repository {r!r} can only use {{name}}")
    if not img.tags:
        raise Error(f"{where}: no tags")
    for t in img.tags:
        if not isinstance(t, str):
            raise Error(f"{where}: tag {t!r} should be a string")
        unknown = set(re.findall(r"{(\w+)}", t)) - PLACEHOLDERS
        if unknown:
            raise Error(f"{where}: tag {t!r} uses unknown placeholder(s) {', '.join(sorted(unknown))} "
                        f"(known: {', '.join(sorted(PLACEHOLDERS))})")
    if img.version and not TAG_RE.match(img.version):
        raise Error(f"{where}: version {img.version!r} isn't valid in a tag")
    uses_semver = any("{major}" in t or "{minor}" in t for t in img.tags)
    if img.version and uses_semver and not re.match(r"^v?\d+\.\d+", img.version):
        raise Error(f"{where}: {{major}}/{{minor}} need a version like 1.2 or 1.2.3, not {img.version!r}")


# ---- tags ----


def git_values() -> dict[str, str]:
    env = {**os.environ, "TZ": "UTC"}
    def g(*args: str) -> str:
        res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, env=env)
        return res.stdout.strip() if res.returncode == 0 else ""
    sha = g("rev-parse", "--short=7", "HEAD")
    date = g("log", "-1", "--format=%cd", "--date=format-local:%Y%m%d")
    created = g("log", "-1", "--format=%cd", "--date=format-local:%Y-%m-%dT%H:%M:%SZ")
    now = dt.datetime.now(dt.timezone.utc)
    return {
        "sha": sha or "nogit",
        "revision": g("rev-parse", "HEAD"),
        "date": date or now.strftime("%Y%m%d"),
        "created": created or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def render_tags(img: Image, values: dict[str, str]) -> list[tuple[str, bool]]:
    """The image's tags as (tag, immutable). Tags needing a version are
    skipped when the image has none."""
    v = {"name": img.name, "sha": values["sha"], "date": values["date"], "version": img.version}
    m = re.match(r"^v?(\d+)\.(\d+)", img.version)
    if m:
        v["major"], v["minor"] = m.group(1), f"{m.group(1)}.{m.group(2)}"
    out: list[tuple[str, bool]] = []
    for t in img.tags:
        needs = set(re.findall(r"{(\w+)}", t))
        if needs & {"version", "major", "minor"} and not img.version:
            continue
        tag = t.format(**{k: v.get(k, "") for k in PLACEHOLDERS})
        if not TAG_RE.match(tag):
            raise Error(f"images/{img.dir}: tag {t!r} renders as {tag!r}, which isn't a valid tag")
        if tag not in [x for x, _ in out]:
            out.append((tag, IMMUTABLE in t))
    return out


def repositories(img: Image) -> list[str]:
    return [r.replace("{name}", img.name) for r in img.repositories]


def refs(img: Image, values: dict[str, str]) -> list[tuple[str, bool]]:
    return [(f"{repo}:{tag}", imm) for repo in repositories(img) for tag, imm in render_tags(img, values)]


# ---- selection ----


def all_images() -> list[Image]:
    return [load(d) for d in image_dirs()]


def is_commit(ref: str) -> bool:
    return subprocess.run(["git", "cat-file", "-e", f"{ref}^{{commit}}"], cwd=ROOT,
                          capture_output=True).returncode == 0


def default_branch() -> str:
    """origin's default branch (origin/develop, origin/main, …), or "" if
    there's no remote."""
    head = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False)
    if head:
        return head.removeprefix("refs/remotes/")
    for name in ("origin/develop", "origin/main", "origin/master"):
        if is_commit(name):
            return name
    return ""


def resolve_base(base: str | None) -> str | None:
    """The commit to diff against, or None when there isn't a usable one (then
    every image counts as changed)."""
    if base is None:
        # Local default: what this branch changed relative to the remote's
        # default branch.
        upstream = default_branch()
        if upstream:
            mb = git("merge-base", "HEAD", upstream, check=False)
            if mb:
                return mb
        return "HEAD~1" if is_commit("HEAD~1") else None
    if not base or ZERO_SHA.match(base):
        return None  # a new branch: GitHub sends 0000… as "before"
    if not is_commit(base):
        log(f"base {base} isn't in this clone (shallow checkout or force-push)")
        return None
    return base


def changed(base: str | None, head: str, tooling_all: bool) -> list[str]:
    dirs = image_dirs()
    b = resolve_base(base)
    if b is None:
        log("no base commit to compare with: every image counts as changed")
        return dirs
    paths = [p for p in git("diff", "--name-only", b, head).splitlines() if p]
    picked: set[str] = set()
    for p in paths:
        if p == "images/defaults.yaml":
            log("images/defaults.yaml changed: every image counts as changed")
            return dirs
        if tooling_all and p in TOOLING:
            log(f"{p} changed: every image counts as changed")
            return dirs
        parts = p.split("/")
        if len(parts) > 2 and parts[0] == "images" and parts[1] in dirs:
            picked.add(parts[1])
    return sorted(picked)


def select(args: argparse.Namespace) -> list[Image]:
    if args.all:
        return all_images()
    if args.images:
        return [load(d) for d in args.images]
    return [load(d) for d in changed(args.base, args.head, args.tooling_all)]


# ---- commands ----


def cmd_list(args: argparse.Namespace) -> None:
    imgs = [load(d) for d in args.images] if args.images else all_images()
    if args.json:
        print(json.dumps([{"dir": i.dir, "name": i.name, "platforms": i.platforms,
                           "repositories": repositories(i), "push": i.push} for i in imgs]))
        return
    for i in imgs:
        print(f"{i.dir}: {i.name}  [{', '.join(i.platforms)}]")
        for r in repositories(i):
            print(f"    {r}")


def cmd_select(args: argparse.Namespace) -> None:
    dirs = [i.dir for i in select(args)]
    print(json.dumps(dirs) if args.json else "\n".join(dirs))


def cmd_validate(args: argparse.Namespace) -> None:
    imgs = select(args) if (args.images or args.all) else all_images()
    values = git_values()
    for i in imgs:
        render_tags(i, values)
        print(f"ok  {i.dir} -> {i.name}")


def cmd_tags(args: argparse.Namespace) -> None:
    values = git_values()
    for i in select(args):
        for ref, imm in refs(i, values):
            print(f"{ref}{'  (immutable)' if imm else ''}")


def run(cmd: list[str], dry_run: bool) -> None:
    print("+ " + " ".join(quote(c) for c in cmd), file=sys.stderr, flush=True)
    if not dry_run:
        res = subprocess.run(cmd, cwd=ROOT)
        if res.returncode != 0:
            raise Error(f"{cmd[0]} exited with {res.returncode}")


def quote(s: str) -> str:
    return s if re.fullmatch(r"[\w@%+=:,./-]+", s) else "'" + s.replace("'", "'\\''") + "'"


def exists(ref: str) -> bool:
    res = subprocess.run(["docker", "buildx", "imagetools", "inspect", ref], capture_output=True, text=True)
    return res.returncode == 0


def source_url() -> str:
    if os.environ.get("GITHUB_REPOSITORY"):
        return f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ['GITHUB_REPOSITORY']}"
    url = git("remote", "get-url", "origin", check=False)
    m = re.match(r"^(?:git@|ssh://git@|https://)([^:/]+)[:/](.+?)(?:\.git)?$", url)
    return f"https://{m.group(1)}/{m.group(2)}" if m else ""


def native_platform() -> str:
    res = subprocess.run(["docker", "version", "-f", "{{.Server.Os}}/{{.Server.Arch}}"], capture_output=True, text=True)
    return res.stdout.strip()


def cmd_build(args: argparse.Namespace) -> None:
    imgs = select(args)
    if not imgs:
        log("nothing to build")
        return
    if args.push and not args.allow_dirty and git("status", "--porcelain", check=False):
        msg = "the working tree has uncommitted changes, so the sha tag wouldn't match what's pushed"
        if not args.dry_run:
            raise Error(msg + " (--allow-dirty to push anyway)")
        log("warning: " + msg)
    values = git_values()
    source = source_url()
    summary: list[str] = []
    for img in imgs:
        platforms = args.platform.split(",") if args.platform else img.platforms
        if args.load and len(platforms) > 1:
            native = native_platform()
            if native in platforms:
                platforms = [native]
            else:
                raise Error(f"{img.dir}: --load takes one platform; pass --platform (one of {', '.join(img.platforms)})")
        push = args.push and img.push
        if args.push and not img.push:
            log(f"{img.dir}: push: false in {META_FILE}, building only")

        tags: list[str] = []
        for ref, immutable in refs(img, values):
            if push and immutable and not args.force and exists(ref):
                log(f"{img.dir}: {ref} already exists and is never overwritten; skipping it (bump version to publish a new one)")
                continue
            tags.append(ref)

        labels = {
            "org.opencontainers.image.title": img.name,
            "org.opencontainers.image.description": img.description,
            "org.opencontainers.image.source": source,
            "org.opencontainers.image.revision": values["revision"],
            "org.opencontainers.image.created": values["created"],
            "org.opencontainers.image.version": img.version or values["sha"],
        }
        cmd = ["docker", "buildx", "build", "--platform", ",".join(platforms),
               "--file", str(img.dockerfile_path.relative_to(ROOT))]
        for t in tags:
            cmd += ["--tag", t]
        for k, v in labels.items():
            if v:
                cmd += ["--label", f"{k}={v}"]
        for k, v in img.build_args.items():
            cmd += ["--build-arg", f"{k}={v}"]
        if img.target:
            cmd += ["--target", img.target]
        if args.cache == "registry" and repositories(img):
            # The layer cache lives beside the image as a buildcache tag in
            # its first repository: anyone can read it (pull requests build
            # from it), and only a push updates it.
            cache_ref = f"{repositories(img)[0]}:buildcache"
            cmd += ["--cache-from", f"type=registry,ref={cache_ref}"]
            if push:
                cmd += ["--cache-to", f"type=registry,ref={cache_ref},mode=max,image-manifest=true,oci-mediatypes=true"]
        if push:
            # Index annotations are what registries (GHCR, Docker Hub) show for
            # a multi-platform image; labels alone sit on each platform's config.
            for k in ("org.opencontainers.image.description", "org.opencontainers.image.source"):
                if labels[k]:
                    cmd += ["--annotation", f"index:{k}={labels[k]}"]
            cmd += ["--provenance=mode=max", "--sbom=true", "--push"]
        elif args.load:
            cmd += ["--load"]
        cmd.append(str(img.context_path.relative_to(ROOT)) or ".")
        log(f"==> {img.dir} ({img.name}) for {', '.join(platforms)}" + (" and pushing" if push else ""))
        run(cmd, args.dry_run)
        if push:
            summary.append(f"### {img.name}\n" + "\n".join(f"- `{t}`" for t in tags))
        else:
            summary.append(f"### {img.name}\nbuilt for {', '.join(platforms)}, not pushed")

    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out and not args.dry_run:
        with open(out, "a") as f:
            f.write("\n\n".join(summary) + "\n")


def cmd_lint(args: argparse.Namespace) -> None:
    imgs = select(args)
    failed = []
    for img in imgs:
        df = img.dockerfile_path
        log(f"==> hadolint {df.relative_to(ROOT)}")
        if shutil.which("hadolint"):
            cmd = ["hadolint"] + (["--config", str(HADOLINT_CONFIG)] if HADOLINT_CONFIG.exists() else []) + [str(df)]
            res = subprocess.run(cmd, cwd=ROOT)
        else:
            cmd = ["docker", "run", "--rm", "-i"]
            if HADOLINT_CONFIG.exists():
                cmd += ["-v", f"{HADOLINT_CONFIG}:/.hadolint.yaml:ro", HADOLINT_IMAGE, "hadolint", "--config", "/.hadolint.yaml", "-"]
            else:
                cmd += [HADOLINT_IMAGE, "hadolint", "-"]
            with open(df) as f:
                res = subprocess.run(cmd, stdin=f, cwd=ROOT)
        if res.returncode != 0:
            failed.append(img.dir)
    if failed:
        raise Error(f"hadolint failed for: {', '.join(failed)}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    def selection(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("images", nargs="*", help="image folders under images/ (default: the changed ones)")
        sp.add_argument("--all", action="store_true", help="every image")
        sp.add_argument("--changed", action="store_true", help="images changed between --base and --head (the default)")
        sp.add_argument("--base", help="commit to compare with (default: merge-base with origin's default branch, else HEAD~1)")
        sp.add_argument("--head", default="HEAD", help="commit to compare (default: HEAD)")
        sp.add_argument("--tooling-all", action="store_true",
                        help="treat every image as changed when the build tooling changed")

    sp = sub.add_parser("list", help="every image (or the given ones), its name, platforms and repositories")
    sp.add_argument("images", nargs="*", help="image folders under images/ (default: every image)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("select", help="print the selected image folders")
    selection(sp)
    sp.add_argument("--json", action="store_true", help="a JSON list, for a CI matrix")
    sp.set_defaults(func=cmd_select)

    sp = sub.add_parser("validate", help="check every image.yaml (or the given ones)")
    selection(sp)
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("tags", help="print the refs the selected images would be pushed as")
    selection(sp)
    sp.set_defaults(func=cmd_tags)

    sp = sub.add_parser("lint", help="hadolint the selected images' Dockerfiles")
    selection(sp)
    sp.set_defaults(func=cmd_lint)

    sp = sub.add_parser("build", help="build the selected images")
    selection(sp)
    mode = sp.add_mutually_exclusive_group()
    mode.add_argument("--push", action="store_true", help="push to every repository in image.yaml")
    mode.add_argument("--load", action="store_true", help="load into the local Docker (one platform)")
    sp.add_argument("--platform", help="override the platforms, e.g. linux/amd64")
    sp.add_argument("--cache", choices=["registry"],
                    help="reuse layers from <first repository>:buildcache, and update it when pushing")
    sp.add_argument("--force", action="store_true", help="overwrite {version} tags that already exist")
    sp.add_argument("--allow-dirty", action="store_true", help="push from a tree with uncommitted changes")
    sp.add_argument("--dry-run", action="store_true", help="print the docker commands only")
    sp.set_defaults(func=cmd_build)

    args = p.parse_args()
    try:
        args.func(args)
    except Error as e:
        log(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
