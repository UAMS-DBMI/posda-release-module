# PACKAGING.md — packaging as its own idea, beside destination

Coordination notes for getting **packaged** recordsets (zip / tar / tar.gz
archives and Aspera packages) both **into** Posda and **out** to their
destinations. Started 2026-11-12 as Aspera-only notes and broadened
2026-11-29. **Nothing here is built yet.** Items marked ✅ are settled.

Related: [TRANSFER_DAEMON.md](TRANSFER_DAEMON.md) (shared daemon model and
per-destination sketch), [CRDC_TRANSFER.md](CRDC_TRANSFER.md) (the other
destination that got its own daemon), [CYCLE_WIZARD.md](CYCLE_WIZARD.md) step
6 (the Transfer stage that queues the work), [WP_UPDATES.md](WP_UPDATES.md)
(the download-page fields a package fills).

## The idea *(2026-11-29)*

Two separate questions are asked of every recordset release that goes out:

- **Destination:** where the bytes land. IDC, GC, CTDC, NBIA, WordPress media,
  Faspex, and (new) ROSS and AWS buckets.
- **Packaging:** what form they take there. Individual files, a single file, a
  zip / tar / tar.gz archive, or an Aspera package.

DICOM is nearly always sent as individual files. Non-DICOM is bundled in many
ways: one file attached in the WordPress media library, an archive (zip, tar,
tar.gz) sent to a backup copy on ROSS, an AWS bucket, or the WordPress media
library, or files stored on Faspex with an Aspera package built over them and
linked from the WP download page.

| Destination | individual files | single file | zip / tar / tar.gz | Aspera package |
|---|---|---|---|---|
| IDC / NBIA | ✅ DICOM today | | | |
| GC / CTDC | | | ❌ **one zip per series** (CRDC daemon, not built) | |
| WordPress media | | ✅ today | ❌ this task | |
| ROSS / AWS bucket | | | ❌ this task (backup copy) | |
| Faspex | | | | ❌ this task |

**Packaging has two parts: grouping and format** *(2026-11-29)*. GC and CTDC
imaging ships as one `<SeriesInstanceUID>.zip` **per series**
(CRDC_TRANSFER.md, *What ships*). That is TCIA's convention, not a CRDC
requirement, but the retriever derives the series UID from the name, so the
name is a contract. So a package is not always one per recordset release:

| Grouping | Format | Used by |
|---|---|---|
| per file | none | IDC, NBIA |
| per series | zip, named `<SeriesInstanceUID>.zip` | GC, CTDC |
| per recordset release | single file / zip / tar / tar.gz | WordPress, ROSS, AWS |
| per recordset release | Aspera package | Faspex |

**Packaging can be layered** *(2026-12-15)*. Some existing Aspera packages hold
a zip rather than loose files (BraTS-TCGA-GBM, BraTS-TCGA-LGG,
Prostate-MRI-US-Biopsy's overlays and STL files, MRI-DIR), and someone may want
to send one that way again. So a recordset's packaging is not always one
format: zip the files, then put the zip in an Aspera package. See *Open
questions — packaging*, 7.

CRDC's open question *"What is a `transfer_file` row for CRDC?"*
(CRDC_TRANSFER.md) is this same question seen from one destination: a series
zip is a package that doesn't exist in Posda until it is built. CRDC also
needs each zip's size and MD5, plus an `archive_manifest` of its members
(`archive_name, file_path, file_size, md5`). Whatever records a built package
should serve both.

Existing building blocks: `papi/util/asynctar.py` (streaming tar.gz; it reads
each member whole into memory, per its own TODO) and `asynczip`, both used by
download routes.

**DICOM and single WordPress files work today. Archives and Aspera packages
can be neither ingested nor distributed.** That is the scope of this work.

### ✅ Decisions — 2026-11-29

1. **A recordset release is made of the members, not the archive.** QC, diffs,
   versioning, the non-DICOM name rule and IDC's manifests all work on
   individual files and keep working unchanged. A package is derived from the
   members at transfer time.
2. **ROSS and AWS become real destinations** (`transfer_destination` rows),
   alongside IDC, WordPress and the rest.
3. **Faspex is the destination; Aspera is the packaging.** Faspex only ever
   takes the Aspera-package format. (Lookup row 4 is named "Aspera Faspex" /
   `asp` today. Whether to rename it is open.)
4. **Existing archives to ingest are mostly WordPress media attachments.**

### Two directions

1. **Ingest — existing package → members.** An archive is unpacked into its
   member files. An Aspera package is imported **in place** from `/nas/faspex`
   (no copy; see *Aspera packages* below). Either way, Posda should remember
   which package each member came from, and the package itself (the archive's
   `file_id`, or the Faspex link), so it can be reused.
2. **Distribute — members → package → destination.** The members are packaged
   in the format set for that recordset and destination, then sent. If the
   members are unchanged since the original package, the existing package is
   **reused** (the same archive `file_id`, or the same Faspex link) instead of
   rebuilt.

`transfer_recordset.download_file_id` already means "the Posda file that
becomes this download page's `download_file`" (TRANSFER_DAEMON.md, *WordPress
transfer*). A built archive fits it exactly, as WordPress's single file does
today.

### ⚠ Archives must be reproducible

Zipping the same files twice normally gives different bytes (timestamps,
member order, compression settings). That means a new digest, so a new
`file_id`, so a new WordPress upload and download on every release, even when
nothing changed. Two ways to avoid it, probably both:

- **Reuse** the ingested original while the members are unchanged.
- **Build deterministically**: sorted members, fixed timestamps, fixed
  permissions, fixed compression level. The manifest code already relies on
  this kind of determinism (`build_manifest()`'s docstring) so the
  content-addressed store hands back the same `file_id`.

### Where packaging is set — open

On the **recordset's destination** (`recordset_destination`), not on the
destination. The same recordset could go to IDC as individual files and to
ROSS as a tar.gz. Some pairs are forced (Faspex → Aspera package; IDC → files),
so the setting may only need asking where there is a real choice.

`transfer_mode` was an earlier, rougher version of this idea ("grouped
bundle" / "single dataset"). It was **removed on 2026-09-01** (oneposda
`0da4c7f2`), so there is nothing to migrate from. ⚠ TECH_DEBT #17 still
describes it as live and is stale.

⚠ **Schema change** whichever way it goes: a packaging column or lookup, plus
the ROSS and AWS destinations. Dated migration + DbSchema resync.

### Open questions — packaging

1. ✅ **A `package_type` lookup table** *(2026-11-29)*. It follows the same
   pattern as `dataset_type` / `recordset_type` / `transfer_destination`:
   explicit ids seeded by a migration, a `/lookups/package-types` endpoint,
   and code matching on its abbreviation. Referenced as
   `recordset_destination.package_type_id` (the setting) and
   `transfer_package.package_type_id` (what was sent). Named `package_type`
   and not `transfer_packaging`, which would be confused with
   `transfer_package`. ✅ **Values** *(2026-11-29)*:

   | abbr | meaning |
   |---|---|
   | `files` | individual files, unpackaged (a single WP file is `files` with one member) |
   | `zip` | one zip per recordset release |
   | `zip_series` | one `<SeriesInstanceUID>.zip` per series (GC/CTDC) |
   | `aspera` | one Aspera package per recordset release |

   Grouping is folded into the type, not a separate column. `tar` / `tar_gz`
   are left out because nothing is distributed that way today; add a row if
   one appears. Unpack still **reads** tar and tar.gz on ingest: that is
   recognized by content and does not depend on this list.
2. ✅ **Package records: option C** *(2026-11-29)*. See *Package records*
   below.
3. ✅ **The in-package path is the `file_name`** *(2026-11-29)*. A member at
   `slides/case01/a.svs` gets `recordset_draft_file.file_name =
   'slides/case01/a.svs'`, not `a.svs`. A bare name collides across folders
   and loses the layout, and a separate folder column would have to be
   combined everywhere the name is used today (the uniqueness rule, diffs,
   the IDC `clinical/<name>` path, downloads). Places that can't take a path
   are handled when they come up. Known so far: a **WordPress media upload**
   needs the basename. Normalization still to settle: forward slashes, no
   leading `/`, no `..`, and whether to strip an archive's single top-level
   folder.
4. ✅ **Archive ingest: an "Unpack" action on the draft** *(2026-11-29)*.
   Today the WordPress source (`files/from-wp`) imports a WP archive as **one
   file** named after its URL's tail, so the draft holds the zip, not its
   members. Decided: a separate **Unpack** action on any archive already in a
   draft replaces it with its members (named by their in-archive paths).
   It works for every source (WordPress, Upload, Activity, Release), not just
   WordPress. ✅ It runs as a **background job** (see *Unpack as a background
   job*).
5. ✅ **Nested archives: as deep as needed** *(2026-11-29)*. Any member that
   is itself an archive is unpacked in turn, until only non-archives are
   left.
6. ✅ **ROSS and AWS: placeholders for now** *(2026-11-29)*. Each is a
   destination that takes packaged or unpackaged files. Their settings
   (bucket, prefix, credentials) and transport are not designed yet. rclone
   is already in the Posda image.
7. **Layered packaging: how to record it** *(2026-12-15)*. A zip inside an
   Aspera package has to be possible (see *The idea*), and one
   `package_type_id` per recordset destination can't say it. Options:
   - **A combined type**, e.g. `aspera_zip`, beside `aspera`. No change to the
     planned tables, and it matches how `zip_series` already folds grouping
     into the type. Fine while this is the only combination.
   - **Ordered layers**, e.g. a child table of `recordset_destination` with a
     position and a `package_type_id`. Covers any combination, at the cost of
     another table.

   Either way the outgoing records need both layers: the zip (its `file_id`
   and members) and the Aspera package that holds it (its link).
8. **Zips already inside existing packages: unpack or leave?** *(2026-12-15)*.
   Leaning towards leaving them whole. The Aspera ones are imported in place,
   so they take no extra space, while unpacked members would have to be copied
   into Posda. It would only matter for a new version of one of these
   datasets, which is unlikely for most. The catch is that the draft then
   holds one file, so file counts don't match WordPress's and members can't be
   diffed. This is an exception to decision 1 (*a release is made of the
   members*); Unpack stays available for a dataset that needs it.

### ✅ "Aspera package" draft source — decided 2026-11-29

A fifth source in the draft's Add files dialog, beside Activity / Release /
Upload / WordPress. It offers three ways to name the package, which all
resolve to one folder under `/nas/faspex`:

1. **Paste a public link** → OAuth public-link flow → `package_uuid` →
   folder.
2. **From WordPress**: read the recordset's download pod `download_url` (the
   same download page the WordPress source already resolves) → as 1.
3. **Pick a folder**: a searchable list of `/nas/faspex` folders (~700;
   titles repeat, so show the UUID).

