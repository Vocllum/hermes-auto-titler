# Changelog

## 0.3.2.1 — 2026-12-11

- Title calls use the profile’s configured route and credentials outside the active turn. The plugin records each successful response against its target session through the storage interface, including synchronous cross-session retitles.

## 0.3.2 — 2026-12-09

- **Hermes 0.23.3 session storage**: Hermes 0.23.3 reduced `hermes_state.SessionDB` to a deprecated stand-in without the title-source constants and title methods, so every evaluation and `/autotitler rename-now` failed with `AttributeError`. The plugin now uses Hermes' storage interface (`persistence_assembly`) and declares `requires_hermes: ">=0.23.3"`; support for older hosts is removed.
- **Safer title writes**: titles are written only through the host's `set_auto_title` compare-and-set, in the form the host stores them, and never take a name another session holds. Replacing an llm title first downgrades its source to derived. A manual title set after the downgrade wins. One set between the final snapshot check and the downgrade can still be overwritten. If the replacement fails while the old title remains, its derived source makes it eligible for early evaluation and the next startup backfill.

- **Profile-scoped retries**: The first foreground turn starts one 30-second background scanner for that profile. Subsequent foreground turns refresh its context, and unloading the plugin stops the scanner on hosts with unload callbacks. After restart, historical backfill waits for the next foreground turn.

- **Title usage**: Hermes records default-route title calls made in the target session's turn. Auto-Titler records explicit-route and out-of-turn calls, including retries for a different session. Each call follows one accounting path.

- **Simpler settings panel**: Show eight everyday controls. Advanced options remain configurable through YAML and `/autotitler config`.

## 0.3.1 — 2026-10-30

- **Recognition-oriented titles**: Keep accurate titles unchanged, name the sustained subject and desired outcome, and avoid letting incidental troubleshooting replace the session's purpose. The minimal, concise and detailed prompt presets keep their distinct emphasis while retaining the goal of recognizing a session later.
- **Natural brevity instead of length quotas**: Retire the title-length and display-width settings. Titles use compact natural wording without prescribed word or CJK counts; custom formats and essential identifiers remain intact.
- **Complete title storage**: Preserve the full cleaned title instead of cutting it to sidebar width. Candidates or uniqueness suffixes that cannot fit the host's storage safety limit are rejected without cutting names or changing the existing title.
- **Consistent settings precedence**: Runtime settings take priority over host-panel and local-file settings, including the title-model alias and explicitly clearing an override.
- **Fix reserved `model` settings warning**: Stop requesting the host-reserved `model` root through the plugin context while preserving the public `title_model` setting. Thanks to @priestkos in #11.

## 0.3.0 — 2026-09-29

- **Clearer plugin settings**: All 23 host-rendered options keep their existing keys and defaults, with readable labels and shorter explanations. Advanced options remain visible until Hermes Desktop supports folding them into groups.
- **State outside the plugin install directory**: Scheduling state now lives in the host's plugin-data directory (`plugin_data_dir("hermes-auto-titler")/state.json`) instead of `<hermes home>/plugins/hermes-auto-titler/`, the directory the host installs the plugin from. A state rewrite inside the install tree moves the packaging-member hash the host records for dependency inputs, so a source update can abort at publication with `Dependency inputs changed while preparing publication; retry` and leave the install reported out of sync. Existing state is migrated exclusively during production plugin registration so sandbox harnesses never touch host state. Cross-device migration files are published atomically via fsync-backed temporary files with unsupported-link fallback, and legacy records written concurrently by older instances are automatically reconciled without overwriting newer state.

