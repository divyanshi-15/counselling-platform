# 0005. Structured logs that cannot carry client data

Status: accepted

## Context
Logs are copied to more places than the database (stdout, the Docker log driver, later Sentry and a log store) and kept longer. Client text, names, contact details and clinical notes must never reach them, including through the places code forgets about: access logs that print query strings, exception messages that quote the failing value, and database errors that quote bound parameters.

## Decision
- **Log identifiers and outcomes, never content.** One JSON object per line. Each request gets one line with a request id (taken from `X-Request-ID` if it is a plain token, else generated, and returned in the response), the **route template** (not the raw path or query string), method, status and duration. Once the caller is known the line also carries user id, role and practice id. Jobs carry job id, kind and practice. Request and response bodies are not logged anywhere.
- **A redaction layer is the safety net.** Messages and fields are scrubbed for emails, Indian and international phone numbers, JWTs, bearer tokens, `token=` style secrets and long keys; fields whose names suggest personal or clinical content (`name`, `text`, `message`, `notes`, `body`, `answers`...) are blanked. The formatter applies it even if the filter is missing.
- **Exceptions are reduced** to their type, the SQLSTATE for database errors, and file:line:function frames. The message is never logged: our own errors and database errors can quote a user's text.
- uvicorn's access log is turned off (it prints query strings) and httpx/httpcore request lines are silenced (they print full URLs); our request line replaces them.
- Context travels in a per-request dict held in a `ContextVar`, so the auth step running in a worker thread can add the user to the same line.

## Proof
`tests/invariants/test_logs_no_phi.py` sends synthetic names, emails, phone numbers and clinical sentences (English and Hindi) through every client-text endpoint, the contact forms, login and query strings, and captures every log record twice: raw, to prove the code does not log content at all, and formatted, to prove the safety net. `tests/test_logging.py` covers the redaction patterns (including that ordinary ids and timestamps are left alone), blanked fields, exception handling and the JSON shape.

## Consequences
- Debugging relies on ids, routes, timing and SQLSTATE, not on messages; the request id ties lines to traces and later to Sentry events.
- Free text that matches no pattern (a name inside a sentence) is caught only by the rule that content is not logged, which is why the invariant test checks the raw records too.
- Arq's own progress lines stay plain text; they contain job ids only.
