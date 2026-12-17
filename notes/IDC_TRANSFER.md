# IDC_TRANSFER.md — notes on the IDC transfer workflow

Working notes for the IDC (Imaging Data Commons) destination transfer flow.
This file is a running log for whatever comes up while this is the focus —
add to it as we go, most relevant/current at the top of each section is fine,
no need to keep it tidy.

## TCIA → IDC submission — background & architecture

**Acronyms:** TCIA = The Cancer Imaging Archive · IDC = Imaging Data Commons ·
CM = (TCIA) Collection Manager · BQ = Big Query

**Task:** support submissions from TCIA to IDC. This section is the *why* plus
the current model; manifest specifics are in **Manifest generation** below.

### Why this is changing

IDC has historically retrieved metadata from two sources: the **NBIA API**
(dataset-related info) and **TCIA Collection Manager (CM)** (collection-related
metadata, including analysis results).

NBIA is being eliminated as TCIA's final Radiology-DICOM storage/dissemination
component. **Posda will house the final copy of a dataset submission and all
related version release information.**

Posda is organized around **activity-based curation**: teams curate data in
"activities," which give timelines/timepoints for standardization and
de-identification of imaging. Each batch edit to activity data creates a new
timepoint (temporal comparison + rollback). **This work doesn't change
activity-based curation** — only the final collation and submission tooling.

### Current model: datasets, recordsets, releases

⚠ **Terminology note:** what earlier drafts called a *collection* is now a
**dataset**, and what they called a *dataset* is now a **recordset**.
"Collection" now refers only to the external TCIA collection, or to the
`Collection` value of `dataset_type`.

The module is built (see the DDL section below for exact columns):

- **`dataset`** houses both traditional collections and analysis results,
  distinguished by `dataset_type_id` → `dataset_type`. Datasets relate to other
  datasets via `dataset_relation` / `dataset_relation_type` (forward/reverse
  labels). Carries `dataset_doi` (NOT NULL, UNIQUE).
- **`recordset`** hangs off a dataset (`recordset.dataset_id`), typed by
  `recordset_type` (e.g. `Radiology Images`) and carrying its own
  `recordset_doi`. ⚠ It also carried **`license_id`** → `recordset_license`
  until **2026-09-01, when both were dropped** — licensing is WordPress's to
  own. There is no license column anywhere in Posda now. → *Dataset manifest →
  Licensing*
- **Both levels are versioned into releases:** `dataset_release` and
  `recordset_release`, each with `release_number` (unique per parent),
  `release_date`, `release_notes`, and its own **`release_doi`**. So datasets
  *and* recordsets both get per-version DOIs — this is the "subcollection"
  concept realized.
  - ⚠ **Capability, not practice.** The columns exist and are plumbed through
    the API, but no release DOI is minted or used, and neither is
    `recordset.recordset_doi`. Adoption of recordset- and release-level DOIs
    needs coordination with TCIA and IDC before it is final.
- **Recordset releases are built from drafts:** `recordset_draft` (+
  `recordset_draft_file`) is the mutable working set; publishing snapshots it
  into `recordset_release` (+ `recordset_release_file`).
- **`dataset_release_recordset`** links a dataset release to the recordset
  releases it contains (many-to-many) — this is what a submission actually
  bundles.
- **Submission:** `dataset_release_transfer` targets a `transfer_destination`
  with a `transfer_mode`, and fans out to per-destination **settings** tables —
  `transfer_idc`, `transfer_gc`, `transfer_nbia`, `transfer_aspera`,
  `transfer_wp`, `transfer_recordset`. Per-file progress is tracked in the
  single shared `transfer_file` table, not per destination.
- **QC** rides on drafts: `qc_review` → `qc_review_assignment` / `qc_series`
  (+ `qc_series_history`).
- **`wp_object_map`** links Posda objects (`dataset`, `dataset_release`,
  `recordset`, `recordset_release`) to WordPress objects (`collection`,
  `analysis_result`, `download`, `version`, `version_download`).

### Workflow

Curators keep curating in the activity-based way they already do, and use this
module to build datasets/recordsets and associate activity data with them.

Envisioned as **bidirectional** with TCIA CM — the module can help curators by
auto-naming/linking names, IDs, and slugs in the WordPress CM from Posda,
reducing the pressure on curators to get the landing page standardization right
by hand.

## What we know so far (from CLAUDE.md / codebase)

- Data model: `dataset_release_transfer` → per-destination settings table
  `transfer_idc` (siblings: `transfer_nbia`, `transfer_aspera`, `transfer_gc`,
  `transfer_wp`, `transfer_recordset`), plus the shared `transfer_file` for
  per-file progress. DDL source of truth:
  `../oneposda/database/migrations/posda_files/0047_add_dataset_module_tables.sql`.
- Backend: `../oneposda/posda/fastapi/app/papi/routes/distribution.py` —
  `transfers/{id}` CRUD + per-destination subresources, including `idc`, plus
  manifest-generation endpoints.
- Frontend touch points so far: `src/pages/transfers/Detail.tsx` (per-transfer
  detail, includes IDC-specific fields) and
  `src/pages/datasets/releases/transfers/Create.tsx` (transfer creation flow).
- IDC manifest generation is long-running — TanStack Query is now adopted
  (`src/lib/queryClient.ts`, `apiFetch.ts`), and
  [DEV.md](DEV.md) has "live transfer progress via `refetchInterval` polling"
  as the intended use case. Still unchecked / not yet implemented.

### DDL as of 2026-07-21

- **Release DOIs:** both release tables now carry their own DOI —
  `dataset_release.release_doi` (UNIQUE `unq_dataset_release_release_doi`) and
  `recordset_release.release_doi` (UNIQUE `unq_recordset_release_release_doi`),
  both nullable. Joins the existing entity-level DOIs `dataset.dataset_doi`
  (NOT NULL, UNIQUE) and `recordset.recordset_doi` (nullable, UNIQUE). This is
  the DB backing for the manifest's `dataset_version_doi` — a per-release DOI
  distinct from the dataset-level `dataset_doi`.
- **`transfer_idc` columns:** `dataset_release_transfer_id` (PK/FK),
  `base_gcs_url`, `dataset_manifest_file_id`, `imaging_manifest_file_id`
  (renamed 2026-08-02, was `file_manifest_file_id`), `clinical_manifest_file_id`,
  `published`, `"public"`. Each manifest FK → `file(file_id)`, `ON DELETE
  RESTRICT`.
  - `base_gcs_url` = the **absolute** GCS location of the package/manifest,
    `gs://posda_submit/<dataset>/<version>`. This is the single absolute anchor;
    everything *inside* the manifests is relative to the manifest, so only this
    value changes when the package is relocated during ETL. **Server-derived
    (2026-11-03):** `<dataset>` is the dataset's WordPress slug and the bucket
    is `IDC_TRANSFER_BUCKET`; `ensure_idc_base_gcs_url` fills it when the IDC
    transfer is created (and on first read for older transfers), never
    overwriting a set value. The UI shows it read-only -- curators don't need
    it. Relocating a package is now a DB/API change, not a form edit.
  - `imaging_manifest_file_id`'s FK constraint was renamed alongside it
    (`fk_transfer_idc_file_imaging_manifest`, was the confusingly-named
    `fk_transfer_idc_file_recordset_manifest` — name lag from the old
    "recordset manifest" name, now fixed).
- **`file` table** (`all.sql`, base Posda schema): `file_id`, `digest text NOT
  NULL`, `size`, `is_dicom_file`, `file_type`, `processing_priority`,
  `ready_to_process`. `digest` is the content hash (used elsewhere for QC
  series staleness detection).
- **`downloadable_file` table** (`all.sql`, base Posda schema): `downloadable_file_id`
  (PK), `file_id` (FK → `file`), `security_hash text NOT NULL`, `creation_date`,
  `valid_until`, `mime_type`. This is the source of each manifest's
  `*_downloadable_file_id` / `*_security_hash` pair on the frontend
  (`DestSettings` in `transfers/Detail.tsx`, and the same pattern on
  `RecordsetRelease.downloadable_file_id`/`.security_hash`): look up a
  manifest's `file_id` in `downloadable_file` to get its `downloadable_file_id`
  and `security_hash`. `downloadable_file.security_hash` is its own generated
  token, distinct from `file.digest`.
