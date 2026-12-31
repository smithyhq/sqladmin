from __future__ import annotations

import csv
import decimal
import enum
import inspect
import io
import json
import math
import os
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Callable, Generator, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from pathlib import Path
from typing import (
    Any,
    TypeVar,
    get_args,
    get_origin,
)

import anyio
from sqlalchemy import Column
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import types as sa_types
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import RelationshipProperty
from starlette.datastructures import MultiDict

from sqladmin._types import MODEL_PROPERTY, SESSION_MAKER, StrEnum

T = TypeVar("T")

_filename_ascii_strip_re = re.compile(r"[^A-Za-z0-9_.-]")
_windows_device_files = (
    "CON",
    "AUX",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "LPT1",
    "LPT2",
    "LPT3",
    "PRN",
    "NUL",
)

standard_duration_re = re.compile(
    r"^"
    r"(?:(?P<days>-?\d+) (days?, )?)?"
    r"(?P<sign>-?)"
    r"((?:(?P<hours>\d+):)(?=\d+:\d+))?"
    r"(?:(?P<minutes>\d+):)?"
    r"(?P<seconds>\d+)"
    r"(?:[\.,](?P<microseconds>\d{1,6})\d{0,6})?"
    r"$"
)

# Support the sections of ISO 8601 date representation that are accepted by timedelta
iso8601_duration_re = re.compile(
    r"^(?P<sign>[-+]?)"
    r"P"
    r"(?:(?P<days>\d+([\.,]\d+)?)D)?"
    r"(?:T"
    r"(?:(?P<hours>\d+([\.,]\d+)?)H)?"
    r"(?:(?P<minutes>\d+([\.,]\d+)?)M)?"
    r"(?:(?P<seconds>\d+([\.,]\d+)?)S)?"
    r")?"
    r"$"
)

# Support PostgreSQL's day-time interval format, e.g. "3 days 04:05:06". The
# year-month and mixed intervals cannot be converted to a timedelta and thus
# aren't accepted.
postgres_interval_re = re.compile(
    r"^"
    r"(?:(?P<days>-?\d+) (days? ?))?"
    r"(?:(?P<sign>[-+])?"
    r"(?P<hours>\d+):"
    r"(?P<minutes>\d\d):"
    r"(?P<seconds>\d\d)"
    r"(?:\.(?P<microseconds>\d{1,6}))?"
    r")?$"
)


def prettify_class_name(name: str) -> str:
    return re.sub(r"(?<=.)([A-Z])", r" \1", name)


def slugify_class_name(name: str) -> str:
    dashed = re.sub("(.)([A-Z][a-z]+)", r"\1-\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1-\2", dashed).lower()


def slugify_action_name(name: str) -> str:
    if not re.search(r"^[A-Za-z0-9 \-_]+$", name):
        raise ValueError(
            "name must be non-empty and contain only allowed characters"
            " - use `label` for more expressive names"
        )

    return re.sub(r"[_ ]", "-", name).lower()


def secure_filename(filename: str) -> str:
    """Ported from Werkzeug.

    Pass it a filename and it will return a secure version of it. This
    filename can then safely be stored on a regular file system and passed
    to :func:`os.path.join`. The filename returned is an ASCII only string
    for maximum portability.
    On windows systems the function also makes sure that the file is not
    named after one of the special device files.
    """
    filename = unicodedata.normalize("NFKD", filename)
    filename = filename.encode("ascii", "ignore").decode("ascii")

    for sep in os.path.sep, os.path.altsep:
        if sep:
            filename = filename.replace(sep, " ")
    filename = str(_filename_ascii_strip_re.sub("", "_".join(filename.split()))).strip(
        "._"
    )

    # on nt a couple of special files are present in each folder.  We
    # have to ensure that the target file is not such a filename.  In
    # this case we prepend an underline
    if (
        os.name == "nt"
        and filename
        and filename.split(
            ".",
            maxsplit=1,
        )[0].upper()
        in _windows_device_files
    ):
        filename = f"_{filename}"  # pragma: no cover

    return filename


