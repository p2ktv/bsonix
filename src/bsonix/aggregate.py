from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import TYPE_CHECKING, Any, Self, cast

from .expr import Expr, Filter, Query, Sort, compile_filters
from .quiet import guarded, guarded_iter, no_items, nothing, zero
from .session import current_session

if TYPE_CHECKING:
    from .document import Document
    from .model import Model


class Accumulator[T]:
    """A `$group` accumulator whose result has the type `T`."""

    __slots__ = ("op", "value")

    def __init__(self, op: str, value: object) -> None:
        self.op = op
        self.value = value

    def compile(self) -> Query:
        return {self.op: self.value}

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.value!r})"


def _ref(source: Expr[Any, Any]) -> str:
    return f"${source.key}"


class Sum[N: (int, float)](Accumulator[N]):
    """The sum of a number field, or of a constant per document: `Sum(1)` counts."""

    def __init__(self, source: Expr[N, Any] | N) -> None:
        super().__init__("$sum", _ref(source) if isinstance(source, Expr) else source)


class Count(Accumulator[int]):
    """The number of documents in the group."""

    def __init__(self) -> None:
        super().__init__("$sum", 1)


class Avg(Accumulator[float]):
    def __init__(self, source: Expr[int, Any] | Expr[float, Any] | Expr[int | float, Any]) -> None:
        super().__init__("$avg", _ref(source))


class Min[T](Accumulator[T]):
    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$min", _ref(source))


class Max[T](Accumulator[T]):
    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$max", _ref(source))


class First[T](Accumulator[T]):
    """The value of the first document in the group (sort before grouping)."""

    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$first", _ref(source))


class Last[T](Accumulator[T]):
    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$last", _ref(source))


class Push[T](Accumulator[list[T]]):
    """Every value of the group, as a list."""

    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$push", _ref(source))


class AddToSet[T](Accumulator[list[T]]):
    """The distinct values of the group, as a list."""

    def __init__(self, source: Expr[T, Any]) -> None:
        super().__init__("$addToSet", _ref(source))


