-- SQLite, PostgreSQL, MySQL and MariaDB. Use transactional tables (InnoDB on MySQL/MariaDB).
-- Include in the host's migrations. Neither table stores event bodies or keys from the keystore.
CREATE TABLE IF NOT EXISTS connect_sync_receipt (
    event_key CHAR(64) PRIMARY KEY,
    subject_key CHAR(64) NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    outcome VARCHAR(16) NOT NULL,
    received_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS connect_sync_cursor (
    subject_key CHAR(64) PRIMARY KEY,
    revision BIGINT NOT NULL,
    payload_hash CHAR(64) NOT NULL
);
