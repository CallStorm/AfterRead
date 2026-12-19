"""Private, immutable image reservations and their sources."""

from alembic import op

revision = "0201"
down_revision = "0103"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE assets (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            parent_id uuid,
            kind text NOT NULL CHECK (kind IN ('page','cover','thumbnail')),
            object_key text NOT NULL UNIQUE,
            media_type text NOT NULL CHECK (media_type IN ('image/png','image/jpeg','image/webp')),
            byte_size bigint NOT NULL CHECK (byte_size > 0),
            sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
            state text NOT NULL CHECK (state IN ('pending','ready','failed','deleted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            PRIMARY KEY (reader_id, id),
            FOREIGN KEY (reader_id, parent_id) REFERENCES assets(reader_id, id),
            CHECK ((kind = 'thumbnail') = (parent_id IS NOT NULL)),
            CHECK ((state = 'deleted') = (deleted_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX asset_thumbnail ON assets(reader_id, parent_id);
        CREATE INDEX asset_state ON assets(reader_id, state, created_at);

        CREATE TABLE sources (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            asset_id uuid,
            searchable boolean NOT NULL DEFAULT false,
            cross_book boolean NOT NULL DEFAULT false,
            auth_epoch bigint NOT NULL DEFAULT 0 CHECK (auth_epoch >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            invalidated_at timestamptz,
            deleted_at timestamptz,
            PRIMARY KEY (reader_id, id),
            FOREIGN KEY (reader_id, asset_id) REFERENCES assets(reader_id, id),
            UNIQUE (reader_id, asset_id),
            CONSTRAINT sources_one_target CHECK (num_nonnulls(asset_id) = 1)
        );

        CREATE TABLE source_links (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            derived_id uuid NOT NULL,
            basis_id uuid NOT NULL,
            relation text NOT NULL CHECK (relation IN
                ('basis','attachment','citation','related','summary','comparison')),
            position integer NOT NULL CHECK (position >= 0),
            locator jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (reader_id, derived_id, basis_id, relation),
            FOREIGN KEY (reader_id, derived_id) REFERENCES sources(reader_id, id),
            FOREIGN KEY (reader_id, basis_id) REFERENCES sources(reader_id, id),
            CHECK (derived_id <> basis_id)
        );
        CREATE INDEX source_dependents ON source_links(reader_id, basis_id, derived_id);

        GRANT SELECT, INSERT, UPDATE (state, deleted_at) ON assets TO afterread_app;
        GRANT SELECT, INSERT, UPDATE (invalidated_at, deleted_at, auth_epoch)
            ON sources TO afterread_app;
        GRANT SELECT, INSERT ON source_links TO afterread_app;
    """)
    for table in ("assets", "sources", "source_links"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING (reader_id = (SELECT current_reader()))
                WITH CHECK (reader_id = (SELECT current_reader()));
        """)


def downgrade() -> None:
    op.execute("DROP TABLE source_links, sources, assets")
