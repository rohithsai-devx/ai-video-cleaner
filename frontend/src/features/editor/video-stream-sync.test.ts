import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { draftKey } from "./state/use-draft";
import { reconcileVideoStream } from "./video-stream-sync";

describe("reconcileVideoStream", () => {
  it("invalidates the draft and active render queries", () => {
    const qc = new QueryClient();
    const spy = vi.spyOn(qc, "invalidateQueries");

    reconcileVideoStream(qc, "vid");

    expect(spy).toHaveBeenCalledWith({ queryKey: draftKey("vid") });
    expect(spy).toHaveBeenCalledWith({ queryKey: ["get", "/renders/{render_id}"] });
  });
});
