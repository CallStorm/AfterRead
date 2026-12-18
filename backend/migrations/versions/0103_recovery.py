"""Single-use recovery and reauthenticated credential updates."""

from alembic import op

revision = "0103"
down_revision = "0102"


def upgrade() -> None:
    op.execute("""
        -- Return salts only. A missing or disabled account takes the same
        -- candidate hashing path as a wrong or already consumed code.
        CREATE FUNCTION recovery_salts(name text, anon text)
        RETURNS TABLE (code_salt text, password_salt text)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT coalesce(split_part(recovery_hash, '$', 5), encode(uuid_send(gen_random_uuid()), 'base64')),
                   coalesce(split_part(password_hash, '$', 5), encode(uuid_send(gen_random_uuid()), 'base64'))
            FROM (SELECT 1) AS seed LEFT JOIN accounts
                ON login_name = name AND status = 'active'
            WHERE anonymous_session(anon, false)
        $$;

        CREATE FUNCTION reauth_salt() RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid := current_reader();
            n int;
        BEGIN
            IF actor IS NULL THEN RETURN NULL; END IF;
            DELETE FROM login_limits WHERE expires_at <= now();
            INSERT INTO login_limits VALUES
                (sha256(uuid_send(actor) || decode('00', 'hex')), 1, now() + interval '1 minute')
                ON CONFLICT (bucket) DO UPDATE SET attempts = login_limits.attempts + 1
                RETURNING attempts INTO n;
            IF n > 5 THEN RETURN NULL; END IF;
            RETURN (SELECT split_part(password_hash, '$', 5) FROM accounts WHERE id = actor);
        END $$;

        -- Only the two guarded entry points below can invoke this write.
        -- Replacing the hash consumes the previous code in the same update.
        CREATE FUNCTION replace_credentials(actor uuid, password_value text, code_value text,
                                            action text) RETURNS bigint
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            new_epoch bigint;
        BEGIN
            UPDATE accounts SET password_hash = coalesce(password_value, password_hash),
                recovery_hash = coalesce(code_value, recovery_hash),
                auth_epoch = auth_epoch + CASE WHEN password_value IS NULL THEN 0 ELSE 1 END
            WHERE id = actor RETURNING auth_epoch INTO new_epoch;
            IF password_value IS NOT NULL THEN
                UPDATE login_sessions SET revoked_at = clock_timestamp()
                    WHERE reader_id = actor AND revoked_at IS NULL;
            END IF;
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                VALUES (actor, actor, action, 'success');
            RETURN new_epoch;
        END $$;
        REVOKE ALL ON FUNCTION replace_credentials(uuid,text,text,text) FROM PUBLIC, afterread_app;

        CREATE FUNCTION recover_account(name text, anon text, candidate text,
                                        password_candidate text, password_value text, code_value text)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor uuid;
        BEGIN
            SELECT id INTO actor FROM accounts
                WHERE login_name = name AND status = 'active' AND recovery_hash = candidate
                    AND split_part(password_hash, '$', 5) = split_part(password_candidate, '$', 5)
                    AND password_hash <> password_candidate FOR UPDATE;
            PERFORM FROM anonymous_sessions WHERE digest = anon FOR SHARE;
            IF NOT FOUND OR NOT EXISTS (SELECT FROM anonymous_sessions WHERE digest = anon
                                        AND expires_at > clock_timestamp()) THEN RETURN NULL; END IF;
            IF actor IS NULL OR password_value IS NULL OR code_value IS NULL
               OR code_value = candidate THEN
                INSERT INTO audit_events (operation, outcome) VALUES ('recoverAccount', 'denied');
                RETURN false;
            END IF;
            PERFORM replace_credentials(actor, password_value, code_value, 'recoverAccount');
            RETURN true;
        END $$;

        CREATE FUNCTION change_credential(candidate text, password_value text, code_value text)
        RETURNS TABLE (verified boolean, epoch bigint)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            actor accounts%ROWTYPE;
            device login_sessions%ROWTYPE;
            action text := CASE WHEN password_value IS NULL THEN 'rotateRecoveryCode'
                                ELSE 'changePassword' END;
        BEGIN
            -- Account before session, as for disable/revoke. A concurrent
            -- logout or password change can invalidate the earlier binding.
            SELECT * INTO actor FROM accounts WHERE id = current_reader()
                AND status = 'active' FOR UPDATE;
            SELECT * INTO device FROM login_sessions WHERE reader_id = actor.id
                AND token_digest = current_setting('afterread.session_digest', true) FOR UPDATE;
            IF NOT FOUND OR device.expires_at <= clock_timestamp() OR device.revoked_at IS NOT NULL
               OR device.auth_epoch <> actor.auth_epoch THEN RETURN; END IF;
            IF actor.password_hash IS DISTINCT FROM candidate
               OR (password_value IS NULL) = (code_value IS NULL) THEN
                INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
                    VALUES (actor.id, actor.id, action, 'denied');
                RETURN QUERY SELECT false, NULL::bigint;
                RETURN;
            END IF;
            DELETE FROM login_limits WHERE bucket = sha256(uuid_send(actor.id) || decode('00', 'hex'));
            RETURN QUERY SELECT true, replace_credentials(actor.id, password_value, code_value, action);
        END $$;
    """)
    for signature in (
        "recovery_salts(text,text)", "reauth_salt()", "recover_account(text,text,text,text,text,text)",
        "change_credential(text,text,text)",
    ):
        op.execute(f"""
            REVOKE ALL ON FUNCTION {signature} FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION {signature} TO afterread_app;
        """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION change_credential(text,text,text), recover_account(text,text,text,text,text,text),
            replace_credentials(uuid,text,text,text), reauth_salt(), recovery_salts(text,text);
    """)
