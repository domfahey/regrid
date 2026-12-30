# Contributing

This is an unofficial community repository not affiliated with Regrid. Bug reports, documentation improvements, and focused pull requests are welcome.
Read [AGENTS.md](AGENTS.md) for repository conventions and
[docs/architecture.md](docs/architecture.md) for design boundaries. Follow the
[code of conduct](CODE_OF_CONDUCT.md).

## Development

Install Python 3.11+ and uv, fork the repository, and create a branch:

```sh
# After forking on GitHub, substitute your GitHub username below.
git clone https://github.com/YOUR_USERNAME/regrid.git
cd regrid
git switch -c describe-your-change
make install
make format
make check
```

`make check` runs lint, formatting checks, type checking, and mocked tests with
at least 95% combined line/branch coverage overall and per module. No credentials are needed.
Run `make help` to list all available targets, and `make e2e` for local HTTPS tests (OpenSSL
and localhost sockets are required).
For HTML map rendering changes, also run the opt-in headless-browser QA suite via
`uv sync --group dev --group browser` and `make browser-qa` (which also runs in CI on
Ubuntu Python 3.12 using vendored Leaflet; add `--live-cdn` via
`.venv/bin/python -m pytest -m browser --live-cdn` to check live Leaflet/Esri loads).
Do not run `make live` or `make live-full` as ordinary tests: they require your own account and may
consume paid records; see [docs/verification.md](docs/verification.md) for the full verification
and release QA guide. Never attach tokens, `.env`, private records, or unredacted
HTTP logs to issues or pull requests. Use synthetic fixtures.

Add regression tests for behavior changes, preserve raw response/CLI compatibility,
and update relevant docs and `changelog.md`. Keep changes focused and describe
what changed, why, tests run, and any unverified gates in the PR.
Use Conventional Commit subjects such as `fix: preserve omitted fields`.

## Plugin changes

Canonical skills live under `plugins/regrid-research/skills/` and slash commands live
under `plugins/regrid-research/commands/` (shipped in the Claude Code and Cowork archives
only). Edit offline helpers under `src/regrid/offline/` and sync them with `make sync`
(`.venv/bin/python scripts/sync_skill_helpers.py`) rather than editing the skill
copies directly. Edit US parcel/addon field catalogs under `src/regrid/data/*_fields.json`,
regenerate `src/regrid/parcel_fields.py` plus the compact skill `references/*_fields.json`
catalogs with `make generate`, and use `make schema-check` for a zero-token drift check
against Regrid's five public US `/schemas/*` endpoints. Build archives with `make plugin-build`
(`.venv/bin/python scripts/build_claude_plugins.py`); generated archives stay in
ignored `dist/`. Validate eval fixtures with `make eval-validate`. See the
plugin's [evaluation guide](plugins/regrid-research/evals/README.md).
Structural checks, model evaluations, and Cowork acceptance are separate gates.

Report vulnerabilities privately using [SECURITY.md](SECURITY.md).
Contributions are provided under this project's MIT license. Regrid service access
and data remain subject to Regrid's terms; never contribute credentials or data
you lack permission to share.
