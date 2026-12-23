import { t } from './i18n';

/** Failed calls that would have changed something and that corral did not answer. */
const unansweredChanges = new WeakSet<object>();

/**
 * The message to show for a failed API call. Every /api/v1 error is RFC 7807: `detail` is the
 * sentence written for a human, `title` the summary. A body that is markup (a proxy's error
 * page) is never shown as prose. Lifted from OSaaS (frontend/src/app/core/http/api-error.ts).
 *
 * A call corral did not answer never gets the caller's fallback, which names a refusal. A read
 * was not answered. A change may have arrived before the connection dropped, so its outcome is
 * unknown (docs/design.md, "Connection").
 */
export function apiErrorMessage(error: unknown, fallback: string): string {
  if (isUnreachable(error)) {
    return unansweredChanges.has(error as object) ? t().common.outcomeUnknown : t().common.noAnswer;
  }
  const body = bodyOf(error);
  if (typeof body === 'string' && body.trim() && !looksLikeMarkup(body)) {
    return body;
  }
  const shaped = body as { detail?: unknown; title?: unknown } | undefined;
  const title = typeof shaped?.title === 'string' ? shaped.title : '';
  const detail = typeof shaped?.detail === 'string' ? shaped.detail : '';
  if (title && detail) {
    return `${title}: ${detail}`;
  }
  return detail || title || fallback;
}

/** The list a refused plan or manifest carries (`problems`), as lines to show. */
export function apiProblems(error: unknown): string[] {
  const problems = (error as { error?: { problems?: unknown } })?.error?.problems;
  if (!Array.isArray(problems)) {
    return [];
  }
  return problems.map((problem) =>
    typeof problem === 'string'
      ? problem
      : `${(problem as { path?: string }).path}: ${(problem as { message?: string }).message}`,
  );
}

/**
 * True when corral itself did not answer: the request never arrived (status 0), or a proxy in
 * front of it answered for it (502, 503 or 504 without a problem body). corral's own 502 and 503
 * carry one: they say that Incus or the KDC did not answer, and corral did.
 */
export function isUnreachable(error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status;
  if (status === 0) {
    return true;
  }
  if (status !== 502 && status !== 503 && status !== 504) {
    return false;
  }
  const body = bodyOf(error) as { title?: unknown; detail?: unknown } | null;
  return !(body && typeof body === 'object' && (typeof body.title === 'string' || typeof body.detail === 'string'));
}

/** For ApiService, which knows what each call does: this unanswered call was not a read. */
export function markUnansweredChange(error: unknown): void {
  if (typeof error === 'object' && error !== null) {
    unansweredChanges.add(error);
  }
}

/** The body of a failed call. A download asks for bytes, so its problem body arrives as bytes. */
function bodyOf(error: unknown): unknown {
  const body = (error as { error?: unknown } | null)?.error;
  if (!(body instanceof ArrayBuffer)) {
    return body;
  }
  const text = new TextDecoder().decode(body);
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function looksLikeMarkup(body: string): boolean {
  return /^\s*</.test(body);
}