def is_http_url(value: Any) -> bool:
    """Return True if value is an http(s) URL."""
    return isinstance(value, str) and value.startswith(("http://", "https://"))


async def value_is_filepath(value: Any) -> bool:
    """Check if a value is a filepath, off the event loop."""
    return isinstance(value, str) and await anyio.Path(value).is_file()


def resolve_storage_path(value: Any) -> str | None:
    """Return filesystem path for a stored file value."""
    if value is None:
        return None
    if hasattr(value, "path"):
        return str(value.path)
    if isinstance(value, str):
        return value
    return str(value)


def get_column_storage_roots(column: Column) -> list[Path]:
    """Return allowed filesystem roots for a SQLAlchemy file column."""
    roots: list[Path] = []
    col_type = column.type
    storage = getattr(col_type, "storage", None)
    if storage is not None:
        storage_path = getattr(storage, "_path", None)
        if storage_path is not None:
            roots.append(Path(storage_path).resolve())
    return roots


def validate_servable_file_path(path: str, allowed_roots: Sequence[Path]) -> Path:
    """Resolve and validate a local file path against allowed storage roots."""
    if "\x00" in path:
        raise ValueError("Invalid path")

    # No storage root means no directory to serve from, e.g. a plain String
    # column: never fall back to the working directory.
    if not allowed_roots:
        raise ValueError("File path not allowed")

    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise ValueError("File not found")

    for root in allowed_roots:
        root_resolved = Path(root).expanduser().resolve()
        try:
            resolved.relative_to(root_resolved)
            return resolved
        except ValueError:
            continue

    raise ValueError("File path not allowed")


def file_display_label(value: Any) -> str:
    """Human-readable label for a file or URL value."""
    if value is None:
        return ""
    if hasattr(value, "name") and value.name:
        return str(value.name)
    if is_http_url(value):
        return value.rsplit("/", 1)[-1] or value
    if isinstance(value, str):
        return get_filename_from_path(value)
    return str(value)


def get_filename_from_path(path: str) -> str:
    """Get filename from path."""
    return os.path.basename(path)


class Writer(ABC):
    """https://docs.python.org/3/library/csv.html#writer-objects"""

    @abstractmethod
    def writerow(self, row: list[str]) -> None:
        pass  # pragma: no cover

    @abstractmethod
    def writerows(self, rows: list[list[str]]) -> None:
        pass  # pragma: no cover

    @property
    @abstractmethod
    def dialect(self) -> csv.Dialect:
        pass  # pragma: no cover


class _PseudoBuffer:
    """An object that implements just the write method of the file-like
    interface.
    """

    encoding = "utf-8"

    def write(self, value: T) -> bytes:
        return str(value).encode(self.encoding)


def stream_to_csv(
    callback: Callable[[Writer], AsyncGenerator[T, None]],
) -> Generator[T, None, None]:
    """Function that takes a callable (that yields from a CSV Writer), and
    provides it a writer that streams the output directly instead of
    storing it in a buffer. The direct output stream is intended to go
    inside a `starlette.responses.StreamingResponse`.

    Loosely adapted from here:

    https://docs.djangoproject.com/en/1.8/howto/outputting-csv/
    """
    writer = csv.writer(_PseudoBuffer())
    return callback(writer)  # type: ignore


class CsvRow(MultiDict):
    """A parsed CSV record with the first physical line it starts on."""

    def __init__(self, line: int) -> None:
        super().__init__()
        self.line = line


