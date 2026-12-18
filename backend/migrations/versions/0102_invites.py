"""Single-use invitations and restricted member administration."""

from alembic import op

revision = "0102"
down_revision = "0101"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE invitations (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            issuer_id uuid NOT NULL REFERENCES accounts(id),
            token_digest text NOT NULL UNIQUE,
            issued_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL CHECK (expires_at > issued_at),
            used_at timestamptz,
            revoked_at timestamptz,
            PRIMARY KEY (reader_id, id),
            CHECK (used_at IS NULL OR revoked_at IS NULL)
        );
        CREATE UNIQUE INDEX pending_invitation ON invitations (reader_id)
            WHERE used_at IS NULL AND revoked_at IS NULL;
        ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE invitations FORCE ROW LEVEL SECURITY;
        CREATE POLICY maintenance ON invitations TO afterread_migrate USING (true);
        -- No direct app grants. Only the directory and fixed operations below
        -- may cross reader boundaries. None returns a credential or device.
        CREATE FUNCTION member_directory()
        RETURNS TABLE (account_id uuid, login_name text, status text, role text,
                       invitation_id uuid, invitation_expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT a.id, a.login_name, a.status, a.role, i.id, i.expires_at
            FROM accounts a LEFT JOIN invitations i ON i.reader_id = a.id
                AND a.status = 'invited' AND i.used_at IS NULL AND i.revoked_at IS NULL
                AND i.expires_at > statement_timestamp()
            WHERE EXISTS (SELECT FROM accounts WHERE id = current_reader() AND role = 'admin')
        $$;

        CREATE FUNCTION lock_admin() RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid;
            deadline timestamptz;
        BEGIN
            IF NOT EXISTS (SELECT FROM accounts WHERE id = current_reader() AND role = 'admin')
            THEN RETURN NULL; END IF;
            -- Serialize member writes before taking any actor or target row
            -- locks, including two administrators trying to disable each other.
            PERFORM pg_advisory_xact_lock(102, 1);
            SELECT id INTO actor FROM accounts
                WHERE id = current_reader() AND role = 'admin' AND status = 'active' FOR UPDATE;
            SELECT expires_at INTO deadline FROM login_sessions WHERE reader_id = actor
                AND token_digest = current_setting('afterread.session_digest', true) FOR UPDATE;
            IF NOT FOUND OR deadline <= clock_timestamp() OR actor IS DISTINCT FROM current_reader()
            THEN RETURN NULL; END IF;
            RETURN actor;
        END $$;

        CREATE FUNCTION issue_invitation(name text, token text)
        RETURNS TABLE (invitation_id uuid, account_id uuid, expires_at timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid := lock_admin();
            target uuid;
        BEGIN
            IF actor IS NULL THEN RETURN; END IF;
            INSERT INTO accounts (id, login_name, display_name, role, status, auth_epoch,
                                  projection_seq, timezone)
                VALUES (gen_random_uuid(), name, name, 'reader', 'invited', 0, 0, 'UTC')
                ON CONFLICT (login_name) DO NOTHING;
            SELECT id INTO target FROM accounts
                WHERE login_name = name AND status = 'invited' FOR UPDATE;
            IF NOT FOUND THEN RETURN; END IF;
            UPDATE invitations SET revoked_at = clock_timestamp()
                WHERE reader_id = target AND used_at IS NULL AND revoked_at IS NULL
                    AND invitations.expires_at <= clock_timestamp();
            IF EXISTS (SELECT FROM invitations WHERE reader_id = target
                       AND used_at IS NULL AND revoked_at IS NULL) THEN RETURN; END IF;
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (actor, target, 'inviteMember', 'success');
            RETURN QUERY
                INSERT INTO invitations (reader_id, issuer_id, token_digest, expires_at)
                    VALUES (target, actor, token, clock_timestamp() + interval '24 hours')
                    RETURNING id, reader_id, invitations.expires_at;
        END $$;

        CREATE FUNCTION revoke_invitation(target uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid := lock_admin();
            subject uuid;
        BEGIN
            IF actor IS NULL THEN RETURN false; END IF;
            UPDATE invitations SET revoked_at = clock_timestamp()
                WHERE id = target AND used_at IS NULL AND revoked_at IS NULL
                RETURNING reader_id INTO subject;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (actor, subject, 'revokeInvitation', 'success');
            RETURN true;
        END $$;

        CREATE FUNCTION limit_activation(anon text, source text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            n int;
        BEGIN
            IF NOT anonymous_session(anon, false) THEN RETURN NULL; END IF;
            DELETE FROM login_limits WHERE expires_at <= now();
            INSERT INTO login_limits VALUES
                (sha256(convert_to('activation-host:' || source, 'UTF8')), 1, now() + interval '1 minute')
                ON CONFLICT (bucket) DO UPDATE SET attempts = login_limits.attempts + 1
                RETURNING attempts INTO n;
            IF n > 30 THEN RETURN false; END IF;
            INSERT INTO login_limits VALUES
                (sha256(convert_to('activation-session:' || anon, 'UTF8')), 1, now() + interval '1 minute')
                ON CONFLICT (bucket) DO UPDATE SET attempts = login_limits.attempts + 1
                RETURNING attempts INTO n;
            RETURN n <= 5;
        END $$;

        CREATE FUNCTION activate_member(anon text, token text, password_value text,
                                        recovery_value text, display text, zone text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            target uuid;
        BEGIN
            -- Recheck all state after waiting for the account, invitation and
            -- anonymous session. The transaction may have begun before expiry.
            SELECT a.id INTO target FROM accounts a JOIN invitations i ON a.id = i.reader_id
                WHERE i.token_digest = token AND a.status = 'invited' FOR UPDATE OF a;
            PERFORM FROM invitations WHERE reader_id = target AND token_digest = token FOR UPDATE;
            PERFORM FROM anonymous_sessions WHERE digest = anon FOR SHARE;
            IF NOT EXISTS (SELECT FROM anonymous_sessions WHERE digest = anon
                           AND expires_at > clock_timestamp()) THEN RETURN false; END IF;
            UPDATE invitations SET used_at = clock_timestamp()
                WHERE reader_id = target AND token_digest = token AND used_at IS NULL
                    AND revoked_at IS NULL AND expires_at > clock_timestamp();
            IF NOT FOUND THEN
                INSERT INTO audit_events (operation, outcome) VALUES ('activateAccount', 'denied');
                RETURN false;
            END IF;
            UPDATE accounts SET password_hash = password_value, recovery_hash = recovery_value,
                display_name = display, timezone = zone, status = 'active', auth_epoch = auth_epoch + 1
                WHERE id = target;
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (target, target, 'activateAccount', 'success');
            RETURN true;
        END $$;

        CREATE FUNCTION manage_member(target uuid, action text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid := lock_admin();
            result text;
        BEGIN
            IF actor IS NULL THEN RETURN NULL; END IF;
            UPDATE accounts SET
                status = CASE action WHEN 'disable' THEN 'disabled'
                                     WHEN 'enable' THEN 'active' ELSE status END,
                disabled_at = CASE action WHEN 'disable' THEN clock_timestamp()
                                          WHEN 'enable' THEN NULL ELSE disabled_at END,
                auth_epoch = auth_epoch + CASE action WHEN 'enable' THEN 0 ELSE 1 END
            WHERE id = target AND (
                (action = 'enable' AND status = 'disabled')
                OR (action = 'revoke_sessions' AND status = 'active')
                OR (action = 'disable' AND status = 'active' AND
                    (role <> 'admin' OR EXISTS (
                        SELECT FROM accounts a WHERE a.id <> target
                            AND a.role = 'admin' AND a.status = 'active'
                    )))
            ) RETURNING status INTO result;
            IF NOT FOUND THEN RETURN NULL; END IF;
            IF action <> 'enable' THEN
                UPDATE login_sessions SET revoked_at = clock_timestamp()
                    WHERE reader_id = target AND revoked_at IS NULL;
            END IF;
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (actor, target, action, 'success');
            RETURN result;
        END $$;
    """)
    for signature in (
        "member_directory()", "lock_admin()", "issue_invitation(text,text)",
        "revoke_invitation(uuid)", "limit_activation(text,text)",
        "activate_member(text,text,text,text,text,text)", "manage_member(uuid,text)",
    ):
        op.execute(f"""
            REVOKE ALL ON FUNCTION {signature} FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION {signature} TO afterread_app;
        """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION manage_member(uuid,text), activate_member(text,text,text,text,text,text),
            limit_activation(text,text), revoke_invitation(uuid), issue_invitation(text,text),
            member_directory(), lock_admin();
        DROP TABLE invitations;
    """)
