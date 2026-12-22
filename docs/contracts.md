# Shared contracts

This file fixes the identifiers, data shapes and file ownership that the benchmark engine and the site build share.
Change it only in a pull request that updates both sides.

## Roles and task IDs

| Role id | Code | Public name | Tasks |
|---|---|---|---|
| `cos` | COS | Chief of Staff | COS-01, COS-02 |
| `fin` | FIN | Personal CFO | FIN-01, FIN-02 |
| `eng` | ENG | Principal Engineer | ENG-01, ENG-02 |
| `trv` | TRV | Travel & Adventure Guide | TRV-01, TRV-02 |
| `fit` | FIT | Performance Coach | FIT-01, FIT-02 |
| `res` | RES | Research Lead | RES-01, RES-02 |
| `ops` | OPS | Systems Guardian | OPS-01, OPS-02 |
| `prd` | PRD | Product Strategist | PRD-01, PRD-02 |
| `des` | DES | Design Director | DES-01, DES-02 |

Role order on every page follows the table.
Fixture, oracle and schema files use the lowercase task ID, for example `fixtures/cos-01/` and `schemas/cos-01-output.schema.json`.

## Task ledger: `data/task-ledger.json`

- Top-level keys: `benchmark_id` (`staffbench`), `benchmark_version`, `evaluation_policy`, `roles`, `tasks`.
- Each role: `id`, `code`, `name`, `tag` (short label), `mission`, `task_ids`, `primary_dimensions`.
- Each task: `id`, `role_id`, `title`, `prompt_contract`, `measurement`, `known_failure_modes`, plus the existing status and fixture fields.
- No field names a person, a private system, or the history a task was modelled on.

## Leaderboard JSON

The leaderboard builder keeps the existing schema with role naming:

- `profiles` becomes `roles`, `profile_id` becomes `role_id`, `profiles_covered` and `profiles_total` become `roles_covered` and `roles_total`.
- Run records keep `run_id` and `record_path`, but a published copy under `results/` drops them and the input manifest.
- A saved-results roster may set `reasoning` on every entry. The builder keys models, ranking rows and task cells by `(model_id, reasoning)` without changing requested or resolved model IDs. Requested IDs must also be unique within a setting. Each selected run declares its setting in the private input manifest, and its adjacent captured `trial.json` must bind to the same run and confirm that setting. A roster without settings and its run references retain the legacy contract. Live matrices still launch one reasoning setting per invocation.
- In a historical scorer-only revision, `benchmark_version` and `release_lock_fingerprint` still describe the original execution. `scorer_provenance` separately gives the scorer benchmark version, evaluator version and release-lock fingerprint. The private builder `input.rescored_records` retains each original record unmodified and adds that scorer binding and its `rescored_evaluation`; it is removed by the publisher with the rest of `input`.
- `scripts/combine_leaderboard_inputs.py` keeps single-snapshot inputs unchanged by default. Opting in with `--combined-snapshot-id <new-id>` writes a union roster and manifest under that new ID. A sibling `<output-stem>.sources.json` records source snapshot IDs and input paths; provenance stays outside the frozen input and roster schemas. Different models may come from different providers; the union roster's `provider` is then `multiple`, and each model keeps its own provider fields. One model under two providers, conflicting model identities, benchmark identities, duplicate run IDs and duplicate record paths are refused.

## Reports

A report compares one pool of models on the fixed tasks.

