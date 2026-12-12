-- Community Bridge schema (SPEC section 3). Money is INTEGER cents.

CREATE TABLE nonprofits (
    id   TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE CHECK (code GLOB '[A-Z]*' AND code NOT GLOB '*[^A-Z0-9]*'),
    name TEXT NOT NULL
) STRICT;

CREATE TABLE staff (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    role         TEXT NOT NULL CHECK (role IN ('case_worker', 'program_manager', 'finance')),
    display_name TEXT NOT NULL
) STRICT;

CREATE TABLE participants (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    display_name TEXT NOT NULL,
    UNIQUE (id, nonprofit_id)
) STRICT;

CREATE TABLE funds (
    id              TEXT PRIMARY KEY,
    nonprofit_id    TEXT NOT NULL REFERENCES nonprofits(id),
    name            TEXT NOT NULL,
    allocated_cents INTEGER NOT NULL CHECK (allocated_cents > 0),
    committed_cents INTEGER NOT NULL DEFAULT 0 CHECK (committed_cents >= 0),
    paid_cents      INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    CHECK (committed_cents + paid_cents <= allocated_cents),
    UNIQUE (id, nonprofit_id)
) STRICT;

CREATE TABLE requests (
    seq              INTEGER PRIMARY KEY,           -- internal ordering key, never exposed
    id               TEXT NOT NULL UNIQUE,          -- public ID, e.g. REQ-NORTH-000001
    number           INTEGER NOT NULL,              -- numbered per nonprofit
    nonprofit_id     TEXT NOT NULL REFERENCES nonprofits(id),
    participant_id   TEXT NOT NULL,
    fund_id          TEXT NOT NULL,
    category         TEXT NOT NULL CHECK (category IN ('rent', 'utilities', 'transportation')),
    description      TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 500),
    amount_cents     INTEGER NOT NULL CHECK (amount_cents BETWEEN 1 AND 100000000),
    status           TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'paid')),
    created_by       TEXT NOT NULL REFERENCES staff(id),
    created_at       TEXT NOT NULL,
    decided_by       TEXT REFERENCES staff(id),
    decided_at       TEXT,
    rejection_reason TEXT CHECK (rejection_reason IS NULL OR length(rejection_reason) BETWEEN 1 AND 500),
    idempotency_key  TEXT,
    UNIQUE (nonprofit_id, idempotency_key),
    UNIQUE (nonprofit_id, number),
    -- A request's participant and fund must belong to the request's own nonprofit.
    FOREIGN KEY (participant_id, nonprofit_id) REFERENCES participants(id, nonprofit_id),
    FOREIGN KEY (fund_id, nonprofit_id) REFERENCES funds(id, nonprofit_id)
) STRICT;

CREATE INDEX requests_by_nonprofit ON requests (nonprofit_id, created_at DESC, seq DESC);

CREATE TABLE payments (
    id           INTEGER PRIMARY KEY,
    request_id   TEXT NOT NULL UNIQUE REFERENCES requests(id),
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    number       INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    paid_by      TEXT NOT NULL REFERENCES staff(id),
    paid_at      TEXT NOT NULL,
    reference    TEXT NOT NULL UNIQUE,
    UNIQUE (nonprofit_id, number)
) STRICT;

CREATE TABLE request_events (
    id             INTEGER PRIMARY KEY,
    request_id     TEXT NOT NULL REFERENCES requests(id),
    from_status    TEXT,
    to_status      TEXT NOT NULL,
    actor_staff_id TEXT NOT NULL REFERENCES staff(id),
    at             TEXT NOT NULL,
    note           TEXT
) STRICT;
