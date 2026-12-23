"""What the transport accepts and returns.

Every key and every payload crosses this boundary as base64 in a string. The
server never interprets any of it: a payload is bytes it stores until somebody
collects them, and a key is bytes it hands to whoever is allowed to ask.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field

from app.models.platform.user import Presence
from app.schemas.base import DocumentedModel
from app.schemas.platform.user import ProfileDecorations

#: A Curve25519 or Ed25519 public key is 32 bytes, which is 44 base64
#: characters. The bound is on the encoded form because that is what arrives.
KEY_B64_LENGTH = 44
#: An Ed25519 signature is 64 bytes, 88 base64 characters.
SIGNATURE_B64_LENGTH = 88

#: One message. Anything larger is an attachment, which travels out of band.
MAX_PAYLOAD_BYTES = 64 * 1024
#: Base64 costs four characters per three bytes, plus padding.
MAX_PAYLOAD_B64 = (MAX_PAYLOAD_BYTES + 2) // 3 * 4

#: How many prekeys a device may publish. A client tops up toward this.
MAX_ONE_TIME_KEYS = 100

#: How many accounts may be on one group conversation.
#:
#: Fan-out means one ciphertext copy per destination device, so a message costs
#: its sender roughly (members x devices) KiB to upload. At 40 members and three
#: devices each that is ~119 KiB, which is about the most a line of text should
#: cost on mobile data. The number is above ordinary use on purpose -- a group
#: this size is already past where a direct message is the right thing.
MAX_GROUP_MEMBERS = 40


class DmOneTimeKeyUpload(DocumentedModel):
    key_id: str = Field(min_length=1, max_length=64)
    public_key: str = Field(min_length=1, max_length=KEY_B64_LENGTH)
    signature: str = Field(min_length=1, max_length=SIGNATURE_B64_LENGTH)
    """The publishing device's signature over the key."""
    fallback: bool = False
    """On a claim: whether this is the device's reusable fallback key, which is signed
    under its own tag. Ignored on upload."""


class DmDeviceRegistration(DocumentedModel):
    identity_key: str = Field(min_length=1, max_length=KEY_B64_LENGTH)
    fingerprint_key: str = Field(min_length=1, max_length=KEY_B64_LENGTH)
    signature: str = Field(min_length=1, max_length=SIGNATURE_B64_LENGTH)
    """The device's signature over its keys and account."""
    fallback_key: DmOneTimeKeyUpload
    """The reusable last-resort key, so a sender who arrives after the pool is drained
    can still open a session."""
    one_time_keys: list[DmOneTimeKeyUpload] = Field(
        default_factory=list, max_length=MAX_ONE_TIME_KEYS
    )
    # No label here. It is derived at registration from the request's own
    # user-agent, so it is a fact about the connection rather than a string the
    # client chose -- which is what the device list is more useful for, and what
    # keeps a name field out of a request body.


class DmOneTimeKeyBatch(DocumentedModel):
    device_id: uuid.UUID
    one_time_keys: list[DmOneTimeKeyUpload] = Field(
        min_length=1, max_length=MAX_ONE_TIME_KEYS
    )


class DmDeviceRead(DocumentedModel):
    """One of the caller's own devices, for the Security page."""

    id: uuid.UUID
    identity_key: str
    """This device's public identity key."""
    fingerprint_key: str
    signature: str
    label: str | None
    created_at: datetime
    last_seen_at: datetime
    one_time_key_count: int
    """How many unclaimed one-time keys it has left."""


class DmDevicesResponse(DocumentedModel):
    devices: list[DmDeviceRead]
    device_id: uuid.UUID | None = None
    """The device a registration created."""


class DmSessionKey(DocumentedModel):
    """What a sender needs to open a session with one device."""

    device_id: uuid.UUID
    identity_key: str
    fingerprint_key: str
    signature: str
    """The device's signature over its keys and account."""
    one_time_key: DmOneTimeKeyUpload | None = None
    """The key to open a session with."""


class DmSessionKeysRequest(DocumentedModel):
    """Which devices to claim for: the ones a sender has no session with yet.
    Every device of the account when absent."""

    device_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)


class DmOwnSessionKeysRequest(DmSessionKeysRequest):
    """Which device is asking, so it is left out of its own answer."""

    device_id: uuid.UUID


class DmSessionKeysResponse(DocumentedModel):
    user_id: int
    devices: list[DmSessionKey]


