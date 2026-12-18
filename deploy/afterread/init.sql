\getenv migrate_password AFTERREAD_DEV_MIGRATE_PASSWORD
\getenv app_password AFTERREAD_DEV_APP_PASSWORD

CREATE ROLE afterread_migrate LOGIN PASSWORD :'migrate_password';
CREATE ROLE afterread_app LOGIN PASSWORD :'app_password';

GRANT CREATE ON SCHEMA public TO afterread_migrate;
CREATE SCHEMA oban AUTHORIZATION afterread_migrate;
GRANT USAGE ON SCHEMA oban TO afterread_app;
