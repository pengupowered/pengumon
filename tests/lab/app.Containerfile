# The device lab's Pengumon (scripts/device-lab.sh check): this work tree's source on the locked runtime dependencies,
# nothing else (no OS upgrade, no test tools), so it builds in seconds on a CI runner with no cache. The base image is
# the production Dockerfile's (scripts/device-lab.sh passes its PYTHON_IMAGE), so there is one digest to update.
ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
COPY requirements.txt ./
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: -r requirements.txt
COPY src/ src/
