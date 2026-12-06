# Custom ARC runner image.
#
# The stock ghcr.io/actions/actions-runner image is deliberately minimal - it
# has none of the tooling GitHub-hosted runners ship with. Notably `gh` and
# `jq` are absent, which silently breaks any workflow step that assumes them.
#
# ARC scale sets give every job a fresh ephemeral pod, so anything a workflow
# downloads at runtime is downloaded on *every* run. Baking those in is where
# the speedup comes from - most of all the CPython interpreter uv would
# otherwise fetch each time.
#
# Versions are pinned on purpose. Dependabot keeps the three FROM lines
# current (they're literal tags because it can't follow an ARG in FROM).
# GH_VERSION and PYTHON_VERSION are by hand:
#   gh release view --repo cli/cli --json tagName -q .tagName
#
# Cross-building from an Apple Silicon Mac for an amd64 cluster:
#   make build IMAGES=actions-runner PLATFORM=linux/amd64
# Every stage inherits the target platform, so the uv and review-bot binaries
# copied in are amd64 too. Do NOT add --platform=$BUILDPLATFORM to those
# stages: it would build natively (arm64) and copy arm64 binaries into an
# amd64 image, which fails only at runtime.

# uv ships its own distroless image; copying the binaries out beats curl|sh and
# keeps the version honest.
FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

# Same idea for review-bot: a distroless image holding just /review-bot.
FROM ghcr.io/stephenwolfe1/review-bot:0.2.1 AS review-bot

FROM ghcr.io/actions/actions-runner:2.338.2

# Fail a RUN when any command in a pipe fails, not just the last one.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG GH_VERSION=2.106.0
# Set automatically by BuildKit from --platform (amd64 / arm64). Declaring it
# makes the value available to RUN; it is NOT the host's architecture, so
# `docker build --platform linux/amd64` on an Apple Silicon Mac gives amd64.
ARG TARGETARCH
# Must match .python-version in the repos this runner builds, or uv downloads
# a different interpreter at runtime and the prefetch is wasted.
ARG PYTHON_VERSION=3.13

# The base image runs as uid 1001 (runner) and has no sudo. Root only for the
# installs; we drop back before the end.
USER root

# git and curl are needed by actions/checkout and most actions; jq and gh are
# needed by any workflow that drives the GitHub API from a step.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        jq \
        make \
        unzip \
        zip \
    && rm -rf /var/lib/apt/lists/*

# gh from the official release tarball rather than the apt repo: one less
# third-party apt source, and the version is explicit. The tarball is checked
# against the release's published checksums.
RUN set -eux; \
    # Prefer TARGETARCH (BuildKit, honours --platform). Fall back to dpkg for a
    # plain `docker build` with BuildKit disabled, where TARGETARCH is unset.
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "$arch" in \
      amd64) gh_arch=amd64 ;; \
      arm64) gh_arch=arm64 ;; \
      *) echo "unsupported architecture: $arch" >&2; exit 1 ;; \
    esac; \
    tarball="gh_${GH_VERSION}_linux_${gh_arch}.tar.gz"; \
    base="https://github.com/cli/cli/releases/download/v${GH_VERSION}"; \
    tmp="$(mktemp -d)"; \
    curl -fsSL -o "${tmp}/${tarball}" "${base}/${tarball}"; \
    sum="$(curl -fsSL "${base}/gh_${GH_VERSION}_checksums.txt" | awk -v f="${tarball}" '$2 == f {print $1}')"; \
    test -n "${sum}"; \
    echo "${sum}  ${tmp}/${tarball}" | sha256sum -c -; \
    tar -xzf "${tmp}/${tarball}" -C "${tmp}"; \
    install -m 0755 "${tmp}/gh_${GH_VERSION}_linux_${gh_arch}/bin/gh" /usr/local/bin/gh; \
    rm -rf "${tmp}"; \
    gh --version

COPY --from=uv /uv /uvx /usr/local/bin/

# Prefetch the interpreter into a shared location. Without this every job pays
# ~20s downloading CPython, because the pod is new each time.
ENV UV_PYTHON_INSTALL_DIR=/opt/uv/python
RUN uv python install "${PYTHON_VERSION}" \
    && chmod -R a+rX /opt/uv \
    && uv --version

# Let uv reuse the prefetched interpreter instead of fetching its own, and
# never quietly download a different one at runtime.
ENV UV_PYTHON_PREFERENCE=only-managed \
    UV_NO_PROGRESS=1

# review-bot: the PR reviewer workflows run with `run: review-bot`.
COPY --from=review-bot /review-bot /usr/local/bin/review-bot

USER runner

# Sanity-check as the user that will actually run jobs: these fail the build
# rather than a workflow at 3am.
RUN gh --version && jq --version && git --version \
    && uv --version && uv python list --only-installed \
    && review-bot -version
