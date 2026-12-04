"use client";

import type { CSSProperties } from "react";
import type { EditDocView, EffectModel } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdSwitch, SectionLabel } from "../chrome";
import { useApplyOps, useEditorDoc } from "../state/use-draft";
import { PanelNote, Segmented } from "./panel-ui";

type Style = EditDocView["captions"]["style"];

const STYLES: { value: Style; label: string }[] = [
  { value: "box", label: "Boxed" },
  { value: "bold", label: "Bold pop" },
  { value: "minimal", label: "Minimal" },
];

/** What captions show for each voice mode (design §7). */
const SOURCE_NOTE: Record<EditDocView["voice"]["mode"], string> = {
  ai: "Captions show the script, timed to the AI voice.",
  original: "Captions show the words spoken in the recording under the kept clips.",
  none: "Captions show the script, timed for reading.",
};

/** Caption preview drawn from the shared effect model, so it matches the export. */
function captionPreviewStyle(spec: EffectModel["captions"][Style]): CSSProperties {
  return {
    color: spec.color,
    fontWeight: spec.font_weight,
    textTransform: spec.uppercase ? "uppercase" : "none",
    background: spec.background ?? "transparent",
    textShadow: spec.outline
      ? `-1px -1px 0 ${spec.outline}, 1px -1px 0 ${spec.outline}, -1px 1px 0 ${spec.outline}, 1px 1px 0 ${spec.outline}`
      : "0 1px 6px #000",
  };
}

/** Captions panel (design §7): on/off, style, position. */
export function CaptionsPanel() {
  const { data } = useEditorDoc();
  const { apply, pending } = useApplyOps();
  if (!data) return null;
  const { doc, plan, readOnly } = data;
  const { enabled, style, position } = doc.captions;
  const disabled = readOnly || pending;

  return (
    <div>
      <EdSwitch
        label="Show captions"
        hint={SOURCE_NOTE[doc.voice.mode]}
        checked={enabled}
        disabled={disabled}
        onChange={(next) => apply([{ op: "captions.set", enabled: next }])}
      />

      <SectionLabel>Style</SectionLabel>
      <div role="radiogroup" aria-label="Caption style" className="flex flex-col gap-1.5">
        {STYLES.map((s) => (
          <button
            key={s.value}
            type="button"
            role="radio"
            aria-checked={style === s.value}
            aria-label={s.label}
            disabled={disabled}
            onClick={() => style !== s.value && apply([{ op: "captions.set", style: s.value }])}
            className={cx(
              "rounded-[10px] border bg-ed-page p-3.5 text-center transition-colors disabled:cursor-not-allowed",
              style === s.value ? "border-ed-accent" : "border-ed-line hover:border-ed-line2",
              !enabled && "opacity-60",
            )}
          >
            <span
              className="inline-block rounded-md px-2.5 py-1 text-[13px]"
              style={captionPreviewStyle(plan.effects.model.captions[s.value])}
            >
              {s.label}
            </span>
          </button>
        ))}
      </div>

      <SectionLabel>Position</SectionLabel>
      <Segmented
        label="Caption position"
        value={position}
        disabled={disabled}
        options={[
          { value: "bottom", label: "Bottom" },
          { value: "top", label: "Top" },
        ]}
        onChange={(next) => apply([{ op: "captions.set", position: next }])}
      />
      <PanelNote className="mt-4">Captions are burned into exports.</PanelNote>
    </div>
  );
}
