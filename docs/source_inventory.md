# Source File Inventory

**Audit date:** 2026-11-23  
**Scope:** Read-only recursive inspection of `data/raw/`  
**Processing performed:** File inventory and readiness checks only. No raw file was modified, renamed, moved, merged, cleaned, classified, or deleted. No API call was made.

## Executive Summary

- 12 raw files were found: 4 CSV customer-feedback exports and 8 PDF company documents.
- 11,010 individual review records are identifiable in the Google Play, Apple App Store, and Trustpilot files.
- The complaints-folder CSV contains 11 crawled web pages, not 11 individual complaints.
- The `other_sources` folder is empty.
- All four CSV files parsed successfully with Pandas.
- PDF validation status is consolidated in the PDF Validation Status section below.
- No exact duplicate files were found across all 12 raw files using SHA-256 hashes.
- No full duplicate rows were found within any of the four CSV files.
- Repeated-text observations were detected in Google Play and Apple App Store files. They are not confirmed duplicate customer records and are not records to delete; identifier and timestamp checks are required under `docs/data_quality_rules.md`.
- Raw files contain unnecessary personal-information fields, including usernames, author names, profile URLs, reviewer IDs, and consumer IDs.

## Folder Counts

| Raw folder | Files | Identifiable records or documents | Interpretation |
|---|---:|---:|---|
| `data/raw/customer_feedback/google_play/` | 1 | 10,000 review rows | Individual app-review records |
| `data/raw/customer_feedback/apple_store/` | 1 | 1,000 review rows | Individual app-review records |
| `data/raw/customer_feedback/trustpilot/` | 1 | 10 review rows | Individual public review records |
| `data/raw/customer_feedback/complaints/` | 1 | 11 page rows | Web crawler pages, not individual complaints |
| `data/raw/customer_feedback/other_sources/` | 0 | Not applicable | No local files |
| `data/raw/company_reports/` | 8 | 8 documents | Annual reports, returns, financial statements, presentation, and shareholder results |
| **Total** | **12** | **11,010 review rows plus 11 web pages and 8 documents** | Review rows and company documents are kept separate |

## Customer Feedback Files

### Google Play

**File:** `data/raw/customer_feedback/google_play/dataset_google-play-reviews-scraper_2026-11-22_17-42-57-565.csv`

| Attribute | Finding |
|---|---|
| Format | CSV |
| File size | 4,943,010 bytes |
| Rows | 10,000 |
| Source category | Google Play customer reviews |
| Record type | Individual review records |
| Date fields | `date`: 2026-06-21 19:08:58 UTC to 2026-11-21 16:03:22 UTC; `replyDate`: 2020-08-27 12:59:41 UTC to 2026-11-22 09:42:02 UTC; `scrapedAt`: 2026-11-22 17:42:49.862 UTC |
| Main review text | `text`; 0 missing and 0 empty values |
| Rating | `rating`; 0 missing, observed range 1 to 5 |
| Full duplicate rows | 0 |
| Duplicate review IDs | 0 |
| Repeated non-empty review text | 2,075 repeated-text observations; 7,925 unique non-empty texts; not confirmed duplicate customer records |
| Missing values | `appVersion`: 1,005; `replyDate`: 1,032; `replyText`: 1,032 |
| Personal-information fields | `userName` is present for all 10,000 rows; it must not be exposed in processed or exported data |

**Columns:**

```text
appId, appVersion, country, date, lang, rating, replyDate, replyText,
reviewId, scrapedAt, text, thumbsUp, userName
```

**Readiness note:** The review text is usable for later evidence work, but the repeated-text rate is material. Repeated text may represent duplicated reviews, repeated short statements, or legitimate identical text and must be flagged rather than automatically deleted.

### Apple App Store

**File:** `data/raw/customer_feedback/apple_store/dataset_app-store-reviews-scraper_2026-11-22_17-54-49-703.csv`

