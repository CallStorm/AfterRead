"""Public editions and private books, runs and footprints."""

from alembic import op

revision = "0202"
down_revision = "0201"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE catalog_books (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            title text NOT NULL,
            authors jsonb NOT NULL CHECK (jsonb_typeof(authors) = 'array'),
            catalog_key text UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE editions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            book_id uuid NOT NULL REFERENCES catalog_books(id),
            isbn13 text UNIQUE,
            publisher text,
            published_year integer CHECK (published_year > 0),
            page_count integer CHECK (page_count > 0),
            UNIQUE (book_id, id)
        );
        CREATE TABLE library_books (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            book_id uuid REFERENCES catalog_books(id),
            title text NOT NULL CHECK (btrim(title) <> ''),
            authors jsonb CHECK (jsonb_typeof(authors) = 'array'),
            cover_id uuid,
            wanted_at timestamptz,
            reading_goal text,
            created_at timestamptz NOT NULL DEFAULT now(),
            archived_at timestamptz,
            deleted_at timestamptz,
            revision uuid NOT NULL DEFAULT gen_random_uuid(),
            PRIMARY KEY (reader_id, id),
            FOREIGN KEY (reader_id, cover_id) REFERENCES assets(reader_id, id)
        );
        CREATE INDEX library_wanted ON library_books(reader_id, wanted_at);
        CREATE INDEX library_created ON library_books(reader_id, created_at, id);
        CREATE INDEX library_cover ON library_books(reader_id, cover_id);
        CREATE UNIQUE INDEX library_work ON library_books(reader_id, book_id)
            WHERE deleted_at IS NULL AND book_id IS NOT NULL;

        CREATE TABLE reading_runs (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            library_book_id uuid NOT NULL,
            edition_id uuid REFERENCES editions(id),
            edition_label text,
            run_no integer NOT NULL CHECK (run_no > 0),
            state text NOT NULL CHECK (state IN ('reading','paused','finished','stopped')),
            goal text,
            preferences jsonb,
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            ended_at timestamptz CHECK (ended_at >= started_at),
            deleted_at timestamptz,
            revision uuid NOT NULL DEFAULT gen_random_uuid(),
            PRIMARY KEY (reader_id, id),
            FOREIGN KEY (reader_id, library_book_id) REFERENCES library_books(reader_id, id),
            UNIQUE (reader_id, library_book_id, run_no),
            CHECK ((state IN ('finished','stopped')) = (ended_at IS NOT NULL))
        );
        CREATE INDEX runs_state ON reading_runs(reader_id, state, started_at);
        CREATE UNIQUE INDEX runs_active ON reading_runs(reader_id, library_book_id)
            WHERE deleted_at IS NULL AND state = 'reading';

        CREATE TABLE reading_sessions (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            run_id uuid NOT NULL,
            occurred_at timestamptz NOT NULL,
            offset_seconds integer NOT NULL CHECK (abs(offset_seconds) < 86400),
            local_day date NOT NULL,
            minutes integer CHECK (minutes >= 0),
            location jsonb,
            progress_pct numeric CHECK (progress_pct BETWEEN 0 AND 100),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (reader_id, id),
            UNIQUE (reader_id, run_id, id),
            FOREIGN KEY (reader_id, run_id) REFERENCES reading_runs(reader_id, id)
        );
        CREATE INDEX sessions_run ON reading_sessions(reader_id, run_id, occurred_at, id);
        CREATE INDEX sessions_day ON reading_sessions(reader_id, local_day);

        GRANT SELECT ON catalog_books, editions TO afterread_app;
        GRANT SELECT, INSERT ON reading_sessions, reading_runs, library_books TO afterread_app;
        GRANT UPDATE (book_id,title,authors,cover_id,wanted_at,reading_goal,archived_at,
            deleted_at,revision) ON library_books TO afterread_app;
        GRANT UPDATE (state,ended_at,deleted_at,revision) ON reading_runs TO afterread_app;
    """)
    for table in ("library_books", "reading_runs", "reading_sessions"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING (reader_id = (SELECT current_reader()))
                WITH CHECK (reader_id = (SELECT current_reader()));
        """)


def downgrade() -> None:
    op.execute("DROP TABLE reading_sessions, reading_runs, library_books, editions, catalog_books")
