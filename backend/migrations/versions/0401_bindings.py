"""Verified gateway mappings and reader-scoped overrides."""

from alembic import op

revision = "0401"
down_revision = "0303"


def upgrade():
    op.execute("""
        CREATE TABLE model_bindings (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            purpose text NOT NULL CHECK(purpose IN ('chat','vision','embedding','rerank')),
            alias text NOT NULL,
            revision integer NOT NULL CHECK(revision > 0),
            recipient text NOT NULL,
            dimensions integer CHECK(dimensions > 0),
            enabled boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK((purpose='embedding')=(dimensions IS NOT NULL)),
            UNIQUE(purpose,alias,revision), UNIQUE(purpose,id)
        );
        CREATE UNIQUE INDEX enabled_alias ON model_bindings(purpose,alias) WHERE enabled;
        CREATE TABLE model_defaults (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            purpose text NOT NULL UNIQUE,
            binding_id uuid NOT NULL,
            FOREIGN KEY(purpose,binding_id) REFERENCES model_bindings(purpose,id)
        );
        CREATE TABLE model_preferences (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            purpose text NOT NULL,
            binding_id uuid NOT NULL,
            PRIMARY KEY(reader_id,purpose),
            FOREIGN KEY(purpose,binding_id) REFERENCES model_bindings(purpose,id)
        );
        ALTER TABLE model_preferences ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_rows ON model_preferences TO afterread_app
            USING(reader_id=(SELECT current_reader()))
            WITH CHECK(reader_id=(SELECT current_reader()));
        GRANT SELECT,INSERT,UPDATE(binding_id),DELETE ON model_preferences TO afterread_app;
        GRANT SELECT,INSERT,UPDATE(enabled) ON model_bindings TO afterread_app;
        GRANT SELECT,INSERT,UPDATE(binding_id) ON model_defaults TO afterread_app;
    """)
    for table in ("model_bindings", "model_defaults"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY authenticated ON {table} FOR SELECT TO afterread_app
                USING((SELECT current_reader()) IS NOT NULL);
            CREATE POLICY admins ON {table} TO afterread_app
                USING(EXISTS(SELECT FROM accounts WHERE id=current_reader() AND role='admin'));
        """)


def downgrade():
    op.execute("DROP TABLE model_preferences,model_defaults,model_bindings")