| Attribute | Finding |
|---|---|
| Format | CSV |
| File size | 475,976 bytes |
| Rows | 1,000 |
| Source category | Apple App Store customer reviews |
| Record type | Individual review records |
| Date fields | `updated`: 2026-09-01 08:17:50 UTC to 2026-11-20 16:25:32 UTC; `scraped_at`: 2026-11-22 17:54:13 UTC for all rows |
| Main review text | `text`; 0 missing and 0 empty values |
| Rating | `rating`; 0 missing, observed range 1 to 5 |
| Full duplicate rows | 0 |
| Duplicate review IDs | 0 |
| Repeated non-empty review text | 54 repeated-text observations; 946 unique non-empty texts; not confirmed duplicate customer records |
| Missing values | No missing values detected in the 17 columns |
| Personal-information fields | `author` and `author_url` are present for all 1,000 rows; they must not be exposed in processed or exported data |
| Publication-date limitation | No clearly named original publication-date field was identified; `updated` is the available date field |

**Columns:**

```text
app_category, app_id, app_name, app_version, author, author_url,
country, developer, is_edited, rating, review_id, scraped_at, text,
title, updated, vote_count, vote_sum
```

**Readiness note:** The file is structurally usable, but the date field represents an update date and the repeated-text records require review before deduplication.

### Trustpilot

**File:** `data/raw/customer_feedback/trustpilot/dataset_trustpilot-reviews-scraper_2026-11-22_18-06-42-414.csv`

| Attribute | Finding |
|---|---|
| Format | CSV |
| File size | 44,691 bytes |
| Rows | 10 |
| Columns | 79 |
| Source category | Trustpilot customer reviews |
| Record type | Individual public review records |
| Date fields | `publishedDate`: 2026-04-29 04:27:01 UTC to 2026-11-02 05:19:37 UTC; `experiencedDate`: 2026-04-29 to 2026-11-02; `updatedDate`: one non-missing value on 2026-09-20; `scrapedAt`: 2026-11-22 18:06:41.654 to 18:06:42.367 UTC |
| Main review text | `text`; 0 missing and 0 empty values |
| Rating | `rating`; 0 missing, observed range 1 to 3 |
| Full duplicate rows | 0 |
| Duplicate review IDs | 0 |
| Repeated non-empty review text | 0 repeated-text observations; 10 unique non-empty texts |
| Missing values | 10 missing in `_mobileRaw/consumersReviewCountOnSameLocation`, `_mobileRaw/verificationLabel/subtype`, `consumersReviewCountOnSameLocation`, `dates/submittedDate`, `labels/merged`, `location`, `reply`, and `report`; 9 missing in `_mobileRaw/updatedAt`, `dates/updatedDate`, and `updatedDate`; 1 missing in `consumer/imageUrl` |
| Personal-information fields | Reviewer names, consumer display names, consumer IDs, reviewer counts, and profile URLs are present; these must be masked or excluded before analysis |

**Columns:**

```text
_clean/text, _clean/title, _mobileRaw/businessUnitId,
_mobileRaw/consumer/countryCode, _mobileRaw/consumer/displayName,
_mobileRaw/consumer/id, _mobileRaw/consumer/numberOfReviews,
_mobileRaw/consumer/verified, _mobileRaw/consumersReviewCountOnSameDomain,
_mobileRaw/consumersReviewCountOnSameLocation, _mobileRaw/createdAt,
_mobileRaw/experiencedAt, _mobileRaw/filtered, _mobileRaw/id,
_mobileRaw/isLatestByConsumerOnBusinessUnit,
_mobileRaw/isLatestByConsumerOnLocation, _mobileRaw/isLikedByCurrentConsumer,
_mobileRaw/isVerified, _mobileRaw/language, _mobileRaw/numberOfLikes,
_mobileRaw/reviewVerificationLevel, _mobileRaw/source, _mobileRaw/stars,
_mobileRaw/status, _mobileRaw/text, _mobileRaw/title, _mobileRaw/updatedAt,
_mobileRaw/verificationLabel/subtype, _mobileRaw/verificationLabel/type,
businessName, businessUrl, consumer/countryCode, consumer/displayName,
consumer/hasImage, consumer/id, consumer/imageUrl, consumer/isVerified,
consumer/numberOfReviews, consumer/verified,
consumersReviewCountOnSameDomain, consumersReviewCountOnSameLocation,
dates/experiencedDate, dates/publishedDate, dates/submittedDate,
dates/updatedDate, experiencedDate, filtered, hasUnhandledReports, id,
isLatestByConsumerOnBusinessUnit, isLatestByConsumerOnLocation, isPending,
isVerified, labels/merged, labels/verification/createdDateTime,
labels/verification/hasDachExclusion, labels/verification/isVerified,
labels/verification/reviewSourceName, labels/verification/verificationLevel,
labels/verification/verificationSource, language, likes, location,
numberOfLikes, publishedDate, rating, reply, report, reviewerCountry,
reviewerName, reviewerNumberOfReviews, scrapedAt, source, status, text,
title, updatedDate, url, verificationLevel
```

