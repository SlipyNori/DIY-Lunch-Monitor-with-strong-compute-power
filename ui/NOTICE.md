# Notice

This directory is copied from the `ui/` directory of
[open-flight/openflight](https://github.com/open-flight/openflight) at commit
`bc936c1c3b97c617a88465d329f8635face438f3`, licensed AGPL-3.0-or-later.
Individual source files do not carry a per-file header; this notice covers them.

Changes from the original:

- Removed: `electron/`, `node_modules/`, `dist/`; the `"main"` field, the `electron`
  script and the `electron` devDependency in `package.json`; the
  `electron/**` test glob in `vite.config.ts`.
- Removed test `tests/isolateProfilesPath.test.ts` (it tested the old OpenFlight
  Playwright config, which was replaced).
- `playwright.config.ts` now runs only `tests/smoke.spec.ts` against the diylm mock
  server. The OpenFlight e2e suite in `tests/e2e/` targets OpenFlight's own backend
  and is kept unmodified but not run.
- The Debug tab is hidden unless the server reports `debug_mode` (radar-only panel).
