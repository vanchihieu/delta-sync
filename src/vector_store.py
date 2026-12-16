"""Gemini File Search Store (Vector Store) programmatic uploader and stateless delta sync."""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Literal

from google import genai
from google.genai import types

from src.scraper import ScrapedArticle

logger = logging.getLogger(__name__)

# Verbatim system prompt required by the assignment specification
OPTIBOT_SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


@dataclass(frozen=True)
class RemoteDocument:
    """Metadata of an already-indexed document inside the Gemini File Search Store."""

    resource_name: str
    display_name: str
    article_id: str
    content_hash: str
    updated_at: str
    chunk_count: int


@dataclass(frozen=True)
class DeltaItem:
    """Action planned for a single scraped article."""

    action: Literal["add", "update", "skip"]
    article: ScrapedArticle
    chunk_count: int
    stale_remote_names: tuple[str, ...] = ()


@dataclass
class SyncReport:
    """Execution summary of a single delta-sync run."""

    store_name: str
    store_display_name: str
    total_scraped: int = 0
    added: int = 0
    updated: int = 0
    skipped: int = 0
    files_embedded: int = 0
    chunks_embedded: int = 0
    total_files_in_store: int = 0
    total_chunks_in_store: int = 0
    max_tokens_per_chunk: int = 500
    max_overlap_tokens: int = 80
    changed_slugs: list[str] = field(default_factory=list)


def estimate_chunk_count(
    markdown_text: str,
    max_tokens_per_chunk: int = 500,
    max_overlap_tokens: int = 80,
) -> int:
    """Estimate number of overlapping token chunks produced by WhiteSpaceConfig."""
    words = len(markdown_text.split())
    approx_tokens = max(1, math.ceil(words * 1.33))
    if approx_tokens <= max_tokens_per_chunk:
        return 1
    stride = max(1, max_tokens_per_chunk - max_overlap_tokens)
    return 1 + math.ceil((approx_tokens - max_tokens_per_chunk) / stride)


def plan_delta(
    articles: list[ScrapedArticle],
    remote_docs: list[RemoteDocument],
    *,
    max_tokens_per_chunk: int = 500,
    max_overlap_tokens: int = 80,
) -> list[DeltaItem]:
    """Compare freshly scraped articles against remote store metadata to compute the delta."""
    by_article_id: dict[str, list[RemoteDocument]] = {}
    by_display_name: dict[str, list[RemoteDocument]] = {}

    for doc in remote_docs:
        if doc.article_id:
            by_article_id.setdefault(doc.article_id, []).append(doc)
        if doc.display_name:
            by_display_name.setdefault(doc.display_name, []).append(doc)

    plan: list[DeltaItem] = []
    for article in articles:
        chunks = estimate_chunk_count(
            article.markdown,
            max_tokens_per_chunk=max_tokens_per_chunk,
            max_overlap_tokens=max_overlap_tokens,
        )
        filename = f"{article.slug}.md"
        existing = by_article_id.get(article.article_id) or by_display_name.get(filename) or []

        if not existing:
            plan.append(DeltaItem(action="add", article=article, chunk_count=chunks))
            continue

        # If exactly one active copy exists and its SHA-256 content hash matches, skip upload
        primary = existing[0]
        if len(existing) == 1 and primary.content_hash == article.content_hash:
            plan.append(DeltaItem(action="skip", article=article, chunk_count=chunks))
        else:
            stale_names = tuple(d.resource_name for d in existing)
            plan.append(
                DeltaItem(
                    action="update",
                    article=article,
                    chunk_count=chunks,
                    stale_remote_names=stale_names,
                )
            )

    return plan


def _ensure_article_url_lines(text: str, response: object | None = None) -> str:
    """Guarantee cited OptiSigns doc URLs appear as explicit `Article URL:` lines (max 3)."""
    cleaned = (text or "").strip()
    if not cleaned or "article url:" in cleaned.lower():
        return cleaned

    urls = re.findall(r"https://support\.optisigns\.com/[^\s)\]>\"']+", cleaned)
    if not urls and response is not None:
        raw_dump = str(getattr(response, "candidates", "") or "")
        urls = re.findall(r"https://support\.optisigns\.com/[^\s)\]>\"'\\]+", raw_dump)

    unique_urls: list[str] = []
    for url in urls:
        trimmed = url.rstrip(".,;")
        if trimmed not in unique_urls:
            unique_urls.append(trimmed)
        if len(unique_urls) == 3:
            break

    if not unique_urls:
        return cleaned

    citation_block = "\n".join(f"Article URL: {u}" for u in unique_urls)
    return f"{cleaned}\n\n{citation_block}"


