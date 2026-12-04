CREATE TABLE ranking_arrangements (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
INSERT INTO ranking_arrangements(code,label) VALUES
    ('RRF-12','Reciprocal rank fusion at constant twelve'),
    ('BORDA-V1','Borda count over the same frozen rank routes');

CREATE TABLE arrangement_swap (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trial TEXT NOT NULL REFERENCES ranking_trials(code),
    baseline TEXT NOT NULL REFERENCES ranking_arrangements(code),
    candidate TEXT NOT NULL REFERENCES ranking_arrangements(code),
    signed_slip TEXT NOT NULL,
    swapped_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX one_swap_per_baseline ON arrangement_swap(baseline);
CREATE UNIQUE INDEX one_swap_per_trial ON arrangement_swap(trial);

CREATE TABLE recommendation_stock (
    recommendation TEXT PRIMARY KEY REFERENCES recommendation_notes(code),
    inventory TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE recommendation_route_evidence (
    recommendation TEXT NOT NULL REFERENCES recommendation_notes(code),
    kit TEXT NOT NULL REFERENCES kit_sets(code),
    routes TEXT NOT NULL,
    PRIMARY KEY(recommendation,kit)
);

CREATE TABLE ranking_trials (
    code TEXT PRIMARY KEY,
    guide TEXT NOT NULL REFERENCES compatibility_guides(code),
    baseline TEXT NOT NULL REFERENCES ranking_arrangements(code),
    candidate TEXT NOT NULL REFERENCES ranking_arrangements(code),
    state TEXT NOT NULL CHECK(state IN ('running','complete','signed','void')),
    opened_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    signed_slip TEXT UNIQUE,
    fingerprint TEXT
);

CREATE TABLE trial_tickets (
    trial TEXT NOT NULL REFERENCES ranking_trials(code),
    recommendation TEXT NOT NULL REFERENCES recommendation_notes(code),
    state TEXT NOT NULL CHECK(state IN ('pending','done')),
    comparable INTEGER NOT NULL CHECK(comparable IN (0,1)),
    reason TEXT,
    outcome TEXT,
    PRIMARY KEY(trial,recommendation),
    CHECK(state='pending' OR comparable=1 OR reason IS NOT NULL),
    CHECK(state='pending' OR comparable=0 OR outcome IS NOT NULL)
);

ALTER TABLE recommendation_notes ADD COLUMN arrangement TEXT NOT NULL DEFAULT 'RRF-12'
    REFERENCES ranking_arrangements(code);
ALTER TABLE recommendation_notes ADD COLUMN arrangement_slip TEXT;
