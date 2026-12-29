-- Owned and installed by the demo source, never by the read-only connector.
BEGIN;
LOCK TABLE trade.payments, trade.refunds IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS trade.feed_head (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    source_epoch uuid NOT NULL DEFAULT gen_random_uuid(),
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0)
);
INSERT INTO trade.feed_head (singleton) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS trade.changes (
    revision bigint PRIMARY KEY,
    table_name text NOT NULL,
    row_key text NOT NULL,
    payload jsonb -- SQL NULL is a tombstone.
);

-- Serialize the demo writers before they acquire individual business row locks.
-- The counter and its changes commit or roll back together, including across tables.
CREATE OR REPLACE FUNCTION trade.lock_feed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Use DELETE to emit tombstones for the demo feed';
    END IF;
    PERFORM 1 FROM trade.feed_head FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Missing feed head';
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION trade.capture_change() RETURNS trigger
LANGUAGE plpgsql SET timezone = 'UTC' AS $$
DECLARE
    old_key text;
    new_key text;
    next_revision bigint;
    projected jsonb;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        old_key := to_jsonb(OLD) ->> TG_ARGV[0];
    END IF;
    IF TG_OP <> 'DELETE' THEN
        new_key := to_jsonb(NEW) ->> TG_ARGV[0];
        SELECT jsonb_object_agg(key, value) INTO projected
        FROM jsonb_each(to_jsonb(NEW)) WHERE key = ANY (TG_ARGV);
    END IF;
    IF old_key IS NOT NULL AND old_key IS DISTINCT FROM new_key THEN
        UPDATE trade.feed_head SET revision = revision + 1 RETURNING revision INTO STRICT next_revision;
        INSERT INTO trade.changes VALUES (next_revision, TG_TABLE_NAME, old_key, NULL);
    END IF;
    IF new_key IS NOT NULL THEN
        UPDATE trade.feed_head SET revision = revision + 1 RETURNING revision INTO STRICT next_revision;
        INSERT INTO trade.changes VALUES (next_revision, TG_TABLE_NAME, new_key, projected);
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER serialize_feed BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
ON trade.payments FOR EACH STATEMENT EXECUTE FUNCTION trade.lock_feed();
CREATE OR REPLACE TRIGGER serialize_feed BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
ON trade.refunds FOR EACH STATEMENT EXECUTE FUNCTION trade.lock_feed();

CREATE OR REPLACE TRIGGER capture_feed AFTER INSERT OR UPDATE OR DELETE
ON trade.payments FOR EACH ROW EXECUTE FUNCTION trade.capture_change(
    'payment_id', 'order_id', 'store_id', 'currency', 'status', 'event_at', 'amount_minor'
);
CREATE OR REPLACE TRIGGER capture_feed AFTER INSERT OR UPDATE OR DELETE
ON trade.refunds FOR EACH ROW EXECUTE FUNCTION trade.capture_change(
    'refund_id', 'payment_id', 'currency', 'status', 'succeeded_at', 'delivered_at', 'amount_minor'
);

GRANT SELECT ON trade.feed_head, trade.changes TO retail_reader;

-- A second, independent read-only profile. Inventory is outside the trade feed.
CREATE SCHEMA IF NOT EXISTS inventory;
CREATE TABLE IF NOT EXISTS inventory.stock (
    sku text NOT NULL,
    store_id text NOT NULL,
    on_hand integer NOT NULL CHECK (on_hand >= 0),
    unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
    available boolean NOT NULL,
    stock_date date NOT NULL,
    PRIMARY KEY (sku, store_id)
);
INSERT INTO inventory.stock (sku, store_id, on_hand, unit_price, available, stock_date)
VALUES ('SKU-101', 'A', 18, 29.90, true,  '2026-11-02'),
       ('SKU-101', 'B',  0, 29.90, false, '2026-11-02'),
       ('SKU-202', 'A',  7, 49.00, true,  '2026-11-02'),
       ('SKU-202', 'B', 11, 49.00, true,  '2026-11-02')
ON CONFLICT (sku, store_id) DO NOTHING;
GRANT USAGE ON SCHEMA inventory TO retail_reader;
GRANT SELECT ON inventory.stock TO retail_reader;
COMMIT;
