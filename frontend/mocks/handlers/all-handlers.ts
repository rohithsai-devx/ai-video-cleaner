import { authHandlers } from "./auth";
import { chatHandlers } from "./chats";
import { draftHandlers } from "./drafts";
import { preferencesHandlers } from "./preferences";
import { renderHandlers } from "./renders";
import { shareHandlers } from "./shares";
import { videoHandlers } from "./videos";

/** Every mock route, one file per API area (step 3 deletes them area by area). */
export const handlers = [
  ...authHandlers,
  ...preferencesHandlers,
  ...videoHandlers,
  ...draftHandlers,
  ...chatHandlers,
  ...renderHandlers,
  ...shareHandlers,
];
