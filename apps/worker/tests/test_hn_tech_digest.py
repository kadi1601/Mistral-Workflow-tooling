"""End-to-end test of the HN tech digest workflow with every external effect mocked."""

import asyncio
import base64
from datetime import timedelta

import pytest
from mistralai.workflows.testing import create_test_worker

import worker.workflows.hn_tech_digest as mod

WORKFLOW_EXECUTION_TIMEOUT = timedelta(seconds=30)

FAKE_MP3 = base64.b64encode(b"ID3fake-mp3-bytes").decode()

STORIES = [
    mod.HnStory(
        object_id="1",
        title="Chipmaker ships next-gen AI accelerator",
        url="https://example.com/a",
        points=300,
        num_comments=120,
    ),
    mod.HnStory(
        object_id="2",
        title="My hobby blog post about bread",
        url="https://example.com/b",
        points=50,
        num_comments=10,
    ),
]

PLAN = mod.DigestPlan(
    subject="HN tech digest: 1 story",
    stories=[
        mod.DigestStory(
            title="Chipmaker ships next-gen AI accelerator",
            url="https://example.com/a",
            points=300,
            summary="A major chipmaker began shipping its next-generation accelerator.",
        )
    ],
    podcast_script=" ".join(["word"] * 200),
)

sent_messages: list[dict] = []


@pytest.fixture(autouse=True)
def _reset_sent():
    sent_messages.clear()


@pytest.fixture(autouse=True)
def _mock_external_effects(monkeypatch: pytest.MonkeyPatch):
    async def fake_fetch() -> list[mod.HnStory]:
        return STORIES

    async def fake_compose(
        stories: list[mod.HnStory], max_stories: int
    ) -> mod.DigestPlan:
        assert max_stories >= 1
        return PLAN

    async def fake_tts(script: str) -> tuple[bytes, str]:
        assert 0 < len(script.split()) <= mod.PODCAST_MAX_WORDS + 100
        return b"ID3fake-mp3-bytes", "audio/mpeg"

    async def fake_send(gmail, arguments: dict) -> dict:
        sent_messages.append(arguments)
        return {"id": "msg-1", "threadId": "th-1"}

    monkeypatch.setattr(mod, "fetch_front_page_impl", fake_fetch)
    monkeypatch.setattr(mod, "compose_digest_impl", fake_compose)
    monkeypatch.setattr(mod, "tts_audio_b64_impl", fake_tts)
    monkeypatch.setattr(mod, "gmail_send_impl", fake_send)


async def test_digest_sends_email_with_audio_attachment(temporal_env) -> None:
    async with create_test_worker(
        temporal_env,
        workflows=[mod.HnTechDigestWorkflow],
        activities=[mod.fetch_hn_front_page, mod.compose_digest, mod.send_digest_email],
    ):
        handle = await temporal_env.client.start_workflow(
            "hn-tech-digest",
            {"recipient_email": "reader@example.com", "max_stories": 8},
            id="test-hn-tech-digest",
            task_queue="test-task-queue",
            execution_timeout=WORKFLOW_EXECUTION_TIMEOUT,
        )
        result = await asyncio.wait_for(handle.result(), timeout=15)

    assert result["subject"] == PLAN.subject
    assert result["stories_selected"] == 1
    assert result["audio_bytes"] == len(b"ID3fake-mp3-bytes")
    assert result["email_message_id"] == "msg-1"
    assert len(sent_messages) == 1
    message = sent_messages[0]
    assert message["to"] == ["reader@example.com"]
    assert message["attachments"][0]["mimeType"] == "audio/mpeg"
    assert (
        base64.b64decode(message["attachments"][0]["content"]) == b"ID3fake-mp3-bytes"
    )
    assert "Chipmaker" in message["htmlBody"]
