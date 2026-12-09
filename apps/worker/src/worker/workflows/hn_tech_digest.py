"""Hacker News tech-industry digest: fetch the front page, keep tech-industry
stories only, email a summary digest to the user with a short podcast-style
audio brief attached.

Runs on behalf of the triggering user: the Gmail connector resolves that user's
credentials, and the Mistral API calls (summarisation, TTS) are billed to the
same identity. Start it manually from Studio; it is not a scheduled workflow.
"""

import base64
import html as html_module
import json
from datetime import timedelta

import pydantic
import mistralai.workflows as workflows
from mistralai.workflows import Depends
from mistralai.workflows.plugins.mistralai import (
    ChatCompletionRequest,
    SystemMessage,
    UserMessage,
    chat_parse_to_model,
    get_mistral_client,
)
from mistralai.workflows.plugins.mistralai.connectors import (
    ToolCallClient,
    connector,
    uses_connectors,
)

gmail_connector = connector("gmail")

HN_FRONT_PAGE_URL = "https://hn.algolia.com/api/v1/search"
HN_FRONT_PAGE_PARAMS = {"tags": "front_page", "hitsPerPage": "50"}
DIGEST_MODEL = "mistral-medium-latest"
TTS_MODEL = "voxtral-mini-tts-3-0"
TTS_VOICE_ID = "voice_485"  # Rob, US English male
AUDIO_FILENAME = "hn-tech-digest.mp3"

EDITOR_INSTRUCTIONS = """You are the editor of a daily tech-industry newsletter.
From the Hacker News front-page stories given to you, select ONLY tech industry
news: tech companies, products and launches, funding and M&A, chip and AI
infrastructure, developer platforms, cybersecurity incidents, and regulation
that directly affects the tech industry.
Exclude: personal blogs, essays and opinion posts, tutorials and show-and-tell
projects, career and salary discussions, academic papers without an industry
angle, and anything not about the tech industry.
For each selected story write a one to two sentence factual summary.
Then write a podcast script of 180 to 220 words: a warm one-line welcome, the
headlines with one sentence each, and a short sign-off. Plain spoken English,
no markup, no stage directions."""

PODCAST_MAX_WORDS = 260


class HnStory(pydantic.BaseModel):
    object_id: str
    title: str
    url: str | None = None
    points: int = 0
    num_comments: int = 0


class DigestStory(pydantic.BaseModel):
    title: str
    url: str
    points: int = 0
    summary: str


class DigestPlan(pydantic.BaseModel):
    subject: str
    stories: list[DigestStory]
    podcast_script: str


class DigestInput(pydantic.BaseModel):
    recipient_email: str = "kadizaoui85@gmail.com"
    max_stories: int = pydantic.Field(default=8, ge=1, le=15)


class DigestOutput(pydantic.BaseModel):
    subject: str
    recipient_email: str
    stories_selected: int
    audio_bytes: int
    email_message_id: str | None = None
    email_thread_id: str | None = None


async def fetch_front_page_impl() -> list[HnStory]:
    import httpx

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(HN_FRONT_PAGE_URL, params=HN_FRONT_PAGE_PARAMS)
        response.raise_for_status()
        hits = response.json().get("hits", [])
    return [
        HnStory(
            object_id=hit.get("objectID", ""),
            title=hit.get("title") or "",
            url=hit.get("url"),
            points=hit.get("points") or 0,
            num_comments=hit.get("num_comments") or 0,
        )
        for hit in hits
        if hit.get("title")
    ]


async def compose_digest_impl(stories: list[HnStory], max_stories: int) -> DigestPlan:
    lines = [
        f"- {story.title} | {story.url or 'https://news.ycombinator.com/item?id=' + story.object_id}"
        f" | {story.points} points, {story.num_comments} comments"
        for story in stories
    ]
    request = ChatCompletionRequest(
        model=DIGEST_MODEL,
        messages=[
            SystemMessage(content=EDITOR_INSTRUCTIONS),
            UserMessage(
                content=(
                    f"Select at most {max_stories} tech-industry stories.\n\n"
                    + "\n".join(lines)
                )
            ),
        ],
    )
    return await chat_parse_to_model(DigestPlan, request)


