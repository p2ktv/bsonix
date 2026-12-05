# Raw JSON in a field, as `json.loads` returns it. Generated TypedDicts and schemas keep the names.
type JsonValue = dict[str, JsonValue] | list[JsonValue] | str | int | float | bool | None
type JsonObject = dict[str, JsonValue]