def parse_csv(
    csv_content: bytes, columns: list[str], delimiter: str = ","
) -> list[MultiDict]:
    if csv_content[:3] == b"\xef\xbb\xbf":
        csv_content = csv_content[3:]
    try:
        _csv_content = csv_content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file must be UTF-8 encoded.") from exc

    reader = csv.reader(io.StringIO(_csv_content, newline=""), delimiter=delimiter)
    fieldnames: list[str] = []
    for header in reader:
        if header:
            fieldnames = header
            break
    if not fieldnames:
        raise ValueError("CSV file is missing a header row.")

    missing_columns = [column for column in columns if column not in fieldnames]
    if missing_columns:
        raise ValueError(
            "CSV file is missing required column(s): "
            + ", ".join(missing_columns)
            + "."
        )

    result: list[MultiDict] = []
    while True:
        # line_num is the last physical line consumed, so +1 is the first
        # line of the next record (csv.reader reads lazily).
        line = reader.line_num + 1
        values = next(reader, None)
        if values is None:
            break
        if not values:
            continue  # blank line
        md = CsvRow(line=line)
        for column, value in zip_longest(fieldnames, values):
            if column is None or column not in columns:
                continue
            md.append(column, value)
        result.append(md)
    return result


def get_primary_keys(model: Any) -> tuple[Column, ...]:
    return tuple(sa_inspect(model).mapper.primary_key)


def get_attr_key_for_column(entity: Any, column: Any) -> str:
    """Return the mapped attribute name for ``column`` on ``entity``.

    Use this instead of ``column.name`` or ``column.key``: both of those give
    the database column name, which differs from the Python attribute when a
    column is mapped under another name, e.g. ``id_ = Column("id", ...)``.

    ``entity`` may be a mapped class, an ``aliased()`` class or a ``Mapper``.
    Raises ``sqlalchemy.orm.exc.UnmappedColumnError`` if the column is not
    mapped on ``entity``.
    """
    # ``.mapper`` is a no-op for a mapped class or a ``Mapper`` (both inspect
    # to the ``Mapper`` itself), but it is needed for an ``aliased()`` class,
    # which inspects to an ``AliasedInsp``.
    mapper = sa_inspect(entity).mapper
    return mapper.get_property_by_column(column).key


def get_primary_key_attr_names(model: Any) -> tuple[str, ...]:
    """Return the mapped attribute names of ``model``'s primary key columns."""
    return tuple(get_attr_key_for_column(model, pk) for pk in get_primary_keys(model))


def _coerce_pk_value(value: Any) -> Any:
    """Unwrap an Enum primary key to its underlying value.

    SQLAlchemy returns the Enum member itself (e.g. ``Color.RED``) for a
    column typed as an Enum, not its underlying value (e.g. ``"red"``).
    Object identifiers are embedded in admin URLs, so the raw member's
    ``str()`` (``"Color.RED"``) would produce a broken, non-round-trippable
    path. Non-Enum values pass through unchanged.
    """
    if isinstance(value, enum.Enum):
        return value.value
    return value


def get_object_identifier(obj: Any) -> Any:
    """Returns a value that uniquely identifies this object."""
    mapper = sa_inspect(obj).mapper
    values = [_coerce_pk_value(v) for v in mapper.primary_key_from_instance(obj)]

    # Unaltered value for tables with a single primary key
    if len(values) == 1:
        return values[0]

    # Combine into single string for multiple primary key support
    return ";".join(str(v).replace("\\", "\\\\").replace(";", r"\;") for v in values)


def _object_identifier_parts(id_string: str, model: type) -> tuple[str, ...]:
    pks = get_primary_keys(model)
    if len(pks) == 1:
        # Only one primary key so no special processing
        return (id_string,)

    values = []
    escape_next = False
    value_start = 0
    for idx, char in enumerate(id_string):
        if escape_next:
            escape_next = False
            continue

        if char == ";":
            values.append(id_string[value_start:idx])
            value_start = idx + 1

        escape_next = char == "\\"

    # Add the last part that's not followed by semicolon
    values.append(id_string[value_start:])

    if len(values) != len(pks):
        raise ValueError(f"Malformed identifier string for model {model.__name__}.")

    # Undo escaping for ; and \
    return tuple(v.replace(r"\;", ";").replace(r"\\", "\\") for v in values)