- Config: `reports/<slug>/report.json` with `slug`, `number`, `title`, `label`, `published`, `pool`, `harness`, `run_dates`, `reasoning`, `models` (model ID to display name), `catches` (display name to short tag) and `notes` (list of `[display name, sentence]`).
- `reasoning` is a single setting for a legacy report or a list of the settings present in structured results. In the latter case the site appends the recorded setting to each model's display name (for example, `xhigh` displays as `extra-high`).
- `run_dates` may describe several run dates on the unchanged benchmark; `published` remains the original report publication date.
- Optional `setting_run_dates` overrides individual run dates, keyed first by model ID and then by the exact reasoning setting ID (e.g. `{"claude-opus-5-5[1m]": {"medium": "22 Dec 2026"}}`; use `xhigh`, not `extra-high`). The outer object and each model's object must be non-empty. Each pair must appear in the leaderboard being rendered, and each value must be a real calendar date like `22 Dec 2026`. Unlisted pairs use `model_run_dates` by model ID, or `run_dates` for a single-date report. The report's Every number table adds a Run date column only when `setting_run_dates` is present; the report-wide `run_dates` summary is unchanged.
- Optional `not_free_as_of`: model display name to the date of a benchmark run or free-list check that found the model no longer on the Nous Portal free list, in the same style as `published` (for example `"21 Oct 2026"`). This is an observation date, not a removal date. Every name must be in `models` and every value must be a real calendar date; invalid entries fail the site build. Omit it when no models are marked.
- Results: `results/<slug>/leaderboard.json`, the published copy described above.
- The task ledger and new run inputs use v0.7.0. Published leaderboard outputs
  may retain v0.5.0 or v0.6.0; the output's own version identifies its task
  release. Report 01 remains byte-identical at v0.5.0. Do not relabel or combine
  old runs with the current release. The site already shows each report's
  version separately from the roles page's current ledger version.
- A scorer-only revision re-scores exactly the report's own saved answers without model calls. An approved report expansion can add saved runs to the same pool under the verified execution seal; pin the expanded cohort separately and retain the prior leaderboard archives. The builder refuses changed prompts, packets, output schemas or tool surfaces. A different scorer-release harness is allowed only when the original execution seal is verified, remains on every run, and the report says which execution the new scores describe.
- A historical revision uses `report.json`'s `revision` object: `date` (`YYYY-MM-DD`), `summary`, `archives` (SHA-256 fingerprints of previous leaderboards in revision order), `execution_commit`, `execution_lock`, `scorer_lock`, and `cohort_fingerprint`. The current leaderboard stays at the usual path. Store the unchanged prior files at `results/<slug>/revisions/<n>/leaderboard.json`, starting at `1`. The site checks those pins, serves the previous JSON at matching report-relative paths and links the immediately preceding result.
- Raw run evidence is never committed; it lives in a private store outside the repository.

To build an approved historical revision, check out the pinned scorer release in a
full clone containing the historical execution commit:

```sh
python3 -S scripts/build_leaderboard.py --revision "$slug" \
  --root "$evidence_root" --input "$saved_input" --output "$private_output"
```

Set the output outside the evidence root. The builder uses the historical seal's
policy, ledger and schemas, checks each original record and raw answer, and requires
the pinned cohort fingerprint before computing scores. That fingerprint is SHA-256 of
the canonical JSON array `[normalized input manifest, roster, original records]`, with
input references normalized relative to the evidence root and runs and records ordered
by run ID. The revision verifier uses the scorer files in the checkout only when they
match the separately pinned scorer release. Do not use `--allow-untrusted-inputs`.
Publish only the sanitized copy from `scripts/publish_results.py`; never commit the
private output or the saved evidence.
If the working release seal has since changed, use the full checkout that still carries the pinned scorer seal. For the earlier v7 Report 02 revision, that checkout is `3442459ca145bdb4e600acf6074b914ff3a4ec11`.

## All results

`all-results/` ranks the current published `results/<slug>/leaderboard.json` rows on the same questions and scorer. It takes display names, run dates (using the same `setting_run_dates` → `model_run_dates` → `run_dates` lookup) and Portal observation dates from the report configs. It does not read archived revisions, preview overrides or private evidence, or pool attempts across source reports.

Admission uses `results/model-facing-inputs.json`: `reference` is the question fingerprint and `ranking_scorer` is the attested scorer seal for those questions. `releases` maps each attested seal to its verified `questions` fingerprint and sealed `evaluator`. The leaderboard's execution seal must match the questions; its scorer seal and evaluator version must match the ranking scorer. For a historical revision the separate scorer seal and version come from `scorer_provenance`. A missing or different match is excluded even when task IDs or benchmark versions agree.

