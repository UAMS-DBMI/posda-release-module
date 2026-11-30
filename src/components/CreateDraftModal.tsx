import { useState } from "react";
import Modal from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { LoadingState } from "@/components/ui/Spinner";
import { useToast } from "@/components/Toast";
import { toastError, toastSuccess } from "@/components/toastHelpers";
import { useCreateRecordsetDraft } from "@/lib/useCycle";
import { useRecordsetReleases } from "@/lib/useRecordsetReleases";

type Start = "latest" | "empty";

type CreateDraftModalProps = {
  open: boolean;
  onClose: () => void;
  datasetId: string | undefined;
  recordsetId: number;
  recordsetName: string;
  /** Optional: for callers whose drafts list isn't react-query, so the
   *  `dataset-cycle` invalidation can't reach it. */
  onCreated?: () => void;
};

/** Create one recordset draft for the active cycle, starting as a copy of the
 *  recordset's latest release (the default) or empty. Every other source is
 *  added afterwards from Manage Files. Assemble opens this per row. */
export default function CreateDraftModal({
  open,
  onClose,
  datasetId,
  recordsetId,
  recordsetName,
  onCreated,
}: CreateDraftModalProps) {
  const { addToast } = useToast();
  const create = useCreateRecordsetDraft(datasetId);
  const releases = useRecordsetReleases(recordsetId, open);
  const [start, setStart] = useState<Start>("latest");
  const [submitting, setSubmitting] = useState(false);

  // Draft releases (still being filled) have no number; skip them.
  const latest = (releases.data ?? [])
    .filter((r) => r.release_status === "released")
    .sort((a, b) => Number(b.release_number) - Number(a.release_number))[0];
  const copyLatest = latest !== undefined && start === "latest";

  function handleClose() {
    setStart("latest");
    onClose();
  }

  async function handleCreate() {
    setSubmitting(true);
    try {
      await create.mutateAsync({
        recordset_id: recordsetId,
        cloned_from_release_id: copyLatest ? latest.recordset_release_id : undefined,
      });
      toastSuccess(addToast, `Draft created for ${recordsetName}.`);
      onCreated?.();
      handleClose();
    } catch (e) {
      toastError(
        addToast,
        e instanceof Error ? e.message : "Could not create the draft.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  const choices: { key: Start; label: string }[] = latest
    ? [
        { key: "latest", label: `Copy of release ${latest.release_number} (latest)` },
        { key: "empty", label: "Empty" },
      ]
    : [];

  return (
    <Modal
      open={open}
      onClose={handleClose}
      size="xl"
      title={`Create Draft — ${recordsetName}`}
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={submitting}>
            Cancel
          </Button>
          <Button
            onClick={() => void handleCreate()}
            disabled={submitting || releases.isLoading}
            loading={submitting}
          >
            Create Draft
          </Button>
        </>
      }
    >
      <div className="mt-3 space-y-3 text-sm">
        {releases.isLoading && <LoadingState label="Loading releases..." />}
        {releases.isError && (
          <p className="text-red-600 dark:text-red-400">Could not load releases.</p>
        )}
        {releases.data && !latest && <p>Start an empty draft.</p>}
        {choices.length > 0 && (
          <div
            className="flex gap-1 rounded-md p-1"
            style={{ background: "var(--surface-alt)" }}
          >
            {choices.map((c) => (
              <button
                key={c.key}
                type="button"
                onClick={() => setStart(c.key)}
                className="flex-1 rounded px-3 py-1.5 text-sm font-medium transition-colors"
                style={
                  start === c.key
                    ? { background: "var(--surface)", color: "var(--accent)" }
                    : { color: "var(--muted)" }
                }
              >
                {c.label}
              </button>
            ))}
          </div>
        )}
        <p style={{ color: "var(--muted)" }}>Add more files from Manage Files.</p>
      </div>
    </Modal>
  );
}
