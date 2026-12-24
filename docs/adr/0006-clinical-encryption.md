# 0006. Encrypt clinical text in the application

Status: accepted. Changes part of decision D5 in the roadmap.

## Decision
- Notes, plans, journals, answers, item scores, alerts, AI drafts and enquiries are sealed with AES-256-GCM by SQLAlchemy column types before they reach Postgres. Code reads and writes plain values as before.
- Each column has its own key, derived with HKDF from a master key in `CLINICAL_KEYS`. The column name is authenticated, so a value moved elsewhere does not decrypt. Values name their master key, so keys rotate without downtime.
- D5 left `case_memory_chunks` in plain text. That table repeats the notes, so it is encrypted too. Word search uses keyed hashes of word stems, with a different key for each client.

## Consequences
- A database dump or a stolen backup shows no clinical text without the key. Code running inside the api container can still read it.
- SQL cannot filter on these columns. `pending_actions.payload` keeps `client_id` outside the envelope because a query needs it.
- Embeddings remain readable to the vector index and can hint at a topic. Scores totals, mood numbers, names and booking times are not encrypted.
- Not built: per-practice keys and a KMS. `crypto._keys` is the single place that would change.