class DmConversationCreate(DocumentedModel):
    user_id: int = Field(ge=1)


class DmGroupCreate(DocumentedModel):
    user_ids: list[int] = Field(min_length=2, max_length=MAX_GROUP_MEMBERS)
    """Everybody else on it. The caller is on it and is not named here."""


class DmRosterCheckRequest(DocumentedModel):
    user_ids: list[int] = Field(max_length=MAX_GROUP_MEMBERS * 2)
    """Everybody else on the roster. The caller is counted and is not named here."""


class DmRosterCheckResponse(DocumentedModel):
    """Whether this roster could be proposed, and what is wrong if not.

    Asked while the roster is being built rather than only when it is
    submitted, so the answer arrives while somebody can still drop a name.
    """

    unreachable_pair: list[int] = []
    """The first two accounts found on the roster that cannot message each other; empty
    when there are none."""
    max_members: int = MAX_GROUP_MEMBERS
    """How many accounts one conversation may carry."""
    too_large: bool = False
    """Whether the roster as it stands is past that."""


class DmRosterMember(DocumentedModel):
    """One person on a conversation, as a client has to draw them.

    The public projection of an account and nothing else: what it is called,
    the picture, and what is worn around it. A real name is absent because a
    real name is a per-community disclosure and a conversation is outside every
    community.
    """

    user_id: int
    username: str
    discriminator: int
    avatar_url: str | None = None
    profile_decorations: ProfileDecorations = Field(default_factory=ProfileDecorations)
    presence: Presence = Presence.offline
    """How they are appearing now."""


class DmConversationRead(DocumentedModel):
    id: uuid.UUID
    other_user_id: int
    """For a pair, the other person. For a group, its lowest member id that is not the
    caller; read ``member_ids`` instead."""
    created_at: datetime
    kind: str = "direct"
    """``direct`` or ``group``."""
    member_ids: list[int] = []
    """Everybody on it except the caller, whether or not they have answered."""
    members: list[DmRosterMember] = []
    """The same people as profiles. Match them by ``user_id``: an account that has since
    gone has an id here and no profile."""
    pending: bool = False
    """Whether the caller still has to answer their invitation. Never for a pair."""


class DmConversationsResponse(DocumentedModel):
    conversations: list[DmConversationRead]


class DmOutboundMessage(DocumentedModel):
    recipient_device_id: uuid.UUID
    message_type: int = Field(ge=0, le=1)
    """Olm's own framing: 0 is a pre-key message, 1 continues a session."""
    payload: str = Field(min_length=1, max_length=MAX_PAYLOAD_B64)


class DmSendRequest(DocumentedModel):
    messages: list[DmOutboundMessage] = Field(min_length=1, max_length=64)
    silent: bool = False
    """Deliver without a notification, for a message that only reports that something
    was collected or read."""
    wake_own_devices: bool = False
    """Also wake the sender's own other devices with a push, for a message one of them
    has to answer."""


class DmSendResponse(DocumentedModel):
    accepted: int
    """How many messages the server took: all of them, or the request failed."""
    queue_full_for: list[int] = []
    """Members whose mailbox was too full to take this. Send it to them again later."""


class DmQueueItemRead(DocumentedModel):
    id: int
    conversation_id: uuid.UUID
    message_type: int
    payload: str
    created_at: datetime


class DmQueueResponse(DocumentedModel):
    items: list[DmQueueItemRead]
    more: bool = False
    """Another page follows the last item."""


class DmQueueAck(DocumentedModel):
    device_id: uuid.UUID
    message_ids: list[int] = Field(min_length=1, max_length=500)


#: The longest verification message a client sends. The largest is a handful of
#: base64 keys and MACs in JSON, well under this.
MAX_VERIFICATION_BODY = 4096


class DmVerificationSend(DocumentedModel):
    """One message of a verification, from one of the caller's devices to
    another of them. ``body`` is the client's own JSON, relayed as-is."""

    device_id: uuid.UUID
    to_device_id: uuid.UUID
    body: str = Field(min_length=1, max_length=MAX_VERIFICATION_BODY)


class DmVerificationMessage(DocumentedModel):
    id: int
    sender_device_id: uuid.UUID
    body: str
    created_at: datetime


class DmVerificationInbox(DocumentedModel):
    items: list[DmVerificationMessage]
