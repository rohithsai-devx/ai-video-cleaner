"""A message queues one turn; a second message waits, and steer joins the running turn."""

import pytest

from app.shared import db
from app.shared.config import get_settings
from tests.factories import _user

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_message_queues_one_turn_and_steer_joins_it(client) -> None:
    headers = await _user(client)
    created = await client.post("/videos", json={"title": "Chat"}, headers=headers)
    assert created.status_code == 201, created.text
    video = created.json()["video_id"]
    chat = await client.post(f"/videos/{video}/chats", headers=headers)
    assert chat.status_code == 201, chat.text
    chat_id = chat.json()["chat_id"]
    listed = await client.get(f"/videos/{video}/chats", headers=headers)
    assert [item["chat_id"] for item in listed.json()] == [chat_id]

    first = await client.post(f"/chats/{chat_id}/messages", json={"text": "Cut the pause."}, headers=headers)
    assert first.status_code == 202, first.text
    turn_id = first.json()["turn_id"]
    again = await client.post(f"/chats/{chat_id}/messages", json={"text": "Again."}, headers=headers)
    assert again.status_code == 409 and again.json()["code"] == "turn_running"
    assert again.json()["turn_id"] == turn_id
    steer = await client.post(
        f"/chats/{chat_id}/messages",
        json={"text": "Do the pause first.", "steer": True},
        headers=headers,
    )
    assert steer.status_code == 202 and steer.json()["turn_id"] == turn_id
    saved = await client.get(f"/chats/{chat_id}/events", headers=headers)
    assert [event["type"] for event in saved.json()] == ["user", "user"]
    assert saved.json()[1]["data"]["steer"] is True
    stopped = await client.post(f"/turns/{turn_id}/stop", headers=headers)
    assert stopped.status_code == 202

    settings = get_settings()
    assert settings.database_url_relay
    async with await db.connect_as(settings.database_url_relay, db.RELAY_ROLE) as relay:
        row = await (
            await relay.execute(
                "select payload from outbox where video_id = %s and queue = 'agent'",
                (video,),
            )
        ).fetchone()
    assert row is not None and row["payload"]["job_id"] == turn_id


async def test_new_chat_keeps_the_old_one_and_the_live_turn_stays_per_video(client) -> None:
    headers = await _user(client)
    video = (await client.post("/videos", json={"title": "Two chats"}, headers=headers)).json()["video_id"]
    first = (await client.post(f"/videos/{video}/chats", headers=headers)).json()["chat_id"]
    sent = await client.post(f"/chats/{first}/messages", json={"text": "Cut the pause."}, headers=headers)
    assert sent.status_code == 202, sent.text

    second = await client.post(f"/videos/{video}/chats", headers=headers)
    assert second.status_code == 201, second.text
    second_id = second.json()["chat_id"]
    listed = (await client.get(f"/videos/{video}/chats", headers=headers)).json()
    assert [item["chat_id"] for item in listed] == [first, second_id]
    old = (await client.get(f"/chats/{first}/events", headers=headers)).json()
    assert [e["data"]["text"] for e in old] == ["Cut the pause."]
    assert (await client.get(f"/chats/{second_id}/events", headers=headers)).json() == []

    # The first chat's turn is still live: the new chat can neither start a turn nor steer that one.
    for steer in (False, True):
        r = await client.post(
            f"/chats/{second_id}/messages", json={"text": "Hi", "steer": steer}, headers=headers
        )
        assert r.status_code == 409 and r.json()["code"] == "turn_running", r.text
        assert r.json()["turn_id"] == sent.json()["turn_id"] and r.json()["chat_id"] == first
    assert (await client.get(f"/chats/{second_id}/events", headers=headers)).json() == []
