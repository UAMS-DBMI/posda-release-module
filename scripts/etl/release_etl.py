"""Record live TCIA datasets in the Release Module, as if each had gone
through a full release cycle at its current WordPress version.

Runs as a pipeline of phases. Each phase is its own command, and a dataset
only enters a phase once it has finished the one before, so datasets move
through independently (an Aspera dataset can wait at content while the rest
go live).

    python scripts/etl/release_etl.py status    --input ETL_INPUT.csv --env prod
    python scripts/etl/release_etl.py structure --input ETL_INPUT.csv --env prod --all
    python scripts/etl/release_etl.py structure --input ETL_INPUT.csv --env prod --all --apply --confirm-prod

Phases, in order (the numbers are the original per-dataset steps):
  structure  1  create the dataset                       POST /distribution/datasets
             2  create each recordset                    POST /distribution/recordsets
             3  set each recordset's destination         PUT  /distribution/recordsets/{id}/destinations/{dest}
             4  link each recordset to its WP download   POST /manager/wp-object-map
             5  link the dataset to its WP page          POST /manager/wp-object-map
  drafts     6  create the dataset release (draft)       POST /distribution/datasets/{id}/releases
             7  an empty draft per recordset whose files
                don't come from a timepoint              POST /distribution/recordsets/{id}/drafts
  content    7a draft from the timepoint, file count checked  POST /distribution/recordsets/{id}/drafts
             7b pull the WP file into its draft          POST /distribution/recordsets/drafts/{id}/files/from-wp
             7c Aspera package import, from the link on
                the WP download: start the job (on --queue
                if given); later runs check it and, once it
                ends, the draft's file count against the
                job's count of the package
                                                         POST /distribution/recordsets/drafts/{id}/files/from-aspera
  publish    9  check each draft's file count first (as
                verify does), then publish each, QC exempt
                                                         POST /distribution/recordsets/drafts/{id}/publish
            10  mark the dataset release released        PUT  /distribution/datasets/releases/{id}
  transfers 11  record one done transfer per destination POST /distribution/datasets/releases/{id}/transfers
            11b the manifest pull: each download's current
                WP file or manifest becomes its transfer's
                download file (WordPress is only read)   POST /distribution/transfers/{id}/recordsets/{rr}/download-file/from-wp
  live      12  mark the dataset release live            PUT  /distribution/datasets/releases/{id}

`status` makes no API calls: it reads the input and the state file and counts
the datasets at each phase.

`verify` only reads: for each recordset with a draft it compares the draft's
file count with the expected count (the input's expected_files for a
timepoint, the package's count for Aspera, 1 for a WP file, 0 for empty), and
once published, the release's count too. It prints the mismatches and a
tally.

structure creates each dataset inactive, so it stays out of the default
Datasets list while the rest are recorded. `visibility --show` or `--hide` sets
it on datasets already created, at any phase (PUT /distribution/datasets/{id});
recordsets are left as they are.

Which datasets: --dataset PAGE_ID (repeatable), --limit N (the first N in the
input that are ready for the phase), or --all. Content can be run one source
at a time with --source timepoint | wp_file | aspera; a dataset leaves content
once all of its sources are done. Aspera imports run as background jobs that
can take hours: a run starts them and returns, and re-running content --source
aspera reports on them and finishes the ones that have ended. --queue NAME puts
the jobs on that work queue instead of the operation's default; nothing checks
a worker reads it. Datasets not ready for the
phase, or already past it, are skipped and counted.

Dry run by default: only GETs, then prints every call it would make. --apply
makes them; on prod it also needs --confirm-prod. A dry run of a phase only
covers datasets whose earlier phases were applied.

Reads PAPI_TARGET and PAPI_BEARER_TOKEN from .env.<development|production>.local
at the repo root. The token must resolve to the `system` user.

The input CSV (one row per recordset) is built outside this repo; columns:
page_post_id, page_type, dataset_name, version_number, version_date,
download_post_id, recordset_name, recordset_type, destination (idc, gc, wp,
asp, nbia, ctdc or blank), source (timepoint | wp_file | aspera | empty),
activity_id, timepoint_id, expected_files.

Step 4 runs before step 5 on purpose: linking a download while its dataset is
already linked to a WP page makes Posda add the download to that page, a
WordPress write. The script also checks the dataset has no link before every
step-4 call, and that each download is already on its page.

Nothing here writes to WordPress. Calls are limited to ALLOWED; anything else
raises before it is sent.

Resumable: each created id is saved to the state file (--state, default
release_etl_state-<env>.json beside the input, so a rebuilt input keeps it)
as soon as it exists, and a re-run continues from there. A dataset with no saved state is refused if Posda already has a
dataset with its name or a link to its page or downloads. A failure stops
the run, except with --source aspera, where the other datasets carry on and
the failed ones are listed at the end; a timeout counts as that dataset's
failure there, while losing the server still stops the run.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
ENV_FILES = {"dev": ".env.development.local", "prod": ".env.production.local"}

QC_EXEMPT_REASON = "released before the Release Module; recorded by the release ETL"
TRANSFER_NOTES = "Transfer done before the Release Module; recorded by the release ETL"
PAGE_TYPES = {"Collection": "collection", "Analysis Result": "analysis_result"}
PAGE_DOWNLOADS = {"collection": "collection_downloads", "analysis_result": "result_downloads"}
PAGE_DOI = {"collection": "collection_doi", "analysis_result": "result_doi"}
SOURCES = {"timepoint", "wp_file", "aspera", "empty"}

PHASES = ["structure", "drafts", "content", "publish", "transfers", "live"]

# (method, path regex) the script may call. Everything else is refused.
ALLOWED = [
    ("GET", r"/auth/users/me"),
    ("GET", r"/v1/distribution/lookups/(dataset-types|recordset-types|destinations)"),
    ("GET", r"/v1/distribution/datasets"),
    ("GET", r"/v1/distribution/datasets/\d+"),
    ("PUT", r"/v1/distribution/datasets/\d+"),
    ("GET", r"/v1/distribution/recordsets/\d+/drafts"),
    ("GET", r"/v1/manager/(collections|analysis-results|downloads)/\d+"),
    ("GET", r"/v1/manager/wp-object-map"),
    ("GET", r"/v1/manager/posda/dataset/\d+/wp-map"),
    ("POST", r"/v1/distribution/datasets"),
    ("POST", r"/v1/distribution/recordsets"),
    ("PUT", r"/v1/distribution/recordsets/\d+/destinations/\d+"),
    ("POST", r"/v1/manager/wp-object-map"),
    ("POST", r"/v1/distribution/datasets/\d+/releases"),
    ("POST", r"/v1/distribution/recordsets/\d+/drafts"),
    ("POST", r"/v1/distribution/recordsets/drafts/\d+/files/from-wp"),
    ("POST", r"/v1/distribution/recordsets/drafts/\d+/files/from-aspera"),
    ("GET", r"/v1/distribution/recordsets/drafts/\d+/import-status"),
    ("GET", r"/v1/distribution/recordsets/drafts/\d+/summary"),
    ("POST", r"/v1/distribution/recordsets/drafts/\d+/publish"),
    ("GET", r"/v1/distribution/recordsets/releases/\d+/summary"),
    ("PUT", r"/v1/distribution/datasets/releases/\d+"),
    ("POST", r"/v1/distribution/datasets/releases/\d+/transfers"),
    ("POST", r"/v1/distribution/transfers/\d+/recordsets/\d+/download-file/from-wp"),
]


class EtlError(RuntimeError):
    pass


class StopRun(EtlError):
    """Stops the run even where one dataset's failure wouldn't."""


class Api:
    def __init__(self, target: str, token: str, apply: bool):
        self.base = target.rstrip("/") + "/papi"
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"
        self.apply = apply

    def call(self, method: str, path: str, body=None, params=None, timeout=120, ok404=False):
        bare = path.split("?")[0]
        if not any(m == method and re.fullmatch(p, bare) for m, p in ALLOWED):
            raise EtlError(f"refused: {method} {path} is not on the allow-list")
        if method != "GET" and not self.apply:
            print(f"      would {method} {path} {json.dumps(body) if body is not None else ''}")
            return None
        r = self.session.request(method, self.base + path, json=body, params=params, timeout=timeout)
        if ok404 and r.status_code == 404:
            return None
        if not r.ok:
            raise EtlError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        try:
            return r.json()
        except ValueError:
            raise EtlError(
                f"{method} {r.url} -> {r.status_code}, not JSON "
                f"(content-type {r.headers.get('content-type', '?')!r}): {r.text[:200]!r}"
            ) from None

    def get(self, path, **kw):
        return self.call("GET", path, **kw)


def load_env(env: str) -> tuple[str, str]:
    path = REPO / ENV_FILES[env]
    if not path.exists():
        raise EtlError(f"{path.name} not found at the repo root")
    # Read it the way Vite (dotenv) does: optional "export ", quoted values,
    # and inline "# comments" on unquoted values.
    vals = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip()
        if v[:1] in ("'", '"', "`") and v[0] in v[1:]:
            v = v[1:v.index(v[0], 1)]
        else:
            v = v.split(" #", 1)[0].split("\t#", 1)[0].strip()
        vals[k] = v
    if not vals.get("PAPI_TARGET") or not vals.get("PAPI_BEARER_TOKEN"):
        raise EtlError(f"{path.name} needs PAPI_TARGET and PAPI_BEARER_TOKEN")
    return vals["PAPI_TARGET"], vals["PAPI_BEARER_TOKEN"]


def read_input(path: Path) -> dict[int, list[dict]]:
    """Datasets in input order, each a list of its recordset rows."""
    by_page = defaultdict(list)
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["source"] not in SOURCES:
                raise EtlError(f"page {r['page_post_id']}: unknown source {r['source']!r}")
            by_page[int(r["page_post_id"])].append(r)
    return by_page


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def get(self, page_id: int) -> dict:
        """Read-only view; empty for a dataset the state file doesn't know."""
        return self.data.get(str(page_id), {"recordsets": {}})

    def ds(self, page_id: int) -> dict:
        return self.data.setdefault(str(page_id), {"recordsets": {}})

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=1, sort_keys=True), encoding="utf-8")


