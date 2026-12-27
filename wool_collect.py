"""Fetch Wool Radar feeds and build the daily reports."""

import argparse
import json
import re
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import wool_store
import wool_translate


CHANNELS = [
    {"id": "ai", "label": "AI/算力"},
    {"id": "vps", "label": "VPS/云"},
    {"id": "community", "label": "社区线报"},
    {"id": "apps", "label": "App/软件"},
    {"id": "games", "label": "游戏喜加一"},
    {"id": "edu", "label": "书/课限免"},
    {"id": "deals", "label": "数码日用"},
]
KINDS = [
    {"id": "freebie", "label": "直领白嫖"},
    {"id": "deal", "label": "好价折扣"},
    {"id": "trial", "label": "试用/抽奖"},
    {"id": "release", "label": "版本/额度"},
    {"id": "info", "label": "社区线报"},
]

CST = timezone(timedelta(hours=8), "CST")
TRIAL = re.compile(r"\b(?:trial|giveaway\s+draw|raffle|lottery)\b|抽奖|试用|免费月", re.I)
FREEBIE = re.compile(r"\b(?:100\s*%\s+off|freebie|giveaway)\b|限免|白嫖|喜加一|免费领", re.I)
DEAL = re.compile(r"\b(?:coupon|code|off|discount|deal)\b|优惠|折扣|史低|特价", re.I)
WORTH = re.compile(r"[$¥€£]\s*\d+(?:,\d{3})*(?:\.\d+)?|\b100\s*%\s+off\b|免费", re.I)
PROMO = re.compile(
    r"(?i:\b(?:promo(?:\s+code)?|coupon(?:\s+code)?|code)\b|优惠码|兑换码)"
    r"[:：\s]+([A-Z0-9_-]{4,24})(?![\w-])"
)


def sanitize_url(url: str) -> str:
    url = url.strip()
    if re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return ""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme in {"http", "https"} and parsed.netloc and parsed.hostname:
        return url
    return ""


