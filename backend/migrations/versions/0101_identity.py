"""Accounts, opaque sessions and reader-scoped writes."""

from alembic import op

revision = "0101"
down_revision = "0000"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE accounts (
            id uuid PRIMARY KEY,
            login_name text NOT NULL UNIQUE,
            display_name text NOT NULL,
            role text NOT NULL CHECK (role IN ('admin', 'reader')),
            status text NOT NULL CHECK (status IN ('invited', 'active', 'disabled', 'closed')),
            password_hash text,
            recovery_hash text,
            auth_epoch bigint NOT NULL CHECK (auth_epoch >= 0),
            projection_seq bigint NOT NULL CHECK (projection_seq >= 0),
            timezone text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            disabled_at timestamptz,
            CHECK (status <> 'active' OR (password_hash IS NOT NULL AND recovery_hash IS NOT NULL))
        );
        CREATE TABLE login_sessions (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL,
            token_digest text NOT NULL UNIQUE,
            auth_epoch bigint NOT NULL CHECK (auth_epoch >= 0),
            device_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            seen_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
            revoked_at timestamptz,
            PRIMARY KEY (reader_id, id)
        );
        CREATE INDEX login_expiry ON login_sessions (reader_id, expires_at);
        CREATE TABLE audit_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            actor_id uuid REFERENCES accounts(id),
            subject_id uuid REFERENCES accounts(id),
            operation text NOT NULL,
            outcome text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX audit_subject ON audit_events (subject_id, created_at);
        CREATE TABLE request_keys (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            operation text NOT NULL,
            request_key uuid NOT NULL,
            fingerprint text NOT NULL,
            result_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (reader_id, operation, request_key)
        );

        -- Short-lived anonymous state contains no account or password data.
        CREATE TABLE anonymous_sessions (
            digest text PRIMARY KEY,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX anonymous_expiry ON anonymous_sessions (expires_at);
        CREATE TABLE login_limits (
            bucket bytea PRIMARY KEY,
            attempts int NOT NULL,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX limit_expiry ON login_limits (expires_at);
    """)

    # Only the migration owner can run the trusted, fixed-search-path function bodies.
    for table in ("accounts", "login_sessions", "audit_events", "request_keys",
                  "anonymous_sessions", "login_limits"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY maintenance ON {table} TO afterread_migrate USING (true);
        """)

    op.execute("""
        CREATE FUNCTION anonymous_session(token text, issue boolean) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            IF issue THEN
                DELETE FROM anonymous_sessions WHERE expires_at <= now();
                INSERT INTO anonymous_sessions VALUES (token, now() + interval '30 minutes');
                RETURN true;
            END IF;
            RETURN EXISTS (
                SELECT FROM anonymous_sessions WHERE digest = token AND expires_at > now()
            );
        END $$;

        -- Only a salt crosses the pre-login boundary. Do not return the stored verifier.
        -- Serialize attempts per normalized name, including unknown and disabled names.
        CREATE FUNCTION login_salt(name text, anon text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            n integer;
            salt text;
        BEGIN
            IF NOT anonymous_session(anon, false) THEN RETURN NULL; END IF;
            DELETE FROM login_limits WHERE expires_at <= now();
            INSERT INTO login_limits VALUES
                (sha256(convert_to(name, 'UTF8')), 1, now() + interval '1 minute')
            ON CONFLICT (bucket) DO UPDATE SET attempts = login_limits.attempts + 1
            RETURNING attempts INTO n;
            IF n > 5 THEN
                INSERT INTO audit_events (operation, outcome) VALUES ('login', 'rate_limited');
                RETURN NULL;
            END IF;
            SELECT split_part(password_hash, '$', 5) INTO salt FROM accounts
            WHERE login_name = name AND status = 'active';
            RETURN coalesce(salt, encode(uuid_send(gen_random_uuid()), 'base64'));
        END $$;

        CREATE FUNCTION issue_session(name text, candidate text, anon text,
                                      token text, label text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            account accounts%ROWTYPE;
        BEGIN
            SELECT * INTO account FROM accounts WHERE login_name = name FOR SHARE;
            IF account.status IS DISTINCT FROM 'active' OR account.password_hash <> candidate
               OR candidate IS NULL THEN
                INSERT INTO audit_events (subject_id, operation, outcome)
                    VALUES (account.id, 'login', 'denied');
                RETURN false;
            END IF;
            DELETE FROM anonymous_sessions WHERE digest = anon AND expires_at > now();
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO login_sessions
                (reader_id, id, token_digest, auth_epoch, device_label, seen_at, expires_at)
            VALUES (account.id, gen_random_uuid(), token, account.auth_epoch, label, now(),
                    now() + interval '14 days');
            DELETE FROM login_limits WHERE bucket = sha256(convert_to(name, 'UTF8'));
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (account.id, account.id, 'login', 'success');
            RETURN true;
        END $$;

        -- The application cannot impersonate a reader by setting a UUID. The bearer
        -- digest is not selectable and must identify an actual, unexpired session.
        CREATE FUNCTION session_info()
        RETURNS TABLE (account_id uuid, session_id uuid, active boolean, account_epoch bigint,
                       token_epoch bigint, revoked boolean, seconds_left bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT a.id, s.id, a.status = 'active', a.auth_epoch, s.auth_epoch,
                   s.revoked_at IS NOT NULL,
                   ceil(extract(epoch FROM s.expires_at - statement_timestamp()))::bigint
            FROM login_sessions s JOIN accounts a ON a.id = s.reader_id
            WHERE s.token_digest = nullif(current_setting('afterread.session_digest', true), '')
        $$;

        CREATE FUNCTION current_reader() RETURNS uuid
        LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT account_id FROM session_info()
            WHERE active AND account_epoch = token_epoch AND NOT revoked AND seconds_left > 0
        $$;
    """)
    for signature in ("anonymous_session(text, boolean)", "login_salt(text, text)",
                      "issue_session(text, text, text, text, text)", "session_info()",
                      "current_reader()"):
        op.execute(f"""
            REVOKE ALL ON FUNCTION {signature} FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION {signature} TO afterread_app;
        """)

    op.execute("""
        CREATE POLICY own_account ON accounts FOR SELECT TO afterread_app
            USING (id = (SELECT current_reader()));
        GRANT SELECT (id, display_name, role, timezone, auth_epoch) ON accounts TO afterread_app;
        CREATE POLICY own_devices ON login_sessions FOR SELECT TO afterread_app
            USING (reader_id = (SELECT current_reader()));
        CREATE POLICY update_active ON login_sessions FOR UPDATE TO afterread_app
            USING (reader_id = (SELECT current_reader()) AND revoked_at IS NULL)
            WITH CHECK (reader_id = (SELECT current_reader()));
        GRANT SELECT (id, reader_id, auth_epoch, device_label, seen_at, expires_at,
                      created_at, revoked_at), UPDATE (seen_at, revoked_at)
            ON login_sessions TO afterread_app;
        CREATE POLICY own_requests ON request_keys TO afterread_app
            USING (reader_id = (SELECT current_reader()));
        GRANT SELECT, INSERT, UPDATE (result_id) ON request_keys TO afterread_app;
        CREATE POLICY own_audit ON audit_events FOR INSERT TO afterread_app
            WITH CHECK (actor_id = (SELECT current_reader()) AND actor_id = subject_id);
        GRANT INSERT (actor_id, subject_id, operation, outcome) ON audit_events TO afterread_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE request_keys, audit_events, login_sessions, accounts;
        DROP FUNCTION current_reader(), session_info(), issue_session(text,text,text,text,text),
                      login_salt(text,text), anonymous_session(text,boolean);
        DROP TABLE login_limits, anonymous_sessions;
    """)