class Aggregation[O: "Model"]:
    """An aggregation pipeline whose documents have the shape of `O`: the source model until `group()` or
    `project()` names a new one. Await `to_list()` or `first()`, or iterate it."""

    __slots__ = ("_output", "_reshaped", "_source", "_stages")

    def __init__(self, source: type[Document], output: type[O], stages: list[Query], *, reshaped: bool = False) -> None:
        self._source = source
        self._output = output
        self._stages = stages
        # `unwind()` and `stage()` change the shape without naming a model: reading models needs a `group()` or
        # `project()` after them.
        self._reshaped = reshaped

    @property
    def pipeline(self) -> list[Query]:
        """The stages as they are sent to MongoDB."""
        return list(self._stages)

    def match(self, *filters: Filter[O]) -> Self:
        return self._add({"$match": compile_filters(filters)})

    def sort(self, *keys: Sort[O] | Expr[Any, O]) -> Self:
        spec = {key.key: key.direction if isinstance(key, Sort) else 1 for key in keys}
        return self._add({"$sort": spec})

    def skip(self, count: int) -> Self:
        return self._add({"$skip": count})

    def limit(self, count: int) -> Self:
        return self._add({"$limit": count})

    def sample(self, size: int) -> Self:
        """A random sample of `size` documents."""
        return self._add({"$sample": {"size": size}})

    def unwind(self, source: Expr[list[Any], O], *, keep_empty: bool = False) -> Self:
        """One document per item of the list (follow with `group()` or `project()` to read models)."""
        stage: Query = {"path": _ref(source)}
        if keep_empty:
            stage["preserveNullAndEmptyArrays"] = True
        added = self._add({"$unwind": stage})
        added._reshaped = True
        return added

    def stage(self, stage: Mapping[str, Any]) -> Self:
        """A hand-written stage; the escape hatch for what bsonix doesn't model. Read it with `raw()` unless a
        `group()` or `project()` follows."""
        added = self._add(dict(stage))
        added._reshaped = True
        return added

    def group[R: Model](
        self,
        output: type[R],
        /,
        *,
        by: Expr[Any, O] | Mapping[str, Expr[Any, O]] | None,
        **accumulators: Accumulator[Any],
    ) -> Aggregation[R]:
        """Group by `by` (one field, several as `{output field: source field}`, or None for everything) into
        documents of `output`: a single `by` fills the output field of the same name, each accumulator the
        output field named by its keyword."""
        keys = _output_keys(output)
        if isinstance(by, Expr):
            by_names = {by.key.rsplit(".", 1)[-1]: by}
            group_id: object = _ref(by)
        elif by is None:
            by_names = {}
            group_id = None
        else:
            by_names = dict(by)
            group_id = {name: _ref(source) for name, source in by_names.items()}
        _check_covered(output, keys, [*by_names, *accumulators])
        group: Query = {"_id": group_id}
        project: Query = {}
        for name, accumulator in accumulators.items():
            group[keys[name]] = accumulator.compile()
            project[keys[name]] = 1
        for name in by_names:
            project[keys[name]] = "$_id" if isinstance(by, Expr) else f"$_id.{name}"
        if "_id" not in project:
            project["_id"] = 0
        stages = [*self._stages, {"$group": group}, {"$project": project}]
        return Aggregation(self._source, output, stages)

    def project[R: Model](self, output: type[R], /, **fields: Expr[Any, O]) -> Aggregation[R]:
        """Reshape into documents of `output`: each keyword names an output field and the source field it takes."""
        keys = _output_keys(output)
        _check_covered(output, keys, list(fields))
        project: Query = {keys[name]: _ref(source) for name, source in fields.items()}
        if "_id" not in project:
            project["_id"] = 0
        return Aggregation(self._source, output, [*self._stages, {"$project": project}])

    @guarded(no_items)
    async def to_list(self) -> list[O]:
        build = self._builder()
        return [build(raw) for raw in await self._cursor(self._stages)]

    @guarded(nothing)
    async def first(self) -> O | None:
        found = await self._cursor([*self._stages, {"$limit": 1}])
        return self._builder()(found[0]) if found else None

    @guarded(no_items)
    async def raw(self) -> list[dict[str, Any]]:
        """The documents as MongoDB returns them, whatever their shape."""
        return await self._cursor(self._stages)

    @guarded(zero)
    async def count(self) -> int:
        """The number of documents the pipeline produces."""
        found = await self._cursor([*self._stages, {"$count": "n"}])
        return cast("int", found[0]["n"]) if found else 0

    async def __aiter__(self) -> AsyncIterator[O]:
        build = self._builder()
        async for raw in guarded_iter(self, "aggregate", self._raw_items()):
            yield build(raw)

    async def _raw_items(self) -> AsyncIterator[dict[str, Any]]:
        cursor = await self._source.__bsonix_collection__().aggregate(self._stages, session=current_session())
        async for raw in cursor:
            yield raw

    def _add(self, stage: Query) -> Self:
        # A new object per step, so a shared base pipeline can be extended in several ways.
        return type(self)(self._source, self._output, [*self._stages, stage], reshaped=self._reshaped)

    def _builder(self) -> Any:  # noqa: ANN401
        if self._reshaped:
            raise TypeError("The pipeline changed the document shape: add group() or project(), or read raw()")
        return self._output.__bsonix_builder__(None)

    async def _cursor(self, stages: list[Query]) -> list[dict[str, Any]]:
        cursor = await self._source.__bsonix_collection__().aggregate(stages, session=current_session())
        return await cursor.to_list()


def _output_keys(output: type[Model]) -> dict[str, str]:
    return {attr: f.key for attr, f in output.__bsonix_fields__.items()}


def _check_covered(output: type[Model], keys: Mapping[str, str], names: list[str]) -> None:
    unknown = sorted(set(names) - set(keys))
    if unknown:
        raise TypeError(f"{output.__name__} has no fields {unknown}")
    missing = sorted(
        attr for attr, f in output.__bsonix_fields__.items() if attr not in names and not f.info.has_default
    )
    if missing:
        raise TypeError(f"{output.__name__} needs values for {missing}")
