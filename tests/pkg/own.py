from bsonix import Document, Field


class Own(Document):
    x: Field[int]