- **Intent-faithful conversation extraction**: Recognize genuine compaction carriers instead of treating discussions or quoted examples about compaction as summaries; keep compaction history separate from visible user-intent evidence; unwrap runtime interruption/model-change/network-error wrappers without losing the real request; strip group-chat headers/rules; and cut injected task-list or pruned-skill context at its line boundary.
- **Non-invasive title coexistence**: The plugin no longer writes `auxiliary.title_generation.enabled` — on install, on `first_title_mode` changes, or anywhere else. Loading the plugin leaves the host title generator untouched. `first_title_mode` now defaults to `builtin`: Hermes owns the first-turn title and the plugin starts from multi-turn evolution, drift and close evaluation. `plugin` remains available as an explicit opt-in, and neither mode touches host configuration. Startup-time ownership changes still report restart-required in `/autotitler config`.
- **Host-declared configuration (`manifest_version: 2`)**: `plugin.yaml` declares a `config_schema` for all 24 settings, so Hermes renders them in Desktop/CLI Plugins panels and type-checks them at load. Effective settings resolve per key: `ctx.get_config()` > host `plugins.entries.hermes-auto-titler.settings` > plugin `config.yaml` (legacy 0.2 files keep their explicitly-set keys) > built-in defaults. A legacy `config.yaml` that tuned one key is never wholesale overridden by host defaults. One coercion path serves the YAML entry, `/autotitler config`, and host type checks. The model override is declared as `title_model` because the host reserves the bare `model` settings root; it normalizes back to the internal `model` key on load and `config.yaml` keeps writing `model`.
- **Compaction summary preview**: Trim compaction summaries by whole Markdown sections so a long summary keeps both the leading arc and trailing `## User Messages` section; avoid duplicating opening/recent turns when compaction leaves fewer visible turns than `recent_turns`. Templates without Markdown headings retain the sentence-boundary fallback, which keeps a section's heading and body together. `include_compacted` remains unused because the summary is already visible and un-compacting it would re-inflate the title prompt.
- **Catalog sync release gate**: `scripts/check_catalog_sync.py` compares the local `plugin.yaml` version and tagged commit against the published plugin-catalog entry, rejecting missing/stale entries and short or invalid SHAs. It runs only as a manually dispatched release job, since the matching tag and published entry must exist before the gate can pass.

## 0.2.3.1 — 2026-09-21

- **Rename write-back verification**: Both host write-back paths for automatic renames are now exercised against a real database under the host's own transaction rules. No behavior change; 0.2.3 does not lose session titles.

## 0.2.3 — 2026-09-21

- **First-turn end override**: Once the first turn completes with the assistant's response, immediately evaluate and override the initial eager preview title from the full turn context without cadence or debounce delays.
- **Finalize intent epoch verification**: Ordinary retry cleanup is strictly scoped to retry ledgers and can never delete concurrent finalize intents; finalize intents can only be cleared by claimants holding and verifying matching close epochs.
- **Worker epoch immutability**: Worker epoch and finalize claim are fixed at creation time; in-flight workers undergoing dirty reruns re-evaluate fresh context without self-upgrading to finalize claimants.
- **Fail-open finalize persistence**: Catch filesystem and serialization exceptions during close and finalize flows, ensuring host teardown is never interrupted by storage errors.
- **Restart-required `first_title_mode` feedback**: Explicitly report that `first_title_mode` is a startup-level configuration requiring a Hermes restart, and automatically manage and report host `auxiliary.title_generation.enabled` when switching between builtin and plugin modes.
- **Strict user authority & error backoff**: Unconditionally preserve manual user titles, and safely route provider/network errors to the exponential retry ledger.

## 0.2.2 — 2026-09-21

- **Graceful shutdown protection**: close and finalize hooks never start a network call; in-flight work is waited on for at most 100 ms and the full path stays well under the host's 10 s teardown budget, so terminal titles are no longer lost to shutdown timeouts.
- **Durable typed scheduler state**: retry, finalize, pending-review and rename-counter ledgers persist separately with per-record isolation, so a single corrupt record can no longer abort plugin registration.
- **Finalize intent with its own budget**: terminal intents survive the ordinary 5-failure cap and are only cleared by a worker that provably covered the final close epoch.
- **Closing fence bound to intent lifetime**: a closing fence is released by the same code path that settles the intent, so a resolved session can never be permanently barred from foreground titling.
- **Two-phase unknown-anchor consumption**: a close whose DB read failed re-validates its anchor before consumption, instead of being "covered" tautologically by a later turn.
- **Catalog card at official 2:1**: adds a 1600x800 card for the plugin browser; the original 2400x640 banner moves to the detail page, where it is no longer clipped.
- **English defaults for `/autotitler`**: slash-command replies now default to English, matching the README and prompt language.

## 0.2.1 — 2026-09-21

- **Long-session title tracking**: evaluate opening intent, topic shifts, and late instructions to track genuine conversation progress, preventing titles from drifting due to transient follow-ups or tool logs.
- **Compaction support and noise filtering**: correctly handle Hermes compaction summaries while removing code blocks and tool logs from title evaluation context.
- **State persistence**: persist pending candidate titles and retry queues to disk across process restarts; protect user-edited titles.
- **Shutdown timeout protection**: replace external network calls during session exit with bounded local finalization, preventing title loss from host termination timeouts.
- **Lifecycle fixes**: resolve first-turn concurrency races, merge duplicate shutdown events, and fix omitted retries for untitled sessions.

