# Bookmark scrollbar and control acceptance

## Current task

- Keep native Places button identity, indexed order and sparse page/row layout.
- Use a per-window USER_SHEET-compatible DOM range below the fixed grid; do not change all theme sheets to AGENT origin.
- Count a giant first-column title before hover while retaining the established themed hover-label appearance.
- Reduce plus/minus glyphs from 22px to the intermediate 18px size, center row-control highlights, thin page frames to 1px, and verify vertical page fill in both themes.
- Do not install into or restart the owner's actively arranged profile. The user is AFK; finish using disposable fixtures.

## Earlier candidate evidence

The evidence in this section predates the two selector-edge corrections below and is not final release approval.

- Native anonymous scrollbar rules are excluded from USER_SHEET. A normal HTML range was probed successfully before implementation.
- Current range and full-title reservation pass native trusted drag synchronization and giant-first-title checks with an exact XPI in scratch.
- Windows headed WM_NCHITTEST returns HTCLIENT for the range. Windows did not grant foreground access, so a real desktop mouse drag was skipped; trusted Marionette pointer drag was exercised instead.
- The stricter both-theme gate found Gloss clipping: PersonalToolbar computes max-height:48px and overflow:clip. Its range is below that bound. Ink computes max-height:none. Evidence: vitrina-scroll-gloss-red-1/receipt.json under Hermes scratch.
- Native control RED uses the old current-XPI snapshot: 22px glyphs and 2px page borders. Evidence: vitrina-controls-red-1/receipt.json and screenshots under scratch.
- Final current payload SHA-256: c55034f158f70ca031365d10a12ed4dcb7e40d69f3f07e86d6572b9b314406c8. Live Firefox reports 162.0, BuildID 20261202090538.
- Final headed scrollbar/control gate passes both Ink and Gloss: 18px glyphs, matching 24px square row slots, 1px page frames and vertical-then-column fill. Gloss no longer clips multiple rows or the range. Evidence: vitrina-controls-green-1/receipt.json and its six chrome screenshots.
- Final page and upgrade/restart gates pass against the same payload. The upgrade from 1.2.4 preserves exact legacy preference bytes and native Places order. Evidence: vitrina-controls-pages-final-1 and vitrina-controls-pages-upgrade-final-1.
- Final UI regression gate also passes against the same payload, including an in-window upgrade from 1.1.11, trusted row clicks, both themed hover labels, sparse/boundary native drags, history commands, Extensions and persisted restart. Evidence: vitrina-controls-ui-final-1.
- Screenshot review confirms centered row glyphs/highlights, thin page frames, non-overlapping vertical selector fill and readable hover labels in both themes. The fourth selector wraps to a second column with three shared rows by design; an unlimited single column is not the contract.
- Full Node suite: 99 passed, zero failed or skipped. Static added-line scan found no credential literals, shell=True, eval/exec, unsafe pickle loading or debug logs.
- A delayed review of the earlier capped-title candidate identified missing first-column overflow. That finding is superseded by the current uncapped labelReserve and pointer-free extent: final live evidence records a hidden-before-hover title width of 13263px against a 952px viewport, with the range visible and max 12311.
- Frozen final ZIP SHA-256: 5472f97289c935d0cd6f894ae5b9c3884173e6f8b7f23b0a9ba0435f11c2563a. Embedded XPI remains exactly c55034f158f70ca031365d10a12ed4dcb7e40d69f3f07e86d6572b9b314406c8, so the preceding rendered UI evidence applies to its unchanged bytes.
- Final frozen-archive Scoop lifecycle passes 13 checks, including locked/unlocked upgrade, cached offline reinstall, uninstall/purge preservation and unchanged user PATH. Its dependency is a stub; this is packaging evidence only. Receipt: vitrina-scoop-1f471f85cf0e4a549aa565738027b0ba.result.json.
- The earlier frozen candidate completed deployment, scrollbar, pages and UI gates on Firefox 163. Its first pages run failed because the isolated helper did not create a missing distribution directory; after a real RED/GREEN helper regression the rerun passed. Historical failure is retained at vitrina-1.2.5-final-release/native-pages-163.log, not discarded. These results certify the earlier hashes above, not the selector-edge corrections below.

