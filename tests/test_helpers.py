import enum
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any
from unittest.mock import MagicMock, PropertyMock

import pytest
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    ARRAY,
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Time,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import aliased, declarative_base
from sqlalchemy.orm.exc import UnmappedColumnError
from sqlalchemy.sql.type_api import TypeDecorator

from sqladmin._types import StrEnum
from sqladmin.helpers import (
    build_import_form_row,
    coerce_column_value,
    get_attr_key_for_column,
    get_column_python_type,
    get_object_identifier,
    get_primary_key_attr_names,
    is_falsy_value,
    merge_import_row_data,
    object_identifier_values,
    parse_csv,
    parse_interval,
    secure_filename,
    serialize_import_value_for_form,
    slugify_action_name,
)

Base: Any = declarative_base()


def test_secure_filename(monkeypatch):
    assert secure_filename("My cool movie.mov") == "My_cool_movie.mov"
    assert secure_filename("../../../etc/passwd") == "etc_passwd"
    assert (
        secure_filename("i contain cool \xfcml\xe4uts.txt")
        == "i_contain_cool_umlauts.txt"
    )
    assert secure_filename("__filename__") == "filename"
    assert secure_filename("foo$&^*)bar") == "foobar"


def test_parse_interval():
    assert parse_interval("1 day") == timedelta(days=1)
    assert parse_interval("-1 day") == timedelta(days=-1)
    assert parse_interval("1.10000") == timedelta(seconds=1, microseconds=100000)
    assert parse_interval("P3DT01H00M00S") == timedelta(days=3, seconds=3600)


def test_is_falsy_values():
    assert is_falsy_value(None) is True
    assert is_falsy_value("") is True
    assert is_falsy_value(0) is False
    assert is_falsy_value("example") is False


def test_slugify_action_name():
    assert slugify_action_name("custom action") == "custom-action"

    with pytest.raises(ValueError):
        slugify_action_name("custom action !@#$%")


class Person(Base):
    __tablename__ = "users"

    family_id = Column(String, ForeignKey("family.id"), primary_key=True)
    member_id = Column(Integer, primary_key=True)
    version = Column(String, primary_key=True)


def person(family_id, member_id, version):
    return Person(family_id=family_id, member_id=member_id, version=version)


class Family(Base):
    __tablename__ = "family"
    id = Column(String, primary_key=True)


class Profile(Base):
    __tablename__ = "profile"
    id = Column(Integer, primary_key=True)


class Flagged(Base):
    __tablename__ = "flagged"
    id = Column(Integer, primary_key=True)
    active = Column(Boolean, nullable=False)


class AnimalEnum(str, enum.Enum):
    DOG = "dog"
    CAT = "cat"


class Animal(Base):
    __tablename__ = "animal"
    id = Column(Enum(AnimalEnum), primary_key=True)


def test_coerce_column_value() -> None:
    assert coerce_column_value(Profile.id, "3217") == 3217
    assert coerce_column_value(Family.id, "test") == "test"
    assert coerce_column_value(Profile.id, 3217) == 3217

    with pytest.raises(ValueError):
        coerce_column_value(Profile.id, "not-an-integer")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("True", True),
        ("true", True),
        ("FALSE", False),
        ("false", False),
        ("0", False),
        ("1", True),
        ("yes", True),
        ("no", False),
        ("", False),
    ],
)
def test_coerce_column_value_bool(raw: str, expected: bool) -> None:
    assert coerce_column_value(Flagged.active, raw) is expected


def test_coerce_column_value_bool_invalid() -> None:
    with pytest.raises(ValueError, match="Invalid boolean value"):
        coerce_column_value(Flagged.active, "maybe")


def test_coerce_column_value_enum() -> None:
    class Color(enum.Enum):
        RED = "red"

    column = Column("color", Enum(Color))
    assert coerce_column_value(column, "RED", enum_by_name=True) is Color.RED
    assert coerce_column_value(column, "red", enum_by_name=True) is Color.RED
    assert coerce_column_value(column, "red") is Color.RED

    with pytest.raises(ValueError):
        coerce_column_value(column, "blue", enum_by_name=True)


