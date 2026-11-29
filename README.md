# docker-images

Container images I build and publish, one folder each under `images/`. Each
folder has a `Dockerfile` and an `image.yaml` that says what the image is
called, where it's pushed, how it's tagged and which platforms it's built for.
CI builds whichever images changed and pushes them from `main`.

| Folder | Image | What it is |
|---|---|---|
| [`actions-runner`](images/actions-runner) | `arc-runner` | Actions Runner Controller runner with `gh`, `jq`, `uv`, a prefetched CPython and [review-bot](https://github.com/stephenwolfe1/review-bot) |

Images are pushed to `ghcr.io/stephenwolfe1/<image>` and
`docker.io/stephenwolfe/<image>`.

## Layout

```
images/
  defaults.yaml            shared settings for every image
  <dir>/
    Dockerfile
    image.yaml             this image's settings (override the defaults)
scripts/images.py          reads the metadata, picks changed images, runs buildx
Makefile                   shortcuts for scripts/images.py
.github/workflows/images.yml
```

## image.yaml

Every field is optional in `image.yaml` if `images/defaults.yaml` sets it. A
field replaces the default entirely: lists aren't merged.

| Field | Default | |
|---|---|---|
| `name` | the folder name | image name in every repository |
| `description` | | shown on GHCR and Docker Hub, and set as a label |
| `version` | none | the image's own version; enables the `{version}`, `{minor}` and `{major}` tags |
| `platforms` | from defaults | e.g. `[linux/amd64, linux/arm64]` |
| `repositories` | from defaults | `registry/namespace/name` without a tag; `{name}` is the image name |
| `tags` | from defaults | tag templates, see below |
| `build_args` | none | map of `--build-arg` values |
| `context` | `.` | build context, relative to the image folder |
| `dockerfile` | `Dockerfile` | relative to the image folder |
| `target` | none | build stage to stop at |
| `push` | `true` | `false` builds in CI but never pushes |

Unknown fields are an error, so a typo doesn't get silently ignored.

### Tags

Templates can use:

| Placeholder | Value |
|---|---|
| `{name}` | the image name |
| `{sha}` | the commit, 7 characters |
| `{date}` | the commit date, `YYYYMMDD` (UTC) |
| `{version}` | `version` from image.yaml |
| `{minor}`, `{major}` | `1.4` and `1` for version `1.4.2` |

The defaults push `latest` and `{date}-{sha}` (unique and sortable) on every
build. When `version` is set, they also push `{version}`, `{minor}` and
`{major}`. Tags that need a version are skipped while there isn't one, and
`{minor}`/`{major}` are skipped for versions like `edge`.

A `{version}` tag names one release, so it's never overwritten: if it already
exists in a repository, the push skips it and says so. Bump `version` to
publish a new one (`--force` overrides). `latest`, `{minor}` and `{major}`
move with every push.

Quote templates in YAML when they start with `{`, or when they're in an inline
list: `tags: ["{date}-{sha}", latest]`.

## Adding an image

```
mkdir images/my-tool
$EDITOR images/my-tool/Dockerfile
cat > images/my-tool/image.yaml <<'EOF'
description: What it's for
EOF
make validate
make tags IMAGES=my-tool
make build IMAGES=my-tool
```

Open a pull request: CI lints it and builds it for every platform. Merging
pushes it. Dependabot picks up new folders on its own.

Keep `FROM` tags literal (`FROM alpine:3.22`, not `FROM alpine:${VERSION}`):
Dependabot can't update a tag that comes from an `ARG`.

## Local use

You need [uv](https://docs.astral.sh/uv/) (`brew install uv`) and Docker with
buildx. `make lint` uses a local `hadolint` if there is one and its container
otherwise.

```
make list                          # every image and where it's pushed
make changed                       # what build/push would act on
make tags IMAGES=actions-runner    # the refs a push would create
make build IMAGES=actions-runner   # build for this machine, load into Docker
make build IMAGES=actions-runner PLATFORM=linux/amd64
make lint
make push IMAGES=actions-runner    # all platforms, every repository
```

By default `make` acts on the folders changed since the merge-base with
`origin/main` (or the previous commit). `IMAGES="a b"` picks images by folder
name, `ALL=1` picks every one, and `BASE=<ref>` changes the comparison.
`DRY_RUN=1` prints the `docker buildx` commands without running them.

Pushing from your machine needs `docker login` for each registry, and refuses
to run with uncommitted changes, since the `{sha}` tag wouldn't match what
gets pushed.

## CI

[`images.yml`](.github/workflows/images.yml) runs on pull requests, on pushes
to `main` and by hand.

- **Pull requests** lint and build every changed image for all its
  platforms, without pushing. A change to `images/defaults.yaml` or to the
  build tooling (`scripts/images.py`, the Makefile, the workflow) builds every
  image.
- **`main`** builds and pushes the images changed since the previous push,
  with provenance and an SBOM. Only a change to `images/defaults.yaml`
  rebuilds everything.
- **Run workflow** builds the images you name, or all of them, and pushes
  unless you untick it.

arm64 is built under QEMU on the amd64 runner. Builds reuse layers from a
`buildcache` tag in each image's first repository, which pushes update.

The required check is `images`, which passes when every selected image
built.

## Setup

Once, after creating the repository:

```
gh variable set DOCKERHUB_USERNAME --body stephenwolfe
gh secret set DOCKERHUB_TOKEN    # a Docker Hub access token with read/write
```

- **GHCR visibility.** A package GitHub creates on the first push is private.
  Make it public under the package's settings (Package settings → Change
  visibility) so clusters can pull without credentials.
- **Branch protection.** Require the `images` check on `main`.
- **Secret scanning on commit.** `git config core.hooksPath .githooks` turns
  on a gitleaks pre-commit hook (`brew install gitleaks`).

## License

[MIT](LICENSE)
