# 2026-12-03: Backend connected to Supabase

## Asked
"Connect the backend to Supabase." This follows `2026-12-03-supabase-own-account.md`: the tables
existed in the owner's project but nothing wrote to them.

## Done (branch `feature/backend-supabase` from `dev`, commit 21b51fd)
- **Store layer** (`backend/app/db/store.py`):
  - `SupabaseStore` calls PostgREST over httpx with the secret key in the `apikey` header. It is
    server-only and never sent to the browser.
  - `InMemoryStore` follows the same rules and is used by tests and by local runs without
    credentials.
  - With `ENVIRONMENT=production`, the app refuses to start without Supabase.
  - `/api/health` reports `storage: supabase|memory`.
- **API** (`backend/app/api/designs.py`, `requests.py`):
  - `POST /api/designs` now returns `{design, session_token}`. The DB stores only the SHA-256 of
    the token. The design's `design_id` is the DB uuid.
  - `GET /api/designs/{id}`, `POST /api/designs/{id}/operations {revision, operations}` and
    `POST /api/designs/{id}/restore {revision, design}` take `Authorization: Bearer <token>`.
  - A stale revision gets 409. Every save extends `expires_at` to 30 days.
  - Restore rebuilds the design with `render(spec_of(...))`, so client geometry is never stored.
  - `POST /api/requests` takes the contact details and an `idempotency_key`. It is rate-limited
    (5/min), and phone numbers are normalised to digits.
  - The old stateless `POST /api/designs/operations` is kept for previews. The frontend no longer
    uses it.
- **Migration** `20261203181841_submit_design_request.sql` (pushed to `fxxycjsatkbftjvhdavd`):
  - `public.submit_design_request` creates, in one transaction, the version (revision 1), marks
    the design submitted and clears its token, then inserts the request (`QR-YYYY-NNNNN`) and an
    event with status `new`.
  - Execute is granted to service_role only.
- **Frontend**:
  - `state/draft.js` keeps `{id, token, design}` in localStorage under `wardrobe_draft_session`
    and checks with the server once per page load. On 404 it starts over; on 409 it re-syncs.
  - The review form submits for real and keeps one `crypto.randomUUID()` key per submit intent.
    The confirmation page shows the reference (`js/confirmation.js`, using textContent).
  - Assistant undo now goes through the server.
- `backend/.env` (gitignored) now has `SUPABASE_URL` and `SUPABASE_SECRET_KEY`. Both were written
  by script and never printed.
- `backend/tests/conftest.py` blanks both variables, so tests never reach the real DB.

## Verified
- pytest: 94 passed (73 existing, 3 of them adjusted to the new create response, plus 21 new in
  `test_drafts.py`). `node --test frontend/tests/geometry.test.mjs`: 5 passed.
- Node was not installed, so I installed it with `scoop install nodejs-lts`. The binary is at
  `~/scoop/apps/nodejs-lts/current/node.exe` (new shells pick up the PATH).
- Live API against Supabase:
  - create; get; wrong token returns 404; operations 200; a stale revision returns 409; undo 200.
  - Submit gave `QR-2026-00001`. Repeating it with the same key returned the same reference;
    a new key returned 404; afterwards the draft returned 404.
  - A read-only query confirmed the rows: designs submitted with draft and token cleared, a
    version at revision 1, the request, and its event.
- Browser E2E: headless Chrome through Playwright, run from a scratchpad venv, since Claude in
  Chrome was not available.
  - Ran start, configurator, an edit, a reload (rev 2 came back from the server), then
    review/submit. The confirmation showed `QR-2026-00002` and localStorage was cleared.
  - Every draft call carried the token. The only console error was the existing `favicon.ico` 404.
- Using the publishable (anon) key, the designs table and the RPC both return 401
  (permission denied).
- `supabase db advisors --remote`: no issues.
- Security review (security-review skill): no findings.

## Decisions
- PostgREST plus a secret key rather than a direct Postgres connection: no new dependency, and
  it is the standard Supabase server path. Submission must be atomic, so it is an RPC.
- Drafts use localStorage rather than sessionStorage, matching the Q1 decision of a 30-day
  draft that stays in the same browser.

## Open
- The push failed with 403: `aharonrag` has no write access to
  `JonathanZouari/ai-wardrobe-configurator`. The commits are local only, here and on
  `feature/supabase-own-account`. The repo owner needs to add the user as a collaborator, or the
  work goes through a fork.
- Test rows `QR-2026-00001` and `QR-2026-00002` are in the dev DB. They are fake contacts. Versions
  are immutable by trigger.
- The confirmation and review pages still show example content (the `REQ-0001 (example)` badge,
  the summary and the images).
- Not built yet: validation_results, artifacts (PDF/BOM), the staff side (auth, request list,
  quotations), PII retention (Q6).
- The older project `vcfpdlcsoxygetgasdoo` in the other account still exists.
