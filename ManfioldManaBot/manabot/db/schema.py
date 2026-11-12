"""SQLite schema, applied as ordered migrations.

All timestamps are UTC unix seconds (REAL). ``mode`` is 'paper' or 'live'; paper and
live state never share rows, so switching modes cannot contaminate either ledger.
"""
from __future__ import annotations

MIGRATIONS: list[str] = [
    # ---- 1: initial schema -------------------------------------------------
    """
    CREATE TABLE kv (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_ts REAL NOT NULL
    );

    CREATE TABLE markets (
        id TEXT PRIMARY KEY,
        question TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        slug TEXT NOT NULL DEFAULT '',
        creator_id TEXT NOT NULL DEFAULT '',
        creator_username TEXT NOT NULL DEFAULT '',
        outcome_type TEXT NOT NULL,
        mechanism TEXT NOT NULL,
        token TEXT NOT NULL DEFAULT 'MANA',
        created_time REAL,
        close_time REAL,
        is_resolved INTEGER NOT NULL DEFAULT 0,
        resolution TEXT,
        resolution_prob REAL,
        resolution_time REAL,
        prob REAL,
        pool_yes REAL,
        pool_no REAL,
        p REAL,
        total_liquidity REAL,
        volume REAL,
        volume_24h REAL,
        unique_bettors INTEGER,
        last_bet_time REAL,
        last_updated_time REAL,
        group_slugs TEXT NOT NULL DEFAULT '[]',
        description TEXT NOT NULL DEFAULT '',
        has_details INTEGER NOT NULL DEFAULT 0,
        category TEXT NOT NULL DEFAULT 'other',
        cluster_id TEXT,
        eligible INTEGER NOT NULL DEFAULT 0,
        ineligible_reason TEXT,
        discovery_score REAL NOT NULL DEFAULT 0,
        flags TEXT NOT NULL DEFAULT '[]',
        first_seen_ts REAL NOT NULL,
        last_seen_ts REAL NOT NULL,
        price_ts REAL
    );
    CREATE INDEX idx_markets_eligible ON markets(eligible, discovery_score DESC);
    CREATE INDEX idx_markets_resolved ON markets(is_resolved);
    CREATE INDEX idx_markets_cluster ON markets(cluster_id);

    CREATE TABLE market_snapshots (
        market_id TEXT NOT NULL,
        ts REAL NOT NULL,
        prob REAL NOT NULL,
        volume REAL,
        liquidity REAL,
        unique_bettors INTEGER,
        PRIMARY KEY (market_id, ts)
    ) WITHOUT ROWID;

    CREATE TABLE research (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        market_id TEXT NOT NULL,
        ts REAL NOT NULL,
        tier INTEGER NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        market_prob REAL,
        input_hash TEXT NOT NULL,
        sources TEXT NOT NULL DEFAULT '[]',
        evidence TEXT NOT NULL DEFAULT '[]',
        analysis TEXT NOT NULL DEFAULT '{}',
        summary TEXT NOT NULL DEFAULT '',
        prob REAL,
        prob_low REAL,
        prob_high REAL,
        sample_probs TEXT NOT NULL DEFAULT '[]',
        evidence_quality REAL NOT NULL DEFAULT 0,
        injection_suspected INTEGER NOT NULL DEFAULT 0,
        changes TEXT NOT NULL DEFAULT '{}',
        cost_usd REAL NOT NULL DEFAULT 0,
        expires_ts REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'ok',
        error TEXT
    );
    CREATE INDEX idx_research_market ON research(market_id, ts DESC);

    CREATE TABLE estimates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        market_id TEXT NOT NULL,
        ts REAL NOT NULL,
        market_prob REAL NOT NULL,
        prob REAL NOT NULL,
        prob_low REAL NOT NULL,
        prob_high REAL NOT NULL,
        sigma REAL NOT NULL,
        components TEXT NOT NULL DEFAULT '{}',
        drivers TEXT NOT NULL DEFAULT '[]',
        assumptions TEXT NOT NULL DEFAULT '[]',
        model_version TEXT NOT NULL DEFAULT '',
        research_id INTEGER,
        research_tier INTEGER NOT NULL DEFAULT 0,
        category TEXT NOT NULL DEFAULT 'other'
    );
    CREATE INDEX idx_estimates_market ON estimates(market_id, ts DESC);

    CREATE TABLE opportunities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cycle_id TEXT NOT NULL,
        ts REAL NOT NULL,
        mode TEXT NOT NULL,
        market_id TEXT NOT NULL,
        strategy TEXT NOT NULL,
        side TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'buy',
        market_prob REAL NOT NULL,
        est_prob REAL NOT NULL,
        sigma REAL NOT NULL,
        edge REAL NOT NULL,
        ev_per_mana REAL NOT NULL,
        ev_conservative REAL NOT NULL,
        kelly_fraction REAL NOT NULL,
        proposed_amount REAL NOT NULL,
        approved_amount REAL NOT NULL DEFAULT 0,
        score REAL NOT NULL,
        status TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        details TEXT NOT NULL DEFAULT '{}',
        estimate_id INTEGER,
        expires_ts REAL
    );
    CREATE INDEX idx_opps_status ON opportunities(mode, status, ts DESC);
    CREATE INDEX idx_opps_cycle ON opportunities(cycle_id);

    CREATE TABLE orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_key TEXT NOT NULL UNIQUE,
        mode TEXT NOT NULL,
        market_id TEXT NOT NULL,
        side TEXT NOT NULL,
        kind TEXT NOT NULL,
        amount REAL NOT NULL,
        shares_requested REAL,
        limit_prob REAL,
        status TEXT NOT NULL,
        bet_id TEXT,
        filled_amount REAL NOT NULL DEFAULT 0,
        filled_shares REAL NOT NULL DEFAULT 0,
        avg_price REAL,
        fees REAL NOT NULL DEFAULT 0,
        prob_before REAL,
        prob_after REAL,
        expected_shares REAL,
        expected_avg_price REAL,
        strategy TEXT NOT NULL DEFAULT '',
        opportunity_id INTEGER,
        estimate_id INTEGER,
        est_prob REAL,
        error TEXT,
        raw TEXT,
        created_ts REAL NOT NULL,
        submitted_ts REAL,
        updated_ts REAL NOT NULL
    );
    CREATE INDEX idx_orders_market ON orders(mode, market_id, created_ts DESC);
    CREATE INDEX idx_orders_status ON orders(mode, status);

    CREATE TABLE positions (
        mode TEXT NOT NULL,
        market_id TEXT NOT NULL,
        side TEXT NOT NULL,
        shares REAL NOT NULL,
        cost_basis REAL NOT NULL,
        realized_pnl REAL NOT NULL DEFAULT 0,
        loan REAL NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'bot',
        strategy TEXT NOT NULL DEFAULT '',
        entry_prob REAL,
        entry_est_prob REAL,
        status TEXT NOT NULL DEFAULT 'open',
        payout REAL,
        opened_ts REAL NOT NULL,
        updated_ts REAL NOT NULL,
        closed_ts REAL,
        PRIMARY KEY (mode, market_id)
    );
    CREATE INDEX idx_positions_status ON positions(mode, status);

    CREATE TABLE portfolio_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        mode TEXT NOT NULL,
        balance REAL NOT NULL,
        position_value REAL NOT NULL,
        invested REAL NOT NULL,
        loans REAL NOT NULL DEFAULT 0,
        net_worth REAL NOT NULL,
        realized_pnl REAL NOT NULL DEFAULT 0,
        unrealized_pnl REAL NOT NULL DEFAULT 0,
        n_positions INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_psnap_mode_ts ON portfolio_snapshots(mode, ts);

    CREATE TABLE llm_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        purpose TEXT NOT NULL,
        market_id TEXT,
        tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0,
        ok INTEGER NOT NULL DEFAULT 1
    );
    CREATE INDEX idx_llm_usage_ts ON llm_usage(ts);

    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        details TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_audit_ts ON audit_log(ts DESC);

    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        level TEXT NOT NULL,
        component TEXT NOT NULL,
        message TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_events_ts ON events(ts DESC);

    CREATE TABLE model_registry (
        version TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        created_ts REAL NOT NULL,
        params TEXT NOT NULL,
        metrics TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'candidate',
        parent TEXT,
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX idx_models_kind ON model_registry(kind, status);

    CREATE TABLE resolutions (
        market_id TEXT PRIMARY KEY,
        resolution TEXT NOT NULL,
        outcome REAL,
        resolved_ts REAL,
        recorded_ts REAL NOT NULL,
        review TEXT NOT NULL DEFAULT '{}'
    );

    CREATE TABLE backtest_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        name TEXT NOT NULL,
        config TEXT NOT NULL,
        metrics TEXT NOT NULL
    );
    """,
    # ---- 2: external data signals (Polymarket, Kalshi, prices, sportsbooks) --
    """
    CREATE TABLE data_signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        market_id TEXT NOT NULL,
        source TEXT NOT NULL,
        kind TEXT NOT NULL,
        yes_prob REAL NOT NULL,
        match_score REAL NOT NULL,
        external_id TEXT NOT NULL,
        external_question TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        liquidity REAL,
        volume_24h REAL,
        as_of REAL NOT NULL,
        details TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_data_signals_market ON data_signals(market_id, as_of DESC);
    ALTER TABLE estimates ADD COLUMN data_signal_id INTEGER;
    """,
]

# The audit log is append-only: enforce it in the database, not just by convention.
AUDIT_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""