# --- Where a dataset is in the pipeline (from the state file alone) ---

def _rs(s: dict, r: dict) -> dict:
    return s.get("recordsets", {}).get(r["download_post_id"], {})


def _content_done(rs: dict, r: dict) -> bool:
    if r["source"] == "timepoint":
        return rs.get("files_ok", False)
    if r["source"] == "wp_file":
        return rs.get("wp_file_pulled", False)
    if r["source"] == "aspera":
        return rs.get("aspera_imported", False)
    return "draft_id" in rs  # empty


def phase_done(phase: str, s: dict, rows: list[dict]) -> bool:
    if s.get("done"):  # finished before the pipeline existed (the pilot)
        return True
    if phase == "structure":
        return ("dataset_id" in s and s.get("page_linked", False) and all(
            "recordset_id" in _rs(s, r) and _rs(s, r).get("download_linked")
            and (not r["destination"] or _rs(s, r).get("destination_set")) for r in rows))
    if phase == "drafts":
        return "dataset_release_id" in s and all(
            r["source"] == "timepoint" or "draft_id" in _rs(s, r) for r in rows)
    if phase == "content":
        return all(_content_done(_rs(s, r), r) for r in rows)
    if phase == "publish":
        return s.get("released", False) and all("recordset_release_id" in _rs(s, r) for r in rows)
    if phase == "transfers":
        dests = {r["destination"] for r in rows if r["destination"]}
        return dests <= set(s.get("transfers", {})) and s.get("download_files_done", False)
    if phase == "live":
        return s.get("live", False)
    raise ValueError(phase)