## Superseding selector-edge candidate

- Late CSS review identified two actual defects, reproduced in official Firefox 163: both page actions shrank to 28x14 at one shared row; non-overlay horizontal scrolling clipped the final selector row by 8px.
- The new native-bookmark-selector-edges.py gate failed all four Ink/Gloss cases against the previous frozen XPI. A column-flow action grid fixed the one-row controls without changing multi-row order. Intrinsic tab/wrapper heights fixed the scrollbar overlap. All four native cases now pass, including trusted action/tab clicks and bottom-edge hit testing. Screenshots were independently inspected. Evidence: vitrina-selector-edges-red and vitrina-selector-edges-green under scratch.
- Current archive SHA-256: 17a22363ce544a9c29a48b0d097f0f7cc2e402a56b3fa85a4f022c1724f187a7. Embedded XPI: 3435b119ffd83495c29e14879f402da377cf389b554b0f3048a52983accf5e50. Source and wrapper parity were verified before freezing.
- Full integrated Node suite: 99/99. Native-helper and receipt regressions: 8/8. The isolation-failure regression reproduced passed:true before the reporting fix; the runner now publishes success only after behavior and isolation both pass, records isolation errors and rethrows them. Packaging: 38/38 through the PowerShell Core entrypoint into Windows PowerShell 5.1.
- Exact-archive Scoop lifecycle passed 13/13 checks with unchanged user PATH and dependency-owned profile. Receipt: vitrina-scoop-087c54abad8c4100bb9e8b13de378511.result.json. Its browser is an explicit stub, so this certifies packaging only.
- Current-archive native deployment, both-theme headed scrollbar, page/upgrade/restart and UI regression checks all passed on official Firefox 163; headed scrollbar/control checks also passed on installed engine 162. The scrollbar receipt includes behaviorPassed:true and globalStateUnchanged:true from the corrected reporting tail. Full receipt: vitrina-1.2.5-release-final2/native-gates.json.
- Extended native-bookmark-pages.py to measure every visible row-minus square and glyph, verify 18px fonts, the plus-only -1px optical correction, track-centered 24px highlights and final plus/minus top alignment. The complete pages/upgrade/restart runner passed against the unchanged final XPI on engine 163. Evidence: vitrina-final-row-alignment/receipt.json. The scoped independent receipt/selector review subsequently passed. The owner profile remains untouched.

## Published candidate

- Released v1.2.5-vitrina from source commit 6e2228478b64e39328847659155d97114b13fd59. The final ZIP differs from the preceding frozen candidate only in README and its icon; accepted XPI and deployment wrappers are unchanged.
- Published ZIP SHA-256: 000bb0dd55db02fd3dd53f12b50948b1b38b8433bb36fd3fc29aab77e2e83dfb. XPI SHA-256: 3435b119ffd83495c29e14879f402da377cf389b554b0f3048a52983accf5e50. Both uploaded assets were downloaded again and verified, including archive integrity, extraction and a read-only CLI status smoke test against an empty scratch root.
- Exact published archive passed 13 Scoop lifecycle checks and native deployment/adoption/removal on Firefox 163. Node 99/99, Python helper/receipt 8/8 and packaging 38/38 passed. A later packaging invocation hit its 90-second wrapper limit; the complete rerun passed with a 420-second limit.
- Bucket commit d324d1b866a15253e24374fb7a8c55014dcff976 publishes version 1.2.5 with the verified URL and hash. Local exported-candidate tests passed in both PowerShell editions. Application CI 48850092987 and bucket CI 48851518671 both completed successfully.
- Release: https://github.com/hrkcz001/vitrina/releases/tag/v1.2.5-vitrina
- Consolidated evidence: C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch/vitrina-1.2.5-publish/verification.json. The owner profile and installed browser were not upgraded or restarted.

