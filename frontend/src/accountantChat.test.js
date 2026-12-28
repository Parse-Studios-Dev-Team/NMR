import { ACCOUNTANT_REQUEST_TIMEOUT_MS, parseSseBuffer, streamAccountantChat } from "./accountantChat.js";

test("accountant chat waits longer than nginx's old 60 second default", () => {
  expect(ACCOUNTANT_REQUEST_TIMEOUT_MS).toBeGreaterThan(60_000);
});

test("parseSseBuffer yields complete data events and keeps a partial tail", () => {
  const first = parseSseBuffer('data: {"type":"status","phase":"thinking","label":"Thinking…"}\n\ndata: {"type":"sta');
  expect(first.events).toEqual([{ type: "status", phase: "thinking", label: "Thinking…" }]);
  expect(first.rest).toBe('data: {"type":"sta');

  const second = parseSseBuffer(
    `${first.rest}tus","phase":"calling_tool","tool":"runway","label":"Checking runway…"}\n\n`,
  );
  expect(second.events).toEqual([
    { type: "status", phase: "calling_tool", tool: "runway", label: "Checking runway…" },
  ]);
  expect(second.rest).toBe("");
});

test("streamAccountantChat posts to the SSE route and stops only after done", async () => {
  const encoder = new TextEncoder();
  const chunks = [
    'data: {"type":"status","phase":"thinking","label":"Thinking…"}\n\n',
    'data: {"type":"status","phase":"calling_tool","tool":"runway","label":"Checking runway…"}\n\n',
    'data: {"type":"delta","text":"Starting balance is 18.47."}\n\n',
    'data: {"type":"done","reply":"Starting balance is 18.47.","model":"qwen3:14b","proposals":[]}\n\n',
  ];
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    body: {
      getReader() {
        let index = 0;
        return {
          async read() {
            if (index >= chunks.length) {
              return { done: true, value: undefined };
            }
            const value = encoder.encode(chunks[index]);
            index += 1;
            return { done: false, value };
          },
        };
      },
    },
  });
  vi.stubGlobal("fetch", fetchMock);
  localStorage.setItem("accessToken", "test-token");

  const seen = [];
  const result = await streamAccountantChat({
    tone: "tough",
    messages: [{ role: "user", content: "Will I make it to payday?" }],
    onEvent: (event) => seen.push(event),
  });

  expect(fetchMock).toHaveBeenCalledWith(
    "/api/accountant/chat/stream",
    expect.objectContaining({
      method: "POST",
      headers: expect.objectContaining({
        Accept: "text/event-stream",
        Authorization: "Bearer test-token",
      }),
    }),
  );
  expect(seen.map((event) => event.phase || event.type)).toEqual([
    "thinking",
    "calling_tool",
    "delta",
    "done",
  ]);
  expect(result.reply).toBe("Starting balance is 18.47.");
});
