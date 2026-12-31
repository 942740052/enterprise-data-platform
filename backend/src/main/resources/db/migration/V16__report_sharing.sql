-- One audit row per grant. Closing it preserves both reasons and never restores access.
CREATE TABLE studio_report_share (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL,
    revision bigint NOT NULL,
    owner_id bigint NOT NULL REFERENCES principal(id),
    target_id bigint NOT NULL REFERENCES principal(id),
    shared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
    closed_at timestamptz,
    close_reason text CHECK (length(btrim(close_reason)) BETWEEN 1 AND 500),
    CHECK ((closed_at IS NULL) = (close_reason IS NULL)),
    CHECK (owner_id <> target_id),
    FOREIGN KEY (report_id, revision) REFERENCES studio_report_change(report_id, revision)
);
CREATE UNIQUE INDEX report_share_active ON studio_report_share(report_id, target_id) WHERE closed_at IS NULL;
CREATE INDEX report_share_received ON studio_report_share(target_id, shared_at DESC) WHERE closed_at IS NULL;
CREATE INDEX report_share_given ON studio_report_share(owner_id) WHERE closed_at IS NULL;

CREATE FUNCTION expire_report_shares() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'studio_report' THEN
        UPDATE studio_report_share SET closed_at=clock_timestamp(), close_reason='REPORT_CHANGED'
        WHERE report_id=OLD.id AND closed_at IS NULL;
    ELSIF EXISTS (SELECT 1 FROM workspace WHERE id=OLD.workspace_id AND slug='retail') THEN
        IF TG_TABLE_NAME='workspace_member' THEN
            UPDATE studio_report_share SET closed_at=clock_timestamp(), close_reason='MEMBERSHIP_REVOKED'
            WHERE target_id=OLD.principal_id AND closed_at IS NULL;
        ELSE
            UPDATE studio_report_share SET closed_at=clock_timestamp(), close_reason='OWNER_ACCESS_REVOKED'
            WHERE owner_id=OLD.principal_id AND closed_at IS NULL;
        END IF;
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER expire_on_report_change AFTER UPDATE ON studio_report
    FOR EACH ROW EXECUTE FUNCTION expire_report_shares();
CREATE TRIGGER expire_on_recipient_removal AFTER DELETE ON workspace_member
    FOR EACH ROW EXECUTE FUNCTION expire_report_shares();
CREATE TRIGGER expire_on_admin_removal AFTER DELETE ON access_admin
    FOR EACH ROW EXECUTE FUNCTION expire_report_shares();
CREATE TRIGGER expire_on_release_removal AFTER DELETE ON release_operator
    FOR EACH ROW EXECUTE FUNCTION expire_report_shares();

-- Require both parties to remain eligible, even if a role change bypassed normal workflows.
CREATE VIEW received_report AS
SELECT s.id AS grant_id, s.shared_at, r.id, r.name, r.revision, r.updated_at, r.definition,
       coalesce(owner.display_name, owner.subject) AS owner, target.issuer, target.subject
FROM studio_report_share s
JOIN studio_report r ON r.id=s.report_id AND r.owner_id=s.owner_id AND r.revision=s.revision
JOIN intake_operators op ON op.actor=r.owner_id
JOIN principal owner ON owner.id=r.owner_id
JOIN principal target ON target.id=s.target_id AND target.issuer=owner.issuer
JOIN workspace_member member ON member.principal_id=target.id
JOIN workspace w ON w.id=member.workspace_id AND w.slug='retail'
WHERE s.closed_at IS NULL AND NOT r.archived AND r.definition->>'followLatest'='false';
