FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS python

FROM python AS build
WORKDIR /src
COPY pyproject.toml LICENSE ./
COPY icebrewer icebrewer
COPY docs docs
COPY examples examples
RUN pip wheel --no-deps -w /wheel .

FROM python AS runtime
LABEL org.opencontainers.image.title="Icebrewer" \
      org.opencontainers.image.description="Local pipeline editor and Apache Iceberg runner" \
      org.opencontainers.image.licenses="Apache-2.0 AND OFL-1.1 AND MIT"
ENV HOME=/home/icebrewer PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd -m -u 10001 icebrewer && chmod 755 "$HOME" && install -d -o icebrewer /work
# Git keeps the change history. A mounted project folder often belongs to another
# user than the one of the container, and Git would refuse its repository.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'
COPY LICENSE /usr/share/doc/icebrewer/LICENSE
RUN --mount=type=bind,from=build,source=/wheel,target=/wheel \
    wheel=$(echo /wheel/*.whl) && \
    pip install --no-cache-dir --no-compile "${wheel}[postgres,mysql,s3,avro,pdf,vectors]" && pip check
USER icebrewer
WORKDIR /work
ENTRYPOINT ["icebrewer"]
