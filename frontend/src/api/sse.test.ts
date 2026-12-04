import { describe, expect, it } from "vitest";
import { parseFrames } from "./sse";

describe("parseFrames", () => {
  it("parses complete frames and keeps the partial remainder", () => {
    const { frames, rest } = parseFrames(
      'event: user\nid: 3\ndata: {"a":1}\n\n: keepalive\n\ndata: {"b"',
    );
    expect(frames).toEqual([{ id: "3", data: '{"a":1}' }]);
    expect(rest).toBe('data: {"b"');
  });

  it("joins multi-line data and handles CRLF", () => {
    const { frames } = parseFrames("data: one\r\ndata: two\r\n\r\n");
    expect(frames).toEqual([{ id: null, data: "one\ntwo" }]);
  });
});
