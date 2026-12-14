import { vi } from "vitest";

export interface Call {
  method: string;
  url: string;
  body: unknown;
  headers: Headers;
}

type Handler = (call: Call) => { status?: number; json?: unknown } | undefined;

/** Stub global fetch with a list of handlers; records every call. Unmatched requests return 404. */
export function mockApi(handler: Handler): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body ?? null;
      const call = {
        method: (init.method ?? "GET").toUpperCase(),
        url: String(input),
        body,
        headers: new Headers(init.headers),
      };
      calls.push(call);
      const res = handler(call) ?? { status: 404, json: { detail: "not found" } };
      const status = res.status ?? 200;
      return new Response(JSON.stringify(res.json ?? {}), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}
