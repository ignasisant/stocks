import { describe, expect, it, vi } from "vitest";
import { doneOnTicker, tickerOf, wantOnTicker, wantedOnTicker } from "./tickerHold";

const HOME = "https://x.test/home";

describe("tickerOf", () => {
  it("reads a link to a ticker's page, escaped or in the dev base", () => {
    expect(tickerOf("/ticker?ticker=AAPL", HOME)).toBe("AAPL");
    expect(tickerOf("/ticker?ticker=%5EGSPC&tab=price", HOME)).toBe("^GSPC");
    expect(tickerOf("/next-assets/ticker?ticker=BTC-EUR", HOME)).toBe("BTC-EUR");
  });
  it("leaves every other link to the browser", () => {
    expect(tickerOf("/portfolio?tab=tax", HOME)).toBeNull();
    expect(tickerOf("/ticker", HOME)).toBeNull();
    expect(tickerOf("https://news.test/a?ticker=AAPL", HOME)).toBeNull();
  });
  it("passes over the sections of the page already open, not other names on it", () => {
    const here = "https://x.test/ticker?ticker=AAPL";
    expect(tickerOf("/ticker?ticker=AAPL&tab=price", here)).toBeNull();
    expect(tickerOf("/ticker?ticker=MSFT", here)).toBe("MSFT");
  });
});

describe("what the page is asked to open", () => {
  it("survives being read twice and is gone once done", () => {
    wantOnTicker("AAPL", "trade");
    expect(wantedOnTicker("AAPL")).toBe("trade");
    expect(wantedOnTicker("AAPL")).toBe("trade");
    doneOnTicker();
    expect(wantedOnTicker("AAPL")).toBeNull();
  });
  it("does not wait for a later visit", () => {
    vi.useFakeTimers();
    wantOnTicker("AAPL", "trade");
    vi.advanceTimersByTime(31_000);
    expect(wantedOnTicker("AAPL")).toBeNull();
    vi.useRealTimers();
  });
  it("is dropped by another name's page", () => {
    wantOnTicker("AAPL", "alerts");
    expect(wantedOnTicker("MSFT")).toBeNull();
    expect(wantedOnTicker("AAPL")).toBeNull();
  });
});
