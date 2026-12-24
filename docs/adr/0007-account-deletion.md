# 0007. Account deletion with a retained clinical record

Status: accepted. The retention period needs legal confirmation.

## Decision
- Deletion needs the password and waits `DELETION_GRACE_DAYS` (7). A client's upcoming sessions are cancelled at once.
- Then the identity, everything the client wrote for themselves, and everything software derived about them are erased.
- Session notes, plans, assessments, intake answers and alerts are the therapist's record. They stay for `CLINICAL_RETENTION_DAYS` (1095) under "Former client", then go with the account row. `0` erases them immediately.
- Therapists must finish or cancel upcoming sessions first, and owners must have no therapists left on their team.
- `erasure.ON_ERASE` holds a rule for every column that references a user, and a test compares it with the schema.

## Consequences
- Free text a therapist wrote may still name the client until retention ends.
- Backups keep deleted data until they expire.
