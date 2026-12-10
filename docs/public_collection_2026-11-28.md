# Public collection and 90-day discovery dataset — 2026-11-28

Window: **2026-08-01 to 2026-11-28** inclusive. Corporate disclosures: the most recent FY27 quarterly releases
available by 2026-11-28 (Q1 and Q2 FY27). No LLM or provider call was made during collection, preparation or export.

## Access decisions (verified 2026-11-28)
| Source type | Outcome | Evidence |
|---|---|---|
| 1. Apple App Store | Existing export kept (1,000 reviews, 2026-09-01..11-20). New: **public product page only**, 8 reviews, **all dated before the window** | `itunes.apple.com/robots.txt` has `Disallow: /*/rss/*`, so the RSS review feed is not used. `apps.apple.com` disallows only `/api`, `/v1` and similar paths |
| 2. Google Play | Existing export kept (10,000 reviews, to 2026-11-21). **No new collection** | No public API; collection would need Google's internal endpoint, which the access rules exclude |
| 3. Trustpilot | Existing 10 kept. No new collection | `robots.txt`: `User-agent: * Disallow: /` |
| 3. MouthShut | Not collected | robots.txt allows, but every request returned **HTTP 403** (bot protection); not bypassed |
| 3. ConsumerComplaints.in | **18 complaints collected** (8 in window) | robots.txt allows the complaint pages. Terms forbid "harvest[ing] … information about others": author names, profile links and e-mail meta tags are **never read or stored**, and the location/address custom-fields table is dropped |
| 4. Reddit | Not collected | `robots.txt`: `Disallow: /`; the API requires OAuth registration |
| 5. X/Twitter | Not collected | Search and timelines require login |
| 6. YouTube | Not collected | The authenticated Data API key is required; scraping is prohibited by its terms |
| 7. Corporate disclosures | **6 PDFs collected**: Q1 and Q2 FY27 shareholder letter, call transcript and press release | Linked from `investorrelations.urbancompany.com` (robots: `Allow: /`). The PDF host (S3) returns 403 for `robots.txt`, which RFC 9309 §2.3.1.3 treats as "unavailable", meaning access is allowed. The NSE archive timed out for this client and was not used |
| 8. Quora / Team-BHP | Not collected | Quora robots.txt disallows all content; Team-BHP returned HTTP 403 (bot protection) |

**Coverage is therefore 3 of the 8 source types** for new collection. Reddit, X/Twitter, YouTube and the forums
are not represented. Customer-review coverage ends **2026-11-21** (Play Store) and **2026-11-20** (App Store);
the 22–28 Nov period has no app-store data.

Collection client: `pipeline.collect_public`. It checks robots.txt for every URL, waits ≥4 s between requests to
each host, identifies itself as `UC-Discovery-Research/1.0`, and refuses to overwrite existing files. The request
logs are in `data/raw/collection_logs/`. Note: the first log (`public_collection_20261128.json`) records the
corporate step as blocked under the earlier, stricter robots rule, and its NSE note reads as if the documents had
already been taken from investor relations. That happened in the second, corporate-only run
(`public_collection_20261128_corporate.json`).

ConsumerComplaints.in listings are ordered by activity, not strictly by date. Detail pages were fetched for every
complaint ID ≥ 3541752 (published 2026-05-15). The crawl stopped after two consecutive listing pages with no such
ID, and each complaint's own `datePublished` decides window membership.

## New files (existing raw files untouched)
- Raw: `data/raw/customer_feedback/complaints_consumercomplaints_in/…_20261128.csv`,
  `data/raw/customer_feedback/apple_store_web/…_20261128.csv`, `data/raw/company_reports/fy27_collected_20261128/*.pdf`
- Supplement (`pipeline.prepare_supplement`, `pipeline.corporate_passages`): `data/processed/supplement_20261128/`
  holds the prepared records, privacy manifest, corporate passages and report

## Preparation rules
- Same Evidence ID function, PII masking and privacy decision as Stage 1. In addition, **flat/house numbers are
  masked** as `[FLAT_NO]`, for new records before classification and for all exported text.
- Window filter by stated publication date; unverifiable dates are never invented.
- Deduplication: exact normalised text, plus near-duplicates (3-word shingle Jaccard ≥ 0.9), both within the new
  records and against the existing corpus. Duplicates stay flagged (`duplicate_of`) and are excluded from
  classification. **0 duplicates found.** Existing records that share text are kept as separate observations,
  per the project duplicate policy, unless they repeat the same source ID.
- Corporate passages: pypdf text with whitespace normalised only. Passages are kept when they cover customers,
  repeat/retention, ratings, quality or trust *and* core home services. InstaHelp-primary passages (72) and
  Native-only passages (30) are excluded; 88 are kept. Corporate rows are **never** sent to the review classifier.

## Export (`pipeline.export_discovery_dataset`)
- `Raw_Data` holds privacy-eligible customer reviews dated inside the window, plus the corporate passages.
  Records outside the window are classified, if approved, but are not part of this 90-day dataset.
- Model-derived columns use a fixed mapping from the existing codebook labels; the classifier prompt is unchanged.
  Export-only columns (`city_or_tier`, `household_type`, `bias_bucket`) use conservative text and source rules,
  with `Unknown` when nothing is stated. Every rule is written out in the workbook's `Data_Dictionary`.
- Platforms without per-review URLs (App Store, Play Store) carry their public **listing URL**, recorded in the
  provenance CSV as such.
- Provenance (Evidence ID, raw file, collection time, classification and validation status, model) goes in
  `deliverables/*_provenance.csv`, not in `Raw_Data`, so the requested schema stays exact.
- Draft mode (current) writes `*_DRAFT_preclassification.*` with the model-derived columns blank. `--final` needs
  a successful prediction for every included row, excludes InstaHelp rows, and validates every allowed value.
- `Repeat Booking (<90 Days)` means an explicit repeat; the 90-day timing cannot be verified from public reviews.
  Public reviews are customer perceptions and stated behaviour, not measured retention.
