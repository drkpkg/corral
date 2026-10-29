/** What the panel keeps of one log in memory; older text is dropped from the top. */
export const LOG_CAP = 1 << 20;
/** How much of the end of what is shown must reappear in a new read for it to be a continuation. */
const ANCHOR = 2048;
/** Within this many pixels of the bottom the reader is following the log. */
const FOLLOW_SLACK_PX = 24;

/**
 * The log as shown after a new read. Incus returns the last 64 KiB, so a growing log either
 * extends what is shown or, once past 64 KiB, has slid: then what follows the old end is the new
 * part. A read that is neither (the instance restarted, the file rotated) replaces the text.
 */
export function mergeLog(shown: string, read: string, cap = LOG_CAP): string {
  let merged: string;
  if (!shown || read.startsWith(shown)) {
    merged = read;
  } else {
    const anchor = shown.slice(-ANCHOR);
    const at = read.lastIndexOf(anchor);
    merged = at < 0 ? read : shown + read.slice(at + anchor.length);
  }
  if (merged.length <= cap) {
    return merged;
  }
  const cut = merged.length - cap;
  const line = merged.indexOf('\n', cut);
  return merged.slice(line < 0 ? cut : line + 1);
}

/** Whether a scrolled box shows its end, give or take a line. */
export function atEnd(box: { scrollTop: number; scrollHeight: number; clientHeight: number }): boolean {
  return box.scrollHeight - box.scrollTop - box.clientHeight <= FOLLOW_SLACK_PX;
}
