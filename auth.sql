CREATE TABLE admin_auth (
 id integer PRIMARY KEY CHECK (id=1),
 revision bigint NOT NULL DEFAULT 1,
 password_hash text
);
INSERT INTO admin_auth(id) VALUES (1);
CREATE TABLE used_recovery_codes (digest text PRIMARY KEY);
CREATE TABLE auth_attempts (
 bucket text PRIMARY KEY, window_start bigint NOT NULL, attempts integer NOT NULL
);