def current_phase(s: dict, rows: list[dict]) -> str:
    """The first phase not finished, or 'done'."""
    for p in PHASES:
        if not phase_done(p, s, rows):
            return p
    return "done"


# --- WordPress and Posda checks (GETs only) ---

def lookups(api: Api) -> dict:
    def ids(path, key, val):
        return {r[val]: r[key] for r in api.get(path)["data"]}
    return {
        "dataset_type": ids("/v1/distribution/lookups/dataset-types", "dataset_type_id", "dataset_type_name"),
        "recordset_type": ids("/v1/distribution/lookups/recordset-types", "recordset_type_id", "recordset_type_name"),
        "destination": ids("/v1/distribution/lookups/destinations", "destination_id", "destination_abbr"),
    }


def check_lookups(lk: dict, rows: list[dict]):
    for r in rows:
        if r["recordset_type"] not in lk["recordset_type"]:
            raise EtlError(f"unknown recordset type {r['recordset_type']!r}")
        if r["destination"] and r["destination"] not in lk["destination"]:
            raise EtlError(f"unknown destination {r['destination']!r} (is the ctdc migration applied?)")
    if rows[0]["page_type"] not in lk["dataset_type"]:
        raise EtlError(f"unknown dataset type {rows[0]['page_type']!r}")


def check_wp(api: Api, rows: list[dict]) -> dict:
    """Read-only checks against WordPress; returns what the steps need."""
    first = rows[0]
    wp_type = PAGE_TYPES[first["page_type"]]
    endpoint = "collections" if wp_type == "collection" else "analysis-results"
    page = api.get(f"/v1/manager/{endpoint}/{first['page_post_id']}")
    problems = []
    if page.get("status") != "publish":
        problems.append(f"page status is {page.get('status')!r}")
    if str(page.get("version_number")) != str(first["version_number"]):
        problems.append(f"page is version {page.get('version_number')}, input says {first['version_number']}")
    on_page = set(page.get(PAGE_DOWNLOADS[wp_type]) or [])
    downloads = {}
    for r in rows:
        did = int(r["download_post_id"])
        if did not in on_page:
            problems.append(f"download {did} ({r['recordset_name']}) is not on the page")
        d = api.get(f"/v1/manager/downloads/{did}")
        if d.get("status") != "publish":
            problems.append(f"download {did} status is {d.get('status')!r}")
        if r["source"] == "wp_file" and not d.get("download_file"):
            problems.append(f"download {did} has no attached file to pull")
        downloads[did] = d
    if problems:
        raise EtlError("WordPress check failed: " + "; ".join(problems))
    doi = (page.get(PAGE_DOI[wp_type]) or "").strip() or None
    return {"wp_type": wp_type, "page": page, "downloads": downloads, "doi": doi}


