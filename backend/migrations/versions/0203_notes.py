"""Versioned notes with immutable source targets."""

from alembic import op

revision = "0203"
down_revision = "0202"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE notes (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            run_id uuid NOT NULL,
            session_id uuid,
            kind text NOT NULL CHECK(kind IN ('initial','thought','excerpt','question','image')),
            think_later boolean NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            PRIMARY KEY(reader_id,id),
            FOREIGN KEY(reader_id,run_id) REFERENCES reading_runs(reader_id,id),
            FOREIGN KEY(reader_id,run_id,session_id) REFERENCES reading_sessions(reader_id,run_id,id)
        );
        CREATE INDEX notes_run ON notes(reader_id,run_id,created_at,id);
        CREATE TABLE note_versions (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            note_id uuid NOT NULL,
            version_no integer NOT NULL CHECK(version_no>0),
            doc jsonb,
            plain_text text,
            location jsonb,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            purged_at timestamptz,
            PRIMARY KEY(reader_id,id),
            UNIQUE(reader_id,note_id,version_no),
            FOREIGN KEY(reader_id,note_id) REFERENCES notes(reader_id,id)
        );
        ALTER TABLE sources ADD COLUMN note_version_id uuid,
            ADD FOREIGN KEY(reader_id,note_version_id) REFERENCES note_versions(reader_id,id),
            ADD UNIQUE(reader_id,note_version_id),
            DROP CONSTRAINT sources_one_target,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id)=1);
        CREATE UNIQUE INDEX attachment_order ON source_links(reader_id,derived_id,position)
            WHERE relation='attachment';
        GRANT SELECT, INSERT, UPDATE(think_later,deleted_at) ON notes TO afterread_app;
        GRANT SELECT, INSERT ON note_versions TO afterread_app;
        GRANT UPDATE(searchable,cross_book) ON sources TO afterread_app;
    """)
    for table in ("notes", "note_versions"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING(reader_id=(SELECT current_reader()))
                WITH CHECK(reader_id=(SELECT current_reader()));
        """)


def downgrade() -> None:
    op.execute("""
        REVOKE UPDATE(searchable,cross_book) ON sources FROM afterread_app;
        DROP INDEX attachment_order;
        DELETE FROM source_links l USING sources s WHERE l.reader_id=s.reader_id
            AND s.id IN (l.derived_id,l.basis_id) AND s.note_version_id IS NOT NULL;
        DELETE FROM sources WHERE note_version_id IS NOT NULL;
        ALTER TABLE sources DROP CONSTRAINT sources_one_target, DROP COLUMN note_version_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id)=1);
        DROP TABLE note_versions, notes;
    """)
