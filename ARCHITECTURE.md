# ImmunoVerse Portal — Architecture & Change Log

This document is the single source of truth for *how the portal works and why
it works that way*. It has two parts:

1. **Current state** (top): every system that's live right now, organized by
   concern. Updated in place when something changes.
2. **Change log** (bottom): one entry per significant change, in reverse
   chronological order. Append-only — never edit past entries.

> **Maintenance convention for Claude:** every time we change anything
> non-trivial (a new page, a different proxy, a new analytics layer, a new
> Worker, a sync script tweak, etc.), update the relevant section of the
> "Current state" block AND append a dated entry to the change log. Commit
> the doc change in the same PR/push as the code change so the two stay in
> sync.

---

## Table of contents

- [Pages](#pages)
- [Data pipeline](#data-pipeline)
- [Analytics stack](#analytics-stack)
- [Visible UI elements](#visible-ui-elements)
- [Figure rendering (drawer)](#figure-rendering-drawer)
- [Authentication & accounts](#authentication--accounts)
- [CORS proxies](#cors-proxies)
- [Cloudflare Workers](#cloudflare-workers)
- [External services & URLs](#external-services--urls)
- [Daily auto-sync (GitHub Actions)](#daily-auto-sync-github-actions)
- [Change log](#change-log)

---

## Pages

| Path | File | Audience | Notes |
|---|---|---|---|
| `/` | `index.html` | Main public landing — full atlas (21 cancers, all peptides, drawer, search, chatbot) | Production. All recent figure-rendering & proxy changes live here first. |
| `/demo/` | `demo/index.html` | Public preview — curated subset (AML, NBL, SKCM only) | Intentionally pinned: Aman wants demo & reviewers untouched unless explicitly asked. UI still pinned to the older build; on 2026-12-23 the number-correctness fixes were ported in by hand and `build_demo.py` re-run, because stale data + a new root schema would have broken its Cancer column. |
| `/reviewers/` | `reviewers/index.html` | Editor / paper-reviewer access | Same constraint as `/demo/`. |
| `/hub/` | `hub/index.html` | **PRIVATE (2026-07-22)** — curated *unprocessed* immunopeptidomic datasets, metadata + SLURM download scripts. Approved members only. | Light theme by default, dark toggle. 36 cancers fetched at runtime from a private GCS bucket through the auth service; **no data in this repo**. Signed-out or un-granted visitors get the access gate. |

Pages share the topnav and link to each other via plain `/`, `/demo/`, `/reviewers/`, `/hub/`. The Hub link lives in the **footer "Explore" column** of the main portal (`index.html`) — kept out of the topnav to avoid crowding (search bar was overlapping the brand area when Hub was also a topnav link). The **ImmunoVerse Chat** link (`https://immunoverse-chat.com`, a separate site, not part of this repo) *is* in the topnav — as a standalone pill outside `.links`, so it does not re-create that crowding; it is also listed in the footer "Explore" column.

---

## Data pipeline

Two independent sync flows, both daily:

### Atlas data — Dropbox → `data_js/`
- **Script:** `integrate_data.py`
- **Source:** A Dropbox share Frank (Li Guangyuan) maintains. URL is hardcoded in the script but overridable via the `IMMUNOVERSE_DROPBOX_URL` env var.
- **Cache:** `~/.cache/immunoverse/extracted/` (24h TTL by default, overridable via `IMMUNOVERSE_CACHE_TTL`).
- **Outputs:** `data_js/{CANCER}.js`, `data_js/{CANCER}_detail.js`, `data_js/_search_index.js`, `data_js/_summary.js`, and a `data/` folder with derived CSVs.
- **Input columns it expects:** see the module docstring in `integrate_data.py`.
- **Headline numbers are hard-coded, on purpose.** `16,667` tumor-specific pHLAs and
  `2,402` neoantigens (`index.html` hero, stat tiles, neoantigen panel, meta description;
  `login.html`; `chatbot/chatbot.js`) are the **manuscript** figures, not computed from the
  tables. The portal tables carry a few hand-added targets that miss the paper threshold
  (e.g. IGFBPL1 in NBL, TBXT in lung), so the raw unique-peptide count is higher (16,892).
  Change them only when Frank gives new paper numbers. The detection-event figure
  (`26,546`, = table rows) and its surplus (`9,879` = 26,546 − 16,667) are also hard-coded
  and must follow the data.

#### The three counts per peptide — PSMs, samples, cohort (do not mix them)

A peptide row carries three numbers that all look like "how often was this seen",
and conflating them produced all four of Frank's 2026-12-23 corrections:

| Row slot | What it counts | Source column |
|---|---|---|
| `psm` (3) | MS/MS spectra assigned to the peptide. One sample can give many. | `n_psm` |
| `nSamples` (19) | Immunopeptidome **raw files** it was detected in. This is "how many samples". | `len(detailed_intensity)` |
| `totalSamples` (18) | Size of the whole cancer cohort — a denominator, identical on every row of a cancer. Counts **biological conditions, not patients**; exported as `cohort_conditions` / `cohortConditions` since 2026-12-24. | metadata `biology`, minus phase-2 AND `special_note=excluded` rows |

The raw `samples` column is a fourth thing again: *biological conditions*, always
`<=` `detailed_intensity` (equal on 12,203 of 26,546 rows). COAD `SLMEQIPHL` has
15 raw files from the 2 conditions `HCT 116 5AZA` / `HCT 116`; Frank confirmed 15
is the figure to display. Per-allele detected counts (`bind[4]`) must never be
summed into a sample total — that counts one sample once per presenting allele.

#### Extended NetMHCpan panel is deduped and rank-sorted at build time

`additional_query` repeats an allele once per sample carrying it, and is not in
rank order. The drawer shows only the first 12 under a legend promising "sorted
by rank (tightest binders first)", so before 2026-12-23 that legend was false on
88.2% of panels and 11.2% of peptides displayed something other than their 12
tightest alleles. `integrate_data.py` now collapses the panel to one row per
allele (keeping the tightest rank) and sorts by rank, so the table, the legend,
the "of N" count and `extended_predictions.csv` all agree. The repeats are
byte-identical — 0 of 129,869 distinct (peptide, allele) pairs ever disagreed on
rank/nM/category — so nothing is lost. `integrate_inhouse.py` mirrors it.

Note the contrast with `bind` (the *observed* panel), which was always deduped
per allele by `parse_bind_data()`, and whose `bind[4]`/`bind[6]` pair counts
biological conditions on both sides — numerator and denominator agree, verified
across all 43,747 per-HLA cells (0 with `detected > total`).

#### Abundance = median of `detailed_intensity`

`abund` (row slot 5, and the table's default sort) is `median(detailed_intensity)`
— Frank's uniform definition, matching the manuscript and his Dash app. It is NOT
the raw `relative_abundance` column, which the portal used until 2026-12-23 and
which differs from the median on 26,545 of 26,546 rows (up to 0.996). Helpers:
`parse_detailed_intensity()` and `median_intensity()` in `integrate_data.py`, used
by `integrate_inhouse.py` too. `relative_abundance` remains only as a fallback for
a row that ships no `detailed_intensity`; none exists today.

#### Aberration classes — 13 in the vocabulary, 11 public

`CLASS_ORDER` (index.html) is the master list and the display order. The public
atlas uses **11** of them; `rna_edit` and `circRNA` have no peptides in any public
cancer and occur only in in-house cohorts, so `PUBLIC_CLASS_ORDER` drops them.

Per-cancer breakdowns list **all 11 even at zero** (`classRowsFor()`), plus any
other class that actually has peptides there — so "this cancer has no gene
fusions" reads as a result rather than an absent row. The class *chips* still hide
zero counts, because a filter that returns nothing is a dead end.

**nuORF is split three ways** on the raw `nuorf_type` subtype
(`refine_nuorf_class()` in `integrate_data.py`, shared with `integrate_inhouse.py`):

| `nuorf_type` | class | label |
|---|---|---|
| `lncRNA` | `lncRNA` | lncRNA ORF |
| `Pseudogene` | `pseudogene` | Pseudogene ORF |
| everything else (uORF, dORF, out-of-frame, overlap, Other) | `nuORF` | Cryptic ORF (nuORF) |

This makes the portal match the manuscript, which defines **11 peptide sources**
with lncRNAs, pseudogenes and cryptic ORFs as three separate entries (Figure 1C
and main text — note Figure 1B is the *pipeline* schematic, not a class taxonomy).
`nuorf_type` is unchanged at row index 16, so the drawer still shows the precise
subtype for all three.

The three are **one family** for everything else: `isNuorfFamily()` gates the
drawer's Subtype chip, the structured source-annotation block, the Ensembl-link
skip and the **UCSC hg19** coordinate build. Anything testing `cls === 'nuORF'`
literally must use that predicate instead, or lncRNA/pseudogene rows silently lose
those features. Same trap in `integrate_inhouse.py` (`_gene_from_record`, the
`nuorf_qualitative` figure gate).

`resplit_nuorf_classes.py` applies the split to already-built artifacts without a
full rebuild — rows, per-cancer `classes`, `_summary`, `_search_index` and the
`data/*.json` mirrors — for the same reason `augment_immunogenicity.py` exists.

#### Per-HLA immunogenicity (two models)

Each entry of a row's `bind` array (row index 13) is
`[allele, rank%, nM, category, nSamples, deepimmuno, nTotal, recurrence, prime_rank]`.
The last two immunogenicity slots come from **`final_immunogenicity.txt`** via
`load_dual_immunogenicity()`, joined on **exact peptide + normalized allele**
(`A*02:01`) — never a best-across-alleles value:

| slot | metric | direction | absent when |
|---|---|---|---|
| `[5]` | DeepImmuno potential, 0–1 | **higher** is more favorable | peptide length ∉ {9,10} (DeepImmuno-CNN limit) |
| `[8]` | PRIME %rank | **lower** is more favorable | `HLA-C*03:01` (unsupported allele) or length > 14 |

`all_deepimmuno_immunogenicity.txt` is now only a **fallback + consistency check**;
all 180,236 of its values match the combined table exactly. Missing is stored as
`None`/`null`, never 0 — **0 is a legal score for both models**. In-house cohorts
have no immunogenicity run, so their bind rows stop at slot 7 and the frontend
reads `b[8]` as `undefined`, which it treats identically to `null`.

`augment_immunogenicity.py` backfills slot 8 into already-built `data_js/*.js`
without a full rebuild (the Dropbox cache can be months older than the live
`data_js/`, so re-running the whole pipeline would roll the tables back). It
imports the pipeline's own loader and normalizer, so the two joins cannot drift.
`--check` reports without writing; `--restore` reverts from the `.bak.preprime`
copies.

Frontend: `IMMUNO_CFG` in `index.html` holds both thresholds and a
`primeSemanticsConfirmed` flag; `immunoInterpret()` turns a pair of scores into
one of seven deterministic states (**no LLM**), and `immunoEvidence()` exposes the
result as structured read-only evidence on `window.__IV_IMMUNO_EVIDENCE`.

#### HLA detection frequency denominators

The per-HLA "n / N" in the peptide drawer is `bind[4] / bind[6]`: **n** = patients
the peptide was detected in *on that allele* (keys of
`presented_by_each_sample_hla`, which are `biology` patient IDs, deduplicated per
allele), **N** = patients in the cohort carrying that allele
(`load_metadata` → `hla_patient_count`). Both sides must count the **same
cohort**, and that cohort is the set of **searched** samples, not every sample
with an HLA type on the shared drive.

`{CANCER}_metadata.txt` lists HLA types for samples whose peptides have *not*
been searched yet — the `phase2_` batches, which appear **nowhere** in
`{CANCER}_final_enhanced.txt` (zero occurrences in any enhanced table).
`is_phase2_row()` drops them, in both `load_metadata`'s patient set (`totalSamples`)
and its per-allele counts. Without that, N counts patients n can never reach:
SKCM sPMEL `KTWDQVPFSV` on `A*02:01` read **10/42** instead of **10/29**, and
`totalSamples` read 103 instead of 81. 11 of 21 cancers carry `phase2_` rows
(AML, BRCA, COAD, GBM, KIRC, LIHC, LUAD, LUSC, OV, PAAD, SKCM), so this was never a
one-cancer bug.

> Homozygosity is **not** the cause, though it looks like it. 39 of SKCM's 464
> metadata rows do write a homozygous allele twice (`A*02:01,A*02:01,…`), but
> `patient_hlas` is a `set`, so each patient is already counted once per allele.
> Don't "fix" a double-count that isn't there.

`implied_cohort_size()` cross-checks N against upstream: the enhanced table ships
a precomputed `recurrence` per peptide next to the `samples` list it came from,
so the true cohort size is the unique D with `round(len(samples)/D, 2) ==
recurrence` on **every** row. After the `phase2_` fix, 19 of 21 cancers match
that D exactly (SKCM → 81 on all 6,371 rows). `check_cohort_size()` warns —
never fails, so the daily rebuild still ships — on the two that don't:

| cancer | our N | upstream D | why |
|---|---|---|---|
| COAD | 35 | 9 | studies `PXD028309` (0 of 10 patients searched) and `PXD023805_JPST001069_faims` (1 of 17) are absent from the enhanced table but carry no `phase2_` prefix |
| KIRC | 18 | 17 | one `MSV000096406_faims` patient never appears in the enhanced table |

Those two need the authoritative searched-sample list from Frank; until then their
denominators stay inflated and the build log says so. `integrate_inhouse.py` calls
the same `I.load_metadata`, so it inherits the fix; in-house cohorts have no
`phase2_` rows, so the filter is a no-op there.

### Hub data — Dropbox → private GCS (NOT this repo)
**Changed 2026-07-22.** The Hub used to be public: `sync_hub.py` pulled the NYU
open share and committed the results into `hub/data_js/` + `hub/data/raw/`, which
GitHub Pages served to anyone. The Hub is now permission-gated, so **neither the
data nor the source URL lives in this public repo any more**.

- **Script:** `hub_sync/hub_sync.py` in the **PRIVATE** repo
  (`amans44/ImmunoVerse_Chat_AgenticAI`). `sync_hub.py` here is deleted.
- **Source:** a private Dropbox share. Its URL is a **bearer credential**
  (possession = full access), so it lives in Secret Manager
  (`immunoverse-hub-dropbox-url`) and never in a public repo or workflow file.
- **Destination:** `gs://immunoverse-hub-private/` — the Hub's **own** bucket, a
  sibling of `immunoverse-private-datasets`, files flat at the ROOT.
- **Runner:** Cloud Run job `immunoverse-hub-sync` (project `immunoverse-chat`,
  `us-central1`), service account `hub-sync@…` — scoped to `objectAdmin` on the
  Hub bucket + `secretAccessor` on that one secret, nothing else. Cloud Scheduler
  `immunoverse-hub-sync-daily` fires it at **06:45 UTC** daily (30 min after the
  Atlas refresh). Uses the **v2** Run API URI
  (`…/v2/projects/{p}/locations/{r}/jobs/{j}:run`) — the global
  `run.googleapis.com/apis/…/namespaces/…` form returns NOT_FOUND for regional jobs.
- **Outputs (in the bucket):** the raw `{CANCER}_metadata.txt` /
  `{CANCER}_download.sbatch` files, plus `_index.json` — the catalogue the page
  renders (totals + per-cancer summary + bucket-relative file paths).
- **Idempotent:** unchanged files are skipped by size+MD5. Files that vanish from
  Dropbox are **reported, never auto-deleted** — a silently truncated zip must not
  be able to erase a cohort.
- **Display/category maps:** `CANCER_DISPLAY` / `CANCER_CATEGORY` in
  `hub_sync.py`. 36 codes as of the move — `OS`, `UCS`, `schwannoma` were added
  then (they'd previously rendered as bare codes).
- **Serving:** the page never touches the bucket. It calls
  `/api/portal/data/datasets/hub/file?path=…` on the auth service, which
  access-checks the caller first. See "Private in-house datasets".

### Gitignore note
`*_metadata.txt` is globally ignored. The Hub's old negation rule
(`!hub/data/raw/*_metadata.txt`) is **removed** — `hub/data/` and `hub/data_js/`
are now explicitly ignored so Hub data can never be re-committed here.

---

## Analytics stack

Three layers, in increasing visibility:

| Layer | Where its data lives | Used for |
|---|---|---|
| **Cloudflare Web Analytics** | Cloudflare dashboard (`dash.cloudflare.com` → Analytics & Logs → Web Analytics) | Private detailed dashboard: countries, devices, top pages, referrers. Beacon token `3d25bed96fe3453ea6e41d1af78967cf` embedded in `index.html`, `demo/index.html`, `reviewers/index.html`, `hub/index.html`. |
| **GoatCounter** | `https://immuno-verse.goatcounter.com` (private dashboard) + `https://immuno-verse.goatcounter.com/counter/TOTAL.json` (public JSON endpoint, enabled in Settings) | Cookieless visit tracking. The public JSON endpoint feeds the visible "Queries" pill. |
| **Cloudflare Worker query counter** | KV namespace `IMMUNOVERSE_COUNTERS` on the `immunoverse-queries` Worker | Counts real action events (search submission + chatbot send) as a private metric. Kept running silently in the background even though the pill no longer reads from it. Useful as a paper-supplementary stat. |

**The "Queries" pill** in the main portal's topnav fetches `GoatCounter /counter/TOTAL.json` on page load and renders the cumulative all-time visit count. The pulsing cyan dot is purely visual; the number is not real-time (refreshes per page load). **As of 2026-06-03 the pill is admin-only:** it is `display:none` by default and is revealed only for signed-in users whose `role === 'admin'` (via `setQueriesPillVisible()` in the auth bootstrap). Anonymous and non-admin signed-in visitors never see it. Query *counting* (the Worker `/increment` + GoatCounter fetch) still runs for everyone regardless of visibility.

---

## Visible UI elements

### Live "Queries" counter pill
- **HTML:** `index.html` — inside `<nav class="topnav">`, after `.links`, before `.theme-toggle`.
- **CSS class:** `.live-stat` (pill body), `.live-dot` (pulsing dot), `.live-num` (number), `.live-label` (caption).
- **JS:** inline `<script>` at the bottom of `index.html` — fetches `GC_TOTAL` (`https://immuno-verse.goatcounter.com/counter/TOTAL.json`) on load, renders the count. Also exposes `window.__bumpQueryCounter` (fire-and-forget POST to the Worker `/increment` endpoint) so search + chatbot actions still log to the Worker counter in the background.
- **Hooks that fire `__bumpQueryCounter`:** `runSearch` (debounced typeahead in `#globalSearch`), the `results` click handler (search-result selection), and the chatbot `send()` function in `chatbot/chatbot.js`.
- **Admin-only visibility:** the pill carries inline `style="display:none"` and is revealed only for signed-in admins by `setQueriesPillVisible(user)` (called from `showAccount`/`showSignIn`). It clears the inline style for admins rather than forcing a value, so the responsive `@media` hide rules below still apply.
- **Hidden on screens < 560px** to avoid topnav crowding.

### Brand mark, wordmark and favicon

- **Source of truth:** `ImmunoVerse_Logo 1.ai` in the repo's PARENT folder (alongside `immuno-verse-portal/`, `in-house/`, `database/`). It is NOT in the site repo. The file is PDF-backed (`%PDF-1.6`), so the vector art can be read directly — no Illustrator needed. Page 1 is the horizontal lockup; page 2 is a brand sheet (mark on dark/light app-icon tiles, plus crimson/green variants).
- **Extraction (2026-08-31):** rendered with PyMuPDF, then split into two inline SVGs — the mark (4 paths, ~1.3 KB) and the wordmark (21 paths, ~4.9 KB). Pure vector: no rasters, no font dependencies, single source colour `#231f20` rewritten to `currentColor`. Both are inlined directly in `index.html` (nav + footer) rather than loaded as files, so there is no extra request and they inherit theme colour.
- **Two extraction traps, both hit and fixed — read before re-extracting:**
  1. `page.get_drawings()` returns 25 shapes but the SVG has **26 paths**. The one it omits is the leading "I" of "ImmunoVerse", so a viewBox computed from `get_drawings()` alone silently clips it and the wordmark renders as "MMUNOVERSE". Compute the wordmark's left edge from the SVG path transforms, not from `get_drawings()`.
  2. Every exported page carries a full-page **clip rectangle** path (`M0 232.655H1217.106V0H0Z`). The viewBox hides it, but the moment anything sets `overflow: visible` it paints as a giant stroked box around the logo. Strip that path at extraction time; do not rely on clipping.
- **Nav + footer lockup:** mark in `var(--accent-violet)`, wordmark in `var(--text-0)` — both already theme-aware, so light/dark needs no second colour list. The mark is sized `height: 26px` (optical alignment to the wordmark's cap height, not the old 32px tile box, because the glyph is tall and narrow). The wordmark is sized `height: 0.95em` so it inherits the existing responsive `.brand` font-size steps instead of needing its own breakpoints.
- **Why not live text:** the mark is a 4pt monoline and the previous nav text was system-weight-800, which read as two different brands. The `.ai` wordmark is the lettering the mark was actually drawn against, so the weights match by construction.
- **Accessibility:** the SVGs are `aria-hidden="true"`, with the real word kept in a `.iv-sr-only` span, so the brand link's accessible name is still "ImmunoVerse Atlas" for screen readers and crawlers.
- **Favicon:** `favicon.svg` (~1.5 KB) — the mark on the brand gradient tile, linked from `<head>`. **The portal previously had no favicon at all**, so tabs fell back to the browser default.

- **Where the mark appears:** the real mark is now on `index.html` (nav + footer), `account.html`, `admin.html`, `login.html` (large, above the wordmark on the sign-in panel), `reset.html` (inside the gradient pill), `share.html` and `hub/index.html`. Each page keeps its own accent colour — the MARK is what makes the brand consistent, not a single colour: violet on the atlas/account pages, teal (`--accent-strong`) on `/hub/`, white on login's violet panel, and `#05070e` inside reset's gradient pill.
- **Deliberately NOT changed:** `reviewers/` (frozen — under review for the paper, do not touch) and `demo/` (intentionally pinned to the older build).
- **Gotchas when adding the mark to another page:** size it in `em` (`height: 1.5em`) so it tracks that page's brand font-size; add `-webkit-text-fill-color: currentColor` on the SVG wherever `.brand` uses `background-clip: text` (admin/account), or the gradient text-fill blanks the mark; and give the colour a literal fallback (`var(--accent-violet, #a78bfa)`) because `admin.html` and `share.html` never define that variable and would otherwise silently inherit the surrounding text colour.
- **Wordmark:** the real SVG wordmark is now on ALL seven pages, not just `index.html`. Each keeps its own treatment: solid `--text-0` on index/hub/share, **stroked with a cyan→violet SVG gradient** on `account.html` and `admin.html` (those used `background-clip:text` on live text, and this preserves that look with the real lettering), white on login's violet panel, and `#05070e` inside reset's gradient pill (where the "Portal" suffix stays as text — it is not part of the logo artwork).
- **SVG gradient gotcha (cost a real bug):** a `<linearGradient>` stroking the wordmark MUST use `gradientUnits="userSpaceOnUse"` with `x1="273.93" x2="1049.28"` (the wordmark's own viewBox span). With the default `objectBoundingBox` the gradient resolves PER PATH, and any path with a zero-width bounding box — the vertical "I", the straight stems — has a degenerate box and is **not painted at all**: the wordmark rendered as "MMUNOVCR'ɔC". Caught only by looking at it.

### ImmunoVerse Chat pill (topnav)
- **HTML:** `index.html` — `<a class="iv-chat-pill" href="https://immunoverse-chat.com" target="_blank" rel="noopener">` inside `<nav class="topnav">`, immediately after the `.links` block and before `#liveStat`.
- **Why it is NOT a `.links` item:** every entry in `.links` is a same-page `#anchor`, and the whole group collapses into the hamburger below 1366 px. Chat is an *external destination* that must stay clickable in the bar at every width, so it is a standalone pill (same structural pattern as the in-house pill).
- **Style:** outlined violet — `color-mix(in srgb, var(--accent-violet) …)` for border/background so it follows the light/dark theme automatically. Deliberately secondary to the cyan→violet "Explore atlas →" CTA, and visually distinct from the cyan `.iv-inhouse-pill`.
- **Responsive:** label + `↗` collapse to the bubble icon only in the two tightest bands — `≤1599px` (all 8 section links are still in the bar) and `≤520px` (phone). Between 521–1366 px the links live in the hamburger, so the "Chat" label fits and is re-shown.
- **Signed-in crowding (fixed 2026-08-31).** The 67 px headroom originally measured at ≥1600 px was the **anonymous** case only. `nav .inner` is capped at `max-width:1600px`, so the bar never grows past 1600 px no matter how wide the display is, while a signed-in user adds the in-house pill + account chip and an admin also gets the live query counter. Measured content width in that 1600 px bar: **anonymous 1533 px (fits), signed-in member 1627 px, signed-in admin 1779 px.** Because `.search-wrap` is `flex:0 1 200px; min-width:130px` it absorbed only the first 70 px and then bottomed out, after which the flexible `.links` (Atlas…Cite) were compressed — the same failure mode as the 2026-05-20 Hub-link regression. Note the admin case already overflowed by 69 px *before* the Chat pill existed; the pill turned the member case from fitting into overflowing. Fixed by a `@media (min-width:1600px)` block scoped to `body.iv-signed-in` that mirrors the `≤1599px` compaction into the widest band: Chat pill → icon only, live counter → number without the "Queries" word, in-house pill → lock icon only. That reclaims 179 px, bringing the admin case to **1600 px — fits outright**, with `.links` left uncompressed (633 px) and the search field recovered off its 130 px floor to 143 px. Signed-in member lands at 1576 px (24 px headroom); anonymous is untouched (no class, full labels).
- **`body.iv-signed-in` hook:** added/removed by `showAccount()` / `showSignIn()` in `index.html`. It exists purely so CSS can tell whether the signed-in-only nav controls are present — there is no other way to express "nav is carrying 3 extra chips" in a media query.
- **Also in the footer** "Explore" column as "ImmunoVerse Chat", below "ImmunoVerse Hub".
- **Does NOT fire `__bumpQueryCounter`.** Navigating away to the chat site is not an atlas query, and the chat site has its own GoatCounter — counting it here would inflate the admin "Queries" pill.
- **Known limitation:** NYU's campus network DNS-sinkholes `immunoverse-chat.com` (Palo Alto firewall — see the auth fallback-chain comment in `index.html`). On NYU WiFi this link will fail to resolve. The fix, if wanted, is a `chat.immuno-verse.com` CNAME on the portal's own (un-sinkholed) domain pointing at the chat host; then swap the two `href`s (topnav + footer).

### Global search
- **Input:** `#globalSearch` in the topnav. **Expand-on-focus pattern:** the wrap takes a fixed `flex: 0 0 220px` slot so neighbors (queries pill, theme toggle, CTA) never shift. The inner `.search-input-row` is `position: absolute` on top of the wrap and grows to `min(520px, calc(100vw - 80px))` on `:focus-within`, overlaying neighbors. Click out → transitions back to 220 px. Below 960 px viewport, a media query resets this and the search drops to its own full-width row (`flex: 1 1 100%; position: relative`).
- **Driven by:** `data_js/_search_index.js` (pre-built lookup tables for peptides / genes / cancers / HLA alleles).
- **Live typeahead** with 150 ms debounce. Each completed search bumps the Worker counter; the Cloudflare Worker rate-limits to 1 increment per 3 seconds per IP (TTL stored in KV with 60s minimum).
- **Results dropdown (`#searchResults`)** is intentionally **wider than the input**: `width: 560px`, `min-width: 100%`, `max-width: calc(100vw - 32px)`. Anchored to the input's left edge, extends rightward. Keeps long peptide/gene labels readable instead of getting truncated.
- **`⌘K` / `Ctrl+K` hint badge (`#searchKbd`)** is hidden by default and revealed on `.search-wrap:hover`. Hidden again on `:focus-within` so it never overlaps text the user is actively typing. (Originally it was always visible, but `Ctrl+K` on PC is wider than the input's right padding reserves, so it overlapped typed text.)

### Theme toggle
- Lives on **`/hub/` only** for now. Light is default; dark is opt-in via localStorage key `iv-hub-theme`.
- Main portal (`index.html`) has its own pre-existing dark theme toggle (`toggleTheme()` in script tag — not added by this work).

---

## Figure rendering (drawer)

**`index.html` and `reviewers/index.html` have the SVG-first rendering path; `demo/index.html` still uses the original PNG-first path.** `reviewers/index.html` was refreshed to the current `index.html` on 2026-08-06 (explicit ask), so it now matches the main portal; `demo/` remains intentionally pinned.

### Drawer section order (main `index.html`)

Top-to-bottom, the peptide drawer now lays out as:

1. **Drawer header** — peptide, copy/bookmark/Download-all buttons
2. **Pill row** — aa count, PSMs, **samples** (`nSamples`), abundance (median), recurrence, cohort size. Each pill carries a `title` saying exactly what it counts; the cohort pill used to read "35 patients" and was mistaken for a per-peptide figure.
3. **`heroCallout`** — includes the collapsible "Show raw annotation" details
4. **Presentation metrics** — four-bar at-a-glance score block
5. **Expression window (RNA · TPM)** — tumor median vs max GTEx normal
6. **Gene expression boxplot** *(or splice/TE/chimeric differential plot for non-canonical rows)*
7. **Peptide intensity percentile** plot — SVG-first
8. **MS/MS spectrum** plot — SVG-first
9. **PSM rank-abundance** plot — **PNG-first** with optional "SVG" toggle
10. **Per-sample MS intensity** (table-like bar block) — `intensBlock`
11. **Per-HLA binding — observed samples** (table)
12. **Population coverage estimate** (data block) — the sample count in its last line comes from `nSamples`, never from summing `bind[4]`
13. **Extended NetMHCpan 4.1 panel** (table)
14. **Normal-tissue safety** (table)
15. **Therapeutic interpretation** (paragraph)
16. **Cross-references** (external links)

Plots cluster directly under the Expression window so readers see the figures first; the data tables that used to sit between them and the plots now appear below the plots.

### Render chain — percentile and spectrum (SVG-first)

For both plots, the `<img>` `src` is set to the **SVG URL** at NYU: `{ASSET_SVG_BASE}/{code}/{pep}_{kind}.svg` (or `spectrum_{pep}.svg`). Browser loads it cross-origin via `<img>` — **no proxy needed for display**.
- If the SVG returns 404 (peptide has no SVG yet), `onerror` fires → calls `_figFallbackToPng(this, pngUrl)` which swaps `src` to the PNG at `{ASSET_BASE}/{code}_{pep}_{kind}.png`.
- If the PNG also 404s, second `onerror` triggers → wrap gets `.no-plot` class and the `<img>` is removed (spectrum has a custom "Annotated spectrum not available" message via `_spectrumFallbackToPng`).

### Render chain — rank-abundance (PNG-first with manual SVG toggle)

Rank-abundance SVGs are noticeably larger than the corresponding PNGs (often 400–600 KB), so this plot defaults to **PNG**.
- `<img>` `src` = `{rankAbundanceUrl}` (the PNG) on initial render.
- A small "SVG" button sits left of the PNG-download button, **hidden by default**.
- After drawer renders, `_probeAndShowSvgToggle(wrap)` creates a hidden `Image()` with `src = wrap.dataset.svgUrl`. On `load`, the button un-hides; on `error`, it stays hidden — so the toggle only appears when an SVG actually exists for this peptide.
- Click button → `toggleRankAbundanceSvg(btn)` swaps `<img src>` from PNG↔SVG in place, and flips the button label ("SVG" → "PNG" → "SVG" …). PNG download button always downloads the PNG regardless of the current view. **No SVG download** is offered through the UI.
- The wrap does **not** carry `data-svg-kind`, so the auto `_upgradeFiguresToSvg` pass leaves rank-abundance alone (otherwise the PNG would be replaced by the interactive SVG, defeating the PNG-default behavior).

### Why this approach
- **`<img src=SVG>` cross-origin works without CORS** because `<img>` tags don't read pixel bytes from JS.
- **No proxy dependency for display.** Even if both proxies fail, the figures still render.
- **Auto-onboarding** for new cancers: as Fran uploads SVGs to NYU under `/assets_svg/{CODE}/`, they appear automatically.

### Currently SVGs exist on NYU for:
- `NBL/` — confirmed working (1,016 SVG files listed in the directory)
- `AML/` — per Aman; subdirectory listing returns 404 to our HTTP probe but specific files may exist
- All others → `<img>` 404s, falls back to PNG silently

### Secondary figure source — Cloudflare R2 mirror

On 2026-08-31 `genome.med.nyu.edu` went down and the portal rendered **no figures at all**. The cause was structural: every hop of the render chain (SVG then PNG) pointed at that one host, so there was no path to a figure when NYU was unreachable.

- **Mirror:** Cloudflare R2 bucket `immunoverse`, public base `https://pub-1401efdd186340ed829e8c3c2e07533e.r2.dev`, key prefix `assets/`. Holds a byte-identical copy of all **191,222 PNGs** (7.55 GB) from the NYU `/assets/` tree, mirrored 2026-09-01.
- **NYU remains the sole primary.** The mirror URL is only ever *constructed* inside the `onerror` fallbacks, so R2 is never contacted for a request NYU satisfied. Verified both ways: with NYU healthy the image is served by `genome.med.nyu.edu` and R2 receives **0** requests; with NYU failing the chain falls through and a real image loads from R2.
- **Chain (each step runs only because the previous failed):**
  1. SVG @ NYU  2. PNG @ NYU  3. **PNG @ R2 (secondary)**  4. `.no-plot` / "spectrum not available"
- **Implementation:** `IV_NYU_ASSETS` + `IV_ASSET_MIRROR` consts and `window._ivMirrorUrl()` in `index.html`, used by `_figFallbackToPng`, `_spectrumFallbackToPng` and the new `_rankFallback` (rank-abundance is PNG-first, so it gets a single secondary hop). Setting `IV_ASSET_MIRROR = ''` disables the secondary source entirely.
- **SVG mirror (added 2026-12-18, prepared — see the status line below).** `assets_svg/` is nested one level per cohort (`AML/`, `NBL/`) and only **part** of it is mirrored, under key prefix `assets_svg/`:

  | kind | files | size | mirrored |
  |---|---:|---:|---|
  | `percentile` | 4,240 | 0.36 GB | ✅ |
  | `spectrum` | 10,342 | 0.86 GB | ✅ |
  | `rank_abundance` | 4,240 | **5.53 GB** | ❌ |
  | **total tree** | 18,822 | 6.75 GB | 14,582 files / **1.22 GB** |

  `rank_abundance` is excluded because it is 82% of the bytes for 23% of the files, and it is the one kind the drawer shows as a PNG first anyway. Because the mirror is *partial*, `window._ivMirrorSvgUrl()` carries an **allowlist** (`IV_SVG_MIRRORED`) rather than a bare prefix swap — rewriting a `rank_abundance` URL would point the page at an object that does not exist and turn a working NYU retry into a 404. **Keep that allowlist in step with `KINDS` in `scripts/resync_r2_mirror.sh`.**

  ⚠ **SVGs need a bucket CORS policy; PNGs do not.** PNGs reach the page through `<img>`, which is exempt. SVGs are inlined with `fetch()`, which is not. Measured 2026-12-18: a GET from the portal origin returns `200` with **no** `access-control-allow-origin`, and the `OPTIONS` preflight returns **403** — the bucket has no CORS policy at all. Apply `scripts/r2_cors.json`:

  ```
  aws s3api put-bucket-cors --bucket immunoverse \
      --cors-configuration file://scripts/r2_cors.json \
      --endpoint-url https://$R2_ACCOUNT_ID.r2.cloudflarestorage.com
  ```

  Until both the upload and that policy are done, the client-side fallback is **inert, not broken**: the fetch rejects, it is caught, and the page behaves exactly as it did before (verified).

- **What is deliberately NOT mirrored:** `assets_svg/*_rank_abundance.svg`, and the six bulk research directories (`database/` 256.8 GB, `molecular_catalogue/` 291.0 GB, `raw_MS_result/` 200.1 GB, `normal/` 14.0 GB, `search_space_nt/` 8.1 GB, `search_space_tesorai/` 1.6 GB — ~785 GB total). The portal makes **zero** requests to those six, so mirroring them would not have prevented the outage.
- **Prefix-matching gotcha:** `_ivMirrorUrl` matches on `IV_NYU_ASSETS + '/'`, not the bare prefix. Without the trailing slash, `.../ImmunoVerse/assets_svg/...` also matches (since `assets` is a prefix of `assets_svg`) and un-mirrored SVGs get rewritten to dead mirror URLs.
- **In-house cohorts are never mirrored.** Their figures come from `_ih.base` (signed private GCS URLs) which cannot match the NYU public prefix, so they can never be rewritten to a public bucket. See [private datasets] and the in-house hosting rules.

- **Refreshing the mirror:** `scripts/resync_r2_mirror.sh`. Run it after Frank uploads a new batch of figures to NYU. It is INCREMENTAL — lists NYU, lists R2, transfers only the difference — so a routine top-up moves a few MB rather than the full 7.5 GB. `--dry-run` reports what would move without changing anything. Needs a temporary R2 API token (`R2_ACCOUNT_ID`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`); issue one scoped to the `immunoverse` bucket with an expiry, and delete it when the sync finishes. R2 being S3-compatible is the only reason the `aws` CLI appears here — no AWS account is involved.
- **Never upload figures straight to R2.** Anything added only to the mirror is invisible in normal operation and would surface only during an NYU outage. NYU is where figures are published; the mirror is derived from it.

### Right-click protection
- Each drawer `<img>` carries `oncontextmenu="return false;"` — blocks the browser's "Save image as…" menu.
- Soft restriction only — determined users can grab SVGs via DevTools or the public NYU URL directly.

### PNG download button
- Calls `downloadDrawerFigure(pngUrl, label)` → `downloadImage(nyuUrl, filename)` → `_fetchImageBlob(nyuUrl)`.
- `_fetchImageBlob` uses `_proxiedFetch` (see [CORS proxies](#cors-proxies) below) which tries Deno first then Cloudflare.
- On success: blob → `_triggerDownload` triggers a real one-click save with the filename `{CODE}_{PEP}_{kind}.png`.
- On failure of all proxies: falls through to `window.open(nyuUrl, '_blank')` (legacy "open in new tab" fallback).

---

## Authentication & accounts

The portal's account system (sign-in, sign-up, saved searches, peptide history,
admin console) is served by a **separate backend**, not by these static pages.

- **Frontend pages (this repo):** `login.html` (sign in / create account / request
  access), `account.html` (profile, saved items, sessions, change password),
  `admin.html` (admin console — users, access requests, inquiries, admin
  allow-list), and `reset.html` (forgot-password + set-password-after-approval).
  All call the backend through an **auth endpoint fallback chain** `IV_AUTH_BASES`
  (in every auth page + `index.html`):
  **`https://auth-service-739605637035.us-central1.run.app`** (primary — Cloud
  Run's own URL, not blocked by NYU, no DNS needed) →
  **`https://auth.immuno-verse.com`** (optional same-site host, needs a DNS record
  on the portal domain) → **`https://auth.immunoverse-chat.com`** (legacy fallback,
  sinkholed at NYU) → **`https://immunoverse-auth.amans44.deno.net`** (Deno Deploy reverse
  proxy, last-resort backstop — `deno.dev` stays reachable on networks that block
  the custom domains). The Deno proxy source is version-controlled at
  `deno-auth-proxy/main.ts` (fixed upstream + `/api/portal/` prefix + portal-only
  CORS, so it is NOT an open relay — unlike the image proxy whose source lives only
  in a dashboard). Auth carries across any base via the `Authorization: Bearer`
  header (+ `/refresh` body token), so cookie rewriting isn't needed for the proxy.
  `ivAuthFetch(path, opts)` tries each base in order; a network/DNS failure on one
  (exactly what NYU's DNS-sinkhole of `immunoverse-chat.com` produces) falls
  through to the next, while any HTTP response counts as "reached". The winning
  base is cached per session in `sessionStorage.iv_auth_base`. **Why:** the lab is
  at NYU, whose Palo Alto firewall DNS-sinkholes `immunoverse-chat.com` — serving
  auth from an `immuno-verse.com` subdomain keeps login working on NYU's network.
  Override the order with `window.IMMUNOVERSE_AUTH_BASES = [...]`; a localhost-only
  `?authbase=http://localhost:PORT` override still wins (persisted in `localStorage`
  as `iv_dev_authbase`; `?authbase=clear` resets it). Cookies stay **host-only**
  (`PORTAL_AUTH_COOKIE_DOMAIN` unset) so each auth host sets its own; the
  localStorage bearer token authenticates across the fallback. **Requires** a Cloud
  Run domain mapping for `auth.immuno-verse.com` + a `CNAME → ghs.googlehosted.com`
  at the immuno-verse.com DNS (see `deploy/gcp/deploy_auth.sh`).
- **Backend (sibling repo `immunoVerse_agent`, package `portal_auth/`):** FastAPI
  + Firestore, deployed to Cloud Run service **`auth-service`** (project
  `immunoverse-chat`, us-central1). JWT (HS256, `ns:"portal"` claim) in
  cross-site cookies `iv_portal_access` / `iv_portal_refresh`; bcrypt passwords.
  Collections are `portal_*` (e.g. `portal_users`, `portal_access_requests`,
  `portal_password_reset_tokens`, `portal_deleted_users`).
- **Session persistence ("stay signed in", as of 2026-06-03):** access token TTL
  60 min, refresh token TTL **30 days** (`portal_auth/auth.py`). `/refresh`
  *rotates* the refresh token and re-issues with a fresh 30-day expiry, so the
  window **slides** — any active use resets the clock; 30 days of true inactivity
  (or explicit sign-out) ends it. Frontend stores `iv_portal_access` +
  `iv_portal_refresh` in **`localStorage`** (NOT `sessionStorage`) so a session is
  shared across tabs and survives a browser restart. Each page (`index.html`,
  `account.html`, `admin.html`, `login.html`) does **refresh-on-401**: if
  `/auth/me` 401s, it calls `/refresh` once (cookie and/or the localStorage
  refresh-token fallback for Safari ITP) and retries before treating the user as
  signed out. `index.html` exposes `window.ivAuthSession` ({getToken,setTokens,
  clear,refresh}). Sign-out clears both tokens (`ivClearTokens`) but **keeps** the
  remembered account.
- **Access gating ("locked cancers") — ENABLED (2026-06-08).**
  `window.IV_GATING_ENABLED = true` in `index.html` (top of the ACCESS GATING
  block). Signed-out visitors see **NBL only** (`ANON_UNLOCKED = {'NBL'}`); the
  other 20 cancers are locked behind sign-in. The gate is **contextual** — it
  opens only when an anon visitor reaches for locked data (clicks a locked
  cancer/peptide/download, or searches one), never as an on-load interstitial.
  **Kill switch:** set `IV_GATING_ENABLED = false` (one line) to reopen everything
  instantly if a login outage would otherwise lock people out of 20/21 cancers.
  `isLocked(code) = GATING_ENABLED && !signedIn && !ANON_UNLOCKED.has(code)`.
  `__IV_SIGNED_IN` is
  seeded synchronously from token presence and corrected by `/auth/me`
  (`ivSyncSignedIn` → `window.ivApplyLockState()` re-renders + reloads if it
  flipped). `__IV_SIGNED_IN` is
  seeded synchronously from token presence and corrected by `/auth/me`
  (`ivSyncSignedIn` → `window.ivApplyLockState()` re-renders + reloads if it
  flipped). Locked surfaces, all routed to `openAuthGate()` → `window.ivOpenAuthGate()`:
  grid tiles (🔒 badge), the cancer `<select>` (disabled options), the downloads
  grid, body-map pins (via `selectCancer`), global-search peptide/cancer hits, and
  the URL deep-link openers (single-drawer, compare, popstate). The explorer only
  *loads* unlocked cancers (`loadAll` filters by `isLocked`), so locked data is
  never fetched client-side. **Bypass:** `IV_BYPASS_LOCK` is true under
  `/reviewers/`, so the (regenerated) reviewers mirror stays fully open and
  un-gated. To change the free set, edit `ANON_UNLOCKED`.
  **Resume-after-login:** `openAuthGate(intended)` stashes the visitor's intended
  destination in `window.__IV_GATE_RETURN`; `gateReturnUrl({cancer,pep,gene,hla,cls,
  compare})` builds a self-contained `index.html#explorer?…` deep link (same scheme
  as `pushUrlState`). The gate modal's Log in / Create links are refreshed on every
  open from that value, so `login.html?return=…` lands the user **exactly where they
  were headed** (the cancer/peptide they clicked) instead of `account.html`. Bare
  `openAuthGate()` (deep-link, compare, popstate) falls back to the current URL,
  which already IS the target. Gene/HLA/class search hits gate only when
  `applyFilters()` returns 0 for an anon (match exists only in locked cancers).
- **"Welcome" / sign-in-gate modal (homepage):** one modal (`#ivWbBackdrop` in
  `index.html`) with two faces, chosen by `ivFillAuthModal()`:
  - *Returning* (a remembered account exists in `localStorage`
    `iv_portal_last_account = {name,email}`, written on every sign-in by
    `index.html`/`account.html`/`login.html`) → **"Welcome back"** + account card
    (avatar + name + email + ✕ to forget) → `login.html?email=…` (prefilled);
    "Log in to another account"; "Create account".
  - *First-time* (no remembered account) → **"Welcome to ImmunoVerse"** + "Log in"
    / "Create account" (no card).
  `maybeShowWelcomeBack()` would auto-show it on signed-out homepage load, but its
  flag **`window.IV_WELCOME_MODAL_ENABLED` is now FALSE (2026-06-08)** — the on-load
  auto-popup read as spammy, so we nudge sign-up only at the moment a visitor
  reaches for locked data. The SAME modal is still opened on demand by the gate
  (`window.ivOpenAuthGate()`), so first-time/returning faces, the account card, and
  the resume links all still apply — just contextually, never as an interstitial.
  Dismissible via ✕ / backdrop / Esc; suppressed under `/reviewers/`. Flip
  `IV_WELCOME_MODAL_ENABLED = true` to bring back the soft on-load nudge.
  "Create account" deep-links to `login.html#create`.
- **Access model:** institutional emails (`.edu`/`.ac.*`/partner list in
  `auth/domain_check.py`) auto-activate on register; individuals submit an
  access request that an admin approves. Admin allow-list via
  `PORTAL_ADMIN_EMAILS` env + `portal_admin_allow_list` collection.
  - **Statuses:** `pending` (can't sign in — *"awaiting approval"*; admin
    **Activate**s them), `active` (full access), `suspended` (can't sign in;
    admin **Reinstate**s). Pending/suspended users see only the anon level
    (NBL) until activated. Required fields in the `login.html` register form are
    marked with a red `*`.
  - **Review-needed gets a mandatory justification (2026-06-08):** when a
    registration will land `pending` — a non-academic, OR an academic with an
    **unrecognized** domain (`INST_REGEX` client-side / `check_email_domain`
    server-side) — the form requires an **affiliation + an ≥80-char reason**, and
    `routes.register` enforces the same (400 otherwise). Recognized academics stay
    instant/frictionless (no reason asked). The reason is stored on the
    `PortalUser` (`reason` field) and shown inline in the **admin Users** table
    (`admin.html`) so an admin sees *why* someone asked — including after approval.
    Approved access requests also remain viewable via the Access-requests tab's
    **"Approved"** filter.
  - **One review queue (2026-10-07):** every account that needs approval lands in
    the admin **Access requests** tab — a pending `/register` signup now files a
    `portal_access_requests` row too (it used to appear only as a pending row under
    Users). Approving that row activates the existing account and emails the user a
    "you're approved, sign in" notice. Rejecting it suspends the pending account.
    Activating/suspending a pending user from the Users tab closes their request.
    Pending users that predate this get a request backfilled whenever the pending
    queue loads. The queue has per-row checkboxes + **Approve selected / Reject
    selected** (`POST /api/portal/admin/requests/bulk-approve|bulk-reject`, `{ids}`;
    each id processed independently, per-id results returned).
  - **Admin email alerts (2026-10-07):** a new pending signup, `/request-access`, or
    dataset request-access emails `PORTAL_ADMIN_NOTIFY_EMAILS` (falls back to
    `PORTAL_ADMIN_EMAILS`) with the requester's details + a link to `admin.html`.
    Sent inline in the request (~0.5 s); a background task was tried first but
    Cloud Run's post-response CPU throttling delayed the alert ~30 s.
  - **Pending accounts are hidden from the Users tab (2026-10-07)** — they're only in
    Access requests until approved (the "Pending" filter chip was removed; the
    header stat is now "Pending sign-ups").
  - **Sign-up bot (since 2026-09-26):** a script registers throwaway pending
    accounts under strangers' addresses (random-string name/affiliation/reason),
    then calls forgot-password so we email them. Mitigated 2026-10-07:
    `/reset-password` only mails **active** accounts, and only an approval
    (`setup`) link can activate a pending account — previously any reset link did,
    which let sign-up + forgot-password skip approval (never used, checked).
  - **Cloudflare Turnstile ("verify you are human", 2026-10-07):** widget
    (site key `0x4AAAAAAFQrZTCnVsBcUUso`, hostnames immuno-verse.com + www, Managed
    mode) on the `login.html` Create-account/Request-access form and the `reset.html`
    forgot-password form; each sends `turnstile_token`. The backend
    (`portal_auth/turnstile.py`) verifies it with Cloudflare on `/register`,
    `/request-access` and `/reset-password` — the server check is what stops the
    bot, which calls the API directly. Secret `TURNSTILE_SECRET_KEY` in Secret
    Manager. Fails OPEN only if Cloudflare is unreachable. Rotate: Cloudflare →
    Turnstile → widget → Rotate secret, then add a new secret version + redeploy.
- **Password flows:**
  - *Forgot password* — `POST /api/portal/auth/reset-password` (emails a
    one-time link) → user lands on `reset.html?token=…` → `POST
    /reset-password/confirm`.
  - *Set password after approval* — approving an access request issues the same
    kind of token (`purpose:"setup"`, 24 h) and emails a set-password link; the
    admin response also surfaces the link + a one-time password as a fallback.
  - Tokens live in `portal_password_reset_tokens` (sha256-hashed); confirming
    activates a pending account and revokes all old sessions.
- **Admin user deletion (soft-delete + archive):** `DELETE
  /api/portal/admin/users/{id}` snapshots the user (and their saved searches /
  peptide history) into `portal_deleted_users`, then removes them from
  `portal_users` so the email is free to register fresh later. The admin keeps
  the archive permanently; a later registration under the same email is flagged
  `previously_deleted` in the user list, and `GET /api/portal/admin/deleted-users`
  shows the archive with a `reregistered` flag. Admins can't delete themselves
  or another admin (demote first).
- **Email delivery:** `portal_auth/email.py` is provider-agnostic (Resend →
  SendGrid → console). Live sends via **Resend** from
  `ImmunoVerse <noreply@immuno-verse.com>` (since 2026-08-31). Templates are light-themed with a dark
  variant for clients that honour `prefers-color-scheme` (2026-10-08). If a send fails, the
  link is printed to the server log and surfaced to the admin.

## Private in-house datasets (lab-only cancers)

In-house cohorts (**MB** medulloblastoma, **OS** osteosarcoma, **DIPG**, **NEPC**,
**CHORDOMA** — 5 live as of 2026-06-15; plus **CTEC**, cortical thymic epithelial
cells, a normal-tissue dataset added 2026-09-22 as admins-only; and **BURNPIT**, a
burn-pit exposure cohort added 2026-10-23, granted to the lab group) are hosted privately and folded into the
**same explorer** as the 21 public cancers, so they're directly comparable — not a
separate page. Visible ONLY to a lab allow-list;
invisible to everyone else (nav, dropdown, grid, search). Adding a cohort is purely
data-side (transform → upload → register a Firestore doc); the frontend discovers it
dynamically via `ivLoadInhouseGated`, no redeploy.

- **Storage:** private GCS bucket `immunoverse-private-datasets` (project
  `immunoverse-chat`, public-access-prevention ENFORCED), one folder per cancer at
  the bucket ROOT (e.g. `medulloblastoma/{MB.js, MB_detail.js, MB_metadata.txt,
  final_enhanced.txt, assets/}`). **Per-dataset bucket override (2026-07-22):** a
  dataset doc may set `storage_bucket` to read from a *different* bucket; omitted
  (the case for all 5 in-house cohorts) means the default `PORTAL_PRIVATE_GCS_BUCKET`.
  The Hub uses it to live in its own bucket. An empty `storage_prefix` is legal and
  means the bucket root. Raw `final_enhanced.txt` is transformed into the
  explorer's `window.__PD__["MB"]={…}` format by **`integrate_inhouse.py`** (reuses
  `integrate_data.py` helpers; asset names carry NO code prefix). Never served from
  `/hub` (that page is public-only).
- **Backend** (`portal_auth/dataset_routes.py`, mounted `/api/portal/data`): a
  Firestore doc `portal_private_datasets/<id>` records `cancer_code`,
  `storage_prefix`, `visibility`, plus per-dataset `allowed_emails` **and
  `allowed_groups`**. All 5 in-house datasets are `visibility:restricted` (2026-06-15)
  so the **In-house access board is the single source of truth** — the legacy flat
  `portal_lab_allow_list` / `PORTAL_LAB_EMAILS` no longer grants (and its admin tab is
  removed). (`lab` visibility + the flat list still exist in code for any future
  dataset that wants the simple "whole-lab" model.)
- **Granular per-dataset access board** (admin **"In-house access"** tab — the ONLY
  in-house access UI): each dataset has its own allow-list of reusable **groups** +
  individual **emails**, so an outside collaborator can be granted ONE cohort without
  joining the whole lab. Reusable groups live in `portal_access_groups/<name>`
  (`{members}`); a dataset's `allowed_groups` reference them. Access (non-admin) =
  email in `allowed_emails` OR in any `allowed_group`'s members OR (`visibility:lab`
  only) a central lab member. **Admins bypass everything — they see all datasets.**
  The whole lab is the `yarmarkovichlab` group assigned to every dataset.
  Endpoints under `/api/portal/data/admin`: `GET access-board`, group CRUD
  (`access-groups[...]`), and per-dataset `datasets/{id}/{emails,groups}` add/remove.
  This is the portal's OWN board — **separate** from the immunoVerse-chat board
  (`chat_access_groups` / `chat_cohort_access`); the two never share state.
  `GET /datasets` lists only what the caller may see; `/file?path=` proxies
  bytes (access-checked); `POST /sign` returns short-lived **V4 signed URLs** so
  `<img>`/downloads load cross-browser without cookies (avoids Safari/Firefox ITP).
  Signing uses IAM `signBlob` with a **cloud-platform-scoped** token (the storage
  scope alone is rejected). Toggle the whole feature with `PORTAL_PRIVATE_BACKEND`
  (`gcs` live / `filesystem` dev-or-off).
- **Frontend** (`index.html`): `ivLoadInhouseGated()` (signed-in only) fetches
  `/datasets`; a non-member gets `[]` and sees nothing. Members get the cancers
  registered into `window.IV_INHOUSE` (badged **🔒 In-house** in grid + dropdown).
  **Three members-only entry points** (`ivRevealInhouse`), all toggling the same
  in-house-only filter (`STATE.inhouseOnly`) and kept in sync by `ivSyncInhouseUI`:
  a compact **🔒 In-house pill** in the topnav (id `ivInhouseNav`, collapses to the
  lock icon < 1180px so it never pushes the CTA off-screen), a **🔒 In-house cohorts**
  item in the account dropdown (id `ivDdInhouse`), and a **banner above the explorer**
  (`#ivInhouseBanner`, `ivRenderInhouseBanner`) that lists the cohorts by name —
  the unmissable primary cue. Plus full comparability (global search, compare modal,
  bundle download); in-house cancers are never lock-gated (`isLocked` returns false
  for them). The data JS + assets are fetched with **relative** `/api/portal/data/...`
  paths through `ivAuthedFetch` (which prepends the resolved auth base itself — baking
  the base in too would double it and the fetch would silently throw, so the cancer
  never appears even though the entries show). Figures resolve via `ivSignInhouse()`
  (signed URLs in prod, local files under `?ivlocal=`).
- **Sharing** (`share.html` + account "Shared links"): a member shares a peptide OR
  a whole cohort. `POST /datasets/{id}/shares` mints a link `/share.html?s={id}` +
  a **retrievable** password (owner can re-view it in `account.html` and **revoke**
  via `GET /my-shares` + `DELETE /shares/{id}`). A collaborator opens the read-only
  `share.html`, enters the password (`POST /shares/{id}/unlock` → a scoped share
  JWT), and sees ONLY the shared content — a peptide share calls
  `GET /datasets/{id}/peptide`, which enforces the token's peptide claim server-side
  so the rest of the cohort is never sent. Assets stream via `/file?…&share={token}`.

## CORS proxies

The portal needs to read the *bytes* of NYU figures in two cases:
1. **Download as PNG** — fetch blob → trigger named download.
2. **Interactive SVG upgrade** — fetch SVG text → parse → mount inline with hover/zoom (legacy feature; mostly superseded now that `<img>` loads SVG directly).

Cross-origin `fetch()` requires CORS headers, which NYU doesn't send. We proxy through a CORS-enabled middleman.

### Fallback chain (`index.html` and, since 2026-12-17, `reviewers/index.html`)

Defined as `IMG_PROXIES` at `index.html:~6081`:

```js
const IMG_PROXIES = [
  'https://immunoverse-proxy.amans44.deno.net/?url=',         // primary
  'https://immunoverse-proxy.amansharma-e44.workers.dev/?url=', // fallback
];
const IMG_PROXY = IMG_PROXIES.length > 0;  // a BOOLEAN: "is any proxy configured"
```

⚠ `IMG_PROXY` is **not a URL**. All three of its uses are truthy
"is any proxy configured at all" checks. It was `IMG_PROXIES[0]` until 2026-12-17, which
read like "the proxy to use" — so reordering the list silently repointed it and invited a
direct `fetch(IMG_PROXY + url)` that would bypass the fallback chain. `reviewers/index.html`
carries the same boolean form. `demo/index.html` is different and unaffected: there
`IMG_PROXY` is a genuine single-proxy URL string, not a flag.

`_proxiedFetch(targetUrl)` iterates the array; first proxy to return a 2xx **that is not `text/html`** wins. A 200 alone is not trusted: when NYU bounces a proxy's egress IP it answers 200 with its "Login to InsideHealth" Drupal page (see change log 2026-12-17). **In `index.html` only**, `fetchSvgIfExists` additionally requires the body to contain `<svg`, and `mountInteractiveSvg` never overwrites its host on a parse failure — the plain `<img>` chain (SVG → PNG → R2) stays in place.

⚠ **Guard coverage differs per page. Check before assuming:**

| Guard | `index.html` | `reviewers/` | `demo/` |
|---|---|---|---|
| multi-proxy `IMG_PROXIES` array | ✅ | ✅ (2026-08-06) | ❌ single URL |
| `IMG_PROXY` is a boolean | ✅ | ✅ (2026-12-17) | ❌ n/a — a real URL there |
| 6 s per-attempt cap + `text/html` guard in `_proxiedFetch` | ✅ | ✅ (2026-12-17) | ❌ |
| `<svg`-in-body check in `fetchSvgIfExists` | ✅ | ✅ (2026-12-18) | ❌ |
| `absent` vs `unavailable` — never cache an outage as a 404 | ✅ (2026-12-18) | ✅ (2026-12-18) | ❌ |
| non-destructive `mountInteractiveSvg` on parse failure | ✅ | ❌ (~line 7615 still overwrites its host) | ❌ |
| R2-mirror fallback in `_fetchImageBlob` | ✅ | ❌ | ❌ |

`reviewers/` is a **frozen, independent** page: `sync_reviewers.py` keeps
`COPY_INDEX = False` and never overwrites it, so a guard added to `index.html`
reaches it only when someone ports it by hand. That is why the rows above drift.

`demo/index.html` still uses a single `IMG_PROXY = 'https://immunoverse-proxy.amansharma-e44.workers.dev/?url='` and has none of the 2026-12-17 hardening, per its pin.

### Why two proxies
- **Deno Deploy** (`immunoverse-proxy.amans44.deno.net`): runs on Deno's network, reliably reaches NYU. Primary. ⚠ **SUSPENDED as of 2026-12-17** — answers `503 USAGE_EXCEEDED` for every request until its usage limit is raised. It fails *fast* (~0.12 s, nowhere near the 6 s per-attempt cap), which is why it is still listed first: the wasted attempt is negligible and the order self-heals when the limit is lifted.
- **Cloudflare Worker** (`immunoverse-proxy.amansharma-e44.workers.dev`): runs on Cloudflare. We had a long episode where Cloudflare-to-NYU routing was misbehaving (responses were arriving from NYU Langone's atnyulmc.org Drupal CMS instead of the genome research server). It recovered on 2026-05-21, but ⚠ **it is misbehaving again as of 2026-12-17**: measured **1 real figure in 8** on distinct AML SVGs, the rest being NYU login pages (`200 text/html`) or `502`s after ~12 s.

⚠⚠ **Status 2026-12-18 (re-measured):** Deno is **still suspended** (`503 USAGE_EXCEEDED`,
confirmed again today). The **Cloudflare Worker was healthy** on this measurement —
`200 image/svg+xml` with `Access-Control-Allow-Origin: *`, 105,297 bytes, on a
`CF-Cache-Status: MISS`, and 4/4 *distinct* AML peptides loaded through it from the live
page. NYU itself is fine (`curl` gets `200 image/svg+xml` directly). So the Worker is
**intermittent, not down** — treat any single reading, good or bad, as a snapshot. The
one-in-eight figure from 2026-12-17 and the healthy result today are the same system
seen at two moments. The static `<img>` chain (SVG → PNG → R2) is unaffected throughout
and still renders every figure. **Do not "verify" the Worker by re-requesting a
few figures** — the first request warms Cloudflare's cache and every repeat then returns
`CF-Cache-Status: REVALIDATED` with the real figure, which looks like full health and is
just the cached-only behaviour. Sample *distinct* figures, *once each*.

#### ⚠ Never cache a retrieval failure as "the figure does not exist" (read before touching `_proxiedFetch` / `fetchSvgIfExists`)

`_proxiedFetch(targetUrl, outcome)` returns a `Response` or `null`, and sets
`outcome.reason` when it fails:

| `outcome.reason` | means | may it be cached? |
|---|---|---|
| `'absent'` | a proxy reached NYU and NYU answered **404** | **yes** |
| `'unavailable'` | proxy dead / timed out / returned NYU's login page | **never** |

`fetchSvgIfExists()` writes its `svgexist:` `localStorage` entry **only** for
`'absent'`. This matters more than it looks: `SVG_EXISTS_TTL` is one hour, so caching
an `'unavailable'` keeps the figure hidden for an hour *after* the proxies recover.
That is the whole explanation for figures that "break again" long after an outage
ends — the second hour of hiding is self-inflicted, not NYU.

The two cases are genuinely indistinguishable downstream, so the distinction has to be
carried at the point of failure. Do not "simplify" this back into a bare `null` check.
The same defect existed independently in `integrate_data.py`'s Ensembl cache and was
fixed the same day; it is an easy one to reintroduce.

Keep the return value falsy on failure — `_fetchImageBlob()` tests `if (r)` and would
treat a reason string as success.

#### ⚠ A browser sees these failures differently from `curl`. Debug accordingly.

Verified in the live page's console on 2026-12-17. Both symptoms below are the **expected,
handled** behaviour of a degraded proxy chain — neither is a bug in the portal, and the
static figures render throughout.

| Proxy | What `curl` sees | What the browser logs |
|---|---|---|
| Deno (suspended) | a readable `503 USAGE_EXCEEDED` in ~0.12 s | ❗ *"blocked by CORS policy: No 'Access-Control-Allow-Origin' header"* + `net::ERR_FAILED` |
| Cloudflare Worker | `200 text/html` (login page), or `502` after ~12 s | `TimeoutError: signal timed out` at 6 s, or the `text/html` guard's warning |

**Why Deno looks like a CORS fault:** a suspended Deno Deploy app serves its own error page,
and that page carries no `Access-Control-Allow-Origin` header. So the browser rejects the
response before the code can read the status — `_proxiedFetch` never sees a `503`, it sees a
thrown `TypeError: Failed to fetch` and moves to the next proxy. The console error names
*our* proxy URL and the word "CORS", which reads like a misconfigured proxy; it is an
upstream suspension, and raising the usage limit clears it. **Do not add CORS headers
anywhere to chase this.**

⚠ **Raising the 6 s cap does NOT recover the Worker — measured, do not retry it.** The
`TimeoutError` makes it look as though a working proxy is being cut off at 6 s when it needs
~12 s. Re-run with a 25 s cap and the Worker returns `200 text/html` — the login page — after
~10 s. The cap is not hiding a working fetch; a longer cap only makes a reviewer wait longer
for the same failure.

⚠ **The same figure can answer differently per client.** `AML/AAAAARTAF_percentile.svg`
returned a real `image/svg+xml` to `curl` and NYU's login page to the browser within the same
hour (different egress path to NYU, plus the flapping already described). A single probe —
from either client — proves nothing about the chain's health.

**Confirmed working in production** on the live `reviewers/` page the same day: `IMG_PROXY`
evaluates to boolean `true`, the deployed `_proxiedFetch` carries both guards, and three
distinct AML SVG fetches each returned `null` and fell through to the static `<img>` — i.e.
a reviewer sees the real figure instead of a broken one or an HTML login page saved as
a `.png`.

---

## Cloudflare Workers

### `immunoverse-proxy` (CORS proxy)
- **URL:** `https://immunoverse-proxy.amansharma-e44.workers.dev`
- **Endpoint:** `GET /?url=<encoded-nyu-url>`
- **Allowlist:** host must be `genome.med.nyu.edu`, path must start with `/public/yarmarkovichlab/ImmunoVerse`.
- **Source code:** lives only in the Cloudflare dashboard (no repo file). To edit: dashboard → Workers & Pages → immunoverse-proxy → Edit code.
- **Caveat:** the original setup had this Worker connected to the GitHub repo via Cloudflare's "Workers auto-config" integration, which periodically replaced the Worker code with a static-assets-only deployment, breaking the proxy silently. The current Worker is the *recreated* version (deleted + re-created with code pasted in). Do NOT reconnect Git auto-config to it.

### `immunoverse-queries` (action counter)
- **URL:** `https://immunoverse-queries.amansharma-e44.workers.dev`
- **Endpoints:**
  - `GET /total` → `{count: <int>}` — reads `queries:total` from KV (10 s edge cache).
  - `POST /increment` → `{count, throttled?}` — origin-locked to `immuno-verse.com` / `www.immuno-verse.com`, 3 s per-IP cooldown enforced via timestamp comparison (KV minimum TTL is 60 s, so we store the timestamp under a 60 s key but compute `now - last < 3000` in code).
- **KV namespace binding:** variable name `IMMUNOVERSE_COUNTERS`, namespace `immunoverse-counters`.
- **Used by:** `index.html`'s `window.__bumpQueryCounter` (fire-and-forget POST on each global-search submission and each chatbot send).

---

## External services & URLs

| Service | URL | Purpose |
|---|---|---|
| GitHub Pages (production) | `https://immuno-verse.com` | Hosts the portal (CNAME → GitHub Pages). |
| GitHub repo | `https://github.com/amans44/immunoverse-portal` | Source of truth. |
| ImmunoVerse Chat (sibling site) | `https://immunoverse-chat.com` | The full chat product (separate repo: `immunoVerse_agent/web/`). Linked from the portal topnav pill + footer. **Blocked on NYU's network** (DNS sinkhole) — a `chat.immuno-verse.com` CNAME would be the workaround. |
| Chatbot agent | `https://immunoverse-agent-739605637035.us-central1.run.app` | Cloud Run service. Sets `window.IMMUNOVERSE_AGENT_BASE` in `index.html` (and demo/reviewers via `chatbot/chatbot.js`). |
| NYU public share | `https://genome.med.nyu.edu/public/yarmarkovichlab/ImmunoVerse/` | Root of all NYU-hosted assets (PNG figures, SVG figures, Hub metadata, Hub sbatch scripts). |
| NYU `/assets/` | `…/ImmunoVerse/assets/` | PNG figures — `{CODE}_{PEP}_{percentile,rank_abundance,spectrum}.png`. 21 cancer codes present. |
| NYU `/assets_svg/` | `…/ImmunoVerse/assets_svg/{CODE}/` | Interactive SVG figures — `{PEP}_{percentile,rank_abundance}.svg` and `spectrum_{PEP}.svg`. ⚠ **Exactly two cancer folders exist: `AML/` and `NBL/`** (directory listed 2026-12-17; AML has been added since this row said "only NBL"). Every other cancer has **no** SVGs, so its drawer figures render from PNG and `fetchSvgIfExists` falling back silently is correct behaviour, not a symptom — and only AML/NBL peptides can exercise the SVG path at all. A 404 on e.g. `assets_svg/SKCM/…` is the expected answer, not a proxy fault. |
| ~~NYU `/ImmunoVerse_Hub/`~~ | — | **RETIRED 2026-07-22.** The Hub moved off the NYU public share when it was locked down. Do not re-point anything at it. |
| Hub private bucket | `gs://immunoverse-hub-private` | The Hub's own private bucket (PAP enforced, UBLA locked, versioned). 36 cohorts + `_index.json`. Served only via the auth service. |
| Hub sync job | Cloud Run job `immunoverse-hub-sync` (`us-central1`) | Daily Dropbox → Hub-bucket sync, 06:45 UTC via Cloud Scheduler `immunoverse-hub-sync-daily`. Source in the private repo. |
| Dropbox share | (in `integrate_data.py`) | Daily Dropbox refresh source for the Atlas. |
| GoatCounter dashboard | `https://immuno-verse.goatcounter.com` | Private analytics dashboard. |

---

## Daily auto-sync (GitHub Actions)

### `.github/workflows/refresh-data.yml`
- **Schedule:** cron `15 6 * * *` (06:15 UTC daily) + `workflow_dispatch` (manual button).
- **Steps:**
  1. Checkout repo (fetch-depth: 0).
  2. Setup Python 3.11.
  3. Run `integrate_data.py` (rebuilds `data_js/` from Dropbox).
  4. ~~Run `sync_hub.py`~~ — **removed 2026-07-22.** The Hub is private; its refresh
     runs as the `immunoverse-hub-sync` Cloud Run job from the private repo, because
     the Dropbox source URL must not appear in this public repo. Do not re-add a Hub
     step to this workflow.
  5. Stage `data_js/` and `data/` and commit only if changed (`chore(data): daily refresh from Dropbox`).
  6. Push to `main`.
  7. Notify via comment on a tracking GitHub issue (label `ci-refresh-success`). On failure, posts to a separate issue labeled `ci-refresh-failure`.
  8. **Email a direct summary to `amansharma.e44@gmail.com`** on every run (success or failure) via Gmail SMTP (`dawidd6/action-send-mail@v3`). Runs last so `${{ job.status }}` reflects the whole run; `continue-on-error` so a mail hiccup never fails the refresh. The subject flags whether new data was committed.
- **Bot identity for commits:** `immunoverse-bot <immunoverse-bot@users.noreply.github.com>`.
- **Required repo secrets (for the email step):** `GMAIL_USER` (sending Gmail address) and `GMAIL_APP_PASSWORD` (a Google [App Password](https://myaccount.google.com/apppasswords), NOT the account password — requires 2FA on the Google account). Optional repo *variable* `IMMUNOVERSE_DROPBOX_URL` overrides the hardcoded Dropbox share if Frank rotates it.

---

## Change log

### 2026-12-24b — `qval` renamed to `best_pep`, and "patients" renamed to conditions

Two mislabels, both ours rather than Frank's, both found by the 2026-12-24
investigation and deferred at the time. Neither changes a single number; both
change what the numbers claim to be.

**`qval` was never a q-value.** The column is `best_pep`, which Frank's
`post_maxquant.py:492` computes as `df['PEP'].fillna(1).min()` over the
peptide's PSMs. Measured on the shipped tables: 26,546 values, max
**7087.95036**, **82 above 1.0**, 1,057 at exactly 1.0, and 84.7% above 0.01.
A q-value is a tail FDR bounded by 1, so the old name was provably wrong, not
merely loose — and anyone filtering the CSV at 0.01 as if it were an FDR would
have thrown away three quarters of COAD. Renamed in `COL` (`COL.bestPep`), the
`cols` array written by `integrate_data.py` and `integrate_inhouse.py`, the
filtered-CSV header (`best_pep`) and `peptide.json` (`bestPep`), with the
"lower is better, >= 1 means no confident PSM, do not threshold at 0.01"
caveat written into `peptide.json`, the bundle README and a code comment.

**"Patients" was the wrong noun everywhere.** The cohort unit is the metadata
`biology` column: COAD's nine are `172T_KRAS_G12V`, `CRC-01/03/04/05/08`,
`PDX146`, and `HCT 116` plus `HCT 116 5AZA` — one cell line under two treatment
conditions. So the old wording was wrong in both directions at once: it counted
two conditions of one cell line as two patients, and a PDX model as a patient.
Changed to **"biological conditions"** in seven user-visible strings (the
Recurrence column tooltip and its per-row tooltip, the "detected in >=10%"
facet, the per-HLA legend and section text, and two chart subtitles that said
"patient sample" where they meant "immunopeptidome sample"), in both CSV
exports (`cohort_patients` -> `cohort_conditions`,
`#TotalPatients` -> `#TotalConditionsWithThisHLA`), in `peptide.json`
(`cohortPatients` -> `cohortConditions`), and throughout the build scripts
(`total_patients` -> `total_conditions`, `hla_patient_count` ->
`hla_condition_count`, `patient_hlas` -> `condition_hlas`, 39 identifiers in
all, plus the build-log lines that printed "9 patients").

Deliberately NOT "samples": `nSamples` already means raw files, and reusing the
word for the cohort denominator would recreate the exact conflation being fixed.
SLMEQIPHL is 2 of 9 **conditions** and 15 **samples** and 163 **PSMs** — three
different numbers that all used to be reachable by the word "samples".

Nine remaining uses of "patient" were left alone on purpose, because they really
are about people: therapy reach ("larger patient population that can be
targeted"), the clinical caveat on the variant callout, and TCRs "recovered from
patients or healthy donors".

**Verified** by serving the edited `index.html` with gating off against the live
`data_js/`: `COL.qval` is `undefined` with zero references left in the page,
the filtered CSV header reads
`...,abundance_median,best_pep,recurrence,cohort_conditions,...` with
`cohort_conditions` = 9, every rendered Recurrence tooltip reads "Detected in
N% of the {CODE} cohort's M biological conditions", the per-HLA legend reads
"#Detected / #Total cohort conditions with this HLA", no rendered string
matches `-patient` or "of patients", and the console is clean. The build
scripts were re-run at function level afterwards: all 21 cancers still
reproduce `recurrence` exactly (cohort == implied, 0 mismatches), so the
rename changed no value.

**Mirrors not updated** — `/reviewers/` and `/demo/` keep the old names and the
old wording. `/reviewers/` is under a do-not-touch rule; `/demo/` is a pinned
snapshot.

### 2026-12-24 (investigation) — the cohort denominator, `best_pep`, and the coverage table

Three questions we had been holding for Frank. Two turned out to be answerable
from evidence already on this machine, and the third turned out to be a real bug
in a different place from where we were looking.

**1. COAD/KIRC cohort size — SOLVED, and it was our omission.** The upstream rule
is `recurrence = round(len(samples) / N, 2)` where N counts distinct metadata
`biology` labels after dropping `phase2_` studies **and** rows whose
`special_note` column reads `excluded`. `load_metadata()` dropped the first and
had never read the second; nothing in the repo had. Adding `is_excluded_row()`
takes the agreement between our cohort size and the upstream recurrence column
from 19/21 cancers to **21/21**, and `check_cohort_size()` now warns for none.
- **COAD 35 -> 9, KIRC 18 -> 17.** No other cancer moves.
- Knock-on, and the reason this mattered beyond one pill: the per-HLA "n / N"
  denominators use the same count. **52 of COAD's 60 alleles were inflated** and
  30 alleles existed only in excluded samples (A\*02:01 13 -> 3, A\*24:02 16 -> 2).
  KIRC's per-HLA numbers are unaffected because its one dropped sample has an
  empty HLA field.
- **`biology` counts CONDITIONS, not patients.** COAD's 9 counts `HCT 116` and
  `HCT 116 5AZA` separately (one cell line, two conditions); KIRC counts
  `p104_primary` and `p104_metastasis` separately (one patient). There is no
  patient-ID column anywhere in the metadata, so a true per-patient recurrence
  is not computable from what upstream sends. **The relabel SHIPPED 2026-12-24**
  as "biological conditions" rather than "samples": "samples" was already taken
  by `nSamples` (raw files), and using it for both would have recreated exactly
  the conflation being fixed — SLMEQIPHL is 2 of 9 *conditions* but 15 *samples*.
- The filter is per-ROW, not per-study. `PXD023805_JPST001069_faims` has 16 of
  its 17 biologies excluded but keeps `172T_KRAS_G12V`, present in 81 COAD rows.
  A comment in `check_cohort_size()` asserting that study was absent was false
  and is corrected.

**2. `best_pep` is a posterior error probability — our `qvalue` export is wrong.**
Settled from Frank's published pipeline, `frankligy/NeoVerse`,
`pan_cancer/neoverse_pan/post_maxquant.py`: `df['PEP'].fillna(1)` then
`min(...)`. So it is the lowest MaxQuant PEP across a peptide's accepted scans.
Reproduced locally 640/640 against the in-house OS scan table, and the public
tables settle it independently: **`best_pep` ranges up to 7087.95, with 82 rows
above 1.0**, which no q-value can be. 84.7% of rows exceed 0.01 despite having
passed FDR control, because the real q-values (`mokapot q-value`, and a
cumulative decoy fraction) stay upstream and never reach us.
- **Rename SHIPPED 2026-12-24.** `COL.qval` -> `COL.bestPep`; the data `cols`
  entry, the filtered CSV header and `peptide.json` all say `best_pep` /
  `bestPep`. Both exports carry the caveat inline, because `best_pep == 1.0`
  (1,057 rows) means "no MaxQuant PEP, Tesorai-only ID" rather than a bad
  identification, and users would otherwise discard good hits. Re-measured on
  the shipped tables at rename time: 26,546 values, min 4.11e-119, max
  7087.95036, 82 above 1.0 (6 of them LUAD), 1,057 at exactly 1.0, 84.7% above
  0.01. The `cols` rename needs a data rebuild to appear, but it is NOT a
  lockstep change: nothing in `index.html` looks the column up by name
  (`ivAddInhouseToSearch` builds a name->index map but never asks for this
  column), so old data with new code and new data with old code both work.
- `preprocess.py` still writes `qval` and is left alone: `README.md` marks it
  legacy and the Action does not run it.
- The chat agent's `qval` (in `../immunoVerse_agent/tesorai_router.py`) is a
  DIFFERENT column — it reads TesOrAI search output, not portal `cols`, so this
  rename does not touch it. Worth noting though that its synonym map at line 42
  lists `pep` as an alias for `qval`, which is the same conflation in the other
  codebase. Not changed here; agent changes need AGENT_ARCHITECTURE.md §14 first.

**3. Population coverage — the formula is fine; the frequency table is not.**
`1 - prod(1 - f)` over the presenting alleles, flat across loci. The statistical
objections are real but tiny: within-locus independence costs a mean of 0.15 pp
(p95 1.09, max 6.74) and in the *conservative* direction, and cross-locus linkage
equilibrium is the same assumption IEDB itself makes (Bui et al. 2006 measure it
at under 3 pp). Correcting the form moves COAD `SLMEQIPHL` by 0.1 pp.

The actual defect is `hlaFreq()` returning null for any allele outside an
88-entry hand-pasted table, which the call site coerced to 0:
- **6,537 of 43,747 (peptide, allele) cells (14.94%) had no frequency.**
- **5,183 of 23,756 peptides (21.8%) silently lost a presenting allele.**
- **1,492 peptides (6.3%) lost every allele and printed a flat "0.0% of the US
  population carries at least one presenting allele"** for a peptide that had
  been empirically eluted. That is not an approximation, it is a false statement.
- Worst offenders are not rare alleles: C\*03:04 (743 cells), C\*02:02 (721),
  B\*13:02 (586). Missing rate by locus: A 1.0%, B 6.2%, **C 10.5%**.

**Shipped now:** the coverage line states what it is missing instead of hiding
it. Three states — complete (unchanged), *"Partial estimate. N of M presenting
alleles (…) have no US frequency on file … the true coverage is higher"* with
the percentage marked *(at least)*, and *"No estimate available"* with no
percentage at all. Verified in a browser: 18,323 complete / 3,941 partial /
1,492 no-estimate, and **0 peptides still printing a false 0.0%** (down from
1,492). The bias is one-directional, so the figure shown is always a floor.
- A stored frequency of exactly `0` is now treated as "no usable number" inside
  the coverage block only. The CSV holds values like `9.36e-06` that the
  hand-paste truncated to `0.0000`, so 14 alleles (A\*02:12, B\*08:02,
  C\*16:01 …) across 382 peptides are indistinguishable from missing ones; 50 of
  those were the residual false zeros. `hlaFreq()` still returns 0 so the HLA
  table can display it.

**Deliberately NOT done, needs Frank.** Extending the frequency table. The HLA-C
rows look wrong on their own terms: only 11 C alleles are listed, implying a C
allele-frequency mass of **0.236** against 0.94 for A — yet everyone carries two
C alleles just as they carry two A alleles. C\*07:01 is stored at 0.0735 (implied
allele frequency 0.0375) when it is among the commonest C alleles worldwide.
Widening the table would raise a headline number on thousands of peptides
(`SLMEQIPHL` 46.4% -> ~57%), so it must not ship on our guess. `C*16:01` is also
present in `HLA_FREQ` but absent from the source CSV entirely. **Ask Frank which
AFND populations and release `US_HLA_frequency.csv` aggregates, and whether the
C column was computed over a subset typed at C.**

**Also worth fixing eventually:** `integrate_data.py` downloads
`US_HLA_frequency.csv` and never parses it. The real table is a frozen hand-paste
living in `index.html`, `demo/index.html` and `reviewers/index.html`, kept in
sync by hand, so upstream corrections cannot propagate.

**Mirrors NOT updated.** `/reviewers/` and `/demo/` still carry the old silent-zero
behaviour. Per the standing rule, `/reviewers/` is not touched without an explicit
request.


### 2026-12-23d (in-house) — the 7 private cohorts rebuilt onto the new numbers

The last place still serving the old abundance. The in-house cohorts load at
runtime from the private bucket, so no repo commit or GitHub Action ever touched
them: they were 19-column with `nSamples = null` and `relative_abundance` sitting
in `abund` under a pill now labelled "(median)". Nothing was broken — `loadAll()`
pads them and `interp()` drops the recurrence claim — but the number was wrong.
`integrate_inhouse.py` had carried the fix since earlier that day; it had simply
never been re-run. Done with Aman's explicit go-ahead (see the in-house hard rule
in the section above).

**Method — the four things that made it safe, for whoever does this next:**
1. Regenerate from the **bucket's own** `final_enhanced.txt` + `*metadata.txt`,
   pulled into a scratch tree. Never from the local `in-house/` folders, which may
   have drifted from what is actually hosted.
2. Read `name` and `group` programmatically out of each live `{CODE}.js` and pass
   them straight back in — never retype them. One cohort's display name contains a
   non-ASCII dash that a Windows console mangles; retyping would have silently
   corrupted its title.
3. **The bucket has versioning DISABLED**, so an overwrite cannot be undone. Copy
   the current `{CODE}.js` / `{CODE}_detail.js` somewhere durable **outside this
   repo** first — the repo is public and that is private data.
4. Upload ONLY the two `.js` files per folder, with
   `--content-type=application/javascript` to match what is there, and **do not
   redeploy auth-service**. `final_enhanced.txt`, metadata, `assets/` and the
   gene/TPM tables are untouched. Confirm `PORTAL_PRIVATE_BACKEND=gcs` and
   `PORTAL_PRIVATE_GCS_BUCKET` afterwards regardless, so the 2026-06-18 env-wipe
   regression cannot recur unnoticed.

**Diffed before uploading, and this is the check worth repeating:** the peptide
set, every cohort's row count and every `totalSamples` are unchanged, and **every
column except abundance and the new `nSamples` is byte-identical** — 0 unexpected
differences across the whole in-house corpus. Roughly four fifths of abundances
moved; extended panels went from ~71% duplicated or unsorted to 0.

**Verified live:** all 7 cohorts load at 20 columns with no null `nSamples`, the
drawer reports a sample count and a median abundance for them exactly as it does
for the public cancers, and the console is clean.

### 2026-12-23c (mirrors) — /reviewers/ and /demo/ brought onto the new numbers

Both mirrors carry their own `data_js/`, `data/` and `index.html`, so neither the
code commits nor the data rebuilds reached them: `/reviewers/` was still serving
`SLMEQIPHL` at abundance 0.5363 with 19-column rows, i.e. all four of Frank's
defects, in front of paper reviewers.

**The trap that makes this a coupled change.** Both mirrors had `code:19` and
`while (r.length < 19)`. Handing either one a 20-column row pushes the cancer
code to `r[20]` while `COL.code` still reads `r[19]` — which is now `nSamples`.
The Cancer column would render a number, and cancer filtering and every
code-keyed figure URL would break. **Never refresh a mirror's data without its
`index.html` in the same commit, in either direction.**

- **`/reviewers/`** — the documented refresh: `sync_reviewers.py` for the data,
  then `index.html` and `chatbot/chatbot.js` copied by hand (`COPY_INDEX` stays
  False). Verified served from `/reviewers/`: `IV_BYPASS_LOCK` true and **0
  locked cancers**, so it is still login-free; 26,546 rows; Cancer column reads
  "COAD"; SLMEQIPHL shows 15 samples / 0.440 median / cohort 35.
- **`/demo/`** — deliberately NOT given the root `index.html`, because it is
  pinned to an older UI and has its own locked-teaser concept that the root page
  does not implement. Instead the same 16 edits were ported into
  `demo/index.html` by hand (column contract, `nSamples`, pill row, coverage
  line, `interp()`, abundance labels, both CSV headers, `peptide.json` keys), and
  `build_demo.py` rebuilt its data layer. Verified: 10,588 rows, Cancer column
  reads "NBL", QYNPIRTTF shows 12 samples / 0.935 median / cohort 16, no console
  errors.

Both mirrors still drift by design — `refresh-data.yml` rebuilds only the root.
They freeze again at this point until someone refreshes them on request.

### 2026-12-23b (audit for more of the same) — extended panel deduped and sorted

After shipping Frank's four corrections, swept the portal for the same three bug
classes: a value read from the wrong raw column, a count labelled as something it
is not, and a derived count that double-counts.

**Found and fixed — the extended NetMHCpan panel.** Same family as his point 3.
`additional_query` repeats an allele per carrying sample and is not rank-ordered;
the drawer sliced the first 12 under a "sorted by rank" legend. 78.6% of panels
(20,237 of 25,739) carried duplicates, 88.2% were not in rank order, and **11.2%
of peptides were showing something other than their 12 tightest binders**. AML
`FAGEGLRTL` hid C\*03:03 at rank 0.003 behind B\*35:01 at 1.196; SKCM
`EVDPIGHLY` claimed "90 allele predictions" for 26 distinct alleles and buried
its best binder, A\*01:01 at 0.002, outside the visible rows. Now deduped (keep
tightest rank) and sorted at build time. Verified on 12,843 rebuilt panels: 0
still duplicated or unsorted, no allele lost.

**Checked and found clean:**
- Every remaining `COL.psm` use is labelled "PSM"; no other sample/PSM mix-up.
- Every `totalSamples` use now names the cohort.
- `bind` is deduped per allele by `parse_bind_data()`; its `n/N` agrees in units
  (0 of 43,747 cells with `detected > total`).
- Recurrence and PSM filters read their own columns; the "Recurrence" header's
  `data-col="psm"` is a legacy *name* that `cmap` maps to index 17 — not a bug.
- `HLA_FREQ` holds carrier (phenotype) frequencies, e.g. A\*02:01 = 0.4041, which
  is what `1 - prod(1 - f)` and the label "carries at least one" require.
  **Confirmed 2026-12-24** from the per-locus sums: A sums to 1.7801 and B to
  1.5578 over the listed alleles, impossible for gene frequencies (which sum to
  <= 1 per locus). But "the right *kind* of number" turned out not to mean "a
  complete table" — see the 2026-12-24 entry.
- The chatbot shell narrates no per-peptide numbers.

**Both judgement calls RESOLVED 2026-12-24 — see that entry.** `best_pep` is a
MaxQuant posterior error probability (proved from Frank's own published code, so
the `qvalue` export is simply wrong), and the coverage formula's statistics are
fine while its *inputs* are not. One correction to what this document used to
say: it claimed the independence assumption "over-counts across loci (two A
alleles compete for two slots)". **That has the sign backwards.** Competing for
two slots makes alleles at one locus *negatively* associated, and the union of
negatively associated events is *larger* than the independence product predicts,
so the portal's figure comes out too LOW, not too high. Measured: mean 0.15 pp,
p95 1.09 pp, max 6.74 pp, all in the conservative direction.

**The COAD/KIRC cohort question — RESOLVED 2026-12-24, see that entry.** The
counts recorded here (814 of 3,101 COAD rows, 171 of 620 KIRC) came from a
*weak* test — "does any integer k give round(k/N,2) == recurrence". Constraining
k to the observed `len(samples)`, **every** COAD row is inconsistent with 35; the
rows that appeared to pass did so by coincidence (0.11 is both 1/9 and
round(4/35, 2)). Do not quote 814 as the size of the problem.

### 2026-12-23 (Frank's four SLMEQIPHL corrections) — ⚠ CODE ONLY; THE DATA REBUILD HAS NOT SHIPPED

Frank reviewed COAD `SLMEQIPHL` (CKAP2 p.K606Rfs*14) against his own Dash app and
reported four numbers. All four were confirmed against the raw table and fixed.

| # | Portal showed | Correct | Cause |
|---|---|---|---|
| 1 | abundance `0.536` | `0.440` | read the `relative_abundance` column; Frank's uniform definition is the **median of `detailed_intensity`** |
| 2 | "**35** patients" | cohort size, not a peptide fact | `totalSamples` pill was labelled as if it described the peptide |
| 3 | "Detected across **6** immunopeptidome sample(s)" | `15` | summed the per-ALLELE detected counts (`bind[4]` = 2+2+2), counting one sample once per allele |
| 4 | "Recurrent across **163** immunopeptidome samples" | `15` samples, 163 PSMs | `interp()` read the PSM count as a sample count |

**Abundance is now `median(detailed_intensity)`** (`median_intensity()` /
`parse_detailed_intensity()` in `integrate_data.py`, mirrored in
`integrate_inhouse.py`). This is **not** a rounding fix and **not** cosmetic:
across all 21 cancers `relative_abundance` differs from the median on 26,545 of
26,546 rows, by up to 0.996. `abund` is the table's DEFAULT SORT COLUMN, so the
atlas reorders when the data is rebuilt. `relative_abundance` survives only as a
fallback for a row with no `detailed_intensity` — no such row exists today.

**New row column `nSamples` at index 19** = `len(detailed_intensity)` = the number
of immunopeptidome **raw files** the peptide was detected in. Rows are now 20
columns and the frontend appends the cancer code at **`r[20]`** (`COL.code` moved
from 19 to 20; `loadAll()` pads legacy rows to 20 with `nSamples = null`).

Three counts that were being mixed up, now documented at `COL` in `index.html`:
`psm` (spectra), `nSamples` (raw files), `totalSamples` (cohort denominator).
`detailed_intensity` is >= the `samples` column on every row and equal on only
12,203 of 26,546 — `samples` lists *biological conditions*. SLMEQIPHL's 15 raw
files come from 2 conditions (`HCT 116 5AZA`, `HCT 116`); Frank confirmed 15 is
the right figure to show.

Also renamed in the two CSV exports, because the old names asserted the wrong
thing: `abund_rank` -> `abundance_median`, `total_patients` -> `cohort_patients`,
and `n_samples` added next to `psm`. `peptide.json` in the Download-all ZIP gains
`nSamples` and renames `abundance` -> `abundanceMedian`, `totalSamples` ->
`cohortPatients`. (`cohort_patients` / `cohortPatients` were themselves renamed
to `cohort_conditions` / `cohortConditions` on 2026-12-24 — the 2026-12-23 pass
fixed which number was shown but kept the wrong noun.)

**Verified locally** by rebuilding COAD into a scratch tree and serving the edited
`index.html` against it: SLMEQIPHL -> `abund 0.4401`, `nSamples 15`, psm 163
unchanged; drawer reads "15 samples", "0.440 abund. (median)", "cohort 35",
"Detected in 15 immunopeptidome samples (163 PSMs)", "Recurrent across 15
immunopeptidome samples (163 PSMs)"; all 26,546 rows load across 21 cancers with
`COL.code` intact; both CSVs export 24/24 header/field; no console errors.

> **⚠ These two must ship together.** Until `data_js/` is rebuilt, 20 of the 21
> cancers still carry `relative_abundance` in `abund` and would show it under the
> new "(median)" label. Rebuild via the GitHub Action (`workflow_dispatch`), not
> locally — see the 2026-12-15 entry's rebuild trap.
>
> **`/reviewers/` and `/demo/` are NOT updated.** They carry their own
> `data_js/` and their own copy of `index.html`, so after this ships they will
> disagree with the main portal on every abundance value and on points 2-4.
> `/reviewers/` is the paper-reviewer mirror; refreshing it is the manual
> pull -> `sync_reviewers.py` -> copy -> push dance.
>
> **The chat agent is a separate repo** (`../immunoVerse_agent/`) and was not
> touched; if it narrates abundance or sample counts it still has the old
> definitions.

**Point 2 has a second, older half.** The `35` itself is the COAD cohort size the
2026-12-15 denominator work *deliberately left flagged*: metadata says 35, the
upstream `recurrence` column implies 9, and the build still prints
`[WARN] COAD: cohort size 35 from metadata, but the upstream recurrence column
implies 9`. Relabelling the pill does not settle the number — that still needs
Frank's searched-sample list for COAD and KIRC.

### 2026-12-18 (SVG mirror) — code and tooling ready; ⚠ THE UPLOAD AND THE CORS POLICY HAVE NOT BEEN DONE

Goal: take the CORS proxy out of the SVG path, so a flaky proxy stops hiding figures.

**Done and shipped:**
- `scripts/resync_r2_mirror.sh` generalised to nested trees (`DIRS`) and a kind
  filter (`KINDS`), plus `--list-only`, which needs **no credentials**. The PNG
  default path is byte-for-byte unchanged — re-verified, it still selects the same
  191,222 files.
- `scripts/r2_cors.json` — the bucket CORS policy the SVG path requires.
- `window._ivMirrorSvgUrl()` in `index.html` + a last-resort mirror read inside
  `fetchSvgIfExists()`, after the proxy chain fails and only when the outcome was
  `'unavailable'` (a real 404 means a byte-identical mirror has nothing either).

**Measured scope:** 14,582 files, 1.22 GB (percentile + spectrum). The full tree is
18,822 files / 6.75 GB; `rank_abundance` alone is 5.53 GB and is excluded.

**Verified by test, not by assertion:** 7 URL-mapping cases (mirrored kinds rewrite;
`rank_abundance`, PNGs, signed private-GCS URLs and a lookalike host are all left
alone; the PNG mapping still refuses the SVG tree) and 4 fallback-order cases
(proxies dead + mirror has it → served from mirror; real 404 → mirror never
consulted; mirror CORS-blocked → identical to previous behaviour, no negative cache;
`rank_abundance` → mirror never attempted).

⚠ **Two steps remain, and both need Cloudflare credentials that no longer exist** —
the R2 API token was deleted after the 2026-09-01 PNG sync, as the runbook says to:

1. `SUB=assets_svg DIRS="AML NBL" KINDS='(_percentile\.svg|spectrum)' bash scripts/resync_r2_mirror.sh`
2. apply `scripts/r2_cors.json` with `aws s3api put-bucket-cors` (see the mirror section)

Until both are done the client code is **inert, not broken** — the mirror fetch
rejects, is caught, and the page behaves exactly as before. Do not record this entry
as "SVG mirror live"; it is not.

### 2026-12-18 — "could not be retrieved" was being stored as "does not exist", in two places

Two unrelated-looking bugs, one defect: a **retrieval failure recorded as an
authoritative absence**, then cached so the failure outlived the outage.

**1. The SVG figures that "keep disappearing again" (`index.html`).**
`fetchSvgIfExists()` wrote `{exists: false}` into `localStorage` whenever
`_proxiedFetch()` returned `null` — but `null` meant *both* "NYU said 404" and
"no proxy could deliver it". With `SVG_EXISTS_TTL` at one hour, a few seconds of
proxy trouble hid that figure **for a further hour after the proxies recovered**,
which is exactly why the SVGs appeared to break, come back, and break again.

Measured on the live site, 2026-12-18:

| hop | result |
|---|---|
| NYU direct (`curl`) | **200 `image/svg+xml`, 105,297 bytes — healthy** |
| NYU direct (browser `fetch`) | blocked by CORS — this is *why* a proxy exists |
| Deno proxy | **503 `USAGE_EXCEEDED`, application suspended** |
| Cloudflare Worker | **200 `image/svg+xml` + `ACAO: *` — working** |

So the figures were *available the whole time*. The first browser probe got a
**cached** `text/html` login page from the Worker; a fresh request (`CF-Cache-Status:
MISS`) returned the real SVG, and all four test peptides then loaded. The outage is
**intermittent** — NYU intermittently bounces the Worker's egress IP with its
"Login to InsideHealth" page, Cloudflare caches that, and the client then froze the
result into its own negative cache for an hour on top.

`_proxiedFetch(targetUrl, outcome)` now reports *why* it failed —
`outcome.reason === 'absent'` only when a proxy actually reached NYU and got a 404,
otherwise `'unavailable'`. Only `'absent'` may be cached. The return value is
unchanged (`Response` or `null`), so `_fetchImageBlob()` is unaffected.

Verified in-page against a stubbed `fetch`: all proxies failing → no negative cache;
real 404 → negative cache; login page → no negative cache; success → SVG + positive
cache. The same case run against `HEAD` wrote `{"exists":false}` — the regression the
guard now prevents.

**1b. `reviewers/index.html` — same two guards ported (same day).** It carried the
old behaviour *and* was missing the `<svg`-in-body check that `index.html` has, which
matters more there: its `mountInteractiveSvg` failure path still overwrites its host
with an error box (~line 7615), so a non-SVG body destroyed the figure rather than
falling back to the PNG. Both guards now present; verified in-page across five
outcomes (outage, 404, login page, non-SVG body, success). `sync_reviewers.py` keeps
`COPY_INDEX = False`, so this page is never regenerated — guards reach it only by hand.

**2. The Ensembl transcript cache (`integrate_data.py`).** A failed REST batch did
`cache.setdefault(enst, None)` "so we don't re-try every run", so **one transient
Ensembl outage permanently blanked the gene** for every transcript in that batch —
the resolver only looks up ids that are *absent* (`if m not in cache`), so it never
asked again. Now: three attempts with backoff; a failed request caches **nothing**
and says so in the build log; only Ensembl answering "no such id" is cached as
`None`. New entries also store `version` and `assembly` so a later audit can tell an
annotation-version difference from a wrong entry. Covered by
`_test_transcript_cache.py` (offline, 3 cases); the outage case fails against the
previous code.

**The 78 nulls already in the cache are NOT symptoms of this** — all 78 were
re-checked and are genuinely unknown to Ensembl 116. An earlier note here claiming
they were outage casualties was wrong.

**Audit of the cache against Ensembl 116** (`_audit_transcript_cache.py`, read-only):
4,043 entries, 3,758 agreeing. Of the 203 coordinate disagreements, **177 are provably
annotation lag** — the source data pins transcript version *N*, Ensembl has moved to
*N+1* — and **0 differ at the same version**, so nothing is provably wrong; 26 carry no
version in the source and could not be classified. 4 entries hold symbols Ensembl has
since renamed (MFSD14B→SLC71A2, KRBOX4→KRABD4, SLC35C2→SLC35H1, and one blank→IGF2BP3P1).
**Refreshing these would make the portal disagree with its own source strings** — the
coordinates are correct *for the annotation the dataset pins*. Left alone deliberately.
These only set the `r=` window of the Ensembl Gene link, which also passes `g=ENSG`
and `t=ENST`, so links land on the right gene either way.

**Note for whoever ships the next data rebuild:** commit `e0732ba` (the organism fix)
also carried 522 `transcriptMeta` changes — 514 changed, 8 added, across 18
`*_detail.js` — from a cache refreshed 2026-12-15, *before* that work. The organism fix
itself was clean: 0 peptides added or removed, 0 HLA-slot changes, 0 immunogenicity-slot
changes, and exactly 1,347 `pathogen` changes. Don't let a cache refresh ride inside an
unrelated commit again; it is very hard to see.

### 2026-12-17 (pathogens) — `NIACI` was served as the wrong genus; organism naming now reads from the data, not a hand-typed table

**Frank, proofreading the manuscript, reported that *Niallia circulans* peptides were
sometimes labelled as another strain** and gave three examples: `VTDTWPKPWLF` (wrong),
`TVFLNTGVVF` (wrong), `KAAGGVRVT` (correct). All three are the same organism in the raw
data — UniProt mnemonic `_NIACI`.

`integrate_data.py` held `'NIACI': 'Neisseria cinerea'`. **That was simply wrong.**
`NIACI` is NIA+CI = ***Niallia circulans*** (ex-*Bacillus circulans*), confirmed by
UniProt's own taxonomy service: `rest.uniprot.org/taxonomy/1397` returns
`mnemonic: NIACI, scientificName: Niallia circulans`. *Neisseria cinerea* is `NEICI`.
The error almost certainly came from expanding the code by eye — its neighbours in the
table really are *Neisseria* (`NEIMU`, `NEIMA`). Not a near-miss: *Niallia* is a
Gram-positive firmicute, *Neisseria* a Gram-negative proteobacterium.

**Why "sometimes".** The table was consulted *only* for rows with no `OS=` field. Frank's
"correct" peptide carries `OS=Nialliacirculans OX=1397` and bypassed it. One organism, two
code paths, two answers — **109 rows in ESCA/OV/STAD went out under the wrong genus.**

**The wider damage that example exposed.** Auditing all 1,347 pathogen rows against the
data's own `OS=`/`OX=`, the two paths had split **nine organisms across two labels each**:

| | | |
|---|---|---|
| `Fusobacterium nucleatum` 601 | + | `Fusobacteriumnucleatum CTI-5` 252 |
| `Neisseria cinerea` 109 ❌ | + | `Nialliacirculans` 86 |
| `Unclassified Clostridium` 75 | + | `Clostridiumintestinale` 62 |
| `Unclassified Bacteria` 57 | + | `Campylobacterureolyticus ACS-301-V-Sch 3 b` 9 |

So the atlas advertised **23 microbes while containing 13**, and any count or filter keyed
on organism was wrong for nearly every pathogen — "how many *F. nucleatum* peptides?" had
two answers, 601 or 853. Three labels were raw mnemonics (`HBVCJ`, `HBVD 3`, `EBVB 9`).
The `_respace` heuristic also inserted spaces before digits (`AD169` → `AD 169`) while
failing to insert the one that mattered, between genus and species.

#### The fix: derive identity from the data, keep the table for spelling only

Correcting the one row was not enough — the next mistyped mnemonic would do this again.

- **`derive_organism_names()`** reads `OS=`/`OX=` from the rows that carry them and gives
  **every** row of that code the same answer. The 109 bare-stem NIACI peptides are now
  named by their own 86 siblings, with nothing to keep in sync. *Verified: deleting
  `NIACI` from `ORGANISM_CODES` entirely still yields "Niallia circulans".*
- **`split_squashed_binomial()`** restores the space upstream strips out, using the
  mnemonic as the key: `NIACI` says the species starts at the `ci` in `...liacirculans`.
  No regex can find that break — it falls between two lowercase letters. ⭐ It **refuses**
  a name its own mnemonic contradicts (`NIACI` + `Neisseriacinerea` → `''`), so the parse
  now structurally rejects this error class. Viral codes exclude themselves the same way.
- **`check_organism_codes()`** runs every build (like `check_cohort_size`) and warns three
  ways: the curated name cannot produce its own mnemonic; the taxid contradicts `OX=`; a
  code is unlisted and has bare-stem rows. ⚠ An earlier version compared *names* as text
  and fired on **6 of 13 correct codes** — filler like `(strain...)`/`subtype` that clean
  labels drop. A checker that cries wolf is how the original error survived, so the
  comparison is now the taxid, which is exact.
- **`ORGANISM_CODES` is now `{code: (label, taxid)}`** — every taxid confirmed against
  UniProt's taxonomy service, which returns the very mnemonic used as the key. The peptide
  accessions cannot serve for this: they are TrEMBL and `A0A553SSK7` is already *inactive*.
- **The drawer now carries `taxid` and `organismRaw`** on all 1,347 rows, so a label can be
  audited without rerunning the build — which is exactly what was missing while `NIACI`
  read "Neisseria cinerea" and no output contradicted it.

**Result: 23 labels → 13, one per organism, 1,347 rows preserved, no squashed binomials,
no raw mnemonics.** Corrected counts: *F. nucleatum* 853, *N. circulans* 195,
*C. intestinale* 137, *C. ureolyticus* 66.

⚠ **For the manuscript:** if the paper names *Neisseria cinerea* among microbial sources,
or quotes per-microbe counts or a distinct-microbe count taken from this field, those
figures came from the broken labels and need rechecking against the table above.

⚠ **Known limit:** the taxid is what gets verified, so a label whose *text* is wrong but
whose taxid is right passes silently. Accepted: every realistic reintroduction is still
caught (a guessed name leaves taxid `None`; a guessed taxid mismatches `OX=`; an omitted
code is reported), and the mnemonic check catches the specific NIACI shape with no taxid
at all.

**Also in this rebuild, unrelated:** `transcriptMeta` start/end coordinates shifted in
several `_detail` files and one peptide gained coordinates it previously lacked. That is
the Ensembl REST resolution refreshing, not the organism work — it happens on any rebuild.

### 2026-12-17 (later) — proxy order investigated and left alone; the "recovered" reading was a caching artefact

Follow-up to the entry below, which left the Cloudflare Worker degraded as "still open".
Asked to fix the proxy order so a dead primary proxy stops costing latency. **Measured
first, and the measurement cancelled the change** — the code now carries the reasoning so
nobody re-opens it from the same wrong premise. Only comments changed, plus one
behaviour-identical rename; `IMG_PROXIES` order is unchanged.

**The premise was wrong in two independent ways.**

1. *A suspended Deno app is not slow.* `503 USAGE_EXCEEDED` comes back in **~0.12 s**
   (3 samples: 0.13/0.12/0.11 s), not at the 6 s `AbortSignal.timeout` cap. The wasted
   attempt is real but negligible, so promoting Cloudflare buys ~0.12 s, not ~6 s.
2. *Cloudflare is not a healthy primary.* On **8 distinct AML percentile SVGs, one request
   each: 1 real SVG, 7 failures** — 5 served NYU's login page as `200 text/html`, 2 were
   `502 application/json` after ~12 s (which the 6 s cap aborts anyway). So the entry below
   is still accurate and the degradation is still open.

Both orders therefore cost about the same, and Deno-first preserves the original intent
(better network for NYU) for whenever its usage limit is raised. Left as it was.

⚠⚠ **How the "it has recovered" misreading happened, because it will happen again.** An
initial probe reported the Worker healthy on 15/15 requests and concluded the degradation
was over. That sample was **3 SVGs and 2 PNGs requested 3 times each**. The first request
warms Cloudflare's cache, so every repeat returns `CF-Cache-Status: REVALIDATED` and the
real figure — which is precisely the cached-only behaviour already documented below, not
health. Two further traps in the same measurement:

- a fresh `MISS` *did* return a real SVG, which looked like proof that uncached requests
  work. The same figure (`AADFCMFILY_percentile.svg`) returned NYU's login page later the
  same hour. One MISS is not a sample.
- the first SVG probed was `SKCM/KTWDQVPFSV_percentile.svg`, taken from the peptide named
  in the entry below. NYU answers 404 — correctly, see the next paragraph — which was
  briefly read as a proxy fault.

**Rule for anyone re-measuring this:** sample *distinct* figures, *once each*. A loop over
a handful proves only that Cloudflare's cache works.

**Discovered while probing, and worth having in writing:** `assets_svg/` contains exactly
two cancer folders, **`AML/` and `NBL/`**. Every other cancer — SKCM, STAD and the rest —
has no interactive SVG at all, so its drawer figures render straight from PNG and the
silent fallback in `fetchSvgIfExists` is correct behaviour rather than a symptom. Only AML
and NBL peptides can exercise the SVG path, which is also the only place
"Failed to parse SVG" could ever have appeared.

**Also still open, re-confirmed not fixed:** the R2 bucket has **no CORS policy**. A `GET`
carrying `Origin: https://immuno-verse.com` returns no `access-control-allow-origin`, and
the `OPTIONS` preflight returns **403**. So `_fetchImageBlob`'s mirror fallback still
rejects in the browser and the PNG button still falls through to "open in new tab", exactly
as the entry below predicted. Setting it is a Cloudflare dashboard change (R2 → bucket →
Settings → CORS Policy), not code. The bytes are there: the mirror serves the PNG with
`200 image/png` to a non-browser client.

**What actually changed in `index.html`:**
- the `IMG_PROXIES` comment now records the two measurements above, so the ordering is not
  re-litigated from the appearance of a 6 s cost;
- the `_proxiedFetch` no-retry comment keeps its original (still-correct) finding and adds
  the caching trap, so a future reader does not "verify" health by re-requesting;
- `IMG_PROXY` was `IMG_PROXIES[0]`, a URL string used only in three truthy
  "is any proxy configured" checks. It is now `IMG_PROXIES.length > 0`, a boolean.
  Behaviour is identical — all three call sites only test truthiness — but the old name
  read like "the proxy to use", so reordering the list would silently repoint it and invite
  a direct `fetch(IMG_PROXY + url)` that skips the fallback chain.

**`reviewers/index.html` got the same `IMG_PROXY` boolean fix** (explicit ask, so the pin was
lifted for this one change). Its three uses are the identical truthy checks, verified before
editing. Verified after: all 5 inline scripts in each of `index.html` and
`reviewers/index.html` still parse.

⚠ **`reviewers/` still carries the OLD `_proxiedFetch`** — a bare
`if (r.ok) return r` with no `text/html` guard and no per-attempt timeout, i.e. exactly the
code whose trust in a 200 produced the bug in the entry below. With both proxies degraded,
a reviewer clicking PNG can still be handed NYU's login page saved as a `.png`. **Deliberately
not fixed here**, because porting the figure-rendering fix is a behaviour change to a
reviewer-facing page rather than the naming fix that was asked for. Flagged for a decision.

> **Follow-up same day — superseded: `reviewers/_proxiedFetch` WAS ported** (explicit ask).
> The paragraph above is left as written, per append-only, but its "deliberately not fixed"
> no longer holds. `reviewers/index.html`'s `_proxiedFetch` is now **byte-identical in
> behaviour** to `index.html`'s (verified by stripping comments and diffing both function
> bodies): the 6 s `AbortSignal.timeout` cap, `if (!r.ok) continue`, and the `text/html`
> guard that refuses a 200 carrying NYU's login page. `_fetchImageBlob` there already does
> `if (!r) return null`, so a refusal falls through to "open in new tab" exactly as on root —
> checked, not assumed.
>
> ⚠ **Still NOT ported to `reviewers/`, and still a real exposure:** the destructive
> `host.innerHTML = '<div class="svg-error">Failed to parse SVG: …'` at ~line 7615, and the
> `<svg`-in-body check in `fetchSvgIfExists`. The `text/html` guard above is what keeps HTML
> away from the parser, so the common path that produced the blank figure is closed; what
> remains is a genuinely malformed SVG, which would still wipe the `<img>` that was already
> showing the figure. `reviewers/_fetchImageBlob` also has no R2-mirror fallback — moot while
> the bucket has no CORS policy.

> **Follow-up same day — pushed and deploy verified end to end.** Commits `27699fa` and
> `37a3b45` are live on `immuno-verse.com`. Verified four ways rather than by assuming a
> green push: the live bytes of `index.html` and `reviewers/index.html` are **SHA256-identical
> to `37a3b45`**; `demo/` still serves the old code, which proves these are real per-page
> reads and not one cached response; `/` serves the new code; and the live page was opened in
> a browser, where it renders with **no page-load JS errors**, `IMG_PROXY` evaluates to
> boolean `true`, and the deployed `_proxiedFetch` carries both guards. Three distinct AML
> SVG fetches each returned `null` and fell back to the static `<img>` — the guard working as
> intended on the live reviewer page.
>
> That browser run produced one finding worth more than the verification itself: **a browser
> reports these proxy failures completely differently from `curl`**, including a CORS error
> that reads like a portal misconfiguration but is Deno's suspension. Written up under
> *CORS proxies → A browser sees these failures differently from curl*, together with the
> measurement showing that **raising the 6 s cap does not recover the Worker** — a plausible
> fix that was tested and is wrong.

**Not touched:** `demo/`, per its standing pin — it still uses a single-proxy
`IMG_PROXY = '…workers.dev/?url='` string (a real URL there, not a boolean).

### 2026-12-17 — "Failed to parse SVG" blanked the percentile + spectrum figures

**Symptom:** in the peptide drawer, *Peptide intensity percentile* and *MS/MS spectrum*
showed `Failed to parse SVG: SVG parse error` with no figure at all (no PNG either).
Rank-abundance, which has no `data-svg-kind`, was unaffected.

**Cause — both CORS proxies were bad at once, and the code trusted a 200:**
1. Deno proxy (primary): `503 USAGE_EXCEEDED` — the Deno Deploy app is suspended for
   exceeding its usage limit.
2. Cloudflare Worker (fallback): `200 text/html` — NYU served it the 9,954-byte
   "Login to InsideHealth" Drupal page instead of the figure (the same
   Cloudflare→NYU misrouting noted under *Why two proxies*).
3. `_proxiedFetch` only checked `r.ok`, so that HTML was returned as the "SVG".
4. `mountInteractiveSvg` failed to parse it and replaced the wrap's `innerHTML` with
   the error box — destroying the `<img>` that was already showing the figure
   straight from NYU. That is why the PNG fallback never appeared.

NYU itself was fine throughout (direct SVG/PNG URLs return 200 with the right type).

**Fix (`index.html`, client only):** `_proxiedFetch` skips `text/html` responses;
`fetchSvgIfExists` returns null unless the body contains `<svg`; `mountInteractiveSvg`
logs and returns null on parse failure without touching the host. Net effect when the
proxies are down: the static figure stays, only the interactive upgrade is skipped.
The PNG download button had the same flaw (it saved the login page as `.png`); it now
falls through to "open in new tab".

**Follow-up same day — PNG download without a proxy:** `_fetchImageBlob` now falls back
to fetching the PNG directly from the R2 mirror (`_ivMirrorUrl`) when every proxy fails.
This only succeeds once the R2 bucket has a CORS policy allowing `GET` from the portal
origin (set in the Cloudflare dashboard: R2 → bucket → Settings → CORS Policy); until
then the fetch rejects and the button still opens the figure in a new tab. Covers the
public `assets/` PNGs only (in-house figures and SVGs are not mirrored).
`_proxiedFetch` also caps each proxy attempt at 6 s. Observed the same day: the
Cloudflare Worker is not fully dead — it returns the real figure when Cloudflare has it
cached (`CF-Cache-Status: REVALIDATED/STALE`) and NYU's login page for uncached requests
(`DYNAMIC`), so results look random per figure. A retry was tried and did not help.

**Still open (not code):** the Deno proxy is suspended and the Cloudflare Worker gets
the login page, so the interactive SVG view and one-click PNG download stay degraded
until one proxy is restored. `reviewers/` and `demo/` carry the old code until their
next manual refresh.

### 2026-12-15 — HLA detection-frequency denominators excluded the unsearched phase-2 cohort

**Reported by Frank:** in SKCM, sPMEL `KTWDQVPFSV` on `A*02:01` showed **10/42** in
the peptide drawer where his own Dash app shows **10/29**. He suspected the
denominator double-counted homozygous `A*02:01` patients.

**Not homozygosity.** `load_metadata` builds `patient_hlas` as a `set` per patient,
so an allele written twice (39 of SKCM's 464 rows do this) is already counted once.
Verified before changing anything.

**Actual cause:** `{CANCER}_metadata.txt` carries HLA types for the `phase2_` batches
whose peptides have not been searched yet — 202 of SKCM's 464 rows, 21 extra
patients. They appear **nowhere** in `{CANCER}_final_enhanced.txt` (grep: zero
`phase2_` hits in any enhanced table), so every one of them inflated N while being
unreachable by n. Affected 11 of 21 cancers.

**What changed** (`integrate_data.py`):
- `is_phase2_row()` — drops `phase2_`-prefixed rows from `load_metadata`, fixing both
  the per-allele counts (`bind[6]`) and `totalSamples`. Checks `study`/`batch`/
  `sample`/`biology`, though only `study` carries the prefix today.
- `implied_cohort_size()` + `check_cohort_size()` — recover the cohort size upstream
  actually used, as the unique D satisfying `round(len(samples)/D, 2) == recurrence`
  on every row of the enhanced table, and warn when ours disagrees.

**Verification:** SKCM `A*02:01` → **10/29**, matching Frank exactly; `totalSamples`
103 → **81**, which is also the D implied by his `recurrence` column on all 6,371
SKCM rows. 19 of 21 cancers now agree with their upstream D exactly.

**Known-remaining, flagged not fixed:** COAD (35 vs 9) and KIRC (18 vs 17) have
*additional* unsearched samples that carry no `phase2_` prefix — see the
"HLA detection frequency denominators" section. `check_cohort_size()` warns on both
every build. Resolving them needs the searched-sample list from Frank; guessing a
cohort from which patients happen to appear in the enhanced table was rejected
because SKCM would lose a legitimate patient who simply has no detections.

> **Deploy note:** this changes every affected cancer's `data_js/` + `data/`, so it
> needs a full rebuild (or the daily Action) — not a hand-patch of SKCM.

### 2026-11-28 — Landing-page highlight numbers corrected to the revised manuscript

Aman flagged seven stale hard-coded figures on the landing page by annotating portal
screenshots in `references/finalize_figure_table_paper.pptx`. They were left over from
the older manuscript; no data rebuild was involved. Applied identically to
`index.html`, `reviewers/index.html` and `demo/index.html` (the three copies of the
page), each number changed in both the body sentence and the stat tile where it appears
in both:

| Card | Was | Now |
| --- | --- | --- |
| Splicing-derived PMEL — "Specific T cells" | 53% | **48%** |
| LINE1 ORF2 — tumor types (body + tile) | 12 | **15** |
| Cryptic ORFs — Ribo-Seq ribosomal occupancy (body + tile) | 62% | **64%** |
| MAGE-A4 — cancer types (body + tile) | 13 | **9** |
| PRAME GQHLHLETF — B*15:01 carrier recurrence (body + tile) | 67% | **71%** |
| How-it-works 02 — Tesorai peptide-ID improvement | 125% | **123%** |
| How-it-works 03 — candidates excluded on normal-tissue evidence | n=4,372 | **n=4,392** |

Unchanged because Aman did not mark them: the 19% that accompanies n=4,392, "27% for the
canonical SLLQHLIGL", 69% of the non-canonical immunopeptidome, 89% SKCM recurrence,
34% HLA-A2 carriers, and the N. circulans / neoantigen cards. `reviewers/` was edited
directly this time rather than left frozen, matching the 2026-10-14 precedent.

### 2026-10-14 — /reviewers/ refreshed to the revised paper numbers + new data

On Aman's explicit request. `reviewers/index.html` and `reviewers/chatbot/chatbot.js`
differed from the root copies ONLY by the old numbers, so the same edits were applied
there (16,667 / 2,402 / 26,546 / 9,879); the rest of the reviewers UI is untouched and
now byte-identical to root. `python sync_reviewers.py` mirrored the new `data_js/` and
`data/` (identical to root after the run). `reviewers/pancancer_image.png` kept as is.
This supersedes the "reviewers NOT changed" note in the 2026-10-13 entry.

### 2026-10-13 — Frank's revised final tables; headline numbers 16,667 / 2,402

Frank fixed some edge cases in the final tables and moved them to a new Dropbox share
(`qj3k8bj…`). Data rebuilt from it: 26,603 → 26,546 rows; unique peptides 16,912 → 16,892
(−20); unique variant peptides 2,401 → 2,402 (new: `RFKEPSPGL`, ZNF408 p.A4Gfs*121, LUSC).
Hard-coded text changed to match the revised paper: 16,687 → **16,667**, 2,401 → **2,402**,
26,603 → 26,546 detection events, surplus 9,916 → 9,879. The default share URL in
`integrate_data.py` and the `IMMUNOVERSE_DROPBOX_URL` repo variable now point at the new
share (the variable overrides the default, so it had to change too). `reviewers/` and
`demo/` were NOT changed (reviewers is frozen by rule; still says 16,687 / 2,401).
"127 public neoantigens" and "96% not in IEDB" were left as they are; Frank did not
revise them.

### 2026-10-08 — Portal emails use a light theme

All portal emails (admin alerts, "approved", set-password, reset) switched from a fixed
dark palette to light (white card, dark text); mail apps that follow the reader's
dark-mode setting get a dark version. Backend: `portal_auth/email.py` in the agent repo
(commit `bb92b53`), live as `auth-service-00043-frx`.

### 2026-10-08 — Admin lists: stacked cards, Show more, fits any width

**Why:** in `admin.html` the Access requests table was ~1,100 px wide inside a
~780 px card with no overflow handling, so Submitted + Approve/Reject fell off the
right edge and the page scrolled sideways; unbroken text (the bot's random strings)
spilled across columns; long reasons had no collapse.

**What:** Access requests, Users and Feedback now render as stacked records
(`.rec`: checkbox · details · buttons). Details shrink (`minmax(0,1fr)`), buttons
never leave the card, and below 720 px they drop under the details. Long text
(`.clamp`) wraps anywhere and shows 3 lines with Show more / Show less; the toggle
is added only where text overflows (`wireClamps`, re-run on tab switch + resize).
"Select all" moved into the bulk bar. At phone width the tab bar scrolls inside
itself and the top bar wraps, so the page never scrolls sideways. Checked in Chrome
at 1,900 / 900 / 420 px with fixture data. Other tabs (allow-list, In-house,
Downloads) still use `.tbl`.

### 2026-10-07 — Sign-up bot mitigated; pending hidden from Users

`/reset-password` only emails active accounts (the bot used it to mail strangers);
reset links no longer activate pending accounts (approval bypass); `admin.html` Users
tab hides pending accounts (they live in Access requests). 6 bot accounts + 2 test
requests cleaned up. Then Cloudflare Turnstile added to sign-up, access request
and forgot-password (page widget + server-side check).

### 2026-10-07 — Signups in the Access-requests queue, bulk approve, admin email alerts

**Why:** accounts held for review from the Create-account form showed up only as
pending rows under **Users**, never in **Access requests**; approving many requests
meant one click each; and the admin had to keep reopening the dashboard to notice
new requests.

**What:** pending `/register` signups now file an access request (old ones
backfilled on queue load); approving one activates the account + emails the user.
The queue has checkboxes and **Approve / Reject selected**. New signups, access
requests and dataset requests email the admin (`PORTAL_ADMIN_NOTIFY_EMAILS`).
See *Authentication & accounts → One review queue / Admin email alerts*.

**Files:** `admin.html` (portal); `portal_auth/{routes,admin_routes,dataset_routes,email}.py`,
`deploy/gcp/deploy_auth.sh` (agent repo, auth-service).

### 2026-09-30 — Class names follow Figure 1B; in-house cohorts split

**Where:** `index.html` + `reviewers/index.html` (CLASS_LABELS, CLASS_TIPS,
CLASS_DESC), `integrate_data.py` (CLASS_LABELS), regenerated `data_js/` +
`data/` label copies, and the six in-house `.js` files in GCS.

**Naming.** Frank asked that the portal use Figure 1B's names verbatim so the
paper and the site share one vocabulary. Labels are now
`Figure-1B name (previous portal name)`; where the two already matched there is no
bracket, so lncRNA, Pseudogene and Intron retention stand alone.

| key | label |
|---|---|
| `self_gene` | Self-gene (Canonical self-antigen) |
| `splicing` | Splicing (Alternative splicing) |
| `variant` | Variant (Mutation neoantigen) |
| `nuORF` | Cryptic ORF (nuORF) |
| `lncRNA` | lncRNA |
| `pseudogene` | Pseudogene |
| `ERV` | TE Autonomous (Endogenous retroelement) |
| `TE_chimeric_transcript` | TE Chimera (TE chimeric transcript) |
| `intron_retention` | Intron retention |
| `fusion` | Fusion (Gene fusion) |
| `pathogen` | Pathogen (Microbial / viral) |

#### Pathogen organism naming (read before touching `ORGANISM_CODES`)

A pathogen row names its organism in one of two shapes: a full
`tr|ACC|NAME OS=... OX=... GN=...` block, or a bare `tr|ACC|ACC_CODE` stem with neither.
The 5-char suffix is a **UniProt mnemonic** — first 3 letters of the genus, next 2 of the
species (the 5th is sometimes a strain marker: `HELPJ` = **HEL**icobacter **P**ylori
**J**99).

**Identity comes from the data, not from the table.** `derive_organism_names()` collects
`OS=`/`OX=` from the rows of each code that carry them, and every row of that code —
bare stem included — gets that one answer. `ORGANISM_CODES` supplies only the preferred
*spelling* where its taxid agrees, plus the sole fallback for codes that carry no `OS=`
anywhere.

⚠⚠ **Never add or edit an `ORGANISM_CODES` row by expanding the mnemonic by eye.** That is
precisely how `NIACI` read "Neisseria cinerea" (NIA+CI is *Niallia circulans*) and shipped
the wrong genus on 109 peptides until a collaborator caught it while proofreading the
manuscript. Confirm against `https://rest.uniprot.org/taxonomy/<taxid>.json`, whose
`mnemonic` field returns the code itself, and record the taxid in the row. Peptide
accessions will **not** do: they are TrEMBL and go inactive (`A0A553SSK7` already has).

`check_organism_codes()` runs on every build and prints `[ok]` or a `[WARN]` per problem.
**Treat a WARN here as a release blocker for pathogen rows** — it means the portal is about
to publish an organism the data contradicts.

| Guard | Catches |
|---|---|
| mnemonic vs. label | a curated name that cannot produce its own code (needs no taxid) |
| taxid vs. `OX=` | a wrong or guessed taxid |
| unlisted code | a code with bare-stem rows and no entry → readers would see a raw mnemonic |
| bucket split | a `9XXXX` unclassified code that now holds more than one species |

The 13 codes present as of 2026-12-17, all taxid-verified: `FUSNU` `NIACI` `HELPJ`
`HCMVM` `HCMVA` `EBVB9` `HBVCJ` `HBVC1` `HBVD3` `HPV16` `HPV18` `9CLOT` `9BACT`.
`9CLOT`/`9BACT` are UniProt *unclassified* buckets given specific names only because each
currently holds exactly one species — if that stops being true, revert them to the generic
label rather than picking a winner.

Display names trim the strain suffix (`Fusobacterium nucleatum`, not `...CTI-5`); the full
detail stays in the drawer's `organismRaw`, and `taxid` pins the exact strain.


**The KEYS did not change, and must not.** They appear in shareable URLs
(`#explorer?class=ERV`), saved searches, view history and CSV exports. Only labels
moved, so every existing link keeps working. `integrate_data.CLASS_LABELS` must
mirror the JS dict — it builds the search index's class metadata, so a name that
differs there is a name search cannot find.

**In-house cohorts were still on the pre-split taxonomy** (443 nuORF, 0 lncRNA,
0 pseudogene) because `integrate_inhouse.py` builds them from GCS and had not run
since the split. Applied the same `refine_nuorf_class` mapping directly to the six
built `.js` files rather than a full rebuild — a rebuild would re-derive every
field and re-resolve asset names when only index 2 needed to change. 102 rows
moved: lncRNA 86, pseudogene 16 (OS 52+11, MB 15+2, DIPG 9+1, CHORDOMA 8+2,
NEPC 2+0, cTEC none). Verified nothing outside the class field differed.
Pre-change copies are at
`gs://immunoverse-private-datasets/reference/backups/inhouse-preclasssplit-2026-09-30/`.

**Public vs admin totals differ, and reporting must say which.** Public atlas
26,603; in-house adds 1,829 for a signed-in lab member, so e.g. fusion reads 11
public but 12 to an admin, and rna_edit/circRNA (5/2) exist only in-house.

### 2026-09-30 — Immunogenicity panel reworked on Frank's review; /reviewers/ resynced

**Where:** `index.html` (IMMUNO_CFG, `immunoInterpret`, `immunoBadgeHtml`, new
`immunoTherapyHtml`, legend, CSS), mirrored verbatim into `reviewers/index.html`;
`reviewers/data_js/` + `reviewers/data/` refreshed via `sync_reviewers.py`.

Frank's four points, all implemented:
- **PRIME cutoff 0.5% → 2%** (the cutoff used in PRIME's own publication) and
  disagreement is now **graded in three tiers** instead of one "Discordant" state:
  green both favorable · **yellow-green** one favorable with the other just short ·
  red a substantial parting. Borderline bands are `DeepImmuno ≥ 0.35` (median of
  the sub-threshold values is 0.365) and `PRIME ≤ 10%` (5× the cutoff) — portal
  heuristics. Live distribution over 43,833 pairs: **59.7% green, 16.0%
  yellow-green, 6.7% red**, 14.6% single-model, 1.6% no data.
  Borderline is **amber** (`--immuno-borderline`). Frank asked for a green-adjacent
  shade so borderline would not read as alarming, and `#bef264` was tried and
  shipped briefly — but at badge size it was indistinguishable from the concordant
  green (CIE dE 39 vs green, against 77 for amber). Reverted on review. Do not
  re-apply a green-adjacent value from that email without checking legibility.
- **Grey legend** now states `NetMHCpan strong binder (rank < 0.5%)` and PRIME at
  2%, in `.lg-row` blocks where each badge and its label are one `nowrap` unit so
  "WB" can never be stranded from "weak binder".
- **The blue callout is replaced** by `immunoTherapyHtml()` — a deterministic,
  per-peptide, per-allele modality summary naming the actual alleles (concordant →
  vaccine / TIL / TCR-T; low or conflicting → PC-CAR, BiTEs, TCR-T from a naive
  repertoire). One short caveat line is retained: this was otherwise the last place
  the page said these are not clinical recommendations.
- **All hover removed from this table.** The badge is a plain `<span>` (no
  `data-tip`, not focusable) and the three column-header tooltips are gone. Because
  the tooltip no longer carries it, a red badge now NAMES the model
  ("PRIME %rank favorable only") rather than saying a bare "Discordant".
- The section tooltip was stale — it still described a single DeepImmuno score and
  gave SB as `≤ 0.5%`. Rewritten.

**`/reviewers/` was ~2 months behind** — it had neither the immunogenicity feature
nor the class split (its data still read nuORF=10,707). Data mirrored with
`sync_reviewers.py`; `index.html` + `chatbot.js` copied by hand, per the precedent
of `095082b`. **Note:** that script's docstring claims reviewers is a frozen,
login-free page — it is NOT, it carries the same auth code as root.

**Unresolved, unchanged:** PRIME's model version, and whether the column is PRIME's
immunogenicity `%Rank` or its `%RankBinding` passthrough. Relevant to the tier
choice: Spearman(NetMHCpan %rank, PRIME) = **+0.75** over 25k pairs, so at a 2%
cutoff "concordant" drifts toward meaning "is a good binder" — which is already the
Rank % column. Spearman(DeepImmuno, PRIME) = +0.07: DeepImmuno is the independent
signal, and the yellow-green band is what stops green becoming a rubber stamp.

### 2026-09-29 — nuORF split into Cryptic ORF / lncRNA / Pseudogene

**Where:** `integrate_data.py` (`refine_nuorf_class`, `CLASS_LABELS`),
`integrate_inhouse.py`, new `resplit_nuorf_classes.py`, `index.html`
(CLASS_ORDER / LABELS / ICONS / DESC / TIPS, `classColor`, two CSS colour maps,
`PUBLIC_CLASS_ORDER`, `classRowsFor`, `isNuorfFamily`, body-map panel, card
tooltip, `interp`), `data_js/` + `data/`.

- **What:** 2,302 peptides move out of the nuORF bucket — **lncRNA 1,940** and
  **pseudogene 362** — leaving nuORF at **8,405**. Public class count goes 9 → 11.
- **Why:** the manuscript defines 11 peptide sources with lncRNAs, pseudogenes and
  cryptic ORFs listed separately; the interface was collapsing those three into
  one. A reviewer flagged the interface's nine categories against the paper's 11.
  The split is manuscript-faithful: the raw `nuorf_type` values map 1:1.
- **Per-cancer breakdowns now list all 11 including zeros.** Previously the
  body-map panel showed only the top 6 non-zero, so e.g. SKCM never displayed
  Intron retention (6) or Gene fusion (0) at all.
- **Class-literal gates widened.** The drawer gated its Subtype chip, source
  annotation, Ensembl links and hg19 coordinate build on `cls === 'nuORF'`;
  reclassified rows would have lost all of them silently. Now `isNuorfFamily()`.
  Same fix in the in-house gene resolver and `nuorf_qualitative` figure gate.
- **`rna_edit` / `circRNA`** stay in the vocabulary but out of the public 11 — no
  public peptides, in-house only. Also added to the Python `CLASS_LABELS`, which
  builds the search index, so they are searchable for the first time.
- **ERV label unchanged** ("Endogenous retroelement") by explicit decision, even
  though the manuscript calls it "self-translating transposable elements".
- **Known gap:** 14 search-index rows (7 peptides appearing twice in one cancer
  with conflicting classes) are left at their old class rather than guessed —
  2 of 26,603 rows, quick-search dropdown only. A full rebuild resolves them.
- **Not done:** the portal's Methods section still doesn't state how a peptide is
  assigned to a class (the manuscript's multi-mapping rules). Deferred.

### 2026-09-29 — Dual-model immunogenicity (DeepImmuno + PRIME) — LIVE

**Status: shipped in `85ed341`, live on immuno-verse.com.** Approved after local
review; provenance shipped as "PRIME %rank" by explicit decision.

**Where:** `integrate_data.py` (new `load_dual_immunogenicity()`, bind slot 8),
new `augment_immunogenicity.py`, `index.html` (`IMMUNO_CFG`, `immunoInterpret()`,
`immunoBadgeHtml()`, `immunoEvidence()`, per-HLA table columns, CSV exports,
compare modal, `interp()`), `data_js/*.js` (slot 8 backfilled).

- **What:** every peptide–HLA row now shows **both** predictions side by side plus
  a deterministic interpretation badge. The two are never averaged and no combined
  probability is derived. Seven states: concordant favorable / discordant /
  neither / single-model / unavailable / interpretation-pending.
- **Thresholds** (portal triage heuristics, **not** published clinical cutoffs):
  DeepImmuno ≥ 0.5, PRIME %rank ≤ 0.5. The PRIME cutoff is deliberately *not*
  justified by the NetMHCpan 0.5% strong-binder rank — that one is about binding.
- **Why both:** Spearman(DeepImmuno, PRIME) = **+0.08** over 202,285 pairs. Since
  DeepImmuno is higher-is-better and PRIME lower-is-better, agreement would show as
  a *negative* correlation. They are close to uncorrelated — complementary, not
  redundant. 36% of live pairs are discordant; that is the data, not a bug.
- **Open provenance:** the PRIME model version is recorded nowhere in either repo,
  and it is unconfirmed whether the column is PRIME's immunogenicity `%Rank` or its
  `%RankBinding` passthrough. Evidence it is an allele-specific percentile rank:
  range 0.001–92.383 (a raw score is bounded by [0,1]), 3-decimal grid,
  per-allele medians differ, and the same peptide varies across its alleles.
  Setting `IMMUNO_CFG.primeSemanticsConfirmed = false` makes every pair render
  "Interpretation pending" instead — one line to flip if this is not settled.
- **Accessibility:** the global tooltip handler gained `focusin`/`focusout`,
  click/tap and Escape, so **every** `[data-tip]` in the portal is now reachable by
  keyboard and touch, not just by hover. Two bugs found and fixed while testing:
  `hide()` ignored the pinned state, and a mouse click's own `focusin` + `click`
  pair immediately toggled the tooltip back off.
- **No LLM is involved.** There is no LLM-backed therapy function in this repo —
  `interp()` is deterministic string building and `chatbot.js` sends free text
  only. `window.__IV_IMMUNO_EVIDENCE(pep, code, bindRow)` is the seam for one:
  it hands out the scores, missingness *with reasons*, the deterministic state,
  the thresholds and provenance, plus explicit constraints (never fill a missing
  score, never re-classify, keep predicted immunogenicity separate from MS
  evidence / selectivity / normal-tissue risk, and never let low predicted
  endogenous immunogenicity exclude engineered binders).
- **Data:** uploaded to
  `gs://immunoverse-private-datasets/reference/immunogenicity/v2026-09-29/`
  (both files + `MANIFEST.json` with checksums and row counts). New prefix; no
  production object or bucket permission was touched.

### 2026-10-29 — Admin audit record for account status changes

**Where:** `admin.html` (user cards) + the auth backend (`portal_auth`, sibling repo).
- Every admin suspend / reinstate / approve stamps the account with who and when, and appends an
  entry to Firestore `portal_admin_audit` (also role changes, deletes). Admin-only.
- User cards show "Suspended by <admin> · <date>". An account suspended before this existed says
  so ("who and when not recorded") instead of showing nothing.

### 2026-10-29 — Burnpit figure set expanded (2,607 → 5,669); slash-named repeats fixed

**Where:** bucket `immunoverse-private-datasets/burnpit/` (assets + rebuilt `BURNPIT.js` /
`BURNPIT_detail.js`) and `integrate_inhouse.py`. No deploy; access unchanged.
- **Data:** new figure set is a superset of the old one (0 missing, 1 regenerated:
  `FSLTASTHF_percentile.png`, +3,057 new). Peptides with figures 716 → 1,675; with a
  differential plot 677 → 1,215. Splicing 266 files → 290 peptides, ERV/TE expr 621 → 761,
  gene boxplots 11 → 224. All 5,669 attach; 0 broken, 0 orphans; bucket verified by MD5.
- **Fix:** repeat names can contain a slash (`BSR/Beta_dup332`), which a file name can't —
  Frank's plots write it as `_`. `compute_diff_plot_inhouse` now maps `/` → `_` for the
  ERV and TE_chimeric figure names. No other in-house cohort has slash names, so only
  Burnpit's output changed (1 peptide, `ISPYSQGALTF`, gains its repeat plot).
- Local master: `in-house/burnpit/assets/` (old set kept as `assets_old_2607/` until
  checked; the bucket was synced without deletes, so nothing was removed there).

### 2026-10-23 — Burnpit added as a 7th in-house dataset (lab group)

**Where:** data only — bucket `immunoverse-private-datasets/burnpit/` + Firestore
`portal_private_datasets/burnpit`. No frontend or backend code change, no deploy.
- **What:** burn-pit exposure cohort, 3,401 peptides (2,667 unique), 5 donors
  (VACA001/002/005, VANYLUNG003/004, two runs each). Classes: ERV 1,562, self_gene 576,
  splicing 426, nuORF 385 (→ cryptic 313 / lncRNA 52 / pseudogene 20), variant 248,
  TE_chimeric 152, rna_edit 46, circRNA 6. Built with `integrate_inhouse.py --code BURNPIT
  --name "Burnpit (in-house)" --group In-house`.
- **Figures:** all 2,607 assets attach — 716 percentile, 716 rank-abundance, 717 spectrum,
  405 ERV expr (503 peptides), 49 chr splicing (53 peptides), 4 gene boxplots (121
  peptides). 0 broken refs, 0 unreferenced diff plots. Only ~717 of 3,395 unique peptides
  have figures (what Frank generated); the rest render table-only.
- **Access:** `visibility:restricted`, granted to the `yarmarkovichlab` group (2026-10-23). Manage on the
  In-house access board.
- **Not in chat** (same reason as cTEC).

### 2026-09-22 — cTEC added as a 6th in-house dataset (admins only)

**Where:** data only — bucket `immunoverse-private-datasets/cTEC/` + Firestore
`portal_private_datasets/ctec`. No frontend or backend code change, no deploy
(`ivLoadInhouseGated` discovers it).
- **What:** cortical thymic epithelial cells, normal tissue, not a cancer.
  475 peptides (332 unique), all `self_gene`, 1 sample (`20250305_HLA1`). Built with
  `integrate_inhouse.py --code CTEC --name "cTEC — Cortical Thymic Epithelial Cell
  (in-house)" --group In-house`. Audit: 0 broken figure refs, all 282 gene boxplots
  attach, and every peptide has percentile/rank/spectrum figures.
- **Access:** `visibility:restricted`, with **no** groups or emails, so only admins
  see it. Grant it on the In-house access board (e.g. the `yarmarkovichlab` group)
  when ready.
- **Gotcha:** `portal_auth/scripts/upload_dataset.py` still defaults to the stale
  `datasets/<slug>/` prefix. Live cohorts sit at the bucket root, so pass
  `--storage-prefix <Folder>` or upload with `gcloud storage cp -r`.
- **Not yet in chat:** chat in-house cohorts are hard-coded in several agent files,
  and the agent treats in-house cohorts as tumour, so cTEC is portal-only for now.

### 2026-09-08 — Fluid measure + type scale rolled out to the other pages

**Why:** `index.html` alone had the fluid measure and the bigger type, so Account,
Admin, Hub, Sign-in, Reset and Share looked narrower and smaller than the atlas.

**What:**
- **Fluid measure** applied to the three pages with real layout containers:
  `account.html` (`.topnav-inner`, `main`, footer — was `max-width: 1280px`),
  `admin.html` (same three — was `1440px`) and `hub/index.html` (`.container` and
  `nav.topnav .inner` — was `1400px`). All now `width: min(94vw, 1800px)`.
- **Type scale ×1.10 / ×1.05** applied to all six pages, matching the atlas. Body
  type is now 16.5px everywhere.
- **Width deliberately NOT changed** on `login.html`, `reset.html` and
  `share.html`: those are centred card layouts (largest caps 1180 / 440 / 880px).
  A sign-in form or a reset card should not span 1800px, so they got the type
  bump only.

**`reviewers/` untouched — frozen for paper review. `demo/` untouched — pinned.**

**Verified** at a 1600px viewport: every page free of horizontal overflow and nav
overlaps, body type 16.5px. Note `account.html` and `admin.html` redirect to
sign-in when signed out, so an iframe probe silently measures `login.html`
instead — they must be checked by fetching the page, stripping its `<script>`
tags and rendering the markup + CSS in isolation. Both then measured 1504px for
nav and main at a 1600px viewport, exactly `min(94vw, 1800px)`.

**Files:** `account.html`, `admin.html`, `login.html`, `reset.html`, `share.html`,
`hub/index.html`, `ARCHITECTURE.md`.

### 2026-09-08 — Type scale bumped ~10%

**Why:** with the page measure now fluid, the type read too small — body text was
15px and most UI text sat at 10–13px, which is tight for a data-heavy site.

**What:** scaled all **268** `font-size` declarations in `index.html` — ×1.10 for
body/UI text (≤18px), ×1.05 for display type so headlines don't balloon and start
wrapping. Body 15→16.5px; the common 11/12/13px UI sizes → 12/13/14.5px.

**Note the file has no rem/em at all** — every size is a hardcoded px value, so
there is no single root lever. Changing `body { font-size }` moves almost nothing
because nearly every element sets its own size. Any future global type change has
to be a scripted rescale like this one.

**Nav re-verified after the bump** (larger text widens it, and the signed-in ADMIN
nav is the tight case): no overlaps and section links still in the bar at 1440,
1512, 1600, 1707 and 1800px. The 1800px cap shipped earlier absorbed the increase.
Search still bottoms out at its 130px floor on 1440–1600 in admin state — that was
already true beforehand, it is the designed absorption.

**Only `index.html`.** The other pages keep their original sizes.

**Files:** `index.html`, `ARCHITECTURE.md`.

### 2026-09-08 — Page measure made fluid (content no longer marooned on wide screens)

**Why:** Aman reported the portal looked "narrowed". Measured on his machine:
viewport 2276px (browser at ~75% zoom) but `.container` had a fixed
`max-width: 1400px` — so content filled only **61%**, with ~440px of dead space
each side, and the nav (capped 1600px) ran 200px wider than the content beneath
it. The 1400px cap dated from the initial release (2026-04-14) and had never
been revisited; it was not a regression, it simply does not respond to screen
size.

**What:**
- `.container` → `width: min(94vw, 1800px)`. Tracks the display up to a ceiling.
  The ceiling matters as much as the fluidity: without it, text lines on an
  ultrawide become too long to read.
- `nav.topnav .inner` cap 1600 → 1800 so the nav lines up with the content on
  wide screens. Deliberately a CAP, not a fluid width — making the nav itself
  94vw would cost ~90px on ~1500px screens, and the signed-in admin nav needs
  all 1600px.
- Below 520px the container returns to full width, so phones do not lose 6% to
  the inset.

**Measured fill after the change:** iPhone 96%, iPad 11" (portrait and landscape)
94%, 13" laptop 94%, 15" laptop 94%, 1080p 94% (hits the 1800 ceiling), then
79% at 2276px and 52% on a 3440px ultrawide.

**Pre-existing issue found, NOT caused by this and NOT fixed:** at phone widths
the page overflows horizontally by ~250–280px, from a `<th>` in the explorer
data table. Verified identical before and after the change by serving both
versions side by side.

**Files:** `index.html`, `ARCHITECTURE.md`.

### 2026-09-01 — Brand mark made consistent across the portal's pages

**Why:** the real ImmunoVerse mark shipped only on `index.html`, so navigating to
Account, Admin, Sign-in, Reset, Share or Hub showed either a plain text brand or
the old placeholder gradient square. Reported by Aman.

**What:** added the same inline SVG mark to `account.html`, `admin.html`,
`login.html`, `reset.html`, `share.html` and `hub/index.html`, adapted to each
page's own brand treatment (see "Brand mark, wordmark and favicon" above). The
`/hub/` placeholder gradient square was removed in the process.

**Not touched:** `reviewers/` (frozen for paper review) and `demo/` (pinned).

**Verified:** each page rendered locally in the browser. `account.html` and
`admin.html` redirect to sign-in when signed out, so their headers were rendered
in isolation from the real markup + CSS to confirm. One contrast bug was caught
and fixed this way: on login's violet brand panel an accent-violet mark was
near-invisible, so it is white there.

**Files:** `account.html`, `admin.html`, `login.html`, `reset.html`, `share.html`,
`hub/index.html`, `ARCHITECTURE.md`.

### 2026-09-01 — Cloudflare R2 mirror as a secondary figure source

**Why:** the 2026-08-31 NYU outage blanked every figure in the portal. Both hops
of the render chain pointed at `genome.med.nyu.edu`, so an unreachable NYU meant
no figures at all, for all 21 cancers.

**What:**
- Mirrored all **191,222 PNGs (7.55 GB)** from the NYU `/assets/` tree into
  Cloudflare R2 bucket `immunoverse`. Object count matches the NYU listing
  exactly; zero download errors; files spot-checked byte-for-byte against NYU.
- Added R2 as the **third and final** step of the figure `onerror` chain. NYU
  stays the sole primary — the mirror URL is only constructed after a NYU
  request has already failed.
- New `_ivMirrorUrl()` plus `_rankFallback()`; `_figFallbackToPng` and
  `_spectrumFallbackToPng` reworked from a boolean flag to a step machine.
- Verified both directions: NYU healthy -> served by NYU, R2 gets 0 requests;
  NYU failing -> falls through and a real 802x487 image loads from R2.

**Deliberately not mirrored:** `assets_svg/`, and the ~785 GB of bulk research
directories the portal never requests. Details in the section above.

**Files:** `index.html`, `ARCHITECTURE.md`.

### 2026-08-31 — Fix "Atlas" colliding with the search field on a signed-in nav

**Why:** reported straight after the logo shipped — on a signed-in (admin) nav
the "Atlas" subtitle sat flush against the search box. Measured: `.brand` is
`flex:0 1 auto`, so the layout squeezed it to 217px while its contents needed
230px. Its children are inline SVGs (`flex:0 0 auto`) that cannot shrink, so the
overflow spilled out of the brand's own box and "Atlas" ended up **1px** from
`.search-wrap`. The SVG wordmark is simply wider than the bold live text it
replaced, so the old width budget no longer held.

**What:**
- `.brand { flex-shrink: 0 }` — the lockup must never be compressed, because
  nothing inside it can give. Nav pressure now goes to `.search-wrap`
  (`flex:0 1 200px`, 130px floor), which is the element designed to absorb it.
- Trimmed `.brand .wordmark` from `0.95em` to `0.84em` so the lockup's natural
  width (214px) fits the budget without forcing the search field under its floor.

**Result** (measured at the 1600px cap, all three nav states, no overlaps):
anonymous 25px gap / search 200px; signed-in member 18px / 200px; signed-in admin
16px / 131px (search at its floor — the designed absorption).

**Files:** `index.html`.

### 2026-08-31 — Real brand logo + first favicon

**Why:** the nav "logo" was a placeholder — a 32px gradient square with a
conic-gradient `::after` blob — so the actual ImmunoVerse mark had never shipped.
The portal also had no favicon at all. Both assets already existed in
`ImmunoVerse_Logo 1.ai` one folder up.

**What:**
- Extracted the mark and wordmark from the (PDF-backed) `.ai` as pure-vector
  inline SVG and wired them into the nav and footer brand lockups. Details,
  including two extraction traps, in "Brand mark, wordmark and favicon" above.
- Mark uses `var(--accent-violet)`, wordmark `var(--text-0)`; both variables are
  already redefined per theme, so light/dark is handled by the existing palette.
- Replaced the bold live-text wordmark with the real lettering so its weight
  matches the monoline mark; kept the word as `.iv-sr-only` text for a11y/SEO.
- Added `favicon.svg` (mark on the brand gradient tile) and linked it in `<head>`.
- Reviewed against the alternatives (gradient tile, bare neutral mark, live text
  at weights 300/500/600, accent-coloured text) in local previews before picking.

**Files:** `index.html` (brand CSS + nav/footer markup + favicon link),
`favicon.svg` (new), `ARCHITECTURE.md`.

**Commit:** see below.

### 2026-08-31 — Fix topnav crowding introduced (and exposed) by the Chat pill

**Why:** Aman asked that the new Chat pill not overshadow the section links or the
other topnav buttons. Measuring the bar showed it did — but also that the nav was
already over-subscribed for signed-in users before Chat existed. `nav .inner` is
capped at `max-width:1600px`, so the bar never grows past 1600 px however wide the
monitor is. Content needed: anonymous 1533 px (fits), signed-in member 1627 px,
signed-in admin 1779 px. `.search-wrap` (`flex:0 1 200px; min-width:130px`) absorbs
only 70 px before bottoming out, after which the flexible `.links` get squeezed —
the same failure as the 2026-05-20 Hub-link regression. The admin case was already
69 px over without the Chat pill; the pill (110 px incl. gap) pushed the member case
over too. Aman is both admin and lab member, so he saw the worst case.

**What:**
- New `@media (min-width: 1600px)` block scoped to `body.iv-signed-in`, mirroring the
  existing `max-width:1599px` compaction into the widest band: Chat pill → bubble icon
  only, `.live-stat` → count without the "Queries" label, `.iv-inhouse-pill` → lock icon
  only. Anonymous visitors are unaffected (no class) and keep every full label.
- `showAccount()` adds `body.iv-signed-in`; `showSignIn()` removes it. CSS otherwise has
  no way to know the nav is carrying the three signed-in-only chips.
- Reclaims 179 px: signed-in admin 1779 → **1600 px, fits outright**, `.links` left at
  their full 633 px and the search field back off its 130 px floor to 143 px. Signed-in
  member 1627 → 1576 px (24 px headroom).
- Verified by measuring every nav child's box in the browser at the 1600 px cap in all
  three states, before and after; confirmed the new rules parse into the CSSOM.

**Files:** `index.html` (nav CSS + `showAccount`/`showSignIn`), `ARCHITECTURE.md`.

**Commit:** _not yet committed — held local at Aman's request._

### 2026-08-26 — Add ImmunoVerse Chat to the portal topnav
**Why:** Aman wanted `immunoverse-chat.com` reachable from the top navigation of
`immuno-verse.com`. The portal previously only exposed the small floating chatbot
widget (bottom-right, `chatbot/chatbot.js`), which is a site guide — the full chat
product on its own domain had no entry point at all from the atlas.
**What:**
- New `.iv-chat-pill` anchor in `<nav class="topnav">` of `index.html`, placed after
  `.links` and before `#liveStat`: bubble icon + "Chat" + `↗`, `target="_blank"
  rel="noopener"`, with a descriptive `title`/`aria-label`.
- Deliberately **not** added to `.links`. Those are all same-page anchors and hide
  in the hamburger below 1366 px; an external destination must stay in the bar.
  This is also why the 2026-05-20 "Hub link crowds the topnav" regression does not
  repeat — the pill is ~31 px in the tight band, not a 9th link.
- Styling uses `color-mix()` over `var(--accent-violet)` so it is theme-aware
  (verified in both dark and light). Violet keeps it distinct from the cyan
  in-house pill and subordinate to the "Explore atlas →" CTA.
- Three-step responsive cascade (`≤1599` icon-only → `≤1366` label back → `≤520`
  icon-only). Verified by measuring nav content width per band in a real browser:
  1533/1600 px at the widest band, 1318 px needed at 1400 px, 1174 px at 1367 px —
  no overflow, sign-in chip and CTA stay visible everywhere.
- Added "ImmunoVerse Chat" to the footer "Explore" column under "ImmunoVerse Hub".
- Intentionally **not** wired to `window.__bumpQueryCounter` — a click-out is not an
  atlas query and the chat site counts its own traffic.
**Caveat (not fixed here):** NYU DNS-sinkholes `immunoverse-chat.com`, so the link
is dead on campus WiFi. Needs a `chat.immuno-verse.com` CNAME to solve; that is DNS
work outside this repo. Both `href`s live in `index.html` (topnav + footer).
**Files:** `index.html` (topnav CSS + markup, footer), `ARCHITECTURE.md`.

### 2026-08-06 — /reviewers/ refreshed to current main site (data + UI)
**Why:** `/reviewers/` had drifted stale. The daily `refresh-data.yml` Action only
rebuilds/commits root `data_js/` + `data/` and never ran `sync_reviewers.py`, so the
reviewers mirror was frozen at its last manual sync (~May 7 data, June 3 UI). At
Aman's explicit request, reviewers must show the *current* immuno-verse.com.
**What:**
- Pulled `origin/main` (local was 5 bot-data commits behind), then ran
  `sync_reviewers.py` → mirrored current `data_js/`, `data/`, `pancancer_image.png`.
- Manually copied `index.html` → `reviewers/index.html` and `chatbot/chatbot.js` →
  `reviewers/chatbot/chatbot.js` (the documented "push a UI change by hand" path;
  `sync_reviewers.py` `COPY_INDEX` stays `False`). Safe because `index.html` detects
  the `/reviewers/` path via `IV_BYPASS_LOCK` and auto-disables all gating/login/modal,
  so the mirror stays fully open + account-free.
- Reviewers now has the SVG-first rendering path and the multi-proxy `IMG_PROXIES`
  array (previously PNG-first + single proxy).
**Note:** This is a point-in-time refresh, NOT a new automation — the daily Action
still does not sync reviewers (Aman declined a recurring sync). `/reviewers/` will
drift again until manually re-synced. **Files:** `reviewers/` (index.html,
chatbot/chatbot.js, data_js/, data/, pancancer_image.png), `ARCHITECTURE.md`.

### 2026-07-27 — Hub download audit log

Every private-file download (`/api/portal/data/datasets/{id}/file`) is recorded to
Firestore `portal_download_log` (who / which file / when / size / ip). Admins view it in
a new **Downloads** tab in `admin.html` (`GET /admin/download-log?dataset_id=hub`).
Internal catalogue fetches (`_index.json`, `_public_index.json`) are excluded. Backend
detail in `portal_auth/CHANGELOG.md` (2026-07-27).

### 2026-07-27 — Three fixes from Frank's report (queries pill, Hub request-access)

- **Queries pill showed "1" after crossing 1,000.** `index.html` did
  `parseInt(d.count)` on GoatCounter's `TOTAL.json`, whose `count` is a localized
  STRING with a thousands separator (`"1 018"`). parseInt stops at the space → 1. Fix:
  `parseInt(String(d.count).replace(/[^0-9]/g,''), 10)`.
- **Hub "Request access" did nothing / never reached the admin board.** It linked to
  the account-signup page (`/login.html#request`) — wrong for a user who already has an
  account. Now the button (topnav hero + gate) calls the new
  `POST /api/portal/data/datasets/hub/request-access`, which files a request into the
  admin **Access requests** queue (labeled "🔒 dataset: hub" in `admin.html`). Approving
  it grants the Hub to that email. A caller who already has access is told so instead of
  queuing. Backend detail in `portal_auth/CHANGELOG.md` (2026-07-27).
- **"Revoke didn't revoke" was not a bug.** Verified revoke immediately denies a normal
  user; the reporter's account was a portal admin (bypass) + `yarmarkovichlab` member
  (the Hub grants that group), so two other access paths remained.

### 2026-07-22 — /hub: public catalogue, locked downloads + on-page sign-up

**Files:** `hub/index.html`, `login.html`; private repo `hub_sync/hub_sync.py`,
`portal_auth/dataset_routes.py`.

**Why:** the first lockdown hid the Hub behind a wall — a signed-out visitor saw
nothing, so the resource looked like it didn't exist. Aman's intent was the
opposite: show WHICH cancers the Hub holds and how much data each has, and lock
only the files.

- **Two-pass boot.** The page first loads an anonymous teaser and paints all 36
  cards, then (if the session has access) swaps in the full index and enables the
  downloads in place. The catalogue never waits on the auth round-trip.
- **Teaser is a whitelist**, built by `hub_sync.build_public_index()`: code,
  display, category, sample/cohort/HLA counts, and file NAMES. It deliberately
  omits `studies`, `biology`, `sample_included` and every byte of file content —
  a field added to the full index must be opted IN, so nothing leaks by accident.
  Served by `GET /api/portal/data/hub/public-index`, the ONLY unauthenticated
  route in that router; dataset id and blob name are hard-coded so it can't be
  walked into a general file reader.
- **Locked buttons** keep the real button's label and footprint (lock icon,
  dimmed) so the grid doesn't reflow when access resolves; clicking one goes to
  sign-in with `/hub/` as the return target.
- **Whole-Hub downloads panel** exposes the collection-level files that don't fit
  the per-cancer grid: `sdrf.txt` (4,675 rows — every cohort in one table, with an
  extracted raw-file download link per row) and `sdrf_notes.txt`. Same lock rules;
  described in `COLLECTION_FILES` in `hub_sync.py`.
- **Auth entry points on the Hub**: topnav Sign in / Create account (→ My account
  when signed in) and a hero CTA, so nobody has to visit the Atlas to register.
  **Bug fixed:** `login.html` reads `?return=`, NOT `?next=` — the previous gate
  used `next` and silently dropped users on `account.html` instead of back on
  /hub/. Added `#request` to `login.html` (opens Create account → Individual,
  which POSTs `/request-access` for admin review).
- **Contact corrected** to `gli9@nd.edu` (Frank, who maintains the Hub data). The
  footer previously read `matthew.yarmarkovich@nyulangone.org` — wrong on both
  counts; the PI is *Mark* Yarmarkovich, and Hub questions go to Frank.

### 2026-07-22 — /hub goes PRIVATE: own bucket, gated page, Dropbox auto-sync

**Files:** `hub/index.html`, `.gitignore`, `.github/workflows/refresh-data.yml`,
`sync_hub.py` (deleted), `hub/data_js/` + `hub/data/` (deleted, 109 files);
in the private repo `portal_auth/{private_data.py, models.py, dataset_routes.py}`
and the new `hub_sync/`.

**Why:** `/hub` was fully public. Locking the *page* alone would have been
cosmetic — the catalogue and all 72 raw files were committed to this public repo
and served by GitHub Pages, so anyone could fetch
`immuno-verse.com/hub/data/raw/AML_metadata.txt` directly. Closing the door meant
moving the bytes out of the repo entirely.

- **Own bucket, not a shared prefix.** `gs://immunoverse-hub-private` (US-CENTRAL1,
  PAP enforced, UBLA locked, versioned, 7-day soft delete) — a sibling of
  `immunoverse-private-datasets`, so the Hub and the in-house cohorts have separate
  blast radii. 74 files at the root + generated `_index.json`.
- **Backend gained per-dataset buckets.** `PrivateStore` resolved exactly one
  bucket from `PORTAL_PRIVATE_GCS_BUCKET`; datasets varied only by prefix. Now a
  dataset may carry `storage_bucket`, and buckets are cached per name. Omitted →
  the default, so all 5 in-house cohorts are untouched. Also fixed `_join_prefix`,
  which turned an empty prefix into a leading `/` (a different, non-existent blob)
  — the Hub needs root-level access. In filesystem/dev mode an alternate bucket is
  a **sibling** dir, never a child, or a root-prefix listing would walk into it.
- **Access = its own board entry.** Firestore `portal_private_datasets/hub`
  (`visibility: restricted`, `storage_prefix: ""`, `storage_bucket:
  immunoverse-hub-private`) granted via the dedicated **`immunoverse-hub` group** —
  deliberately NOT `yarmarkovichlab`, so Hub membership is chosen per person.
  Starts empty: admins see it, nobody else until Aman adds them.
- **Page is gated.** `hub/index.html` no longer includes any data. It resolves the
  session (`/auth/me`, with a refresh retry so an expired token isn't mistaken for
  signed-out), then fetches `_index.json` through the access-checked proxy. Three
  distinct states: signed-out → "Sign in"; signed-in without access → "Request
  access" naming the account; error → retry. Downloads stream through the proxy as
  Blobs (correct filename; a signed GCS URL would render `.txt` inline instead).
- **Reviewers link removed** from the Hub nav, plus every NYU public-share link.
- **Auto-sync.** Cloud Run job `immunoverse-hub-sync` + Cloud Scheduler
  `immunoverse-hub-sync-daily` (06:45 UTC) pull the Dropbox zip → bucket. The
  Dropbox URL is a bearer credential, so it lives in Secret Manager and the job
  runs from the PRIVATE repo — a GitHub Actions secret in this public repo would
  still advertise the source and be exfiltratable by anyone with write access.
  Dedicated `hub-sync@` SA: `objectAdmin` on the Hub bucket + `secretAccessor` on
  one secret; the auth service keeps read-only.
- **Verified:** 74/74 files byte-identical, anonymous GET → 403, index parsing
  identical to the old public index across all 36 codes (only intended diffs:
  3 new display names, BRCA +2 samples from newer Dropbox data), in-house MB still
  resolves 974 files, cross-bucket reads return None, job + scheduler both green.


Newest at the top. Each entry: date, headline, summary, files touched, commit SHA(s).

### 2026-07-03 — Hub sync tolerates NYU's spurious 404s and outages
**Where:** portal (`sync_hub.py`).

The 2026-07-03 refresh failed again on the `Sync hub` step — this time
`HTTP Error 404: Not Found` after a 302 redirect chain. The same URL served
`200 OK` with all 36 metadata files minutes later, so it was NYU transiently
redirecting to an error page while degraded, **not** a layout change. Two
issues fixed:

- **404 was fail-fast.** The 2026-07-02 retry logic treated all 4xx as
  permanent, so NYU's spurious 404s bypassed the retry entirely. `_fetch_text`
  now treats **404/408/429/5xx as transient** (retried with backoff) and only
  fails fast on genuine client errors (400/401/403/405…).
- **Hub failure blocked the Atlas commit.** The workflow runs `sync_hub.py`
  *before* the commit step, so any hub-sync crash skipped the commit — meaning
  a transient NYU blip stopped Frank's already-synced Dropbox/Atlas data from
  going live. Added a `HubUnreachable` path: if the NYU **listing** can't be
  fetched after retries, `main()` logs a warning, **keeps the existing
  `hub/data_js/`, and exits 0** so the Atlas commit proceeds. A *reachable*
  listing with no metadata files (a real layout change) is still fatal
  (exit 1 → failure email), so genuine breakage still surfaces.

### 2026-07-02 — Bump refresh workflow actions off deprecated Node 20
**Where:** portal (`.github/workflows/refresh-data.yml`).

GitHub was warning that the refresh workflow's actions still target Node 20
(force-run on Node 24). Bumped to the current Node-24 majors:
`actions/checkout@v4→v7`, `actions/setup-python@v5→v6`,
`dawidd6/action-send-mail@v3→v18`. The mail action's inputs
(`server_address`/`server_port`/`secure`/`username`/`password`/`subject`/
`to`/`from`/`body`) are unchanged across the bump, so the Gmail-SMTP step
needs no edits. No behavioral change to the refresh itself.

### 2026-07-02 — Hub sync retries transient NYU errors
**Where:** portal (`sync_hub.py`).

The 2026-07-02 daily refresh failed: the Dropbox rebuild succeeded, but the
`Sync hub/ from NYU public share` step died with
`http.client.RemoteDisconnected: Remote end closed connection without response`
while fetching the NYU Hub directory listing (`_fetch_text(HUB_URL)`). The NYU
public share had hung for ~8 min and dropped the connection — a transient
upstream blip, not a config/URL change. Because `_fetch_text` had **no retry**,
one dropped connection failed the whole run even though the Atlas data had
already synced.

`_fetch_text` now retries transient failures with exponential backoff
(4 attempts, 5→10→20 s). Retries on `RemoteDisconnected`/`URLError`/timeouts/
5xx/429; fails fast on 4xx (bad URL / 404) so a genuine layout change still
surfaces immediately. Covers all three call sites (listing + per-cancer
metadata + sbatch) since they all route through `_fetch_text`.

### 2026-06-29 — In-house recurrence, full class taxonomy, daily email
**Where:** portal (`integrate_inhouse.py`, `index.html`, `.github/workflows/refresh-data.yml`).

Three fixes/features:

- **In-house recurrence (was echoing PSM).** In-house `final_enhanced.txt` has no
  precomputed `recurrence` column, so `integrate_inhouse.py` emitted `recurrence=null`
  and the explorer's recurrence cell (`index.html` ~L7625) fell back to showing the raw
  `n_psm` count. Now `integrate_inhouse.py` **derives recurrence = (#samples the peptide
  was detected in) / (cohort patient count)**, where detection samples are the keys of
  `presented_by_each_sample_hla` (fallback: the `samples` column). The detection-sample
  IDs (e.g. `D425, MED411`) line up exactly with the metadata `biology` patients, so the
  fraction is well-defined. Denominator falls back to the detection-sample universe size
  if metadata is absent. Verified on MB: values 0.25/0.5/0.75/1.0, no nulls, decoupled
  from PSM.
- **Class taxonomy completed (`rna_edit`, `circRNA`).** In-house cohorts carry two
  classes the public taxonomy lacked, so those peptides appeared in the list but had no
  class chip and weren't in any per-class tally → "class counts ≠ targets in list". Added
  `rna_edit` + `circRNA` to `CLASS_ORDER`/`CLASS_LABELS`/`CLASS_TIPS`/`CLASS_DESC`/
  `CLASS_ICONS`/`classColor` + CSS swatches. The public landing cards/body-map hide any
  class with a zero global count, so the two surface only where they have peptides.
- **Faceted class-chip counts.** The class chips above the explorer previously read the
  static **global public summary** (`summary.classes`), so for a single cohort (esp.
  in-house) the chip numbers were unrelated to the filtered list. Refactored the
  `applyFilters` predicate into reusable `compileFilters()` + `rowPasses(r, F, ignoreClass)`;
  chips now count rows in the **current filter context** ignoring the class filter itself,
  so each chip's number equals what selecting that class yields. Chips re-render at the end
  of `applyFilters`.
- **Daily email.** Added a Gmail-SMTP step to the refresh workflow that emails a
  success/failure summary to `amansharma.e44@gmail.com` on every run (see Daily auto-sync
  section for the required secrets).
- **Recurrence vs PSM filters split.** The explorer's "Min recurrence" dropdown
  previously filtered on the raw PSM count (mislabelled). It now filters on the real
  recurrence fraction (`≥10/25/50/75 %`, `STATE.rec`), and a **new "Min PSMs"** dropdown
  (`fPsm`/`STATE.minPsm`, `≥2/5/10/25/50`) handles PSM thresholds. Public recurrence is a
  0–1 fraction (verified), so the % thresholds work for both public and in-house.
- **Recurrence column = recurrence only.** The explorer's "Recurrence" cell previously
  fell back to showing the raw PSM count when recurrence was null (mixing a count into a
  %-valued column). It now shows the recurrence % or `—`; PSM lives solely in the "Min
  PSMs" filter, the drawer, and CSV export — so the two metrics never get conflated. The
  filtered-results "% recurrent" stat is likewise recurrence-only now.
- **circRNA identifier.** `integrate_inhouse.py` `_gene_from_record` now surfaces the
  back-splice coordinate (`chr:start-end`) as the identifier for `circRNA` rows (their
  source is coordinate-only), so the gene column isn't blank.

**In-house rebuild review (local, all 5 cohorts):** row counts, class tallies, and
per-field fidelity (psm/score/qval/recurrence/unique/nuorf/hlas/gene) all match the raw
`final_enhanced.txt`; **0 broken figure-asset refs**. Note **OS ships a native
`recurrence` column** (22 cols) which the fix preserves; MB/DIPG/NEPC/chordoma (20 cols)
get the computed value. `rna_edit` parses to its gene + ENSG; `circRNA` to its coordinate.

**Files:** `integrate_inhouse.py`, `index.html`, `.github/workflows/refresh-data.yml`,
`ARCHITECTURE.md`. **Commit:** _portal_ — this change.

> **Deploy note (in-house):** the recurrence + circRNA fixes change in-house output. All
> 5 cohorts' `{CODE}.js`/`{CODE}_detail.js` were **regenerated locally** with the updated
> `integrate_inhouse.py` into their `in-house/<slug>/` folders (names: `Medulloblastoma /
> Osteosarcoma / DIPG / NEPC / Chordoma (in-house)`). Aman **uploaded all 10 `.js`
> to the bucket on 2026-06-29** (`MB/OS/DIPG/NEPC/CHORDOMA` × `.js`+`_detail.js`), verified
> byte-identical to the local regen via md5. Note: DIPG has 1 patient → recurrence is 100%
> for every row; NEPC/Chordoma have 2; OS keeps its native 14-patient recurrence column.

### 2026-06-19 — Catalogue index: sharded msms + no-more-0-byte builds (agent 00062-gjj)
**Where:** chat agent (`../immunoVerse_agent`, rev `immunoverse-agent-00062-gjj`).
**Problem:** the offline catalogue builder (`build_and_upload_index.py`, run on Cloud Shell)
silently shipped 0-byte msms indexes (LUSC/STAD both parts; AML/COAD/OV/PAAD msms) — `_idx_save`
swallowed errors (`except: pass`) and `build_index` reported `msms_ok:True` from the in-memory
dict regardless, so an out-of-memory/disk build wrote nothing yet "succeeded." Separately, the
whole-file msms format produced 600–840 MB indexes (HNSC/BRCA/LIHC/GBM) that would OOM the 4 GiB
agent on `json.load`.
**Fix:** msms index is now SHARDED by peptide (`md5(pep)%64` → `msmsidx_{C}_sNN.json` + a tiny
`msmsidx_{C}.json` manifest); a dissection query loads only the manifest + the one shard.
`_idx_save` is compact and RAISES on failure; the filesystem `storage.save` writes tmp+atomic
rename (never a 0-byte file); `build_index` returns real `tpm_ok`/`msms_ok`; `dissection` reads
sharded OR legacy-inline OR falls back to direct NYU; the uploader pushes all shards (manifest
last), refuses incomplete/0-byte builds, and deletes local files after upload to spare Cloud
Shell's 5 GB disk. Deployed BEFORE re-sharding so the live agent reads both formats during the
rebuild (a 0-byte/old index just falls back to the slow direct-NYU path — no outage).
**Files:** `../immunoVerse_agent/{neoverse_catalogue.py, storage.py, build_and_upload_index.py}`.

### 2026-06-18 — Fix: in-house cohorts vanished from portal (auth-service env regression)
**Symptom:** in-house cohorts (MB/OS/DIPG/NEPC/chordoma) still listed in the admin
board but opened with "no peptides / no cancers found" — no figures rendered.
**Cause:** the auth-service deploy `00027` (admin "Back to chat" + 30-day TTL) re-ran
`deploy/gcp/deploy_auth.sh`, whose `--set-env-vars` REPLACES the whole env and defaulted
`PORTAL_PRIVATE_BACKEND` to `filesystem`. The service then read private data from an empty
ephemeral disk instead of GCS — the bytes in `gs://immunoverse-private-datasets/{folder}/{CODE}.js`
were fine the whole time. `PORTAL_LAB_EMAILS` was blanked too (admins still saw the board;
lab members didn't). The admin board kept listing cohorts because it reads Firestore,
independent of the storage backend.
**Fix:** restored live env on rev `auth-service-00028-m6f` (`PORTAL_PRIVATE_BACKEND=gcs`,
`PORTAL_LAB_EMAILS=amansharma.e44@gmail.com,gli9@nd.edu`) via `gcloud run services update`.
Hardened `deploy_auth.sh`: defaults now MATCH prod (`gcs` + the lab list), and a pre-deploy
GUARD aborts any deploy that would downgrade a live `gcs` backend to `filesystem` unless
`IV_ALLOW_INHOUSE_DOWNGRADE=1` is set.
**Files:** `../immunoVerse_agent/deploy/gcp/deploy_auth.sh`.

### 2026-06-18 — Chat MS view unified + best-PSM spectrum; admin/auth + UI fixes
**Where:** chat agent (`../immunoVerse_agent`, rev `00061-b6x`) + auth-service (`00027-ffh`).
**What:**
- **Unified `ms_spectrum`/`dissection`** into one comprehensive, ATLAS-FREE view: served/rendered
  spectrum + two-panel b/y dissection (theoretical | REAL observed from msms) + confidence line.
  Fixes a 2-peptide query failing when one peptide wasn't in the atlas, and "real vs theoretical"
  now always shown together. Multiple peptides → call once per peptide.
- **Best-PSM spectrum:** the spectrum is drawn from the SAME best PSM as the dissection (real
  matched `Masses`/`Intensities` from msms), so they agree (the fixed lab image was a different,
  weaker scan — e.g. SMHTRLHGR showed ~1 b-ion vs the best PSM's 7/8). Lab asset is only a fallback.
- **Catalogue index path:** `dissection`/`marker_filter` use a pre-built GCS index when present
  (`gs://immunoverse-chat-chat-data/catalogue/{tpmidx,msmsidx}_{CANCER}.json` → sub-second), else
  read NYU directly (low-memory; ~8s marker, ~3min dissection). Indexes are built OFFLINE
  (`build_and_upload_index.py`, run on Cloud Shell/VM) — the in-request build OOM'd (503).
- **UI:** figure Zoom is now a CENTERED modal (was a right drawer); figure cap 560→660px; figures
  show the PNG immediately and upgrade to inline-SVG (hover tooltips) lazily — faster chat open.
- **Auth-service:** admin "Back to chat" → `/chat.html` (was the landing page); chat refresh-token
  TTL 7→30 days (30-day sliding session, matching the portal).
**Files:** _agent_ `neoverse_catalogue.py`, `plotting.py`, `immunoVerse_chat_mcp.py`,
`web/chat.html`, `web/app.js`, `web/auth-header.js`, `build_and_upload_index.py`; _auth-service_
`auth/auth.py`, `static/login/admin.html`. **Commits:** _agent_ `324fc58` (+ series).

### 2026-06-18 — Chat: dissection + marker_filter plot types (molecular catalogue + MS data)
**Where this lives:** chat agent (`../immunoVerse_agent`, rev `00058-m4n`).
**Why:** turn the chat from peptide lookup toward target discovery using the NYU molecular
catalogue/MS results (full file catalogue in `NYU_IMMUNOVERSE_SHARE_CATALOGUE.md`). Exact
values only.
**What:** two new `plot_peptides` plot types (`neoverse_catalogue.py` + `plotting.py`):
- **`dissection`** (peptides=[1]+cancer_abbrev): REAL observed b/y ions for a peptide's best
  PSM from MaxQuant `msms.txt` `Matches` → two panels (theoretical | observed) + confidence
  line (sequence coverage, score, #matched). Supersedes the OCR/theoretical-only ladder.
- **`marker_filter`** (genes=[marker panel], gene=<target>, cancer_abbrev): stratify a
  cancer's tumor samples by a marker signature (z-score over `gene_tpm.txt`) and plot the
  target's expression high vs low (e.g. NE→ASCL1 LUAD: 15/15 top-ASCL1 are NE-high).
- **Data path:** hybrid + low-memory. Uses a pre-built index from GCS
  (`gs://immunoverse-chat-chat-data/catalogue/{tpmidx,msmsidx}_{CANCER}.json`) when present
  (sub-second: byte-offset Range fetch / peptide lookup); else reads NYU DIRECTLY per query
  (marker stream keeps only panel+target rows; dissection scans msms for one peptide). The
  earlier in-request full-index BUILD OOM'd the instance (503) — builds now run OFFLINE
  (`neoverse_catalogue.build_index`) and upload to GCS. Indexes for all 21 cancers being
  pre-built/uploaded.
- **Verified in prod**: LUAD dissection (b 8/10, y 4/10, 90% cov, score 143.9) + NE→ASCL1
  marker_filter (15/15) render correctly via the direct path.
**Files:** _agent repo_ `neoverse_catalogue.py` (new), `plotting.py`, `immunoVerse_chat_mcp.py`,
`NYU_IMMUNOVERSE_SHARE_CATALOGUE.md`, `MS_SPECTRUM_MATCHED_IONS_SPEC.md`. **Commits:** _agent_
`2b776a9`-ish series.

### 2026-06-18 — Chat: clarify median on expression bars + auto-show boxplot for the range; UI scroll/scrollbar
**Where this lives:** chat agent (`../immunoVerse_agent`, revs `00054-dw6` UI, `00055-7gw` expr).
**What:**
- **Expression bars = MEDIAN, clarified.** The tumor bar (`tumor_normal_specificity`,
  `gene_expression_compare`) is `median_tumor` (~5000 for PMEL); the boxplot's ~40000 is the
  top outlier sample. The atlas has NO per-sample/max-tumor column, so the chat can't print a
  max number. Added a footnote on both bar plots ("bars = median … see the per-tissue boxplot
  for the full range/outliers") and guidance: when the user asks about expression level / max /
  range, or is surprised by bar-vs-boxplot height, ALSO call `expression_boxplot` (it holds the
  real distribution) and explain median vs spread. Never prints a max TPM not in a tool result.
- **Chat UI:** `loadSession` now opens at the LAST message (jump to bottom, retries for late
  figure layout; `window.__bulkLoading` suppresses per-bubble scroll during bulk render) like
  Claude/ChatGPT; scrollbar widened 6px→14px (+ `scrollbar-width:auto`). Cache-bust
  `app.js?v=20260618a`.
**Files:** _agent repo_ `plotting.py`, `immunoVerse_chat_mcp.py`, `web/chat.html`, `web/app.js`.

### 2026-06-17 — Chat: spectrum OCR tried + reverted; theoretical ladder + colour-count coverage
**Where this lives:** chat agent (`../immunoVerse_agent`, rev `00053-bs8`).
**Why:** to show ONLY the observed b/y ions (e.g. COAD `SMHTRLHGR` has one b-ion), tried
reading them from the served spectrum PNG. **Cloud Vision OCR can't reliably read the labels**
— they carry charge states (`b6++`) / neutral losses (`+o`,`+*`) and overlap; even at 3×
upscale + document mode Vision recovered ~3 y-ions and MISSED `b6`. Greying unread ions would
falsely mark real ions absent (a false negative — worse than the honest theoretical ladder),
so OCR was reverted (and the `google-cloud-vision` dep dropped; the Vision API stays enabled
but unused).
**What now:**
- Dissection ladder stays THEORETICAL (all b/y, the clean schematic), clearly labeled, and
  carries a TRUTHFUL caption from the one reliable raster signal — `figures.spectrum_peak_counts()`
  counts annotated b/y peaks by COLOUR (no OCR): COAD `SMHTRLHGR` → 1 b / ~6 y. Caption:
  "the spectrum shows ≈N b-ion and ≈M y-ion peaks detected (count only — see the spectrum for
  which)". `ms_spectrum` also returns `detected_peaks`. No identity guessing.
- The served spectrum remains the visual truth; exact observed-marking (b6 solid, rest grey)
  still auto-activates from the matched-ion JSON export (`MS_SPECTRUM_MATCHED_IONS_SPEC.md`).
- Verified in prod: COAD `SMHTRLHGR` → `detected_peaks {b:1,y:6}`, theoretical ladder + count
  caption, no Vision.
**Files:** _agent repo_ `plotting.py`, `figures.py`, `immunoVerse_chat_mcp.py`,
`deploy/requirements.txt`. **Commit:** _agent_ (this change).

### 2026-06-17 — Chat: b/y dissection — honest theoretical now, auto-upgrades to observed
**Where this lives:** chat agent (`../immunoVerse_agent`, rev `00049-scz`).
**Why:** the dissection ladder showed ALL b/y ions, but a spectrum may detect only a few
(e.g. COAD `SMHTRLHGR` shows one b-ion) — co-showing a full ladder misrepresented coverage.
Reading observed ions from the spectrum PNG is NOT reliable (labels carry charge states
`b6++`, neutral losses `+o/+*`, and overlap heavily; a raster has no m/z calibration — a
prototype mis-assigned), so the chat must not guess.
**What:**
- Ladder KEPT (the clean residue-box schematic), but `plotting.fragment_ladder(observed=…)`:
  `observed=None` → titled **Theoretical**, captioned "all possible fragments — the spectrum
  shows which were actually detected"; `observed={(type,index)}` → marks detected ions solid,
  greys the rest, shows coverage ("1/8 b-ions, 6/8 y-ions").
- **Forward-compatible plumbing:** `figures.spectrum_matches()` / `observed_base_ions()` read a
  per-spectrum matched-ion JSON (`assets/{CODE}_spectrum_{PEP}.json` public,
  `{folder}/assets/spectrum_{PEP}.json` in-house). None today → theoretical; when those files
  land the dissection auto-upgrades to observed-marked — no code change. Format documented in
  `immunoVerse_agent/MS_SPECTRUM_MATCHED_IONS_SPEC.md` (for the spectrum pipeline / Frank).
- `ms_spectrum` serves the annotated spectrum (observed truth) + the ladder; the agent reads
  observed coverage from the spectrum (or `coverage` when matched data exists), never the
  raster. Verified in prod (COAD `SMHTRLHGR` → spectrum + theoretical-labeled ladder).
**Files:** _agent repo_ `plotting.py`, `figures.py`, `immunoVerse_chat_mcp.py`,
`MS_SPECTRUM_MATCHED_IONS_SPEC.md`. **Commit:** _agent_ `f7cddb7`.

### 2026-06-17 — Chat: m/z-align the b/y fragment ladder + coverage=confidence framing
**Where this lives:** chat agent (`../immunoVerse_agent`, rev `00047-w6c`).
**Why:** the b/y ladder was an evenly-spaced sequence schematic, so it didn't line up with
the annotated spectrum. The reference decks label each ion at its m/z, and the PRAME deck's
point is that full b/y coverage = confident ID.
**What:**
- `plotting.fragment_ladder` redrawn on the **m/z axis**: y-ions (red) up, b-ions (blue)
  down, each stem at its theoretical singly-charged monoisotopic m/z, residues along the
  axis — so it ALIGNS with the served spectrum (b7≈805, b8≈862, y2≈189 line up with the
  matching peaks). Verified in prod.
- Agent guidance: explain coverage = confidence (served spectrum shows which ions were
  OBSERVED; near-complete series = strong, gaps = partial — the PRAME caveat). The ladder
  is the full THEORETICAL set; the chat has NO raw peaks, so it must not claim observed/
  missing beyond the served image or invent coverage numbers. (No matched-peak annotation
  file ships with the assets today; marking observed-vs-missing would need that upstream.)
**Files:** _agent repo_ `plotting.py`, `immunoVerse_chat_mcp.py`. **Commit:** _agent_ `8bc98b5`.

### 2026-06-17 — Chat: evidence queries show spectrum+ladder; every figure gets explained
**Where this lives:** chat agent (`../immunoVerse_agent`, rev `00046-fmn`), agent-rules /
`plot_peptides` guidance only (no code-path change).
**What:**
- A peptide **evidence/proof/validation** query ("how do we know this peptide is real",
  "is this detection trustworthy") now returns a COMPLETE answer: **explained written
  evidence** (n_PSM, sample recurrence, HLA presentation, tumor-specificity — each with a
  one-sentence "why it's evidence") PLUS the **MS/MS spectrum + computed b/y ladder** (the
  MS/MS peptide-spectrum match IS the evidence). No fabricated peaks if no spectrum exists.
- **Rule 3b (all plot types):** never drop a figure alone — every embedded figure must be
  accompanied by a short explanation + the standout REAL numbers from NeoVerse (verbatim
  from tool output) and a one-line meaning.
- **Verified in prod:** evidence prompt → query_neoverse_router + plot_peptides(ms_spectrum),
  reply explains 112 PSMs / 19 samples / HLA-A*02:01 / TSI + embeds spectrum & ladder;
  plain "compare PMEL vs TYR" → figure + explanation citing 4933.13/38.15, 583.78/7.68.
**Files:** _agent repo_ `immunoVerse_chat_mcp.py`. **Commits:** _agent_ `ecff21b`, `34d95fa`, `1ccf887`.

### 2026-06-17 — Chat: MS/MS spectrum (served) + computed b/y fragment-ion ladder
**Where this lives:** the **chat agent** (`../immunoVerse_agent`, rev `00044-5kc`).
**Why:** users want to see a peptide's MS/MS fragmentation (the b/y "dissection" from the
PRAME / ms-spectra reference decks). The chat has NO raw MS/MS peaks (those are in the
mzML/raw files, not the atlas), so a spectrum can only be SERVED, never drawn — but the
b/y fragment m/z are pure chemistry and can be computed exactly.
**What** (two new `plot_peptides` plot types):
- **`ms_spectrum`** (one peptide): serves the lab's pre-rendered annotated spectrum —
  public `{NYU}/assets/{CODE}_spectrum_{PEP}.png`, in-house
  `gs://immunoverse-private-datasets/{folder}/assets/spectrum_{PEP}.png` (cohort-gated),
  fetched server-side & re-served via `/figure` (`figures.spectrum_url`, mirrors
  `boxplot_url`) — AND a computed b/y ladder. If no asset exists it says so and shows just
  the ladder; it never fabricates a spectrum.
- **`fragment_ladder`** (any peptide): deterministic b/y fragment-ion ladder schematic
  (b blue / N-term, y red / C-term) + theoretical singly-charged monoisotopic m/z
  (`figures.fragments` masses + `plotting.fragment_ladder`). CSV = full ion→fragment→m/z
  table; SVG = per-ion hover tooltips. **I and L are isobaric** and flagged as
  indistinguishable.
- **Verified in prod**: `fragment_ladder(SLLQHLIGL)` → b2=201.12 / y2=189.12 etc. + CSV +
  16 SVG tooltips; `ms_spectrum(SLLQHLIGL, SKCM)` served the real annotated spectrum
  (a/b/y-labeled) plus the ladder.
**Files:** _agent repo_ `plotting.py`, `figures.py`, `immunoVerse_chat_mcp.py`.
**Commit:** _agent_ `df75a81`.

### 2026-06-17 — Chat figures: cap figure card at 560px (normal in-chat size; Zoom for detail)
**Where this lives:** chat agent (`web/chat.html`, rev `00043-xcs`). The inline SVG scaled
to 100% of the chat column via its viewBox, so a normal chart filled the whole viewport.
Capped `.iv-figure` at `max-width: 560px`; img/svg fill that, aspect preserved; the Zoom
side-panel still opens figures large. **Commit:** _agent_ `5c004fa`.

### 2026-06-17 — Chat figures: GraphPad palettes + SVG hover tooltips + zoom panel + PNG/SVG/CSV downloads
**Where this lives:** the **chat agent** (`../immunoVerse_agent`, service `immunoverse-agent`,
rev `00042-9fw`), not the portal static pages. (See the entry below for the base figure tool.)
**Why:** the generated plots looked flat (default matplotlib colors) and were download-/
interaction-free. Make them publication-quality, recolorable on request, and genuinely usable.
**What:**
- **Palettes** (`plotting.py`): 9 named publication palettes — `prism` (default), `npg`,
  `lancet`, `nejm`, `jama`, `aaas`, `vibrant`, `colorblind` (Okabe-Ito), `classic` — plus a
  despined GraphPad-style look. `plot_peptides` gains `palette=` (named) and `colors=`
  (explicit hex list; for tumor-vs-normal the first = tumor, second = normal) so the agent
  recolors on request ("nature colors" → npg, "colorblind-safe" → colorblind, "dark red
  tumor / grey normal" → colors=[...]).
- **Three deliverables per figure**: PNG (always-renders markdown image) + **SVG** with
  native `<title>` **hover tooltips** (gid + XML injection) + **CSV** of the exact values
  drawn. `figures.save_figure` stores `<id>.png/.svg/.csv` under one id; `GET /figure/{key}`
  serves all three with correct media types (csv as an attachment).
- **Chat UI** (`web/chat.html` + `web/app.js`, `app.js?v=20260617a`): `enhanceChatFigures()`
  wraps each `/figure` plot in a card with **separate PNG / SVG / CSV download buttons**,
  upgrades the `<img>` to **inline SVG** so hover tooltips work (falls back to PNG; hides the
  SVG/CSV buttons for assets that have none, e.g. served boxplots), and a **Zoom** button that
  opens a **right-docked side-panel** (mirrors the 3D-viewer pattern) with mouse-wheel
  zoom-to-cursor + drag-pan on the vector SVG.
- **Verified in prod**: tool returns image_url/svg_url/csv_url + palette; `/figure/*.svg` is
  `image/svg+xml` with `<title>` tooltips; `/figure/*.csv` is `text/csv` with full-precision
  values; `palette=npg` and `colors=[...]` both recolor.
**Files:** _agent repo_ `plotting.py`, `figures.py`, `api_server.py`,
`immunoVerse_chat_mcp.py`, `web/chat.html`, `web/app.js`. **Commit:** _agent_ `21bde2e`.

### 2026-06-17 — Chat agent: server-rendered figure tool (8 plot types) + multi-gene compare
**Where this lives:** the **chat agent** (`../immunoVerse_agent`, Cloud Run service
`immunoverse-agent`), NOT the portal static pages. Logged here because the chat is
launched from the portal (`index.html` → `window.IMMUNOVERSE_AGENT_BASE`) and this is the
canonical change log. (The portal's own *drawer* figures are unrelated — see
[Figure rendering (drawer)](#figure-rendering-drawer) above.)
**Why:** the agent was fabricating "I made a graph" links and inventing example values.
Replace that with REAL figures rendered from NeoVerse table values only.
**What:**
- **`plotting.py`** (new) — pure matplotlib (Agg) renderers, one per plot type, each takes
  a DataFrame of real peptide rows and returns PNG bytes. Plot types:
  `per_sample_intensity`, `intensity_percentile`, `tumor_normal_specificity`,
  `prioritization_bubble`, `hla_coverage`, `peptide_length`, `expression_boxplot`
  (pre-rendered per-tissue tumor-vs-GTEx boxplot — **served, not drawn**), and
  `gene_expression_compare` (multi-gene tumor-vs-normal bars).
- **`figures.py`** (new) — figure store: `save_figure(png)` → same-domain
  `GET /figure/<uuid>.png` URL (https-upgraded to avoid mixed-content blocks). Public
  expression boxplots are fetched from the NYU asset share **server-side** and re-served
  via `/figure` (dodges NYU hotlink/cross-domain blank-image); in-house boxplots come from
  the private bucket, gated by the caller's cohort access.
- **`plot_peptides` tool** (`immunoVerse_chat_mcp.py`) — accepts `peptides=[...]`,
  `gene=...`, or `genes=[...]`; routes to the renderer; embeds the image URL as markdown.
- **`gene_expression_compare`** aggregates rows to the GENE level (median_tumor /
  max_median_gtex are gene-level), draws one tumor (red) + normal-max (blue) bar-pair per
  gene, is **not** row-capped, and matches **exact** gene tokens (a "TYR" request no longer
  drags in TYROBP/TYRP1). `only={requested}` keeps secondary-token matches from adding
  stray bars.
- **Verified in prod** (rev `immunoverse-agent-00041-sdt`): all 8 plot types return valid
  PNGs; PMEL-vs-TYR renders exactly two gene pairs.
**Files:** _agent repo_ `plotting.py`, `figures.py`, `immunoVerse_chat_mcp.py`,
`api_server.py`, `deploy/requirements.txt`. **Commits:** _agent_ `07d3b8b`, `f5fe84b`
(+ earlier figure-tool commits).

### 2026-06-15 — Portal in-house access = admins + board (retire the flat lab tab)
**Why:** The flat "Lab data access" list and the granular "In-house access" board were
redundant — a `yarmarkovichlab` group assigned to all 5 datasets already replicates
"whole lab sees all in-house", with per-dataset collaborators on top. Consolidate to
one place and make admins all-seeing.
**What:**
- **Admin bypass** (`portal_auth/dataset_routes.py`): `resolve_dataset_access` +
  `list_datasets` grant admins EVERY dataset regardless of visibility/lab/group. Access
  model = **admins + lab members (group) + per-dataset collaborators (emails)**. (auth-
  service rev 00026.)
- **Datasets flipped `visibility: lab → restricted`** so the board (groups + emails) is
  the SINGLE source of truth — the flat `portal_lab_allow_list` no longer silently
  grants. Safe: `yarmarkovichlab` (14 NYU + gli9) covers the lab; the only flat-list-only
  email was the admin, now covered by the bypass.
- **Removed the "Lab data access" tab** from `admin.html` (button, section, JS, init,
  switchTab). The In-house access board is the only place to manage in-house access.
  (The chat reached this state earlier — its lab tab was replaced by the board, and chat
  admins already bypass via `_request_allowed_cohorts`.)
**Files:** `admin.html`; _backend_ `portal_auth/dataset_routes.py`. **Commit:** _portal_
+ _auth-service_ — this change.

### 2026-06-15 — Exhaustive per-PNG audit: recover every renderable in-house figure
**Why:** A full audit (classify every asset → map to its peptide → is it rendered?)
found a handful of TRUE gaps: peptides showing NO figure though one exists. Causes:
multi-mapped (`not_unique`) ERV/splice/TE sources where `compute_diff_plot` bailed,
and the `intron_retention` CHM13 layout (`CHM13_G…|GENE|chr|…`) the pipeline didn't
handle. (Most "unrendered" figures are benign — secondary genes of multi-gene peptides
that already show a primary figure; the explorer has one figure slot per peptide.)
**What:** `integrate_inhouse.py` adds an **asset-anchored fallback** for non-canonical
rows when class derivation returns nothing: scan the RAW source for ERV/TE `*_dup<N>`
tokens + `chr:start-end` splice coords and attach any matching figure that ACTUALLY
exists (runs before the gene-boxplot fallback so a TE/splice peptide prefers its own
figure). intron_retention CHM13 figures derived by joining the first 7 `|`-fields with
commas. Re-audited all 5 cohorts: **0 broken links, 0 true gaps** — every peptide with
any figure renders one. Coverage up (OS 312→319 peptides-with-a-figure). Regenerated +
uploaded all 5 `.js`; verified live (MB 207, OS 319, DIPG 58, NEPC 41, chordoma 149).
**Files:** `integrate_inhouse.py`. **Commit:** _portal_ — this change.

### 2026-06-15 — Render the nuORF qualitative figure (chordoma cryptic ORFs)
**Why:** A scan of all 5 cohorts' nuORF peptides found chordoma uniquely ships a
`nuorf_qualitative_<pep>.png` figure for 33 of its cryptic ORFs — present in the
bucket but never rendered (the pipeline didn't emit it and the drawer had no slot).
(nuORF peptides are gene-less, so they have no expression boxplot — this qualitative
figure is the only extra evidence figure they get.)
**What:**
- `integrate_inhouse.py`: for `nuORF` rows, emit `extra.nuorfQual =
  nuorf_qualitative_<pep>.png` when that asset exists (guarded — only chordoma has
  them, so other cohorts are unaffected).
- `index.html` drawer: sign/resolve `nuorfQualUrl` and render a **"Cryptic ORF —
  qualitative expression"** plot-wrap section (expand + PNG-download), and include it
  in the "Download all" bundle. Regenerated + uploaded chordoma's `.js`; verified live
  (33 entries; figure serves 200).
**Files:** `index.html`, `integrate_inhouse.py`. **Commit:** _portal_ — this change.

### 2026-06-15 — Atlas table: wrap the Gene column + reset drawer scroll on open
**Why:** Peptides mapping to long multi-gene lists (histone clusters, e.g.
`H2AFX/HIST1H2AL/HIST1H2AJ/HIST1H2AB/…`) stretched the Gene column far off-screen
(cells are `white-space:nowrap`). Separately, opening a peptide drawer, scrolling
down, closing, then opening another showed the new drawer pre-scrolled to the old
position instead of its top.
**What:**
- Gene cell tagged `col-gene`; CSS gives it `min-width:170px` (so a single ENSG/ENST id
  like `ENST00000506424` never wraps — `overflow-wrap:anywhere` otherwise lets auto-
  layout collapse the column) and `max-width:270px`, and **wraps fully** (`white-space:
  normal` + `overflow-wrap:anywhere` + `word-break:break-word`) — the ENTIRE gene list
  stays visible across as many lines as needed, no truncation. Applies to every
  cancer's table (shared renderer). `<th data-col="gene">` matched.
- `openDrawer()` sets `#drawerBody.scrollTop = 0` right after the drawer opens (it's
  the only scrolling element), so each peptide opens at its header.
**Files:** `index.html`. **Commit:** _portal_ — this change.

### 2026-06-15 — Onboard DIPG, NEPC, Chordoma to the portal + robust figure attachment
**Why:** Three new in-house cohorts (DIPG, NEPC, Chordoma) were in the private bucket
(final_enhanced.txt + assets) but never processed into the explorer. Rendering them
"like MB" surfaced two figure-naming gaps that the MB-tuned `integrate_inhouse.py`
missed, risking broken/mis-attached figures.
**What:**
- `integrate_inhouse.py` hardened so EVERY shipped figure attaches to its correct
  peptide and nothing breaks: (1) **asset-existence guard** (`_guard_diff_plot`) — a
  figure ref is emitted only if that PNG exists in the cohort's `assets/` (no broken
  links); (2) gene expr-boxplots matched by **ENSG alone** via an `ENSG→asset` index,
  not reconstructed `ENSG_SYMBOL` — so multi-gene peptides (e.g. FOXP1/FOXP2/FOXP4)
  and histone symbol aliases (H2BC1 vs HIST1H2BA) still attach. Audited per cohort:
  **0 broken links**; diff-plot coverage up (DIPG 35→58, chordoma 74→114); the few
  residual unshown boxplots are peptides that already display a primary class figure
  (one figure slot per peptide, same as MB). Non-canonical source labels verified
  clean (gene/location, no `base_*`/`SRR` run-ids) via `clean_gene_inhouse`.
- Generated `<CODE>.js`/`<CODE>_detail.js` for the 3, uploaded to the bucket, and
  registered `portal_private_datasets` docs (dipg/nepc/chordoma, `visibility:lab`).
  Verified LIVE: a lab member lists all 5 cohorts; data JS + boxplot/percentile
  figures serve 200 through the access-checked proxy.
- MB + OS .js ALSO regenerated with the same hardened logic (audited 0 broken, 0 true
  gaps): MB diff-plots 206→207, **OS 268→312 (+44)** — OS's symbol-first self_gene
  layout had been missing boxplots that the ENSG-index match now recovers. Residual
  unshown boxplots in every cohort are only secondary genes of multi-gene peptides
  that already display their primary figure (one figure slot per peptide). Uploaded +
  verified live.
**Files:** `integrate_inhouse.py`. **Commit:** _portal_ — this change.

### 2026-06-14 — Granular per-dataset access board (groups + per-cohort emails)
**Why:** Some in-house cohorts have outside collaborators who should see ONE cohort,
not the whole lab (Frank's vision: e.g. Chordoma→Matija Snuderl, DIPG→Russell,
NEPC→John Maris). The flat `portal_lab_allow_list` was all-or-nothing. We add
granular, per-dataset access controlled from a new admin board — managed in the UI,
no code edits. Deliberately **separate per product**: this is the portal's board;
the immunoVerse-chat has its own independent one.
**What:**
- **Backend** (`portal_auth`): new reusable groups (`portal_access_groups/<name>` =
  `{members}`) + a `allowed_groups` list on each `portal_private_datasets` doc.
  `PortalPrivateDataset.allows_email(email, is_lab_member, user_groups)` now grants on
  allowed_emails OR a matching group OR (lab-visibility) lab membership;
  `resolve_dataset_access` + `GET /datasets` compute the caller's `user_groups`. New
  admin endpoints under `/api/portal/data/admin`: `GET access-board`, group CRUD, and
  per-dataset `datasets/{id}/{emails,groups}` add/remove (`require_portal_admin`).
  Group names validated (no reserved `__*__`/`/` Firestore ids → clean 400).
- **Frontend** (`admin.html`): new **"In-house access"** tab — a Groups manager
  (create/expand/add-member/delete) + a per-dataset board (assign group via dropdown,
  add/remove individual collaborator email, chips with × to revoke). Mirrors the chat
  board UI. Verified end-to-end against live Firestore (create→assign→read→cleanup).
**Files:** `admin.html` (board tab + JS + styles); _backend_ `portal_auth/models.py`,
`portal_auth/private_data.py`, `portal_auth/dataset_routes.py`. **Commit:** _portal_ +
_auth-service_ — this change (local, not yet deployed).

### 2026-06-11 — Fix percentile heatmap tooltip: cells are normal samples, not peptides
**Why:** Frank flagged that the interactive percentile figure's HLA×tissue heatmap
tooltip read "N peptides", but each cell value is the number of **normal samples**
(of that tissue) that carry that HLA — not a peptide count.
**What:** One-line wording fix in `_ivBuildScifiFigure`'s heatmap cell `data-tip`:
`${hla} × ${tissue} · ${v} normal sample(s) with this HLA`. Applies to every cancer
(the renderer is shared). No data/structure change.
**Files:** `index.html`. **Commit:** _portal_ — this commit.

### 2026-06-11 — Shared peptide page shows the full drawer data (not a stub)
**Why:** A peptide-scoped share rendered only the header, a pill row, the per-HLA
table and 2 figures — far less than the portal drawer shows for that peptide.
**What:** The backend `/peptide` endpoint already returns the full 19-col row + the
detail (`addq`, `intens`, `extra{diffPlot, source, mutations}`), so `share.html`'s
`renderPeptide` was expanded to match the drawer: presentation metrics (abundance,
spectral score, homogeneity, DepMap), the expression window (tumor vs normal TPM +
interpretation), source annotation for non-canonical rows (coords / transcript /
links / raw), all figures (spectrum, percentile, rank-abundance, gene boxplot,
splicing, ERV), per-HLA binding, the extended predicted-binder panel (`additional_
query`), per-sample MS intensity, HLA-Ligand-Atlas normal-tissue safety, mutations,
and cross-reference links. No backend change. Read-only and still peptide-scoped
(the token's peptide claim is enforced server-side).
**Files:** `share.html`. **Commit:** _portal_ — this commit.

### 2026-06-11 — Add osteosarcoma in-house cohort + fix non-canonical source names
**Why:** Frank's second in-house cohort (osteosarcoma, 640 peptides) is ready in GCS;
and the drawer showed the wrong "source name" for non-canonical medulloblastoma
peptides (it displayed the sample/run ID like `base_HDMB03_ERR4880042` instead of the
real gene/TE).
**What:**
- **Source-name fix (`integrate_inhouse.py`).** The public `clean_gene()` fallback
  regex grabbed the last `|`-token of the source, which in-house data fills with a
  sample/run ID (the public format has none). New class-aware `clean_gene_inhouse()`:
  `self_gene/variant/rna_edit` → the symbol (`STX2`, `GSTP1`); `splicing` → the gene
  (`HES6`, `RPP21`); `TE_chimeric` → host gene (`IDE`, `SCAP`); `ERV` → TE family
  (`MER52A`, `L1ME4a`); `nuORF` → transcript; `circRNA` → coords-only. Never returns a
  `base_*`/`add_*`/`*_ERR|SRR|DRR` token. Verified: 0 sample-name genes across MB(352)
  + OS(640). Medulloblastoma data was regenerated + re-uploaded with the fix.
- **Osteosarcoma live.** `OS.js`/`OS_detail.js` built (group Pediatric) and uploaded to
  `OS/`; Firestore `portal_private_datasets/osteosarcoma` (code `OS`, prefix `OS/`,
  **visibility lab**). Also made the metadata glob match `metadata.txt` (OS) as well as
  `MB_metadata.txt`. Smoke-tested live: a member sees MB + OS, OS data proxies, OS
  assets sign + fetch. No frontend change — `ivLoadInhouseGated` auto-discovers it; the
  banner now reads "Your lab in-house cohorts (2): Medulloblastoma, Osteosarcoma".
**Files:** `integrate_inhouse.py` (+ bucket data, Firestore). **Commit:** _portal_ — this commit.

### 2026-06-11 — Fix: in-house drawer detail (diffPlot figures, mutations, source) never loaded
**Why:** In-house peptides (e.g. medulloblastoma `SPKLGGIGF`) showed no gene-expression
boxplot, splicing/ERV differential, mutations, or source panel — even though the
assets exist in the bucket and sign + fetch fine.
**Root cause:** `loadDetail(code)` only knew the public path — it did
`loadScript('data_js/<code>_detail.js')`, which 404s for in-house cancers, then fell
back to `DETAIL_CACHE[code] = {}`. But `ivRegisterInhouse` had *already* fetched and
executed the detail JS into `window.__PD__["<code>_detail"]`; `loadDetail` just never
looked there. So `extra = {}` → no `diffPlot`, no mutations, no `source`. (The bars
that *did* show come from the row in `<code>.js`, not the detail — which is why it
looked like only the figures were broken.) Backend signing was fine all along.
**Fix:** `loadDetail` now returns `window.__PD__["<code>_detail"]` when it's already
loaded (the in-house case), before attempting the public `loadScript`. One-line-ish
change; fixes the drawer, the compare modal, and the bundle download together.
**Files:** `index.html`. **Commit:** _portal_ — see this commit.

### 2026-06-11 — Topnav never overflows: shrink search/brand + hamburger ≤1366 + first-name chip
**Why:** "Explore atlas →" kept running off-screen on laptops — 8 section links +
search + pill + account + CTA don't fit one row at ~1280–1440px. The biggest hidden
culprit was the search box: a fixed, non-shrinking `flex: 0 0 220px` that hogged
width no matter what.
**What:**
- **Search box shrinks.** `.search-wrap` → `flex: 0 1 200px; min-width: 130px;` so it
  gives up width under pressure instead of shoving the CTA off (the focus-expand
  overlay to 520px is absolutely positioned, so it's unaffected).
- **Account chip shows the first name only** (`showAccount`): `Aman` not `Aman
  Sharma`. The dropdown header keeps the full name.
- **Responsive bands.** ≤1599px: tighten gaps, hide the (admin-only) Queries pill,
  links → 12.5px, in-house pill → lock icon only. ≤1399px: drop the "Atlas" subtitle,
  compact the logo/wordmark (15px, 26px mark), links → 12px, smaller CTA/theme.
- **Hamburger at ≤1366px.** The 8 section links collapse into the `☰` dropdown (moved
  up from 960 → 1366 so all common laptop widths fold them into the menu); the search
  box, in-house pill, account chip and CTA stay in the bar — so the CTA is *always*
  visible. Search still drops to its own row ≤960px.
- **Hamburger closes on outside click / link choice / Esc** (not only when the ☰
  button is tapped again) — a document-level click handler that ignores the toggle
  button and in-menu chrome.
**Files:** `index.html`. **Commits:** _portal_ `51601c1` (chip + first bands), `38d6411`
(search shrink + compact brand + ≤1366), plus the menu-dismiss handler.

### 2026-06-10 — Fix: in-house cancer never loaded (double-base URL) + declutter topnav
**Why:** Right after go-live, a signed-in lab member saw the In-house entry but the
medulloblastoma cohort never appeared in the explorer, and the extra topnav link
pushed the "Explore atlas →" CTA off-screen.
**What:**
- **Data never loaded (root cause).** `ivLoadInhouseGated()` built the dataset
  `dataUrl`/`detailUrl` with the auth base already baked in, *then* fetched them via
  `ivAuthedFetch`, which prepends the resolved base again → `https://base` +
  `https://base/api/...` = a malformed URL → `fetch` throws → swallowed by
  `ivRegisterInhouse`'s catch → the cancer silently never registers (but the nav
  entry still shows, since reveal is unconditional). Fixed by making the data paths
  **relative** (`/api/portal/data/...`), matching the already-correct `/sign` path.
- **Topnav declutter → three discovery surfaces.** The **🔒 In-house** link had
  become a 9th item in the 8-link nav row and overflowed the "Explore atlas →" CTA.
  Final design (members-only, all toggling the same in-house-only filter, synced by
  `ivSyncInhouseUI`): a compact **🔒 In-house pill** in the topnav (outside the
  section-link row; collapses to the lock icon < 1180px so the CTA never overflows),
  the **🔒 In-house cohorts** item in the account dropdown, AND a **banner above the
  explorer** listing the cohorts by name (the unmissable primary cue, scales as OS
  etc. are added) — so an allow-listed member can't miss that the lab has private
  cancers. Broadened `.iv-user-dropdown button[role="menuitem"]` styling so the menu
  item (and the previously-unstyled Send-feedback button) render as proper rows.
**Files:** `index.html`. **Commit:** _portal_ — see this commit.

### 2026-06-10 — Private in-house datasets go LIVE: gated explorer + collaborator sharing
**Why:** Frank's in-house cohorts (medulloblastoma now, OS later) need to be hosted
privately for the lab yet be directly comparable to the 21 public cancers, and lab
members need to share a peptide or a cohort with outside collaborators.
**What:**
- **Live in-house cancer.** `medulloblastoma` (code `MB`, 352 peptides) registered
  in Firestore (`portal_private_datasets/medulloblastoma`, `visibility:lab`,
  `storage_prefix:medulloblastoma/`) and served from the private bucket. Folded into
  the main explorer for members only; badged **🔒 In-house**, with a topnav filter,
  search/compare/bundle parity, and never lock-gated. Non-members see nothing.
- **Cross-browser figures.** Images load via short-lived V4 **signed URLs**
  (`POST /datasets/{id}/sign`), not cookie-proxied — so Safari/Firefox ITP can't
  block them. Fixed a signer bug where the storage-scoped token was rejected by IAM
  `signBlob` (`ACCESS_TOKEN_SCOPE_INSUFFICIENT`); now mints a cloud-platform-scoped
  token for signing. Verified end-to-end with a live smoke test before shipping.
- **Sharing.** A member shares a **peptide** or a **whole cohort** from the drawer
  (**Share** button) → link `/share.html?s={id}` + a retrievable password. The
  read-only `share.html` gates on the password and renders ONLY the shared content;
  a peptide share is enforced server-side (`GET /datasets/{id}/peptide`) so the rest
  of the cohort is never exposed. Members see/copy their passwords and **revoke** any
  share from the new **"Shared links"** card in `account.html`.
**Files:** `index.html` (in-house registry/gating/badges/filter, signed-URL figures,
Share dialog), `account.html` ("Shared links" card), `share.html` (new read-only
landing page), `admin.html` ("Lab data access" tab), `integrate_inhouse.py` (new
transform); backend (sibling `immunoVerse_agent`): `portal_auth/dataset_routes.py`,
`models.py`, `private_data.py` (commit `c845bc7`). Go-live ops: bucket IAM
(`objectViewer` + `serviceAccountTokenCreator` on the SA), `iamcredentials` API,
`PORTAL_PRIVATE_BACKEND=gcs` + `PORTAL_LAB_EMAILS`, auth-service revision
`auth-service-00022+`. **Commit:** _portal_ — see this commit.

### 2026-06-08 — Require affiliation + a justification for review-needed sign-ups; show it in admin
**Why:** Pending users (esp. academics with unrecognized domains, who went through
the "Academics" tab) arrived with no message and often no affiliation, so admins had
nothing to review. Keep that context — and keep it visible after approval.
**What:**
- `login.html`: required fields now carry a red `*`. New `syncRegisterRequirements()`
  + `isReviewNeeded()` centralize which fields are shown/required. On the Academics
  tab, an **unrecognized email domain** (account will be pending) now reveals +
  requires the **affiliation** and a **≥80-char reason**; recognized academics stay
  frictionless. `handleRegister` validates this and sends `reason` to `/register`.
- `admin.html`: the Users table shows the user's reason inline under their
  name/email (`reason-cell`), so the "why" is visible for every user, even after
  they're activated. (Approved access requests already persist under the Access-
  requests "Approved" filter.)
- Backend (sibling `portal_auth`, LOCAL/unpushed): `PortalUser.reason`,
  `PortalRegisterRequest`/`PortalUserOut.reason`, and `routes.register` enforces
  affiliation + ≥80-char reason whenever the account will be pending. See that
  repo's `CHANGELOG.md`. Server-side enforcement goes live on the next auth deploy.
**Files:** `login.html`, `admin.html`, `ARCHITECTURE.md`. **Commit:** (pending —
batches with the auth-backend deploy; client-side validation works immediately).

### 2026-06-08 — Turn on cancer locking (NBL free), contextual gate, resume-after-login
**Why:** Lock the 20 non-NBL cancers behind sign-in, but make it feel non-spammy.
The on-load welcome interstitial annoyed visitors; instead the sign-in prompt
should appear only when someone actually reaches for locked data — and after they
sign in they should land back where they were, not on their account page.
**What (`index.html`):**
- `IV_GATING_ENABLED = true` (was `false`) → signed-out visitors get NBL only;
  `loadAll()` still fetches only unlocked cancers so locked data never hits the
  client. `IV_GATING_ENABLED = false` remains the one-line kill switch.
- `IV_WELCOME_MODAL_ENABLED = false` (was `true`) → no on-load auto-popup; the
  same modal is now used only on demand by the contextual gate.
- **Resume-after-login:** new `gateReturnUrl({cancer,pep,gene,hla,cls,compare})`
  builds an `index.html#explorer?…` deep link; `openAuthGate(intended)` stashes it
  in `window.__IV_GATE_RETURN`; the gate modal's Log in / Create links + the
  remembered-account button are refreshed on every open so `login.html?return=…`
  lands the user exactly where they were headed (`login.html` already honored
  `return`, defaulting to `account.html`).
- Call sites now pass the intended target: `selectCancer`, the `fCancer` change
  handler, the downloads grid, and global-search peptide/cancer hits. Gene/HLA/
  class search hits gate only when `applyFilters()` (now returns its filtered row
  count) yields 0 for an anon — i.e. the match lives only in locked cancers. Bare
  `openAuthGate()` (deep-link/compare/popstate) still defaults to the current URL.
**Files:** `index.html`, `ARCHITECTURE.md`. **Note:** `/reviewers/` mirror stays
ungated (`IV_BYPASS_LOCK`). Not yet committed/pushed.

### 2026-06-03 — Freeze /reviewers/ + keep the Welcome popup as a soft sign-up nudge
**Why:** (1) `/reviewers/` must stay independent + login-free for paper reviewers,
unaffected by main-site changes. (2) Cancers stay unlocked, but we still want the
Welcome popup as a gentle "create an account" reminder.
**What:**
- **Reviewers frozen:** reverted `reviewers/index.html` + `reviewers/chatbot/` to
  pristine (zero gating/auth code), set `sync_reviewers.py` `COPY_INDEX = False`
  and dropped `chatbot/` from `MIRRORS`. Only data (`data_js/`, `data/`,
  `pancancer_image.png`) is still mirrored, so reviewers stay data-current with no
  UI changes leaking in.
- **Welcome modal decoupled from gating:** new `window.IV_WELCOME_MODAL_ENABLED =
  true` (separate from `IV_GATING_ENABLED = false`). `maybeShowWelcomeBack()` now
  keys off the modal flag, so the dismissible popup shows as a sign-up nudge while
  all cancers remain open. First-timer subtitle reworded to benefits-based copy
  (no "to explore", since nothing is locked).
**Files touched:** `index.html`, `sync_reviewers.py`, `reviewers/index.html` +
`reviewers/chatbot/chatbot.js` (reverted), `ARCHITECTURE.md`. Commit SHA: _pending_.

### 2026-06-03 — Disable cancer locking behind a feature flag (keep the code, don't gate the public)
**Why:** Decision to NOT lock cancers publicly until the login system is hardened
— a single auth hiccup with gating on would lock everyone out of 20/21 cancers.
**What:** Added `window.IV_GATING_ENABLED = false` in `index.html`. While false:
`isLocked()` always returns false (all 21 cancers open, full explorer loads for
everyone), the homepage Welcome/sign-in modal does NOT auto-show, and
`ivApplyLockState()` no-ops. The public site behaves exactly as before gating. All
the locking + modal code stays in place — re-enabling is a one-line flip to
`true`. Everything else from today's work stays live (hero count fix, admin-only
Queries pill, persistent localStorage sessions + refresh-on-401, the auth endpoint
fallback chain run.app→…→Deno). `window.ivOpenAuthGate()` still works on demand.
**Files touched:** `index.html` (+ regenerated `reviewers/index.html`),
`ARCHITECTURE.md`. Commit SHA: _pending_.

### 2026-06-03 — Auth endpoint fallback chain (Cloud Run run.app primary — fixes NYU login, no DNS needed)
**Update:** the primary base is the auth service's own
`https://auth-service-739605637035.us-central1.run.app` Cloud Run URL. Verified on
NYU WiFi it returns 401 (reachable) while `immunoverse-chat.com` is sinkholed — so
`run.app` (and `deno.net`) are NOT blocked; only `immunoverse-chat.com` is. This
needs **no custom domain, no DNS, no redeploy** — it works the moment the frontend
is published. `auth.immuno-verse.com` (needs a DNS record from the domain owner)
stays in the chain as an optional nicer same-site host; `auth.immunoverse-chat.com`
is the legacy last resort. CORS already allows the `immuno-verse.com` origin
regardless of which auth host serves, and cross-site cookies (SameSite=none) +
the localStorage bearer token authenticate across hosts. Also added a **4th-tier
Deno Deploy reverse proxy** (`https://immunoverse-auth.amans44.deno.net`) as a
guaranteed-reachable backstop; its source is version-controlled at
`deno-auth-proxy/main.ts` (deploy via `deno-auth-proxy/README.md`). Requires a
one-time `deployctl deploy --project=immunoverse-auth` to go live; until then the
4th entry is just a dead probe that's never reached in practice.


**Why:** NYU's network (Palo Alto firewall, DNS Security) **DNS-sinkholes
`immunoverse-chat.com`** — confirmed: on NYU WiFi all `*.immunoverse-chat.com`
names resolve to `sinkhole.paloaltonetworks.com`, while Google `8.8.8.8` returns
the real `ghs.googlehosted.com` (Cloud Run) and a direct-IP HTTPS request to the
service succeeds. So the service is fine; the *domain* is blocked on NYU's
network. Since the lab is at NYU and the portal's login + locking depend on
`auth.immunoverse-chat.com`, sign-in is broken on NYU WiFi. Fix: serve auth from
the portal's own (un-sinkholed) domain, with the chat domain as a fallback —
same idea as the `IMG_PROXIES` Deno→Cloudflare chain, applied to auth.
**What:**
- Every auth-calling page (`index.html`, `login.html`, `account.html`,
  `admin.html`, `reset.html`) now resolves an ordered `IV_AUTH_BASES`
  (`auth.immuno-verse.com` → `auth.immunoverse-chat.com`) and routes all auth
  requests through `ivAuthFetch(path, opts)`, which tries each base, falls through
  on network/DNS failure (not on HTTP status), and caches the winning base in
  `sessionStorage.iv_auth_base`. Replaced all `fetch(AUTH + …)` call sites.
- The localhost `?authbase=` dev override still wins (collapses the chain to one
  base). Order is overridable via `window.IMMUNOVERSE_AUTH_BASES`.
- Backend `deploy/gcp/deploy_auth.sh` (sibling repo): added
  `https://www.immuno-verse.com` to CORS and documented the
  `auth.immuno-verse.com` domain-mapping step. Cookies stay host-only
  (`PORTAL_AUTH_COOKIE_DOMAIN` unset) so both auth hosts work; bearer token covers
  the fallback path.
- Re-ran `sync_reviewers.py`.
**Manual infra still required (one-time):** `gcloud beta run domain-mappings
create --service=auth-service --domain=auth.immuno-verse.com --region=us-central1`,
then add the printed `CNAME auth → ghs.googlehosted.com` at the immuno-verse.com
DNS registrar. Until that's live the primary base fast-fails and the chat-domain
fallback is used (unchanged behaviour off-NYU).
**Files touched:** `index.html`, `login.html`, `account.html`, `admin.html`,
`reset.html` (+ regenerated `reviewers/index.html`),
`immunoVerse_agent/deploy/gcp/deploy_auth.sh`, `ARCHITECTURE.md`.
Commit SHA: _pending_.

### 2026-06-03 — Lock 20 of 21 cancers behind sign-in (NBL free) + first-time-visitor gate modal
**Why:** Make the atlas account-gated: anonymous visitors get a free taste (NBL)
and must sign in / create an account to reach the other 20 cancers. Pair it with a
sign-in gate modal that also greets brand-new visitors.
**What:**
- **Locking (`index.html`):** `ANON_UNLOCKED = {'NBL'}`, `isLocked(code)`,
  `__IV_SIGNED_IN` (optimistic from token, corrected by `/auth/me` via
  `ivSyncSignedIn` → `window.ivApplyLockState`). Gated every access path:
  grid tiles (🔒 badge + `ctile-locked`), `selectCancer`, the cancer `<select>`
  (disabled options), downloads grid (→ gate), body-map pins, global-search
  peptide/cancer hits, and the three URL deep-link loaders (single drawer, compare,
  popstate). `loadAll()` only fetches unlocked cancers, so locked data never hits
  the client. New `openAuthGate()` routes locked clicks to `window.ivOpenAuthGate`.
- **First-time-visitor modal:** the welcome modal now has two faces via
  `ivFillAuthModal()` — "Welcome back" (+ account card) when a remembered account
  exists, else "Welcome to ImmunoVerse" (+ Log in / Create). `ivOpenAuthGate()`
  (exposed on `window`) opens it on demand for locked clicks, ignoring the
  per-tab dismissed flag; auto-greeting still fires on load and is dismissible.
- **Reviewers stay open:** `IV_BYPASS_LOCK` (`/reviewers/` path) disables all
  gating + the auto modal, so the regenerated `reviewers/index.html` mirror is
  fully browsable without an account (its documented purpose). `demo/index.html`
  keeps its own separate static 3-cancer gating — untouched.
- Re-ran `sync_reviewers.py`.
**Files touched:** `index.html` (+ regenerated `reviewers/index.html`),
`ARCHITECTURE.md`. Commit SHA: _pending_.

### 2026-06-03 — Persistent "stay signed in" sessions + ChatGPT-style "Welcome back" modal
**Why:** (1) Sign-in didn't persist — the token lived in `sessionStorage`, so it
died on tab close and wasn't shared across tabs; a fresh tab always looked logged
out. We want Netflix/ChatGPT-style "stay signed in until you sign out." (2) Add a
"Welcome back" account picker on the homepage for returning, signed-out visitors
(ref: `references/create account .png`). Context: most cancers are being locked,
so we want a smooth re-entry path.
**What:**
- **Backend (`immunoVerse_agent/portal_auth/auth.py`):** `REFRESH_TOKEN_TTL_DAYS`
  7 → **30**. `/refresh` already rotates + re-issues the refresh token, so this is
  a **30-day sliding** window (resets on each use). ⚠️ **Needs a Cloud Run
  redeploy of the auth service** to take effect.
- **Token persistence (frontend):** moved `iv_portal_access` + new
  `iv_portal_refresh` from `sessionStorage` → **`localStorage`** in `login.html`,
  `account.html`, `admin.html`, `index.html` (shared across tabs, survives
  restart). httpOnly cookies remain the primary credential; localStorage is the
  cross-site (Safari ITP) bearer fallback.
- **Refresh-on-401:** `index.html` (`ivResolveSession`/`ivTryRefresh`),
  `account.html` + `admin.html` (`boot()`), and `login.html` (`checkSession`)
  now silently `/refresh` once before treating a 401 as signed-out / before
  showing the login form. New `window.ivAuthSession` helper on the homepage.
- **"Welcome back" modal:** new `#ivWbBackdrop` modal + CSS in `index.html`;
  `maybeShowWelcomeBack()` shows it for signed-out visitors with a remembered
  account (`iv_portal_last_account`, written on every sign-in). Dismissible;
  per-tab `iv_wb_dismissed` guard. `login.html` gained `?email=` prefill +
  `#create` deep-link.
- **Sign-out** everywhere now clears both tokens (`ivClearTokens`) but keeps the
  remembered account so the modal can greet the user next time.
- `demo/index.html` has no auth layer → unchanged. Re-ran `sync_reviewers.py` so
  `reviewers/index.html` picks up all of the above.
**Files touched:** `index.html`, `login.html`, `account.html`, `admin.html`
(+ regenerated `reviewers/index.html`), `immunoVerse_agent/portal_auth/auth.py`,
`ARCHITECTURE.md`. Commit SHA: _pending_.

### 2026-06-03 — Gate the live "Queries" pill to signed-in admins only
**Why:** The topnav "Queries" counter was visible to every visitor. We want the
live query/visit count to be an internal metric, shown only to admins after
sign-in — not exposed to the public.
**What:**
- The `#liveStat` pill now carries inline `style="display:none"` and is revealed
  only when the auth bootstrap detects a signed-in user with `role === 'admin'`.
- New helper `setQueriesPillVisible(user)` in the topnav auth IIFE: called from
  `showAccount(user)` (reveals for admins, hides for non-admins) and `showSignIn()`
  (always hides). It clears the inline `display` for admins rather than setting a
  fixed value, so the existing `@media (max-width:560px)` hide rule still applies.
- Query *counting* is unchanged: the GoatCounter fetch and the fire-and-forget
  Worker `/increment` still run for all visitors — only the on-screen display is
  gated.
- `demo/index.html` has no Queries pill, so it needed no change.
- Re-ran `sync_reviewers.py` so `reviewers/index.html` picks up the gated pill.
**Files touched:** `index.html` (+ regenerated `reviewers/index.html`),
`ARCHITECTURE.md`. Commit SHA: _pending_.

### 2026-06-03 — Fix bogus "340,000+" hero stat on the cancers grid
**Why:** The "All 21 cancers" section heading read `21 cancers · 340,000+ ranked
candidate targets`. That number was never computed from the data — it's a leftover
placeholder traceable to the old Google Stitch login mockup
(`login-stitch/v0/code.html`, "over 340,000 unique cancer-specific peptides" /
`340,291`). The manuscript (`cancer_discovery/.../nature_cancer_submission_*.docx`)
never claims 340,000 (its headline is 16,687 tumor-specific pHLAs). The portal's
actual atlas holds **26,603** targets across the 21 cancers — confirmed three ways:
sum of the per-tile `count` fields in `data/*.json`, the row count in
`data_js/_search_index.js` (26,603 rows), and the sum of the visible tile numbers.
The heading sits directly above the explorer it describes ("Click a tile to filter
the explorer"), so it now matches the data exactly.
**What:**
- Changed the hero `<h2>` to `21 cancers · 26,603 ranked candidate targets` in the
  root `index.html` and the hand-maintained `demo/index.html`.
- Changed the same string in the chatbot help text (`chatbot/chatbot.js`,
  `#cancers` line).
- Re-ran `sync_reviewers.py` (propagates root `index.html` + `chatbot/` to
  `reviewers/`) and `build_demo.py` (propagates root `chatbot/` to `demo/chatbot/`),
  so all 6 served copies now read 26,603.
- Note: the stale `340,291` figure still lives in the archived, non-served
  `login-stitch/v0/code.html` mockup and was intentionally left untouched.
**Files touched:** `index.html`, `demo/index.html`, `chatbot/chatbot.js`
(+ regenerated `reviewers/index.html`, `reviewers/chatbot/chatbot.js`,
`demo/chatbot/chatbot.js`). Commit SHA: _pending_.

### 2026-05-29 — Portal auth fixes: forgot-password, set-password-after-approval, admin soft-delete
**Why:** Three reported gaps. (1) Approved individual users had no way to set a
password — approval minted a one-time password returned only in the admin API
response, never delivered, with no set-password page. (2) Admins could only
suspend, never delete a user. (3) No "forgot password" anywhere on the portal.
**What:**
- **Backend (`immunoVerse_agent/portal_auth/`):**
  - New `PortalPasswordResetToken` model (`portal_password_reset_tokens`,
    `purpose` = `reset` | `setup`) and `PortalDeletedUser` archive model
    (`portal_deleted_users`).
  - New endpoints `POST /api/portal/auth/reset-password` and
    `/reset-password/confirm`. Confirm sets the password, activates a pending
    account, revokes all sessions, consumes the token.
  - `approve_request` now also issues a `setup` token + emails a set-password
    link and returns `set_password_url` + `email_sent` alongside the existing
    OTP fallback ("Both" behaviour).
  - New `DELETE /api/portal/admin/users/{id}` (soft-delete: archive user +
    subcollections to `portal_deleted_users`, free the email) and `GET
    /api/portal/admin/deleted-users`. `list_users` flags `previously_deleted`.
  - New provider-agnostic `portal_auth/email.py` (`send_portal_password_email`),
    console fallback when no mail provider is set; from `noreply@immuno-verse.com`.
- **Frontend (this repo):**
  - New `reset.html` (request-reset form when no `?token`, set-password form when
    a token is present).
  - `login.html` — added a "Forgot password?" link to the sign-in form.
  - `admin.html` — added a **Delete** button on non-admin user rows (confirm +
    optional reason) and a "↺ returning" badge for `previously_deleted` users.
  - All four auth pages gained a localhost-only `?authbase=` dev override.
**Verified:** offline test against the in-memory Firestore mock — all flows pass
(approve→set-password→login, forgot-password→login, delete→archive→re-register→
flag, admin self-delete blocked). Browser/live test pending.
**Email caveat:** prod `auth-service` has no mail provider yet, so reset/approval
links are delivered via the admin-shown link + one-time password until
Resend/SendGrid + `immuno-verse.com` DNS are set up.
**Files:** `reset.html`, `login.html`, `admin.html`, `account.html`,
`ARCHITECTURE.md` (portal); `portal_auth/models.py`, `schemas.py`, `routes.py`,
`admin_routes.py`, `email.py` (agent repo).
**Commit:** (pending).

### 2026-05-29 — Make deep-linked drawer / comparison URLs shareable (sync URL on skipUrl path)
**Why:** When the user clicked "Open →" on a saved peptide (or visited a peptide from "Recently viewed", or shared a `&open=PEPTIDE` URL with a colleague), the drawer opened correctly but the URL stayed as `#explorer?cancer=NBL` — the `&open=PEPTIDE` part was missing. Same for saved comparisons: clicking Open rebuilt the COMPARE set and showed the modal, but `compare=…` was gone from the URL. Result: users couldn't copy + share the URL of the thing they were looking at.
**Root cause (drawer):** `openDrawer(row, { skipUrl: true })` from the deep-link handler set `DRAWER_URL` but skipped *both* `history.pushState` AND `pushUrlState()`. The `pushState` skip was intentional (no duplicate back-button entry), but skipping `pushUrlState` meant the URL params never got re-synced after `applyFilters` stripped them earlier in `loadAll`.
**Root cause (comparison):** `pushUrlState` had no concept of the comparison modal state, so even when the modal was open the URL never encoded the active `pep::code` set.
**What:**
1. **`openDrawer` skipUrl branch** now also calls `pushUrlState()` — this uses `replaceState`, so no extra history entry, just URL-param sync. Deep-linked drawers (saved peptides, recent peptides, shared URLs) now produce `?cancer=NBL&open=QYNPIRTTF`.
2. **New `COMPARE_URL` global** mirrors `DRAWER_URL` semantics: holds the active `[pep::code, …]` array when the comparison modal is open, `null` otherwise.
3. **`pushUrlState` emits `compare=`** when `COMPARE_URL` is set with ≥2 keys.
4. **`openCompareModal`** assigns `COMPARE_URL` from the active `COMPARE` set and calls `pushUrlState()` right after rendering. **`closeCompareModal`** clears it and re-syncs.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-29 — Saved comparisons (third saved-search bucket)
**Why:** Aman asked to bring the "Saved comparisons" item from the marketing copy into reality, alongside the already-shipping Saved peptides and Saved filter searches. Frank specifically asked about it.
**What:**
- **Compare modal** gets a new `★ Save this comparison` button in the top-right next to the close `×`. `handleSaveComparison()` prompts for label + optional remark, then POSTs to `/api/portal/saved_searches` with `params: { compare_keys: "PEP1::CODE1,PEP2::CODE2,…", _remark? }`.
- **Backend: no changes.** Same `saved_searches` collection, just a new shape of `params`.
- **`account.html`** splits saved entries into THREE priority-ordered buckets:
  - comparison (has `compare_keys`) — new `★ Saved comparisons` card above the existing two
  - peptide (has `pep` and not `compare_keys`)
  - filter search (neither)
  `renderParamChips` gets a special case for comparisons: shows `N pep × M cancer` + (if one peptide) `pep=…`, rather than dumping the raw key list.
- **`buildExplorerUrl`** emits `compare=` for entries that carry `compare_keys`. Result URL: `#explorer?compare=PEP1::CODE1,PEP2::CODE2,…`.
- **Deep-link**: `loadAll`'s wrapper in `index.html` captures `compare` alongside `open`/`cancer` before `applyFilters` strips it; after the original `loadAll` returns, parses the keys, repopulates the `COMPARE` set, lazy-loads each involved cancer, calls `renderCompareBar()`, opens the modal.
- **Remark editing** works for free — `editSavedRemark` operates on the whole `saved_searches` collection regardless of which bucket it ended up in.
**Files:** `index.html`, `account.html`.
**Commit:** (this commit).

### 2026-05-28 — Fix `tissues.map(t => t.cmt)` → `t.name` (latent bug surfaced by the dual-axes fix)
**Why:** After the dual-axes extractor landed, even peptides that used to work (QYNPIRTTF) showed "undefined" instead of tissue names on the X-axis. Latent bug in the return statement: `tissues` were already mapped to `{ name, x }` objects further up, but the return read `t.cmt` — undefined for every tissue. The old single-axes code happened to plumb `cmt`-shaped objects through some paths so the bug was hidden; the new clean split surfaced it.
**What:** Changed `tissues: tissues.map(t => t.cmt)` → `tissues: tissues.map(t => t.name)`. Single-character fix. HLAs were already returned correctly via `h.name`.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Extract heatmap HLAs and tissues from independent axes (architecture fix)
**Why:** After the previous legend-union fix, NBL/`RYYSALRHY` showed all 4 HLA rows in the heatmap but the X-axis tissue names disappeared. Root cause: matplotlib splits the percentile figure across multiple `<g id="axes_N">` subplots that share an X-axis — the HEATMAP subplot (`axes_3`) carries the HLA y-tick labels, the PER-TISSUE SCATTER subplot below it (`axes_2`) carries the tissue x-tick labels. The old extractor picked ONE axes by score (#HLAs × #tissues). For RYYSALRHY that was `axes_2` (1×30 = 30 vs `axes_3`'s 4×0 = 0), so HLAs only came from `axes_2` and the heatmap rendered with the wrong row count.
**What:** Replaced the single "best axes" choice with **two independent picks**:
  - `hlaAxesTx` = axes with the most HLA-pattern tick labels (the real heatmap).
  - `tissueAxesTx` = axes with the most tissue-shape tick labels (the per-tissue scatter).
HLAs + their Y positions come from `hlaAxesTx`; tissues + their X positions come from `tissueAxesTx`. Cell-value integer texts are pooled from both. This matches matplotlib's actual subplot architecture instead of assuming everything lives in one axes group.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Scifi heatmap rows reflect the full legend (predicted + observed HLAs)
**Why:** User reported peptides like NBL/`RYYSALRHY` rendered with 4 HLA chips in the legend but only 1 HLA row in the heatmap below. Cause: the matplotlib heatmap axes only contains HLA-rows that have actual MS *detection* data — the other 3 HLAs in the legend are predicted binders without data, so matplotlib doesn't draw rows for them. Visually inconsistent with the legend chip count.
**What:** `_ivExtractMplHeatmap` now collects HLAs from **both** sources: the heatmap axes (data-rows, with real Y positions) AND the legend group (single-allele or semicolon-joined). Legend-only HLAs are appended with `y: Infinity` so the matrix-cell snap-to-nearest-row logic never assigns data cells to them — they render as empty rows with the row label visible. Result: every HLA in the legend gets a row in the heatmap, even if it has no detection cells.
**Trade-off recorded:** the heatmap now visually includes "candidate" HLAs without data. A reader could interpret this as "tested but no detection" when it's actually "predicted binder, MS may or may not have tested it." If that becomes a documentation problem, swap empty rows for a faint "no data" pattern instead of plain empty.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Scifi-figure legend accepts single-allele category labels
**Why:** After the previous fix landed, peptides like NBL/`RPAPPGAWV` and NBL/`IVLTNLPNR` rendered their interactive figure WITH dots but WITHOUT legend chips — console showed "no legends extracted". Root cause: the legend-collection filter in `_ivExtractMplScatter` required `;` in the comment (`!/[;]/.test(cmt)`), which meant only semicolon-separated multi-allele category labels (`A*24:02;B*18:01`) made the cut. Single-allele labels (`B*15:01`, `A*23:01`, etc.) got dropped, leaving `categories` empty even though the legend group clearly contained valid HLA entries.
**What:** Replaced the semicolon test with a new `HLA_CAT_RX = /^[A-DG]\*\d{2}:\d{2}/` (no `$` anchor, so it still passes for semicolon-joined sets — the regex just checks the comment *starts* with an HLA token). Multi-allele peptides keep working; single-allele peptides now produce legend chips too. `_ivHlaCategoryColor`'s `split(';')` is already safe for single-token labels (`'B*15:01'.split(';')` → `['B*15:01']`).
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Scifi-figure extractors handle low-HLA + non-1.0 Y-axis peptides
**Why:** Users found a string of NBL peptides whose drawer fell through to the static themed-matplotlib rendering instead of the interactive scifi composition (RYLPSSVFL, RYYSALRHY, ETASNEVVY, KVYADTGLY, WASLPGPSM, and "many more"). Two independent extractor bailouts were at fault:
1. `_ivExtractMplHeatmap` hard-bailed when `hlas.length < 2` or `tissues.length < 5`. Single-HLA peptides like RYLPSSVFL (only `A*24:02`) were filtered out.
2. `_ivExtractMplScatter` required *both* `0.0` AND `1.0` Y-axis tick labels to back-compute percentile. Peptides whose data never reaches 1.0 get matplotlib Y-axes capped at lower values (RYYSALRHY's tops out at 0.7), so the 1.0 tick is absent and the function returned null.
**What:**
1. **Heatmap:** dropped thresholds to `hlas.length < 1` and `tissues.length < 1` — single-row/column heatmaps still render meaningfully.
2. **Scatter:** replaced the hardcoded `(0,1)` tick check with "pick whichever numeric ticks are actually present, sort, use min & max". The pct calculation became a generalized linear interpolation `vMin + (vMax - vMin) * (yPxMin - yPx) / (yPxMin - yPxMax)` so peptides with truncated Y-axes still produce correctly-scaled percentile values.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Invalidate stale SVG-exists localStorage cache
**Why:** User reported only one NBL peptide (`QYNPIRTTF`) was rendering the interactive SVG upgrade — the rest were just showing the static `<img>` (which looks similar but lacks hover tooltips, color-filter chips, zoom). Root cause: `fetchSvgIfExists` writes a `localStorage` entry keyed `svgexist:<url>` storing `exists: false` (with 12 h TTL) when a proxy fetch fails. While the proxy was broken earlier, many peptide-percentile URLs got cached as `exists: false`. The proxy works now, but those entries are still in localStorage and short-circuit the upgrade for 12 h.
**What:**
- Bumped the cache-key prefix from `svgexist:` to `svgexist:v2:` so every stale entry becomes invisible to the new code; next drawer-open triggers a fresh probe via `_proxiedFetch`. Any peptide whose SVG is actually available will now get the interactive upgrade.
- Reduced `SVG_EXISTS_TTL` from 12 h → 1 h so any future proxy hiccup self-heals within an hour instead of staying broken for half a day.
**Convention:** future proxy or NYU asset-tree changes that might affect SVG-existence verdicts should bump the cache key suffix (`v2` → `v3`, etc.) so users don't have to wait out the TTL.
**Files:** `index.html`.
**Commit:** (this commit).

### 2026-05-28 — Editable remarks on saved peptides and saved filter searches
**Why:** Aman wanted users to be able to edit the remark on any saved item from the account page (not just at creation time), so they can refine their notes later.
**What:**
- `account.html` `renderSavedCard()` now renders the existing remark with `data-edit-remark="<id>"` (click to edit) and, for cards without a remark, renders a dashed "+ Add remark" button with the same data-attribute.
- New `editSavedRemark(id, reload)` helper: prompts for the new remark (pre-filled with the current value), then DELETEs the existing `saved_searches` entry and POSTs a fresh one with the same `label` + `params` but updated `_remark`. Backend doesn't expose PATCH/PUT, so delete+recreate is the workaround. Side effect: `created_at` resets, but for this UX that's fine.
- New module-level `SAVED_ITEMS_BY_ID` cache so the edit handler can recover the original label + params without an extra round-trip.
- `wireSavedCardClicks()` also wires `[data-edit-remark]` clicks and stops them propagating to the card's "Open" navigation.
- New `.search-card-add-remark` button style (dashed border, primary tint on hover) and a `cursor: text` + hover state on `.search-card-remark`.
**Files:** `account.html`.
**Commit:** (pending — will batch with the next push).

### 2026-05-28 — Deep-link fix + Saved peptides section + responsive topnav
**Why:** Three user-reported issues hit in one pass.
1. **Deep-link `#explorer?cancer=X&open=PEPTIDE` was opening the cancer view but never the peptide drawer.** Root cause: `loadAll` called `applyFilters()` which is hooked to call `pushUrlState()`, and `pushUrlState` rebuilds the URL from `STATE` + `DRAWER_URL` — DRAWER_URL was null at that point, so `open=` was stripped before the wrapper at the end of `loadAll` could read it. The "Open" link in account.html for both saved searches and recently-viewed history was therefore broken.
2. **Bookmarked peptides landed in "Recently viewed", not a "Saved peptides" section.** The bookmark button POSTed to `/api/portal/history` — same endpoint as auto-history — so all it really did was refresh the timestamp. There was no separate Saved peptides UI.
3. **Topnav overflowed on 960–1280 px laptops/tablets.** Search bar, queries pill, theme toggle, sign-in chip, and CTA all competed for the same row and the right-most items got pushed off-screen.

**What:**
1. **Deep-link** (`index.html` near line 8170): capture `cancer` and `open` from `location.hash` into local vars *before* `_origLoadAll` runs, then use the captured values afterward. Single-file, ~10-line change.
2. **Saved peptides:**
   - Bookmark button (`index.html` near line 8542) now POSTs to `/api/portal/saved_searches` with `params: { cancer, pep, open, gene?, _remark? }` and a user-supplied label + optional remark. Prompts for both on click.
   - "Save this search" button also now prompts for an optional remark and stores it as `params._remark`.
   - `account.html` adds a new `<div id="savedPeptides">` card above the existing `<div id="savedSearches">` card. `loadSaved()` fetches once from `/api/portal/saved_searches`, splits results by `s.params.pep` presence into peptide-grid vs filter-grid, renders both with the new `renderSavedCard()` helper.
   - Each card surfaces `params._remark` (when present) inside a `.search-card-remark` block (📝 prefix, primary-tinted left border).
   - `renderParamChips` skips keys starting with `_` so `_remark` doesn't show as a chip.
3. **Topnav responsive layering** (`index.html` CSS): new breakpoints at 1280, 1180, 1100, 960, 520 px. Each step hides/shrinks one decorative element. **`#ivSignInBtn` (or `#ivUserMenu`) and `nav .cta` ("Explore atlas") stay visible at every width** — they're outside `.links` so the hamburger collapse below 960 px doesn't swallow them.

**Tradeoff to note:** Issue 2 stores `_remark` inside `params`. If the auth backend strictly validates which `params` keys it accepts, it may strip `_remark` server-side — in which case bookmarks would still work but the remark would silently vanish. From the spec we can see, `saved_searches` stores `params` as a JSON blob, so this should pass through fine. Flagging it here in case it ever needs a backend-side schema update.

**Files:** `index.html`, `account.html`.
**Commit:** (pending — Aman wants to test locally first before pushing).

### 2026-05-28 — Skip auth fetch for anonymous visitors (stops Chrome LNA prompt)
**Why:** Every page load was firing `fetch('https://auth.immunoverse-chat.com/api/portal/auth/me', { credentials: 'include' })` to check session state, even for anonymous visitors who had never signed in. This credentialed cross-origin fetch was tripping **Chrome's Local Network Access permission prompt** ("immuno-verse.com wants to Access other devices on your local network") — users would dismiss/block it without understanding, and it would visually appear at the same moment a peptide drawer was opening, so users conflated the prompt with the figures and walked away thinking "no plots for this peptide."
**What:** Gated the page-load `/auth/me` probe behind a `sessionStorage.getItem('iv_portal_access')` check. Anonymous visitors (no token) → `__IV_PORTAL_USER = null; showSignIn()` is called immediately, no network fetch. Visitors with a stored token (i.e., who've previously signed in) still hit `/auth/me` as before. Drawer-open history POST is also unaffected because it's already gated on `window.__IV_PORTAL_USER`.
**Tradeoff:** if any user is logged in via cookie only (no token in sessionStorage), they'll see "Sign in" on a new tab even though their session is still valid server-side. From the current code, `authedFetch` uses the stored token as a Bearer header, so this is unlikely to affect anyone in practice — but flagged here so future-me knows.
**Files:** `index.html`.
**Commit:** (pending — Aman wants to test locally first before pushing).

### 2026-05-28 — Drawer plots before tables; rank-abundance PNG-first with SVG toggle
**Why:** Aman asked for the peptide drawer to surface the figures first (right under Presentation metrics) before the data tables, since plots are the most visually communicative summary. Rank-abundance specifically defaults to PNG because its SVG is much larger (often 400–600 KB) — adding a manual "SVG" toggle so users who want the high-res version can opt in, without paying the load cost up-front for every drawer open.
**What:**
- **New section order** (top→bottom): drawer header → pill row → heroCallout → Presentation metrics → Expression window → Gene expression / differential plot → Peptide intensity percentile (SVG-first) → MS/MS spectrum (SVG-first) → PSM rank-abundance (PNG-first + SVG toggle) → Per-sample MS intensity → Per-HLA binding → Population coverage → Extended NetMHCpan panel → Normal-tissue safety → Therapeutic interpretation → Cross-references.
- **Rank-abundance becomes PNG-default.** `<img src>` now starts with the PNG URL. The wrap drops `data-svg-kind` so `_upgradeFiguresToSvg` skips it (no auto-promotion to interactive SVG). New `<button class="svg-toggle-btn">` sits left of the PNG-download button, hidden until `_probeAndShowSvgToggle` confirms the SVG exists at NYU. Click → `toggleRankAbundanceSvg` swaps `<img src>` in place and flips the button label. PNG download button always downloads PNG; SVG download is never offered.
- Two new JS helpers near `_figFallbackToPng`: `_probeAndShowSvgToggle(wrap)` and `toggleRankAbundanceSvg(btn)`.
- New CSS rule `.dl-figure-btn.svg-toggle-btn` (same positioning + cyan tint as `.iv-back-to-svg`) plus `[hidden] { display: none }` so the SDK's `hidden` attr cooperates with the absolute positioning.
**Files:** `index.html`.
**Commit:** (pending — Aman wants to test locally first before pushing).

### 2026-05-21 — Expand-on-focus search instead of flex-shrink
**Why:** The previous fix (`min-width: 320px` on `.search-wrap`) prevented the search from squeezing to a sliver, but pushed the "Explore atlas" CTA off the right edge of the topnav on narrow desktop viewports. User wanted the search to behave like a compact button that expands on click without disturbing neighboring topnav items.
**What:** Switched `.search-wrap` to a **fixed compact slot** (`flex: 0 0 220px`, explicit `height: 38px`). The actual `.search-input-row` is now `position: absolute` inside the wrap with `width: 100%` by default. On `:focus-within`, it grows to `width: min(520px, calc(100vw - 80px))` with a 0.2s ease transition, **overlaying** neighbors instead of pushing them. Click outside → input row collapses back to 220 px. Mobile media query at 960 px resets this so the search still gets its own full-width row.
**Files:** `index.html`.
**Commit:** (this commit)

### 2026-05-21 — Stop the search input from collapsing when topnav is crowded
**Why:** Users on viewports between ~960 px (the mobile breakpoint) and ~1300 px saw the search input squeezed down to a sliver — only half of the first typed letter was visible. Cause: `.search-wrap` was `flex: 1 1 auto; min-width: 0`, so the flex algorithm freely shrank it to make room for the rest of the topnav.
**What:** Set `.search-wrap { min-width: 320px; }`. That guarantees ~228 px of typable text area even on a crowded topnav. Other topnav items have to compress instead, which is the desired tradeoff. Below 960 px the existing media query still takes over and gives the search its own full-width row.
**Files:** `index.html`.
**Commit:** (this commit)

### 2026-05-21 — Make typed search text reliably visible
**Why:** Users reported typing in the global search and seeing the dropdown populate but not seeing their text in the input itself. Likely causes: Chrome autofill yellow-bg style hiding text, `-webkit-text-fill-color` overriding `color`, invisible caret, or the `<input type="search">` clear-button overlapping typed characters.
**What:** Layered defensive fixes on `.search-input`:
- Explicit `-webkit-text-fill-color: var(--text-0)` alongside `color` (some browsers/extensions respect one but not the other).
- `caret-color: var(--accent-cyan)` so the cursor is visible against the input's dark background.
- Bump `font-size` from 13.5 px → 14 px.
- Override Chrome's `:-webkit-autofill` style (inset box-shadow + text-fill-color) so saved searches don't render with the yellow/white "you can't see me" combination.
- Hide the `::-webkit-search-cancel-button` (x) that can overlap typed characters on narrow inputs.
- Re-assert `color` and `-webkit-text-fill-color` on `:focus` to defeat any focus-state override.
**Files:** `index.html`.
**Commit:** (this commit)

### 2026-05-21 — Hide ⌘K hint badge by default, reveal on hover
**Why:** The "Ctrl+K" badge on PCs (5+ characters) is wider than the input's reserved right padding (56 px), so it overlapped the rightmost portion of typed text. User couldn't see what they were typing past a certain length.
**What:** `.search-kbd` now has `opacity: 0` by default; `.search-wrap:hover` reveals it (`opacity: 1`); `.search-wrap:focus-within` keeps it hidden so it never overlaps active typing. Keyboard shortcut still works (the JS `keydown` handler is unchanged) — only the visual hint is hover-gated.
**Files:** `index.html`.
**Commit:** (this commit)

### 2026-05-21 — Move Hub link to footer; widen search-results dropdown
**Why:** Topnav was over-crowded (9 links + search + pill + theme toggle + CTA) and the search input was visually overlapping the brand area. Search-results dropdown was inheriting the input's narrow width, so long peptide/gene labels were getting truncated.
**What:**
- Removed `<a href="/hub/">Hub</a>` from the topnav `.links` row.
- Added `<a href="/hub/">ImmunoVerse Hub</a>` to the footer "Explore" column (alongside Atlas, Explorer, Aberration classes, Highlights).
- Decoupled `.search-results` width from the input: `width: 560px`, `min-width: 100%`, `max-width: calc(100vw - 32px)`. Anchored to the input's left edge so it extends rightward.
- Decision (recorded for future me): **kept the search as a visible input, not a magnifying-glass icon.** Search is the primary action on a research portal — hiding it behind a click adds friction for the core use case. If topnav crowding ever returns, narrow the search wrap further rather than collapsing it.
**Files:** `index.html`.
**Commit:** (this commit)

### 2026-05-21 — Add Deno→Cloudflare proxy fallback chain
**Why:** Single proxy = single point of failure. Adding a fallback chain so PNG downloads (and the legacy interactive-SVG upgrade) stay alive if either proxy goes down.
**What:** `IMG_PROXY` (string) → `IMG_PROXIES` (array). New `_proxiedFetch(url)` helper iterates the array. Both `_fetchImageBlob` and `fetchSvgIfExists` route through it.
**Files:** `index.html` only (demo + reviewers intentionally untouched).
**Commit:** `523d7c1`.

### 2026-05-21 — Point IMG_PROXY at Deno Deploy for one-click PNG download
**Why:** Cloudflare proxy was returning HTML 404s for NYU paths (cf-to-cf routing issue at the time). PNG download button was falling through to "open in new tab" instead of triggering a real save.
**What:** Created a Deno Deploy playground (`immunoverse-proxy.amans44.deno.net`) running a 30-line CORS proxy. Set `IMG_PROXY` to point at it.
**Files:** `index.html`. New external service: Deno Deploy playground.
**Commit:** `e1039ee`.

### 2026-05-21 — Block right-click save on drawer figures; drop dead IMG_PROXY ref
**Why:** Since the displayed figure is now SVG, right-clicking it would let users save the `.svg` file. We only want users to download the PNG (via the explicit button).
**What:** Added `oncontextmenu="return false;"` to all three drawer `<img>` tags. Temporarily set `IMG_PROXY = ''` (later restored to Deno proxy).
**Files:** `index.html`.
**Commit:** `d6ecd32`.

### 2026-05-21 — Render SVG-first via `<img>`, fall back to PNG on 404
**Why:** Restore the original "load SVG when available, else PNG" behavior without relying on the broken proxy. Browsers handle cross-origin SVG via `<img>` natively.
**What:** Three drawer `<img src>` tags swap from PNG URL → SVG URL. New `_figFallbackToPng` and `_spectrumFallbackToPng` helpers handle the `onerror` fallback chain (SVG → PNG → no-plot).
**Files:** `index.html` only (demo + reviewers untouched).
**Commit:** `5c9fb91`.

### 2026-05-21 — Un-ignore `hub/data/raw/*_metadata.txt` so downloads actually serve
**Why:** Global `*_metadata.txt` rule in `.gitignore` (originally to keep main-portal metadata out of git) was silently dropping the Hub mirror. The Hub's "Metadata" download buttons were returning the GitHub 404 HTML page.
**What:** Added the negation rule `!hub/data/raw/*_metadata.txt` and committed all 33 metadata files.
**Files:** `.gitignore`, 33 new files under `hub/data/raw/`.
**Commit:** `a548012`.

### 2026-05-21 — Include lowercase-named cancers in /hub (ependymoma, meningioma)
**Why:** `sync_hub.py` regex required all-caps cancer codes, so the two lowercase NYU entries (`ependymoma`, `meningioma`) were skipped.
**What:** Loosened regex to `[A-Za-z0-9]+`, added display names + CNS category mapping for the two. Reran sync. Totals went from 31 cancers / 4,177 samples / 144 cohorts to 33 / 4,276 / 147.
**Files:** `sync_hub.py`, `hub/data_js/*`, `hub/data/raw/*`.
**Commit:** `1111f66`.

### 2026-05-21 — Fix Yarmarkovich Lab URL in /hub footer (.org → .com)
**Why:** I hardcoded `.org` but the actual lab site is `.com`. Saved as a memory entry so I don't get this wrong again.
**Files:** `hub/index.html`.
**Commit:** `d43f09e`.

### 2026-05-20 — Add `/hub` page with auto-synced NYU immunopeptidomic datasets
**Why:** Fran requested a curated-but-unprocessed datasets resource that auto-picks-up new cancers Fran uploads to NYU. Separate from the Atlas.
**What:** New `sync_hub.py` script that scrapes the NYU public share for `{CANCER}_metadata.txt` + `{CANCER}_download.sbatch`, generates per-cancer JS modules + an index. New standalone `hub/index.html` (light theme default, dark toggle via localStorage), Stitch-design-aligned hero + filterable card grid. Extended `refresh-data.yml` to run `sync_hub.py` daily alongside `integrate_data.py`. Added `/hub` link to main topnav.
**Files:** `sync_hub.py`, `hub/index.html`, `hub/data_js/`, `hub/data/raw/`, `.github/workflows/refresh-data.yml`, `index.html` (topnav).
**Commit:** `2c14471`.

### 2026-05-19 — Drive Queries pill from GoatCounter, keep Worker as private metric
**Why:** The custom Cloudflare Worker query counter was unreliable for the visible pill (intermittent failures from search-hook firing path). GoatCounter's `/counter/TOTAL.json` endpoint is rock-solid. Visitor count ≈ what we wanted to display anyway.
**What:** Swapped the pill's data source from the Worker `/total` endpoint to GoatCounter's TOTAL endpoint. Worker `/increment` still gets called on each search/chatbot action — accumulating a separate private "actions" count for paper-supplementary use.
**Files:** `index.html`.
**Commit:** `75c7cc9`.

### 2026-05-19 — Add live query pill to topnav (initial version)
**Why:** Stitch design specced a live counter pill in the header.
**What:** Pill HTML in the topnav (`#liveStat`), pulsing-dot animation, JetBrains Mono numerals. Wired the Cloudflare Worker query counter (`immunoverse-queries.amansharma-e44.workers.dev`) with KV namespace `IMMUNOVERSE_COUNTERS`. Hooked search-result clicks + chatbot send + typeahead `runSearch` to fire `window.__bumpQueryCounter()`. Also widened the "Explore atlas →" CTA so the arrow stays inline.
**Files:** `index.html`, `chatbot/chatbot.js`.
**Commits:** `76920b4`, `34ff050`, `b178e60`, `d0b62f7`, `70862fc`.

### 2026-05-19 — Add GoatCounter alongside Cloudflare Web Analytics
**Why:** GoatCounter is cookieless and exposes a public JSON endpoint we can read from the browser (Cloudflare Web Analytics is dashboard-only).
**What:** Added the GoatCounter `<script>` snippet (`https://immuno-verse.goatcounter.com/count`) to `index.html`, `demo/index.html`, `reviewers/index.html`. Enabled "Allow getting site statistics via /counter/<path>.json" in GoatCounter settings.
**Files:** `index.html`, `demo/index.html`, `reviewers/index.html`.
**Commit:** `74d9bac`.

### 2026-05-19 — Add Cloudflare Web Analytics beacon to portal pages
**Why:** Need a private analytics dashboard for traffic insights (countries, top pages, devices).
**What:** Beacon script (token `3d25bed96fe3453ea6e41d1af78967cf`) installed in the `<head>` of `index.html`, `demo/index.html`, `reviewers/index.html`. Dashboard at `dash.cloudflare.com` → Analytics & Logs → Web Analytics.
**Files:** `index.html`, `demo/index.html`, `reviewers/index.html`.
**Commit:** `0992d47`.
