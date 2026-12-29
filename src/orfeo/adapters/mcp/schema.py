"""A tool's input schema checked with `jsonschema`, which the MCP SDK uses too (D-181).
No reference is ever fetched: given no registry, jsonschema still fetches a remote
`$ref` over HTTP (deprecated, not gone), so it is always given an empty one."""

from collections.abc import Mapping

from jsonschema import exceptions, validators
from referencing import Registry
from referencing.exceptions import Unresolvable

from orfeo.domain.mcp import Json

PROBLEM_LIMIT = 200
"""A problem quotes the value it is about, which may be long."""


class JsonSchemaCheck:
    """A `SchemaCheck` for any draft a schema names, 2020-12 when it names none. Formats
    are not checked: a server's `format` is a hint, not a promise."""

    def problems(self, schema: Mapping[str, Json], instance: Json) -> list[str]:
        document = dict(schema)
        kind = validators.validator_for(document, default=validators.Draft202012Validator)
        try:
            kind.check_schema(document)
            found = sorted(
                kind(document, registry=Registry()).iter_errors(instance),
                key=lambda error: [str(part) for part in error.absolute_path],
            )
        except exceptions.SchemaError:
            return ["the tool's input schema is not a JSON schema"]
        except Unresolvable:
            return ["the tool's input schema names a $ref outside itself"]
        return [_problem(error) for error in found]


def _problem(error: exceptions.ValidationError) -> str:
    where = ".".join(str(part) for part in error.absolute_path)
    message = (
        error.message
        if len(error.message) <= PROBLEM_LIMIT
        else f"{error.message[: PROBLEM_LIMIT - 1]}…"
    )
    return f"{where}: {message}" if where else message
