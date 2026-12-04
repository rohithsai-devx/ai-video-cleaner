import { latency } from "../clock";
import { db, defaultPreferences } from "../db";
import { VOICES } from "../voice-catalog";
import { http } from "./http";

/** Preferences (defaults when no row) and the voice catalog (design §10, §13). */
export const preferencesHandlers = [
  http.get("/workspaces/{workspace_id}/preferences", async ({ response }) => {
    await latency();
    return response(200).json(db.prefs ?? defaultPreferences());
  }),
  http.put("/workspaces/{workspace_id}/preferences", async ({ request, response }) => {
    await latency();
    const body = await request.json();
    const d = defaultPreferences();
    db.prefs = {
      voice: { ...d.voice, ...body.voice },
      cleanup: { ...d.cleanup, ...body.cleanup },
      captions: { ...d.captions, ...body.captions },
      style: { ...d.style, ...body.style },
    };
    return response(200).json(db.prefs);
  }),
  http.get("/voices", async ({ response }) => {
    await latency();
    return response(200).json(VOICES);
  }),
];
