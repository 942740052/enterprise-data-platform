CREATE TABLE intake_file (
    job_id bigint PRIMARY KEY REFERENCES intake_job(id),
    label text NOT NULL,
    sha256 text NOT NULL,
    content bytea CHECK (octet_length(content) <= 8388608)
);
CREATE VIEW pending_upload AS
SELECT f.job_id, f.content FROM intake_file f JOIN intake_job j ON j.id=f.job_id
WHERE j.status='QUEUED' AND f.content IS NOT NULL;
GRANT SELECT ON pending_upload TO release_worker;
CREATE FUNCTION expire_uploaded_content() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE intake_file SET content=NULL WHERE job_id=NEW.id;
    RETURN NEW;
END
$$;
CREATE TRIGGER forget_input AFTER UPDATE OF status ON intake_job
FOR EACH ROW WHEN (NEW.status IN ('SUCCEEDED','FAILED') AND NEW.source_table='upload')
EXECUTE FUNCTION expire_uploaded_content();
