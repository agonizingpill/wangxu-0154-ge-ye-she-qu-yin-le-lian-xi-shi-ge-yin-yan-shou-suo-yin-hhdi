# Persistent state

SQLite uses WAL and foreign keys. Each successful command writes one runtime event inside the same transaction as its domain changes. The audit process appends a deterministic digest to its ordered event chain without storing request bodies.

Connections run with `synchronous=NORMAL`: WAL keeps a process crash consistent, and only an OS crash can lose the tail of the most recent commits. Read paths reuse a small per-thread connection pool, and the storage worker folds the write-ahead log back into the main file on its own cadence, so a burst of report reads does not serialise on a checkpoint.

The storage process creates a consistent SQLite backup and checks its integrity before atomically replacing `latest.snapshot`. Copy it outside the active volume before removing the volume. Restore to a separate database while the service is stopped, open the copy and run `PRAGMA integrity_check` before switching the configured path.

Schema initialization applies the root domain schema once. Ordered migration files are named by their intended application order and are applied under a write lock.
