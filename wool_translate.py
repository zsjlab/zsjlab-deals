"""Incremental Chinese translation using the key-free Google endpoint."""

import json
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import wool_store


CJK = re.compile(r"[\u4e00-\u9fff]")
LATIN = re.compile(r"[a-zA-Z]")


def needs_translation(text: str) -> bool:
    cjk_count = len(CJK.findall(text))
    latin_count = len(LATIN.findall(text))
    return latin_count >= 3 and cjk_count < 4 and 4 * cjk_count < latin_count


def gtx_translate_raw(text: str, timeout: int = 10) -> str:
    query = urlencode({"client": "gtx", "sl": "auto", "tl": "zh-CN", "dt": "t", "q": text})
    request = Request(
        f"https://translate.googleapis.com/translate_a/single?{query}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except HTTPError as error:
        error.close()
        raise
    return "".join(
        segment[0] for segment in data[0] if segment and isinstance(segment[0], str) and segment[0]
    )


def translate_texts(
    texts: list[str], *, raw_translator=gtx_translate_raw, batch_size: int = 10,
    max_batch_chars: int = 1800, pause_seconds: float = 0.0,
) -> list[str]:
    translations = [""] * len(texts)
    called = False

    def call(text: str) -> str:
        nonlocal called
        try:
            if called and pause_seconds > 0:
                time.sleep(pause_seconds)
            called = True
            result = raw_translator(text)
            return result if isinstance(result, str) else ""
        except Exception:
            return ""

    def translate_batch(batch: list[tuple[int, str]]) -> None:
        result = call("\n".join(text for _, text in batch))
        lines = result.split("\n") if result else []
        if len(lines) == len(batch):
            for (index, _), line in zip(batch, lines):
                translations[index] = line.strip()
        else:
            for index, text in batch:
                translations[index] = call(text).strip()

    batch = []
    batch_chars = 0
    for index, text in enumerate(texts):
        text = " ".join(text.split())
        if not needs_translation(text):
            continue
        joined_chars = batch_chars + len(text) + (1 if batch else 0)
        if batch and (len(batch) >= batch_size or joined_chars > max_batch_chars):
            translate_batch(batch)
            batch = []
            joined_chars = len(text)
        if len(text) > max_batch_chars:
            translations[index] = call(text).strip()
            batch_chars = 0
            continue
        batch.append((index, text))
        batch_chars = joined_chars
    if batch:
        translate_batch(batch)
    return translations


def translate_untranslated_items(
    db_path: Path, *, max_items: int = 120, raw_translator=gtx_translate_raw,
    pause_seconds: float = 0.1,
) -> int:
    rows = wool_store.get_untranslated_items(db_path, limit=max_items)
    texts = []
    fields = []
    for row in rows:
        title_needed = needs_translation(row["title"])
        summary_needed = needs_translation(row["summary"])
        fields.append((row, title_needed, summary_needed))
        if title_needed:
            texts.append(row["title"])
        if summary_needed:
            texts.append(row["summary"])

    translations = iter(translate_texts(texts, raw_translator=raw_translator, pause_seconds=pause_seconds))
    updates = []
    translated_count = 0
    for row, title_needed, summary_needed in fields:
        title_zh = next(translations) if title_needed else ""
        summary_zh = next(translations) if summary_needed else ""
        translated_count += bool(title_zh or (summary_zh and summary_zh != row["summary_zh"]))
        if summary_needed and not summary_zh:
            summary_zh = row["summary_zh"]
        # A translated title is enough to publish even when its summary fails.
        translated = bool(title_zh) if title_needed else not summary_needed or bool(summary_zh)
        updates.append((row["id"], title_zh, summary_zh, int(translated)))

    wool_store.save_item_translations(db_path, updates)
    return translated_count
