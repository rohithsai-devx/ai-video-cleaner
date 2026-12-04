import type { ReactNode } from "react";

/** Inline `code` and **bold**; everything else is plain text (never HTML). */
function inline(text: string, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let at = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > at) out.push(text.slice(at, m.index));
    out.push(
      m[1] !== undefined ? (
        <code
          key={`${keyBase}-${m.index}`}
          className="rounded bg-ed-raised px-1 font-mono text-[11.5px] text-ed-text"
        >
          {m[1]}
        </code>
      ) : (
        <strong key={`${keyBase}-${m.index}`} className="font-semibold text-ed-text">
          {m[2]}
        </strong>
      ),
    );
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}

const BULLET = /^\s*[-*•]\s+/;
const NUMBERED = /^\s*\d+[.)]\s+/;

/** Light formatting for assistant replies: paragraphs, bullet/numbered lists, inline code. */
export function RichText({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/).filter((b) => b.trim());
  return (
    <>
      {blocks.map((block, bi) => {
        const lines = block.split("\n").filter((l) => l.trim());
        const bullets = lines.every((l) => BULLET.test(l));
        const numbered = !bullets && lines.every((l) => NUMBERED.test(l));
        if (bullets || numbered) {
          const List = numbered ? "ol" : "ul";
          return (
            <List
              key={bi}
              className={`mb-1.5 space-y-0.5 pl-4 last:mb-0 ${numbered ? "list-decimal" : "list-disc"}`}
            >
              {lines.map((l, li) => (
                <li key={li}>
                  {inline(l.replace(numbered ? NUMBERED : BULLET, ""), `${bi}-${li}`)}
                </li>
              ))}
            </List>
          );
        }
        return (
          <p key={bi} className="mb-1.5 whitespace-pre-wrap last:mb-0">
            {inline(block, `${bi}`)}
          </p>
        );
      })}
    </>
  );
}