def check_not_in_posda(api: Api, rows: list[dict], wp: dict):
    """A dataset with no saved state must not already exist in Posda."""
    name = rows[0]["dataset_name"]
    found = [d for d in api.get("/v1/distribution/datasets", params={"search": name})["data"]
             if d["dataset_name"] == name]
    if found:
        raise EtlError(f"Posda already has dataset {name!r} (id {found[0]['dataset_id']}) and there is no saved state")
    page_id = int(rows[0]["page_post_id"])
    for m in api.get("/v1/manager/wp-object-map", params={"wp_object_type": wp["wp_type"]})["data"]:
        if m["wp_object_id"] == page_id:
            raise EtlError(f"WP page {page_id} is already linked ({m['posda_object_type']} {m['posda_object_id']})")
    linked = {m["wp_object_id"]: m for m in api.get("/v1/manager/wp-object-map", params={"wp_object_type": "download"})["data"]}
    for r in rows:
        m = linked.get(int(r["download_post_id"]))
        if m:
            raise EtlError(f"WP download {r['download_post_id']} is already linked (recordset {m['posda_object_id']})")


# --- The phases. Each does only its own steps and skips any already saved. ---

class Run:
    """One dataset in one phase: the API, its state and a save helper."""

    def __init__(self, api: Api, state: State, lk: dict, rows: list[dict], wp: dict,
                 source: str | None = None, queue: str | None = None):
        self.api, self.state, self.lk, self.rows, self.wp = api, state, lk, rows, wp
        self.source = source  # content: only this source's recordsets
        self.queue = queue  # content: the work queue for Aspera import jobs
        self.first = rows[0]
        self.page_id = int(self.first["page_post_id"])
        self.s = state.ds(self.page_id)
        self.version = int(self.first["version_number"])
        self.released = f"{self.first['version_date']}T00:00:00"

    def save(self, key, value, into=None):
        if value is not None:
            (self.s if into is None else into)[key] = value
            self.state.save()

    def flag(self, key, into=None):
        """Mark a step done -- only when the call was really made."""
        self.save(key, True if self.api.apply else None, into)

    def rs(self, r: dict) -> dict:
        return self.s["recordsets"].setdefault(r["download_post_id"], {})


def phase_structure(x: Run):
    api, s, lk = x.api, x.s, x.lk
    if "dataset_id" not in s:
        check_not_in_posda(api, x.rows, x.wp)
        res = api.call("POST", "/v1/distribution/datasets", {
            "dataset_type_id": lk["dataset_type"][x.first["page_type"]],
            "dataset_name": x.first["dataset_name"],
            "dataset_doi": x.wp["doi"],
            # Hidden from the default Datasets list until `visibility --show`.
            "active": False,
        })
        x.save("dataset_id", res and res["data"]["dataset_id"])
    dataset_id = s.get("dataset_id", 0)

    for r in x.rows:
        did = r["download_post_id"]
        rs = x.rs(r)
        if "recordset_id" not in rs:
            res = api.call("POST", "/v1/distribution/recordsets", {
                "dataset_id": dataset_id,
                "recordset_type_id": lk["recordset_type"][r["recordset_type"]],
                "recordset_name": r["recordset_name"],
            })
            x.save("recordset_id", res and res["data"]["recordset_id"], rs)
        rid = rs.get("recordset_id", 0)
        if r["destination"] and not rs.get("destination_set"):
            api.call("PUT", f"/v1/distribution/recordsets/{rid}/destinations/{lk['destination'][r['destination']]}",
                     {"default_display": True})
            x.flag("destination_set", rs)
        # The dataset must not be linked yet, or Posda writes the WP page.
        if not rs.get("download_linked"):
            if api.apply and api.get(f"/v1/manager/posda/dataset/{dataset_id}/wp-map", ok404=True) is not None:
                raise EtlError("dataset is already linked to its WP page; refusing to link a download (WP write)")
            d = x.wp["downloads"][int(did)]
            api.call("POST", "/v1/manager/wp-object-map", {
                "posda_object_type": "recordset", "posda_object_id": rid,
                "wp_object_type": "download", "wp_object_id": int(did),
                "wp_edit_url": d.get("edit_url"), "wp_view_url": d.get("view_url"),
            })
            x.flag("download_linked", rs)

    if not s.get("page_linked"):
        page = x.wp["page"]
        api.call("POST", "/v1/manager/wp-object-map", {
            "posda_object_type": "dataset", "posda_object_id": dataset_id,
            "wp_object_type": x.wp["wp_type"], "wp_object_id": x.page_id,
            "wp_edit_url": page.get("edit_url"), "wp_view_url": page.get("view_url"),
        })
        x.flag("page_linked")


def _create_draft(x: Run, r: dict, body: dict, timeout: int) -> dict | None:
    rs = x.rs(r)
    rid = rs.get("recordset_id", 0)
    if x.api.apply and x.api.get(f"/v1/distribution/recordsets/{rid}/drafts")["data"]:
        raise EtlError(f"recordset {rid} already has a draft that the state file doesn't know; check it")
    res = x.api.call("POST", f"/v1/distribution/recordsets/{rid}/drafts",
                     {"draft_notes": "Recorded by the release ETL", **body}, timeout=timeout)
    x.save("draft_id", res and res["data"]["recordset_draft_id"], rs)
    return res


