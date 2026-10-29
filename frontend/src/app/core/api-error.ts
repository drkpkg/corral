/**
 * The message to show for a failed API call. Every /api/v1 error is RFC 7807: `detail` is the
 * sentence written for a human, `title` the summary. A body that is markup (a proxy's error
 * page) is never shown as prose. Lifted from OSaaS (frontend/src/app/core/http/api-error.ts).
 */
export function apiErrorMessage(error: unknown, fallback: string): string {
  const body = (error as { error?: unknown })?.error;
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

function looksLikeMarkup(body: string): boolean {
  return /^\s*</.test(body);
}
