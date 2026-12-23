FROM python:3.12-slim AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY mcpforge ./mcpforge
RUN python -m pip wheel --wheel-dir /wheels .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system --gid 10001 mcpforge \
    && useradd --system --uid 10001 --gid mcpforge --home-dir /home/mcpforge --create-home mcpforge

COPY --from=build /wheels /tmp/wheels
RUN python -m pip install --no-index --find-links=/tmp/wheels mcpforge \
    && rm -rf /tmp/wheels

USER 10001:10001
WORKDIR /home/mcpforge
EXPOSE 8765

ENTRYPOINT ["mcpforge"]
CMD ["--help"]
