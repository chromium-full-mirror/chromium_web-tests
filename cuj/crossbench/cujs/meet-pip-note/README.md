# `meet-pip-note` CUJ

## Overview
Benchmarks collaborative note-taking in Google Docs alongside an active Google Meet call running in Picture-in-Picture (PiP) mode from a background tab in the same browser window. Unlike `meet-note`, which opens Google Docs in a second browser window, `meet-pip-note` opens Google Docs in a new tab of the same window while Meet renders in a floating PiP window, stressing single-window tab backgrounding, PiP video compositing, WebRTC media pipelines, and interactive typing responsiveness simultaneously.

## Variants

| Variant | Config File | Key Differences |
| :--- | :--- | :--- |
| `9p` | `9p.page-config.hjson` | 9 total participants (8 Bond bots + 1 user, 4x4 tiled layout) in PiP; camera background blur disabled; no extra background tabs. |
| `9p-5tabs` | `9p-5tabs.page-config.hjson` | Same as `9p`, but preloads 5 heavy static `power_LoadTest` snapshot tabs (`amazon_product`, `apple_small`, `amazon_search`, `bbc`, `wattpad`) in background tabs before joining the Meet call. |

## Workflow
- **Prerequisites & Setup**: Requires Google test account credentials and Bond API service-account secrets (`9p-5tabs` also requires live network access to the static `power_LoadTest` snapshots at `https://storage.googleapis.com/chromiumos-test-assets-public/power_LoadTest/2023-08-09/`). Launches Chrome with `--use-fake-ui-for-media-stream`, optionally preloads 5 heavy static snapshot tabs (`9p-5tabs`), configures 720p send / 1080p receive video caps and background-blur state, joins the Meet call, and marks `'meet-joined'` once participant videos render. Enters Picture-in-Picture via Meet's `More options` -> `Open picture-in-picture` menu (verifying `"Your Meet call is in another window"`), then opens a new blank Google Doc in a new tab (`_new_tab`) of the same browser window and focuses the Docs editor canvas.
- **Main Actions**: Types a 50-character pangram sentence repeatedly into the Google Docs canvas using paced native keyboard input at 50 WPM (500 characters / 100 words over 2 minutes total) while the Meet conference renders concurrently in the floating PiP window with Meet (and any preloaded tabs) in background tabs.
- **Teardown**: Moves the newly created Google Doc to Drive Trash via the Docs File menu so test accounts do not accumulate untitled documents, and removes all provisioned Bond bots from the Meet call.

## Metrics & Invariants (Preserve When Healing)
- **Single-Window Background Tab with Active PiP**: Keep Google Docs in a new tab of the same browser window (`_new_tab`, not `_new_window`) and verify Meet enters Picture-in-Picture (`"Your Meet call is in another window"`) before switching to Docs so Meet renders via PiP from a background tab.
- **Preloaded Background Tab Retention (`9p-5tabs`)**: Open Meet in `_new_tab` after loading the 5 static `power_LoadTest` snapshot tabs so all 5 tabs remain open in the background throughout the call and note-taking phase.
- **`'meet-joined'` Gate & Blur State**: Preserve `'meet-joined'` (which gates post-join Meet smoothness and jank metrics in `common-metrics/meet_jank.textproto`), participant bot counts, 720p/1080p resolution caps, and verified background-blur state.
- **Native Input & Docs Trash Cleanup**: Use native touch clicks and paced native keyboard typing throughout, and preserve the end-of-run Docs trash cleanup flow to prevent Google Drive clutter.
