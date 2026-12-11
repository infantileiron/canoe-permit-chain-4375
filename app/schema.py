VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL CHECK(withdrawn IN (0,1))
);
CREATE TABLE IF NOT EXISTS changes (
    change_no INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL,
    UNIQUE (document_id, sequence)
);
CREATE TABLE IF NOT EXISTS policies (
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    body TEXT NOT NULL,
    author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    generation INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES policies(revision),
    parent INTEGER REFERENCES releases(generation),
    high_water INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_documents (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (generation, document_id)
);
CREATE TABLE IF NOT EXISTS postings (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    term TEXT NOT NULL,
    document_id TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    PRIMARY KEY (generation, term, document_id)
);
CREATE TABLE IF NOT EXISTS live (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation INTEGER NOT NULL REFERENCES releases(generation)
);
CREATE TABLE IF NOT EXISTS journal (
    event INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    generation INTEGER,
    details TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS requests (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE TABLE IF NOT EXISTS impressions (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    generation INTEGER NOT NULL,
    ids TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS responses (
    impression TEXT NOT NULL REFERENCES impressions(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    event TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (impression, item, event)
);
-- Shift-report counters are maintained in the same transaction as the receipts they
-- describe, so a measurement reads one consistent point in time without rescanning every
-- impression.  The raw receipts remain the source of truth.  Counters keyed by
-- (generation, event) rather than one column per event, so adding an event does not need
-- a schema change.
CREATE TABLE IF NOT EXISTS observation_stats (
    generation INTEGER PRIMARY KEY,
    impressions INTEGER NOT NULL DEFAULT 0,
    nonempty INTEGER NOT NULL DEFAULT 0,
    exposures INTEGER NOT NULL DEFAULT 0,
    distinct_items INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS receipt_counts (
    generation INTEGER NOT NULL,
    event TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (generation, event)
);
CREATE TABLE IF NOT EXISTS event_impression_counts (
    generation INTEGER NOT NULL,
    event TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (generation, event)
);
CREATE TABLE IF NOT EXISTS impression_items (
    impression TEXT NOT NULL,
    generation INTEGER NOT NULL,
    item TEXT NOT NULL,
    PRIMARY KEY (impression, item)
);
CREATE TABLE IF NOT EXISTS item_counts (
    generation INTEGER NOT NULL,
    item TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (generation, item)
);
CREATE TABLE IF NOT EXISTS response_events (
    impression TEXT NOT NULL,
    event TEXT NOT NULL,
    PRIMARY KEY (impression, event)
);
CREATE INDEX IF NOT EXISTS changes_by_document ON changes(document_id, change_no DESC);
CREATE INDEX IF NOT EXISTS impression_actor ON impressions(actor, generation);
CREATE INDEX IF NOT EXISTS impressions_generation ON impressions(generation);
CREATE INDEX IF NOT EXISTS journal_generation ON journal(generation, event DESC);
CREATE INDEX IF NOT EXISTS impression_items_generation ON impression_items(generation, item);
CREATE INDEX IF NOT EXISTS responses_impression ON responses(impression);
CREATE TRIGGER IF NOT EXISTS impressions_stats AFTER INSERT ON impressions
BEGIN
    INSERT INTO observation_stats(generation, impressions, nonempty, exposures)
    VALUES (
        NEW.generation,
        1,
        CASE WHEN json_valid(NEW.ids) THEN
            CASE WHEN json_type(NEW.ids) = 'array' AND json_array_length(NEW.ids) > 0 THEN 1 ELSE 0 END
        ELSE 0 END,
        CASE WHEN json_valid(NEW.ids) THEN
            CASE WHEN json_type(NEW.ids) = 'array' THEN json_array_length(NEW.ids) ELSE 0 END
        ELSE 0 END
    )
    ON CONFLICT(generation) DO UPDATE SET
        impressions = impressions + 1,
        nonempty = nonempty + excluded.nonempty,
        exposures = exposures + excluded.exposures;
END;
CREATE TRIGGER IF NOT EXISTS impressions_items AFTER INSERT ON impressions
BEGIN
    INSERT OR IGNORE INTO impression_items(impression, generation, item)
    SELECT NEW.id, NEW.generation, CAST(value AS TEXT)
    FROM json_each(
        CASE WHEN json_valid(NEW.ids) THEN
            CASE WHEN json_type(NEW.ids) = 'array' THEN NEW.ids ELSE '[]' END
        ELSE '[]' END
    );
END;
CREATE TRIGGER IF NOT EXISTS impression_items_stats AFTER INSERT ON impression_items
BEGIN
    INSERT INTO observation_stats(generation) VALUES (NEW.generation)
    ON CONFLICT(generation) DO NOTHING;
    INSERT INTO item_counts(generation, item, count) VALUES (NEW.generation, NEW.item, 1)
    ON CONFLICT(generation, item) DO UPDATE SET count = count + 1;
    -- A primary-key lookup, so the counter stays cheap even with many distinct items.
    UPDATE observation_stats SET distinct_items = distinct_items + (
        CASE WHEN (SELECT count FROM item_counts
                   WHERE generation = NEW.generation AND item = NEW.item) = 1 THEN 1 ELSE 0 END)
    WHERE generation = NEW.generation;
END;
CREATE TRIGGER IF NOT EXISTS responses_stats AFTER INSERT ON responses
BEGIN
    INSERT INTO receipt_counts(generation, event, count)
    SELECT generation, NEW.event, 1 FROM impressions WHERE id = NEW.impression
    ON CONFLICT(generation, event) DO UPDATE SET count = count + 1;
END;
CREATE TRIGGER IF NOT EXISTS responses_impression_stats AFTER INSERT ON responses
WHEN NOT EXISTS (
    SELECT 1 FROM response_events
    WHERE impression = NEW.impression AND event = NEW.event
)
BEGIN
    INSERT INTO response_events(impression, event) VALUES (NEW.impression, NEW.event);
    INSERT INTO event_impression_counts(generation, event, count)
    SELECT generation, NEW.event, 1 FROM impressions WHERE id = NEW.impression
    ON CONFLICT(generation, event) DO UPDATE SET count = count + 1;
END;
"""

# Rebuild the derived counters for databases written before the counters existed.
BACKFILL = """
DELETE FROM observation_stats;
DELETE FROM receipt_counts;
DELETE FROM event_impression_counts;
DELETE FROM impression_items;
DELETE FROM item_counts;
DELETE FROM response_events;
INSERT INTO observation_stats(generation, impressions, nonempty, exposures)
SELECT generation, COUNT(*),
    COALESCE(SUM(CASE WHEN json_valid(ids) THEN
        CASE WHEN json_type(ids) = 'array' AND json_array_length(ids) > 0 THEN 1 ELSE 0 END
    ELSE 0 END), 0),
    COALESCE(SUM(CASE WHEN json_valid(ids) THEN
        CASE WHEN json_type(ids) = 'array' THEN json_array_length(ids) ELSE 0 END
    ELSE 0 END), 0)
FROM impressions GROUP BY generation;
INSERT OR IGNORE INTO impression_items(impression, generation, item)
SELECT impressions.id, impressions.generation, CAST(value AS TEXT)
FROM impressions, json_each(
    CASE WHEN json_valid(ids) THEN
        CASE WHEN json_type(ids) = 'array' THEN ids ELSE '[]' END
    ELSE '[]' END
);
INSERT OR REPLACE INTO item_counts(generation, item, count)
SELECT generation, item, COUNT(*) FROM impression_items GROUP BY generation, item;
UPDATE observation_stats SET distinct_items = (
    SELECT COUNT(*) FROM item_counts WHERE item_counts.generation = observation_stats.generation);
INSERT OR IGNORE INTO response_events(impression, event)
SELECT impression, event FROM responses GROUP BY impression, event;
INSERT INTO receipt_counts(generation, event, count)
SELECT impressions.generation, responses.event, COUNT(*)
FROM responses JOIN impressions ON impressions.id = responses.impression
GROUP BY impressions.generation, responses.event;
INSERT INTO event_impression_counts(generation, event, count)
SELECT impressions.generation, response_events.event, COUNT(*)
FROM response_events JOIN impressions ON impressions.id = response_events.impression
GROUP BY impressions.generation, response_events.event;
"""