**Readiness note:** This is a scraper-shaped export with duplicated/nested representations of the same concepts. A source-specific normalization map will be required later. The small sample size is not suitable for population-level conclusions.

### Complaints Folder: Website Crawler

**File:** `data/raw/customer_feedback/complaints/dataset_website-content-crawler_2026-11-22_18-35-23-112.csv`

| Attribute | Finding |
|---|---|
| Format | CSV |
| File size | 242,941 bytes |
| Rows | 11 |
| Columns | 82 |
| Source category | Public website crawler output |
| Record type | Web pages, not individual complaints |
| Date fields | `crawl/loadedTime`: 2026-11-22 18:34:43.333 to 18:35:18.328 UTC; `metadata/headers/date`: 2026-11-22 18:34:41 to 18:35:17 UTC |
| Main text | `text`; 0 missing and 0 empty values |
| Markdown | `markdown`; 0 missing values |
| URLs | `url` and `crawl/loadedUrl`; 0 missing and 0 duplicate URL values |
| HTTP status | All 11 rows have HTTP status `200` |
| Full duplicate rows | 0 |
| Repeated text | 0 repeated-text observations; 11 unique non-empty texts |
| Missing values | `html` is missing for all 11 rows. Many optional metadata, header, JSON-LD, Open Graph, author, and screenshot fields are sparsely populated or missing |

**Columns:**

```text
crawl/contentType, crawl/depth, crawl/httpStatusCode, crawl/loadedTime,
crawl/loadedUrl, crawl/referrerUrl, debug/requestHandlerMode, html,
htmlUrl, markdown, metadata/author, metadata/canonicalUrl,
metadata/description, metadata/headers/access-control-allow-headers,
metadata/headers/access-control-allow-methods, metadata/headers/alt-svc,
metadata/headers/cache-control, metadata/headers/cf-cache-status,
metadata/headers/cf-ray, metadata/headers/content-encoding,
metadata/headers/content-type, metadata/headers/date,
metadata/headers/expires, metadata/headers/nel, metadata/headers/pragma,
metadata/headers/red1, metadata/headers/report-to, metadata/headers/server,
metadata/headers/server-timing, metadata/headers/set-cookie,
metadata/headers/strict-transport-security, metadata/headers/vary,
metadata/headers/x-aspnet-version, metadata/headers/x-content-type-options,
metadata/headers/x-firefox-spdy, metadata/headers/x-powered-by,
metadata/headers/x-tag, metadata/jsonLd, metadata/jsonLd/0/@context,
metadata/jsonLd/0/@type, metadata/jsonLd/0/aggregateRating/@type,
metadata/jsonLd/0/aggregateRating/bestRating,
metadata/jsonLd/0/aggregateRating/ratingCount,
metadata/jsonLd/0/aggregateRating/ratingValue,
metadata/jsonLd/0/aggregateRating/worstRating,
metadata/jsonLd/0/description, metadata/jsonLd/0/logo,
metadata/jsonLd/0/name, metadata/jsonLd/0/url,
metadata/jsonLd/1/@context, metadata/jsonLd/1/@type,
metadata/jsonLd/1/aggregateRating/@type,
metadata/jsonLd/1/aggregateRating/bestRating,
metadata/jsonLd/1/aggregateRating/ratingCount,
metadata/jsonLd/1/aggregateRating/ratingValue,
metadata/jsonLd/1/aggregateRating/worstRating,
metadata/jsonLd/1/description, metadata/jsonLd/1/logo,
metadata/jsonLd/1/name, metadata/jsonLd/1/url, metadata/keywords,
metadata/languageCode, metadata/openGraph/0/content,
metadata/openGraph/0/property, metadata/openGraph/1/content,
metadata/openGraph/1/property, metadata/openGraph/2/content,
metadata/openGraph/2/property, metadata/openGraph/3/content,
metadata/openGraph/3/property, metadata/openGraph/4/content,
metadata/openGraph/4/property, metadata/openGraph/5/content,
metadata/openGraph/5/property, metadata/openGraph/6/content,
metadata/openGraph/6/property, metadata/openGraph/7/content,
metadata/openGraph/7/property, metadata/title, screenshotUrl, text, url
```

