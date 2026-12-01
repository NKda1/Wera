// Fast scrolling on the Jobs board (23 Nov, UX-03). The user: "we need a way to scroll faster to
// the bottom of the job board". The list renders lazily — twelve cards, then twelve more as its
// end comes into view — so the browser's own End key stopped short at the twelfth card. A small
// floating "Top" / "Bottom" control and the Home and End keys jump instead, and "Bottom" renders
// every card first. The arithmetic and the key rules live here, tested on their own.

export type Jump = "top" | "bottom";

/** The list counts as long past this many cards (more than the first lazy page), or when the
 *  page runs past `LONG_PAGE` screens. */
export const LONG_LIST = 12;
export const LONG_PAGE = 2;
/** Phones: the control hides this long after the last scroll, so it never sits over a card. */
export const IDLE_MS = 2000;
/** Below this width (`sm`) the page has no gutter the control could sit in. */
export const NARROW = 640;

type Target = { tagName?: string; isContentEditable?: boolean; closest?: (selector: string) => unknown } | null | undefined;

// Widgets that own Home and End themselves: menus, listboxes, tabs, sliders, radio groups and
// anything inside a dialog.
const OWNS_KEYS = '[role="menu"],[role="menubar"],[role="listbox"],[role="tablist"],[role="radiogroup"],[role="slider"],[role="combobox"],[role="grid"],[role="tree"],dialog,[role="dialog"]';

/** Whether a key press belongs to what has focus — typing in a field, moving in a menu — rather
 *  than to the page. */
export function ownsKeys(el: Target): boolean {
  if (!el) return false;
  const tag = (el.tagName ?? "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable) return true;
  return Boolean(el.closest?.(OWNS_KEYS));
}

/** Home → top, End → bottom, with no modifier, and only when focus isn't in a field or a widget
 *  that uses the keys itself. */
export function jumpKey(e: {
  key: string;
  altKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  shiftKey?: boolean;
  defaultPrevented?: boolean;
  target?: Target;
}): Jump | null {
  if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return null;
  const jump = e.key === "Home" ? "top" : e.key === "End" ? "bottom" : null;
  if (!jump || ownsKeys(e.target)) return null;
  return jump;
}

/** What the floating control shows, from where the page is.
 *
 *  * `visible`: the list is long (more than a lazy page of cards, or a page over two screens) and
 *    the page has been scrolled a third of a screen. On a phone, only while scrolling (and
 *    `IDLE_MS` after) or while the control has focus, since there is no gutter and it would
 *    otherwise sit over the cards.
 *  * `top`: worth pressing once the page is half a screen down.
 *  * `bottom`: worth pressing while cards are still to render or the shortlist's end is below the
 *    screen. */
export function jumpState(p: {
  total: number;
  rendered: number;
  scrollY: number;
  viewport: number;
  /** The document's full height. */
  pageHeight: number;
  width: number;
  /** The shortlist end's top edge, relative to the screen; null before it is measured. */
  endTop: number | null;
  scrolling: boolean;
  focused: boolean;
}): { visible: boolean; top: boolean; bottom: boolean } {
  const long = p.total > 0 && (p.total > LONG_LIST || p.pageHeight > LONG_PAGE * p.viewport);
  const scrolled = p.scrollY > p.viewport / 3;
  const narrow = p.width < NARROW;
  const visible = long && (p.focused || (scrolled && (!narrow || p.scrolling)));
  return {
    visible,
    top: p.scrollY > p.viewport / 2,
    bottom: p.rendered < p.total || p.endTop === null || p.endTop > p.viewport,
  };
}