def test_coerce_column_value_enum_collision() -> None:
    class Swap(enum.Enum):
        A = "B"
        B = "A"

    class StrSwap(StrEnum):
        A = "B"
        B = "A"

    column = Column("c", Enum(Swap))
    assert coerce_column_value(column, "B", enum_by_name=True) is Swap.B
    assert coerce_column_value(column, "B") is Swap.A

    str_column = Column("s", Enum(StrSwap))
    assert coerce_column_value(str_column, "B", enum_by_name=True) is StrSwap.A


def test_coerce_column_value_int_enum() -> None:
    class Level(enum.IntEnum):
        LOW = 1
        HIGH = 2

    column = Column("level", Enum(Level))
    assert coerce_column_value(column, "HIGH", enum_by_name=True) is Level.HIGH
    assert coerce_column_value(column, 1, enum_by_name=True) == 1
    with pytest.raises(ValueError):
        coerce_column_value(column, "2", enum_by_name=True)


class Document(Base):
    __tablename__ = "document"
    id = Column(Integer, primary_key=True)
    meta = Column(JSON)
    meta_b = Column(postgresql.JSONB)
    tags = Column(ARRAY(String))
    tags_pg = Column(postgresql.ARRAY(String))
    scores = Column(ARRAY(Integer))
    ratios = Column(ARRAY(Float))
    prices = Column(ARRAY(Numeric))
    flags = Column(ARRAY(Boolean))
    days = Column(ARRAY(Date))
    grid = Column(ARRAY(Integer, dimensions=2))


class Embedding(Base):
    __tablename__ = "embeddings_helpers"

    id = Column(Integer, primary_key=True)
    embedding = Column(VECTOR(3))
    embedding_any = Column(VECTOR)


@pytest.mark.parametrize("column", [Document.meta, Document.meta_b])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('[1, "two"]', [1, "two"]),
        ("3", 3),
        ('"text"', "text"),
        ("null", None),
    ],
)
def test_coerce_column_value_json(column: Any, raw: str, expected: Any) -> None:
    assert coerce_column_value(column, raw) == expected