- **`transfer_file`** — the single per-file transfer tracking table, one row per
  file per transfer, for **every** destination:
  ```
  transfer_file_id        PK, identity
  dataset_release_transfer_id  NOT NULL, FK → dataset_release_transfer,
                               ON DELETE CASCADE
  file_id                 NOT NULL, FK → file
  file_dest_url           text
  status                  text  -- 'pending | completed | failed'
  error                   text
  attempts                integer, default 0 NOT NULL
  when_updated            timestamptz, default CURRENT_TIMESTAMP NOT NULL
  CONSTRAINT unq_transfer_file UNIQUE (dataset_release_transfer_id, file_id)
  INDEX idx_transfer_file (dataset_release_transfer_id, status)
  ```
  It hangs off `dataset_release_transfer` directly, **not** off the
  destination-specific tables. That works because each destination table
  (`transfer_idc`, `transfer_gc`, …) is a 1:1 extension keyed by
  `dataset_release_transfer_id`, and `dataset_release_transfer.destination_id`
  already pins exactly one destination per transfer — so the destination is
  derivable by joining the parent and needs no column here.

  Per-file progress/retry is therefore a **single generic surface** covering all
  destinations. For IDC, `file_dest_url` is the per-instance location relative
  to `transfer_idc.base_gcs_url`, which is what keeps the package relocatable.
  This is the granular unit of work the Go daemon updates as it uploads.
  **No API or frontend touches this table yet.**

  Tradeoff accepted: the FK no longer guarantees a destination settings row
  exists before per-file rows are written (that guarantee was already weak — the
  manifest generator creates `transfer_idc` implicitly via upsert). If a
  destination ever needs its own per-file attributes, this becomes nullable
  columns or a `details jsonb`; not built speculatively.
- **Destination settings tables** remain per-destination and unchanged — each a
  1:1 extension of `dataset_release_transfer` carrying its own settings:
  `transfer_idc` (see above), `transfer_aspera.faspex_url`,
  `transfer_nbia.collection`/`.site`, `transfer_wp.wp_media_file_id`,
  `transfer_gc`, plus the `transfer_recordset` junction
  (`retriever_manifest_file_id`). Most also have `published`/`"public"` booleans.