def coerce_column_value(column: Column, value: Any, enum_by_name: bool = False) -> Any:
    """Coerce a value (typically from CSV import) to a column's Python type."""
    if not isinstance(value, str):
        return value

    if _is_pgvector_type(column.type):
        return _coerce_vector(column, value)

    type_ = get_column_python_type(column)
    if inspect.isclass(type_) and issubclass(type_, (dict, list)):
        return _coerce_json(column, value, type_)
    return _coerce_scalar(type_, value, enum_by_name=enum_by_name)


def _is_pgvector_type(sa_type: Any) -> bool:
    # Matched by module + name, like the form converter, so pgvector stays
    # an optional dependency of sqladmin itself.
    type_ = type(sa_type)
    return (
        type_.__module__ == "pgvector.sqlalchemy.vector" and type_.__name__ == "VECTOR"
    )


def _coerce_vector(column: Column, value: str) -> list[float]:
    # Same strictness as VectorField: one matching bracket pair, no empty
    # items, finite numbers only, and the declared dimension when present.
    text = value.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise ValueError("Expected a bracketed vector, e.g. [1.0, 2.0].")

    data: list[float] = []
    for part in text[1:-1].split(","):
        if not part.strip():
            raise ValueError("Empty item in vector.")
        try:
            number = float(part)
        except ValueError as exc:
            raise ValueError(f"Invalid vector item {part.strip()!r}.") from exc
        if not math.isfinite(number):
            raise ValueError(f"Invalid vector item {part.strip()!r}.")
        data.append(number)

    dim = getattr(column.type, "dim", None)
    if dim is not None and len(data) != dim:
        raise ValueError(f"Expected a vector with {dim} numbers, got {len(data)}.")
    return data


def _coerce_scalar(type_: type, value: str, enum_by_name: bool = False) -> Any:
    if inspect.isclass(type_) and issubclass(type_, (date, datetime, time)):
        return type_.fromisoformat(value)
    if inspect.isclass(type_) and issubclass(type_, bool):
        return _coerce_bool(value)
    if (
        enum_by_name
        and inspect.isclass(type_)
        and issubclass(type_, enum.Enum)
        and not issubclass(type_, StrEnum)
    ):
        try:
            return type_[value]  # export writes the member name
        except KeyError:
            pass
    try:
        return type_(value)  # type: ignore[call-arg]
    except decimal.InvalidOperation as exc:
        # Decimal raises InvalidOperation, which is not a ValueError. Its
        # message adds nothing, so the caller reports the bare value.
        raise ValueError() from exc


def _coerce_json(column: Column, value: str, type_: type) -> Any:
    # JSON columns report `dict` but may hold any JSON value, while ARRAY
    # columns report `list` and must receive a JSON array of their item type.
    item_type = None
    dimensions = 1
    parse_float: Callable[[str], Any] = float
    if issubclass(type_, list) and isinstance(column.type, sa_types.ARRAY):
        item_type = _get_python_type(column.type.item_type)
        dimensions = column.type.dimensions or 1
        if issubclass(item_type, Decimal):
            # Parse JSON numbers as Decimal so ARRAY(Numeric) keeps precision.
            parse_float = Decimal
    try:
        parsed = json.loads(
            value, parse_float=parse_float, parse_constant=_reject_json_constant
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc.msg}.") from exc
    if issubclass(type_, list):
        if not isinstance(parsed, list):
            raise ValueError("Expected a JSON array.")
        if item_type is not None:
            return _coerce_array_items(parsed, item_type, dimensions)
    return parsed


def _reject_json_constant(constant: str) -> Any:
    # PostgreSQL json/jsonb reject NaN and Infinity, which json.loads allows.
    raise ValueError(f"Invalid JSON: {constant} is not allowed.")


