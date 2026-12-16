\getenv reader_password RETAIL_SOURCE_PASSWORD

CREATE ROLE retail_reader LOGIN PASSWORD :'reader_password';
CREATE SCHEMA trade;

CREATE TABLE trade.payments (
    payment_id text PRIMARY KEY,
    order_id text NOT NULL,
    store_id text NOT NULL,
    currency text NOT NULL,
    status text NOT NULL,
    event_at timestamptz NOT NULL,
    amount_minor bigint NOT NULL
);

CREATE TABLE trade.refunds (
    refund_id text PRIMARY KEY,
    payment_id text NOT NULL,
    currency text NOT NULL,
    status text NOT NULL,
    succeeded_at timestamptz NOT NULL,
    delivered_at timestamptz NOT NULL,
    amount_minor bigint NOT NULL
);

CREATE TABLE trade.snapshot_coverage (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    covered_from date NOT NULL,
    covered_to date NOT NULL CHECK (covered_to >= covered_from),
    data_as_of timestamptz NOT NULL
);

\copy trade.payments FROM '/fixtures/payments.csv' WITH (FORMAT csv, HEADER)
\copy trade.refunds FROM '/fixtures/refunds.csv' WITH (FORMAT csv, HEADER)

INSERT INTO trade.snapshot_coverage (covered_from, covered_to, data_as_of)
VALUES ('2026-11-01', '2026-11-02', '2026-11-03T08:30:00+08:00');

GRANT USAGE ON SCHEMA trade TO retail_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA trade TO retail_reader;
