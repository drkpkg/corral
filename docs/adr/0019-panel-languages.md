# ADR 0019

The panel speaks Spanish and English, chosen per browser. Its words live in typed message files;
what the backend and Incus write stays as they wrote it.

## Context

The panel was written in Spanish only, with es-BO formats (docs/design.md). The operator wants a
language selector (decided 2026-10-29). Three things show text: the panel's own templates and
code, the backend (RFC 7807 `detail`, a manifest's `problems`, a view's `reason`, a plan's action
summaries and notes, a step's detail), and Incus (warnings, lifecycle events). The CLI and the
logs read the same backend text.

## Decision

- **Two languages**, `es` (the source) and `en`. Each area of the panel has one file under
  `frontend/src/app/core/i18n/messages/` that exports `es` and `en: typeof es`, so a key missing
  or extra in one language fails the type check. Values are strings, or functions for
  interpolation and plurals.
- **A signal, not a library.** `t()` is a computed signal of the current language's messages and
  templates read `t().area.key`, so switching re-renders without a reload. Both languages are in
  the bundle: no fetch, and the CSP does not change. Angular's compile-time i18n was rejected
  because it builds one bundle per language, makes a switch a reload to another path, and would
  have `backend/panel.py` route by locale.
- **The choice is the browser's**: `localStorage` (`corral.lang`), defaulting to the browser's
  language (Spanish if it starts with `es`, English otherwise). `<html lang>` follows it. The
  terminal and console pages read the same key.
- **Formats follow the language**: es-BO or en-US for numbers and dates (`shared/format.ts`),
  and the words inside them ("hace 2 min", "2 min ago") are messages.
- **Backend and Incus text is not translated.** It is shown as sent. Translating it would mean
  message codes on every `Problem`, `reason` and step, shared with the CLI; that is not planned.
- **No word in a template.** `make check-frontend-text` reports a text node or a static
  label-like attribute with a word in it (scripts/checks/check_frontend_text.py).

## Consequences

- A new screen adds its words to its area file in both languages; the type check and
  `check-frontend-text` keep it honest. Words built in TypeScript (toasts, error fallbacks) are
  checked by review only.
- A Spanish screen can show an English diagnostic from the backend, as before.
- A per-user language (following the account across browsers) would need a profile on the
  server; not planned.
