import datetime
import enum
import re
import warnings
from collections.abc import Callable
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Enum,
    Float,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.sql.expression import Select, select
from sqlalchemy.sql.sqltypes import TypeEngine, _Binary
from starlette.requests import Request

from sqladmin._types import _UNSET, MODEL_ATTR, UnsetAny, UnsetBool
from sqladmin.helpers import get_attr_key_for_column


def _is_all_value(value: Any) -> bool:
    return value in ("", "__all")


def _warn_legacy_all_value() -> None:
    warnings.warn(
        'Using an empty string filter value for "All" is deprecated;'
        ' use "__all" instead.',
        DeprecationWarning,
        stacklevel=3,
    )


# Try to import UUID type for SQLAlchemy 2.0+
try:
    import uuid

    from sqlalchemy import Uuid  # type: ignore[attr-defined]

    HAS_UUID_SUPPORT = True
except ImportError:
    # Fallback for SQLAlchemy < 2.0
    HAS_UUID_SUPPORT = False
    Uuid = None  # type: ignore[misc, assignment]


def get_parameter_name(column: MODEL_ATTR) -> str:
    if isinstance(column, str):
        return column

    return column.key


def prettify_attribute_name(name: str) -> str:
    return re.sub(r"_([A-Za-z])", r" \1", name).title()


def get_title(column: MODEL_ATTR) -> str:
    name = get_parameter_name(column)
    return prettify_attribute_name(name)


def get_column_obj(column: MODEL_ATTR, model: Any = None) -> Any:
    if isinstance(column, str):
        if model is None:
            raise ValueError("model is required for string column filters")
        return getattr(model, column)
    return column


