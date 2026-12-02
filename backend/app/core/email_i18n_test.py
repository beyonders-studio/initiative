"""Unit tests for the JSON-based translation loader."""

from app.core.email_i18n import email_t, translate
from app.core.notification_categories import NotificationCategory


def test_translate_reads_its_namespace_and_locale():
    """The email namespace is the default and holds rich email copy (subject,
    title and body); the notifications namespace holds terse push copy (title
    and body). A locale with no files falls back to English, a key missing
    everywhere reads as itself, and a count picks the plural."""
    assert translate("verification.subject", "en") == "Verify your Initiative account"
    # The email namespace carries subject + title + body for a notification.
    assert translate("event.invitation.subject", "en", event="Raid Night") == (
        "You're invited: Raid Night"
    )
    assert (
        translate(
            "event.invitation.body",
            "en",
            organizer="Ada",
            event="Raid Night",
            when="tonight",
        )
        == "<strong>Ada</strong> invited you to <strong>Raid Night</strong> (<strong>tonight</strong>)."
    )
    # The notifications namespace carries only title + body, worded for push.
    assert (
        translate("event.invitation.title", "en", namespace="notifications")
        == "New event invitation"
    )
    assert (
        translate(
            "event.invitation.body",
            "en",
            namespace="notifications",
            event="Raid",
            when="8pm",
        )
        == "Raid (8pm)"
    )
    assert (
        translate("comment.reply.title", "es", namespace="notifications")
        == "Respuesta a tu comentario"
    )
    assert (
        translate(
            "mention.task.body",
            "fr",
            namespace="notifications",
            actor="Léa",
            task="Donjon",
            context="Quête",
        )
        == "Léa a mentionné Donjon dans Quête"
    )
    body = translate(
        "accessGrant.approved.body",
        "fr",
        namespace="notifications",
        guild="Guilde",
        level=translate("accessGrant.levelReadWrite", "fr", namespace="notifications"),
    )
    assert body == "Votre accès en lecture-écriture à Guilde a été approuvé"
    assert email_t("verification.subject", "fr") == "Vérifiez votre compte Initiative"
    # ``zz`` has no locale files at all, so it must fall back to English
    # rather than surfacing the raw key.
    assert (
        translate("event.reminder.title", "zz", namespace="notifications")
        == "Upcoming event"
    )
    assert translate("event.nope.missing", "en", namespace="notifications") == (
        "event.nope.missing"
    )
    one = translate("overdue.body", "en", count=1)
    other = translate("overdue.body", "en", count=3)
    assert one == "You have <strong>1</strong> overdue task:"
    assert other == "You have <strong>3</strong> overdue tasks:"


def test_only_the_email_namespace_escapes_interpolated_values():
    """A display name containing markup must render as literal text inside the
    HTML email body — the template's own <strong> tags stay intact, only the
    substituted VALUE is escaped. Plain-text contexts (subjects, textBody) opt
    out per call, and push copy is plain text rendered by the OS, never HTML."""
    # A display name containing markup must render as
    # literal text inside the HTML email body — the template's own <strong>
    # tags stay intact, only the substituted VALUE is escaped.
    body = translate(
        "event.invitation.body",
        "en",
        organizer='<a href="https://phish.example">Reset your password</a>',
        event="Raid Night",
        when="tonight",
    )
    assert (
        "&lt;a href=&quot;https://phish.example&quot;&gt;Reset your password&lt;/a&gt;"
        in body
    )
    assert '<a href="https://phish.example">' not in body
    assert body.startswith("<strong>")  # template markup untouched
    # Plain-text contexts (subjects, textBody) opt out per call.
    assert (
        translate(
            "event.invitation.subject", "en", event="Tom & Jerry <night>", escape=False
        )
        == "You're invited: Tom & Jerry <night>"
    )
    # Push copy is plain text rendered by the OS, never HTML.
    assert (
        translate(
            "event.invitation.body",
            "en",
            namespace="notifications",
            event="Tom & Jerry",
            when="8pm",
        )
        == "Tom & Jerry (8pm)"
    )


def test_every_digest_category_and_reason_has_copy_in_every_locale():
    """A digest groups by category, so a category with no heading would print
    its own key at somebody. The registry is the list; this is the check that
    the four locales keep up with it."""
    missing = []
    for locale in ("en", "de", "es", "fr"):
        for category in NotificationCategory:
            key = f"digest.category.{category.value}"
            if email_t(key, locale=locale) == key:
                missing.append((locale, key))
        for reason in ("hourly", "daily", "weekly", "away", "recent"):
            title = f"digest.{reason}.title"
            if email_t(title, locale=locale) == title:
                missing.append((locale, title))
            subject = email_t(f"digest.{reason}.subject", locale=locale, count=2)
            if subject == f"digest.{reason}.subject" or "2" not in subject:
                missing.append((locale, f"digest.{reason}.subject"))
    assert not missing, missing
