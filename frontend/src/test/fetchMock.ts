import { vi } from "vitest";

export interface MockRequest {
  url: string;
  path: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
}

export interface MockResult {
  status?: number;
  body?: unknown;
}

export type MockHandler = (
  request: MockRequest,
) => MockResult | undefined | Promise<MockResult | undefined>;

function makeResponse(status: number, body: unknown): Response {
  const text =
    body === undefined || body === null
      ? ""
      : typeof body === "string"
        ? body
        : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name: string) =>
        name.toLowerCase() === "content-type" ? "application/json" : null,
    },
    text: async () => text,
    json: async () => JSON.parse(text),
  } as unknown as Response;
}

export function mockFetch(handler: MockHandler) {
  const calls: MockRequest[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    const method = (init?.method || "GET").toUpperCase();
    let body: unknown = undefined;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    const headers: Record<string, string> = {};
    if (init?.headers && typeof init.headers === "object" && !Array.isArray(init.headers)) {
      for (const [key, value] of Object.entries(init.headers as Record<string, string>)) {
        headers[key.toLowerCase()] = String(value);
      }
    }
    const request: MockRequest = {
      url,
      path: url.split("?")[0],
      method,
      headers,
      body,
    };
    calls.push(request);
    const result = (await handler(request)) ?? {
      status: 404,
      body: { detail: `Unhandled mock request ${method} ${url}` },
    };
    return makeResponse(result.status ?? 200, result.body);
  });
  vi.stubGlobal("fetch", fn);
  return { calls, fn };
}
