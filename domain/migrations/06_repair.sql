CREATE TABLE supplements (
    generation TEXT PRIMARY KEY REFERENCES generations(generation),
    parent TEXT NOT NULL,
    base INTEGER NOT NULL,
    through INTEGER NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity>0)
);

CREATE TABLE repairs (
    generation TEXT NOT NULL REFERENCES generations(generation),
    report TEXT NOT NULL REFERENCES reports(report),
    kind TEXT NOT NULL CHECK(kind IN ('remove','post','mixed')),
    obsolete_terms INTEGER NOT NULL CHECK(obsolete_terms>=0),
    added_terms INTEGER NOT NULL CHECK(added_terms>=0),
    revision INTEGER NOT NULL,
    selected INTEGER NOT NULL CHECK(selected IN (0,1)),
    rank INTEGER NOT NULL,
    PRIMARY KEY(generation, report)
);

CREATE TABLE repair_terms (
    generation TEXT NOT NULL REFERENCES generations(generation),
    report TEXT NOT NULL REFERENCES reports(report),
    term TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('add','remove')),
    PRIMARY KEY(generation, report, term, action)
);

CREATE INDEX IF NOT EXISTS idx_changes_report_sequence ON changes(report, sequence);
CREATE INDEX IF NOT EXISTS idx_postings_generation_report ON postings(generation, report);
