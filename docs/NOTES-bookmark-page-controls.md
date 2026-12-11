# Bookmark page-control correction

## User contract

- At most twelve bookmark pages, matching the row bound.
- Use the literal compact label IIX for page eight, not VIII.
- Page add/remove are NOT framed page selectors. Put them below the selector block and use the existing borderless row-control styling.
- Smaller page selectors with visible spacing, a different low-profile Roman-numeral font and muted text/frames.
- While a native bookmark icon is lifted, wheel up/down must select the destination page without ending its drag; release drops on that page.
- Preserve native Places identities/order and global row/column maps. For legacy layouts over twelve pages, the capped view combines excess pages into XII; retain the exact original preference in a separate recovery snapshot before the first explicit layout write.
- Owner Firefox is currently open. Do not deploy, restart or rearrange that profile during implementation. Verify in disposable native fixtures first.

## Starting state

- Base HEAD: 6e2228478b64e39328847659155d97114b13fd59.
- Pre-existing untracked docs/NOTES-bookmark-scroll.md must be preserved.
- Source/installed release: 1.2.5. No edits yet at checkpoint creation.
- Baseline focused Node/CSS suites: 75 passed, zero failed.
- Native dependency environment: C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch/vitrina-ui-venv/Scripts/python.exe.
- Native installed browser input: C:/Users/hrkcz001/scoop/apps/firefox-developer/current/firefox.exe. Test runner must copy distribution and use a new scratch profile with GlobalFirefoxSnapshot.
- Default python and python3 lack marionette_driver. TMPDIR currently resolves to system Temp; all new scratch artifacts must explicitly use the Hermes scratch directory.

## Investigation and acceptance

- Existing wheelPage handles ordinary wheel but real drag-session wheel must be probed before changing event routing.
- Before CSS changes, collect native selector/action geometry, label paint and ancestor clipping data from the unchanged release.
- Use vertical RED/GREEN slices. Native acceptance requires geometry, trusted input and inspected screenshots in Ink and Gloss; a synthetic drag or ordinary wheel is not acceptance of the user's held-drag gesture.
- Review current changed bytes independently before commit; no unrelated deployment/packaging rewrite.

## Superseded pre-recovery candidate

- Candidate version: 1.2.6. XPI SHA-256: e30b4d2cee45a1e1d63631a65dfa71be51dcfe9e1d710390653cec0611724c89. Every extension source file matches the corresponding archive entry.
- Node/CSS suite: 102 passed, zero failed or skipped. Native-runner helper regressions: 8 passed. Static added-line scan and git diff --check passed.
- Native Firefox reports 162.0, BuildID 20261202090538. The exact XPI passes 33 page/upgrade/restart checks, six Ink/Gloss edge cases and nine general native UI checks. Same-window upgrade from 1.2.5 preserves native widgets, GUID order and exact legacy preference bytes; restart preserves the resulting sparse page layout.
- Existing wheelPage routing already supports an active Gecko Places drag; no additional drag-session interception was necessary. The regression starts one native EventUtils drag with the original Places payload, sends trusted down/up/down wheel input, asserts pages 1/0/1, the same session and move effect, then drops into page 1 column 7. Other saved cells, native node identities and Places indices remain unchanged. Both bookmark and folder payloads have separate unit characterization.
- EventUtils plus trusted WebDriver input is native Firefox automation, not physical OS gesture verification. A raw WebDriver pointer probe already had dropEffect none before wheel input, including the no-wheel control. It is not evidence of a wheel-induced product failure, and it is not counted as successful physical drop coverage. Its old _draggedElt?._placesNode GUID diagnostic was invalid: native _draggedElt is already the Places node, so the null result does not establish lost source bookkeeping.
- Chrome screenshots were reviewed separately: all twelve labels, including IIX and XII, fit with visible gaps and muted serif lettering in both three-row themes. At one row/twelve pages, the intentional horizontal selector viewport clips the final offscreen tab until scrolled; bottom-edge hit testing and trusted selector/action activation pass. Plus/minus are borderless 24px controls beneath the entire selector block.
- Firefox global startup/profile-registration snapshots match after each acceptance run. No install, restart or rearrangement was performed in the owner's profile.
- Evidence root: C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch. Consolidated result: vitrina-page-controls-verification.json. Exact native receipts: vitrina-page-controls-native-verified/receipt.json, vitrina-page-controls-edges-final/receipt.json, vitrina-page-controls-ui-final/receipt.json. Physical OS gesture verification remains unperformed.