class _TextParser(HTMLParser):
    HIDDEN_TAGS = {"script", "style"}
    BLOCK_TAGS = {"br", "div", "hr", "li", "p", "section", "td", "tr", "h1", "h2", "h3",
                  "h4", "h5", "h6", "blockquote", "pre"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        tag = tag.rsplit(":", 1)[-1]
        if tag in self.HIDDEN_TAGS:
            self.hidden.append(tag)
        elif tag in self.BLOCK_TAGS and not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        tag = tag.rsplit(":", 1)[-1]
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
                self.parts.append(" ")
        elif tag in self.BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def strip_html(text: str) -> str:
    parser = _TextParser()
    parser.feed(unescape(text))
    parser.close()
    return " ".join("".join(parser.parts).split())


def load_sources(sources_path: Path) -> list[dict]:
    with sources_path.open(encoding="utf-8") as stream:
        sources = json.load(stream)
    if not isinstance(sources, list) or any(not isinstance(source, dict) for source in sources):
        raise ValueError("Expected an array of source objects")
    return sources


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _optional_text(value) -> str:
    text = _text(value)
    return "" if text.casefold() == "n/a" else text


def extract_features(title: str, summary: str, default_kind: str, extra: dict | None = None) -> dict:
    text = f"{title} {summary}"
    kind = default_kind
    if TRIAL.search(text):
        kind = "trial"
    elif FREEBIE.search(text):
        kind = "freebie"
    elif default_kind == "info" and DEAL.search(text):
        kind = "deal"

    extra = extra or {}
    worth = _optional_text(extra.get("worth"))
    if not worth and (price := WORTH.search(text)):
        worth = price.group()
    promo = PROMO.search(text)
    return {
        "kind": kind,
        "worth": worth,
        "promo_code": promo.group(1) if promo else "",
        "end_date": _optional_text(extra.get("end_date")),
    }


def _xml_field(entry, *names):
    for name in names:
        field = entry.find(f"{{*}}{name}")
        if field is not None:
            text = ET.tostring(field, encoding="unicode") if len(field) else field.text
            if text and text.strip():
                return text.strip()
    return ""


def _atom_link(entry) -> str:
    for link in entry.findall("{*}link"):
        if link.get("rel", "alternate") == "alternate":
            url = sanitize_url(link.get("href") or _text(link.text))
            if url:
                return url
    return ""


def _xml_entries(raw_text: str, kind: str):
    try:
        root = ET.fromstring(raw_text)
    except ET.ParseError as err:
        if kind != "rss" or "unbound prefix" not in str(err):
            raise
        if "xmlns:wfw=" in raw_text:
            raise
        patched, count = re.subn(
            r"(<rss\b[^>]*)(>)",
            r'\1 xmlns:wfw="http://wellformedweb.org/CommentAPI/"\2',
            raw_text,
            count=1,
            flags=re.IGNORECASE,
        )
        if not count:
            raise
        root = ET.fromstring(patched)
    if kind == "atom":
        if root.tag not in {"feed", "{http://www.w3.org/2005/Atom}feed"}:
            raise ValueError("Expected an Atom feed")
        for entry in root.findall("{*}entry"):
            yield {
                "ext_id": _xml_field(entry, "id"),
                "title": _xml_field(entry, "title"),
                "link": _atom_link(entry),
                "summary": _xml_field(entry, "summary", "content"),
                "published": _xml_field(entry, "published", "updated"),
            }
    else:
        channel = root.find("{*}channel")
        if channel is None:
            raise ValueError("Expected an RSS channel")
        for entry in channel.findall("{*}item"):
            yield {
                "ext_id": _xml_field(entry, "guid"),
                "title": _xml_field(entry, "title"),
                "link": _xml_field(entry, "link"),
                "summary": _xml_field(entry, "description", "encoded"),
                "published": _xml_field(entry, "pubDate", "date"),
            }


def _gamerpower_entries(rows: list[dict]):
    for row in rows:
        yield {
            "ext_id": row.get("id"),
            "title": row.get("title"),
            "link": sanitize_url(_text(row.get("open_giveaway_url"))) or row.get("gamerpower_url"),
            "summary": " · ".join(filter(None, (
                _text(row.get("platforms")), _text(row.get("description")),
            ))),
            "published": row.get("published_date"),
            "worth": row.get("worth"),
            "end_date": row.get("end_date"),
        }


def _epic_entries(rows: list[dict]):
    for row in sorted(rows, key=lambda entry: _text(entry.get("freeDate")), reverse=True):
        date = _text(row.get("freeDate"))
        ratings = []
        for key, label in (("epicRating", "Epic 评分"), ("steamDBRating", "SteamDB 评分")):
            if rating := _optional_text(row.get(key)):
                ratings.append(f"{label} {rating}")
        yield {
            "ext_id": _text(row.get("epicId")) or f"{_text(row.get('mappingSlug'))}:{date}",
            "title": row.get("gameTitle"),
            "link": row.get("epicStoreLink"),
            "summary": " · ".join(ratings),
            "published": date,
        }


def parse_source_payload(raw_text: str, source: dict) -> list[dict]:
    kind = source["kind"]
    if kind in {"atom", "rss"}:
        entries = _xml_entries(raw_text, kind)
    elif kind in {"gamerpower_json", "epic_json"}:
        rows = json.loads(raw_text)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"Expected an array of objects for {kind}")
        entries = _epic_entries(rows) if kind == "epic_json" else _gamerpower_entries(rows)
    else:
        raise ValueError(f"Unsupported source kind: {kind}")

    limit = source["limit"]
    items = []
    for entry in entries:
        if len(items) >= limit:
            break
        title = strip_html(_text(entry["title"]))
        if not title:
            continue
        summary = strip_html(_text(entry["summary"]))
        link = sanitize_url(_text(entry["link"]))
        items.append({
            "ext_id": _text(entry["ext_id"]) or link,
            "title": title,
            "link": link,
            "summary": summary[:240].rstrip(),
            "published": _text(entry["published"]),
            **extract_features(title, summary, source["default_kind"], entry),
        })
    return items


def fetch_text(url: str, timeout: int = 12) -> str:
    url = sanitize_url(url)
    if not url:
        raise ValueError("Expected an HTTP(S) source URL")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; WoolRadar/2.0)"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except HTTPError as error:
        error.close()
        raise


def _markdown_text(text: str) -> str:
    return re.sub(r"([\\\x60*_\[\]~])", r"\\\1", escape(" ".join(text.split()), quote=False))


def _summary_line(stats: dict) -> str:
    return (
        f"来源 {stats['total_sources']} 个（成功 {stats['ok_sources']}，失败 {stats['failed_sources']}）"
        f" · 条目 {stats['total_items']} 条 · 新增 {stats['new_items']} 条 · 收藏 {stats['starred_items']} 条"
        f" · 翻译 {stats.get('translated_count', 0)} 条"
    )


