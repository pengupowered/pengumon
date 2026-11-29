# The image is built from the wheel (the same file that `pip install pengumon` or uv installs), in two stages. The
# runtime image has no source tree, no tests and no build tools.
#
#   scripts/deploy.sh / podman-compose build   builds the wheel from the source tree (stage "wheel-built").
#   CI and releases                            put an already-built wheel in dist/ and build with
#                                              --build-arg WHEEL_STAGE=wheel-prebuilt, so the image holds
#                                              exactly the file that was tested and attached to the release.
#
# python:3.12-slim as of 2026-11-05 (update: a base-image digest check, e.g. depguard base-image)
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
ARG WHEEL_STAGE=wheel-built

# ---- build: the wheel, with the hash-locked build backend; no build isolation, no download at build time ----
FROM ${PYTHON_IMAGE} AS build
WORKDIR /build
COPY requirements-build.txt ./
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: -r requirements-build.txt
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
# The wheel is what the image installs; the sdist (same backend, PEP 517 hook called directly: no extra tool) is for
# the release.
RUN pip wheel --no-deps --no-build-isolation -w /dist . \
    && python -c "from setuptools import build_meta; build_meta.build_sdist('/dist')"

FROM scratch AS wheel-built
COPY --from=build /dist/ /

# A wheel built elsewhere (CI): any pengumon-*.whl in dist/ of the build context.
FROM scratch AS wheel-prebuilt
COPY dist/pengumon-*.whl /

FROM ${WHEEL_STAGE} AS wheel
# One instruction, so this stage is a cacheable step: without it the stage commits a new, unreferenced image on every
# build (scripts/lib-test-image.sh build_test_stages builds it first and the main build then takes it from the cache).
LABEL org.opencontainers.image.title="pengumon-wheel"

# ---- runtime ----
FROM ${PYTHON_IMAGE} AS runtime
WORKDIR /app

# Security updates of the base image, then curl (scripts/test-container.sh runs its health checks inside the container
# with it). setcap's package, libcap2-bin, is installed and purged again in the one RUN that uses it (below). No ping or traceroute: the app
# sends ICMP itself (pengumon.engine.icmp_linux), traceroute included. APT_REFRESH (scripts/deploy.sh passes the date)
# makes a local build run the upgrade again at least once a day instead of reusing an old build's cached layer, which
# kept fixed Debian packages out of local images; a CI build has no cache.
ARG APT_REFRESH=
RUN apt-get update && apt-get -y --no-install-recommends upgrade \
    && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Every package is installed from a hash-locked file (see README, "Dependencies"), then the wheel itself.
COPY requirements.txt ./
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: -r requirements.txt
# COPY, not a bind mount: a COPY layer's cache key is the wheel's content, while a RUN --mount=type=bind layer is
# cached on the command text alone, so Podman could reuse a layer holding another tree's wheel.
COPY --from=wheel / /tmp/wheel/
RUN pip install --no-cache-dir --no-deps /tmp/wheel/pengumon-*.whl \
    && rm -rf /tmp/wheel \
    && pip uninstall -y setuptools \
    && python -m compileall -q "$(python -c 'import pengumon, os; print(os.path.dirname(pengumon.__file__))')"

# The image carries only the example config; compose mounts your own config.yaml over it (nothing private is baked in).
COPY config.example.yaml ./config.yaml

# The raw ICMP socket needs CAP_NET_RAW; granted as a file capability on the interpreter so the app can run
# unprivileged. Without it (a runtime that drops NET_RAW) the backend uses a ping socket, which needs the container's
# net.ipv4.ping_group_range to cover gid 0 (Podman's default). No fallback: a failing setcap must break the build.
# libcap2-bin (setcap, getcap) is only needed here: installed, used, verified and purged in this one RUN, so the image
# carries the capability and not the tools.
RUN apt-get update && apt-get install -y --no-install-recommends libcap2-bin \
    && setcap cap_net_raw+ep /usr/local/bin/python3.12 \
    && getcap /usr/local/bin/python3.12 | grep -q cap_net_raw \
    && apt-get purge -y --auto-remove libcap2-bin \
    && rm -rf /var/lib/apt/lists/*

# SQLite database and router secrets live here (mount a named volume).
# Runs as an unprivileged user; an existing root-owned volume needs a one-time `chown -R 10001:0`.
RUN useradd --system --uid 10001 --gid 0 --no-create-home app \
    && mkdir -p /app/data/.tmp && chown -R 10001:0 /app/data && chmod -R g+rwX /app/data && chmod 0700 /app/data/.tmp
# SQLite's temporary files (big sorts, VACUUM's copy of the database) go to the data volume, on disk. Its default,
# /var/tmp or /tmp, is memory in this container (a tmpfs) and counts against its memory limit; SQLite reads this once
# at start, so it is set here, and the app creates the folder at start (pengumon.paths.temp_dir) in a volume made
# before it existed.
ENV SQLITE_TMPDIR=/app/data/.tmp
VOLUME ["/app/data"]
USER 10001

EXPOSE 8000

# PYTHONDONTWRITEBYTECODE: the root filesystem is read-only at run time (the bytecode is compiled above).
# MALLOC_ARENA_MAX: glibc gives each thread (the database connections, the worker threads) its own memory arena and keeps what
# a big answer left in it. Two arenas slow the growth under load about ten times (a test with three dashboards and a heavy
# request every 8 s: 337 MB after 1 h 53 min and still growing 118 MB an hour with the default, 162 MB and growing 14 MB an
# hour with two; the same CPU).
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MALLOC_ARENA_MAX=2 \
    PENGUMON_DATA=/app/data PENGUMON_CONFIG=/app/config.yaml PENGUMON_HOST=0.0.0.0

CMD ["pengumon", "run"]
