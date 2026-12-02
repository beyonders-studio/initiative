"""An account's cookie answer, and who can reach it.

The browser keeps its own copy — a visitor who has not signed in has no
account. These are about the copy that travels: what a second browser adopts,
and that it belongs to one account alone.
"""

from __future__ import annotations

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.user_cookie_consent import UserCookieConsent

CONSENT = "/api/v1/me/cookie-consent"
ME = "/api/v1/me"


async def test_an_answer_travels_to_the_next_browser(client, acting_user):
    """Nobody's answer is readable or writable without a session. An account
    that has never answered carries null, not an empty answer: one has not
    been asked, the other said no, and only the first is worth asking again.
    A category the app has no name for is refused. The stamp is the server's,
    so two browsers comparing their answers compare one clock. Answer once,
    and a browser that has never been asked adopts it instead of asking again.
    It is a settings row, not a history: changing your mind replaces it, and
    allowing nothing is an answer, not the absence of one."""
    assert (
        await client.put(CONSENT, json={"granted": [], "version": 1})
    ).status_code == 401

    actor = await acting_user()
    response = await client.get(ME, headers=actor.headers)
    assert response.status_code == 200, response.text
    assert response.json()["cookie_consent"] is None

    response = await client.put(
        CONSENT, json={"granted": ["telepathy"], "version": 1}, headers=actor.headers
    )
    assert response.status_code == 422

    first = await client.put(
        CONSENT,
        json={"granted": [], "version": 1, "decided_at": "1999-01-01T00:00:00Z"},
        headers=actor.headers,
    )
    saved = await client.put(
        CONSENT, json={"granted": ["analytics"], "version": 1}, headers=actor.headers
    )
    assert first.json()["decided_at"] > "2020"
    assert saved.json()["decided_at"] >= first.json()["decided_at"]
    assert saved.status_code == 200, saved.text
    assert saved.json()["granted"] == ["analytics"]
    assert saved.json()["version"] == 1
    carried = await client.get(ME, headers=actor.headers)
    assert carried.json()["cookie_consent"]["granted"] == ["analytics"]

    await client.put(
        CONSENT,
        json={"granted": ["analytics", "marketing"], "version": 1},
        headers=actor.headers,
    )
    withdrawn = await client.put(
        CONSENT, json={"granted": [], "version": 1}, headers=actor.headers
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["granted"] == []
    consent = (await client.get(ME, headers=actor.headers)).json()["cookie_consent"]
    assert consent is not None
    assert consent["granted"] == []


async def test_an_answer_belongs_to_one_account(
    client, session: AsyncSession, acting_user
):
    """Two accounts answering differently keep their own answers."""
    a = await acting_user()
    b = await acting_user()

    await client.put(
        CONSENT, json={"granted": ["analytics"], "version": 1}, headers=a.headers
    )
    await client.put(CONSENT, json={"granted": [], "version": 1}, headers=b.headers)

    assert (await client.get(ME, headers=a.headers)).json()["cookie_consent"][
        "granted"
    ] == ["analytics"]
    assert (await client.get(ME, headers=b.headers)).json()["cookie_consent"][
        "granted"
    ] == []
    rows = (await session.exec(select(UserCookieConsent))).all()
    assert {row.user_id for row in rows} >= {a.user.id, b.user.id}