async def tts_audio_b64_impl(script: str) -> tuple[bytes, str]:
    client = get_mistral_client()
    response = await client.audio.speech.complete(
        model=TTS_MODEL,
        input=script,
        voice_id=TTS_VOICE_ID,
        response_format="mp3",
    )
    audio_data = response.audio_data
    if isinstance(audio_data, str):
        return base64.b64decode(audio_data), "audio/mpeg"
    return base64.b64encode(audio_data), "audio/mpeg"


async def gmail_send_impl(gmail: ToolCallClient, arguments: dict) -> dict:
    result = await gmail.call_tool(tool_name="send_email", arguments=arguments)
    text = result["content"][0]["text"]
    parsed = json.loads(text) if isinstance(text, str) else text
    return parsed if isinstance(parsed, dict) else {}


def build_email_html(plan: DigestPlan) -> str:
    items = []
    for story in plan.stories:
        url = html_module.escape(story.url)
        title = html_module.escape(story.title)
        summary = html_module.escape(story.summary)
        items.append(
            f'<li><p><a href="{url}"><strong>{title}</strong></a>'
            f" &middot; {story.points} points</p><p>{summary}</p></li>"
        )
    return (
        "<h2>Hacker News tech digest</h2>"
        f"<p>{len(plan.stories)} tech-industry stories from today's front page.</p>"
        f"<ol>{''.join(items)}</ol>"
        "<p>The attached <code>hn-tech-digest.mp3</code> is a short audio brief of the same headlines.</p>"
    )


def build_plain_text_body(plan: DigestPlan) -> str:
    lines = [
        f"{index}. {story.title} ({story.points} points)\n   {story.url}\n   {story.summary}"
        for index, story in enumerate(plan.stories, start=1)
    ]
    return "\n\n".join(lines)


@workflows.activity(
    name="hn-fetch-front-page", start_to_close_timeout=timedelta(seconds=60)
)
async def fetch_hn_front_page() -> list[HnStory]:
    return await fetch_front_page_impl()


@workflows.activity(
    name="hn-compose-digest", start_to_close_timeout=timedelta(seconds=180)
)
async def compose_digest(stories: list[HnStory], max_stories: int) -> DigestPlan:
    return await compose_digest_impl(stories, max_stories)


@workflows.activity(
    name="hn-send-digest-email", start_to_close_timeout=timedelta(seconds=240)
)
async def send_digest_email(
    plan: DigestPlan,
    recipient_email: str,
    gmail: ToolCallClient = Depends(gmail_connector),
) -> DigestOutput:
    audio_bytes, mime_type = await tts_audio_b64_impl(plan.podcast_script)
    sent = await gmail_send_impl(
        gmail,
        {
            "to": [recipient_email],
            "subject": plan.subject,
            "body": build_plain_text_body(plan),
            "htmlBody": build_email_html(plan),
            "attachments": [
                {
                    "content": base64.b64encode(audio_bytes).decode(),
                    "filename": AUDIO_FILENAME,
                    "mimeType": mime_type,
                }
            ],
        },
    )
    return DigestOutput(
        subject=plan.subject,
        recipient_email=recipient_email,
        stories_selected=len(plan.stories),
        audio_bytes=len(audio_bytes),
        email_message_id=sent.get("id"),
        email_thread_id=sent.get("threadId"),
    )


@workflows.workflow.define(name="hn-tech-digest", on_behalf_of=True)
@uses_connectors(gmail_connector)
class HnTechDigestWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, input: DigestInput) -> DigestOutput:
        stories = await fetch_hn_front_page()
        plan = await compose_digest(stories=stories, max_stories=input.max_stories)
        return await send_digest_email(plan=plan, recipient_email=input.recipient_email)