To attest another seal, verify the release's stored artifact digests and compare the bytes the model saw. The fingerprint is `sha256:` plus the SHA-256 of compact UTF-8 JSON (no trailing newline) of a task-ID-sorted array. Each entry is `[task_id, prompt_digest, packet_digest, visible_output_schema_digest_or_null, composed_question_digest, allowed_tools]`; digests include the `sha256:` prefix. Use the sealed replay composition and tool declarations, not the current release's defaults. Reports 02 and 03 match on all 18 tasks and the empty tool surface. Report 01 did not show models the output schema and has a different fingerprint.

The page uses the report layout: standings, role cards, an Every number table, and method and notes. Standings and the table rank saved full-pass rate descending, then hard-failure rate ascending; equal scores share a rank (1, 1, 3) and list the lowest estimated cost per task first, then settings with no list price, then report number, model display name and requested setting. Each standings row is one line: model, requested effort, scores, time, tok/s, estimated cost and source report. Phones keep rank, model, full pass, time and cost. The table also carries the run date, token counts, benchmark version, scorer and per-role passes over **comparable** attempts. This is an observed ranking, not a statistical ranking band or a controlled comparison of reasoning settings.

Speed and cost never change a rank; cost only orders settings within a tie.
Median time and output tokens come from the leaderboard, and effective tok/s is total output tokens over total time for comparable runs.
Average input tokens come from `results/<slug>/input-tokens.json`, and prices from `results/list-prices.json`.

- Regenerate `input-tokens.json` whenever a report gains or drops settings or runs: `python3 -S scripts/publish_input_tokens.py --slug <slug> --input <private leaderboard-input.json> --root <evidence root>`. It refuses saved records that are not exactly the published runs, and the site build refuses a file that does not cover exactly the published settings.
- `list-prices.json` holds undiscounted US dollar prices per million tokens keyed by model ID, with one `source`, `url` and `checked_on` date. Add every ranked model. Use `null` only after checking that no paid listing exists; the page then says "no list price". Re-check all entries together when changing `checked_on`.

## Model input contract

`prompt-plus-fixture-plus-schema-v2` concatenates the frozen prompt bytes, the
synthetic-packet separator and fixture bytes, then the output-contract instructions
and exact output-schema bytes. The schema is the single source of truth for
types, enum/const values, required fields and additional-property restrictions.
The evaluator/oracle and controls are never supplied to the model. The harness,
replay writer and leaderboard verifier share this composition function, so schema
changes affect both the output-schema and composed-input fingerprints.

For a reviewed new release, run `python3 -S scripts/seal_release.py --write` to
regenerate canonical task manifests, ledger/policy pins and the release lock,
then run both benchmark validators. Sealing records reviewed changes; it does
not validate them and is never called automatically by a runner or validator.

## Public-content check

`scripts/check_public_content.py [paths...]` scans the given paths, or every tracked file when none are given.
It always applies built-in rules: absolute home or volume paths, email addresses other than GitHub noreply addresses, and credential-shaped strings.
When the environment variable `STAFFBENCH_PRIVATE_TERMS` names a file, it also applies that file's patterns: one Python regular expression per line, `#` starts a comment, and `(?i)` makes a line case-insensitive.
It prints `path:line: matched-term` for every hit and exits non-zero when there is any hit.
The private patterns file is never committed.

## Ownership while the first two pull requests are open

- Engine pull request: `data/`, `docs/` (except this file), `fixtures/`, `oracles/`, `schemas/`, `scripts/`, `tests/`, `.github/workflows/benchmark.yml`, `README.md`.
- Site pull request: `site/` (including its tests), `reports/`, `.github/workflows/site.yml`.
- Merge order: engine first, then site rebased on it.