def _extract_metadata_map(
    custom_metadata: list[types.CustomMetadata] | None,
) -> dict[str, str | float]:
    """Convert SDK CustomMetadata list into a flat key-value lookup dict."""
    result: dict[str, str | float] = {}
    for item in custom_metadata or []:
        if not item.key:
            continue
        if item.string_value is not None:
            result[item.key] = item.string_value
        elif item.numeric_value is not None:
            result[item.key] = item.numeric_value
    return result


class GeminiVectorStoreSync:
    """Manages a persistent Gemini File Search Store and synchronizes Markdown deltas."""

    def __init__(
        self,
        api_key: str,
        *,
        store_name: str | None = None,
        store_display_name: str = "optibot-support-kb",
        max_tokens_per_chunk: int = 500,
        max_overlap_tokens: int = 80,
        batch_size: int = 5,
    ) -> None:
        if not api_key:
            raise ValueError(
                "Missing Gemini API key. Provide GEMINI_API_KEY or API_KEY via environment."
            )
        self.client = genai.Client(api_key=api_key)
        self.configured_store_name = store_name
        self.store_display_name = store_display_name
        self.max_tokens_per_chunk = max_tokens_per_chunk
        self.max_overlap_tokens = max_overlap_tokens
        self.batch_size = max(1, batch_size)

    def get_or_create_store(self) -> types.FileSearchStore:
        """Reuse configured or matching File Search Store by display_name, else create one."""
        if self.configured_store_name:
            store = self.client.file_search_stores.get(name=self.configured_store_name)
            logger.info("Using configured Vector Store: %s (%s)", store.name, store.display_name)
            return store

        for existing in self.client.file_search_stores.list():
            if existing.display_name == self.store_display_name:
                logger.info(
                    "Found existing Vector Store by display_name: %s (%s)",
                    existing.name,
                    existing.display_name,
                )
                return existing

        created = self.client.file_search_stores.create(
            config={"display_name": self.store_display_name}
        )
        logger.info("Created new Vector Store: %s (%s)", created.name, created.display_name)
        return created

    def list_remote_documents(self, store_name: str) -> list[RemoteDocument]:
        """List all indexed documents and their stored custom metadata from the Vector Store."""
        docs: list[RemoteDocument] = []
        pager = self.client.file_search_stores.documents.list(
            parent=store_name,
            config=types.ListDocumentsConfig(page_size=20),
        )
        for raw_doc in pager:
            meta = _extract_metadata_map(raw_doc.custom_metadata)
            docs.append(
                RemoteDocument(
                    resource_name=raw_doc.name or "",
                    display_name=raw_doc.display_name or "",
                    article_id=str(meta.get("article_id", "")),
                    content_hash=str(meta.get("content_hash", "")),
                    updated_at=str(meta.get("updated_at", "")),
                    chunk_count=int(meta.get("chunk_count", 1) or 1),
                )
            )
        return docs

    def _delete_document(self, doc_name: str) -> None:
        self.client.file_search_stores.documents.delete(
            name=doc_name,
            config=types.DeleteDocumentConfig(force=True),
        )
        logger.info("Removed superseded vector document: %s", doc_name)

    def _start_upload(self, store_name: str, item: DeltaItem):
        article = item.article
        config = types.UploadToFileSearchStoreConfig(
            display_name=f"{article.slug}.md",
            mime_type="text/markdown",
            chunking_config=types.ChunkingConfig(
                white_space_config=types.WhiteSpaceConfig(
                    max_tokens_per_chunk=self.max_tokens_per_chunk,
                    max_overlap_tokens=self.max_overlap_tokens,
                )
            ),
            custom_metadata=[
                types.CustomMetadata(key="article_id", string_value=article.article_id),
                types.CustomMetadata(key="content_hash", string_value=article.content_hash),
                types.CustomMetadata(key="slug", string_value=article.slug),
                types.CustomMetadata(key="article_url", string_value=article.html_url),
                types.CustomMetadata(key="updated_at", string_value=article.updated_at),
                types.CustomMetadata(key="chunk_count", numeric_value=float(item.chunk_count)),
            ],
        )

        # Retry with exponential backoff on transient rate-limit or network errors
        for attempt in range(1, 5):
            try:
                return self.client.file_search_stores.upload_to_file_search_store(
                    file=str(article.file_path),
                    file_search_store_name=store_name,
                    config=config,
                )
            except Exception as exc:
                if attempt == 4:
                    raise
                delay = 2**attempt
                logger.warning(
                    "Upload attempt %d failed for %s (%s); retrying in %ds...",
                    attempt,
                    article.slug,
                    exc,
                    delay,
                )
                time.sleep(delay)

    def _wait_operations(self, pending: list[tuple[DeltaItem, object]], timeout_sec: int = 180) -> None:
        deadline = time.time() + timeout_sec
        remaining = list(pending)
        while remaining:
            if time.time() > deadline:
                slugs = [it.article.slug for it, _ in remaining]
                raise TimeoutError(f"Timed out waiting for indexing operations: {slugs}")
            still_running: list[tuple[DeltaItem, object]] = []
            for item, op in remaining:
                refreshed = self.client.operations.get(op)
                if refreshed.done:
                    if getattr(refreshed, "error", None):
                        raise RuntimeError(
                            f"Indexing error for {item.article.slug}: {refreshed.error}"
                        )
                    logger.info(
                        "[%s] Indexed %s.md (%d chunks)",
                        item.action.upper(),
                        item.article.slug,
                        item.chunk_count,
                    )
                else:
                    still_running.append((item, refreshed))
            if still_running:
                time.sleep(2)
            remaining = still_running

    def sync_articles(self, articles: list[ScrapedArticle]) -> SyncReport:
        """Synchronize scraped Markdown articles into the Gemini File Search Store (delta only)."""
        store = self.get_or_create_store()
        store_name = store.name or ""
        remote_docs = self.list_remote_documents(store_name)
        logger.info("Remote Vector Store currently holds %d indexed documents", len(remote_docs))

        delta_plan = plan_delta(
            articles,
            remote_docs,
            max_tokens_per_chunk=self.max_tokens_per_chunk,
            max_overlap_tokens=self.max_overlap_tokens,
        )

        to_upload = [item for item in delta_plan if item.action in ("add", "update")]
        skipped_items = [item for item in delta_plan if item.action == "skip"]

        # Process uploads in controlled batches
        for start in range(0, len(to_upload), self.batch_size):
            batch = to_upload[start : start + self.batch_size]
            pending_ops: list[tuple[DeltaItem, object]] = []
            for item in batch:
                for stale_name in item.stale_remote_names:
                    self._delete_document(stale_name)
                op = self._start_upload(store_name, item)
                pending_ops.append((item, op))
            self._wait_operations(pending_ops)

        added_count = sum(1 for item in to_upload if item.action == "add")
        updated_count = sum(1 for item in to_upload if item.action == "update")
        skipped_count = len(skipped_items)
        chunks_embedded = sum(item.chunk_count for item in to_upload)
        total_chunks = sum(item.chunk_count for item in delta_plan)

        return SyncReport(
            store_name=store_name,
            store_display_name=store.display_name or self.store_display_name,
            total_scraped=len(articles),
            added=added_count,
            updated=updated_count,
            skipped=skipped_count,
            files_embedded=len(to_upload),
            chunks_embedded=chunks_embedded,
            total_files_in_store=len(delta_plan),
            total_chunks_in_store=total_chunks,
            max_tokens_per_chunk=self.max_tokens_per_chunk,
            max_overlap_tokens=self.max_overlap_tokens,
            changed_slugs=[item.article.slug for item in to_upload],
        )

    def ask_assistant(
        self,
        question: str,
        *,
        store_name: str | None = None,
        model: str = "gemini-3.1-flash-lite",
        history: list[dict[str, str]] | None = None,
    ) -> str:
        """Query OptiBot grounded strictly on the uploaded Vector Store with verbatim prompt."""
        active_store = store_name or self.get_or_create_store().name

        contents: list[types.Content] = []
        for turn in history or []:
            role = turn.get("role", "")
            text = (turn.get("text") or "").strip()
            if role in ("user", "model") and text:
                contents.append(
                    types.Content(role=role, parts=[types.Part.from_text(text=text)])
                )
        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=question)])
        )

        candidates = [
            model,
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.6-flash",
            "gemini-3.8-flash",
            "gemini-3.5-flash",
        ]
        seen: set[str] = set()
        last_exc: Exception | None = None
        fast_http = types.HttpOptions(
            timeout=20_000,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            try:
                response = self.client.models.generate_content(
                    model=candidate,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        http_options=fast_http,
                        system_instruction=OPTIBOT_SYSTEM_PROMPT,
                        temperature=0.1,
                        tools=[
                            types.Tool(
                                file_search=types.FileSearch(
                                    file_search_store_names=[active_store],
                                )
                            )
                        ],
                    ),
                )
                return _ensure_article_url_lines(response.text or "", response)
            except Exception as exc:
                last_exc = exc
                logger.warning("Model %s unavailable (%s); trying fallback...", candidate, exc)
        assert last_exc is not None
        raise last_exc
