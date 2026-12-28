import { CLEARTEXT_LAN_MESSAGE, refusesCleartextCredentials } from "./auth/cleartextTransport.js";

/** Longer than nginx's old 60s default, and a little longer than the accountant proxy. */
export const ACCOUNTANT_REQUEST_TIMEOUT_MS = 370000;

export function parseSseBuffer(buffer) {
  const events = [];
  const parts = String(buffer || "").split("\n\n");
  const rest = parts.pop() ?? "";
  for (const part of parts) {
    const dataLines = part
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trim());
    if (!dataLines.length) {
      continue;
    }
    events.push(JSON.parse(dataLines.join("\n")));
  }
  return { events, rest };
}

function redirectIfUnauthorized(status) {
  if (status !== 401) {
    return;
  }
  localStorage.removeItem("accessToken");
  if (window.location.pathname !== "/login" && import.meta.env.MODE !== "test") {
    window.location.assign("/login");
  }
}

export async function streamAccountantChat({ tone, messages, onEvent, signal }) {
  if (refusesCleartextCredentials()) {
    throw new Error(CLEARTEXT_LAN_MESSAGE);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ACCOUNTANT_REQUEST_TIMEOUT_MS);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener("abort", onAbort, { once: true });
    }
  }
  try {
    const token = localStorage.getItem("accessToken");
    const response = await fetch("/api/accountant/chat/stream", {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ tone, messages }),
      signal: controller.signal,
    });
    redirectIfUnauthorized(response.status);
    if (!response.ok) {
      let detail = "The accountant isn't available on this computer right now.";
      try {
        const payload = await response.json();
        if (payload?.detail) {
          detail = payload.detail;
        }
      } catch {
        detail = "The accountant isn't available on this computer right now.";
      }
      const error = new Error(detail);
      error.response = { status: response.status, data: { detail } };
      throw error;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let donePayload = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSseBuffer(buffer);
      buffer = parsed.rest;
      for (const event of parsed.events) {
        onEvent?.(event);
        if (event.type === "done") {
          donePayload = event;
        }
        if (event.type === "error") {
          const error = new Error(event.detail || "The accountant isn't available on this computer right now.");
          error.response = { status: 503, data: { detail: error.message } };
          throw error;
        }
      }
    }
    if (!donePayload) {
      throw new Error("The accountant isn't available on this computer right now.");
    }
    return donePayload;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}
