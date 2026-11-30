import { useQuery } from "@tanstack/react-query";
import { apiFetch, type ItemEnvelope } from "@/lib/apiFetch";

const POLL_MS = 5000;

export type DraftImportJob = {
  subprocess_invocation_id: number;
  when_invoked: string | null;
};

export type DraftImportStatus = {
  draft_id: number;
  locked: boolean;
  job: DraftImportJob | null;
};

export function draftImportStatusKey(draftId: number) {
  return ["draft-import-status", draftId] as const;
}

/** Whether a background import holds the draft. Polls while it does, so the
 *  lock clearing is noticed; otherwise reads once. */
export function useDraftImportStatus(draftId: number | null) {
  return useQuery({
    queryKey: draftImportStatusKey(draftId ?? 0),
    enabled: draftId != null,
    queryFn: async () =>
      (
        await apiFetch<ItemEnvelope<DraftImportStatus>>(
          `/papi/v1/distribution/recordsets/drafts/${draftId}/import-status`,
        )
      ).data,
    refetchInterval: (query) => (query.state.data?.locked ? POLL_MS : false),
  });
}
