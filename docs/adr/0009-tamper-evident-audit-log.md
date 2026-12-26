# 0009: A tamper-evident audit log

**Decision.** `audit_log` is append-only in the database (triggers refuse update, delete and truncate; `app_user` has neither right). The worker seals each new entry within a minute into `audit_seals`: an HMAC over the entry and the previous seal, with a key derived from `CLINICAL_KEYS`. Admins can check the chain at any time, it is checked every night, and a checkpoint goes to the server log.

**Why not a plain hash chain.** Someone with full database access could recompute it. The key is not in the database.

**What it does not do.** An entry changed in the minute before it is sealed is not caught. Someone holding both the database and the app's keys can forge the chain; a checkpoint kept elsewhere still shows it. It proves changes; it does not prevent them.

**Rotating keys.** Keep old keys in `CLINICAL_KEYS`: earlier seals need them to be checked.
