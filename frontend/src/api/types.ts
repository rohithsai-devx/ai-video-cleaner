/**
 * Short names for the generated API types the editor uses. Everything here is an alias of
 * ./generated/schema (regenerate with `npm run gen:api`); nothing is declared by hand.
 */
import type { components, paths } from "./generated/schema";

type S = components["schemas"];

export type Video = S["Video"];
export type Preferences = S["Preferences-Output"];
export type PreferencesInput = S["Preferences-Input"];
export type VoiceCatalog = S["VoiceCatalog"];
export type VoiceOption = S["VoiceOption"];

export type DraftView = S["DraftView"];
export type EditDocView = S["EditDocView"];
export type Clip = S["Clip"];
export type LineView = S["LineView"];
export type LineAudio = S["LineAudio"];
export type Zoom = S["Zoom"];
export type Blur = S["Blur"];
export type Rect = S["Rect"];
export type CropRect = S["CropRect"];
export type AudioSettings = S["AudioSettings"];
export type TitleCard = S["TitleCard"];
export type Effects = S["Effects"];
export type VoiceSettings = S["VoiceSettings"];
export type CaptionSettings = S["CaptionSettings"];
export type PlaybackPlan = S["PlaybackPlan"];
export type PlaybackUnit = S["PlaybackUnit"];
export type PlaybackZoom = S["PlaybackZoom"];
export type PlaybackBlur = S["PlaybackBlur"];
export type PlaybackAudio = S["PlaybackAudio"];
export type EffectModel = S["EffectModel"];
export type MediaView = S["MediaView"];

/** An op as the client sends it in PATCH /videos/{id}/draft. */
export type Op = S["DraftPatch"]["ops"][number];
/** An op as the server reports it back (draft_change events, issue fixes). */
export type OpOut = S["DraftChangeData"]["ops"][number];
export type DraftPatch = S["DraftPatch"];
export type DraftPatched = S["DraftPatched"];
export type Created = S["Created"];
export type Issue = S["Issue"];
export type IssueRule = Issue["rule"];
export type IssueSeverity = Issue["severity"];
export type WriteIssues = S["WriteIssues"];
export type Conflict = S["Conflict"];
/** Doc item kinds a user can select or mention and the agent can focus. */
export type ItemKind = S["ItemMention"]["kind"];

export type VersionListItem = S["VersionListItem"];
export type VersionView = S["VersionView"];
export type VersionSummary = S["VersionSummary"];

export type Mention = S["MessageCreate"]["mentions"] extends (infer M)[] | undefined ? M : never;
export type ChatEvent =
  paths["/chats/{chat_id}/stream"]["get"]["responses"][200]["content"]["text/event-stream"];
export type ChatEventType = ChatEvent["type"];
export type ChatView = S["ChatView-Input"];
export type ItemSelection = S["ItemSelection"];
export type RangeSelection = S["RangeSelection"];
export type UiFocusData = S["UiFocusData"];
export type ChatPhase = S["PhaseData"]["phase"];
export type VideoEvent =
  paths["/videos/{video_id}/events"]["get"]["responses"][200]["content"]["text/event-stream"];

export type RenderPreset = S["RenderCreate"]["preset"];
export type Render = S["Render"];
export type RenderQueued = S["RenderQueued"];
export type Job = S["Job"];
export type JobStatus = Job["status"];
export type ShareLink = S["ShareLink"];

export type ApiError = S["ApiError"];
export type ErrorCode = ApiError["code"];
export type StaleRev = S["StaleRev"];
export type InvalidOp = S["InvalidOp"];
export type InvalidRequest = S["InvalidRequest"];
export type NotCancellable = S["NotCancellable"];
