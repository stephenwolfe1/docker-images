# Build, tag and push the images under images/<dir>/. Everything about an
# image (name, repositories, tags, platforms) is in its image.yaml, with shared
# defaults in images/defaults.yaml; scripts/images.py does the work.
#
# Images are picked by IMAGES="a b", ALL=1, or by default the folders changed
# since BASE (the merge-base with origin/main, else the previous commit).
#
#   make list                         every image (or IMAGES) and where it's pushed
#   make changed                      what build/push would act on
#   make tags IMAGES=actions-runner   the refs it would push
#   make build IMAGES=actions-runner  build for this machine and load into Docker
#   make push ALL=1                   build every image for all platforms and push
#   make lint                         hadolint the selected Dockerfiles
#
# Other knobs: PLATFORM=linux/amd64 (override platforms), DRY_RUN=1 (print the
# docker commands), BASE=<ref> / HEAD_REF=<ref> (the range for "changed").

SHELL := /bin/bash
.DEFAULT_GOAL := help

# uv reads the script's inline dependency list (PyYAML) and caches it.
IMAGES_PY ?= uv run --quiet scripts/images.py

IMAGES   ?=
ALL      ?=
BASE     ?=
HEAD_REF ?=
PLATFORM ?=
DRY_RUN  ?=

SELECT := $(if $(filter 1 true yes,$(ALL)),--all,$(if $(strip $(IMAGES)),$(IMAGES),--changed $(if $(BASE),--base $(BASE)) $(if $(HEAD_REF),--head $(HEAD_REF))))
# list and validate cover every image unless IMAGES names some.
NAMED := $(if $(filter 1 true yes,$(ALL)),,$(IMAGES))
BUILD_FLAGS := $(if $(PLATFORM),--platform $(PLATFORM)) $(if $(filter 1 true yes,$(DRY_RUN)),--dry-run)

.PHONY: help list changed validate tags lint build push

help: ## show the targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

list: ## every image (or IMAGES), its platforms and the repositories it's pushed to
	@$(IMAGES_PY) list $(NAMED)

changed: ## the images build/push would act on
	@$(IMAGES_PY) select $(SELECT)

validate: ## check every image.yaml (or those of IMAGES)
	@$(IMAGES_PY) validate $(NAMED)

tags: ## the refs the selected images would be pushed as
	@$(IMAGES_PY) tags $(SELECT)

lint: ## hadolint the selected images (local hadolint, else its container)
	@$(IMAGES_PY) lint $(SELECT)

build: ## build the selected images for this machine and load them into Docker
	@$(IMAGES_PY) build $(SELECT) --load $(BUILD_FLAGS)

push: ## build the selected images for all their platforms and push them
	@$(IMAGES_PY) build $(SELECT) --push $(BUILD_FLAGS)
