"use client";

import { ClockCounterClockwise, GitBranch } from "@phosphor-icons/react";
import { useState } from "react";
import { EdButton } from "../chrome";
import { ConfirmModal } from "../publish/modal";
import { useEditor } from "../state/editor-store";
import { useCheckout, useDraft, useSaveVersion, useVersions } from "../state/use-draft";

type Action = "branch" | "restore";

/** Shown while a saved version is open read-only (design §10): branch, restore, or go back. */
export function VersionBanner() {
  const { view, backToDraft, notify } = useEditor();
  const draft = useDraft();
  const versions = useVersions();
  const checkout = useCheckout();
  const save = useSaveVersion();
  const [confirm, setConfirm] = useState<Action | null>(null);

  if (view.kind !== "version") return null;
  const versionId = view.versionId;
  const list = versions.data ?? [];
  const viewed = list.find((v) => v.id === versionId);
  const base = list.find((v) => v.id === draft.data?.base_version_id);
  const tag = viewed ? `v${viewed.n}` : "this version";
  // Branch and restore name the version, so they wait until it is known.
  const busy = checkout.isPending || save.isPending || !viewed;

  async function run(action: Action, discard: boolean) {
    const outcome = await checkout.mutateAsync({ versionId, discard }).catch(() => null);
    if (outcome === "unsaved") {
      setConfirm(action);
      return;
    }
    if (outcome !== "ok") return;
    if (action === "branch") {
      notify(`Editing from ${tag}. Your next save branches from it.`, "success");
    } else {
      save.mutate(`Restore ${tag}`);
    }
  }

  return (
    <div
      role="region"
      aria-label="Viewing a saved version"
      className="flex shrink-0 flex-wrap items-center gap-2.5 border-b border-ed-accent/25 bg-ed-accent/10 px-3.5 py-2 text-[12.5px]"
    >
      <ClockCounterClockwise size={15} aria-hidden="true" className="text-ed-accent2" />
      <span>
        Viewing{" "}
        <b className="font-semibold">
          {viewed ? `v${viewed.n} · ${viewed.name}` : "a saved version"}
        </b>{" "}
        (read-only).{base ? ` Current is v${base.n}.` : ""}
      </span>
      <span className="flex-1" />
      <EdButton disabled={busy} onClick={() => void run("branch", false)}>
        <GitBranch size={14} aria-hidden="true" />
        Branch from here
      </EdButton>
      <EdButton tone="primary" disabled={busy} onClick={() => void run("restore", false)}>
        Restore this version
      </EdButton>
      <EdButton disabled={checkout.isPending || save.isPending} onClick={backToDraft}>
        Back to latest
      </EdButton>
      <ConfirmModal
        open={confirm !== null}
        title="Discard unsaved changes?"
        description={`Your current edit has changes that are not saved as a version. ${
          confirm === "restore" ? "Restoring" : "Branching from"
        } ${tag} replaces them.`}
        confirmLabel="Discard changes"
        danger
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          const action = confirm;
          setConfirm(null);
          if (action) void run(action, true);
        }}
      />
    </div>
  );
}
