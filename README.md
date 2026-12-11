# Vitrina

Min-style interface for Firefox Developer Edition: fluid ink-glass aesthetics,
dynamic per-site accent colors, and tactile island tabs. Ships as a
WebExtension Experiment (MV2) that injects chrome-level stylesheets and
rearranges native toolbar widgets.

> **Firefox Developer Edition / Nightly only — NOT regular Firefox.** Vitrina
> is a WebExtension Experiment, which needs two things that the release channel
> forbids: the `experiment_apis` mechanism (`extensions.experiments.enabled` is
> locked off in release builds) and the ability to load an unsigned package
> (`xpinstall.signatures.required=false` is ignored in release builds, and
> Mozilla never signs experiment APIs). ESR can work only if experiment prefs
> are enabled by policy. Install it on Developer Edition as an unsigned
> extension (see below).

## Install with Scoop

```powershell
scoop bucket add versions
scoop bucket add hrkcz001 https://github.com/hrkcz001/scoop_bucket
scoop install hrkcz001/vitrina
vitrina status
```

The package depends on `versions/firefox-developer`. Plain installation and
updates do not close Firefox or modify its profile or security preferences.
They install the payload, CLI and Start Menu shortcut only. A fresh install
is not ready to launch until the explicit repair below has completed.

The Start Menu contains `Vitrina`, plus `Firefox Dev` and
`Firefox Dev Profile Manager` from the browser dependency. Vitrina does not
hide or remove the dependency's shortcuts. Use `Vitrina` to launch the exact
managed Scoop profile; the Firefox shortcuts can select a different default
profile. No desktop shortcut is created by Vitrina.

Close Firefox Developer Edition, then explicitly deploy:

```powershell
vitrina repair
vitrina launch
```

The target is the existing `<ScoopRoot>/persist/firefox-developer/profile`.
Repair preserves unrelated files and policies, configures the existing
profile and enterprise policy, permits unsigned experiments for this Developer
Edition installation, disables Firefox's internal updater through
`DisableAppUpdate`, and force-installs Vitrina from its stable local Scoop
package path. It does not pre-copy an XPI into the Firefox profile. Do not use
this installation for untrusted experiment extensions.

The helper refuses to modify a running or locked profile. `vitrina status` is
read-only and reports hashes and pending repair. `vitrina launch` starts an
already repaired deployment and refuses to launch when repair is pending.
Firefox must be closed before either action. No autostart is installed.

## Update and remove

Do not put Firefox or Vitrina on Scoop hold. Close Firefox and run:

```powershell
scoop update
scoop update firefox-developer vitrina
vitrina repair
vitrina launch
```

The persisted `distribution/policies.json` survives Firefox package upgrades.
After restarting, `about:policies` must show `DisableAppUpdate: true`.
`about:config` preferences alone are not a reliable updater lock. Scoop can
still replace the browser package. The current release is tested with
Firefox Developer Edition 162.0b5.

With Firefox closed, `scoop uninstall vitrina` detaches Vitrina's managed XPI
and force-install rule. It does not uninstall Firefox, purge its profile,
remove bookmarks or extension settings, or re-enable Firefox self-updates.
The experiment preferences remain unchanged; review them explicitly when
stopping use of experiment extensions. Vitrina purge also preserves the
Firefox-owned profile.

To remove both packages, close Firefox and uninstall Vitrina first, then
`firefox-developer`. Ordinary Scoop uninstall retains the persisted Firefox
profile, so reinstalling is not a clean reset: bookmarks and settings return.
Run `vitrina repair` again after reinstalling. Purging `firefox-developer`
with `--purge` deletes that persisted profile and its bookmarks; do not use it
unless you intend to discard that data.

## Manual XPI installation

1. Download `vitrina.xpi` from the [latest release](https://github.com/hrkcz001/vitrina/releases).
2. In Firefox Developer Edition set `xpinstall.signatures.required` to `false`
   and `extensions.experiments.enabled` to `true`.
3. In `about:addons`, use the gear menu and `Install Add-on From File`.
4. Choose the XPI and restart Firefox Developer Edition.

Manual installation does not configure policy or disable Firefox updates.
Never copy an XPI over a running profile's locked extension file.

## Features

- Single 32px bar: island tabs, collapsing URL bar, hamburger + control-button flyouts
- Dynamic accent color from each site's `<meta name="theme-color">` (fallback:
  curated palette / deterministic per-domain color)
- Click on the active tab focuses the URL bar (Min-browser behavior)
- Pinned extension buttons deck
- Bookmark pages with shared explicit rows, sparse icon positions and native hover labels
- Themes: `ink` (ink & glass) and `gloss` (monochrome gloss)

### Bookmark pages

Square Roman-numeral page buttons on the far left fill vertically, then start
another column when they reach the shared row count. Their separate action
column keeps `+` and `−` out of the numbered grid. The left `+` creates and
selects an empty page; its `−` removes only the selected empty page. Existing
bookmarks and their exact row/column positions remain on page I when upgrading.

To move a bookmark or folder to another page, drag it over that page's number,
wait for the page to switch, then drop into the target cell. Native Places
identities, folder contents and the layout on other pages stay intact.

The right `+` adds a row to every page. A row's `−` removes it only when empty
across all pages. A dimmed `−` means the current page is empty there but another
page still contains bookmarks; its tooltip explains why removal is blocked.
Page selection and layout persist in the Firefox profile.

## Development

```
extension/
  manifest.json      MV2 + experiment API registration
  schema.json        experiment API schema
  api.js             privileged parent-process code (widgets, sheets, accent)
  background.js      storage <-> experiment API bridge
  content-script.js  reports <meta theme-color> from pages
  popup/             theme picker
  themes/            theme stylesheets (injected per-window as USER_SHEET)
docs/ANALYSIS.md     architecture analysis & refactor plan
docs/PLAN.md         phased execution plan
```

## Roadmap

See [docs/ANALYSIS.md](docs/ANALYSIS.md) for the phased refactor plan
(bug fixes → theme system with per-theme CSS + optional settings schema).

## Author

Andrej Morozov, with AI assistance.

## License

Apache-2.0 — Copyright 2026 hrkcz001