def _coerce_array_items(items: list, item_type: type, dimensions: int) -> list:
    if dimensions > 1:
        if not all(isinstance(item, list) for item in items):
            raise ValueError(f"Expected a {dimensions}-dimensional JSON array.")
        return [_coerce_array_items(item, item_type, dimensions - 1) for item in items]
    return [_coerce_array_item(item, item_type) for item in items]


def _coerce_array_item(item: Any, item_type: type) -> Any:
    if issubclass(item_type, bool):
        valid = isinstance(item, bool)
    elif issubclass(item_type, int):
        valid = isinstance(item, int) and not isinstance(item, bool)
    elif issubclass(item_type, Decimal):
        if isinstance(item, str):
            return _coerce_decimal_item(item)
        valid = isinstance(item, (int, Decimal)) and not isinstance(item, bool)
    elif issubclass(item_type, float):
        valid = isinstance(item, (int, float)) and not isinstance(item, bool)
    elif isinstance(item, str):
        # Types with no JSON equivalent (str, dates, UUIDs, enums) are written
        # as strings and coerced like a plain CSV cell.
        return _coerce_scalar(item_type, item)
    else:
        valid = False
    if not valid:
        raise ValueError(f"Invalid {item_type.__name__} array item {item!r}.")
    return item


def _coerce_decimal_item(item: str) -> Decimal:
    # Decimal raises InvalidOperation, not ValueError, and accepts NaN/Infinity.
    try:
        number = Decimal(item)
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        raise ValueError(f"Invalid Decimal array item {item!r}.")
    return number


def _coerce_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "on", "t"}:
        return True
    if normalized in {"false", "0", "no", "off", "f", ""}:
        return False
    raise ValueError(f"Invalid boolean value {value!r}.")


def serialize_import_value_for_form(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, enum.Enum):
        return value.name
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    return str(value)


def build_import_form_row(
    row: MultiDict,
    merged: dict[str, Any],
    import_columns: list[str],
    model: Any,
) -> MultiDict:
    mapper = sa_inspect(model)
    form_row = MultiDict()
    for column_name in import_columns:
        if column_name in merged:
            value = merged[column_name]
            column = mapper.columns.get(column_name)
            if column is not None and isinstance(column.type, sa_types.JSON):
                # JSONField parses its single form value with json.loads, so
                # send JSON rather than str() of the parsed value.
                if value is not None:
                    form_row[column_name] = json.dumps(value)
                else:
                    form_row[column_name] = ""
            elif column is not None and _is_pgvector_type(column.type):
                # VectorField parses one bracketed form value, so re-emit
                # the coerced list as a single "[1.0, 2.0]" string instead
                # of splitting it into one form value per number.
                if value is None:
                    form_row[column_name] = ""
                elif isinstance(value, str):
                    form_row[column_name] = value
                else:
                    form_row[column_name] = (
                        "[" + ", ".join(str(item) for item in value) + "]"
                    )
            elif isinstance(value, (list, tuple)):
                # A multi-select field reads one form value per selected item,
                # so re-emit each item separately: str()-ing the list would
                # hand the next validation pass the literal string "['1']".
                for item in value:
                    form_row.append(column_name, serialize_import_value_for_form(item))
            else:
                form_row[column_name] = serialize_import_value_for_form(value)
        else:
            form_row[column_name] = row.get(column_name) or ""
    return form_row


