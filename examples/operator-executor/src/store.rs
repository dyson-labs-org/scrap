use crate::{ApiError, ApiResult};
use axum::http::StatusCode;
use rusqlite::Connection;
use std::{
    path::Path,
    sync::{Mutex, MutexGuard},
    time::Duration,
};

pub struct Store(Mutex<Connection>);
impl Store {
    pub fn open(path: &Path) -> anyhow::Result<Self> {
        if !path.exists() {
            crate::config::write_private(path, b"")?;
        }
        let conn = Connection::open(path)?;
        conn.busy_timeout(Duration::from_secs(5))?;
        conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS access_tokens (digest TEXT PRIMARY KEY, client TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS tokens (id TEXT PRIMARY KEY, client TEXT NOT NULL, request_hash TEXT NOT NULL, idem TEXT,
                expires INTEGER NOT NULL, response TEXT NOT NULL, UNIQUE(client, idem));
            CREATE TABLE IF NOT EXISTS approvals (request_hash TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL, result TEXT);")?;
        Ok(Self(Mutex::new(conn)))
    }
    pub fn connection(&self) -> ApiResult<MutexGuard<'_, Connection>> {
        self.0
            .lock()
            .map_err(|_| ApiError(StatusCode::INTERNAL_SERVER_ERROR, "storage_unavailable"))
    }
}
