# Messaging schema proposal

The additive revision `0003_chat_messaging` has been prepared for review with
`down_revision = "0002_auth_attempt_buckets"`. It is now the source head.
Readiness will report a revision mismatch on a database still at `0002`.

- Create `conversations` with a bigint identity primary key, non-null bigint
  `client_id` and `therapist_id` foreign keys to `users.id`, and a non-null
  timezone-aware `created_at` defaulting to `now()`. Add a unique constraint on
  `(client_id, therapist_id)`, a check that the IDs differ, and an index on
  `therapist_id`. The unique index supports client-scoped lookups.
- Create `messages` with a bigint identity primary key, non-null bigint foreign
  keys `conversation_id` to `conversations.id` and `sender_id` to `users.id`,
  a non-null text `body` of 1–5000 characters, and a non-null timezone-aware
  `created_at` defaulting to `now()`. Index `(conversation_id, id)` for
  chronological pagination. The application checks the sender against the
  conversation's role-specific participant before writing.
- The initial revision creates empty tables. Discuss retention before introducing
  cascading deletes. A downgrade that drops chat tables would destroy messages.
- Review runtime grants separately from migration ownership. Message sends need
  conversation SELECT and row-lock permissions, plus message SELECT, INSERT and
  identity sequence access where required by the target role configuration.

After explicit approval, use the approved migration environment and identity
against the approved target. From the repository root:

```powershell
Set-Location backend-Solace
..\.venv\Scripts\python.exe -B -m flask --app app db upgrade 0003_chat_messaging
```

The upgrade supplies empty storage. Active Client and Therapist accounts can
then start conversations with active accounts of the opposite role. Runtime
creation also requires conversation INSERT and identity sequence access where
required. No seed or import is included.