def merge_import_row_data(
    model: Any,
    import_columns: list[str],
    row_data: dict[str, Any],
    form_data_dict: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Build import row data with CSV values coerced to column Python types."""
    mapper = sa_inspect(model)
    merged: dict[str, Any] = {}
    errors: dict[str, list[str]] = {}

    for column_name in import_columns:
        column = mapper.columns.get(column_name)
        raw_value = row_data.get(column_name)

        if column is None:
            if column_name in form_data_dict:
                merged[column_name] = form_data_dict[column_name]
            elif column_name in row_data:
                merged[column_name] = row_data[column_name]
            continue

        if raw_value in (None, ""):
            if column.nullable:
                merged[column_name] = None
            elif column_name in form_data_dict:
                merged[column_name] = form_data_dict[column_name]
            continue

        try:
            merged[column_name] = coerce_column_value(
                column, raw_value, enum_by_name=True
            )
        except (TypeError, ValueError) as exc:
            message = f"Invalid value {raw_value!r} for column {column_name}"
            detail = str(exc)
            errors.setdefault(column_name, []).append(
                f"{message}: {detail}" if detail else f"{message}."
            )

    return merged, errors


def object_identifier_values(id_string: str, model: Any) -> tuple:
    values = []
    pks = get_primary_keys(model)
    for pk, part in zip(pks, _object_identifier_parts(id_string, model)):
        values.append(coerce_column_value(pk, part))
    return tuple(values)


def get_direction(prop: MODEL_PROPERTY) -> str:
    if not isinstance(prop, RelationshipProperty):
        raise TypeError(f"Expected RelationshipProperty, got {type(prop)}")

    name = prop.direction.name
    if name == "ONETOMANY" and not prop.uselist:
        return "ONETOONE"
    return name


def get_column_python_type(column: Column) -> type:
    return _get_python_type(column.type)


def _get_python_type(sa_type: Any) -> type:
    try:
        python_type = sa_type.python_type
    except NotImplementedError:
        if hasattr(sa_type, "impl"):
            try:
                python_type = sa_type.impl.python_type
            except NotImplementedError:
                return str
        else:
            return str

    if get_origin(python_type) is not None:
        args = get_args(python_type)
        python_type = args[0] if args else str

    return python_type


def is_relationship(prop: MODEL_PROPERTY) -> bool:
    return isinstance(prop, RelationshipProperty)


def parse_interval(value: str) -> timedelta | None:
    match = (
        standard_duration_re.match(value)
        or iso8601_duration_re.match(value)
        or postgres_interval_re.match(value)
    )

    if not match:
        return None

    kw: dict[str, Any] = match.groupdict()
    sign = -1 if kw.pop("sign", "+") == "-" else 1
    if kw.get("microseconds"):
        kw["microseconds"] = kw["microseconds"].ljust(6, "0")
    kw = {k: float(v.replace(",", ".")) for k, v in kw.items() if v is not None}
    days = timedelta(kw.pop("days", 0.0) or 0.0)
    if match.re == iso8601_duration_re:
        days *= sign
    return days + sign * timedelta(**kw)


def is_falsy_value(value: Any) -> bool:
    if value is None:
        return True

    if not value and isinstance(value, str):
        return True

    return False


def choice_type_coerce_factory(type_: Any) -> Callable[[Any], Any]:
    from sqlalchemy_utils import Choice

    choices = type_.choices
    if isinstance(choices, type) and issubclass(choices, enum.Enum):
        key, choice_cls = "value", choices
    else:
        key, choice_cls = "code", Choice

    def choice_coerce(value: Any) -> Any:
        if value is None:
            return None

        return (
            getattr(value, key)
            if isinstance(value, choice_cls)
            else type_.python_type(value)
        )

    return choice_coerce


def is_async_session_maker(session_maker: SESSION_MAKER) -> bool:
    return AsyncSession in session_maker.class_.__mro__


def default_encoder(obj: Any) -> Any:
    if hasattr(obj, "isoformat"):  # datetime-like
        return obj.isoformat()
    if isinstance(obj, decimal.Decimal):
        return float(obj)

    try:
        json.dumps(obj)
        return obj
    except TypeError:
        return str(obj)  # last resort


def get_str_columns(model: Any) -> list[str]:
    """Return names of String columns for a model, used for auto AJAX search."""
    from sqlalchemy import String as SAString

    mapper = sa_inspect(model).mapper
    result = []
    for prop in mapper.column_attrs:
        col = prop.columns[0]
        if isinstance(col.type, SAString):
            result.append(prop.key)
    return result
