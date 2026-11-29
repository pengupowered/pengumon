-- The schema of a database written by Pengumon 0.25.2 (schema version 17), the oldest supported release
-- (scripts/oldest-supported-release): what that release's own migrations created on an empty database, copied from
-- sqlite_master. tests/test_migration_frozen.py builds a database from it and upgrades it with this build's migrations.
-- Edit nothing here; when the oldest supported release moves up, replace the file with the schema of that release.
-- (user_version 17)

CREATE TABLE custom_targets (
    id TEXT PRIMARY KEY,
    config TEXT NOT NULL,
    created REAL NOT NULL
);

CREATE TABLE device_samples (
    device_id TEXT NOT NULL,
    ts REAL NOT NULL,
    status TEXT NOT NULL,
    error_kind TEXT,
    error_message TEXT,
    wan_rx_bytes INTEGER,
    wan_tx_bytes INTEGER,
    wan_rx_mbps REAL,
    wan_tx_mbps REAL,
    cpu_pct REAL,
    mem_pct REAL,
    client_count INTEGER,
    model TEXT, clients_online INTEGER, clients_wired INTEGER, clients_wifi_2g INTEGER, clients_wifi_5g INTEGER, clients_wifi_other INTEGER,
    PRIMARY KEY (device_id, ts)
) WITHOUT ROWID;

CREATE TABLE incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_time REAL NOT NULL,
    end_time REAL,
    duration_seconds REAL,
    cause_code TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    severity TEXT NOT NULL,
    affected_targets TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0
, path_trace TEXT, load_pct REAL, expected INTEGER DEFAULT 0, kind TEXT, loss_start REAL, loss_seconds REAL);

CREATE TABLE line_samples (
    device_id TEXT NOT NULL,
    ts REAL NOT NULL,
    technology TEXT NOT NULL,
    status TEXT NOT NULL,
    error_kind TEXT,
    error_message TEXT,
    errors_total INTEGER,
    errors_recent INTEGER,
    summary TEXT,
    detail TEXT
);

CREATE TABLE mesh_samples (
    device_id TEXT NOT NULL,
    ts REAL NOT NULL,
    node_id TEXT NOT NULL,
    clients INTEGER NOT NULL,
    PRIMARY KEY (device_id, ts, node_id)
) WITHOUT ROWID;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE path_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    old TEXT,
    new TEXT,
    revision INTEGER NOT NULL
);

CREATE TABLE path_targets (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    config TEXT NOT NULL,
    deleted_at REAL,
    updated REAL NOT NULL
);

CREATE TABLE path_versions (
    revision INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL,
    hop_count INTEGER NOT NULL,
    summary TEXT NOT NULL,
    hops TEXT NOT NULL
);

CREATE TABLE rollup_1m (
    minute INTEGER NOT NULL,
    target INTEGER NOT NULL,
    n INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    lat_sum REAL,
    lat_min REAL,
    lat_max REAL,
    jit_sum REAL,
    jit_n INTEGER NOT NULL DEFAULT 0,
    lat_p10 REAL,
    lat_p90 REAL,
    PRIMARY KEY (minute, target)
) WITHOUT ROWID;

CREATE TABLE samples (
    ts REAL NOT NULL,
    target INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    latency_ms REAL,
    jitter_ms REAL,
    error TEXT,
    PRIMARY KEY (ts, target)
) WITHOUT ROWID;

CREATE TABLE settings_items (
    list TEXT NOT NULL,
    id TEXT NOT NULL,
    position INTEGER NOT NULL,
    config TEXT NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (list, id)
);

CREATE TABLE settings_values (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated REAL NOT NULL
);

CREATE TABLE settings_versions (
    revision INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL,
    source TEXT NOT NULL,
    summary TEXT NOT NULL,
    document TEXT NOT NULL
);

CREATE TABLE speed_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    duration_s REAL,
    trigger TEXT NOT NULL,
    provider TEXT NOT NULL,
    server TEXT,
    status TEXT NOT NULL,
    reason TEXT,
    down_mbps REAL,
    up_mbps REAL,
    idle_ms REAL,
    loaded_down_ms REAL,
    loaded_up_ms REAL,
    bytes_down INTEGER,
    bytes_up INTEGER,
    wan_down_mbps REAL,
    wan_up_mbps REAL
);

CREATE TABLE targets (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE
);

CREATE INDEX idx_incidents_start_time 
ON incidents(start_time DESC);

CREATE UNIQUE INDEX idx_line_samples_device_ts
ON line_samples(device_id, ts);

CREATE INDEX idx_path_events_target ON path_events(target_id, at);

CREATE INDEX idx_speed_tests_ts ON speed_tests(ts);