## Current 1.2.8 worktree status

- Page selectors now share each theme's ordinary native icon size and row inset: Ink 18px with 5px inset, Gloss 16px with 6px inset. Toolbar height remains rowCount times 28px. Page removal uses the selector context menu and no action rail.
- Candidate 72752cc1b29198c3e0ac6fe173e62ac306cbcbce9656245b7e6f45aaa49a6bf8 passed native plus and selector matrices with eight cases each, page/drag-wheel/restart acceptance, scrollbar acceptance and general UI regressions on Firefox 162. Evidence directories under Hermes scratch: vitrina-edge-native-3, vitrina-edge-selector-final-2, vitrina-edge-pages-final-2, vitrina-edge-scroll-final-2 and vitrina-edge-ui-final.
- Review then identified empty-toolbar centering moving the plus anchors and a continuous edge-to-selector hover interception risk. The final source moves action containers directly under PersonalToolbar and gives selectors hit priority over revealed plus overlays. It also adds a continuous pointer-trajectory assertion. These last changes are NOT covered by the preceding native receipts.
- Final integrated source passes 112 Node tests and 20 Python helper tests. Build succeeded to C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch/vitrina-edge-final/vitrina.xpi. This final archive is build/unit verified only; native acceptance remains incomplete.
- The user requested immediate shutdown of the work to restart the computer. No more Firefox runs or owner-profile deployment were performed. Do not publish or install this final candidate as fully accepted without rerunning native gates, including the fully empty native toolbar and continuous reveal-to-selector clicks/right-clicks. Existing helpers that test off-window plus centers must be reconciled with the final hit-priority contract before resuming.

## Completed 1.2.8 acceptance

- Resumed the interrupted work without changing or restarting the owner's Firefox profile. Final XPI SHA-256: 2243bb1cde8c06c7badad8f59f49b3798336fa62ab8b83abf6f7e7e4077d64cc.
- The revealed left plus shares paint space with the first selector, whose hit priority is intentional. Shared native input helpers now activate the exposed outer edge of the original plus, not the selector-covered center. Selector click and context-menu helpers can preserve the pointer trajectory after reveal.
- Screenshot inspection found the plus glyph showing through transparent selector surfaces despite passing hit tests. Selectors now paint their solid theme surface beneath the hover tint. Fresh Ink and Gloss crops show readable numerals without the crossing plus stroke.
- Final candidate passed ten plus cases, including a completely empty native toolbar in each theme; eight selector cases, including continuous reveal-to-first/last left-click and right-click trajectories, constrained overflow, and native menu activation; page drag/wheel/restart acceptance; scrollbar acceptance; and general native UI regressions. Live Firefox engine: 162.0, build 20261202090538. Global startup/profile registration remained unchanged for each run.
- Current evidence root: C:/Users/hrkcz001/AppData/Local/hermes/cache/scratch/vitrina-resume-1.2.8. Final receipts: plus-paint, selectors-paint, pages-paint, scroll-paint, ui-paint. Earlier receipts in that root are superseded by these final-payload runs.
- Scope is completion of the interrupted bookmark-control change, not the historical theme-system roadmap in PLAN.md. No release, Scoop publication, owner-profile deployment, or OS-level headed drag acceptance is claimed.

## Commands

Run node --test tests/*.test.js, build.ps1 -OutputDirectory to a new scratch package directory, then tests/native-bookmark-scroll.py against the exact XPI. Use --headed for Win32 hit testing; it must report any skipped OS gesture explicitly. The runner deletes test browser/profile payloads after checking global Firefox startup/profile registration against the initial snapshot. Review screenshots independently from its receipt.

Also rerun tests/native-bookmark-pages.py and tests/native-ui-regressions.py against the final XPI after integration. Their previous green receipts do not validate the latest source or payload.
