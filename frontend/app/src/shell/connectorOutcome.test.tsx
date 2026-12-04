/**
 * "Did it work?" under connector steps: what it draws before and after an
 * answer. Static markup with no catalog, so strings are their keys; the
 * clicks and the POST are exercised in the browser.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConnectorOutcome, readAnswer } from "./ConnectorOutcome";

const store = (kept: Record<string, string>) => ({
  getItem: (k: string) => kept[k] ?? null,
  setItem: (k: string, v: string) => void (kept[k] = v),
  removeItem: (k: string) => void delete kept[k],
});

afterEach(() => vi.unstubAllGlobals());

describe("the connector outcome", () => {
  it("asks yes or no before anything was answered", () => {
    const html = renderToStaticMarkup(<ConnectorOutcome app="claude" src="profile" />);
    expect(html).toContain("profile.outcome_q");
    expect(html).toContain("profile.outcome_yes");
    expect(html).toContain("profile.outcome_no");
    expect(html).not.toContain("profile.outcome_thanks");
  });

  it("thanks instead of asking again once this app was answered here", () => {
    vi.stubGlobal("localStorage", store({ "ag.mcp.outcome.profile.claude": "no" }));
    const html = renderToStaticMarkup(<ConnectorOutcome app="claude" src="profile" />);
    expect(html).toContain("profile.outcome_thanks_no");
    expect(html).toContain("profile.outcome_change");
    expect(html).not.toContain("profile.outcome_q");
  });

  it("keeps each app and screen's answer apart", () => {
    vi.stubGlobal("localStorage", store({ "ag.mcp.outcome.tour.chatgpt": "yes" }));
    expect(readAnswer("chatgpt", "tour")).toBe("yes");
    expect(readAnswer("chatgpt", "profile")).toBeNull();
    expect(readAnswer("claude", "tour")).toBeNull();
  });

  it("reads nothing it does not know as an answer", () => {
    vi.stubGlobal("localStorage", store({ "ag.mcp.outcome.tour.codex": "maybe" }));
    expect(readAnswer("codex", "tour")).toBeNull();
  });
});
