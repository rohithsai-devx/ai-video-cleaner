"use client";

import { RecordingSetupForm } from "@/features/preferences/recording-setup-form";
import { useRecordingSetup } from "@/features/preferences/use-recording-setup";
import { RecordScreen } from "@/features/recorder/record-screen";

/** The recorder with the pre-record choices (§13) beside it: the choices travel with the upload. */
export function RecordFlow() {
  const setup = useRecordingSetup();
  return (
    <RecordScreen
      setupPanel={<RecordingSetupForm setup={setup} />}
      setupReady={setup.status !== "loading"}
      onStart={setup.commit}
    />
  );
}
