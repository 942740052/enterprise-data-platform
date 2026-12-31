-- Report definitions contain only field selections. Never persist query results.
CREATE TABLE studio_report (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id bigint NOT NULL REFERENCES principal(id),
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    archived boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX unique_active_report ON studio_report(owner_id, name) WHERE NOT archived;
CREATE INDEX report_by_owner ON studio_report(owner_id, updated_at DESC, id DESC) WHERE NOT archived;
CREATE INDEX intake_success_by_id ON intake_job(id DESC) WHERE status='SUCCEEDED';

CREATE TABLE studio_report_change (
    report_id bigint NOT NULL REFERENCES studio_report(id),
    revision bigint NOT NULL,
    actor_id bigint NOT NULL REFERENCES principal(id),
    name text NOT NULL,
    definition jsonb NOT NULL,
    archived boolean NOT NULL,
    changed_at timestamptz NOT NULL,
    PRIMARY KEY (report_id, revision)
);

-- Only the owner can write a definition or archive it.
CREATE FUNCTION track_studio_report() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO studio_report_change(report_id, revision, actor_id, name, definition, archived, changed_at)
    VALUES (NEW.id, NEW.revision, NEW.owner_id, NEW.name, NEW.definition, NEW.archived, NEW.updated_at);
    RETURN NEW;
END
$$;
CREATE TRIGGER studio_report_revision AFTER INSERT OR UPDATE ON studio_report
    FOR EACH ROW EXECUTE FUNCTION track_studio_report();