def get_foreign_column_name(column_obj: Any) -> str:
    """Deprecated: returns the database column name, not the attribute name.

    For a column mapped under another name (``id_ = Column("id", ...)``)
    the result cannot be used with ``getattr`` on the model. Use
    ``sqladmin.helpers.get_attr_key_for_column`` instead.
    """
    warnings.warn(
        "get_foreign_column_name() is deprecated and will be removed in a "
        "future release; use sqladmin.helpers.get_attr_key_for_column() instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    fk = next(iter(column_obj.foreign_keys))
    return fk.column.name


def _get_enum_class(column_obj: Any) -> type[enum.Enum] | None:
    column_type = column_obj.type
    if isinstance(column_type, Enum):
        return column_type.enum_class
    return None


def get_model_from_column(column: Any) -> Any:
    return column.parent.class_


class BooleanFilter:
    has_operator = False
    template = "sqladmin/filters/lookup_filter.html"

    def __init__(
        self,
        column: MODEL_ATTR,
        title: str | None = None,
        parameter_name: str | None = None,
        default_value: UnsetBool = _UNSET,
    ):
        self.column = column
        self.title = title or get_title(column)
        self.parameter_name = parameter_name or get_parameter_name(column)
        self.default_value = default_value

    async def lookups(
        self,
        request: Request,
        model: Any,
        run_query: Callable[[Select], Any],
    ) -> list[tuple[str, str]]:
        return [
            ("all", "All"),
            ("true", "Yes"),
            ("false", "No"),
        ]

    async def get_filtered_query(self, query: Select, value: Any, model: Any) -> Select:
        column_obj = get_column_obj(self.column, model)
        if value == "true":
            return query.filter(column_obj.is_(True))
        if value == "false":
            return query.filter(column_obj.is_(False))
        if value == "":
            _warn_legacy_all_value()
        if value is None and self.default_value is not _UNSET:
            return query.filter(column_obj.is_(self.default_value))
        return query


class AllUniqueStringValuesFilter:
    has_operator = False
    template = "sqladmin/filters/lookup_filter.html"

    def __init__(
        self,
        column: MODEL_ATTR,
        title: str | None = None,
        parameter_name: str | None = None,
        default_value: UnsetAny = _UNSET,
    ):
        self.column = column
        self.title = title or get_title(column)
        self.parameter_name = parameter_name or get_parameter_name(column)
        self.default_value = default_value

    async def lookups(
        self,
        request: Request,
        model: Any,
        run_query: Callable[[Select], Any],
    ) -> list[tuple[str, str]]:
        column_obj = get_column_obj(self.column, model)

        enum_class = _get_enum_class(column_obj)

        lookups = [("__all", "All")]
        for (value,) in await run_query(select(column_obj).distinct()):
            if value is None:
                continue
            # The name is what the list page shows, and unlike str(member)
            # it can be turned back into the member.
            if enum_class is not None and isinstance(value, enum_class):
                value = value.name
            lookups.append((value, value))
        return lookups

    async def get_filtered_query(self, query: Select, value: Any, model: Any) -> Select:
        if value == "":
            _warn_legacy_all_value()

        if _is_all_value(value):
            return query

        if value is None:
            if self.default_value is _UNSET:
                return query
            value = self.default_value

        column_obj = get_column_obj(self.column, model)
        enum_class = _get_enum_class(column_obj)
        # A default_value can already be a member, which needs no lookup.
        if (
            enum_class is not None
            and not isinstance(value, enum_class)
            and value in enum_class.__members__
        ):
            value = enum_class[value]
        return query.filter(column_obj == value)


class StaticValuesFilter:
    has_operator = False
    template = "sqladmin/filters/lookup_filter.html"

    def __init__(
        self,
        column: MODEL_ATTR,
        values: list[tuple[str, str]],
        title: str | None = None,
        parameter_name: str | None = None,
        default_value: UnsetAny = _UNSET,
    ):
        self.column = column
        self.title = title or get_title(column)
        self.parameter_name = parameter_name or get_parameter_name(column)
        self.values = values
        self.default_value = default_value

        if (
            default_value is not _UNSET
            and default_value is not None
            and default_value not in [v[0] for v in values]
        ):
            raise ValueError("Default value must be one of the provided values")

    async def lookups(
        self,
        request: Request,
        model: Any,
        run_query: Callable[[Select], Any],
    ) -> list[tuple[str, str]]:
        return [("__all", "All")] + self.values

    async def get_filtered_query(self, query: Select, value: Any, model: Any) -> Select:
        column_obj = get_column_obj(self.column, model)

        if value == "":
            _warn_legacy_all_value()

        if _is_all_value(value):
            return query

        if value is None:
            if self.default_value is _UNSET:
                return query
            value = self.default_value
        return query.filter(column_obj == value)


class ForeignKeyFilter:
    has_operator = False
    template = "sqladmin/filters/lookup_filter.html"

    def __init__(
        self,
        foreign_key: MODEL_ATTR,
        foreign_display_field: MODEL_ATTR,
        foreign_model: Any = None,
        title: str | None = None,
        parameter_name: str | None = None,
        default_value: UnsetAny = _UNSET,
    ):
        self.foreign_key = foreign_key
        self.foreign_display_field = foreign_display_field
        self.foreign_model = foreign_model
        self.title = title or get_title(foreign_key)
        self.parameter_name = parameter_name or get_parameter_name(foreign_key)
        self.default_value = default_value

    async def lookups(
        self,
        request: Request,
        model: Any,
        run_query: Callable[[Select], Any],
    ) -> list[tuple[str, str]]:
        foreign_key_obj = get_column_obj(self.foreign_key, model)
        if self.foreign_model is None and isinstance(self.foreign_display_field, str):
            raise ValueError("foreign_model is required for string foreign key filters")
        if self.foreign_model is None:
            if isinstance(self.foreign_display_field, str):
                raise ValueError("foreign_model should not be string")

            foreign_display_field_obj = self.foreign_display_field
        else:
            foreign_display_field_obj = get_column_obj(
                self.foreign_display_field, self.foreign_model
            )
        if not self.foreign_model:
            self.foreign_model = get_model_from_column(foreign_display_field_obj)
        foreign_column = next(iter(foreign_key_obj.foreign_keys)).column
        foreign_model_key_name = get_attr_key_for_column(
            self.foreign_model, foreign_column
        )
        foreign_model_key_obj = getattr(self.foreign_model, foreign_model_key_name)

        return [("__all", "All")] + [
            (str(key), str(value))
            for key, value in await run_query(
                select(foreign_model_key_obj, foreign_display_field_obj).distinct()
            )
        ]

    async def get_filtered_query(self, query: Select, value: Any, model: Any) -> Select:
        if value == "":
            _warn_legacy_all_value()

        if _is_all_value(value):
            return query

        foreign_key_obj = get_column_obj(self.foreign_key, model)

        if value is None:
            if self.default_value is _UNSET:
                return query
            value = self.default_value

        column_type = foreign_key_obj.type
        if isinstance(column_type, Integer):
            value = int(value)

        return query.filter(foreign_key_obj == value)


class OperationColumnFilter:
    """Universal filter that provides appropriate filter types based on column type"""

    has_operator = True
    template = "sqladmin/filters/operation_filter.html"

    def __init__(
        self,
        column: MODEL_ATTR,
        title: str | None = None,
        parameter_name: str | None = None,
    ):
        self.column = column
        self.title = title or get_title(column)
        self.parameter_name = parameter_name or get_parameter_name(column)

    def get_operation_options(self, column_obj: Any) -> list[tuple[str, str]]:
        """Return operation options based on column type"""
        if self._is_string_type(column_obj):
            return [
                ("contains", "Contains"),
                ("equals", "Equals"),
                ("starts_with", "Starts with"),
                ("ends_with", "Ends with"),
            ]

        if self._is_numeric_type(column_obj):
            return [
                ("equals", "Equals"),
                ("greater_than", "Greater than"),
                ("less_than", "Less than"),
            ]

        if self._is_date_type(column_obj):
            return [
                ("equals", "Equals"),
                ("greater_than", "Greater than"),
                ("less_than", "Less than"),
            ]

        if self._is_uuid_type(column_obj):
            return [
                ("equals", "Equals"),
                ("contains", "Contains"),
                ("starts_with", "Starts with"),
            ]

        return [
            ("equals", "Equals"),
        ]

    def get_operation_options_for_model(self, model: Any) -> list[tuple[str, str]]:
        """Return operation options based on column type for given model"""
        column_obj = get_column_obj(self.column, model)
        return self.get_operation_options(column_obj)

    def _is_string_type(self, column_obj: Any) -> bool:
        return isinstance(column_obj.type, (String, Text, _Binary))

    def _is_numeric_type(self, column_obj: Any) -> bool:
        return isinstance(
            column_obj.type, (Integer, Numeric, Float, BigInteger, SmallInteger)
        )

    def _is_date_type(self, column_obj: Any) -> bool:
        return isinstance(column_obj.type, (Date, DateTime))

    def _is_uuid_type(self, column_obj: Any) -> bool:
        # Check if UUID support is available and column is UUID type
        return HAS_UUID_SUPPORT and isinstance(column_obj.type, Uuid)

    def _convert_value_for_column(
        self, value: str, column_obj: Any, operation: str = "equals"
    ) -> Any:
        if not value:
            return None

        column_type = column_obj.type

        converters: list[tuple[tuple[type[TypeEngine], ...], Callable[[str], Any]]] = [
            ((String, Text, _Binary), str),
            ((Integer, BigInteger, SmallInteger), int),
            ((Numeric, Float), float),
            ((DateTime,), datetime.datetime.fromisoformat),
            ((Date,), datetime.date.fromisoformat),
        ]

        try:
            for types, converter in converters:
                if isinstance(column_type, types):
                    return converter(value)

            if HAS_UUID_SUPPORT and isinstance(column_type, Uuid):
                return (
                    str(value.strip())
                    if operation in ("contains", "starts_with")
                    else uuid.UUID(value.strip())
                )

        except (ValueError, TypeError):
            return None

        return value

    async def lookups(
        self,
        request: Request,
        model: Any,
        run_query: Callable[[Select], Any],
    ) -> list[tuple[str, str]]:
        # This method is not used for has_operator=True filters
        # The UI uses get_operation_options_for_model instead
        return []

    async def get_filtered_query(
        self,
        query: Select,
        operation: str,
        value: Any,
        model: Any,
    ) -> Select:
        """Handle filtering with separate operation and value parameters"""
        if not value or value == "" or not operation:
            return query

        column_obj = get_column_obj(self.column, model)
        converted_value = self._convert_value_for_column(
            str(value).strip(),
            column_obj,
            operation,
        )

        if converted_value is None:
            return query

        if operation == "contains":
            if self._is_uuid_type(column_obj):
                # For UUID, cast to text for LIKE operations
                search_value = f"%{str(value).strip()}%"
                return query.filter(column_obj.cast(String).ilike(search_value))

            return query.filter(column_obj.ilike(f"%{str(value).strip()}%"))

        if operation == "equals":
            return query.filter(column_obj == converted_value)

        if operation == "starts_with":
            if self._is_uuid_type(column_obj):
                # For UUID, cast to text for LIKE operations
                search_value = f"{str(value).strip()}%"
                return query.filter(column_obj.cast(String).ilike(search_value))

            return query.filter(column_obj.startswith(str(value).strip()))

        if operation == "ends_with":
            return query.filter(column_obj.endswith(str(value).strip()))
        if operation == "greater_than":
            return query.filter(column_obj > converted_value)
        if operation == "less_than":
            return query.filter(column_obj < converted_value)

        return query