**Readiness note:** These rows must not be counted as complaints. They are page-level documents and require page-level evidence handling. Any complaint extraction would be a separate, reviewable transformation.

## Company Report Files

Company reports are business-context documents. They are not customer-feedback records and will not be mixed into review counts.

| Relative path | Format | Size | Row count | Columns | Page count | Period label identifiable from filename | Document category | Basic file check |
|---|---|---:|---|---|---:|---|---|---|
| `data/raw/company_reports/Signed UC Consolidated FS March 2026.pdf` | PDF | 3,714,585 bytes | N/A | N/A | Not detected by lightweight scan | March 2026 | Consolidated financial statements | PDF header and EOF marker present |
| `data/raw/company_reports/Urban Company_Annual Report_FY25.pdf` | PDF | 5,028,202 bytes | N/A | N/A | 43 | FY25 | Annual report | PDF header and EOF marker present |
| `data/raw/company_reports/Urban Company_Annual Return_FY25.pdf` | PDF | 2,422,355 bytes | N/A | N/A | 24 | FY25 | Annual return | PDF header and EOF marker present |
| `data/raw/company_reports/Urban Company_Standalone Financial Statement_FY25.pdf` | PDF | 2,307,413 bytes | N/A | N/A | Not detected by lightweight scan | FY25 | Standalone financial statement | PDF header and EOF marker present |
| `data/raw/company_reports/Urban_Company_Annual_Return_FY26.pdf` | PDF | 2,373,078 bytes | N/A | N/A | Not detected by lightweight scan | FY26 | Annual return | PDF header and EOF marker present |
| `data/raw/company_reports/Urban_Company_Annual_Report_FY26.pdf` | PDF | 9,343,662 bytes | N/A | N/A | 256 | FY26 | Annual report | PDF header and EOF marker present; PDF text read successfully and 256 pages identified |
| `data/raw/company_reports/Urban_Company_Management_presentation_FY26.pdf` | PDF | 10,369,607 bytes | N/A | N/A | 61 | FY26 | Management presentation | PDF header and EOF marker present |
| `data/raw/company_reports/Urban_Company_Shareholders'_Letter_and_Results_Q4_FY26.pdf` | PDF | 9,337,952 bytes | N/A | N/A | Not detected by lightweight scan | Q4 FY26 | Shareholders' letter and quarterly results | PDF header and EOF marker present |

## PDF Validation Status

- All 8 PDFs passed the basic PDF header and EOF-marker checks.
- The FY26 Annual Report was successfully read and its 256 pages were identified.
- The other 7 PDFs received only basic file-integrity checks; they have not received full semantic or page-by-page validation.
- The current `.venv` does not include `pypdf`, `PyPDF2`, `fitz`, or `pdfplumber`.
- Full PDF extraction and financial-metric verification require a later approved report-analysis step and, if needed, an explicitly approved PDF dependency.

