/**
 * The app's own number pad, for figures typed on a phone.
 *
 * The system keyboard takes half the screen, slides the page under it and lays
 * Safari's bars over what is left. For a figure none of that buys anything:
 * twelve keys are enough, drawn at the foot of the sheet the field is in, and
 * nothing else on the screen moves. The room it saves goes to the presses a
 * keyboard cannot have: "−5 %" under the price of now, "half" of a holding.
 *
 * The field stays a real `<input>` with `inputmode="none"`, so the caret,
 * paste, a hardware keyboard and a screen reader work as in any other. The pad
 * writes to it through an `input` event, so the owner's `onChange` cannot tell
 * the two apart.
 *
 * `NumberInput` is the field and `NumPad`, mounted once by the shell, draws the
 * keys inside whatever `[data-pad-host]` the field sits in: being part of that
 * sheet, a press on it is not a press outside. A field on the page itself gets
 * them fixed to the foot of the screen, where the tab bar was. Off a phone the
 * system's keyboard stays.
 */

import {
  type ComponentProps,
  type MouseEvent,
  type PointerEvent,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";

import { useT } from "../shell/i18n";
import { amount, decimalMark, typed } from "../shell/numbers";
import { Glyph } from "./Glyph";
import { type PadKey, press } from "./padKeys";
import "./pad.css";

/** A press that fills the field in: what it says, and the text it types. */
export type Quick = { label: string; text: string };

type Open = {
  input: HTMLInputElement;
  host: HTMLElement;
  quick: readonly Quick[];
  whole: boolean;
};

const HOST = "[data-pad-host]";
const PHONE = "(max-width: 640px) and (pointer: coarse)";
const NONE: readonly Quick[] = [];

let open: Open | null = null;
const readers = new Set<() => void>();

function show(next: Open | null): void {
  if (open && open.host !== next?.host) delete open.host.dataset.pad;
  if (next) next.host.dataset.pad = "";
  open = next;
  for (const read of readers) read();
}

function subscribe(read: () => void): () => void {
  readers.add(read);
  return () => readers.delete(read);
}

// A press that takes the focus away must land before the pad goes: the sheet
// shrinks by the pad's height, and the finger would come up over something else.
let touching = false;
if (typeof window !== "undefined") {
  window.addEventListener("pointerdown", () => (touching = true), true);
  for (const end of ["pointerup", "pointercancel"])
    window.addEventListener(end, () => (touching = false), true);
}

function afterTouch(run: () => void): void {
  if (!touching) {
    window.setTimeout(run, 0);
    return;
  }
  const lifted = () => {
    window.removeEventListener("pointerup", lifted, true);
    window.removeEventListener("pointercancel", lifted, true);
    window.setTimeout(run, 60);
  };
  window.addEventListener("pointerup", lifted, true);
  window.addEventListener("pointercancel", lifted, true);
}

/**
 * Safari scrolls the page behind a sheet to bring the focused field up, though
 * neither the sheet nor the field moves with it: a little more every time. The
 * page goes back to where it was, unless a finger is what moves it.
 */
function holdPage(): void {
  const y = window.scrollY;
  const back = () => {
    if (window.scrollY !== y) window.scrollTo({ top: y, behavior: "instant" });
  };
  const stop = () => {
    window.removeEventListener("scroll", back);
    window.removeEventListener("touchmove", stop);
  };
  window.addEventListener("scroll", back);
  window.addEventListener("touchmove", stop, { passive: true });
  window.setTimeout(stop, 600);
}

/** Put `text` in the field as typing would, so its owner's `onChange` hears it. */
function write(input: HTMLInputElement, text: string, at = text.length): void {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(
    input,
    text,
  );
  input.setSelectionRange(at, at);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

/** A text field for a figure: the app's pad on a phone, the system's elsewhere. */
export function NumberInput({
  quick = NONE,
  whole = false,
  step,
  ...props
}: Omit<ComponentProps<"input">, "type" | "inputMode" | "ref" | "step"> & {
  /** Presses above the keys, four at most: they share one row. */
  quick?: readonly Quick[];
  /** No decimal mark: a count of days. */
  whole?: boolean;
  /** What an arrow key adds or takes, as in a number input. */
  step?: number;
}) {
  const field = useRef<HTMLInputElement>(null);
  const opened = useRef(false);
  const [ours, setOurs] = useState(false);

  // Before the first paint: Safari reads `inputmode` as the field is focused.
  useLayoutEffect(() => {
    const phone = window.matchMedia?.(PHONE);
    if (!phone) return;
    const follow = () => {
      setOurs(phone.matches);
      // Turned on its side, the phone brings its own keyboard.
      if (!phone.matches && open?.input === field.current) show(null);
    };
    follow();
    phone.addEventListener?.("change", follow);
    return () => phone.removeEventListener?.("change", follow);
  }, []);

  // Every render with the pad up: what it offers depends on the form around it
  // (a sale can be "half"), and so does whether that form can be sent.
  useEffect(() => {
    if (open && open.input === field.current) show({ ...open, quick, whole });
  });
  // The form it was in goes (closed, sent to review). Removed with the focus on
  // it a field fires no `focusout`, which the pad and the tab bar both wait for.
  useLayoutEffect(() => {
    const input = field.current;
    return () => {
      input?.blur();
      if (open?.input === input) show(null);
    };
  }, []);

  return (
    <input
      autoComplete="off"
      {...props}
      ref={field}
      type="text"
      inputMode={ours ? "none" : whole ? "numeric" : "decimal"}
      data-pad-field=""
      onKeyDown={(event) => {
        props.onKeyDown?.(event);
        const by = { ArrowUp: step, ArrowDown: step && -step }[event.key];
        const now = amount(event.currentTarget.value);
        if (!by || Number.isNaN(now)) return;
        event.preventDefault();
        write(event.currentTarget, typed(Math.max(0, now + by), 4));
      }}
      onFocus={(event) => {
        props.onFocus?.(event);
        if (!ours) return;
        opened.current = true;
        const input = event.currentTarget;
        const host = input.closest<HTMLElement>(HOST) ?? document.body;
        // On the page itself the page is what has to move.
        if (host !== document.body) holdPage();
        show({ input, host, quick, whole });
      }}
      // The press that opens the pad, on the blank left of a right-aligned
      // figure, leaves the caret before it, where the erase key has nothing to
      // erase. Later presses put it where the reader wants it.
      onClick={(event) => {
        props.onClick?.(event);
        const input = event.currentTarget;
        if (opened.current && input.selectionEnd === 0)
          input.setSelectionRange(input.value.length, input.value.length);
        opened.current = false;
      }}
      onBlur={(event) => {
        props.onBlur?.(event);
        const input = event.currentTarget;
        afterTouch(() => {
          if (open?.input === input && document.activeElement !== input) show(null);
        });
      }}
    />
  );
}

/** The fields the "next" key walks: the form's, or the chat form's. */
function siblings(input: HTMLInputElement): HTMLInputElement[] {
  const form = input.closest("form, [data-pad-form]");
  return form
    ? [
        ...form.querySelectorAll<HTMLInputElement>(
          "input[data-pad-field]:not(:disabled)",
        ),
      ]
    : [input];
}

/** Scroll the sheet until the field, and the line under it, clear the keys. */
function clear(input: HTMLInputElement, pad: HTMLElement): void {
  const page = pad.parentElement === document.body;
  // On a page, a table that scrolls sideways reads as a scroller too.
  const scrolls = (el: HTMLElement) =>
    /auto|scroll/.test(getComputedStyle(el).overflowY) &&
    (!page || el.scrollHeight > el.clientHeight);
  let region = input.parentElement;
  while (region && region !== document.body && !scrolls(region))
    region = region.parentElement;
  const whole = !region || region === document.body;
  if (whole && !page) return;
  const box = whole
    ? { top: 0, bottom: window.innerHeight }
    : region!.getBoundingClientRect();
  const top =
    (input.closest("label") ?? input).getBoundingClientRect().top - box.top - 12;
  // Where the keys come to rest: they are still sliding up as this runs.
  const rise = Number.parseFloat(getComputedStyle(pad).translate?.split(" ")[1] ?? "");
  const floor = Math.min(box.bottom, pad.getBoundingClientRect().top - (rise || 0));
  const under = input.getBoundingClientRect().bottom + 40 - floor;
  const by = under > 0 ? Math.min(under, top) : Math.min(top, 0);
  if (by) (whole ? window : region!).scrollBy({ top: by, behavior: "instant" });
}

const HOLD_MS = 420;
const REPEAT_MS = 70;

/** The keys, drawn in the open field's sheet. Mounted once, by the shell. */
export function NumPad() {
  const now = useSyncExternalStore(
    subscribe,
    () => open,
    () => null,
  );
  return now ? createPortal(<Keys {...now} />, now.host) : null;
}

function Keys({ input, quick, whole }: Open) {
  const t = useT();
  const pad = useRef<HTMLDivElement>(null);
  const mark = decimalMark();
  useLayoutEffect(() => {
    const keys = pad.current;
    if (!keys) return;
    // The room the page and its toasts leave for them (`pad.css`).
    document.body.style.setProperty("--pad-height", `${keys.offsetHeight}px`);
    clear(input, keys);
  }, [input]);

  const type = (key: PadKey) => {
    const start = input.selectionStart ?? input.value.length;
    const next = press(input.value, start, input.selectionEnd ?? start, key, mark);
    if (next) write(input, next.text, next.at);
  };

  // Keys type as the finger lands: two thumbs overlap, and iOS makes no click
  // of a touch that began before the last one ended. A click with no touch
  // before it is a screen reader's, and types then.
  const landed = useRef(false);
  const holding = useRef(0);
  const lift = () => {
    window.clearTimeout(holding.current);
    window.clearInterval(holding.current);
  };
  useEffect(() => lift, []);
  const key = (what: PadKey) => ({
    onPointerDown: (event: PointerEvent) => {
      event.preventDefault();
      landed.current = true;
      type(what);
      if (what !== "delete") return;
      lift();
      holding.current = window.setTimeout(() => {
        holding.current = window.setInterval(() => type(what), REPEAT_MS);
      }, HOLD_MS);
    },
    onPointerUp: lift,
    onPointerCancel: lift,
    onPointerLeave: lift,
    onClick: () => {
      if (!landed.current) type(what);
      landed.current = false;
    },
  });

  const row = siblings(input);
  const next = row[row.indexOf(input) + 1];
  // A group with no form of its own marks the button that acts on it.
  const send = next
    ? null
    : (input
        .closest("[data-pad-form]")
        ?.querySelector<HTMLButtonElement>("button[data-pad-submit]") ??
      input.closest("form")?.querySelector<HTMLButtonElement>("button[type=submit]"));
  const go = () => {
    if (next) {
      next.focus({ preventScroll: true });
      next.select();
      return;
    }
    input.blur();
    show(null);
    if (!send || send.disabled) return;
    if (send.type === "submit") send.form?.requestSubmit(send);
    else send.click();
  };

  const digit = (n: number) => (
    <button key={n} type="button" tabIndex={-1} className="ag-pad-key" {...key(`${n}`)}>
      {n}
    </button>
  );

  return (
    <div
      ref={pad}
      className="ag-pad"
      role="group"
      aria-label={t("common.pad")}
      // The field keeps the focus, and with it the caret.
      onMouseDown={(event: MouseEvent) => event.preventDefault()}
    >
      {quick.length > 0 ? (
        <div className="ag-pad-quick">
          {quick.map((one) => (
            <button
              key={one.label}
              type="button"
              tabIndex={-1}
              onClick={() => write(input, one.text)}
            >
              {one.label}
            </button>
          ))}
        </div>
      ) : null}
      <div className="ag-pad-keys">
        {[1, 2, 3, 4, 5, 6, 7, 8, 9].map(digit)}
        {whole ? (
          <span />
        ) : (
          <button
            type="button"
            tabIndex={-1}
            className="ag-pad-key"
            aria-label={t("common.pad_mark")}
            {...key("mark")}
          >
            {mark}
          </button>
        )}
        {digit(0)}
        <button
          type="button"
          tabIndex={-1}
          className="ag-pad-key"
          aria-label={t("common.pad_delete")}
          {...key("delete")}
        >
          <Glyph name="backspace" size={24} />
        </button>
      </div>
      <button
        type="button"
        tabIndex={-1}
        className="ag-pad-go"
        aria-disabled={send?.disabled || undefined}
        onClick={go}
      >
        {next
          ? t("common.pad_next")
          : (send?.dataset.padLabel ?? send?.textContent ?? t("common.pad_done"))}
      </button>
    </div>
  );
}
