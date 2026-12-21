"""Versioned reader decisions and book suggestions."""

from alembic import op

revision = "0501"
down_revision = "0404"
TARGETS = "asset_id,note_version_id,card_version_id,attempt_id,event_id,message_id,ocr_version_id"


def upgrade():
    op.execute(f"""
    CREATE TABLE profile_items(
        reader_id uuid REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        disabled boolean NOT NULL DEFAULT false, deleted_at timestamptz,
        PRIMARY KEY(reader_id,id)
    );
    CREATE TABLE profile_versions(
        reader_id uuid, id uuid DEFAULT gen_random_uuid(), item_id uuid NOT NULL,
        version_no integer NOT NULL CHECK(version_no>0), content jsonb,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,item_id,version_no),
        FOREIGN KEY(reader_id,item_id) REFERENCES profile_items(reader_id,id)
    );
    ALTER TABLE sources ADD COLUMN profile_version_id uuid, ADD UNIQUE(reader_id,profile_version_id),
        ADD FOREIGN KEY(reader_id,profile_version_id) REFERENCES profile_versions(reader_id,id),
        DROP CONSTRAINT sources_one_target, ADD CONSTRAINT sources_one_target
        CHECK(num_nonnulls({TARGETS},profile_version_id)=1);
    CREATE TABLE recommendations(
        reader_id uuid, id uuid DEFAULT gen_random_uuid(), ai_run_id uuid NOT NULL,
        rank integer NOT NULL CHECK(rank>0), title text NOT NULL, reason text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), ignored boolean NOT NULL DEFAULT false, book_id uuid,
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,ai_run_id,rank),
        FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id),
        FOREIGN KEY(reader_id,book_id) REFERENCES library_books(reader_id,id),
        CHECK(NOT ignored OR book_id IS NULL)
    );
    GRANT UPDATE(disabled,deleted_at) ON profile_items TO afterread_app;
    GRANT UPDATE(content) ON profile_versions TO afterread_app;
    GRANT UPDATE(ignored,book_id),DELETE ON recommendations TO afterread_app;
    """)
    for table in ("profile_items", "profile_versions", "recommendations"):
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_rows ON {table} TO afterread_app
          USING(reader_id=(SELECT current_reader())) WITH CHECK(reader_id=(SELECT current_reader()));
        GRANT SELECT,INSERT ON {table} TO afterread_app;
        """)


def downgrade():
    op.execute(f"""
    ALTER TABLE sources DROP CONSTRAINT sources_one_target,DROP COLUMN profile_version_id,
        ADD CONSTRAINT sources_one_target CHECK(num_nonnulls({TARGETS})=1);
    DROP TABLE recommendations,profile_versions,profile_items;
    """)
