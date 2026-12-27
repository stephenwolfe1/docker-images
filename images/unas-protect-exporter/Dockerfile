# Prometheus exporter for UniFi Protect (UNVR, cameras, sensors) and UniFi UNAS.
#
# Upstream only publishes linux/amd64, so this builds the same source for arm64
# too: https://github.com/sharkops-io/unas-protect-exporter
#
# To update: put the new release's commit in the ADD line, and its version in
# the -X flag below and in image.yaml.
#   git ls-remote --tags https://github.com/sharkops-io/unas-protect-exporter

# Both FROM lines have a digest because their tags get security fixes without
# changing name. Dependabot updates the digest, which rebuilds the image. The
# rebuild gets a new <date>-<sha> tag; the {version} tag is never overwritten.

# Go cross-compiles, so this stage runs on the builder's own platform and arm64
# doesn't go through QEMU. The binary is built for TARGETARCH, unlike in
# actions-runner, where copied binaries come from the stage's own platform.
FROM --platform=$BUILDPLATFORM golang:1.27-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
ARG TARGETOS TARGETARCH
WORKDIR /src

# v0.3.4. A commit can't be moved like a tag can.
ADD https://github.com/sharkops-io/unas-protect-exporter.git#6bbc8adc302b0d5fcc6b1ee756eae98ed81a7403 /src

RUN CGO_ENABLED=0 GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" \
    go build -trimpath -ldflags "-s -w -X main.version=0.3.4" \
      -o /out/unas-protect-exporter ./cmd/unas-protect-exporter

FROM gcr.io/distroless/static-debian13:nonroot@sha256:8ce6dd87e9823c5b48dcfb2c8604714ccb351ce59607327bcc4957448da279b5
COPY --from=build /out/unas-protect-exporter /unas-protect-exporter
EXPOSE 9101
# Numeric, so Kubernetes can check runAsNonRoot.
USER 65532:65532
ENTRYPOINT ["/unas-protect-exporter"]
