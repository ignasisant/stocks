/**
 * The bar over a screen that replaces the conversation (the thread list,
 * settings, memory): the way back and the screen's name.
 *
 * It sticks to the top, because each of these scrolls: the list kept its way
 * out under the last thread, a scroll away from a reader with a year of them.
 */

import { Glyph } from "../ui/Glyph";

export function SubHead({
  title,
  back,
  onBack,
}: {
  title: string;
  /** Where the arrow goes, in words: its accessible name and its tooltip. */
  back: string;
  onBack: () => void;
}) {
  return (
    <header className="ag-chat-subhead">
      <button
        type="button"
        className="ag-chat-back"
        title={back}
        aria-label={back}
        onClick={onBack}
      >
        <Glyph name="back" size={18} />
      </button>
      <h2>{title}</h2>
    </header>
  );
}
