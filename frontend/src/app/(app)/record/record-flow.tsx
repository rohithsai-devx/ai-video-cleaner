"use client";

import { RecordingSetupForm } from "@/features/preferences/recording-setup-form";
import { useRecordingSetup } from "@/features/preferences/use-recording-setup";
import { RecordScreen } from "@/features/recorder/record-screen";

/** Capture first. Voice, cleanup, captions, and style are chosen after the take is saved. */
export function RecordFlow() {
  const setup = useRecordingSetup();
  return (
    <RecordScreen
      intent={<RecordingSetupForm setup={setup} part="intent" />}
      agent={<RecordingSetupForm setup={setup} part="agent" />}
      agentReady={setup.status !== "loading"}
      onPrepare={setup.commit}
    />
  );
}
