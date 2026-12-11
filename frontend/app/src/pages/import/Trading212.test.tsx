/**
 * What the connect form promises about a credential, in the markup: the
 * secret is a password field, neither field is offered to the browser's
 * autofill or spell-check, and a closed form is hidden rather than absent (so
 * what was typed survives a toggle) with nothing to send until both are given.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Trading212 } from "./Trading212";

const draw = (open: boolean) =>
  renderToStaticMarkup(
    <Trading212 onReady={() => undefined} onToggle={() => undefined} open={open} />,
  );

describe("the Trading 212 form", () => {
  it("masks the secret and keeps both fields out of autofill", () => {
    const html = draw(true);
    expect(html).toMatch(
      /id="im-t212-secret"[^>]*type="password"|type="password"[^>]*id="im-t212-secret"/,
    );
    expect(html.match(/autoComplete="off"|autocomplete="off"/gi)).toHaveLength(2);
    expect(html.match(/spellCheck="false"|spellcheck="false"/gi)).toHaveLength(2);
  });

  it("is hidden while closed and still in the page", () => {
    expect(draw(false)).toMatch(/<form[^>]*hidden/);
    expect(draw(true)).not.toMatch(/<form[^>]*hidden/);
  });

  it("cannot be sent empty", () => {
    expect(draw(true)).toMatch(
      /<button[^>]*disabled=""[^>]*type="submit"|<button[^>]*type="submit"[^>]*disabled=""/,
    );
  });
});
