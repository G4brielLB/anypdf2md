"""Unit tests for Phase 5 local vision LLM client, page renderer, and selective reviewer."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from anypdf2md.config.settings import LlmConfig
from anypdf2md.domain.models import Document, IssueSeverity, Metadata, Page, QualityIssue
from anypdf2md.llm import (
    ModelInfo,
    OpenAICompatibleClient,
    PdfPageImageRenderer,
    PrivacyViolationError,
    SelectiveVisionLlmReviewer,
    extract_json_object,
)
from anypdf2md.quality import PageReviewPolicy


def test_privacy_guard_blocks_remote_llm_host_by_default() -> None:
    client = OpenAICompatibleClient(LlmConfig(base_url="https://api.openai.com/v1"))
    with pytest.raises(PrivacyViolationError):
        client.ensure_privacy()


def test_extract_json_strips_qwen_think_blocks_and_fences() -> None:
    raw = (
        "<think>\nLet me check table 1 carefully against the image...\n</think>\n"
        '```json\n{"edits": [{"find": "bad", "replace": "good", "reason": "typo"}]}\n```'
    )
    parsed = extract_json_object(raw)
    assert parsed == {"edits": [{"find": "bad", "replace": "good", "reason": "typo"}]}


def test_resolve_model_prefers_loaded_vlm_on_lm_studio_v0_api() -> None:
    v0_payload = [
        ModelInfo("meta/muse-glimmer-1.5", loaded=False, kind="vlm"),
        ModelInfo("qwen/qwen3.5-9b", loaded=True, kind="vlm"),
        ModelInfo("text-embedding-nomic", loaded=True, kind="embeddings"),
    ]
    client = OpenAICompatibleClient(LlmConfig(base_url="http://localhost:1234/v1", model=""))
    with patch.object(client, "discover_models", return_value=v0_payload):
        assert client.resolve_model() == "qwen/qwen3.5-9b"


def test_resolve_model_uses_preferred_models_then_lightest_vlm_for_jit() -> None:
    v0_payload = [
        ModelInfo("meta/muse-glimmer-1.5", loaded=False, kind="vlm"),
        ModelInfo("qwen/qwen3.6-35b-a3b", loaded=False, kind="vlm"),
        ModelInfo("google/gemma-4-12b-qat", loaded=False, kind="vlm"),
        ModelInfo("qwen/qwen3.5-9b", loaded=False, kind="vlm"),
    ]
    # Explicit preference order wins when nothing is loaded in RAM
    pref_client = OpenAICompatibleClient(
        LlmConfig(
            base_url="http://localhost:1234/v1",
            preferred_models=["google/gemma-4-12b-qat", "qwen/qwen3.5-9b"],
        )
    )
    with patch.object(pref_client, "discover_models", return_value=v0_payload):
        assert pref_client.resolve_model() == "google/gemma-4-12b-qat"

    # Without explicit preference, picks the lightest VLM (9b) over 12b, 35b, or unknown-size models
    auto_client = OpenAICompatibleClient(LlmConfig(base_url="http://localhost:1234/v1"))
    with patch.object(auto_client, "discover_models", return_value=v0_payload):
        assert auto_client.resolve_model() == "qwen/qwen3.5-9b"


def test_resolve_model_auto_detects_non_embedding_model_from_lm_studio() -> None:
    class _FakeResp(io.BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            self.close()

    models_payload = {
        "data": [
            {"id": "text-embedding-nomic-embed-text-v1.5"},
            {"id": "qwen/qwen3.5-9b"},
        ]
    }
    client = OpenAICompatibleClient(LlmConfig(base_url="http://localhost:1234/v1", model=""))
    with (
        patch.object(client, "_fetch_native", return_value={}),
        patch.object(
            client,
            "_open",
            return_value=_FakeResp(json.dumps(models_payload).encode("utf-8")),
        ),
    ):
        assert client.resolve_model() == "qwen/qwen3.5-9b"


def test_select_pages_for_review_skips_clean_prose_pages() -> None:
    pages = [
        Page(page_number=1, markdown="Clean intro prose.", char_count=1200, confidence=1.0),
        Page(page_number=2, markdown="Table page.", char_count=1000, has_tables=True),
        Page(page_number=3, markdown="Clean methods prose.", char_count=1500, confidence=1.0),
        Page(page_number=4, markdown="Figure page.", char_count=900, has_figures=True),
        Page(page_number=5, markdown="Low conf page.", char_count=60, confidence=0.3),
        Page(page_number=6, markdown="Clean references.", char_count=2000, confidence=1.0),
    ]
    doc = Document(source_pdf=Path("paper.pdf"), backend_name="mineru", markdown="", pages=pages)
    issues = [
        QualityIssue(
            code="MINOR_INFO",
            message="Info only",
            severity=IssueSeverity.INFO,
            page_number=3,
        ),
        QualityIssue(
            code="SECTION_ORDER_ANOMALY",
            message="Out of order",
            severity=IssueSeverity.WARNING,
            page_number=6,
        ),
    ]

    flagged = PageReviewPolicy().flagged_pages(doc, issues)
    assert [page.page_number for page, _reasons in flagged] == [2, 4, 5, 6]


def test_surgical_edit_guardrail_blocks_rewriting_and_mass_deletion() -> None:
    page_md = "A" * 200 + " broken_ocr_word " + "B" * 200
    assert SelectiveVisionLlmReviewer._is_safe_surgical_edit(
        page_md, "broken_ocr_word", "fixed_ocr_word"
    )
    # Reject deleting a long prose block
    assert not SelectiveVisionLlmReviewer._is_safe_surgical_edit(page_md, "A" * 100, "")
    # Reject replacing nonexistent text
    assert not SelectiveVisionLlmReviewer._is_safe_surgical_edit(page_md, "not-present", "fixed")


def test_vision_reviewer_applies_surgical_fixes_and_enriches_metadata(
    sample_minimal_pdf: Path,
) -> None:
    class _StubClient(OpenAICompatibleClient):
        def __init__(self) -> None:
            super().__init__(
                LlmConfig(base_url="http://localhost:1234/v1", model="qwen/qwen3.5-9b")
            )
            self.calls: list[tuple[str, bool]] = []

        def resolve_model(self) -> str:
            return "qwen/qwen3.5-9b"

        def chat_vision(
            self,
            *,
            system_prompt: str,
            user_text: str,
            image_png_bytes: bytes | None = None,
        ) -> str:
            self.calls.append((user_text[:40], image_png_bytes is not None))
            if "bibliographic metadata" in system_prompt.lower():
                return json.dumps(
                    {
                        "title": "Edge Vision for Precision Livestock",
                        "authors": ["Smith, Alice", "Jones, Bob"],
                        "year": 2024,
                        "journal": "CVPR",
                        "doi": "10.1234/edge.2024.001",
                        "tags": ["computer-vision", "precision-livestock", "edge-ai"],
                    }
                )
            return (
                "<think>Found one OCR typo in table.</think>"
                '{"edits": [{"find": "Statisties", "replace": "Statistics", '
                '"reason": "Fix OCR typo in Table 1 header"}]}'
            )

    p1 = Page(
        page_number=1,
        markdown="# Edge Vision\n\n| Dataset | Statisties |\n|---|---|\n| A | 1 |",
        char_count=65,
        has_tables=True,
    )
    doc = Document(
        source_pdf=sample_minimal_pdf,
        backend_name="mineru",
        markdown=p1.markdown,
        pages=[p1],
        metadata=Metadata(title="Edge Vision for Precision Livestock"),
    )

    stub_client = _StubClient()
    reviewer = SelectiveVisionLlmReviewer(
        LlmConfig(base_url="http://localhost:1234/v1"),
        client=stub_client,
        page_renderer=PdfPageImageRenderer(max_dim=800),
    )

    reviewed_doc, edits = reviewer.review(doc, issues=[])
    assert "Statistics" in reviewed_doc.markdown
    assert "Statisties" not in reviewed_doc.markdown
    assert reviewed_doc.metadata.authors == ["Smith, Alice", "Jones, Bob"]
    assert reviewed_doc.metadata.journal == "CVPR"
    assert reviewed_doc.metadata.extra["suggested_tags"] == [
        "computer-vision",
        "precision-livestock",
        "edge-ai",
    ]
    assert len(edits) >= 4
    # Confirm PNG images were actually rendered from the PDF and sent
    assert all(has_image for _, has_image in stub_client.calls)


def test_pdf_page_image_renderer_outputs_valid_png(sample_minimal_pdf: Path) -> None:
    png_bytes = PdfPageImageRenderer(max_dim=400).render_page_png(sample_minimal_pdf, 1)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


def test_metadata_update_accepts_string_year_from_vision_model() -> None:
    meta = Metadata(title="Paper")
    edits = SelectiveVisionLlmReviewer._apply_metadata_updates(meta, {"year": "2019"})
    assert meta.year == 2019
    assert len(edits) == 1
    assert edits[0].field_or_section == "metadata.year"