## Duplicate-Handling Interpretation

The repeated-text counts above are text observations only. They do not establish that the records came from the same customer, that a review was exported more than once, or that any record should be deleted. Identical text from different users must remain separate observations. Same-user repeats and exact duplicate exports require source identifiers and timestamps for confirmation. Similar but non-identical records must be retained.

The detailed policy is documented in `docs/data_quality_rules.md`. No raw record was excluded during this inventory.

## Schema Differences

| Source | Main text field | Date availability | Rating | URL availability | Main schema characteristic |
|---|---|---|---|---|---|
| Google Play | `text` | Review `date`, reply date, scrape timestamp | Yes | No obvious review URL field | Compact review schema with replies, thumbs-up, app version, username |
| Apple App Store | `text` | `updated` and scrape timestamp; no clearly named original publication date | Yes | `author_url` is an author/profile URL | Review title, author, votes, app metadata, and edit flag |
| Trustpilot | `text` plus duplicated nested text fields | Published, experienced, updated, scrape timestamps | Yes | `url` | 79-column scraper export with duplicated nested and flattened metadata |
| Crawler pages | `text` and `markdown` | Crawl/load timestamps only | No review rating | `url` and `crawl/loadedUrl` | 82-column page/document export with HTML, metadata, headers, JSON-LD, and Open Graph fields |
| Company reports | N/A | Reporting period labels, not row dates | N/A | URLs may occur inside document text | PDF documents with narrative and financial tables |

The source adapters cannot assume one shared schema. Normalization must preserve source-specific fields and retain a source-schema mapping.

## Potentially Unusable or Corrupted Files

- No CSV parse failures were detected.
- No CSV was empty, and all four main `text` fields contained non-empty values.
- All eight PDFs had a non-empty PDF header and an EOF marker near the end of the file.
- Basic PDF checks do not validate every page, table, image, or text layer; see PDF Validation Status above.
- The crawler export is not unusable as a page corpus, but it is unusable as an individual-complaint dataset without a separate page-to-complaint extraction step.
- The Trustpilot export is not unusable, but it contains substantial optional-field missingness and duplicated scraper representations.

## Source-Data Limitations

- Public review sources are not a customer-level booking ledger and cannot calculate Urban Company's actual 90-day repeat booking rate.
- Review sources do not provide a reliable eligible-anchor denominator, customer identity across bookings, booking completion status, redo/warranty/refund flags, or a completed 90-day observation window.
- The public review sample is likely affected by platform and response bias; frequencies must not be interpreted as population churn rates.
- Silent non-returners are not observable through these public reviews.
- The Apple file exposes update dates rather than a clearly identified original publication date.
- Repeated-text observations are not confirmed duplicate customer records and must not be treated as records to delete; see `docs/data_quality_rules.md`.
- The raw exports contain personal-information fields. Usernames, author names, profile URLs, reviewer IDs, consumer IDs, and similar fields must be masked or excluded before derived outputs are created.
- Trustpilot has only 10 review records, so source-level findings will have very low evidence depth.
- The complaints folder contains page captures rather than complaint records. Page count must not be reported as complaint count.
- Company reports include multiple scopes and document types, including standalone, consolidated, annual-return, management, and shareholder materials. Scope and page references must be recorded for every business-context claim.
- No internal booking data is present, so the provisional Day 0 to Day 90 metric cannot yet be computed.

## Readiness Decision

**Status: Ready for source-specific cleaning design, but not ready for unapproved cleaning execution.**

The local raw inventory is sufficient to plan Milestone 2 cleaning, subject to approval of:

- application of the duplicate-handling rules in `docs/data_quality_rules.md`;
- the PII masking policy for raw-derived outputs;
- the separate page-level handling of crawler data;
- the report-analysis method and any PDF extraction dependency;
- the official assignment comparison for the provisional repeat metric.

No cleaning, classification, AI analysis, scoring, or dashboard export has started.