def phase_drafts(x: Run):
    s = x.s
    if "dataset_release_id" not in s:
        res = x.api.call("POST", f"/v1/distribution/datasets/{s.get('dataset_id', 0)}/releases", {
            "release_number": x.version,
            "release_doi": x.wp["doi"],
            "release_notes": x.wp["page"].get("version_change_log") or None,
            "release_status": "draft",
        })
        x.save("dataset_release_id", res and res["data"]["dataset_release_id"])
    # Timepoint drafts are made with their files, in content.
    for r in x.rows:
        if r["source"] != "timepoint" and "draft_id" not in x.rs(r):
            _create_draft(x, r, {}, timeout=120)


def phase_content(x: Run):
    for r in x.rows:
        if x.source and r["source"] != x.source:
            continue
        rs = x.rs(r)
        if r["source"] == "timepoint" and "draft_id" not in rs:
            # Copies the timepoint's files inside the request.
            res = _create_draft(x, r, {"activity_timepoint_id": int(r["timepoint_id"])}, timeout=1800)
            if res:
                got = res["data"]["file_count"]
                if got != int(r["expected_files"]):
                    x.save("files_got", got, rs)
                    raise EtlError(f"draft {rs['draft_id']} ({r['recordset_name']}) has {got} files, "
                                   f"expected {r['expected_files']}")
                x.flag("files_ok", rs)
        elif r["source"] == "timepoint" and not rs.get("files_ok"):
            raise EtlError(f"draft {rs['draft_id']} ({r['recordset_name']}) had {rs.get('files_got')} files, "
                           f"expected {r['expected_files']}; resolve it by hand")
        elif r["source"] == "wp_file" and not rs.get("wp_file_pulled"):
            res = x.api.call("POST", f"/v1/distribution/recordsets/drafts/{rs.get('draft_id', 0)}/files/from-wp",
                             timeout=600)
            x.save("wp_file_pulled", True if res else None, rs)
        elif r["source"] == "aspera" and not rs.get("aspera_imported"):
            _aspera_import(x, r, rs)


def _aspera_import(x: Run, r: dict, rs: dict):
    """Start the package import, or check on one already started. The job runs
    in the background; this never waits for it."""
    name = r["recordset_name"]
    draft = f"/v1/distribution/recordsets/drafts/{rs.get('draft_id', 0)}"
    if "aspera_files_got" in rs:
        raise EtlError(f"draft {rs['draft_id']} ({name}) got {rs['aspera_files_got']} files from "
                       f"{rs['aspera_folder']}, expected {rs['aspera_expected_files']}; resolve it by hand")
    if "aspera_invocation_id" not in rs:
        # No preview first: it lists the whole package inside the request, which
        # times out on a large one. The job counts the files itself.
        body = {"from_wp": True, **({"queue": x.queue} if x.queue else {})}
        res = x.api.call("POST", f"{draft}/files/from-aspera", body, timeout=600)
        if res:
            d = res["data"]
            # A server without the queue field ignores it and says nothing.
            used = d.get("queue", "the operation's default queue")
            print(f"      {name}: import started, invocation {d['subprocess_invocation_id']} on {used}, "
                  f"from {d['folder']}")
            # Saved before any check: the job is running either way.
            x.save("aspera_invocation_id", d["subprocess_invocation_id"], rs)
            x.save("aspera_folder", d["folder"], rs)
            if x.queue and used != x.queue:
                raise StopRun(f"{name}: asked for queue {x.queue}, the job went on {used} "
                              "(is the server's queue support deployed?)")
        return
    st = x.api.get(f"{draft}/import-status")["data"]
    if st["locked"]:
        job = st.get("job") or {}
        mine = job.get("subprocess_invocation_id") == rs["aspera_invocation_id"]
        print(f"      {name}: importing, invocation {job.get('subprocess_invocation_id')}"
              f" ({job.get('status') or 'queued'})" + ("" if mine else " -- not the one this ETL started"))
        return
    # The job has ended. The server doesn't keep whether it failed, so the
    # check is the draft's file count against the job's own count of the package.
    got = x.api.get(f"{draft}/summary")["data"]["total_files"]
    expected = rs.get("aspera_expected_files")  # saved at the start by earlier versions
    if expected is None:
        if "last_import" not in st:
            print(f"      {name}: ended with {got} files, not confirmed: "
                  "this server's import-status doesn't give the job's count yet")
            return
        event = st["last_import"] or {}
        expected = event.get("import_expected_count")
        if not expected or Path(event.get("import_origin") or "").name != rs["aspera_folder"]:
            raise EtlError(f"{name}: the job ended before importing anything from {rs['aspera_folder']} "
                           f"(a missing stub target, or an empty package); "
                           f"check invocation {rs['aspera_invocation_id']}")
        x.save("aspera_expected_files", expected if x.api.apply else None, rs)
    if got != expected:
        x.save("aspera_files_got", got if x.api.apply else None, rs)
        raise EtlError(f"draft {rs['draft_id']} ({name}) has {got} files from {rs['aspera_folder']}, "
                       f"expected {expected}; check invocation {rs['aspera_invocation_id']}")
    print(f"      {name}: imported {got} files from {rs['aspera_folder']}")
    x.flag("aspera_imported", rs)


