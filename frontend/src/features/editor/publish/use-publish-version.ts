"use client";

import { useEditor } from "../state/editor-store";
import { useDraft, useSaveVersion, useVersions } from "../state/use-draft";
import { BEFORE_EXPORT_NAME, CURRENT_EDIT, versionOptions } from "./publish-options";

/**
 * The version picker for Export and Share. `resolve` turns the picked value into a version id,
 * first saving the current edit as "Before export" when that option was picked (design §10).
 */
export function usePublishVersion() {
  const { view } = useEditor();
  const draft = useDraft();
  const versions = useVersions();
  const save = useSaveVersion();
  const picker = versionOptions(
    draft.data,
    versions.data,
    view.kind === "version" ? view.versionId : null,
  );

  async function resolve(choice: string): Promise<string> {
    if (choice !== CURRENT_EDIT) return choice;
    const saved = await save.mutateAsync(BEFORE_EXPORT_NAME);
    return saved.id;
  }

  return {
    ...picker,
    versions: versions.data,
    resolve,
    saving: save.isPending,
    loading: draft.isPending || versions.isPending,
  };
}
