import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, getList, savedToken, saveToken, sendVoice, SignInNeeded } from "./api";

// fetch is replaced by a fake; tokens and bodies are test inputs

function answer(status: number, body: object) {
  return vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
}

describe("api", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  it("sends the session token", async () => {
    const fetch = answer(200, { groups: [] });
    vi.stubGlobal("fetch", fetch);
    saveToken("test-session");
    await getList();
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/web/list");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer test-session");
  });

  it("forgets a session the backend refuses", async () => {
    vi.stubGlobal("fetch", answer(401, { detail: "Please sign in again", error: "sign_in" }));
    saveToken("test-old-session");
    await expect(getList()).rejects.toBeInstanceOf(SignInNeeded);
    expect(savedToken()).toBeNull();
  });

  it("passes on the backend's explanation", async () => {
    vi.stubGlobal("fetch", answer(409, { detail: "Connect Swiggy first" }));
    await expect(getList()).rejects.toEqual(new ApiError("Connect Swiggy first"));
    vi.stubGlobal("fetch", answer(422, { detail: [{ msg: "field required" }] }));
    await expect(getList()).rejects.toThrow("Something went wrong");
  });

  it("sends a recording as it is, with its type", async () => {
    const fetch = answer(200, { reply: "ok" });
    vi.stubGlobal("fetch", fetch);
    const recording = new Blob(["test audio"], { type: "audio/ogg;codecs=opus" });
    await sendVoice(recording);
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/web/voice");
    expect(init.body).toBe(recording);
    expect(new Headers(init.headers).get("Content-Type")).toBe("audio/ogg;codecs=opus");
  });
});
