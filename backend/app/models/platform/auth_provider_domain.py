from sqlalchemy import Column, ForeignKey, Integer, String
from sqlmodel import Field, SQLModel


class AuthProviderDomain(SQLModel, table=True):
    """An email domain an auth provider speaks for.

    Only on a domain listed here does the provider's ``email_verified`` prove
    an address: it can link a sign-in to the account holding that address, and
    the addresses it brings are recorded proved. On any other domain they are
    recorded unproved. One provider per domain, so two providers never both
    speak for one mailbox. Read and written only by the system engine, beside
    the provider row it belongs to.
    """

    __tablename__ = "auth_provider_domains"

    #: Lowercase, as the address's own part after the ``@`` is compared.
    domain: str = Field(sa_column=Column(String(253), primary_key=True))
    provider_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("auth_providers.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