## Current overflow-safe candidate

- Version 1.2.6, XPI SHA-256: 17d961a5ec347ed86bdbe0389f2f54cf17960a0b5bc2bccf73c9b776ab95e444. All extension source files match the archive entries. Package: C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch/vitrina-page-controls-candidate-2/vitrina.xpi.
- Late reconnaissance confirmed that a twelve-page cap necessarily merges old pages XIII..LXIV into XII. Native bookmarks are not deleted, but collisions can reflow presentation cells. The earlier preservation claim does not mean those old page distinctions survive in the capped active state.
- Before the first explicit command writes a legacy over-cap v2 layout, writeState saves the original preference bytes once to extensions.vitrina.bookmarks.rows.beforePageLimit12. Setup/render do not write either preference. Selection, row addition/removal and drop persistence all use this helper. Backup failure leaves the original source preference unchanged; subsequent writes and restarts do not replace the recovery snapshot.
- Recovery preserves the old layout data, not an automatically selectable thirteenth page. To use the full original page separation again, first return to a version that supports the original page count, then restore the backup string to extensions.vitrina.bookmarks.rows. Do not restore it into a twelve-page build and expect the cap to disappear.
- Regression was RED before the backup helper and GREEN afterward. Final integrated Node/CSS suite: 104 passed, zero failed or skipped. Native-helper/receipt regressions: 8 passed. Static added-line scan and git diff --check passed.
- Exact new XPI passes 35 native page/upgrade/restart checks, six Ink/Gloss selector edge cases and eight general native UI checks on Firefox 162.0. The pages gate upgrades from 1.2.5 in the same window and verifies both held-drag wheel directions, the retained native session, exact sparse-cell drop and restart. It also verifies byte-exact overflow recovery through the first command, later writes and restart.
- Exact new receipts: vitrina-page-controls-recovery-native/receipt.json, vitrina-page-controls-recovery-edges/receipt.json and vitrina-page-controls-recovery-ui/receipt.json under the evidence root. The general UI gate in this run is fresh-install/restart, not another upgrade claim. All three runners verified global Firefox startup/profile registration against their original snapshots.
- Fresh Ink/Gloss chrome screenshots were inspected separately. Three-row selectors show all twelve labels with spacing and actions underneath; the one-row overflow viewport has no extra vertical clipping. The plus background and minus hover treatment intentionally match the corresponding row controls.
- Physical OS dragging remains unverified. The owner's profile remains untouched. No new release, Scoop publication or owner-profile deployment is implied by these candidate results.
- Verified diagnostic limitation against the extracted Firefox 162 source: Actions.sys.mjs:3132-3136 sets allowToHandleDragDrop; EventUtils.js:737-745 routes mouseup into _maybeEndDragSession, and lines 569-595 explicitly omit drop and call endDragSession(false). The fuller native helper dispatches an accepted destination drop at 4107-4146 and completes with endDragSession(true) at 4176-4224. This explains missing completion events in the raw WebDriver probe without requiring a production wheel patch. The current acceptance explicitly re-evaluates dragover on the destination and uses EventUtils drop completion; it does not claim stationary physical release or OS input coverage.
- Delayed review deleg_91bfc1d0 passed with no security or logic findings. Its CSS and manifest hashes still match current files, but its bookmarks.js hash e12aafb4b331edfd8a9aa4bce2d2b21a69984aa9c97028fd55ecc9eb6065026a predates the recovery helper. Current bookmarks.js is 960313043a8158b3869f83ecccdf6ae86d19df9426f75d9c0f842251646793bd. Preserve approval only for unchanged seams; this is not final approval of writeState. Its requested trusted held-drag wheel gate is already covered by the current exact-XPI receipt.
- Delayed test review deleg_fbc75224 found no blockers or untruthful native-input claims. CSS-test and selector-edge hashes still match; bookmark unit/native-pages hashes predate the recovery tests, so this is not approval of those additions. Its optional non-null-session assertion is test hardening, not a demonstrated product failure. Spacing is required to be visible, not an independently specified exact 4px user contract.
- Final independent review deleg_04df8265 passed with no security or logic findings, covering all seven production/test files including writeState and the recovery tests. Parent verification confirmed all seven hashes still match the reviewed snapshot and the accepted XPI still matches every extension source file. The general UI rerun subsequently completed with eight checks against the same XPI; its receipt and the consolidated record now identify the current candidate. No additional production changes followed the final review.