def render_markdown_digest(snapshot: dict) -> str:
    lines = [
        f"# 全品类羊毛收集站日报 ({snapshot['date_cst']})",
        "",
        _summary_line(snapshot["summary"]),
        "",
    ]
    for channel in snapshot["channels"]:
        items = [
            item for item in snapshot["items"] if item["is_new"] and item["channel"] == channel["id"]
        ]
        if not items:
            continue
        lines.extend([f"## {channel['label']}", ""])
        for item in items:
            original_title = item["title"]
            display_title = item.get("title_zh") or original_title
            title = _markdown_text(display_title)
            url = sanitize_url(item["link"])
            if url:
                target = quote(url, safe=":/?#[]@!$&()*+,;=%")
                title = f"[{title}](<{target}>)"
            if display_title != original_title:
                title += f" *({_markdown_text(original_title)})*"
            summary = item.get("summary_zh") or item.get("summary")
            details = " · ".join(_markdown_text(value) for value in (item.get("worth"), summary) if value)
            lines.append(f"- {title} · {details}" if details else f"- {title}")
        lines.append("")

    failed = [
        source for source in snapshot["sources"]
        if source["status"] != "ok" and source["last_run_utc"] == snapshot["generated_at_utc"]
    ]
    if failed:
        lines.extend(["## 采集失败的来源", ""])
        for source in failed:
            lines.append(
                f"- {_markdown_text(source['source_name'])} · {_markdown_text(source['error'])}"
            )
        lines.append("")
    return "\n".join(lines)


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _fetch_source(source: dict, fetcher) -> list[dict]:
    return parse_source_payload(fetcher(source["url"]), source)


def collect_all(
    sources_path: Path, db_path: Path, reports_dir: Path, site_dir: Path, *,
    fetcher=fetch_text, max_workers: int = 6, now_utc: datetime | None = None,
    translate_limit: int = 120, translator=None,
) -> dict:
    sources = load_sources(sources_path)
    now = now_utc if now_utc is not None else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    run_utc = now.isoformat()
    now_cst = now.astimezone(CST)
    date_cst = now_cst.date().isoformat()

    wool_store.init_db(db_path)
    ok_sources = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        wool_store.begin_run_mark_old(db_path, run_utc)
        futures = [pool.submit(_fetch_source, source, fetcher) for source in sources]
        for source, future in zip(sources, futures):
            try:
                items = future.result()
            except Exception as error:
                wool_store.record_source_run(
                    db_path, run_utc, source, "error", f"{type(error).__name__}: {error}", 0, 0,
                )
            else:
                processed, inserted = wool_store.upsert_items(db_path, run_utc, source, items)
                wool_store.record_source_run(db_path, run_utc, source, "ok", "", processed, inserted)
                ok_sources += 1

    wool_store.prune_old_items(db_path, keep_max=2500)
    translated_count = 0
    if translate_limit > 0:
        translated_count = wool_translate.translate_untranslated_items(
            db_path, max_items=translate_limit,
            raw_translator=translator or wool_translate.gtx_translate_raw,
        )
    result = wool_store.query_items(db_path, status="all", limit=600)
    counts = result["counts"]
    snapshot = {
        "generated_at_utc": run_utc,
        "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M CST"),
        "date_cst": date_cst,
        "summary": {
            "total_sources": len(sources),
            "ok_sources": ok_sources,
            "failed_sources": len(sources) - ok_sources,
            "total_items": counts["all"],
            "new_items": counts["new"],
            "starred_items": counts["starred"],
            "translated_count": translated_count,
        },
        "channels": CHANNELS,
        "kinds": KINDS,
        "counts": counts,
        "sources": result["sources"],
        "items": result["items"],
    }
    digest = render_markdown_digest(snapshot)
    _atomic_write(reports_dir / f"{date_cst}.md", digest)
    _atomic_write(reports_dir / "latest.md", digest)
    _atomic_write(site_dir / "data.json", json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n")
    log_entry = {"generated_at_utc": run_utc, "date_cst": date_cst, **snapshot["summary"]}
    with (db_path.parent / "runs.log").open("a", encoding="utf-8", newline="\n") as log:
        log.write(json.dumps(log_entry, ensure_ascii=False, separators=(",", ":")) + "\n")
    return snapshot


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="全品类羊毛收集站")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "radar")
    parser.add_argument("--sources", type=Path, default=Path(__file__).resolve().parent / "sources.json")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--translate-limit", type=int, default=120)
    parser.add_argument("--no-translate", action="store_true")
    parser.add_argument("--summary", action="store_true", help="打印采集摘要")
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    snapshot = collect_all(
        args.sources, args.data_dir / "wool.db", args.data_dir / "reports", args.data_dir / "site",
        max_workers=args.workers,
        translate_limit=0 if args.no_translate else args.translate_limit,
    )
    if args.summary:
        print(_summary_line(snapshot["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