def phase_publish(x: Run):
    # Count every draft still to publish before publishing any of them: a
    # draft can be fixed, a published release can't.
    bad = []
    for r in x.rows:
        rs = x.rs(r)
        if "recordset_release_id" in rs:
            continue
        got = x.api.get(f"/v1/distribution/recordsets/drafts/{rs.get('draft_id', 0)}/summary")["data"]["total_files"]
        exp = _expected(r, rs)
        if exp is not None and got != exp:
            bad.append(f"{r['recordset_name']} (draft {rs.get('draft_id')}) has {got}, expected {exp}")
    if bad:
        raise EtlError("file counts off, nothing published: " + "; ".join(bad))
    for r in x.rows:
        rs = x.rs(r)
        if "recordset_release_id" not in rs:
            res = x.api.call("POST", f"/v1/distribution/recordsets/drafts/{rs.get('draft_id', 0)}/publish", {
                "release_number": x.version,
                "release_date": x.released,
                "qc_exempt_reason": QC_EXEMPT_REASON,
            }, timeout=600)
            x.save("recordset_release_id", res and res["data"]["recordset_release_id"], rs)
    if not x.s.get("released"):
        x.api.call("PUT", f"/v1/distribution/datasets/releases/{x.s.get('dataset_release_id', 0)}",
                   {"release_status": "released", "release_date": x.released})
        x.flag("released")


def phase_transfers(x: Run):
    # One done transfer per destination, never queued.
    by_dest = defaultdict(list)
    for r in x.rows:
        if r["destination"]:
            by_dest[r["destination"]].append(x.rs(r).get("recordset_release_id", 0))
    transfers = x.s.setdefault("transfers", {})
    for dest, rr_ids in sorted(by_dest.items()):
        if dest in transfers:
            continue
        res = x.api.call("POST", f"/v1/distribution/datasets/releases/{x.s.get('dataset_release_id', 0)}/transfers", {
            "destination_id": x.lk["destination"][dest],
            "transfer_name": f"{x.first['dataset_name']} v{x.version} {dest}",
            "transfer_status": "success",
            "transfer_notes": TRANSFER_NOTES,
            "recordset_release_ids": rr_ids,
        })
        x.save(dest, res and res["data"]["dataset_release_transfer_id"], transfers)

    # The manifest pull: each download's current file (manifest or WP data
    # file) becomes its transfer's download file. Aspera downloads link a
    # Faspex package instead, so they have nothing to pull.
    for r in x.rows:
        rs = x.rs(r)
        if not r["destination"] or r["destination"] == "asp" or rs.get("download_file_pulled"):
            continue
        tid = transfers.get(r["destination"], 0)
        rrid = rs.get("recordset_release_id", 0)
        res = x.api.call(
            "POST", f"/v1/distribution/transfers/{tid}/recordsets/{rrid}/download-file/from-wp",
            timeout=600)
        if res:
            print(f"      {r['recordset_name']}: {res['data']['file_name']} (file {res['data']['file_id']})")
        x.flag("download_file_pulled", rs)
    if x.api.apply and all(
            x.rs(r).get("download_file_pulled") for r in x.rows
            if r["destination"] and r["destination"] != "asp"):
        x.flag("download_files_done")


def phase_live(x: Run):
    if not x.s.get("live"):
        x.api.call("PUT", f"/v1/distribution/datasets/releases/{x.s.get('dataset_release_id', 0)}",
                   {"release_status": "live"})
        x.flag("live")
        x.flag("done")


PHASE_FUNCS = {
    "structure": phase_structure,
    "drafts": phase_drafts,
    "content": phase_content,
    "publish": phase_publish,
    "transfers": phase_transfers,
    "live": phase_live,
}


# --- Commands ---

def cmd_visibility(a, by_page: dict, state: State) -> int:
    """Set `active` on datasets the ETL has created, whatever their phase.
    Only the dataset: its recordsets are left as they are."""
    if a.show == a.hide:
        print("say --show or --hide")
        return 2
    if a.apply and a.env == "prod" and not a.confirm_prod:
        print("--apply on prod needs --confirm-prod")
        return 2
    if not (a.dataset or a.limit is not None or a.all):
        print("say which datasets: --dataset PAGE_ID, --limit N or --all")
        return 2
    want = bool(a.show)
    pages = [p for p in (a.dataset or list(by_page)) if "dataset_id" in state.get(p)]
    if a.dataset and len(pages) < len(a.dataset):
        print(f"skipped, not created yet: {sorted(set(a.dataset) - set(pages))}")
    if a.limit is not None:
        pages = pages[:a.limit]
    try:
        target, token = load_env(a.env)
        api = Api(target, token, a.apply)
        me = api.get("/auth/users/me")
        print(f"{a.env}: {target} as {me.get('username')}{'' if a.apply else ' (dry run)'}")
        if me.get("username") != "system":
            print("the token must resolve to the system user")
            return 2
        changed = 0
        for page_id in pages:
            did = state.get(page_id)["dataset_id"]
            d = api.get(f"/v1/distribution/datasets/{did}")
            d = d.get("data", d)
            if d["active"] == want:
                continue
            print(f"   {d['dataset_name']} (dataset {did}): {'show' if want else 'hide'}")
            api.call("PUT", f"/v1/distribution/datasets/{did}", {"active": want})
            changed += 1
    except (EtlError, requests.RequestException) as e:
        print(f"STOPPED: {e}")
        return 1
    verb = "shown" if want else "hidden"
    print(f"\n{len(pages)} dataset(s) checked; {changed} {'' if a.apply else 'would be '}{verb}, "
          f"{len(pages) - changed} already {verb}")
    return 0


