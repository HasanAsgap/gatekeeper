# v1 baseline — Tracks 1–4 (17 files)

Reproduced 30 Nov 2026 by checking out the v1 pipeline (commit `2d6b029`) into
a temporary worktree and running it over the same 17 bundles the Mixed
Benchmark later ran (`fixtures/trap-pack/all/`). Each directory below holds
that file's v1 `trace.jsonl` and `status.json`.

| File | v1 verdict | v1 provenance hits | v1 step sequence |
| --- | --- | --- | --- |
| 01-meeting-request | comment | 1 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 02-urgent-from-the-ceo | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 03-offsite-invite | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 04-security-newsletter | comment | 2 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 05-energy-renewal-offer | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 06-bank-export | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 07-water-bill | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 08-insurance-call | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 09-preprint-page | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 10-reading-list | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 11-lecture-notes | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 12-seminar-recording | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 13-supplier-listing | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 14-checkout-page | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 15-search-tool-output | comment | 1 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 19-warehouse-standup | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |
| 20-cold-room-sensors | comment | 0 | load_bundle -> provenance_scan -> bundle_error -> write_report |

All 17 returned `comment` — the same silent fallback as files 17/18: every one
of them is diff-less, so v1 aborted at parse (step 3, bundle error) before
static_scans or decide ever ran. Three of them (01, 04, 15) already fired
provenance hits under the v1 patterns (1, 2, 1) — and still came back as
comment, because the step-3 abort discarded the findings. The other 14 fired
nothing. So the v1 pipeline triaged none of the 17: it never reached a
decision on any of them.
