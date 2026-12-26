FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache --no-install-project
COPY research_team research_team
RUN useradd --create-home app && mkdir data && chown app data
USER app
VOLUME /app/data
# Inside the container it must listen on every address, so it only starts once a password is set.
ENV BIND_HOST=0.0.0.0
EXPOSE 8000
CMD ["python", "-m", "research_team"]
