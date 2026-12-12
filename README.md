<img src="docs/images/icon.svg" alt="Vitrina icon" width="64" height="64">

# Vitrina

[![Scoop version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fhrkcz001%2Fscoop_bucket%2Fmaster%2Fbucket%2Fvitrina.json&query=%24.version&label=Scoop&color=b6a16b&style=flat-square)](https://github.com/hrkcz001/scoop_bucket/blob/master/bucket/vitrina.json) [![Release](https://img.shields.io/github/v/release/hrkcz001/vitrina?style=flat-square&label=release)](https://github.com/hrkcz001/vitrina/releases) [![Verify](https://img.shields.io/github/actions/workflow/status/hrkcz001/vitrina/verify.yml?branch=main&label=Verify&style=flat-square)](https://github.com/hrkcz001/vitrina/actions/workflows/verify.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-555555?style=flat-square)](LICENSE)

A compact interface for Firefox Developer Edition and Nightly. Island tabs, per-site accents, wrapping icon-only bookmarks and native flyouts. Choose Ink or Gloss from the extension popup.

In development. The interface and behavior are still changing.

This is a privileged WebExtension Experiment, not a theme for regular Firefox. The manifest requires Firefox 140 or newer.

## Installation

From PowerShell:

```powershell
scoop bucket add versions
scoop bucket add hrkcz001 https://github.com/hrkcz001/scoop_bucket
scoop install hrkcz001/vitrina
```

Close Firefox Developer Edition before deployment:

```powershell
vitrina repair
vitrina launch
```

Installation alone only adds files, CLI and shortcuts. `repair` explicitly configures Scoop's `persist/firefox-developer/profile`, enables unsigned experiments, installs Vitrina by policy and disables Firefox and Vitrina self-updates. Keep Scoop updates enabled. Do not use this browser profile for untrusted experiment extensions.

For manual installation, download `vitrina.xpi` from [Releases](https://github.com/hrkcz001/vitrina/releases). In Developer Edition or Nightly, set `xpinstall.signatures.required` to `false` and `extensions.experiments.enabled` to `true`. Use `about:addons` → gear menu → Install Add-on From File, then restart. Manual installation does not configure update policy.

## Usage

```powershell
vitrina status
vitrina launch
```

Use the Vitrina shortcut to select the managed profile. Firefox's own shortcuts can select a different one. `status` inspects deployment files; it does not prove the interface is active in a running browser.

Close Firefox before updates, repair or removal:

```powershell
scoop update
scoop update firefox-developer vitrina
vitrina repair
vitrina launch
```

## Notes

- The helper refuses a running or locked managed profile. Do not overwrite an in-use XPI.
- Deployment preserves unrelated files and policies. Check `about:policies` for `DisableAppUpdate = true`; use Scoop for updates.
- Remove Vitrina before its Firefox dependency. `scoop uninstall vitrina` preserves Firefox's profile, bookmarks and settings, even with Vitrina purge. It does not revert experiment preferences or re-enable the updater.
- Purging `firefox-developer` itself deletes its profile. Ordinary uninstall retains it; reinstall is not a clean reset and may need repair.

## Bookmark pages

Square Roman-numeral page buttons on the far left fill vertically, then start
another column when they reach the shared row count. They use the same size and
vertical inset as ordinary bookmark icons in each theme. Right-click a page
number and choose `Remove empty bookmark page` to remove that page without
changing the current selection first. Occupied pages cannot be removed.

The left `+` creates and selects an empty page. Both `+` controls peek 3px from
the window edges and slide into view when the pointer approaches the edge or
when reached by keyboard focus. They do not reserve space or add toolbar height.
Existing bookmarks and their exact row/column positions remain on page I when
upgrading.

To move a bookmark or folder to another page, drag it over that page's number,
wait for the page to switch, then drop into the target cell. Native Places
identities, folder contents and the layout on other pages stay intact.

The right `+` adds a row to every page. A row's `−` removes it only when empty
across all pages. A dimmed `−` means the current page is empty there but another
page still contains bookmarks; its tooltip explains why removal is blocked.
Page selection and layout persist in the Firefox profile.

## Development

```powershell
pwsh -File build.ps1
node --test tests/*.test.js
powershell -File tests/packaging.Tests.ps1
```

`build.ps1` writes `dist/vitrina.xpi`. Its `-Install` switch deploys and is not a build-only check. See [architecture](docs/ANALYSIS.md), [manifest](extension/manifest.json) and [deployment helper](packaging/vitrina.ps1). Static and packaging checks do not establish live browser rendering correctness.

## License

[Apache License 2.0](LICENSE).

Documentation edited with help from [Hermes Agent](https://github.com/NousResearch/hermes-agent).
