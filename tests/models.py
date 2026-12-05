from __future__ import annotations

import datetime
import enum
from typing import Annotated, ClassVar, Literal

from bsonix import Document, EmbeddedDocument, Field, Ge, Index, Len, before_save, field, validator


class Kind(enum.Enum):
    WARN = "warn"
    NOTE = "note"


class Reason(EmbeddedDocument):
    mod: Field[int]
    text: Field[Annotated[str, Len(1, 100)]]


class Warn(Document, collection="warns"):
    guild: Field[int] = field(index=True)
    user: Field[int]
    warns: Field[Annotated[int, Ge(0)]] = field(default=0)
    kind: Field[Kind] = field(default=Kind.WARN)
    state: Field[Literal["open", "closed"]] = field(default="open")
    last: Field[datetime.datetime | None] = field(default=None)
    reasons: Field[list[Reason]] = field(default_factory=list)
    top: Field[Reason | None] = field(default=None)
    saved: Field[int] = field(default=0)

    class Meta:
        indexes: ClassVar[list[Index]] = [
            Index("guild", "user", unique=True),
            Index("last", ttl=datetime.timedelta(days=90)),
        ]

    @validator("warns")
    @classmethod
    def _cap(cls, value: int) -> int:
        return min(value, 100)

    @before_save
    def _count_saves(self) -> None:
        self.saved += 1


class Config(Document):
    id: Field[str] = field(key="_id")
    prefix: Field[str] = field(default="!")

    @before_save
    async def _lower(self) -> None:
        self.prefix = self.prefix.lower()
