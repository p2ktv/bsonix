from bsonix import Document, EmbeddedDocument, Field, field


class Place(EmbeddedDocument):
    user: Field[str]
    score: Field[int]


class Contest(Document, collection="contests"):
    results: Field[list[Place] | None] = field(default=None)
    winner: Field[Place | None] = field(default=None)


def test_optional_list_of_embedded_reads_as_models() -> None:
    contest = Contest.from_raw({"results": [{"user": "a", "score": 2}], "winner": {"user": "a", "score": 2}})
    assert contest.results is not None
    assert [(place.user, place.score) for place in contest.results] == [("a", 2)]
    assert contest.winner is not None and contest.winner.score == 2


def test_optional_embedded_stays_none() -> None:
    contest = Contest.from_raw({"results": None})
    assert contest.results is None
    assert contest.winner is None