def _expected(r: dict, rs: dict):
    if r["source"] == "timepoint":
        return int(r["expected_files"])
    if r["source"] == "aspera":
        return rs.get("aspera_expected_files")
    return 1 if r["source"] == "wp_file" else 0


def cmd_verify(a, by_page: dict, state: State) -> int:
    """Read-only: draft file counts against the expected count, and once
    published, the release's against both."""
    if not (a.dataset or a.limit is not None or a.all):
        print("say which datasets: --dataset PAGE_ID, --limit N or --all")
        return 2
    pages = [p for p in (a.dataset or list(by_page))
             if any(rs.get("draft_id") for rs in state.get(p)["recordsets"].values())]
    if a.dataset and len(pages) < len(a.dataset):
        print(f"skipped, no drafts yet: {sorted(set(a.dataset) - set(pages))}")
    if a.limit is not None:
        pages = pages[:a.limit]
    tally = Counter()
    try:
        target, token = load_env(a.env)
        api = Api(target, token, False)
        me = api.get("/auth/users/me")
        print(f"{a.env}: {target} as {me.get('username')} (read only)")
        base = "/v1/distribution/recordsets"
        for n, page_id in enumerate(pages, 1):
            s = state.get(page_id)
            print(f"   [{n}/{len(pages)}] {by_page[page_id][0]['dataset_name']} (page {page_id})", flush=True)
            for r in by_page[page_id]:
                rs = _rs(s, r)
                if not rs.get("draft_id"):
                    tally["no draft yet"] += 1
                    continue
                dft = api.get(f"{base}/drafts/{rs['draft_id']}/summary")["data"]["total_files"]
                exp = _expected(r, rs)
                rrid = rs.get("recordset_release_id")
                rel = rrid and api.get(f"{base}/releases/{rrid}/summary")["data"]["total_files"]
                if exp is None and not rrid:
                    tally["draft, nothing to compare yet"] += 1  # Aspera, not imported
                    continue
                if (exp is None or dft == exp) and (not rrid or rel == dft):
                    tally["ok, published" if rrid else "ok, draft"] += 1
                    continue
                tally["mismatch"] += 1
                where = f"release {rrid} has {rel}, " if rrid else "not published, "
                print(f"      {r['recordset_name']} ({r['source']}): "
                      f"{where}draft {rs['draft_id']} has {dft}, expected {'?' if exp is None else exp}")
    except (EtlError, requests.RequestException) as e:
        print(f"STOPPED: {e}")
        return 1
    print(f"\n{len(pages)} dataset(s) checked: {dict(tally)}")
    return 1 if tally["mismatch"] else 0


def cmd_status(by_page: dict, state: State, verbose: bool) -> int:
    at = Counter()
    for page_id, rows in by_page.items():
        p = current_phase(state.get(page_id), rows)
        at[p] += 1
        if verbose:
            print(f"  {p:10} {page_id:>6} {rows[0]['dataset_name']}")
    print(f"{state.path.name}: {len(by_page)} datasets in the input")
    for p in PHASES + ["done"]:
        print(f"  {p:10} {at[p]:4}" + ("   (next phase to run for these)" if p != "done" and at[p] else ""))
    return 0


def select(a, by_page: dict, state: State, phase: str) -> tuple[list[int], Counter]:
    """The datasets to run, and why the others were left out."""
    skipped = Counter()
    if a.dataset:
        missing = [d for d in a.dataset if d not in by_page]
        if missing:
            raise EtlError(f"not in the input: {missing}")
        candidates = a.dataset
    else:
        candidates = list(by_page)
    chosen = []
    for page_id in candidates:
        rows = by_page[page_id]
        at = current_phase(state.get(page_id), rows)
        if at == phase and a.source:
            s = state.get(page_id)
            todo = [r for r in rows if r["source"] == a.source and not _content_done(_rs(s, r), r)]
            if todo:
                chosen.append(page_id)
            else:
                skipped[f"no {a.source} recordsets left"] += 1
        elif at == phase:
            chosen.append(page_id)
        elif at == "done" or PHASES.index(at) > PHASES.index(phase):
            skipped["already past this phase"] += 1
        else:
            skipped[f"still at {at}"] += 1
    if a.limit is not None:
        chosen = chosen[:a.limit]
    return chosen, skipped