Then a Posda background operation imports the package's files in place:
stubs are followed to `/nas/pathology`, and each file is named by its path
inside the package. ✅ **The files go straight into the draft**
(2026-11-29), not into an activity timepoint. They carry the import
event's `import_event_id` as their provenance, and the draft's
Merge / Replace all and name-conflict rules apply as for any other source.
✅ **The draft is locked while a job edits it** (2026-11-29). This covers
both the Aspera import and Unpack. Posda has no draft lock today:
`recordset_draft` has `draft_status` but no "busy" marker, and no endpoint
checks for one. Proposed: a nullable `recordset_draft.locked_by_invocation_id`
(the background job's `subprocess_invocation_id`). Every draft-editing
endpoint refuses with 409 while it is set, and the UI shows "Importing…"
by polling the job. ✅ **A stale lock clears itself** (2026-11-29). When
anything checks the lock, it treats it as released if the job has ended:
its `background_subprocess` row has `when_script_ended` or `crash` set (the
columns the dashboard queries already use). In that case it nulls the
column and goes ahead. No sweeper or Unlock button. To check: a job that
dies before its `background_subprocess` row exists (e.g. still queued in
Redis) would never look ended.
**Schema change.**

### Build order — Aspera import first *(2026-11-29)*

One item at a time; each is discussed before it is coded.

- [x] **1. Migration.** Add `import_event_id` and `activity_timepoint_id` to
      `recordset_draft_file` and `recordset_release_file`, and
      `locked_by_invocation_id` to `recordset_draft`. ⚠ Schema change.
      → verify: migration runs; existing draft adds still work.
      Written: `oneposda/.../posda_files/20261129_01_draft_file_provenance_and_lock.sql`.
      The release table keeps the columns so a clone (made from the release,
      not the draft) and a release whose draft is deleted keep each file's
      origin. No FKs on the provenance columns (`import_event` and
      `activity_timepoint` have no PKs); the lock FKs `subprocess_invocation`.
      Publish and clone must copy the two columns (step 1b).
- [x] **1b. Draft adds record where each file came from.** Adding files from
      an Activity sets `activity_timepoint_id`; publish and clone copy both
      columns. → verify: add files from an Activity to a draft and the rows
      carry the timepoint.
      Done (`distribution.py`): the timepoint is set by draft create from a
      timepoint, `series/apply`, `series/merge`, `content/replace-all` (activity)
      and the non-DICOM part of apply/merge (`_insert_draft_pairs` takes an
      optional `activity_timepoint_id`). Both columns are copied by publish,
      clone, `content/replace-all` (release) and `content/merge-release` (it
      copies the kept release rows directly instead of via `_insert_draft_pairs`). Uploads
      and `from-wp` set neither. Verified locally on every path except the
      non-DICOM activity add (no local timepoint has non-DICOM files).
- [x] **2. `file_in_place` takes an optional `file_name`.** ⚠ Public API
      (additive). → verify: an import with `file_name` shows that name in a
      draft.
- [x] **3. Faspex resolver.** Public link → folder (OAuth public-link flow);
      stub → `/nas/<bucket>/…` target, listing the folder first (`geesefs`).
      → verify: package 1043 resolves to `8c79888b-…`; a CMB-OV stub
      resolves to its `.svs`.
      Done: `posdatools/python/posda/faspex.py` (`resolve_public_link`,
      `package_files`), tests in `tests/posda/test_faspex.py`. Verified live:
      1043 → `8c79888b-26e4-…`; CMB-OV → 27 files, stubs resolved to
      `/nas/pathology/Biobank/curated/CMB-OV/*.svs`.
- [x] **4. Background operation.** Imports the package in place into the
      draft, then releases the lock. → verify: a small package lands in a
      test draft with in-package names and `import_event_id`.
      Done: `Posda/bin/ImportAsperaPackageToDraft.py <?bkgrnd_id?> <draft_id>
      "<package_folder>" <notify>` + its `.row`. One import event per run
      (origin = the package folder); the script hashes each file itself and
      passes `digest`, so the API doesn't read a large slide over S3 inside a
      request. Draft rows are written directly (the distribution API needs a
      logged-in user; the import API is network-internal and open). A
      same-named different non-DICOM file is **replaced**. A `finally` clears
      the lock only if it is this job's. Verified locally (fake package under
      the Docker host's `/nas`, test draft 6): stub and real file landed with
      in-package names and the event id; a re-run with changed bytes replaced
      `sub/slide.bin`; lock cleared both times.
- [x] **5. API.** List `/nas/faspex` folders; resolve a link (preview);
      start an import (lock + launch); job status; draft-editing endpoints
      refuse while locked, with self-clearing stale locks. → verify: a
      second edit during an import gets 409.
      **Part A done** (`distribution.py`, logged-in user required):
      `GET recordsets/drafts/aspera/packages`;
      `GET recordsets/drafts/{id}/files/from-aspera/preview?link=|folder=|from_wp=true`;
      `POST recordsets/drafts/{id}/files/from-aspera` `{link|folder|from_wp}`
      → `subprocess_invocation_id`; `GET recordsets/drafts/{id}/import-status`.
      The start holds the draft row `FOR UPDATE`, refuses an active lock
      (409 `DRAFT_LOCKED`), launches with `posda.background.launch` on its own
      autocommit `psycopg2` connection (in a thread), then sets the lock. A
      lock is **stale** when its job's `work` row is finished/failed or its
      `background_subprocess` has ended/crashed; any lock check clears it.
      `from_wp` reads the WP download's `download_url`. Folder names with
      `" $ \` \\` are refused (they go on the job's shell line).
      Verified locally: list, preview, the three refusals; start → job ran on
      the worker and unlocked itself; a second start → 409; a stale lock was
      cleared by a status read.
      **Deploy step:** sync the `.row` into `spreadsheet_operation`
      (`SyncAllSpreadsheetOps`; for one op: `SynchronizeSpreadsheetOperations.pl
      ImportAsperaPackageToDraft take_disk` with `PERL5LIB=…/Posda/include`).
      **Part B done:** while locked, 409 `DRAFT_LOCKED` from `files/add`,
      `files/remove`, `files/from-wp`, `series/apply`, `series/merge`,
      `series/remove`, `content/merge-release`, `content/replace-all`,
      `publish` and draft `DELETE` — checked inside each one's transaction
      (`from-wp` checks before downloading, so a refusal leaves no temp file).
      Left open: metadata `PUT`, `qc-reviews` create, `name-matches` (no file
      changes). `files/remove` and `series/remove` gained `except
      HTTPException: raise` so the 409 isn't turned into a 500. Verified
      locally: all ten refuse while locked, `PUT` still works, edits work
      again once unlocked.
- [x] **6. UI.** An "Aspera package" source in Add files (link / from
      WordPress / pick folder) plus an "Importing…" state. → verify: visually.
      Written: an **Aspera** mode in Add files (`DraftAsperaImport.tsx`): a
      Link / Folder / WordPress toggle → preview (folder, N files, collapsible
      names) → Import N files. Merge only. `useDraftImportStatus` polls
      `import-status` every 5 s while locked; `ManageFilesModal` then shows an
      "Importing…" banner in place of Add / Remove, disables Discard, and when
      the lock clears refreshes the draft and toasts. Folder is a search box
      over the package titles. Create Draft gets no Aspera mode: it now only
      starts a draft (copy of the latest release, or empty), and every source
      — Activity, Upload, WordPress, Aspera — lives in Manage Files.
      `cloned_from_release_id` is display-only ("cloned from release N"), so
      adding from a release in Manage doesn't set it. Verified locally with
      the fake package (Folder): an import runs and the draft refreshes; with
      the workers stopped the banner holds, and clears once they restart.
      Link, WordPress, real packages and large files are left to item 7.
- [ ] **7. End to end** on one real recordset.

Later: Unpack (archives), the `package_type` lookup, `transfer_package`
(outgoing), and building / sending packages.

### Unpack as a background job — ✅ option A (Posda background operation), decided 2026-11-29

Unpacking a multi-GB archive can't run inside a web request. Three ways to
run it:

| | A. Posda background operation | B. In-API task | C. A daemon |
|---|---|---|---|
| How | The API queues a spreadsheet operation (`UnpackDraftArchive`) through `posda/background/launch.py`, the same sequence as the GUI's Start button (`subprocess_invocation` + `work` row + Redis LPUSH) | `asyncio` task or thread inside FastAPI, plus a job table the UI polls | A worker like the transfer daemons that LISTENs for unpack requests |
| Survives an API restart | yes | **no**: the job dies with the process | yes |
| Status / email / log | free: `background_subprocess`, `activity_task_status`, email to `notify` | build it | build it |
| Runs where `/nas` storage is mounted | yes (Posda workers) | yes (the API opens files too) | depends on deployment |
| Precedent | every import operation (`ImportInPlaceFromPublic`, …) | `asyncio.to_thread` for short WP calls only | `idc-transfer-daemon` |

**Leaning A.** `launch.py` exists and is tested but nothing in the API calls
it yet. The draft UI would start the job, then show "Unpacking…" by polling
the invocation's status, and lock the archive's row while it runs. ⚠ To
check: `BackgroundProcess` takes an `activity_id`, but a draft isn't an
activity, so either pass the draft's source activity or allow none.

**What the job does:**

1. Open one **import event** for the archive (origin = the archive's
   `file_id` and source URL). This becomes the package record (*Package
   records*).
2. Extract into a temp dir and **recurse**: any member that is an archive is
   extracted in place of itself, until none are left.
3. Import each member (copied into Posda storage, since extracted bytes have
   nowhere else to live) with `file_import.file_name` = its normalized path.
4. In one transaction: add the members to the draft (with `import_event_id`),
   remove the archive from the draft, and apply the name-conflict rule.
   Adding them stales open QC reviews as any add does.
5. Close the event and report member counts, skipped entries and errors.

**Rules to settle:**

- **Recognizing an archive:** by content (magic bytes), not extension:
  zip, tar, gzip, bz2/xz-compressed tar. 7z/rar would need a new dependency
  (ask first).
- **Nested paths:** for `outer.zip → scans.tar.gz → a.svs`, the name is
  `scans/a.svs` (the inner archive becomes a folder named without its
  extension) or `scans.tar.gz/a.svs`?
- **Safety:** refuse `..` and absolute paths, skip symlinks and device
  entries in tars, cap the total extracted size and the compression ratio
  (zip bombs), and report encrypted zips as errors.
- **DICOM members** land as DICOM files and are processed as usual. DICOM
  carries no draft name today; whether an unpacked DICOM keeps its path is
  open.
- **Temp space:** extraction needs scratch space about the size of the
  uncompressed archive, on a volume the worker can write.

### ✅ Package records — option C, decided 2026-11-29

**The gap.** `recordset_draft_file` is only `(draft, file_id, file_name)`.
Nothing says which activity timepoint, WordPress media, archive or Faspex
package a release file came from, or which import its name was taken from
(the draft takes the **latest** `file_import` name).

**Incoming: an import event *is* the package record.** `import_event` is
already "a set of files that arrived together": a `file_import` row per member
(with a name), `import_origin` (the WP pull already stores the source URL
there) and `import_expected_count`. So every way a package comes in creates
**one import event**:

| Arrives as | Import event | `file_import.file_name` |
|---|---|---|
| Unpacked archive | origin = the archive (its `file_id` / source URL) | path inside the archive |
| Faspex package, in place | origin = the Faspex link or `/nas/faspex/<dir>` | path inside the package |
| WordPress single file / Upload | already one event each | the file's name |

**Provenance on the draft and release files** (two nullable columns each on
`recordset_draft_file` and `recordset_release_file`):

- `import_event_id`: the import this file and its name came from.
- `activity_timepoint_id`: set when added from an Activity.

| Added from | Recorded |
|---|---|
| Activity | `activity_timepoint_id` (+ the import event the file first arrived in) |
| WordPress / Upload / Unpack / Faspex | `import_event_id` |
| A previous release | copied from that release's file row |

**An activity is a source, not a package.** A timepoint is a set of files,
but it is a curation working set: nothing arrives or ships as one, and it has
no in-package paths. It is recorded as where a file was picked from, not
modeled as a package.

**Outgoing: option B's tables, unchanged.**

- `transfer_package`: one row per package a transfer produces. It holds the
  transfer, the recordset release, the grouping key (the series UID for
  GC/CTDC, null for per-recordset), the `package_type_id`, either the built archive's
  `file_id` (size and digest come with it) or an external link (Faspex), and
  a status.
- `transfer_package_member`: `(transfer_package_id, file_id, path)`. This is
  CRDC's `archive_manifest`, and it answers CRDC's *"What is a `transfer_file`
  row?"*: progress is tracked per package, while `transfer_file` stays per
  file.
- It probably absorbs the per-recordset Faspex link (*Where the
  per-recordset link lives*, below) and `transfer_recordset.download_file_id`
  for archives. To work out when designing the DDL.

**How the two meet: reuse.** If a recordset release's files are exactly one
import event's members under the same names, the original archive (its
`file_id`) or Faspex link goes out as-is, without rebuilding or
re-uploading. Otherwise compare against the previous release's
`transfer_package`.

⚠ **"Exactly" is too strict** *(2026-12-15)*. The Aspera import now leaves out
`.sums`, `desktop.ini` and `.DS_Store` (`posda/faspex.py`), and MRI-DIR's draft
drops a second copy of its zip, so those releases hold fewer files than their
package. Proposed: reuse the package when every release file is in it, under
the same name and unchanged, and anything extra in the package is a skipped
file or a duplicate. A data file removed on purpose must still force a rebuild.

⚠ **Schema change**: 4 provenance columns, 2 new tables, and a packaging
setting on `recordset_destination`. Dated migration + DbSchema resync.

## Aspera packages (Faspex)

### What Aspera is for

- **Histopathology goes to Aspera.** IDC gets only imaging it can house plus
  the clinical data it parses (CYCLE_WIZARD.md step 6, IDC_TRANSFER.md). The
  typical Aspera payload is large non-DICOM whole-slide images (SVS and
  similar), but pathology can also be DICOM (the 2026-08-25 finding in
  IDC_TRANSFER.md).
- **Downloads use a Faspex package link, not a retriever manifest.** The TCIA
  Data Retriever skips Aspera "transfer package" rows (CRDC_TRANSFER.md,
  *Download manifests*).
- ✅ **One package per recordset release** *(2026-11-12)*.

### ✅ What an Aspera download looks like today *(2026-11-12)*

The WordPress download pod's **`download_url`** holds a Faspex public package
link:

```
https://faspex.cancerimagingarchive.net/aspera/faspex/public/package
    ?context=<base64 JSON>&redirected=true
```

The `context` parameter is plain base64 JSON. Decoded from a real link (the
passcode is shortened here):

```json
{
  "resource": "packages",
  "type": "external_download_package",
  "id": "1043",
  "package_id": "1043",
  "passcode": "77b4…d93f",
  "email": "help@cancerimagingarchive.net"
}
```

What this tells us:

- **The server is Faspex 5, probably 5.0.x.** IBM's `aspera-cli` (`ascli`)
  identifies a Faspex 5 public link by its `?context=` parameter. Faspex 4
  public links had the form `…/aspera/faspex/external_deliveries/<id>?passcode=…`.
  The UI's Help opens the 5.0 docs (checked 2026-11-19), which points to a
  5.0.x release. The exact patch level is still unknown.
- **A link is one package plus a passcode.** `external_download_package` is a
  public download link for package `1043`. Anyone with the URL can download
  without logging in. The link is built from the package id and its passcode,
  so producing one automatically means getting the passcode back from Faspex
  after the package is created.
- **Packages are tied to `help@cancerimagingarchive.net`**, presumably the
  account that sent or owns them. An automated sender would use that account,
  or a service account that sends on its behalf.
- **The passcode is a bearer secret.** It is already published on the public
  download page, so storing the full URL in Posda is fine. Still, keep real
  passcodes out of the repo and these notes.

### How Posda uses Faspex today

Faspex shows up in exactly one Posda workflow, the **pathology intake**. It is
part of a larger pathology storage layout that the release transfer would
read from, so the whole layout is described here.

#### The storage layout

These paths exist **inside the Posda container** on the production host. They
are NFS mounts and are not defined anywhere in `oneposda` (there is no compose
file or volume for them in the repo). Gathered from the scripts below.

| Path / rclone remote | What it is | Seen in |
|---|---|---|
| `/nas/faspex/` | **Faspex package storage** (2026-11-19) | not referenced in `oneposda` yet |
| `/nas/ross/` | NFS mount for the pathology side | all pathology scripts |
| `/nas/ross/posda-pathology/` | a Posda `file_storage_root`: where imported pathology files live | `PathologyCommitEdits.py` docstring |
| `/nas/ross/pathology-nfs/export/` | an example export target | `PathologyCommitEdits.py` docstring |
| `/nas/ross/rclone.conf` | rclone config with the `posda:` and `faspex:` remotes | `ImportFromFaspex.py:23-27` |
| rclone `posda:` | the same storage as `/nas/ross/`, through rclone (the script swaps `posda:` for `/nas/ross/` to get the NFS path) | `ImportFromFaspex.py:165` |
| rclone `faspex:` | **Faspex's storage** (`faspex:packages/…` holds received packages) | `ImportFromFaspex.py` |
| `/nas/public/` | NBIA's public storage (radiology); unrelated to Faspex | many `*Public*.pl` scripts |

`rclone` is installed in the Posda image (`posda/Dockerfile:91`, and listed in
`ARCHITECTURE.md` §10).

#### ⚠ About `/nas/ross/rclone.conf`

The only reference is the hardcoded `--config` argument in
`posda/posdatools/Posda/bin/ImportFromFaspex.py:23-27`:

```python
rclone_cmd = ["rclone", "--config", "/nas/ross/rclone.conf"]
```

Nothing in the repo creates or mounts the file, so it was put there by hand on
the host. It was not found when looked for on 2026-11-12. Possible reasons:

- the path was checked from somewhere other than inside the Posda container,
  or on a different host
- the file was moved or deleted after the script was written. The script was
  added 2025-05-06 and last changed 2025-05-27, both by Quasar Jarosz, who is
  the person to ask.
- it is hidden by permissions (it holds credentials)

Without it, `ImportFromFaspex` cannot run. Running `rclone listremotes` and
`rclone config file` inside the Posda container would show whether a config
exists somewhere else.

#### `ImportFromFaspex` — Faspex → Posda (inbound)

`Posda/bin/ImportFromFaspex.py <bkgrnd_id> <activity_id> "<package_dir>"
<notify>`, registered as the `ImportFromFaspex` spreadsheet operation
(`spreadsheet_operations/rows/ImportFromFaspex.row`) and offered as "Import from
Faspex package" in the pathology workflow
(`ActivityBasedCuration/WorkflowDefinition.pm:413`). It assumes a submitter has
already **sent a package to TCIA through Faspex**.

1. `rclone size --json faspex:packages/<package_dir>` gets the byte count and
   file count. Status is set to "Copying N in M files, est T", estimated at
   100 MiB/s.
2. `rclone copy faspex:packages/<pkg> posda:posda-pathology/posda/<activity_id>`
   copies the package into Posda storage.
3. `rclone copy faspex:packages/<pkg> faspex:pathology/posda/<activity_id>` makes
   a "backup" copy, back into **Faspex storage**. The code questions it with a
   comment: *"verify we want to do this (pathology bucket)"*.
4. It walks `/nas/ross/posda-pathology/posda/<activity_id>` and checks that
   the file count matches step 1. A mismatch only prints a warning.
5. It opens an import event (`PUT {internal_api_url}/v1/import/event`) and
   calls `POST /v1/import/file_in_place` once per file, with its MD5. It tries
   each file 5 times, 10 s apart, then gives up on it and moves on.
6. It closes the import event. ⚠ `close_import_event` is defined but **never
   called**, so the event stays open.

The files are imported **in place**: Posda records the copied file where it
already sits and does not copy it again into its own content-addressed
storage. So pathology files keep their **original package-relative paths and
names** on disk, unlike DICOM.

#### Other pathology scripts on the same storage (no Faspex)

- **`PathologyExporter.py`** sends slides to **PathDB**
  (`pathdb.cancerimagingarchive.net`, user `imageloader`) with OpenSlide
  metadata (dimensions, mpp). It sends each file's path **relative to
  `/nas/ross/`**, so PathDB reads the bytes from the same NFS share, much as
  NBIA reads `NBIA_STORAGE_ROOT`. ⚠ It hardcodes a password (redacted in the
  repo copy we have).
- **`PathologyCommitEdits.py`** applies queued pathology edits (pixel
  redaction through `anonymizeslide`, and others). It copies each edited file
  under `POSDA_PATHOLOGY_OUTPUT_PATH` (default
  `/home/posda/cache/created/edited`), keeping its relative path, imports the
  result in place, and puts the new files in a new timepoint.

#### What this means for the release transfer

- **Posda can already write to Faspex storage** through the `faspex:` remote
  (step 3 above), if the config can be found.
- **Pathology files have names and folders on disk**, because they were
  imported in place, so a package can mirror their relative paths. The
  recordset's own name is `recordset_release_file.file_name`. Which of the two
  a package should use is open.
- **Writing to storage does not create a package.** A Faspex 5 package, its id,
  and the passcode in the public link are all records in Faspex's database,
  so copying files into `faspex:` storage does not produce a downloadable
  package or link. The outbound path probably has to go through the Faspex
  API (see *Options*).

### Ingest: recordsets already in Aspera packages — import in place *(proposed 2026-11-19)*

**The block.** Some recordsets are already public as Faspex packages. To
release them through the module, their files must be in Posda, because a
recordset release is a list of Posda `file_id`s. A draft can only be filled
from Activity, Release, Upload or WordPress, and none of those reaches into
Faspex. `ImportFromFaspex` would work, but it **copies** every byte twice
(into `/nas/ross/posda-pathology` and back into `faspex:pathology/posda`).
**Copying is not wanted.** The package's files are already on network
storage, so Posda should record them where they sit.

#### How in-place import works today

All three in-place importers end at the same endpoint,
**`POST /v1/import/file_in_place?localpath=…`**
(`posda/fastapi/app/papi/routes/importer.py`):

- `ImportInPlaceFromPublic.py` is the best model to copy. It is a background
  operation, opens an import event with `expected_count`, retries 5xx
  responses with backoff and does not retry 4xx, deliberately **omits the
  digest** so the server hashes the real file, and closes the event.
- `ImportFromFaspex.py` (copies first, then imports the copy in place) and
  `PathologyCommitEdits.py` (through `insert_file_via_api_inplace`).
- The Perl `ImportFilesInPlace.pl` does the same thing the older way, through
  DB queries.

What the endpoint does:

1. **`find_best_root`** finds the registered `file_storage_root` that is the
   longest prefix of `localpath`, and splits the path into root + `rel_path`.
   **No matching root → 422 "no matching file_storage_root".**
2. It hashes the file (MD5) unless a digest was passed. For in place, that
   means reading every byte over the network once, but writing nothing.
3. `create_or_get_file_id(digest, size)` creates a new `file` row and, **only
   when the file is new**, a `file_location` pointing at the root + `rel_path`.
   A file already in Posda keeps its existing location, so slides already
   brought in by `ImportFromFaspex` are not pointed at Faspex.
4. It writes a `file_import` row.

#### Gaps for Faspex packages

1. ✅ **Mount: `/nas/faspex`** *(2026-11-19)*. Packages are stored there.
   Nothing in `oneposda` references that path yet. It has to be visible
   wherever the API runs, since the endpoint opens the file itself.
2. ✅ **Storage root — already registered** *(2026-11-29)*:
   `file_storage_root` 9 = `/nas/faspex` ("aspera faspex") and 10 =
   `/nas/pathology` ("ross pathology"), both `current`. Stub targets land
   under root 10. **Already in Posda** (`file_location` counts, 2026-11-29):
   root 9 `/nas/faspex` **5,598,020**, root 10 `/nas/pathology` **189**,
   root 11 `/nas/ross/faspex` 256,581, root 12 `/nas/ross/posda-pathology`
   432,835. So package contents have been imported in place from
   `/nas/faspex` at scale before (real files inside packages), while the
   curated pathology store the stubs point to is almost untouched. No stub
   has been imported as a file (0 root-9 rows ending `.asp-trapd-lnk`). No new
   root and no API restart are needed. (For any
   future root: `ROOT_MAP_CACHE` in `importer.py` is a process global,
   filled on first use and never refreshed, so a new root needs an API
   restart.)
3. **File names.** ⚠ `create_file_import` writes `file_import.file_name =
   localpath`, the **full absolute path**, and leaves `rel_path` / `rel_dir`
   null. Drafts take a non-DICOM file's name from the latest `file_import`
   (`distribution.py` ~3062, ~4044), so every slide would be named
   `/mnt/…/packages/<pkg>/slide1.svs`. Needed: an optional `file_name` (or
   `rel_dir` + `file_name`) parameter on `file_in_place`, so the operation can
   pass the **package-relative** path. Existing callers are unaffected.
   ⚠ **Public API change** (additive).
4. **Package → directory.** The public link gives the package id (`1043`).
   `ImportFromFaspex` takes a `package_dir` typed by the user.
   **Found 2026-11-29** (`ls /nas/faspex`): ~700 directories named
   **`<title> - <UUID>.aspera-package`**, plus a `tmp`. Titles repeat (ten
   "Justin Test", many "test"), so only the **UUID** identifies a package,
   and it is not the integer id in the public link. Mapping a link to its
   directory therefore needs Faspex itself (API or admin UI), not the
   filesystem. Packages named `ascli send test 1`, `clitest*` and
   `clirosstest*` suggest `ascli` was used against this server before.
   ✅ **Link → directory works without an API client** *(2026-11-29)*. The
   public page trades the link's passcode for a ~24 h bearer token (JWT,
   scope `external_download_package`, `sub = passcode:<passcode>`). With it,
   `GET /aspera/faspex/api/v5/packages/<id>` returns the package, including
   **`package_uuid`** and `title`. For link id `1043`: `package_uuid`
   `8c79888b-…` = the directory
   `MIDI-B-Answer-Key-Validation - 8c79888b-….aspera-package`. Also
   returned: `expiration_policy: "none"`, `total_files`, `total_bytes` (68
   bytes for 1 file, so the API counts the stub, not its target).
   `…/packages/<id>/files/received/page?recipient_user_id=…` lists the
   contents without the `PKG - <title>/` wrapper.
   **The token exchange** (from `ascli` source,
   `lib/aspera/plugins/faspex5/api.rb`, 2026-11-29): an OAuth
   authorization-code flow. `GET /aspera/faspex/auth/authorize_public_link?
   response_type=code&state=<context>&client_id=…&redirect_uri=…`, read
   `code` from the redirect's `Location` header, then exchange it with
   `grant_type=authorization_code` at the auth token endpoint. A `Passcode`
   header is old behaviour (commented out in `ascli`), and this server
   answers it with 403.
   ✅ **Verified from the Posda container** *(2026-11-29, Python
   `requests`; there is no `curl` in the image)*. Base
   `B = https://faspex.cancerimagingarchive.net/aspera/faspex`, the web app's
   `client_id` `ff9aa63a-72e1-436f-82ef-5677eb1f7aee` (read from the token's
   `aud` claim), `redirect_uri = B`:
   1. `GET B/auth/authorize_public_link?response_type=code&client_id=…&
      redirect_uri=B&state=<context>` (no redirects) → **302**, with
      `Location: B?code=…&state=…`.
   2. `POST B/auth/token` form `grant_type=authorization_code, code,
      client_id, redirect_uri` → **201** with `access_token`, `token_type`,
      `expiration_date`, `context`.
   3. `GET B/api/v5/packages/1043` with `Authorization: Bearer …` → **200**:
      title `MIDI-B-Answer-Key-Validation`, `package_uuid` `8c79888b-…`.
   So **link → folder works from Posda with no API client and no
   credentials**: the link is enough. It relies on the web app's client id,
   which could change if Faspex is reinstalled.
   **Inside a package** (2026-11-29, `A fancy test Aspera package - d3c4…`):
   one wrapper folder **`PKG - <title>/`**, with the files below it. So the
   package-relative `file_name` should start **below** `PKG - <title>/`,
   since the wrapper is Faspex's, not the submitter's. Everything is
   `root` with mode 777, and directories show size 0, which suggests a
   network/object-store mount rather than local disk.
   ⚠ **Real dataset** (2026-11-29, `Biobank_CMB-OV_v1 - 1f1ad187…`): same
   `PKG - <title>/` wrapper, then `CMB-OV/`, but the entries are **hidden
   link stubs**: `.MSB-00464-03-02.svs.asp-trapd-lnk`, not
   `MSB-00464-03-02.svs`. They look like Aspera trapd links that point at
   bytes stored elsewhere (a package titled "test that new PC's trapdlnk
   script actually worked" suggests a local script creates them). If so, an
   in-place import of `/nas/faspex` would import the stubs, not the slides.
   **A stub is a 53-byte text file holding one relative path**, e.g.
   `pathology/Biobank/curated/CMB-OV/MSB-00464-03-02.svs`. No real `.svs`
   sits beside it. So a package is a set of **links into a curated store**
   (`pathology/…`), not a copy of the files. This is how TCIA builds Aspera
   packages over stored files. `ImportFromFaspex` writes its backup to
   `faspex:pathology/posda/…`, so `pathology/` is probably a sibling of
   `packages/` in the same Faspex storage, and `/nas/faspex` is mounted at
   `packages/`. **For in-place import:** read each stub, resolve the target
   path, and import the **target**, named by the stub's package path with
   the leading `.` and the `.asp-trapd-lnk` suffix removed. A package may
   also mix real files and stubs (the test package held a real `.xml`).
   **Mounts in the Posda container** (2026-11-29, `mount`): `/nas/faspex` is
   the S3 bucket **`packages`** and `/nas/pathology` is the bucket
   **`pathology`**, both through `geesefs` (an S3 FUSE filesystem), as are
   `posda-archive` and `ross/posda-intermediate-archive`. `/nas/public`,
   `/nas/intake` and `/nas/nlst` are NFS from `icpdcresnfs`, and
   `/nas/ross/posda-pathology` and `/nas/ross/faspex` are NFS from
   `ross.hpc.uams.edu`. So a stub's first path segment is most likely the
   **bucket name**, and `pathology/X` resolves to `/nas/pathology/X`.
   ✅ **Confirmed 2026-11-29**: the stub
   `pathology/Biobank/curated/CMB-OV/MSB-00464-03-02.svs` is
   `/nas/pathology/Biobank/curated/CMB-OV/MSB-00464-03-02.svs` (351 MB,
   2024-07-23). Reads go through S3, so hashing every file costs a full
   download of it.
   **Stub packages are built by hand, outside Posda** *(2026-11-29)*.
   Posda knows nothing about stubs or Aspera packages. Someone runs a
   "trapdlnk" script whose location is unknown. **Extract comes first**;
   building packages is deferred until we get there.
   ⚠ **`geesefs` quirk:** a direct `ls` of that file first failed with "No
   such file or directory" and succeeded after its folder had been listed.
   The importer has to list a target's folder before opening it (or retry
   after listing), or it will report real files as missing.
   ✅ **It applies at every level** *(2026-11-29)*: `/nas/pathology/Biobank/
   curated/CMB-OV` itself was "missing" until each parent from `/nas` down
   had been listed. `posda.faspex.resolve_stub` lists each folder on the
   way down, once per folder.
   **Cause** *(2026-11-29)*: the mounts run on the node
   `tcia-posda-al-7.ad.uams.edu` (pod `hostPath` volumes), set in its
   `/etc/fstab` with `--no-implicit-dir` (all four geesefs mounts). With it,
   geesefs only knows a folder that has a `dir/` marker object or was seen
   while listing its parent; S3-uploaded trees have no markers. Dropping the
   flag from the `packages` and `pathology` lines (then remounting and
   restarting the pod) should end the quirk, at the cost of an extra S3 list
   on lookups that miss. The code workaround stays either way.