@pytest.mark.parametrize("column", [Document.meta, Document.meta_b])
@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("{'a': 1}", "Invalid JSON"),
        ("NaN", "NaN is not allowed"),
        ('{"a": Infinity}', "Infinity is not allowed"),
        ("[-Infinity]", "-Infinity is not allowed"),
    ],
)
def test_coerce_column_value_json_invalid(column: Any, raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        coerce_column_value(column, raw)


@pytest.mark.parametrize("column", [Document.tags, Document.tags_pg])
def test_coerce_column_value_array(column: Any) -> None:
    assert coerce_column_value(column, '["a", "b"]') == ["a", "b"]
    assert coerce_column_value(column, "[]") == []


@pytest.mark.parametrize("column", [Document.tags, Document.tags_pg])
@pytest.mark.parametrize(
    "raw", ["a,b", '{"a": 1}', '"a"', "['a', 'b']", '[["a"]]', "[null]", "[1]"]
)
def test_coerce_column_value_array_invalid(column: Any, raw: str) -> None:
    with pytest.raises(ValueError):
        coerce_column_value(column, raw)


def test_coerce_column_value_array_item_types() -> None:
    assert coerce_column_value(Document.scores, "[1, 2]") == [1, 2]
    assert coerce_column_value(Document.ratios, "[1, 2.5]") == [1, 2.5]
    assert coerce_column_value(Document.prices, '[0.1, "0.2", 3]') == [
        Decimal("0.1"),
        Decimal("0.2"),
        3,
    ]
    assert coerce_column_value(Document.flags, "[true, false]") == [True, False]
    assert coerce_column_value(Document.days, '["2024-01-15"]') == [date(2024, 1, 15)]
    assert coerce_column_value(Document.grid, "[[1, 2], [3]]") == [[1, 2], [3]]


@pytest.mark.parametrize(
    ("column", "raw", "message"),
    [
        (Document.scores, '["1", "x"]', "Invalid int array item '1'"),
        (Document.scores, "[true]", "Invalid int array item True"),
        (Document.scores, "[1.5]", "Invalid int array item 1.5"),
        (Document.ratios, '["1.5"]', "Invalid float array item '1.5'"),
        (Document.flags, "[1]", "Invalid bool array item 1"),
        (Document.prices, '["x"]', "Invalid Decimal array item 'x'"),
        (Document.prices, '["NaN"]', "Invalid Decimal array item 'NaN'"),
        (Document.prices, "[true]", "Invalid Decimal array item True"),
        (Document.days, '["not-a-date"]', "Invalid isoformat"),
        (Document.grid, "[1, 2]", "Expected a 2-dimensional JSON array"),
        (Document.grid, '[["x"]]', "Invalid int array item 'x'"),
    ],
)
def test_coerce_column_value_array_item_types_invalid(
    column: Any, raw: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        coerce_column_value(column, raw)


def test_coerce_column_value_vector() -> None:
    assert coerce_column_value(Embedding.embedding, "[1, 2.5, -3]") == [1.0, 2.5, -3.0]
    assert coerce_column_value(Embedding.embedding_any, "[1, 2]") == [1.0, 2.0]


@pytest.mark.parametrize(
    ("column", "raw", "message"),
    [
        (Embedding.embedding, "[1,,2]", "Empty item in vector"),
        (Embedding.embedding, "[]", "Empty item in vector"),
        (Embedding.embedding, "[nan]", "Invalid vector item 'nan'"),
        (Embedding.embedding, "[1, 2]", "Expected a vector with 3 numbers, got 2"),
        (Embedding.embedding_any, "1, 2", "Expected a bracketed vector"),
    ],
)
def test_coerce_column_value_vector_invalid(
    column: Any, raw: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message.replace("[", r"\[")):
        coerce_column_value(column, raw)


def test_merge_import_row_data_coerces_vector() -> None:
    merged, errors = merge_import_row_data(
        Embedding,
        ["embedding"],
        {"embedding": "[1, 2, 3]"},
        {},
    )

    assert errors == {}
    assert merged == {"embedding": [1.0, 2.0, 3.0]}


def test_build_import_form_row_serializes_vector_columns() -> None:
    from starlette.datastructures import MultiDict

    form_row = build_import_form_row(
        MultiDict(), {"embedding": [1.0, 2.0, 3.0]}, ["embedding"], Embedding
    )

    assert form_row.getlist("embedding") == ["[1.0, 2.0, 3.0]"]


def test_merge_import_row_data_coerces_json_and_array() -> None:
    merged, errors = merge_import_row_data(
        Document,
        ["meta", "tags"],
        {"meta": '{"a": 1}', "tags": '["a", "b"]'},
        {},
    )

    assert errors == {}
    assert merged == {"meta": {"a": 1}, "tags": ["a", "b"]}


def test_merge_import_row_data_reports_invalid_array() -> None:
    merged, errors = merge_import_row_data(Document, ["tags"], {"tags": "a,b"}, {})

    assert merged == {}
    assert errors == {
        "tags": ["Invalid value 'a,b' for column tags: Invalid JSON: Expecting value."]
    }


def test_build_import_form_row_serializes_json_columns() -> None:
    from starlette.datastructures import MultiDict

    merged = {"meta": {"a": 1}, "meta_b": [1, "two"], "tags": ["a", "b"]}
    form_row = build_import_form_row(
        MultiDict(), merged, ["meta", "meta_b", "tags"], Document
    )

    assert form_row.getlist("meta") == ['{"a": 1}']
    assert form_row.getlist("meta_b") == ['[1, "two"]']
    assert form_row.getlist("tags") == ["a", "b"]


def test_build_import_form_row_json_null() -> None:
    from starlette.datastructures import MultiDict

    form_row = build_import_form_row(MultiDict(), {"meta": None}, ["meta"], Document)

    assert form_row["meta"] == ""


def test_serialize_import_value_for_form() -> None:
    assert serialize_import_value_for_form(False) == "false"
    assert serialize_import_value_for_form(True) == "true"
    assert serialize_import_value_for_form(None) == ""
    assert serialize_import_value_for_form(date(2024, 1, 15)) == "2024-01-15"


def test_merge_import_row_data_coerces_bool_and_foreign_key() -> None:
    class ImportWidget(Base):
        __tablename__ = "import_widget"
        id = Column(Integer, primary_key=True)
        profile_id = Column(Integer, ForeignKey("profile.id"))
        active = Column(Boolean, nullable=False)

    merged, errors = merge_import_row_data(
        ImportWidget,
        ["profile_id", "active"],
        {"profile_id": "5", "active": "False"},
        {"active": True},
    )

    assert errors == {}
    assert merged["profile_id"] == 5
    assert isinstance(merged["profile_id"], int)
    assert merged["active"] is False


def test_build_import_form_row_uses_coerced_values() -> None:
    from starlette.datastructures import MultiDict

    row = MultiDict([("active", "False"), ("profile_id", "5")])
    merged = {"active": False, "profile_id": 5}
    form_row = build_import_form_row(row, merged, ["active", "profile_id"], Document)

    assert form_row["active"] == "false"
    assert form_row["profile_id"] == "5"


def test_build_import_form_row_repeats_multi_select_values() -> None:
    """A multi-select reads one form value per selection.

    ``str()``-ing the list instead would hand the next validation pass the
    literal ``"['1', '2']"``, which matches no choice.
    """

    from starlette.datastructures import MultiDict

    form_row = build_import_form_row(
        MultiDict(), {"tags": ["1", "2"]}, ["tags"], Document
    )

    assert form_row.getlist("tags") == ["1", "2"]


def test_build_import_form_row_omits_empty_multi_select() -> None:
    """An empty selection must leave the column out of the form data entirely.

    WTForms only calls ``process_formdata`` for a key that is present, so an
    absent column leaves the field at its default. Emitting ``""`` instead
    would be read as an unknown selection and rejected with "Not a valid
    choice", which is how an empty relationship cell in a CSV used to fail.
    """

    from starlette.datastructures import MultiDict

    form_row = build_import_form_row(MultiDict(), {"tags": []}, ["tags"], Document)

    assert "tags" not in form_row
    assert form_row.getlist("tags") == []


def test_merge_import_row_data_invalid_foreign_key_type() -> None:
    class InvalidFkWidget(Base):
        __tablename__ = "import_widget_invalid_fk"
        id = Column(Integer, primary_key=True)
        profile_id = Column(Integer, ForeignKey("profile.id"))

    merged, errors = merge_import_row_data(
        InvalidFkWidget,
        ["profile_id"],
        {"profile_id": "not-an-integer"},
        {},
    )

    assert merged == {}
    assert "profile_id" in errors
    assert "Invalid value" in errors["profile_id"][0]


def test_merge_import_row_data_invalid_numeric_value() -> None:
    class PriceWidget(Base):
        __tablename__ = "import_widget_price"
        id = Column(Integer, primary_key=True)
        price = Column(Numeric(10, 2))

    merged, errors = merge_import_row_data(
        PriceWidget,
        ["price"],
        {"price": "abc"},
        {},
    )

    assert merged == {}
    assert errors == {"price": ["Invalid value 'abc' for column price."]}


def test_parse_csv_reads_rows_and_filters_columns() -> None:
    rows = parse_csv(
        b"name,status,extra\r\nAlice,ACTIVE,ignored\r\n",
        ["name", "status"],
    )
    assert len(rows) == 1
    assert rows[0].get("name") == "Alice"
    assert rows[0].get("status") == "ACTIVE"
    assert rows[0].get("extra") is None


def test_parse_csv_strips_utf8_bom() -> None:
    rows = parse_csv(
        b"\xef\xbb\xbfname\r\nBob\r\n",
        ["name"],
    )
    assert len(rows) == 1
    assert rows[0].get("name") == "Bob"


def test_parse_csv_keeps_line_breaks_in_quoted_cells() -> None:
    rows = parse_csv(b'a,b\r\n"x\ny\r\nz",2\r\n', ["a", "b"])
    assert len(rows) == 1
    assert rows[0].get("a") == "x\ny\r\nz"


def test_parse_csv_does_not_split_rows_on_unicode_separators() -> None:
    rows = parse_csv(
        "a,b\nx\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029y,2\n".encode(), ["a", "b"]
    )
    assert len(rows) == 1
    assert rows[0].get("a") == "x\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029y"
    assert rows[0].get("b") == "2"


def test_parse_csv_tracks_first_physical_line_of_each_record() -> None:
    rows = parse_csv(
        b'a,b\r\n1,2\r\n\r\n"x\ny\r\nz",3\r\n4,5\r\n',
        ["a", "b"],
    )
    assert [r.line for r in rows] == [2, 4, 7]  # type: ignore[attr-defined]


def test_parse_csv_missing_header_row() -> None:
    with pytest.raises(ValueError, match="missing a header row"):
        parse_csv(b"", ["name"])


def test_parse_csv_missing_required_columns() -> None:
    with pytest.raises(ValueError, match="missing required column"):
        parse_csv(b"name\r\nAlice\r\n", ["name", "status"])


def test_parse_csv_invalid_encoding() -> None:
    with pytest.raises(ValueError, match="UTF-8"):
        parse_csv(b"\xff\xfe\xfd", ["name"])


class Anniversary(Base):
    # Synthetic example of a composite PK with unusual key types
    __tablename__ = "anniversary"
    person_id = Column(Integer, ForeignKey("person.id"), primary_key=True)
    anniversary_date = Column(Date, primary_key=True)
    anniversary_time = Column(Time, primary_key=True)
    anniversary_timestamp = Column(DateTime, primary_key=True)


def test_single_pk_identifier():
    assert get_object_identifier(Family(id="test")) == "test"
    assert get_object_identifier(Family(id="C:\\Files\\")) == "C:\\Files\\"
    assert get_object_identifier(Family(id=r"1;2\;3")) == r"1;2\;3"

    assert get_object_identifier(Profile(id=0)) == 0
    assert get_object_identifier(Profile(id=3217)) == 3217


def test_single_pk_identifier_with_enum():
    identifier = get_object_identifier(Animal(id=AnimalEnum.DOG))
    assert identifier == "dog"
    # `AnimalEnum` subclasses `str`, so an unwrapped enum member already
    # equals and isinstance-checks as "dog" even without the fix in
    # `get_object_identifier` -- assert the exact type to actually catch
    # a regression back to returning the raw enum member.
    assert type(identifier) is str


def test_single_pk_id_values():
    assert object_identifier_values("test", Family) == ("test",)
    assert object_identifier_values("C:\\Files\\", Family) == ("C:\\Files\\",)
    assert object_identifier_values(r"1;2\;3", Family) == (r"1;2\;3",)

    assert object_identifier_values(str(0), Profile) == (0,)
    assert object_identifier_values(str(3217), Profile) == (3217,)


def test_multi_pk_identifier():
    assert get_object_identifier(person("Johnson", 7, "A")) == "Johnson;7;A"
    assert (
        get_object_identifier(person("C:\\Files\\", 404, "F")) == r"C:\\Files\\;404;F"
    )
    assert get_object_identifier(person(r"1;2\;3", 201, "S")) == r"1\;2\\\;3;201;S"
    assert get_object_identifier(person("Doe", 3, "\\")) == "Doe;3;\\\\"
    assert get_object_identifier(person("", 1, "")) == ";1;"
    assert (
        get_object_identifier(
            Anniversary(
                person_id=1,
                anniversary_date=date(2025, 10, 29),
                anniversary_time=time(12, 30),
                anniversary_timestamp=datetime(
                    2025, 10, 29, 12, 30, tzinfo=timezone.utc
                ),
            )
        )
        == "1;2025-10-29;12:30:00;2025-10-29 12:30:00+00:00"
    )


def test_multi_pk_id_values():
    def id_values(ident):
        return object_identifier_values(ident, Person)

    assert id_values("Johnson;7;A") == ("Johnson", 7, "A")
    assert id_values(r"C:\\Files\\;404;F") == ("C:\\Files\\", 404, "F")
    assert id_values(r"1\;2\\\;3;201;S") == (r"1;2\;3", 201, "S")
    assert id_values("Doe;3;\\\\") == ("Doe", 3, "\\")
    assert id_values(";1;") == ("", 1, "")
    assert object_identifier_values(
        "1;2025-10-29;12:30:00;2025-10-29 12:30:00+00:00", Anniversary
    ) == (
        1,
        date(2025, 10, 29),
        time(12, 30),
        datetime(2025, 10, 29, 12, 30, tzinfo=timezone.utc),
    )


def test_catch_malformed_id():
    def test_case(ident):
        with pytest.raises(ValueError):
            object_identifier_values(ident, Person)

    test_case("Missing;1")
    test_case("Johnson;7;A;Extra")


#########################################################################
##################### get_column_python_type() tests ####################
#########################################################################
class IntBackedType(TypeDecorator):
    """TypeDecorator where python_type raises but impl (Integer) returns int."""

    impl = Integer
    cache_ok = True

    @property
    def python_type(self):
        raise NotImplementedError


class IntBackedPKModel(Base):
    __tablename__ = "int_backed_pk_model"
    id = Column(IntBackedType, primary_key=True)


def test_get_column_python_type_with_uuid_pk():
    """Regression #981: must not raise TypeError when python_type
    returns a type annotation instead of a plain class."""
    pk = IntBackedPKModel.__table__.c["id"]
    result = get_column_python_type(pk)
    assert result is int


def test_get_column_python_type_annotated_type_no_typeerror():
    """When python_type returns Annotated[uuid.UUID, ...], issubclass
    must not be called on it — no TypeError should be raised."""
    mock_col = MagicMock()
    mock_col.type.python_type = Annotated[uuid.UUID, "meta"]
    # Before the fix: TypeError: issubclass() arg 1 must be a class
    result = get_column_python_type(mock_col)
    assert callable(result)


def test_get_column_python_type_annotated_returns_origin():
    """When python_type is Annotated[uuid.UUID, ...], the returned
    type should resolve to the origin class (uuid.UUID)."""
    mock_col = MagicMock()
    mock_col.type.python_type = Annotated[uuid.UUID, "meta"]
    result = get_column_python_type(mock_col)
    assert result is uuid.UUID


def test_get_column_python_type_not_implemented_no_impl():
    """Falls back to str when python_type raises NotImplementedError
    and there is no impl."""
    mock_col = MagicMock(spec=["type"])
    t = MagicMock(spec=["python_type"])
    type(t).python_type = PropertyMock(side_effect=NotImplementedError)
    mock_col.type = t
    assert get_column_python_type(mock_col) is str


def test_get_column_python_type_impl_fallback():
    """Falls back to impl.python_type when python_type raises NotImplementedError."""
    mock_col = MagicMock()
    type(mock_col.type).python_type = PropertyMock(side_effect=NotImplementedError)
    mock_col.type.impl.python_type = str
    result = get_column_python_type(mock_col)
    assert result is str


def test_get_column_python_type_impl_also_raises():
    """Falls back to str when both python_type and impl.python_type raise."""
    mock_col = MagicMock()
    type(mock_col.type).python_type = PropertyMock(side_effect=NotImplementedError)
    type(mock_col.type.impl).python_type = PropertyMock(side_effect=NotImplementedError)
    result = get_column_python_type(mock_col)
    assert result is str


def test_get_column_python_type_impl_annotated():
    """impl.python_type returning Annotated type should also be unwrapped."""
    mock_col = MagicMock()
    type(mock_col.type).python_type = PropertyMock(side_effect=NotImplementedError)
    mock_col.type.impl.python_type = Annotated[uuid.UUID, "meta"]
    result = get_column_python_type(mock_col)
    assert result is uuid.UUID


def test_get_column_python_type_plain_type_unchanged():
    """Plain types like int should pass through without modification."""
    mock_col = MagicMock()
    mock_col.type.python_type = int
    assert get_column_python_type(mock_col) is int


class RenamedColumns(Base):
    __tablename__ = "helpers_renamed_columns"

    id_ = Column("id", Integer, primary_key=True)
    code_ = Column("code", String, primary_key=True)
    label = Column(String)


class OtherTable(Base):
    __tablename__ = "helpers_other_table"

    id = Column(Integer, primary_key=True)


def test_get_attr_key_for_column() -> None:
    column = RenamedColumns.__table__.c.id
    assert column.name == column.key == "id"

    assert get_attr_key_for_column(RenamedColumns, column) == "id_"
    assert get_attr_key_for_column(sa_inspect(RenamedColumns), column) == "id_"
    assert get_attr_key_for_column(aliased(RenamedColumns), column) == "id_"
    assert (
        get_attr_key_for_column(RenamedColumns, RenamedColumns.__table__.c.label)
        == "label"
    )

    with pytest.raises(UnmappedColumnError):
        get_attr_key_for_column(RenamedColumns, OtherTable.__table__.c.id)


def test_get_primary_key_attr_names() -> None:
    assert get_primary_key_attr_names(RenamedColumns) == ("id_", "code_")
    assert get_primary_key_attr_names(OtherTable) == ("id",)