- **New trigger: `notify_transfer_queued()`** — fires
  `pg_notify('idc_transfer_channel', dataset_release_transfer_id)` on
  `dataset_release_transfer` INSERT or UPDATE OF `transfer_status`, when the
  new status is `'queued'`. This is the **kickoff mechanism** for the
  **Go daemon** (Quasar's) that picks up queued transfers and processes them —
  populating per-file rows, uploading to GCS, updating status. Despite the
  channel name it is not IDC-exclusive: `dataset_release_transfer` covers all
  destinations and the trigger has **no destination filter**, so it fires on
  *any* transfer reaching `queued`.
- `dataset_release_transfer.transfer_status` confirmed via column comment:
  `draft, queued, in_progress, success, failed` (matches frontend
  `STATUS_LABELS`).

## Use cases to cover

Test/validation matrix for the IDC transfer flow. "Collection" / "Analysis
Result" below are `dataset_type` values; the thing being submitted is always a
**dataset release**.

1. Dataset (type Collection), single recordset, new — test dataset: **pseudo midi**
2. Dataset (type Collection), multiple recordsets, new — test dataset: **midi-b**
3. Dataset (type Analysis Result), single source collection, new — **TBD**
4. Dataset (type Analysis Result), multiple source collections, new — **TBD**
5. Dataset (type Collection), single recordset, version update — pseudo midi
6. Dataset (type Collection), multiple recordsets, version update — midi-b
7. Dataset (type Analysis Result), single source collection, version update — **TBD**
8. Dataset (type Analysis Result), multiple source collections, version update — **TBD**
9. Metadata-only update — a dataset-level field changes (e.g. species
   correction), no file or clinical changes; only the dataset manifest ships,
   file and clinical manifests unchanged from the prior version — **TBD**
10. Clinical-only update — only clinical files change (added/revised/dropped),
    no imaging or dataset-metadata changes; only the clinical manifest (+ its
    new/changed files in `clinical/`) is regenerated, file and dataset
    manifests unchanged — **TBD**

## Manifest generation

Three manifests — **dataset** (DOIs, titles, status, licensing, citations),
**imaging** (hashes, UIDs, collection name), and **clinical** (links to
tabular clinical data).

**Terminology:** "dataset" names the manifest's own subject/record; "collection"
refers only to the external TCIA collection (`collection_name`, the collection
DOI, TCIA Collection Manager) or the `Collection` value of `dataset_type`.

**Shared across all manifests:**

- **Generated when:** at **transfer initialization** — when curators first
  initialize the transfer.
- **Ordering:** IDC ingests manifests in **submission order**. IDC releases on a
  fixed schedule, so multiple TCIA releases of a dataset can land before IDC
  goes live with them.

---

## 📄 **DATASET MANIFEST**

Carries **dataset-related metadata** (abstract, program, licensing, etc.) — a
separate manifest because the timing of dataset metadata gathering won't always
align with dataset submission to IDC.

- **Format:** CSV, one row.
- **Delivery:** a **Go daemon** (Quasar's) polls for queued items and pushes
  accordingly, kicked off by the `notify_transfer_queued()` trigger when
  `transfer_status` goes to `queued`.
- **Licensing:** ⚠ **superseded 2026-09-09.** License *was* modeled at the
  recordset level (`recordset.license_id` → `recordset_license`), but that table
  was **dropped 2026-09-01 — licensing is WordPress's to own**. There is no
  license column in Posda at all any more. See *Licensing* below for what
  replaced it.

**Sources.** This manifest draws from **two** places (NBIA was a third; see
`dataset_tooltip` below):
1. **WordPress / CM** — most fields, via `wp_object_map` → `wp_get`. This now
   includes the `license_*` triple.
2. **Posda** — ✅ `dataset_version` ← `dataset_release.release_number`,
   `dataset_version_date` ← `dataset_release.release_date` (both implemented
   2026-08-25; they previously read WordPress, which is not updated until
   dissemination and so is stale at manifest time), and ✅ `dataset_version_doi`
   ← `dataset_release.release_doi` (2026-09-09).

### Licensing — resolved 2026-09-09

`recordset_license` is gone, so the three `license_*` fields are sourced from
WordPress like the rest of the manifest. WP carries license **per download**, as
`data_license` — and it is a **plain string** (`"CC BY 4.0"`), not a post
relation, so it has to be matched against the License post list by title.

The chain, implemented as `_transfer_licenses()` in `distribution.py`:

```
transfer_recordset → recordset_release → recordset
  → wp_object_map ('recordset' → 'download')
  → download.data_license  (a string)
  → License post (matched on title)
```

**Scoped to the transfer's recordsets**, not to every `collection_downloads`
entry on the mapped collection — so the manifest reports the licensing of what
this package actually ships. This keeps the spirit of the original
"derive from the recordsets" decision (2026-07-17) while sourcing the values
from WordPress. Every recordset is 1:1 WP-download-mapped today; a recordset
that is not yet mapped contributes no license rather than failing generation,
matching the clinical manifest's best-effort CM lookups.

**Field mapping** — a WP License post carries `title`, `slug`, `license_label`
and `license_url`:

| Manifest field | WP source | Note |
|---|---|---|
| `license_short_name` | License post `title` | also the match key for `data_license` |
| `license_long_name` | License post `license_label` | the coarser policy name |
| `license_url` | License post `license_url` | |

⚠ `license_label` is **not** unique — five of the nine licenses share
`"NIH Controlled Data Access Policy"` — which is exactly why it is the long name
and never the match key. WordPress has no true long-form license name (there is
no "Creative Commons Attribution 4.0 International" anywhere), so for the CC
licenses short and long come out identical; for `tcia-limited` they differ
usefully (`TCIA Limited` / `NIH Controlled Data Access Policy`).

**Match reliability — surveyed 2026-09-09 against all 925 CM downloads.** Ten
distinct `data_license` values exist; **nine match a License post title exactly**
(901 downloads). The tenth is the literal string `"False"` on 24 downloads —
WordPress serializing an unset ACF field, i.e. *no license chosen*, not a
license named "False". The generator filters it, or it would ship to IDC as one.

**Multi-license collapse rule (settled 2026-09-09):** distinct licenses are
**pipe-joined and index-aligned** across all three fields, matching how
`cancer_types` / `species` / `program` already handle multi-value. Sorted, since
the CSV is content-addressed by MD5 and an unstable order would fork the file on
every regeneration. An unmatched `data_license` string still populates
`license_short_name`; only the fields that genuinely need the WP post are blank.

**Reading these sources live is fine**, because manifests are generated at
**transfer initialization** — before the Go daemon is ever involved. Posda does
all the sourcing at generation time and writes a static CSV; the daemon only
*transports* the finished files and never reads WP/CM, Posda, or NBIA itself.

**Fields:**

| Field | Meaning | In impl? |
|---|---|---|
| `post_id` | WordPress post id | ✅ |
| `dataset_slug` | WordPress slug | ✅ |
| `dataset_type` | WordPress post type | ✅ |
| `dataset_doi` | TCIA collection DOI | ✅ |
| `dataset_version_doi` | DOI for this specific dataset version [^1] — **Posda** `dataset_release.release_doi` | ✅ 2026-09-09 |
| `dataset_short_name` | Collection / Analysis Result short name [^2] | ✅ |
| `dataset_title` | The dataset title | ✅ |
| `dataset_status` | Dataset status (blank for analysis results) | ✅ |
| `dataset_version` | Dataset version number — **Posda** `dataset_release.release_number` | ✅ |
| `dataset_version_date` | Current dataset version date — **Posda** `dataset_release.release_date`, `YYYY-MM-DD` | ✅ |
| `dataset_url` | TCIA collection URL | ✅ |
| `dataset_tooltip` | Tooltip/short description — source TBD [^3] | ❌ needs adding (column emitted empty) |
| `cancer_types` | Cancer types represented in dataset | ✅ |
| `supporting_data` | Supporting data found in dataset | ✅ |
| `species` | Species represented in dataset | ✅ |
| `cancer_locations` | Cancer locations represented in dataset | ✅ |
| `program` | Program (community, etc.) | ✅ |
| `abstract` | NBIA short description | ✅ |
| `citation` | TCIA collection version citation (Data Citation only) | ✅ |
| `license_url` | License URL — **WP** License post `license_url` | ✅ 2026-09-09 |
| `license_long_name` | License long name — **WP** License post `license_label` | ✅ 2026-09-09 |
| `license_short_name` | License short name — **WP** License post `title` | ✅ 2026-09-09 |

[^1]: **TCIA's DOI for TCIA-sourced datasets, IDC's own DOI for IDC-sourced
    datasets**. ⚠ TCIA has not worked out the logistics of *generating*
    versioned DOIs — the capability is there, the process is not, and IDC uses
    TCIA's dataset-level DOI today. → *Current model*, release-DOI caveat.
[^2]: **⚠ Pending confirmation (2026-07-30 meeting):** whether this correctly
    maps to the public-facing TCIA collection short name — Michael to verify
    against real examples.
[^3]: **Blocked on a source (2026-09-09).** The tooltip's only source was the
    NBIA API (`getCollectionDescriptions?collectionName=<collection_short_title>`,
    per Bill 2026-07-22), and **we are eliminating our use of NBIA**. The field
    has not been rehomed anywhere else yet, so the generator emits the column
    **empty** rather than omitting it — IDC parses a fixed header, so a missing
    column is a breaking change where an empty cell is not. Verified the NBIA
    endpoint does still answer for `Pseudo-PHI-DICOM-Data`; it is the dependency
    we are dropping, not the data.

**As implemented (2026-07-16)** — from `generate_idc_dataset_manifest`
(`../oneposda/.../routes/distribution.py`, `POST /transfers/{id}/idc/
dataset-manifest/generate`):

- **Format:** CSV (via `csv.DictWriter`), **one row**.
- **Source:** the **WordPress object** mapped to the dataset via `wp_object_map`
  (`posda_object_type = 'dataset'` → `collection` or `analysis_result`), fetched
  live with `wp_get`. Fails 422 if no WP object is
  mapped. Multi-value fields (cancer types, species, etc.) are pipe-joined;
  `citation` keeps only `citation_type = 'Data Citation'` entries.
- **Persistence:** writes the CSV to file storage, upserts a `file` +
  `downloadable_file`, and sets `transfer_idc.dataset_manifest_file_id`.

**Updated 2026-09-09** — the generator now also reads Posda (`release_doi`) and
resolves licensing through `wp_object_map` → downloads → License posts. Two
columns were added to the CSV (`dataset_version_doi`, `dataset_tooltip`) plus
the three `license_*` fields. ⚠ **This changes the manifest header IDC parses** —
tell Bill before the next submission.

**Open questions specific to this manifest:**
- `dataset_tooltip` needs a non-NBIA source before it carries anything. [^3]
- Confirm the `license_short_name` / `license_long_name` mapping with IDC —
  WordPress has no true long-form license name, so for the CC licenses both
  fields come out identical.

---

## 📄 **IMAGING MANIFEST**

Carries the bulk of file-related metadata (DOIs, UIDs, hashes), deposited in
the GCS bucket alongside the release data for IDC ingestion (see **Bucket
layout**).

- **Format:** CSV — final, no JSON variant.
- **Content scope:** the DICOM instance data *deposited* is only files **new or
  revised** in the release, but the manifest itself lists **all** file info for
  the dataset being submitted — full picture even though only deltas ship.

**Dataset-level fields:**

| Field | Meaning | In impl? |
|---|---|---|
| `dataset_hash` | MD5 of the concatenation of patient hashes, ordered by hash | ✅ |

**Per-instance fields:**

| Field | Meaning | In impl? |
|---|---|---|
| `collection_name` | TCIA collection short name — always a collection, never an analysis result (an analysis result's DICOM carries the collection it points at) — **Posda** `ctp_file.project_name`, i.e. `(0013,"CTP",10)` | ✅ 2026-10-29 |
| `patient_id` | DICOM Patient identifier | ✅ |
| `patient_hash` | MD5 of concatenation of study hashes, ordered by hash | ✅ |
| `study_instance_uid` | DICOM Study instance UID | ✅ |
| `study_hash` | MD5 of concatenation of series hashes, ordered by hash | ✅ |
| `series_instance_uid` | DICOM Series instance UID | ✅ |
| `series_hash` | MD5 of concatenation of instance hashes, ordered by hash | ✅ |
| `sop_instance_uid` | DICOM SOP instance UID | ✅ |
| `instance_hash` | MD5 of the DICOM instance | ✅ |
| `relative_file_url` | Instance file path relative to the manifest | ✅ 2026-10-29 `./imaging/<digest>` |
| `posda_file_id` | Posda `file_id` of the instance | ✅ |

**`relative_file_url` form:** per-instance paths are **relative to the manifest's
own location**, dot notation (e.g. `./imaging/bar.dcm`) — never absolute GCS URLs.
It is **computed independently** at manifest-generation time, *not* derived from
`transfer_file.file_dest_url` or `base_gcs_url`.

Why: the package (blobs + manifest) is copied first to a bucket in the
`idc-submission` project — **outside IDC's security boundary** — and then again
into a bucket in a project **inside IDC's boundary**. Absolute URLs change across
that ETL move; relative ones don't. This implies the manifest and its blobs
travel together as one relocatable package.

**As implemented** — from `generate_idc_imaging_manifest`
(`../oneposda/.../routes/distribution.py`, `POST /transfers/{id}/idc/
imaging-manifest/generate`):

- **Format:** CSV (via `csv.DictWriter`).
- **One row per instance**, ordered patient → study → series → SOP. No separate
  top-level header block; `dataset_hash` is repeated on every row (`CROSS JOIN`).
- **Columns emitted (in order):** `dataset_hash`, `collection_name`,
  `patient_id`, `patient_hash`, `study_instance_uid`, `study_hash`,
  `series_instance_uid`, `series_hash`, `sop_instance_uid`, `instance_hash`,
  `relative_file_url`, `file_id`.
- **`collection_name`** is per file, from `ctp_file.project_name` via a **LEFT**
  join — an inner join would drop the file and change `dataset_hash`. A missing
  row or blank value is emitted **empty, not refused**; the generate response
  reports the count as `missing_collection_name` so the UI can warn before
  queueing. See *Where `collection_name` can be empty* below.
- **`relative_file_url`** is `'./imaging/' || digest`, computed in the query —
  the same path the fan-out writes to `transfer_file.file_dest_url`, without
  reading it.
- **Hashes computed at generation time** (not read from storage), bottom-up via
  `md5(string_agg(... ORDER BY ...))`: `series_hash` ← instance `digest`s;
  `study_hash` ← `series_hash`es; `patient_hash` ← `study_hash`es;
  `dataset_hash` ← `patient_hash`es. `instance_hash` = `file.digest`.
- **Scope filter:** `IDC_IMAGING_PREDICATE`, i.e. **any DICOM**, whatever
  recordset type holds it *(changed 2026-08-25 — was
  `recordset_type_name = 'Radiology Images' and f.is_dicom_file = true`)*. See
  [TRANSFER_DAEMON.md](TRANSFER_DAEMON.md) → *IDC content predicates*.
- **Persistence:** writes the CSV to file storage, upserts a `file` +
  `downloadable_file`, and sets `transfer_idc.imaging_manifest_file_id`.

All spec fields are implemented; `posda_file_id` is emitted in code as
`file_id` (renaming it changes the header IDC parses — check with Bill first).

Verified 2026-10-29 against a 1,693-file local timepoint in a rolled-back
transaction: all rows kept, every `relative_file_url` matches its hash, and
`dataset_hash` is identical with and without two files' CTP data removed (those
two come out with an empty `collection_name`, count 2). Not yet exercised over
HTTP.

### Where `collection_name` can be empty

Lots of files will arrive without group 13 tags, so this is expected, not
exceptional. **Catching it belongs in the Posda curation workflow**, before the
release module — curators edit the activity to add the tags and reimport into
the release. The manifest's empty value + count is the backstop. Not built.

`ctp_file` is written only by the DICOM indexer — `Posda::DB::DicomIod::Import`
(the live Perl `FastFileProcessWorker`) and its port `posda/ingest/iod.py`
`_insert_ctp` (PR #436, on `master`). Routes to no row or a blank project:

1. **No group 13 block** — anything that bypassed CTP: direct/API imports from
   other sources, Posda-generated DICOM (SEG, RTSTRUCT, SC —
   `AdHocSecondaryCaptureConverter.pl` stamps CTP 10–12 itself for this reason).
2. **An edit deleted CTP 10.** Every edit is a new file, indexed from its own
   tags; the generic editors will delete it if told to. `ApplyDispositions`
   only deletes CTP 11/12 (why local `site_name` is NULL); CTP 10–14 are `K` in
   the private tag KB.
3. **Only CTP 15 / 50 present** — the indexer's guard tests 10–14 only.
4. **Creator element missing or not exactly `CTP`** — the lookup is by owner, so
   `(0013,1010)` can hold a good value and still read as absent. Confirmed on a
   test file in both ingests.
5. **No SOP Class UID / DICOMDIR** — the import is never called (the preflight
   already refuses on the missing `file_sop_common`).
6. **Perl only, inferred:** the worker runs DBI with AutoCommit on and
   RaiseError off, so a failed `ctp_file` insert (e.g. invalid UTF-8 in a CTP
   value) is a stderr warning and indexing carries on without the row.

In cases 4 and 6 the tags *are* present, so "add the group 13 tags" is the
wrong instruction — a curation-side check should read the files' tags, not
just `ctp_file`.

⚠ **PR #436 bug, reported to its developer 2026-10-29:** the Python ingest keeps
VR `UN` for private tags in explicit-VR files (the private dictionary's `LO` is
used only when the VR is missing), decodes them as bytes, and psycopg2 stores
them as hex text — `'\x50736575…'` for `Pseudo-PHI-DICOM-Data`. Not blank, so
neither the count above nor an emptiness check catches it, and it would ship as
`collection_name`. The KB records CTP tags observed as `UN` in real files. Perl
reads the same file correctly. Reproduced with pydicom 3.0.2 against
`origin/master`'s ingest; implicit-VR files are unaffected.

### Checked against IDC's published data (2026-12-17)

Posda's live releases were compared with what IDC already serves, to confirm
our hashes and find datasets whose files differ. Pick up here when working on
confirming counts.

**IDC's side.** IDC publishes per-instance metadata in BigQuery as
`bigquery-public-data.idc_current.dicom_all` (one dataset per release:
`idc_v1`, `idc_v2`, …). It has `instance_hash`, `series_hash`, `study_hash`,
`patient_hash`, `collection_hash`, `Source_DOI`, `Versioned_Source_DOI`,
`analysis_result_id` (set only for third-party analysis results), and
`*_init_idc_version` / `*_revised_idc_version` at each level. Its hashes are
built the way ours are: the MD5 of each file, then each level is the MD5 of its
children's hashes, sorted and joined (IDC's `etl_flow` repo,
`ingestion/utilities/m2m_gen_hashes_sql.py`). Above the series, IDC's hashes
include everything it holds for that patient, analysis results with their own
DOIs included, so study, patient and collection hashes can differ from ours even
when the files match. Series hashes are the fair comparison.

**How to run it.** The data is public, but a query must run under a Google
Cloud project of your own. Don't use `idc-dev-etl` or the MIDI project; a free
BigQuery sandbox project works. Match by DOI (`lower(Source_DOI)` =
`lower(dataset.dataset_doi)`) rather than `collection_id`, so analysis results
with their own DOIs stay out.

The quick test is one fingerprint per dataset: the MD5 of its sorted series
hashes, computed from each side.

BigQuery:

```sql
with s as (
  select distinct lower(Source_DOI) as doi, SeriesInstanceUID, series_hash
  from `bigquery-public-data.idc_current.dicom_all`
  where lower(Source_DOI) in ('10.7937/k9/tcia.2016.f7ppnpnu')  -- DOIs to check
)
select doi, count(*) as series,
       to_hex(md5(string_agg(series_hash, '' order by series_hash))) as fingerprint
from s group by doi order by doi;
```

Posda (same series-hash rule as `generate_idc_imaging_manifest`):

```sql
with files as (
  select distinct drr.dataset_release_id, f.file_id, f.digest, fs.series_instance_uid
  from dataset_release_recordset drr
  join recordset_release_file rrf on rrf.recordset_release_id = drr.recordset_release_id
  join file f                     on f.file_id = rrf.file_id and f.is_dicom_file is true
  join file_series fs             on fs.file_id = f.file_id
  where drr.dataset_release_id in (233)  -- dataset releases to check
),
s as (
  select dataset_release_id, series_instance_uid,
         md5(string_agg(digest, '' order by digest)) as series_hash
  from files group by 1, 2
)
select lower(d.dataset_doi) as doi, d.dataset_name, count(*) as series,
       md5(string_agg(s.series_hash, '' order by s.series_hash)) as fingerprint
from s
join dataset_release dr on dr.dataset_release_id = s.dataset_release_id
join dataset d          on d.dataset_id = dr.dataset_id
group by 1, 2 order by 1;
```

Equal fingerprints mean every file in the dataset is byte-identical on both
sides. For a mismatch, list per series on both sides (patient, series UID, file
count, series hash) and compare the rows.

**Results.** Run on production against the 25 smallest live datasets with
DICOM files (500–20,000 files):

| Result | Datasets |
|---|---|
| **Fingerprints match** (15 datasets, 5,354 series, 28,276 files) | CPTAC-PDA-, CPTAC-UCEC-, CPTAC-CCRCC-Tumor-Annotations; MIDRC-RICORD-1C; QIBA-VolCT-1B; TCGA-READ; TCGA-THCA; B-mode-and-CEUS-Liver; PDMR-997537-175-T, PDMR-BL0293-F563, PDMR-833975-119-R; RIDER PHANTOM PET-CT; RIDER Breast MRI; CC-Radiomics-Phantom; QIN PET Phantom |
| **File counts differ** | Prostate-3T (Posda 1,161, IDC 1,258); DICOM-SR-Breast-Clinical (Posda 2,490, IDC 1,292 across four collections) |
| **Not in IDC under the dataset's DOI** | AHEP0731-, CPTAC-HNSCC-, ACRIN 6685-, ARAR0331-, A091105-, AREN0532-Tumor-Annotations; DICOM-Glioma-SEG; NRG-1308 |

Every dataset whose file count matched also matched on hashes, so the
series-hash method agrees with IDC's.

**Prostate-3T is missing five patients.** Its 59 other series match on count and
hash. Posda's release has none of `Prostate3T-03-0001` to `-0005` (one series
each, 97 files), and Posda has no `file_series` rows for those five series UIDs,
so they were never imported. They are original TCIA data, not a third-party
addition: IDC lists them under the collection's own DOI, with no
`analysis_result_id`, MR, added in IDC v2 like the rest, and TCIA's page gives
64 patients and 1,258 images, matching IDC. The release also holds two non-DICOM
files with no series. Until the five are imported, the release is incomplete,
and its imaging manifest would leave them out.

**Still open:**
- Import the five Prostate3T-03 patients; check NBIA first for where they are.
- Compare DICOM-SR-Breast-Clinical series by series.
- Older versions can't be compared yet: Posda holds only each dataset's current
  release (from the release ETL). B-mode-and-CEUS-Liver is a candidate once
  older releases exist, since IDC's copy changed between v5 and v9.
- Study, patient and dataset hashes, and an actual generated
  `imaging_manifest.csv`, were not compared.
- Extend the check to every live dataset, not only the small ones.
- RIDER Lung CT, the first candidate, isn't in Posda. IDC holds it as 63 series
  from v2 plus 873 series added in v19.

---

## 📄 **CLINICAL MANIFEST**

Lists the clinical (tabular supporting-data) files included in this release.
Populates `transfer_idc.clinical_manifest_file_id`. **Scoped per-dataset** (one
clinical manifest per dataset release), not a single global manifest across all
collections/analysis results.

**⚠ Superseded (2026-07-30 meeting)** — clinical files are no longer just
linked on WordPress; they're now handled **the same way as imaging files**:

- **Manifest mirrors the imaging manifest's completeness rule:** if a clinical
  manifest is present for a version, it's **complete** (full picture of every
  clinical file for the dataset, same as the imaging manifest's "lists all file
  info even though only deltas ship" rule); if **absent**, no clinical files
  changed in this release.
- **Content is now files, not just links:** new/changed clinical files are
  **dropped into the bucket** (a dedicated `clinical` subfolder, alongside the
  `imaging` subfolder — see *Bucket layout*), which is what enables
  **hash generation** and lets clinical files be handled consistently with
  imaging files instead of as a special link-only case.
- **Status: implemented 2026-08-25** (`POST /transfers/{id}/idc/clinical-manifest/generate`
  / `generate_idc_clinical_manifest`), replacing the stub. Sources the file rows
  from **Posda**, not a live CM read — by transfer time the clinical files have
  already been pulled in and QC'd, so the transfer's recordsets are the record of
  what ships. Selection is `is_dicom_file is not true` with **no** file-type
  filter: Posda's `file.file_type` is a libmagic description ("ASCII text, with
  CRLF line terminators") and cannot distinguish CSV, so the spec's stage-2
  filter has no Posda equivalent; per-recordset destination assignment is the
  selection mechanism instead. CM columns are fetched per recordset via
  `wp_object_map` and are best-effort — failures are returned in
  `wp_lookup_failures`, not fatal. See [CYCLE_WIZARD.md](CYCLE_WIZARD.md) 6.5.
- **✅ Timing risk resolved 2026-08-25 — WordPress takes precedence.** The
  original worry was that CM might not be live at generation time. The sharper
  version, raised in review: the Posda clinical file is often an **update** of
  what CM already holds.
  - **The content is safe either way.** Clinical files are deposited in the
    bucket and the manifest carries `relative_file_url` + `file_hash`, so the
    file IDC ingests is correct whatever state CM is in.
  - **What the gate protects is the CM-sourced *metadata* columns** —
    `download_slug`, `download_id`, `date_updated`, `download_title`,
    `download_type`, `download_url` are read live from CM at generation time.
    Generating before CM is refreshed ships a *current file described by the
    previous version's metadata*: a stale `date_updated`, and a `download_url`
    resolving to a file that does not match the accompanying `file_hash`.
    Nothing in the manifest looks wrong, which is what makes it worth gating.
    Checking that the CM download merely *has a file attached* is **not
    sufficient**: the stale file is attached too.
  - ⚠ **The gate is therefore a provenance guarantee, not a data-correctness
    one**, and it is worth revisiting whether that justifies blocking the IDC
    transfer on the WordPress one. `download_url` is the odd field out: every
    other column either describes the deposited file or identifies the CM
    record, while `download_url` points at a *different copy* that can drift.
    **If IDC does not use it, dropping the field removes the mismatch and most
    of the reason for the gate** — needs an answer from Bill.
  - **The gate is the WordPress transfer for the same dataset release having
    `transfer_status = 'success'`** — WordPress is `default_display` for these
    recordsets, so the file reaches CM first and the manifest is then generated
    from current metadata. Implemented as `_wp_precedence_block()` in
    `distribution.py`, enforced on **clinical-manifest generation** (422
    `WP_TRANSFER_REQUIRED`, naming the recordsets).
  - **Queueing is gated separately, on manifests existing**
    (`_idc_manifest_state()` → 422 `MANIFESTS_REQUIRED`), which makes the
    WordPress ordering **transitive**: *WP delivers → CM current → clinical
    manifest generates → IDC has its manifests → IDC can queue.* An earlier cut
    gated queueing on WordPress directly and described IDC as not carrying "its
    own copy" of the file — both wrong. It is one file in one recordset bound
    for two destinations; the only real dependency is that CM holds the current
    version before the manifest is built from its metadata.
  - **Scoped to IDC transfers, and only when the transfer carries non-DICOM
    files whose `default_display` destination is WordPress.** Other destinations
    carry their own copy of the file and have no such ordering — and without the
    IDC scoping the **WordPress transfer blocked on itself**, which made the gate
    impossible to satisfy (caught in testing, fixed).
- **Clinical-only changes:** per-dataset scoping means a release where only
  clinical data changed ships the **dataset manifest plus** the clinical
  manifest and its new/changed files; the imaging manifest is absent. The
  dataset manifest goes along because it is what identifies the version folder
  — see *Bucket layout & versioning*.
- **Dataset-level identification is derived from the dataset manifest** in the
  same version folder — consistent with how the imaging manifest already works —
  so no redundant dataset-identifying fields are needed on the clinical
  manifest itself.

**What counts as "clinical data"** (per Bill, 2026-07-22) — note this stretches
the usual definition of *clinical*; it is really "tabular supporting data."
Selection is a two-stage filter over **Collection Manager downloads**:

1. **By `download_type`** — keep downloads whose `download_type` includes any
   combination of:
   - `clinical data`
   - `image annotations`
   - `other`
2. **By `file_type`** — a CM download's `file_type` is a **list**; keep those
   including one or more of **CSV**, **TSV**, **XLS**, or **XLSX**.

Then **a human decides which of the surviving downloads are actually relevant** —
this is a curator judgement call, not a pure rule. Any implementation needs to
surface candidates for selection rather than auto-including everything.

**Fields (updated 2026-07-31)** — one row per selected CM download. Not the
full CM download object after all — an explicit field list, everything
available from Collection Manager plus what dropping the file into the bucket
enables:

| Field | Meaning | In impl? |
|---|---|---|
| `download_slug` | CM download's slug | ✅ CM |
| `download_id` | CM download's WordPress post ID | ✅ CM |
| `date_updated` | CM download's last-updated date | ✅ CM |
| `download_title` | CM download's display title/label | ✅ CM |
| `file_type` | CM `file_type` (CSV / TSV / XLS / XLSX) | ⚠ filename extension — Posda has no CM-style file_type |
| `file_name` | Original file name | ✅ Posda |
| `download_size` | File size | ✅ Posda (bytes) |
| `download_size_unit` | Unit for `download_size` (e.g. KB/MB) | ✅ always `B` |
| `download_url` | Link to the file's original location on WordPress/CM | ✅ CM |
| `download_type` | CM `download_type` (`clinical data` / `image annotations` / `other`) | ✅ CM |
| `file_hash` | Hash of the deposited file — same idea as the imaging manifest's `instance_hash`, only possible now that clinical files are dropped into the bucket | ✅ `file.digest` |
| `relative_file_url` | Path relative to the manifest, dot notation — same scheme as the imaging manifest's field of the same name | ✅ `./clinical/<name>` |
| `posda_file_id` | Posda `file_id` once the clinical file is imported | ✅ Posda |

Open follow-ups on this:
- **Field list still open-ended** — flagged as "[others?]" when drafted; add
  more if Collection Manager exposes other useful download attributes.
- Is the relevance decision (which downloads are "actually relevant") recorded
  anywhere (per transfer? per dataset?), or re-made each time a manifest is
  generated?
- `download_type` matching — substring/"includes" or exact set membership, and
  is it case-sensitive?
- Software changes needed: emit this field list (not the full CM object) in
  the clinical manifest output.

## Bucket layout & versioning

A **single** Google Cloud bucket, keyed by dataset then version:

```
gs://posda_submit/
  <dataset>/
    <version>/
      <manifests: dataset, file, clinical>
      imaging/        <-- DICOM blobs
      clinical/       <-- clinical/tabular files (2026-07-30 meeting — see Clinical manifest)
```

**⚠ Folder rename (2026-07-30 meeting):** the imaging blobs folder is now
named **`imaging/`** (previously `files/`), alongside a new **`clinical/`**
subfolder for clinical files — both are peers under the `<version>` folder,
same level as the manifests.

Manifest filenames are **fixed** — `dataset_manifest.csv`, `imaging_manifest.csv`,
`clinical_manifest.csv` — always directly under the `<version>` folder, per
Bill (2026-07-24).

**URL scheme — one absolute anchor, everything else relative:**

| Value | Form | Example |
|---|---|---|
| `transfer_idc.base_gcs_url` | **Absolute** GCS URL to the package | `gs://posda_submit/<dataset>/<version>` |
| `relative_file_url` (imaging manifest) | Relative to the manifest, `./` notation | `./imaging/foo.dcm` |

No manifest-to-manifest URL fields (e.g. `file_manifest_url`,
`clinical_manifest_url`) are needed — see *Decisions log*, 2026-07-24.

Because the manifests are relocated as a unit and contain **only** relative
references, moving the package across buckets/projects during ETL means updating
`base_gcs_url` alone — no manifest is rewritten. That is the whole point of the
relative scheme.

**Versioning:**
- **No sub-versioning within a release cycle.** While a version folder is still
  `Draft`, corrections **overwrite it in place** — there is no `1.1`/`1.2`
  staging sequence. Once the folder is marked `Ready for processing` **and
  ingested by IDC**, a further change requires a new version number.
  - The boundary is **ingestion**, not "marked ready" — a correction to a folder
    that is `Ready for processing` but not yet picked up is still an in-place
    overwrite. ⚠ What that leaves undecided is the mechanics
    (delete-and-recreate vs. reset `status.json`) and how the overwrite
    interacts with the per-version mutex, since Posda has released the lock by
    then. → *Pending confirmation*, below.
- **The dataset manifest ships in every version**, even when byte-identical to
  the prior version's. It is the version folder's **identity record**: the
  imaging and clinical manifests deliberately carry no dataset-identifying
  fields and rely on it, so a folder without it leaves IDC inferring identity
  from the bucket path — exactly what the relative-URL scheme exists to avoid.
  "Absent means nothing changed" therefore applies to the **imaging and clinical
  manifests only**.
  - ⚠ This makes byte-stable regeneration load-bearing: an unchanged dataset
    manifest must regenerate to a **byte-identical** CSV, or the
    content-addressed `file` row forks on every version. The sorted,
    index-aligned `license_*` fields are what deliver that.
- **Metadata-only changes** (e.g. species, cancer type) ship via the **dataset
  manifest alone** — no file *or* clinical manifest needed if those are
  unchanged (2026-07-30 meeting — extends the original file-manifest-only
  framing to clinical too).

**Pending confirmation (2026-07-30 meeting):**
- **Up-versioning mandate:** whether *every* change — including metadata-only
  or clinical-only updates — should require an up-version, to simplify
  software logic. The current build assumes up-versioning for any change;
  Michael is leaning toward requiring it, not yet finalized.
- **Resubmission to an already-published version folder:** still open whether
  the software should delete-and-recreate that folder, or just reset its
  `status.json` (see *Bucket sync & status file*) back to
  `"Ready for processing"`.

**Deferred / out of scope for now:**
- **YAML / IDC Comet PR workflow** — the team will *not* commit to updating IDC
  Comet YAML files now; possible future-quarter task.
- **Per-collection buckets and a dedicated GCP project** — a single shared
  bucket is sufficient. Whether a dedicated GCP project is needed to allow
  per-collection bucket creation stays open, but isn't needed yet.

### Bucket sync & status file (Slack thread w/ Bill Clifford, folded in 2026-07-31)

**Problem:** a dataset might miss the deadline / not be ready to ingest by the
time IDC's ETL comes looking, and separately, Posda writing to the bucket can
race with IDC copying it across the security perimeter. Need a per-version
readiness signal, not just a race-avoidance lock.

**Proposal — `status.json` per dataset *version*** (i.e. in the
`<dataset>/<version>/` folder alongside the manifests — see *Bucket layout*),
**not** a single index file at the bucket root. IDC ignores any version whose
status isn't `"Ready for processing"`.

**States** (Bill's original four, plus `Errored` added later in the thread):
- `Draft`
- `Ready for processing`
- `Processing`
- `Processed`
- `Errored` — when IDC finds a problem mid-processing, it sets status to
  `Errored` (not back to `"Ready for processing"`) so Posda can tell "this
  needs fixing" apart from "this was never submitted yet," then query
  specifically which items errored, fix them, and set status back to
  `"Ready for processing"` itself.

**Ownership sequence** (one mutex **per dataset version**, not per-bucket —
avoids a lock on a version already "Ready for processing" blocking work on a
separate version being drafted next, if that scenario turns out to be real):
```
Posda:  acquire lock → status = Draft → ... finish curating ...
        → status = "Ready for processing" → release lock
IDC:    acquire lock → status = "Processing" → process
        → status = "Processed" (or "Errored" on a problem) → release lock
Posda:  (on Errored) fix the flagged items → status = "Ready for processing"
```
**No full state-transition diagram drawn yet** — Bill flagged this as still
needed, not done.

⚠ The status values above are **exact, case-sensitive JSON literals** — IDC
string-compares them. `"Ready for processing"`, not `"ready to process"`.

**Mutex mechanism — corrected 2026-09-08.** GCS conditional-write lock, one
object per dataset version. ⚠ **The release described here previously was
wrong**: it said "delete conditioned on the held generation," which reads as if
the generation is snapshotted at acquire time and omits the ownership check
entirely. Bill re-inspected the original Gemini-generated code, confirmed
`release_gcs_mutex` was bogus, and shared corrected functions plus a test. The
contract is:

- **Acquire** — `upload_from_string(f"Locked by {worker_id}",
  if_generation_match=0)`: atomic create-if-absent. `PreconditionFailed` means
  someone holds it. Retry loop with exponential backoff (`0.5 * 2**attempt`) up
  to `max_retries`, returns bool. No internal timeout.
- **Release** — the order is the whole point:
  1. `download_as_text()` — this also snapshots `blob.generation` locally.
  2. **Verify ownership**: content must equal `Locked by {worker_id}`. If not,
     abort and return False. *This step is the fix* — without it a worker can
     delete a lock it does not hold.
  3. `delete(if_generation_match=blob.generation)` — guarded against the blob
     having changed between the read and the delete.

**Semantics his test pins down** (behavioral spec, worth treating as such):
- A second worker cannot acquire a held lock.
- A non-owner's release is refused — no lock stealing.
- After the owner releases, acquire succeeds again.
- **Re-acquiring a lock you already own fails.** The mutex is *not* reentrant;
  callers must not read "already mine" as success.
- If a third party force-deletes the lock blob and re-acquires, the original
  owner's release fails on the ownership check rather than deleting the new
  holder's lock — the intended safe outcome.

**Open items from this thread:**
- Finalize the state list + actually draw the transition diagram (including
  the `Errored` path).
- **No lease / TTL.** A crashed holder holds the lock forever; nothing expires
  it or takes it over. Same class of problem as the daemon's missing lease —
  see [TRANSFER_DAEMON.md](TRANSFER_DAEMON.md) *Model gaps* — and one answer
  should serve both. Who breaks a stale lock, after how long, by what
  mechanism? Currently nobody, ever.
- **Ownership is a content-string compare**, so `worker_id` must be unique per
  holder and stable across a process's lifetime. See
  [TRANSFER_DAEMON.md](TRANSFER_DAEMON.md) *`status.json` and the bucket mutex*
  for what Posda uses.
- **The reference implementation is Python; our holder is Go.** The transfer
  daemon is Posda's only bucket writer, so Bill's code is a spec to port, not
  code we adopt.
- Confirm whether "draft next version while current version is ready/being
  processed" is a real scenario worth the per-version (vs. per-dataset)
  granularity — motivated the per-version choice but isn't confirmed as
  realistic yet.

## Open questions / things to figure out

- **Bucket sync/concurrency:** mechanism settled — `status.json` per dataset
  version + a GCS conditional-write mutex, with the corrected acquire/release
  contract (see *Bucket sync & status file*). What remains open is the
  **stale-lock policy** (no TTL, nobody breaks an abandoned lock) and the
  Posda-side implementation, designed in
  [TRANSFER_DAEMON.md](TRANSFER_DAEMON.md) *`status.json` and the bucket mutex*
  and not yet built.
- Test datasets for use cases 3/4/7/8 (analysis-result cases) — still need
  real examples, not yet picked.
- **Where does the Go daemon live?** Not yet located in the repos — need the
  source location, and confirmation of whether it filters queued transfers by
  destination (the trigger doesn't) and whether one daemon covers all three
  manifests plus the per-file uploads.
- ~~**Multi-license collapse rule**~~ ✅ **settled 2026-09-09:** distinct
  licenses are pipe-joined and index-aligned across the three `license_*`
  fields. → *Dataset manifest → Licensing*
- **Per-file progress/retry UI** — nothing built on `transfer_file`, and no API
  either. One generic surface now covers all destinations.
- **Single-version-per-release-cycle assumption** — needs curator sign-off
  (Michael to confirm with Kirk / wider curator group).
- **Manifest generation is meant to happen at transfer initialization** but the
  impl only exposes explicit `POST .../generate` endpoints — needs wiring in.
- **Up-versioning mandate (2026-07-30 meeting):** whether to require an
  up-version for *every* change, including metadata-only or clinical-only
  ones, to keep software logic simple. Current build assumes this; not
  finalized. → *Bucket layout & versioning*
- **Resubmission to an already-published version folder (2026-07-30
  meeting):** delete-and-recreate the folder, or reset its `status.json` to
  `"Ready for processing"`? Not decided. → *Bucket layout & versioning*
- **Curation-side group 13 check (2026-10-29):** where in the Posda curation
  workflow it runs, and how it tells "no tags" from "tags present but not
  indexed". → *Where `collection_name` can be empty*
- **Manifest-generation warnings in the UI (deferred 2026-10-29):** the imaging
  generate response returns `missing_collection_name`, but
  `useGenerateIdcManifest` / `TransferSettingsForm` only show "manifest
  generated". Other non-blocking notices are likely to come out of generation,
  so design one general shape — e.g. a `warnings` list on every generate
  response, shown as a warning toast — rather than a one-off for this count.
  Also decide whether warnings must persist past the toast (would need storing
  on `transfer_idc` — a schema change).
- **`dataset_short_name` mapping (2026-07-30 meeting):** needs verification
  against real collection examples that it correctly maps to the public-facing
  TCIA collection short name. → *Dataset manifest*

## Decisions log

What was settled and when. The detail lives in the sections above — this is the
record, not the reference.

**2026-07-16 (meeting)**
- Three manifests: **file**, **dataset**, **clinical** — no "collection
  manifest." → *Manifest generation*
- Imaging manifest format is **CSV**, final. → *Imaging manifest*
- `relative_file_url`: paths **relative to the manifest**, dot notation. →
  *Imaging manifest*
- Manifests are generated at **transfer initialization**. → *Manifest generation*
- IDC ingests manifests in **submission order**. → *Manifest generation*
- **Single GCS bucket**, `dataset → version → manifests + files/`. →
  *Bucket layout & versioning*
- **No sub-versioning within a release cycle**; new version number only
  post-release. → *Bucket layout & versioning*
- **Metadata-only changes** ship via the dataset manifest alone. →
  *Bucket layout & versioning*
- Delivery is a **Go daemon** polling queued items. → *Dataset manifest*
- **Deferred:** YAML / IDC Comet PR workflow; per-collection buckets and a
  dedicated GCP project. → *Bucket layout & versioning*

**2026-07-16 (naming)**
- The recordset manifest is renamed the **file manifest** (DB
  `file_manifest_file_id`). "Collection" is reserved for the external TCIA
  collection or the `Collection` value of `dataset_type`. → *Manifest generation*
  — **⚠ renamed again 2026-07-31,** see below.

**2026-07-17**
- Clinical manifest **points at the tabular clinical files on WordPress** and
  links to them. → *Clinical manifest* — **⚠ superseded 2026-07-30:** clinical
  files are now dropped into the bucket like imaging files, not just linked.
- License is **derived from the recordsets** (no dataset-level license column),
  dataset-level value as the starting point. → *Dataset manifest*
  — **⚠ superseded 2026-09-01/09:** `recordset_license` was dropped and
  licensing moved to WordPress. The *scoping* survives (still per-recordset);
  only the source changed. → *Dataset manifest → Licensing*

**2026-07-21**
- The five identical per-destination file tables are **collapsed into one
  `transfer_file`**, hanging off `dataset_release_transfer` instead of the
  destination-specific tables. Destination is derived via
  `dataset_release_transfer.destination_id`; destination *settings* tables stay
  as they are. → *DDL section*

**2026-07-24 (from Bill, Slack)**
- **Imaging manifest:** only `dataset_hash` needs to be a per-instance
  (repeated) field, kept purely for consistency with IDC's existing code.
  `dataset_type` / `dataset_name` / `dataset_doi` are **dropped** from the file
  manifest — IDC will read those from the dataset manifest instead. → *File
  manifest*
- **Clinical manifest stays scoped per-dataset** (one per dataset release), not
  a single manifest covering all collections/analysis results — Bill offered
  the global-manifest alternative (YAML of CM download objects, or a minimal
  `(collection_name, file_url)` list) to handle files added/revised/dropped
  without other dataset changes, but per-dataset scoping already covers that
  case: file and dataset manifests are left unchanged, and only the clinical
  manifest is regenerated. Content is links/URLs only — no need to copy the
  clinical files into the bucket. → *Clinical manifest* — **⚠ "links only"
  superseded 2026-07-30:** clinical files now get dropped into the bucket too;
  the per-dataset scoping/regeneration behavior still holds.
- **No manifest-to-manifest URL fields needed** (`file_manifest_url`,
  `clinical_manifest_url`) — manifest filenames are fixed
  (`dataset_manifest.csv`, `imaging_manifest.csv`, `clinical_manifest.csv`),
  always directly under the `<version>` folder. → *Dataset manifest*, *Bucket
  layout & versioning*
- **New concern raised:** bucket read/write synchronization between Posda and
  IDC during the perimeter-crossing copy — Bill is investigating a
  semaphore/locking approach. → *Open questions*

**2026-07-22 (from Bill)**
- `dataset_tooltip` is sourced from the **NBIA API**
  (`getCollectionDescriptions`), not Collection Manager. → *Dataset manifest →
  Sources*
- **"Clinical data" defined:** CM downloads whose `download_type` includes any of
  `clinical data` / `image annotations` / `other`, **and** whose `file_type` list
  includes CSV / XLS / XLSX — then a human picks the relevant ones. →
  *Clinical manifest*
- **URL scheme:** `base_gcs_url` is the one **absolute** anchor
  (`gs://posda_submit/<dataset>/<version>`); `relative_file_url` and
  `file_manifest_url` are **relative to their manifest**. Relocation updates
  `base_gcs_url` only. → *Bucket layout & versioning*
- `relative_file_url` is **computed independently** at generation time, not
  derived from `transfer_file` / `base_gcs_url`. → *Imaging manifest*
- **Live source reads are fine:** manifests are generated at transfer
  initialization, before the Go daemon runs. Posda does all sourcing and writes
  static CSVs; the daemon only transports them. → *Dataset manifest → Sources*

**2026-07-30 (meeting)**
- **Clinical manifest now mirrors the imaging manifest's rules:** present =
  complete, absent = nothing clinical changed. → *Clinical manifest*
- **New/changed clinical files are dropped into the bucket** (enables hash
  generation, consistent handling with imaging files) — reverses the
  2026-07-17/2026-07-24 "links only" decisions. → *Clinical manifest*
- **Folder structure:** imaging blobs move to an `imaging/` subfolder
  (renamed from `files/`); clinical files get their own `clinical/` subfolder.
  Manifests stay at the `<version>` folder level. → *Bucket layout & versioning*
- **Dataset manifest alone is sufficient for metadata-only changes** — no file
  or clinical manifest needed if those are unchanged (extends the original
  file-manifest-only framing to clinical too). → *Bucket layout & versioning*
- **Clinical manifest fields:** `download_slug` and `download_id` (WordPress
  post ID) per clinical file, plus the **full CM download object** so IDC can
  pick whatever fields it needs. → *Clinical manifest*
- **Dataset identification in the clinical manifest comes from the dataset
  manifest** in the same folder — no redundant dataset fields, consistent with
  how the imaging manifest already works. → *Clinical manifest*
- **Version DOI:** TCIA will provide versioned DOIs going forward; IDC uses
  TCIA's DOI for TCIA-sourced datasets, its own DOI for IDC-sourced datasets. →
  *Dataset manifest*
- **Pending confirmation:** `dataset_short_name` → public TCIA collection
  short-name mapping (Michael to verify); whether resubmission to an
  already-published version folder requires an up-version (leaning yes, not
  finalized). → *Open questions*

**2026-07-31**
- **File manifest renamed the imaging manifest** — doc-only at first (2026-07-31).
  → *Imaging manifest*
- **Bucket folder renamed:** `files/` → `imaging/`, alongside the new
  `clinical/` folder from the 2026-07-30 meeting. → *Bucket layout & versioning*

**2026-08-25 (from IDC)**
- **Dataset manifest field renames:** `cancer_type` → **`cancer_types`** and
  `location` → **`cancer_locations`**. Both already read from the plural
  WordPress fields of the same name, so the output now matches its source.
  Column order and everything else unchanged. → *Dataset manifest*

**2026-08-02**
- **Imaging manifest rename landed in DB + code**: `transfer_idc.
  file_manifest_file_id` → `imaging_manifest_file_id` (+ its FK constraint,
  `fk_transfer_idc_file_recordset_manifest` →
  `fk_transfer_idc_file_imaging_manifest`, fixing the name-lag flagged in
  *DDL as of 2026-07-21*); endpoint `/idc/file-manifest/generate` →
  `/idc/imaging-manifest/generate`; function `generate_idc_file_manifest` →
  `generate_idc_imaging_manifest`; frontend `DestSettings` fields and the
  `generateIdcManifest` type union (`"dataset" | "imaging" | "clinical"`) in
  `transfers/Detail.tsx` follow; manifest filename convention
  `file_manifest.csv` → `imaging_manifest.csv`. → *Imaging manifest*, *DDL as
  of 2026-07-21*, *Bucket layout & versioning*

**2026-09-08 (from Bill, Slack)**
- **Corrected GCS mutex.** The `release_gcs_mutex()` shared on 2026-07-31 was
  bogus — Bill confirmed it on inspection. The corrected release **verifies
  ownership by content before the guarded delete**; that check supersedes the
  earlier "delete conditioned on the held generation" description. With a test
  script exercising it, the mechanism is no longer untried. → *Bucket sync &
  status file*
- Status values are **exact, case-sensitive literals** — our own notes had
  spelled the ready state three ways. → *Bucket sync & status file*

**2026-09-09**
- **Dataset manifest gaps filled.** `dataset_version_doi` ←
  `dataset_release.release_doi`; the `license_*` triple ← WordPress, scoped to
  the transfer's recordsets via `wp_object_map` → download `data_license` →
  License post, pipe-joined when they disagree. `dataset_tooltip` stays empty
  pending a non-NBIA source. → *Dataset manifest*
- **Licensing is WordPress's**, confirming the 2026-07-16 meeting and reversing
  the 2026-07-17 "derived from `recordset.license_id`" decision —
  `recordset_license` was dropped 2026-09-01. → *Dataset manifest → Licensing*

**2026-09-17 (writing the IDC coordination doc)**

Decided while drafting *TCIA-to-IDC Submission* for the IDC team; several came
out of contradictions the draft exposed in these notes.

- **Recordset and release DOIs are a capability, not practice.** The columns and
  API plumbing exist, but nothing mints or uses them, and adoption needs
  TCIA/IDC coordination first. Walks back the 2026-07-21 framing, which read as
  settled and in use. → *Current model*
- **Versioned DOI generation is unresolved on TCIA's side** — the 2026-07-30
  "TCIA to provide versioned DOIs going forward" holds as intent, but the
  process for minting them does not exist and IDC uses the dataset-level DOI
  today. → *Dataset manifest*, footnote 1
- **The overwrite boundary is `Draft` → ingestion, not "before IDC ingestion."**
  Corrections overwrite in place while the folder is `Draft`, and a folder that
  is `Ready for processing` but not yet picked up may still be overwritten; a
  new version number is required only once IDC has ingested. The old wording
  contradicted *Manifest generation*, which has several TCIA releases queueing
  un-ingested at once. Mechanics of the ready-but-not-ingested overwrite, and
  its interaction with the per-version mutex, stay open. → *Bucket layout &
  versioning*
- **The dataset manifest ships in every version**, byte-identical or not. It is
  the version folder's identity record — the imaging and clinical manifests
  carry no dataset-identifying fields by design — so "absent means nothing
  changed" now applies to those two only. This reverses the 2026-07-30 reading
  that a clinical-only release leaves the dataset manifest behind in the prior
  version, which would have left a version folder with nothing identifying its
  dataset. Makes byte-stable regeneration load-bearing. → *Bucket layout &
  versioning*, *Clinical manifest*
- **The WordPress-precedence gate protects metadata, not content.** Since
  clinical files started being deposited in the bucket (2026-07-30) with
  `relative_file_url` + `file_hash`, the file IDC ingests is correct regardless
  of CM state; what can go stale are the CM-sourced columns. The gate's stated
  rationale had not been updated and still described IDC resolving the previous
  version of the *file*. The gate is now a provenance guarantee, weak enough to
  be worth revisiting — and dropping `download_url`, if IDC does not use it,
  would remove most of its purpose. → *Clinical manifest*

**2026-10-29**
- **`collection_name` ← `ctp_file.project_name`** (`(0013,"CTP",10)`), per
  file — it is always a collection; analysis results point at collections. Not
  WordPress, and not the dataset's name. → *Imaging manifest*
- **Missing group 13 is a curation problem, not a manifest gate.** The check
  belongs in the Posda curation workflow; the generator LEFT joins `ctp_file`,
  emits empty values, and returns a `missing_collection_name` warning count
  instead of refusing. → *Where `collection_name` can be empty*
- **The IDC queries stay anchored on `file`.** `dicom_file` (no unique
  constraint, has held duplicates) is not read anywhere in `distribution.py`;
  every per-file table joined is PK on `file_id`, and the `files` CTE's
  `DISTINCT` covers a file repeated across release rows.

## Action items

**2026-07-16 (meeting)**
- ~~**Michael:** finalize the manifest data model and share via GitHub.~~
  ✅ model finalized 2026-07-21 (release DOIs + `transfer_file` consolidation).
- **Michael:** add `file_manifest_url` and `dataset_version_doi` fields to the
  dataset manifest. (`tumor_locations` from the meeting turned out to be a
  duplicate of the existing `cancer_locations` field — dropped.)
- ~~**Michael:** add licensing info to the manifest.~~ ✅ done 2026-09-09. The
  meeting's "pulled from the WordPress DB" turned out to be right after all:
  the intervening `recordset.license_id` answer was dropped with
  `recordset_license` on 2026-09-01. → *Dataset manifest → Licensing*
- **Michael:** push the first test case to the Google bucket for end-to-end
  validation.
- **Michael:** confirm the single-version-per-release-cycle assumption with Kirk
  and the wider curator group.
- ~~**Bill:** provide IDC's broader clinical-data acceptance criteria.~~ ✅ done
  2026-07-22 — see *Clinical manifest*.
- ~~**Bill:** locate and share the tooltip description field from Collection
  Manager.~~ ✅ done 2026-07-22 — it's the **NBIA API**, not CM; see
  *Dataset manifest → Sources*.
- **Quasar:** continue Go daemon development (queue statuses, push to Google
  bucket).

**2026-07-30 (meeting)**
- **Michael:** confirm `dataset_short_name` maps correctly to the public TCIA
  collection short name, against real collection examples.
- **Michael:** update submission software to support dataset-manifest-only
  submissions (no imaging/clinical manifest) for metadata-only changes, and
  resolve the up-versioning question for non-imaging-only updates.
- **Michael:** emit the clinical manifest's agreed field list (`download_slug`,
  `download_id`, etc. — see *Clinical manifest*) in the generator output.
- **Team:** define and document test cases covering metadata-only updates and
  non-versioned clinical file changes.

## Session notes

_(running log)_

**2026-07-21**
- DDL re-read: release DOIs added; five per-destination file tables collapsed
  into a single `transfer_file` (see DDL section).
- `release_doi` plumbed through the API for both release resources in
  `distribution.py` — Pydantic models, list/detail SELECTs (incl. `GROUP BY` on
  the recordset-release aggregates), INSERT + `returning`, and the dataset-release
  PATCH.
- Notes overhauled: stale collections/datasets terminology corrected to
  datasets/recordsets; decisions moved into a dated log with the detail kept
  inline in the body sections.
- Verified `distribution.py` references no per-destination file table, so the
  `transfer_file` consolidation needs no API changes. Test-data script clean too.

**2026-07-22**
- Bill's answers folded in: `dataset_tooltip` comes from the **NBIA API**, and
  the "clinical data" selection criteria (see *Clinical manifest*).
- URL scheme settled: `base_gcs_url` absolute, everything in-manifest relative.
- Endpoint renamed `recordset-manifest` → **`file-manifest`**
  (`generate_idc_file_manifest`).
- **Frontend fixed** in `src/pages/transfers/Detail.tsx` — it was calling the
  dead `recordset-manifest` path (URL built by string interpolation, so grep and
  `tsc` both missed it), reading `recordset_manifest_*` response fields, and
  using `gcs_url` instead of `base_gcs_url`. All corrected; `tsc --noEmit` clean.
  ⚠ **Not yet exercised against a live backend** — generation + download still
  need a click-through to confirm.

Pick back up here (nothing in flight, no half-done edits):
1. ~~**Imaging manifest generator fixes**~~ — ✅ **done 2026-08-24**, with one
   correction and one addition:
   - The hardcoded `'Radiology Images'` filter was **not a bug** at the time: it
     encoded the IDC scope rule — IDC is assigned only imaging it can house plus
     clinical data it parses; histopathology goes to Aspera, and DICOM
     SEG/RTSTRUCT annotations are bundled *inside* Radiology Images recordsets
     rather than living in an `Image Annotations` recordset. Per-recordset
     destination assignment is the real control.
     - ⚠ **Superseded 2026-08-25.** A use case came up where **DICOM files can
       be pathology slides**, which breaks the assumption that "Radiology Images
       recordset" is a usable stand-in for "DICOM". The filter is now
       `is_dicom_file` alone, and clinical narrowed to Clinical Data recordsets
       to match. The scope rule itself is unchanged — it is just expressed as
       the file property instead of a proxy for it.
   - The **INNER joins** on `file_patient`/`file_study`/`file_series`/
     `file_sop_common` were real, and worse than "drops files": the hash chain is
     computed over the same CTE, so a dropped file changes `dataset_hash` for the
     whole submission while the manifest still looks internally consistent.
   - **Also found:** `file_patient.patient_id` is nullable (an inner join can
     match and still yield null, collapsing every null-patient file into one
     bogus `patient_hashes` bucket), and the CTE had **no `DISTINCT`**, so a file
     in two Radiology Images recordset releases was emitted twice and hashed
     twice.
   - **Fix:** a preflight query (LEFT JOINs, counts rather than drops) refuses
     with **422 `MANIFEST_INCOMPLETE`** — per-cause counts plus up to 20
     `sample_file_ids` — before anything is written; `SELECT DISTINCT` in the
     CTE; `except HTTPException: raise` so the 422 isn't swallowed into a 500.
     Verified against the local DB (both queries `PREPARE`; fixture reports
     clean; detection + dedup confirmed in a rolled-back transaction). See
     [CYCLE_WIZARD.md](CYCLE_WIZARD.md) step 6.0.
2. **Then** the ❌ fields: imaging manifest — ✅ **done 2026-10-29**
   (`collection_name`, `relative_file_url`; the dataset-level fields once listed
   here are no longer in the imaging spec) — and dataset manifest
   (`dataset_version_doi` — now has a source in `dataset_release.release_doi`,
   `file_manifest_url`, `license_*`).
   - Only one decision still blocks the dataset-manifest work: the **license
     collapse rule** when recordsets disagree. (Joining Posda tables from that
     generator is settled — it's fine, see *Dataset manifest → Sources*.)
3. **Optional test-data gaps** (not blocking): no `release_doi` values seeded,
   and `transfer_file` has no rows to build a per-file progress UI against.