5. **Into an activity.** The import produces an import event, not a
   timepoint. The existing generic operation
   **`CreateActivityTimepointFromImportEventId`** ("Create Timepoint From All
   Files in Import Event List") turns the event into a timepoint, so the new
   operation can stop at the import event. (`PathologyNewTPfromImport.py`
   does the same thing through the pathology API.) After that, the draft's
   existing **Activity** source picks the files up with their names.

#### ⚠ What in place costs

The Posda `file_location` points **into Faspex's storage**. If the package is
deleted, expires, or has its files changed, Posda loses the bytes, or holds a
digest that no longer matches. Package retention on these packages has to be
"never expire", and nobody may edit files in place. The same dependence
already exists for `/nas/public` (NBIA storage) imported in place from Public.

✅ **Packages handled through this system do not expire** *(2026-11-29)*, so
in place is safe. The remaining rule is that nobody edits or deletes files
inside a package that Posda has imported in place.

#### ✅ Generic, not Faspex-specific — decided 2026-11-19

**`ImportInPlaceFromDirectory.py <bkgrnd_id> <activity_id> "<directory>"
<notify>`** imports any directory under a registered `file_storage_root`.
Faspex is just one root (`/nas/faspex`). It is modeled on
`ImportInPlaceFromPublic.py` (retry policy, `expected_count`, server-side
digest, event closed at the end):

1. Walk `<directory>`. Count the files and set the activity status.
2. Open an import event with `expected_count`.
3. For each file, `POST file_in_place` with `localpath` and the
   **directory-relative** `file_name` (gap 3).
4. Close the event. Report imported, already-present (`created: false`) and
   failed counts, plus the `import_event_id` for
   `CreateActivityTimepointFromImportEventId`.

Registering it, as `ImportInPlaceFromPublic` and `ImportFromFaspex` were:
the script in `Posda/bin/`, a `spreadsheet_operations/rows/*.row` file, and
an entry in `ActivityBasedCuration/WorkflowDefinition.pm`.

Later, a Faspex-specific wrapper could take the **public link**, resolve it to
the package directory under `/nas/faspex` (gap 4), and record the link, so the
recordset's Faspex transfer can **adopt** the existing package instead of
re-sending.

### What exists in the release module today

All verified against the code on 2026-11-12.

| Piece | Where | State |
|---|---|---|
| `transfer_aspera` table: `faspex_url`, `published`, `public`, PK = `dataset_release_transfer_id` | `0047_add_dataset_module_tables.sql` | exists; ⚠ **one URL per dataset release transfer**, but we need one per recordset release |
| `GET` / `PUT /transfers/{id}/aspera` (upsert, coalescing nulls); `TransferAsperaUpdate` model | `distribution.py` (`get_transfer_aspera`, `upsert_transfer_aspera`) | exists |
| Faspex URL input on the transfer settings form | `TransferSettingsForm.tsx`, `lib/transferSettings.ts` (`asp` → `aspera` route segment) | exists; typed by the curator, one per transfer |
| Lookup row `transfer_destination` 4 = Aspera Faspex / `asp` | `20260831_seed_dataset_module_lookups.sql` | exists |
| Retriever manifest for `asp` | `distribution.py` `build_manifest()` | ⚠ **wrong**: falls through to the general `SeriesInstanceUID` CSV |
| `transfer_recordset.download_file_id` for `asp` holds that manifest | TRANSFER_DAEMON.md, *WordPress transfer* | exists, same problem |
| Anything that builds or sends a Faspex package when a transfer is queued | none | **missing** |
| Per-file progress for Faspex in `transfer_file` | none | **missing** (same as every destination except IDC) |

#### ⚠ The `asp` manifest is wrong

This is now confirmed: TCIA's download page uses `download_url`, not a
`download_file`. `build_manifest()` gives `asp` the general fallback, a CSV of
`SeriesInstanceUID`s, which is wrong twice over: non-DICOM pathology has no
series, and the retriever ignores Aspera rows. `asp` should go the way of `wp`
(`generate_transfer_recordset_manifest` already refuses `wp` with a 422) and
fill the download pod's `download_url` instead. The WordPress download-page
code then has to write `download_url` for `asp` rows. Today it only attaches
`download_file`. Not yet checked.

#### ⚠ Where the per-recordset link lives — schema change, open

Because there is one package per recordset release, the link belongs on
**`transfer_recordset`** (keyed by transfer + recordset release), not on
`transfer_aspera` (one row per transfer). Candidates:

- add `transfer_recordset.download_url text`. It sits next to
  `download_file_id` and names the WP field it fills. It is polymorphic in the
  same way: only `asp` uses it today.
- keep `transfer_aspera` for transfer-level settings, if any are left, or drop
  `faspex_url` from it.
- a package id column (`faspex_package_id`) would let a re-run find the package
  it already created instead of making a duplicate.

This may fold into the general package record (*Open questions — packaging*,
#2): an Aspera package is a package whose identity is an external link rather
than an archive `file_id`.

⚠ **Schema change.** Per the DDL convention this needs a dated migration plus
DbSchema resync. It also changes the settings form, since the URL moves from
the transfer to each recordset.

### Distribute: what a Faspex transfer has to do

Per recordset release in the transfer:

1. **Expand the file list** into `transfer_file` (the open "who expands the
   file list?" question in TRANSFER_DAEMON.md applies here too).
2. **Name every file** in the package:
   - Non-DICOM: `recordset_release_file.file_name` (unique per draft since
     `20261101_02_draft_non_dicom_unique_name.sql`), or the file's relative
     path on disk from the in-place import.
   - DICOM pathology: has **no name** in the recordset. It needs a generated
     layout (such as patient/study/series/SOP) or its on-disk path.
   - ⚠ `unq_transfer_file (dataset_release_transfer_id, file_id)` allows one
     row per file per transfer, so a content-identical file under two names
     can't be tracked twice. With one package per recordset release, the same
     file can also show up in two packages of the same transfer. Rare, but it
     breaks the per-file status model.
3. **Reuse or create the package.** Unchanged members → adopt the existing
   Faspex package. Otherwise create one in Faspex 5 and upload its files (see
   *Options*).
4. **Get the public link** (package id + passcode → the `context=` URL) and
   store it on the recordset's transfer row.
5. **Fill the download pod**: `download_url`, `download_size`, and counts,
   through the existing WP download-page path.
6. **Mark the transfer** `success` or `failed`, with per-file status in
   `transfer_file`.

### Options for the transport

| | A. Faspex 5 API + Aspera upload | B. rclone into Faspex storage | C. Manual, record the link |
|---|---|---|---|
| How | Create the package through the Faspex 5 REST API, upload with `ascli faspex5 package send` (IBM's `aspera-cli`) or `ascp` / the Transfer SDK using the transfer spec Faspex returns, then read back the public link | `rclone copy` named files into Faspex storage | The curator builds the package in Faspex (as help@ today) and pastes the link per recordset |
| Creates a real package and link | Yes | **No**: packages are database records, and the bytes alone don't make one | Yes, by hand |
| Proprietary client | `ascli` is a Ruby gem; `ascp` comes with it or the SDK | no (rclone is already in the image) | no |
| Auth | Faspex 5 API client with JWT grant (client id/secret + key pair), set up by the Faspex admin | the missing `rclone.conf` | a person's login |
| Precedent in Posda | none | `ImportFromFaspex.py` | the current form field |
| Fits the daemon model | shell-out adapter or sidecar (TRANSFER_DAEMON.md already flags this) | easy | no daemon |

On B: Faspex 5 may be able to build a package from files already on its
storage ("send from a remote source", which `ascli` lists). If so, B becomes
the byte-moving half of A: rclone moves the bytes, the API creates the
package. That would skip the proprietary client entirely. **Unverified.**

The `ascli` and Faspex 5 details above come from IBM's docs and the `ascli`
source/README, not from TCIA's instance. Sources:
[aspera-cli Faspex5 plugin](https://rubydoc.info/gems/aspera-cli/Aspera/Cli/Plugins/Faspex5),
[aspera-cli README](https://www.rubydoc.info/gems/aspera-cli/file/README.md),
[IBM ascli lab](https://ibm-cloudintegration.github.io/Aspera-pot/labs/onprem/aspera-command-line/ascli/),
[Faspex 5.0 Guide](https://delivery04.dhe.ibm.com/sar/CMA/OSA/0apq7/0/IBM_Aspera_Faspex_5.0_Guide.pdf).

C is a runbook, like CRDC's manual one. Worth writing down first, since it
works today once the URL moves to the recordset level.

### Exploring Faspex — checklist *(2026-11-29; admin access available)*

Each item answers an open question below. Record findings here.

1. **Exact version.** Look for an About page or a version in the footer.
   Once an API client exists, `ascli faspex5 version` or `ascli faspex5
   health` reports it.
2. **API client.** *(2026-11-29: the user's account is a **shared inbox
   admin**, not a server admin, and has no Admin → Configurations menu. The
   client has to be created by the Faspex server admin.)*
   **Admin → Configurations → API Clients → Create**: name
   it, **activate JWT**, paste a public key, and note the **Client ID**. A
   JWT client can only act as an existing user, so decide which user (help@
   or a service account).
3. **Expiry settings.** Confirm where "never expire" is set (system default
   vs per package) so automated packages get it.
4. **Public links.** How a public download link is created for a package in
   the UI (the `external_download_package` type), and whether it can be
   created after the package is sent.
5. **Storage layout.** In the Posda container: `ls /nas/faspex`, then one
   level into a known package (such as `1043`). Does the directory name
   contain the package id, the title, or a UUID? This answers *Package →
   directory* (gap 4).
6. **Send from storage.** Whether a package can be created from files already
   on Faspex storage ("remote source" / shared folders). If yes, transport B
   (rclone in, API creates the package) needs no Aspera client.
7. **`rclone.conf`.** In the Posda container: `rclone listremotes` and
   `rclone config file`.

Sources for the menu path and `ascli` commands:
[aspera-cli README](https://www.rubydoc.info/gems/aspera-cli/4.24.0),
[Faspex5 plugin](https://www.rubydoc.info/gems/aspera-cli/Aspera/Cli/Plugins/Faspex5),
[PacGenesis: Faspex 5 Python API setup](https://pacgenesis.com/faspex-5-python-api-setup/).

### Open questions — Aspera

1. ✅ ~~What does an Aspera download look like?~~ A Faspex 5 public package
   link in `download_url` (above).
2. **Faspex admin side.** The exact 5.x version, whether we can get an API
   client (JWT), and which account packages should come from (help@ or a
   service account). The person who runs it is known.
3. ✅ ~~Granularity~~: one package per recordset release.
4. **Versioning.** Does v2 get a new package beside v1, or replace it?
   (✅ Packages through this system don't expire, 2026-11-29.)
5. **Where the link lives** (schema change above): `transfer_recordset`
   column(s), the general package record, and what happens to
   `transfer_aspera`.
6. **DICOM pathology in Aspera**: generated layout, on-disk path, or none?
7. **Package contents and names**: recordset `file_name` vs on-disk relative
   path, and whether a package includes a README or checksum list.
8. **Which daemon.** A third adapter in the shared-core model, a shell-out from
   one of the existing Go daemons, or a Python background process like
   `ImportFromFaspex.py`? The trigger notifies on `idc_transfer_channel` for
   every destination, so any listener has to filter on `asp`.
9. **`rclone.conf`**: where it actually is (see above), and whether it matters
   if we go with A.
10. **Fix or drop the `asp` manifest fallback**, and make the WP download-page
    path write `download_url` for `asp`.