## 0.2.0 — 2026-09-19

- **Default `first_title_mode` to `plugin`**: the plugin now owns first-title generation from turn 1 out of the box, and disables the host's built-in `auxiliary.title_generation` at plugin load to eliminate race conditions. Explicit `builtin` remains available for users who prefer Hermes to own the opening title.
- **Capacity-aware retry queue**: distinguish capacity/quota errors (429, 503, overloaded, quota, rate limit) from non-recoverable failures. Capacity errors are retried indefinitely with exponential backoff instead of being dropped after 5 attempts. Non-capacity errors still expire after 5 attempts.
- **Startup requeue**: on plugin load, scan SessionDB for untitled or derived-only sessions and automatically re-enqueue them, so quota outages spanning a restart are self-healing.
- **Background retry daemon**: a lightweight 30-second polling thread retries failed sessions independently of user turns, ensuring quota recovery is not blocked on the next conversation.
- **`custom_instructions` config slot**: optional user-defined text appended verbatim to the title-generation system prompt. Use for personal preferences such as `"Always use English for titles"` or `"Prefix every title with [Project]"`. Empty by default (no effect).
- **`max_renames_per_session`**: opt-in per-session cap on automatic title replacements (default `0` / off). First untitled naming and explicit blind regeneration do not consume the cap.
- **`pre_llm_call` lifecycle hook**: eagerly triggers title evaluation on the very first turn when user submits their opening message, eliminating the un-titled blank period during long tool-calling loops.
- **N-round review protocol**: `rename_confirmations: N` requires N follow-up endorsements before an llm→llm title write; replacing the candidate resets the count, and a pending candidate is discarded if its base automatic title changes between review rounds. Default: `1`.
- **Five evidence-first decision principles**: conversation evidence is evaluated before title hypotheses, assistant text is lower-confidence evidence, and structural duplication across opening/recent/trajectory sections is not counted as repeated user intent.
- **Long-horizon Session Identity**: a topic shift alone is never sufficient reason to erase a historically substantial main thread; late work is incorporated as an extension, secondary topic, or phase evolution unless earlier work was explicitly abandoned or minor.
- **Bounded failed-session retry ledger**: track un-titled sessions after model errors, apply exponential backoff (30s–600s), global backpressure (max 2 claims per sweep), thread-safe retry state locks, fail-closed provenance CAS, and synchronous `base_title` snapshot.
- Unify `conservative` and `aggressive` strategies around overall session identity.
- Shift title length control to prompt guidance (`max_title_length: null` by default); title compactness is guided softly by prompt (~12 CJK characters) and display-width column constraints.
- Replace the production title prompt with a concise profile and a valid JSON contract.
- Replace synthetic prompt-acceptance cases with a read-only real-session experiment harness.
- Keep literal identifiers and uncertain names conservative while retaining language inheritance and mixed-script formatting rules.
- Eliminate over-engineered pseudo-NLP regex casing heuristics, trusting the LLM's system prompt contract for identifier casing.
- Remove the redundant hourly rename sliding-window limiter, keeping anti-jitter strictly focused on confirmation rounds and interval cooldown.
- Clean up dead code in base AutoTitler by delegating generation completely to policy.
- Change the new-install evaluation cadence to `every_n_turns: 2`.
- Display `failed_queue` depth in `/autotitler status`.
- Fix `titleer` → `titler` typo in init warning message.
- ASCII art banner and polished bilingual documentation.

## 0.1.3 — 2026-09-12

- Fix context extraction: replace hard front-truncation with dynamic head-and-tail window extraction to preserve tail imperatives.
- Restructure system prompt: decouple durable session subject from transient tool mechanisms (e.g. ego, browser).
- Align review protocol semantics: `rename_confirmations: 0` for direct writes and `1` for 1-round review confirmation.
- Enhance manual retitle: `/autotitler rename-now` now bypasses review hysteresis (`blind=True`) for instant updates and supports prefix ID matching.

## 0.1.2 — 2026-09-08

- Make `first_title_mode: plugin` disable Hermes' competing built-in title generator through the host config API.
- Add regression coverage and document the takeover behavior.

## 0.1.1 — 2026-09-07

- Make title language inherit Hermes `display.language` through the shared i18n locale resolver.
- Keep the title prompt locale-driven without a plugin-owned language-name allowlist.
- Regenerate anomalous English titles for Chinese conversations while preserving `title_source: llm`.
- Add regression coverage for display-language propagation and clean the test/release metadata.

## 0.1.0

- Initial public release.
