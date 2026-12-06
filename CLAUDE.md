# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- No response cache: never store API answers on disk (see AGENTS.md).
- Run the full quality gate before committing (see AGENTS.md): ruff,
  ruff-format, codespell, deptry, interrogate, mypy, ty, pytest, docs build.
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- The registration key is a secret: never log it or write it to a file.
- Tests never call BLS, and never count against the real quota ledger
  (`tests/conftest.py` moves it to a temporary folder).
- Releases bump the version in `pyproject.toml`, `CITATION.cff`, the README
  citation and `uv.lock` together. Publishing a GitHub release uploads to PyPI (`publish.yml`).
- Citation and data terms: keep `CITATION.cff`, the README citation and the README
  "Data and terms" section up to date; commit or ship nothing that BLS's terms forbid redistributing.