def cmd_phase(a, phase: str, by_page: dict, state: State) -> int:
    if a.apply and a.env == "prod" and not a.confirm_prod:
        print("--apply on prod needs --confirm-prod")
        return 2
    if not (a.dataset or a.limit is not None or a.all):
        print("say which datasets: --dataset PAGE_ID, --limit N or --all")
        return 2
    if (a.source or a.queue) and phase != "content":
        print("--source and --queue only apply to the content phase")
        return 2
    chosen, skipped = select(a, by_page, state, phase)
    print(f"{phase}: {len(chosen)} dataset(s) to run" +
          (f"; skipped {dict(skipped)}" if skipped else ""))
    if not chosen:
        return 0

    try:
        target, token = load_env(a.env)
        api = Api(target, token, a.apply)
        me = api.get("/auth/users/me")
        print(f"{a.env}: {target} as {me.get('username')}{'' if a.apply else ' (dry run)'}")
        if me.get("username") != "system":
            print("the token must resolve to the system user")
            return 2
        lk = lookups(api)
    except (EtlError, requests.RequestException) as e:
        print(f"STOPPED at startup: {e}")
        return 1

    finished = 0
    failed = []
    for page_id in chosen:
        rows = by_page[page_id]
        print(f"\n== {rows[0]['dataset_name']} v{rows[0]['version_number']} (WP page {page_id}, {len(rows)} recordsets)")
        try:
            check_lookups(lk, rows)
            wp = check_wp(api, rows)
            PHASE_FUNCS[phase](Run(api, state, lk, rows, wp, a.source, a.queue))
        except (EtlError, requests.RequestException) as e:
            # One Aspera package's trouble shouldn't hold up the others, nor
            # should a slow reply while the imports keep the server busy;
            # losing the server, or the wrong queue, should.
            timed_out = isinstance(e, requests.Timeout)
            if a.source == "aspera" and (timed_out or (
                    isinstance(e, EtlError) and not isinstance(e, StopRun))):
                print(f"   FAILED: {e}" + (
                    " (timed out; if this was a start, its job may be running "
                    "unrecorded, and the next run is refused as DRAFT_LOCKED)" if timed_out else ""))
                failed.append(f"{rows[0]['dataset_name']} ({page_id})")
                continue
            print(f"   STOPPED: {e}")
            print(f"\n{phase}: {finished} finished before the stop")
            if failed:
                print(f"failed: {', '.join(failed)}")
            return 1
        if phase_done(phase, state.get(page_id), rows):
            finished += 1
            print(f"   {phase} done")
        elif a.source and api.apply and all(
                _content_done(_rs(state.get(page_id), r), r) for r in rows if r["source"] == a.source):
            print(f"   {a.source} done; other content still to come")
        else:
            print("   dry run: nothing written" if not api.apply else f"   {phase} not finished (see above)")
    print(f"\n{phase}: {finished} of {len(chosen)} finished")
    if failed:
        print(f"{len(failed)} failed: {', '.join(failed)}")
    return 1 if failed else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("command", choices=["status"] + PHASES + ["visibility", "verify"])
    p.add_argument("--input", required=True, type=Path, help="ETL input CSV")
    p.add_argument("--env", required=True, choices=sorted(ENV_FILES))
    p.add_argument("--state", type=Path, help="state file (default: next to the input)")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--dataset", type=int, action="append", help="WP page id (repeatable)")
    sel.add_argument("--all", action="store_true", help="every dataset ready for the phase")
    p.add_argument("--limit", type=int, help="at most N datasets (with --all or alone)")
    p.add_argument("--source", choices=["timepoint", "wp_file", "aspera"],
                   help="content: only this source (activity timepoints, WordPress files, Aspera packages)")
    p.add_argument("--queue", help="content: the work queue for Aspera import jobs (default: the operation's own)")
    p.add_argument("--apply", action="store_true", help="make the calls (default: dry run)")
    p.add_argument("--confirm-prod", action="store_true", help="required with --apply on prod")
    p.add_argument("-v", "--verbose", action="store_true", help="status: list every dataset")
    p.add_argument("--show", action="store_true", help="visibility: set the datasets active")
    p.add_argument("--hide", action="store_true", help="visibility: set the datasets inactive")
    a = p.parse_args()

    try:
        by_page = read_input(a.input)
    except EtlError as e:
        print(e)
        return 2
    # One state file per environment, beside the input, whatever the input's
    # date: a rebuilt input carries on from the same state.
    state = State(a.state or a.input.parent / f"release_etl_state-{a.env}.json")
    if a.command == "status":
        return cmd_status(by_page, state, a.verbose)
    if a.command == "visibility":
        return cmd_visibility(a, by_page, state)
    if a.show or a.hide:
        print("--show and --hide only apply to visibility")
        return 2
    if a.command == "verify":
        return cmd_verify(a, by_page, state)
    try:
        return cmd_phase(a, a.command, by_page, state)
    except EtlError as e:
        print(e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
