# OpenMarquee progress

## M0 and M1

The Linux virtual prototype is implemented. `openmarquee doctor` checks the YAML configuration and local paths. `show` writes a single marquee, `render` fits an image to the configured canvas, and `run` polls a JSON file for changes. The daemon suppresses duplicate game identities and identical frames, preserves the current frame during source errors, and retries failed display writes. Newer events supersede pending renders. An upload already in progress finishes before another starts.

Local PNG and JPEG artwork can be resolved by convention or an explicit override. Missing or unreadable artwork falls back to the game title. The renderer trims transparent padding, preserves aspect ratio and writes exactly the configured RGB dimensions. The example uses a generated synthetic logo. [Quickstart](../README.md)

### Verification

- Linux with Python 3.14.10 from the designated `.headless` environment. Built the wheel and installed it with the locked dependencies into a fresh temporary package directory. Checked the installed console entry point, `doctor` and the generated-logo example.
- `ruff check .` reported `All checks passed!`. `ruff format --check .` reported all 24 Python files formatted.
- `pytest` passed all 48 tests. Coverage includes a subprocess daemon run with malformed JSON, duplicate suppression, text fallback and idle blanking, plus simulated display failure, reconnect and latest-frame delivery.
- `mypy src/openmarquee` reported no issues in 17 source files.

Python 3.11 is the declared minimum. Runtime execution was verified on 3.14 only. CI and fresh-host deployment are pending. The prototype requires no runtime network access and uses local artwork directly. The persistent asset cache, ScreenScraper integration and physical LED driver remain later milestones. The panel model, measured dimensions, protocol, and hardware latency remain unverified. Project naming and the original-code license remain release decisions.

## Next milestone

Use the read-only snapshot API in MiSTer Monitor v2.12.0 as the M2 candidate. Validate the installed version and anonymized menu, arcade, console and exit snapshots from the user's MiSTer before choosing state and identity mappings. Then test the adapter with the virtual display and verify game changes on the live system. [Pinned MiSTer Monitor review](integrations/mister-monitor.md)
