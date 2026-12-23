# Contributing to mcpforge

Thanks for helping improve mcpforge. Bug fixes, documentation improvements, new tests, and focused features are welcome.

## Development setup

Python 3.10 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
```

Run the checks that CI runs:

```bash
ruff check mcpforge tests scripts
python -m pytest -q --cov=mcpforge --cov-branch --cov-report=term-missing
python scripts/verify_site.py
```

The coverage gate is 90% branch coverage for `mcpforge/`.

## What to test

- **Behavior changes:** add or update focused tests under `tests/`. Protocol changes should cover both the current protocol and any legacy versions affected.
- **Spec handling changes:** verify JSON and YAML inputs, OpenAPI 3.x and Swagger 2.0 where relevant, and error paths.
- **Upstream or security changes:** cover rejection paths and the safe success path. Never require real internet access or real credentials.
- **Showcase changes:** keep all asset paths relative, update `assets/demo/posters/` when a demo screen changes visibly, and run `python scripts/verify_site.py`. Browser end-to-end checks are optional locally and should be run when changing `preview.html`, `assets/js/`, or `demo/`.

To refresh demo posters with Playwright:

```bash
python -m pip install -e ".[site]"
python -m playwright install chromium
python scripts/capture_media.py --only studio catalog doctor console audit
```

To view the showcase locally:

```bash
python -m http.server 8765
# Then open http://127.0.0.1:8765/preview.html
```

Add `?lang=ar` to open the Arabic RTL view. All URLs inside the site are
relative so the same files work under a GitHub Pages project subpath.

## Pull requests

1. Keep each pull request focused on one problem.
2. Update tests and documentation with the code.
3. Add a line under `Unreleased` in `CHANGELOG.md` for user-visible changes.
4. Describe what you ran and any tradeoffs in the pull-request template.
5. Do not include secrets, private API specs, or real customer data.

## Licensing of contributions

By contributing code you agree that it is released under the MIT licence in
[`LICENSE`](LICENSE). By contributing original data, fixtures, screenshots, or
other media you agree that it is released under CC-BY-4.0 as described in
[`LICENSE-DATA.md`](LICENSE-DATA.md). Do not contribute material you do not have
the right to license.

## Reporting security issues

Do not open a public issue for vulnerabilities. Follow [SECURITY.md](SECURITY.md).

## Code of conduct

Participation is covered by [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
