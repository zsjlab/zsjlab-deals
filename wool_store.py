"""SQLite persistence for the Wool Radar collector."""

import hashlib
import json
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path


STATUSES = ("unread", "read", "starred", "ignored")
FILL_FIELDS = ("link", "summary", "worth", "promo_code", "end_date", "published")
TEXT_FIELDS = ("title", "title_zh", "summary", "summary_zh")
TRANSLATION_COLUMNS = {
    "title_zh": "TEXT NOT NULL DEFAULT ''",
    "summary_zh": "TEXT NOT NULL DEFAULT ''",
    "translated": "INTEGER NOT NULL DEFAULT 0",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    summary TEXT NOT NULL,
    channel TEXT NOT NULL,
    kind TEXT NOT NULL,
    worth TEXT NOT NULL DEFAULT '',
    promo_code TEXT NOT NULL DEFAULT '',
    end_date TEXT NOT NULL DEFAULT '',
    published TEXT NOT NULL DEFAULT '',
    first_seen_utc TEXT NOT NULL,
    last_seen_utc TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    is_new INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'unread',
    title_zh TEXT NOT NULL DEFAULT '',
    summary_zh TEXT NOT NULL DEFAULT '',
    translated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS items_status ON items (status);
CREATE INDEX IF NOT EXISTS items_channel ON items (channel);
CREATE INDEX IF NOT EXISTS items_kind ON items (kind);
CREATE INDEX IF NOT EXISTS items_first_seen ON items (first_seen_utc);

CREATE TABLE IF NOT EXISTS source_runs (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    channel TEXT NOT NULL,
    last_run_utc TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    item_count INTEGER NOT NULL DEFAULT 0,
    new_count INTEGER NOT NULL DEFAULT 0
);
"""


@contextmanager
def _connection(db_path: Path):
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA busy_timeout=5000")
        connection.row_factory = sqlite3.Row
        with connection:
            yield connection
    finally:
        connection.close()


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _connection(db_path) as connection:
        connection.execute("PRAGMA journal_mode=WAL").fetchone()
        connection.executescript(SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(items)")}
        for name, definition in TRANSLATION_COLUMNS.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE items ADD COLUMN {name} {definition}")


def make_fingerprint(title: str, source_id: str, ext_id: str) -> str:
    norm = "".join(char for char in title.lower() if not unicodedata.category(char).startswith("P"))
    norm = " ".join(norm.split())
    if len(norm.replace(" ", "")) >= 8:
        key = f"t:{norm}"
    else:
        key = f"s:{source_id}:{ext_id or title}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def begin_run_mark_old(db_path: Path, run_utc: str) -> None:
    with _connection(db_path) as connection:
        connection.execute(
            "UPDATE items SET is_new = 0 WHERE first_seen_utc < ? AND is_new = 1",
            (run_utc,),
        )


def upsert_items(db_path: Path, run_utc: str, source: dict, items: list[dict]) -> tuple[int, int]:
    if not items:
        return 0, 0

    inserted = 0
    with _connection(db_path) as connection:
        # Lock before reading so concurrent writers cannot race on a fingerprint.
        connection.execute("BEGIN IMMEDIATE")
        for item in items:
            fingerprint = make_fingerprint(item["title"], source["id"], item.get("ext_id", ""))
            fields = {field: item.get(field, "") for field in FILL_FIELDS}
            source_entry = {
                "id": source["id"], "name": source["name"], "channel": source["channel"],
                "link": fields["link"],
            }
            existing = connection.execute(
                "SELECT sources_json FROM items WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            fields.update(fingerprint=fingerprint, run_utc=run_utc)
            if existing is None:
                fields["sources_json"] = json.dumps([source_entry], ensure_ascii=False)
                connection.execute(
                    """INSERT INTO items (
                        fingerprint, title, link, summary, channel, kind, worth, promo_code,
                        end_date, published, first_seen_utc, last_seen_utc, sources_json
                    ) VALUES (
                        :fingerprint, :title, :link, :summary, :channel, :kind, :worth, :promo_code,
                        :end_date, :published, :run_utc, :run_utc, :sources_json
                    )""",
                    dict(fields, title=item["title"], channel=source["channel"], kind=item["kind"]),
                )
                inserted += 1
            else:
                sources = json.loads(existing["sources_json"])
                for saved_source in sources:
                    if saved_source["id"] == source_entry["id"]:
                        if not saved_source.get("link"):
                            saved_source["link"] = source_entry["link"]
                        break
                else:
                    sources.append(source_entry)
                fields["sources_json"] = json.dumps(sources, ensure_ascii=False)
                fill = ", ".join(
                    f"{field} = COALESCE(NULLIF({field}, ''), :{field})" for field in FILL_FIELDS
                )
                connection.execute(
                    f"""UPDATE items SET last_seen_utc = MAX(last_seen_utc, :run_utc),
                        sources_json = :sources_json, {fill}
                        WHERE fingerprint = :fingerprint""",
                    fields,
                )
    return len(items), inserted


def record_source_run(
    db_path: Path, run_utc: str, source: dict, status: str, error: str,
    item_count: int, new_count: int,
) -> None:
    with _connection(db_path) as connection:
        connection.execute(
            """INSERT INTO source_runs (
                source_id, source_name, channel, last_run_utc, status, error, item_count, new_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (source_id) DO UPDATE SET
                source_name = excluded.source_name, channel = excluded.channel,
                last_run_utc = excluded.last_run_utc, status = excluded.status,
                error = excluded.error, item_count = excluded.item_count,
                new_count = excluded.new_count
            WHERE excluded.last_run_utc >= source_runs.last_run_utc""",
            (source["id"], source["name"], source["channel"], run_utc,
             status, error, item_count, new_count),
        )


def set_item_status(db_path: Path, item_id: int, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError(f"Invalid item status: {status!r}")
    with _connection(db_path) as connection:
        return connection.execute(
            "UPDATE items SET status = ? WHERE id = ?", (status, item_id)
        ).rowcount == 1


def prune_old_items(db_path: Path, keep_max: int = 2500) -> int:
    with _connection(db_path) as connection:
        return connection.execute(
            """DELETE FROM items WHERE id IN (
                SELECT id FROM items WHERE status <> 'starred'
                ORDER BY first_seen_utc DESC, id DESC
                LIMIT -1 OFFSET MAX(0, ? - (SELECT COUNT(*) FROM items WHERE status = 'starred'))
            )""",
            (keep_max,),
        ).rowcount


def get_untranslated_items(db_path: Path, limit: int = 120) -> list[dict]:
    with _connection(db_path) as connection:
        return [dict(row) for row in connection.execute(
            """SELECT * FROM items WHERE translated = 0
            ORDER BY first_seen_utc DESC, id DESC LIMIT ?""",
            (max(0, limit),),
        )]


def save_item_translations(db_path: Path, updates: list[tuple[int, str, str, int]]) -> int:
    if not updates:
        return 0
    with _connection(db_path) as connection:
        return connection.executemany(
            "UPDATE items SET title_zh = ?, summary_zh = ?, translated = ? WHERE id = ?",
            ((title_zh, summary_zh, translated, item_id)
             for item_id, title_zh, summary_zh, translated in updates),
        ).rowcount


def query_items(
    db_path: Path, *, channel: str = "all", kind: str = "all", status: str = "all",
    q: str = "", block_words: list[str] | None = None, limit: int = 200, offset: int = 0,
    only_new: bool = False, has_code: bool = False, watch_words: list[str] | None = None,
) -> dict:
    clauses = []
    params = []
    for column, value in (("channel", channel), ("kind", kind), ("status", status)):
        if value != "all":
            clauses.append(f"{column} = ?")
            params.append(value)
    if only_new:
        clauses.append("is_new = 1")
    if has_code:
        clauses.append("promo_code <> ''")
    columns = (*TEXT_FIELDS, "worth", "promo_code", "sources_json")
    any_match = " OR ".join(f"instr(casefold({column}), ?) > 0" for column in columns)
    if q.strip():
        clauses.append(f"({any_match})")
        params.extend([q.strip().casefold()] * len(columns))
    watch_tokens = [word.strip().casefold() for word in watch_words or () if word.strip()]
    if watch_tokens:
        clauses.append("(" + " OR ".join([any_match] * len(watch_tokens)) + ")")
        for token in watch_tokens:
            params.extend([token] * len(columns))
    if status != "starred":
        no_match = " AND ".join(f"instr(casefold({column}), ?) = 0" for column in TEXT_FIELDS)
        for word in block_words or ():
            if word.strip():
                clauses.append(no_match)
                params.extend([word.strip().casefold()] * len(TEXT_FIELDS))
    where = " WHERE " + " AND ".join(clauses) if clauses else ""

    with _connection(db_path) as connection:
        connection.create_function("casefold", 1, str.casefold, deterministic=True)
        connection.execute("BEGIN")
        total = connection.execute(f"SELECT COUNT(*) FROM items{where}", params).fetchone()[0]
        items = []
        for row in connection.execute(
            f"""SELECT * FROM items{where}
                ORDER BY is_new DESC, first_seen_utc DESC, id DESC LIMIT ? OFFSET ?""",
            [*params, max(0, limit), max(0, offset)],
        ):
            items.append(dict(row, sources=json.loads(row["sources_json"])))

        counts = dict.fromkeys(STATUSES, 0)
        counts["all"], counts["new"] = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(is_new), 0) FROM items"
        ).fetchone()
        counts["with_code"] = connection.execute(
            "SELECT COUNT(*) FROM items WHERE promo_code <> ''"
        ).fetchone()[0]
        counts.update(dict(connection.execute("SELECT status, COUNT(*) FROM items GROUP BY status")))
        for column in ("channel", "kind"):
            counts[f"by_{column}"] = dict(connection.execute(
                f"SELECT {column}, COUNT(*) FROM items GROUP BY {column}"
            ))
        sources = [dict(row) for row in connection.execute(
            "SELECT * FROM source_runs ORDER BY channel, source_id"
        )]
    return {"items": items, "total": total, "counts": counts, "sources": sources}
