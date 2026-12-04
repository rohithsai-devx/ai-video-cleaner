"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { $api, asSchema } from "@/api/client";
import type { Preferences, VoiceCatalog } from "@/api/types";
import { shouldSave, toInput, toSetup, type RecordingSetup } from "./recording-setup";

const PREFS_PATH = "/workspaces/{workspace_id}/preferences";

export type RecordingSetupState = {
  status: "loading" | "error" | "ready";
  retry: () => void;
  /** The current choices; null until the saved preferences load. */
  prefs: Preferences | null;
  setPrefs: (prefs: Preferences) => void;
  intent: string;
  setIntent: (intent: string) => void;
  remember: boolean;
  setRemember: (remember: boolean) => void;
  voices: { data: VoiceCatalog | undefined; isError: boolean; retry: () => void };
  /** Set when "Remember for next time" could not be saved. */
  saveError: string | null;
  /**
   * The setup for a recording that is starting now. Saves the preferences in the background when
   * "Remember" is on and they changed (it never waits, so the share picker keeps its user gesture).
   */
  commit: () => RecordingSetup | null;
};

/** Pre-record choices: loaded from the caller's saved preferences in their first workspace (§13). */
export function useRecordingSetup(): RecordingSetupState {
  const qc = useQueryClient();
  const me = $api.useQuery("get", "/me");
  const wid = me.data?.workspaces[0]?.id;
  const saved = $api.useQuery(
    "get",
    PREFS_PATH,
    { params: { path: { workspace_id: wid ?? "" } } },
    { enabled: Boolean(wid) },
  );
  const voices = $api.useQuery("get", "/voices");
  const put = $api.useMutation("put", PREFS_PATH);

  const [edited, setEdited] = useState<Preferences | null>(null);
  const [intent, setIntent] = useState("");
  const [remember, setRemember] = useState(true);

  const savedPrefs = saved.data ? asSchema("Preferences-Output", saved.data) : null;
  const prefs = edited ?? savedPrefs;
  const noWorkspace = me.isSuccess && !wid;
  const status = me.isError || saved.isError || noWorkspace ? "error" : prefs ? "ready" : "loading";

  function commit(): RecordingSetup | null {
    if (!prefs) return null;
    if (wid && savedPrefs && shouldSave(remember, savedPrefs, prefs)) {
      put.mutate(
        { params: { path: { workspace_id: wid } }, body: toInput(prefs) },
        { onSuccess: () => qc.invalidateQueries({ queryKey: ["get", PREFS_PATH] }) },
      );
    }
    return toSetup(intent, prefs);
  }

  return {
    status,
    retry: () => {
      if (me.isError) void me.refetch();
      if (saved.isError) void saved.refetch();
    },
    prefs,
    setPrefs: setEdited,
    intent,
    setIntent,
    remember,
    setRemember,
    voices: {
      data: voices.data,
      isError: voices.isError,
      retry: () => void voices.refetch(),
    },
    saveError: put.isError ? "Could not save these settings for next time." : null,
    commit,
  };
}
