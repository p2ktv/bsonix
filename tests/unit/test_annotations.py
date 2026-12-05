# No `from __future__ import annotations` here: on Python 3.14 these models take the lazy annotation path.
from bsonix import Document, EmbeddedDocument, Field, field


class Thread(Document, collection="threads"):
    title: Field[str]
    last: Field["Post | None"] = field(default=None)


class Post(EmbeddedDocument):
    author: Field[int]


def test_forward_reference_to_a_later_model() -> None:
    t = Thread(title="hi", last=Post(author=1))
    assert isinstance(t.last, Post)
    assert t.last.author == 1
    assert Thread.__bsonix_collection_name__ == "threads"


def test_default_collection_name_is_snake_case() -> None:
    class AuditLogEntry(Document):
        action: Field[str]

    assert AuditLogEntry.__bsonix_collection_name__ == "audit_log_entry"
