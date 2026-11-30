import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { LoadingState } from "@/components/ui/Spinner";
import { useToast } from "@/components/Toast";
import { toastError, toastSuccess } from "@/components/toastHelpers";
import { apiFetch, type ItemEnvelope, type ListEnvelope } from "@/lib/apiFetch";
import { draftImportStatusKey } from "@/lib/useDraftImportStatus";

const BASE = "/papi/v1/distribution/recordsets/drafts";

type Source = "link" | "folder" | "wordpress";

type AsperaPackage = { folder: string; title: string; package_uuid: string };

type PackagePreview = {
  folder: string;
  file_count: number;
  files: { file_name: string; path: string; is_stub: boolean }[];
};

// Exactly one of these names the package, as the API expects.
type PackageSource = { link: string } | { folder: string } | { from_wp: true };

function usePackages(enabled: boolean) {
  return useQuery({
    queryKey: ["aspera-packages"],
    enabled,
    queryFn: async () =>
      (await apiFetch<ListEnvelope<AsperaPackage>>(`${BASE}/aspera/packages`)).data,
  });
}

function usePackagePreview(draftId: number, source: PackageSource | null) {
  return useQuery({
    queryKey: ["draft-aspera-preview", draftId, source],
    enabled: source !== null,
    retry: false,
    queryFn: async () => {
      const params = new URLSearchParams(
        Object.entries(source ?? {}).map(([k, v]) => [k, String(v)]),
      );
      return (
        await apiFetch<ItemEnvelope<PackagePreview>>(
          `${BASE}/${draftId}/files/from-aspera/preview?${params}`,
        )
      ).data;
    },
  });
}

function files(n: number): string {
  return `${n.toLocaleString()} file${n === 1 ? "" : "s"}`;
}

/** Import an Aspera (Faspex) package into the draft as a background job,
 *  named by a public link, a package folder, or the recordset's WordPress
 *  download link. Merge only: the job adds the package's files, replacing a
 *  same-named non-DICOM file already in the draft. */
export default function DraftAsperaImport({
  draftId,
  wpLinked,
}: {
  draftId: number;
  wpLinked: boolean;
}) {
  const { addToast } = useToast();
  const queryClient = useQueryClient();
  const [sourceKind, setSourceKind] = useState<Source>("link");
  const [linkText, setLinkText] = useState("");
  const [link, setLink] = useState("");
  const [folder, setFolder] = useState("");
  const [folderFilter, setFolderFilter] = useState("");

  const sources: { key: Source; label: string }[] = [
    { key: "link", label: "Link" },
    { key: "folder", label: "Folder" },
    ...(wpLinked ? [{ key: "wordpress" as Source, label: "WordPress" }] : []),
  ];

  const source: PackageSource | null =
    sourceKind === "link"
      ? link
        ? { link }
        : null
      : sourceKind === "folder"
        ? folder
          ? { folder }
          : null
        : { from_wp: true };

  const packages = usePackages(sourceKind === "folder");
  // Matches the title or the package UUID, case-insensitively.
  const needle = folderFilter.trim().toLowerCase();
  const matchingPackages = (packages.data ?? []).filter((p) =>
    p.folder.toLowerCase().includes(needle),
  );
  const preview = usePackagePreview(draftId, source);

  const start = useMutation({
    mutationFn: () =>
      apiFetch<ItemEnvelope<{ subprocess_invocation_id: number }>>(
        `${BASE}/${draftId}/files/from-aspera`,
        { method: "POST", body: JSON.stringify(source) },
      ),
    onSuccess: () => {
      toastSuccess(addToast, "Aspera import started.");
      void queryClient.invalidateQueries({ queryKey: draftImportStatusKey(draftId) });
    },
    onError: (e) =>
      toastError(addToast, e instanceof Error ? e.message : "Could not start the import."),
  });

  return (
    <div className="space-y-3 text-sm">
      <div className="flex gap-1 rounded-md p-1" style={{ background: "var(--surface-alt)" }}>
        {sources.map((s) => (
          <button
            key={s.key}
            type="button"
            onClick={() => setSourceKind(s.key)}
            className="flex-1 rounded px-3 py-1 text-sm font-medium transition-colors"
            style={
              sourceKind === s.key
                ? { background: "var(--surface)", color: "var(--accent)" }
                : { color: "var(--muted)" }
            }
          >
            {s.label}
          </button>
        ))}
      </div>

      {sourceKind === "link" && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setLink(linkText.trim());
          }}
        >
          <input
            className="input flex-1"
            placeholder="Faspex public link"
            value={linkText}
            onChange={(e) => setLinkText(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={!linkText.trim()}>
            Preview
          </Button>
        </form>
      )}

      {sourceKind === "folder" && (
        <>
          {packages.isLoading && <LoadingState />}
          {packages.isError && (
            <p className="text-red-600 dark:text-red-400">{packages.error.message}</p>
          )}
          {packages.data && (
            <div className="space-y-1">
              <input
                className="input w-full"
                placeholder="Search packages"
                value={folderFilter}
                onChange={(e) => setFolderFilter(e.target.value)}
              />
              <ul
                className="max-h-48 overflow-auto rounded-md"
                style={{ border: "1px solid var(--border)" }}
              >
                {matchingPackages.map((p) => (
                  <li key={p.folder}>
                    <button
                      type="button"
                      onClick={() => setFolder(p.folder)}
                      className="w-full px-3 py-1.5 text-left"
                      style={
                        folder === p.folder
                          ? { background: "var(--surface-alt)", color: "var(--accent)" }
                          : undefined
                      }
                    >
                      {p.title}
                    </button>
                  </li>
                ))}
                {matchingPackages.length === 0 && (
                  <li className="px-3 py-1.5" style={{ color: "var(--muted)" }}>
                    No packages match.
                  </li>
                )}
              </ul>
            </div>
          )}
        </>
      )}

      {sourceKind === "wordpress" && (
        <p style={{ color: "var(--muted)" }}>
          The package linked from this recordset's WordPress download object.
        </p>
      )}

      {preview.isLoading && <LoadingState />}
      {preview.isError && (
        <p className="text-red-600 dark:text-red-400">{preview.error.message}</p>
      )}
      {preview.data && (
        <div className="space-y-2">
          <details>
            <summary className="cursor-pointer">
              <span className="font-medium">{preview.data.folder}</span> ·{" "}
              {files(preview.data.file_count)}
            </summary>
            <ul className="mt-1 max-h-48 overflow-auto font-mono text-xs">
              {preview.data.files.map((f) => (
                <li key={f.file_name}>{f.file_name}</li>
              ))}
            </ul>
          </details>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p style={{ color: "var(--muted)" }}>
              Same-named files already in the draft are replaced.
            </p>
            <Button
              size="sm"
              onClick={() => start.mutate()}
              disabled={preview.data.file_count === 0}
              loading={start.isPending}
            >
              Import {files(preview.data.file_count)}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
