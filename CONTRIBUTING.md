# Contributing

Follow the conventions in [AGENTS.md](AGENTS.md). They apply to people and coding agents alike.

## Development

Open the repository in its [dev container](https://containers.dev), or install [uv](https://docs.astral.sh/uv/) and run `uv sync`.

## Checks

Run these before committing. CI runs the same checks.

```shell
uv run pytest
uv run ruff check
uv run ruff format --check
uv run mypy
```

To validate the integration with [hassfest](https://github.com/home-assistant/actions#hassfest):

```shell
docker run --rm -v "$PWD":/github/workspace ghcr.io/home-assistant/hassfest
```

To run the tests in the dev container from a terminal, with the [Dev Container CLI](https://github.com/devcontainers/cli):

```shell
devcontainer up --workspace-folder .
devcontainer exec --workspace-folder . uv run pytest
```
