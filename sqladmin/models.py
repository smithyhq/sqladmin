from __future__ import annotations

import builtins
import inspect as inspect_module
import json
import logging
import time
import warnings
from collections.abc import AsyncGenerator, Callable, Sequence
from enum import Enum
from functools import cached_property, partial
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    no_type_check,
)
from typing import cast as typing_cast
from urllib.parse import urlencode

import anyio
from sqlalchemy import (
    Column,
    ColumnElement,
    String,
    asc,
    cast,
    desc,
    false,
    func,
    inspect,
    or_,
)
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.orm import RelationshipProperty, aliased, selectinload
from sqlalchemy.orm.collections import InstrumentedList, InstrumentedSet
from sqlalchemy.orm.exc import DetachedInstanceError, UnmappedColumnError
from sqlalchemy.sql.elements import ClauseElement
from sqlalchemy.sql.expression import Select, select
from starlette import status
from starlette.datastructures import URL
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from wtforms import Field, Form

from sqladmin._queries import Query
from sqladmin._types import (
    _UNSET,
    BASE_FORMATTERS_TYPE,
    COLUMN_FORMATTER_TYPE,
    MODEL_ATTR,
    SESSION_MAKER,
    ColumnFilter,
    OperationColumnFilter,
    SimpleColumnFilter,
    StrEnum,
)
from sqladmin.ajax import create_ajax_loader
from sqladmin.audit import AuditEntry
from sqladmin.authorization import (
    Action,
    AllowAllAuthorizationBackend,
    AuthorizationBackend,
    custom_action,
)
from sqladmin.exceptions import ImproperlyConfigured, InvalidModelError
from sqladmin.formatters import BASE_FORMATTERS
from sqladmin.forms import (
    WTFORMS_ATTRS,
    ModelConverter,
    ModelConverterBase,
    get_model_form,
)
from sqladmin.helpers import (
    Writer,
    default_encoder,
    get_attr_key_for_column,
    get_direction,
    get_object_identifier,
    get_primary_key_attr_names,
    get_primary_keys,
    object_identifier_values,
    prettify_class_name,
    secure_filename,
    slugify_class_name,
    stream_to_csv,
)

# stream_to_csv,
from sqladmin.pagination import Pagination
from sqladmin.pretty_export import PrettyExport
from sqladmin.templating import Jinja2Templates

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session

    from sqladmin.application import BaseAdmin

__all__ = [
    "BaseView",
    "ModelView",
    "ModelView",
]


_ALLOW_ALL = AllowAllAuthorizationBackend()


# The ``can_*`` flag that turns each built-in action off (``list`` has none).
_ACTION_FLAGS: dict[Action, str | None] = {
    Action.LIST: None,
    Action.DETAILS: "can_view_details",
    Action.CREATE: "can_create",
    Action.EDIT: "can_edit",
    Action.DELETE: "can_delete",
    Action.EXPORT: "can_export",
    Action.IMPORT: "can_import",
}
_ACCESSIBLE_CACHE_ATTR = "sqladmin_accessible_views"


class ModelViewMeta(type):
    """Metaclass used to specify class variables in ModelView.

    Danger:
        This class should almost never be used directly.
    """

    @no_type_check
    def __new__(mcs, name, bases, attrs: dict, **kwargs: Any):
        cls: type[ModelView] = super().__new__(mcs, name, bases, attrs)

        model = kwargs.get("model")

        if not model:
            return cls

        try:
            inspect(model)
        except NoInspectionAvailable as exc:
            raise InvalidModelError(
                f"Class {model.__name__} is not a SQLAlchemy model."
            ) from exc

        cls.pk_columns = get_primary_keys(model)
        cls.pk_attr_names = get_primary_key_attr_names(model)
        cls.identity = slugify_class_name(model.__name__)
        cls.model = model

        cls.name = attrs.get("name", prettify_class_name(cls.model.__name__))
        cls.name_plural = attrs.get("name_plural", f"{cls.name}s")

        mcs._check_conflicting_options(["column_list", "column_exclude_list"], attrs)
        mcs._check_conflicting_options(["form_columns", "form_excluded_columns"], attrs)
        mcs._check_conflicting_options(
            ["column_details_list", "column_details_exclude_list"], attrs
        )
        mcs._check_conflicting_options(
            ["column_export_list", "column_export_exclude_list"], attrs
        )
        mcs._check_conflicting_options(
            ["column_import_list", "column_import_exclude_list"], attrs
        )

        return cls

    @classmethod
    def _check_conflicting_options(mcs, keys: list[str], attrs: dict) -> None:
        if all(k in attrs for k in keys):
            raise AssertionError(f"Cannot use {' and '.join(keys)} together.")


class BaseModelView:
    identity: ClassVar[str] = ""

    def _authorization_backend(self) -> AuthorizationBackend:
        # A view not yet added to an Admin has no backend: allow everything.
        admin = getattr(self, "_admin_ref", None)
        return getattr(admin, "authorization_backend", _ALLOW_ALL)

    def has_permission(
        self, request: Request, action: str, obj: Any | None = None
    ) -> bool:
        """Ask the configured authorization backend about one action on this view.

        Returns `True` when no
        [`AuthorizationBackend`][sqladmin.authorization.AuthorizationBackend]
        is configured, so this is safe to call from templates and custom views
        regardless of setup.

        ???+ usage
            ```python
            {% if model_view.has_permission(request, "delete") %}
            ```
        """

        return self._authorization_backend().has_permission(
            request, self.identity, action, obj
        )

    def is_visible(self, request: Request) -> bool:
        """Override this method if you want dynamically
        hide or show administrative views from SQLAdmin menu structure
        By default, item is visible in menu.
        Both is_visible and is_accessible to be displayed in menu.
        """
        return True

    def _authorization_actions(self) -> Sequence[str]:
        """Every action that could grant access to this view."""

        # A custom page has nothing to list, so ``list`` means viewing it.
        return (Action.LIST,)

    def is_accessible(self, request: Request) -> bool:
        """Override this method to add permission checks.

        Gates the menu entry and every route of this view. By default a
        `ModelView` is accessible when the configured
        [`AuthorizationBackend`][sqladmin.authorization.AuthorizationBackend]
        allows at least one action on it -- a built-in action its ``can_*``
        flags leave on, or one of the view's own `@action` endpoints. A custom
        page (`BaseView`) is accessible when ``list`` is allowed on it.
        Everyone gets in when no backend is configured. Override it to hide
        the view on your own terms.
        """

        # The menu asks several times per page; the answer can't change
        # within a request.
        cache = getattr(request.state, _ACCESSIBLE_CACHE_ATTR, None)
        if cache is None:
            cache = {}
            setattr(request.state, _ACCESSIBLE_CACHE_ATTR, cache)
        if id(self) not in cache:
            cache[id(self)] = any(
                self.has_permission(request, action)
                for action in self._authorization_actions()
            )
        return cache[id(self)]


class BaseView(BaseModelView):
    """Base class for defining admnistrative views for the model.

    ???+ usage
        ```python
        from sqladmin import BaseView, expose

        class CustomAdmin(BaseView):
            name = "Custom Page"
            icon = "fa-solid fa-chart-line"

            @expose("/custom", methods=["GET"])
            async def test_page(self, request: Request):
                return await self.templates.TemplateResponse(request, "custom.html")

        admin.add_base_view(CustomAdmin)
        ```
    """

    # Internals
    is_model: ClassVar[bool] = False
    templates: ClassVar[Jinja2Templates]
    _admin_ref: ClassVar[BaseAdmin]

    name: ClassVar[str] = ""
    """Name of the view to be displayed."""

    identity: ClassVar[str] = ""
    """Same as name but it will be used for URL of the endpoints."""

    methods: ClassVar[list[str]] = ["GET"]
    """List of method names for the endpoint.
    By default it's set to `["GET"]` only.
    """

    include_in_schema: ClassVar[bool] = True
    """Control whether this endpoint
    should be included in the schema.
    """

    icon: ClassVar[str] = ""
    """Display icon for ModelAdmin in the sidebar.
    Currently only supports FontAwesome and Tabler icons.
    """

    category: ClassVar[str] = ""
    """Category name to group views together."""

    category_icon: ClassVar[str] = ""
    """Display icon for category in the sidebar."""


class ModelView(BaseView, metaclass=ModelViewMeta):
    """Base class for defining admnistrative behaviour for the model.

    ???+ usage
        ```python
        from sqladmin import ModelView

        from mymodels import User # SQLAlchemy model

        class UserAdmin(ModelView, model=User):
            can_create = True
        ```
    """

    model: ClassVar[type]

    # Internals
    pk_columns: ClassVar[tuple[Column]]
    pk_attr_names: ClassVar[tuple[str, ...]]
    session_maker: ClassVar[SESSION_MAKER]
    is_async: ClassVar[bool] = False
    is_model: ClassVar[bool] = True
    ajax_lookup_url: ClassVar[str] = ""

    name_plural: ClassVar[str] = ""
    """Plural name of ModelView.
    Default value is Model class name + `s`.
    """

    # Permissions
    can_create: ClassVar[bool] = True
    """Permission for creating new Models. Default value is set to `True`."""

    can_edit: ClassVar[bool] = True
    """Permission for editing Models. Default value is set to `True`."""

    can_delete: ClassVar[bool] = True
    """Permission for deleting Models. Default value is set to `True`."""

    can_view_details: ClassVar[bool] = True
    """Permission for viewing full details of Models.
    Default value is set to `True`.
    """

    can_export: ClassVar[bool] = True
    """Permission for exporting lists of Models.
    Default value is set to `True`.
    """

    can_import: ClassVar[bool] = False
    """Permission for importing lists of Models.
    Default value is set to `False`.
    """

    max_import_file_size: ClassVar[int] = 5 * 1024 * 1024
    """Maximum import CSV file size in bytes for this ModelView."""

    max_reported_missed_rows: ClassVar[int] = 100
    """Maximum missed rows included in import result payload."""

    import_max_rows: ClassVar[int] = 0
    """Maximum number of data rows allowed for import.
    Unlimited by default.
    """

    # List page
    column_list: ClassVar[str | Sequence[MODEL_ATTR]] = []
    """List of columns to display in `List` page.
    Columns can either be string names or SQLAlchemy columns.

    ???+ note
        By default only Model primary key is displayed.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_list = [User.id, User.name]
        ```
    """

    column_exclude_list: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of columns to exclude in `List` page.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_exclude_list = [User.id, User.name]
        ```
    """

    column_formatters: ClassVar[dict[MODEL_ATTR, COLUMN_FORMATTER_TYPE]] = {}
    """Dictionary of list view column formatters.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_formatters = {User.name: lambda m, a: m.name[:10]}
        ```

    The format function has the prototype:
    ???+ formatter
        ```python
        def formatter(model, attribute, request):
            # `model` is the model instance
            # `attribute` is the name of the attribute being rendered
            # `request` is a starlette.requests.Request, and is optional
            pass
        ```

    The formatter can also be an `async def` function.
    """

    page_size: ClassVar[int] = 10
    """Default number of items to display in `List` page pagination.
    Default value is set to `10`.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            page_size = 25
        ```
    """

    page_size_options: ClassVar[Sequence[int]] = [10, 25, 50, 100]
    """Pagination choices displayed in `List` page.
    Default value is set to `[10, 25, 50, 100]`.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            page_size_options = [50, 100]
        ```
    """

    column_searchable_list: ClassVar[Sequence[MODEL_ATTR]] = []
    """A collection of the searchable columns.
    It is assumed that only text-only fields are searchable,
    but it is up to the model implementation to decide.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_searchable_list = [User.name]
        ```
    """

    search_auto_submit: ClassVar[bool] = True
    """Automatically submit search while typing in list view.

    When set to `True`, typing in the search input triggers a delayed search.
    Set to `False` to require pressing `Enter` or clicking the search button.
    """

    column_filters: ClassVar[Sequence[ColumnFilter]] = []
    """Collection of the filterable columns for the list view.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_filters = [User.is_admin]
        ```
    """

    column_sortable_list: ClassVar[Sequence[MODEL_ATTR]] = []
    """Collection of the sortable columns for the list view.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_sortable_list = [User.name]
        ```
    """

    column_default_sort: ClassVar[MODEL_ATTR | tuple[MODEL_ATTR, bool] | list] = []
    """Default sort column if no sorting is applied.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_default_sort = "email"
        ```

    You can use tuple to control ascending descending order. In following example, items
    will be sorted in descending order:

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_default_sort = ("email", True)
        ```

    If you want to sort by more than one column, you can pass a list of tuples

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_default_sort = [("email", True), ("name", False)]
        ```
    """

    # Details page
    column_details_list: ClassVar[str | Sequence[MODEL_ATTR]] = []
    """List of columns to display in `Detail` page.
    Columns can either be string names or SQLAlchemy columns.

    ???+ note
        By default all columns of Model are displayed.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_details_list = [User.id, User.name, User.mail]
        ```
    """

    column_details_exclude_list: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of columns to exclude from displaying in `Detail` page.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_details_exclude_list = [User.mail]
        ```
    """

    column_formatters_detail: ClassVar[dict[MODEL_ATTR, COLUMN_FORMATTER_TYPE]] = {}
    """Dictionary of details view column formatters.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_formatters_detail = {User.name: lambda m, a: m.name[:10]}
        ```

    The format function has the prototype:
    ???+ formatter
        ```python
        def formatter(model, attribute, request):
            # `model` is the model instance
            # `attribute` is the name of the attribute being rendered
            # `request` is a starlette.requests.Request, and is optional
            pass
        ```

    The formatter can also be an `async def` function.
    """

    save_as: ClassVar[bool] = False
    """Set `save_as` to enable a "save as new" feature on admin change forms.

    Normally, objects have three save options:
    ``Save`, `Save and continue editing` and `Save and add another`.

    If save_as is True, `Save and add another` will be replaced
    by a `Save as new` button
    that creates a new object (with a new ID)
    rather than updating the existing object.

    By default, `save_as` is set to `False`.
    """

    save_as_continue: ClassVar[bool] = True
    """When `save_as=True`, the default redirect after saving the new object
    is to the edit view for that object.
    If you set `save_as_continue=False`, the redirect will be to the list view.

    By default, `save_as_continue` is set to `True`.
    """

    # Templates
    list_template: ClassVar[str] = "sqladmin/list.html"
    """List view template. Default is `sqladmin/list.html`."""

    create_template: ClassVar[str] = "sqladmin/create.html"
    """Create view template. Default is `sqladmin/create.html`."""

    details_template: ClassVar[str] = "sqladmin/details.html"
    """Details view template. Default is `sqladmin/details.html`."""

    edit_template: ClassVar[str] = "sqladmin/edit.html"
    """Edit view template. Default is `sqladmin/edit.html`."""

    # Template configuration
    show_compact_lists: ClassVar[bool] = True
    """Show compact lists. Default is `True`. 
    If False, when showing lists of objects, each object will be \
    displayed in a separate line."""

    # Export
    column_export_list: ClassVar[builtins.list[MODEL_ATTR]] = []
    """List of columns to include when exporting.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_export_list = [User.id, User.name]
        ```
    """

    column_export_exclude_list: ClassVar[builtins.list[MODEL_ATTR]] = []
    """List of columns to exclude when exporting.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_export_exclude_list = [User.id, User.name]
        ```
    """

    export_types: ClassVar[builtins.list[str]] = ["csv", "json"]
    """A list of available export filetypes.
    Currently only `csv` is supported.
    """

    export_max_rows: ClassVar[int] = 0
    """Maximum number of rows allowed for export.
    Unlimited by default.
    """

    use_pretty_export: ClassVar[bool] = False
    """
    Enable export of CSV files using column labels and column formatters.

    If set to True, the export will apply column labels and formatting logic 
    used in the list template.
    Otherwise, raw database values and field names will be used.

    You can override cell formatting per column by implementing `custom_export_cell`.
    """

    # Import
    column_import_list: ClassVar[builtins.list[MODEL_ATTR]] = []
    """List of columns to include when importing.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_import_list = [User.id, User.name]
        ```
    """

    column_import_exclude_list: ClassVar[builtins.list[MODEL_ATTR]] = []
    """List of columns to exclude when importing.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_import_exclude_list = [User.id, User.name]
        ```
    """

    # Form
    form: ClassVar[type[Form] | None] = None
    """Form class.
    Override if you want to use custom form for your model.
    Will completely disable form scaffolding functionality.

    ???+ example
        ```python
        class MyForm(Form):
            name = StringField('Name')

        class MyModelView(ModelView, model=User):
            form = MyForm
        ```
    """

    form_base_class: ClassVar[type[Form]] = Form
    """Base form class.
    Will be used by form scaffolding function when creating model form.
    Useful if you want to have custom constructor or override some fields.

    ???+ example
        ```python
        class MyBaseForm(Form):
            def do_something(self):
                pass

        class MyModelView(ModelView, model=User):
            form_base_class = MyBaseForm
        ```
    """

    form_args: ClassVar[dict[str, dict[str, Any]]] = {}
    """Dictionary of form field arguments.
    Refer to WTForms documentation for list of possible options.

    ???+ example
        ```python
        from wtforms.validators import DataRequired

        class MyModelView(ModelView, model=User):
            form_args = dict(
                name=dict(label="User Name", validators=[DataRequired()])
            )
        ```
    """

    form_widget_args: ClassVar[dict[str, dict[str, Any]]] = {}
    """Dictionary of form widget rendering arguments.
    Use this to customize how widget is rendered without using custom template.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            form_widget_args = {
                "email": {
                    "readonly": True,
                },
            }
        ```
    """

    form_columns: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of columns to include in the form.
    Columns can either be string names or SQLAlchemy columns.

    ???+ note
        By default all columns of Model are included in the form.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            form_columns = [User.name, User.mail]
        ```
    """

    form_excluded_columns: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of columns to exclude from the form.
    Columns can either be string names or SQLAlchemy columns.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            form_excluded_columns = [User.id]
        ```
    """

    form_overrides: ClassVar[dict[str, type[Field]]] = {}
    """Dictionary of form column overrides.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            form_overrides = dict(name=wtf.FileField)
        ```
    """

    form_include_pk: ClassVar[bool] = False
    """Control if form should include primary key columns or not.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            form_include_pk = True
        ```
    """

    form_ajax_refs: ClassVar[dict[str, dict]] = {}
    """Use Ajax for foreign key model loading.
    Should contain dictionary, where key is field name and
    value is a dictionary which configures Ajax lookups.

    ???+example
        ```python
        class UserAdmin(ModelAdmin, model=User):
            form_ajax_refs = {
                'address': {
                    'fields': ('street', 'zip_code'),
                    'order_by': ('id',),
                }
            }
        ```
    """

    form_converter: ClassVar[type[ModelConverterBase]] = ModelConverter
    """Custom form converter class.
    Useful if you want to add custom form conversion in addition to the defaults.

    ???+ example
        ```python
        class PhoneNumberConverter(ModelConverter):
            pass

        class UserAdmin(ModelAdmin, model=User):
            form_converter = PhoneNumberConverter
        ```
    """

    form_rules: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of model fields controlling the create and edit forms.

    Fields can be given as strings or SQLAlchemy attributes (e.g. `User.name`).
    The order of this list sets the order in which the fields are rendered.
    Fields must also be part of the form columns, i.e. included in
    `form_columns` if set and not excluded by `form_excluded_columns`. Unknown
    names are ignored and duplicates do not render the field twice. If none of
    the rules match an eligible field, `ImproperlyConfigured` is raised when
    the view is initialized.

    If set, this takes precedence over `form_create_rules` and
    `form_edit_rules`. If not set, those lists are used instead.

    ???+ example
        ```python
        class UserAdmin(ModelAdmin, model=User):
            form_rules = [
                "first_name",
                "last_name",
            ]
        ```
    """

    form_create_rules: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of model fields controlling the create form.

    Fields can be given as strings or SQLAlchemy attributes (e.g. `User.name`).
    The order of this list sets the order in which the fields are rendered.
    Fields must also be part of the form columns, i.e. included in
    `form_columns` if set and not excluded by `form_excluded_columns`. Unknown
    names are ignored and duplicates do not render the field twice. If none of
    the rules match an eligible field, `ImproperlyConfigured` is raised when
    the view is initialized.
    Ignored when `form_rules` is set.
    """

    form_edit_rules: ClassVar[Sequence[MODEL_ATTR]] = []
    """List of model fields controlling the edit form.

    Fields can be given as strings or SQLAlchemy attributes (e.g. `User.name`).
    The order of this list sets the order in which the fields are rendered.
    Fields must also be part of the form columns, i.e. included in
    `form_columns` if set and not excluded by `form_excluded_columns`. Unknown
    names are ignored and duplicates do not render the field twice. If none of
    the rules match an eligible field, `ImproperlyConfigured` is raised when
    the view is initialized.
    Ignored when `form_rules` is set.
    """

    # General options
    column_labels: ClassVar[dict[MODEL_ATTR, str]] = {}
    """A mapping of column labels, used to map column names to new names.
    Dictionary keys can be string names or SQLAlchemy columns with string values.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_labels = {User.mail: "Email"}
        ```
    """

    column_type_formatters: ClassVar[BASE_FORMATTERS_TYPE] = BASE_FORMATTERS
    """Dictionary of value type formatters to be used in the list view.

    By default, two types are formatted:

        - None will be displayed as an empty string
        - bool will be displayed as a checkmark if it is True otherwise as an X.

    If you don't like the default behavior and don't want any type formatters applied,
    just override this property with an empty dictionary:

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_type_formatters = dict()
        ```
    """

    column_type_formatters_detail: ClassVar[BASE_FORMATTERS_TYPE] = BASE_FORMATTERS
    """Dictionary of value type formatters to be used in the details view.

    By default, two types are formatted:

        - None will be displayed as an empty string
        - bool will be displayed as a checkmark if it is True otherwise as an X.

    If you don't like the default behavior and don't want any type formatters applied,
    just override this property with an empty dictionary:

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            column_type_formatters_detail = dict()
        ```
    """

    non_link_related_fields: ClassVar[builtins.list[MODEL_ATTR]] = []
    """Relationship fields that should be rendered as plain text instead of links.

    Values can be relationship attributes or string field names.

    ???+ example
        ```python
        class UserAdmin(ModelView, model=User):
            non_link_related_fields = [User.profile, "addresses"]
        ```
    """

    def __init__(self) -> None:
        self._mapper = inspect(self.model)
        self._prop_names = [attr.key for attr in self._mapper.attrs]
        self._relations = [
            getattr(self.model, relation.key) for relation in self._mapper.relationships
        ]
        self._relation_names = [relation.key for relation in self._mapper.relationships]

        self._non_link_related_fields = [
            self._get_prop_name(item) for item in self.non_link_related_fields
        ]

        self._column_labels = self._build_column_pairs(self.column_labels)
        self._column_labels_value_by_key = {
            v: k for k, v in self._column_labels.items()
        }

        self._list_prop_names = self.get_list_columns()
        self._list_relation_loads = self._build_relation_loads(self._list_prop_names)

        self._details_prop_names = self.get_details_columns()
        self._details_relation_loads = self._build_relation_loads(
            self._details_prop_names
        )

        self._list_formatters = self._build_column_pairs(self.column_formatters)
        self._detail_formatters = self._build_column_pairs(
            self.column_formatters_detail
        )
        self._list_formatter_accepts_request = self._build_formatter_request_support(
            self._list_formatters
        )
        self._detail_formatter_accepts_request = self._build_formatter_request_support(
            self._detail_formatters
        )

        self._form_prop_names = self.get_form_columns()
        self._form_relation_names = [
            name for name in self._form_prop_names if name in self._relation_names
        ]
        self._form_relations = [
            getattr(self.model, name) for name in self._form_relation_names
        ]
        self._form_overrides = self._build_column_pairs(self.form_overrides)

        self._export_prop_names = self.get_export_columns()
        self._export_relation_loads = self._build_relation_loads(
            self._export_prop_names
        )

        self._import_prop_names = self.get_import_columns()

        self._search_fields = [
            self._get_prop_name(attr) for attr in self.column_searchable_list
        ]
        self._sort_fields = [
            self._get_prop_name(attr) for attr in self.column_sortable_list
        ]

        self._form_ajax_refs = {}
        for name, options in self.form_ajax_refs.items():
            self._form_ajax_refs[name] = create_ajax_loader(
                model_admin=self, name=name, options=options
            )

        self._ajax_relation_names: set[str] = set(self._form_ajax_refs.keys())

        self._refresh_form_rules_cache()

        if self.form is None:
            self._resolve_form_rules(self._form_create_rules)
            if self._form_edit_rules is not self._form_create_rules:
                self._resolve_form_rules(self._form_edit_rules)

        self._custom_actions_in_list: dict[str, str] = {}
        self._custom_actions_in_detail: dict[str, str] = {}
        self._custom_actions_confirmation: dict[str, str] = {}
        self._custom_actions_methods: dict[str, Literal["GET", "POST"]] = {}

        self._column_type_formatters = self.column_type_formatters.copy()
        if (
            self.column_type_formatters != BASE_FORMATTERS
            and self.column_type_formatters_detail == BASE_FORMATTERS
        ):
            # If you want to apply filters for types on all pages
            self._column_type_formatters_detail = self.column_type_formatters.copy()
        else:
            self._column_type_formatters_detail = (
                self.column_type_formatters_detail.copy()
            )

    def _run_arbitrary_query_sync(self, stmt: ClauseElement) -> Any:
        with self.session_maker(expire_on_commit=False) as session:
            result = session.execute(stmt)
            return result.all()

    async def _run_arbitrary_query(self, stmt: ClauseElement) -> Any:
        if self.is_async:
            async with self.session_maker(expire_on_commit=False) as session:
                result = await session.execute(stmt)
                return result.all()
        else:
            return await anyio.to_thread.run_sync(self._run_arbitrary_query_sync, stmt)

    def _run_query_sync(self, stmt: ClauseElement) -> Any:
        with self.session_maker(expire_on_commit=False) as session:
            result = session.execute(stmt)
            return result.scalars().unique().all()

    async def _run_query(self, stmt: ClauseElement) -> Any:
        if self.is_async:
            async with self.session_maker(expire_on_commit=False) as session:
                result = await session.execute(stmt)
                return result.scalars().unique().all()
        else:
            return await anyio.to_thread.run_sync(self._run_query_sync, stmt)

    def _identity_for_object(self, obj: Any) -> str:
        if isinstance(obj, self.model):
            return self.identity
        return slugify_class_name(obj.__class__.__name__)

    def _url_for_delete(self, request: Request, obj: Any) -> str:
        pk = get_object_identifier(obj)
        query_params = urlencode({"pks": pk})
        url = request.url_for("admin:delete", identity=self._identity_for_object(obj))
        return str(url) + "?" + query_params

    def _url_for_details_with_prop(self, request: Request, obj: Any, prop: str) -> URL:
        target = getattr(obj, prop, None)
        if target is None:
            return URL()
        return self._build_url_for("admin:details", request, target)

    def _url_for_action(self, request: Request, action_name: str) -> str:
        return str(request.url_for(f"admin:action-{self.identity}-{action_name}"))

    def _build_url_for(self, name: str, request: Request, obj: Any) -> URL:
        return request.url_for(
            name,
            identity=self._identity_for_object(obj),
            pk=get_object_identifier(obj),
        )

    def _get_prop_name(self, prop: MODEL_ATTR) -> str:
        return prop if isinstance(prop, str) else prop.key

    def _build_relation_loads(self, prop_names: Sequence[str]) -> builtins.list[Any]:
        """`selectinload` options for the relationships that `prop_names` read.

        A dotted name such as `"user.profile.id"` loads each relationship on
        its path, so reading it for every row of a page does not lazy-load
        (in a new session) once per row. The path stops at a `dynamic` or
        `write_only` relationship, which cannot be eager-loaded.
        """
        loads: builtins.list[Any] = []
        for name in prop_names:
            model: Any = self.model
            load: Any = None
            for part in name.split("."):
                rel = inspect(model).relationships.get(part)
                if rel is None or rel.lazy in ("dynamic", "write_only"):
                    break
                attr = getattr(model, part)
                load = selectinload(attr) if load is None else load.selectinload(attr)
                model = rel.mapper.class_
            if load is not None:
                loads.append(load)
        return loads

    def _get_default_sort(self) -> builtins.list[tuple[str, bool]]:
        if self.column_default_sort:
            if isinstance(self.column_default_sort, list):
                return self.column_default_sort
            if isinstance(self.column_default_sort, tuple):
                return [self.column_default_sort]

            return [(self.column_default_sort, False)]

        return [(name, False) for name in self.pk_attr_names]

    def _default_formatter(self, value: Any) -> Any:
        value_class = type(value)

        if value_class in self._column_type_formatters:
            formatter = self._column_type_formatters[value_class]
            return formatter(value)

        elif value_class is InstrumentedList:
            return [self._default_formatter(item) for item in value]

        elif value_class is InstrumentedSet:
            return {self._default_formatter(item) for item in value}

        if hasattr(value, "__class__") and hasattr(value.__class__, "__bases__"):
            parents = value.__class__.__bases__
            for parent_class in parents:
                if parent_class in self._column_type_formatters:
                    formatter = self._column_type_formatters[parent_class]
                    return formatter(value)

        return value

    def _default_formatter_detail(self, value: Any) -> Any:
        value_class = type(value)

        if value_class in self._column_type_formatters_detail:
            formatter = self._column_type_formatters_detail[value_class]
            return formatter(value)

        elif value_class is InstrumentedList:
            return [self._default_formatter_detail(item) for item in value]

        elif value_class is InstrumentedSet:
            return {self._default_formatter_detail(item) for item in value}

        if hasattr(value, "__class__") and hasattr(value.__class__, "__bases__"):
            parents = value.__class__.__bases__
            for parent_class in parents:
                if parent_class in self._column_type_formatters_detail:
                    formatter = self._column_type_formatters_detail[parent_class]
                    return formatter(value)

        return value

    def _formatter_accepts_request(self, formatter: Callable[..., Any]) -> bool:
        try:
            parameters = inspect_module.signature(formatter).parameters.values()
        except (TypeError, ValueError):
            return False

        positional_count = 0
        for parameter in parameters:
            if parameter.kind == inspect_module.Parameter.VAR_POSITIONAL:
                return True
            if parameter.kind in {
                inspect_module.Parameter.POSITIONAL_ONLY,
                inspect_module.Parameter.POSITIONAL_OR_KEYWORD,
            }:
                positional_count += 1

        return positional_count >= 3

    def _build_formatter_request_support(
        self, formatters: dict[str, Callable[..., Any]]
    ) -> dict[str, bool]:
        return {
            prop: self._formatter_accepts_request(formatter)
            for prop, formatter in formatters.items()
        }

    def _call_formatter(
        self,
        formatter: Callable[..., Any],
        obj: Any,
        prop: str,
        request: Request | None = None,
        accepts_request: bool = False,
    ) -> Any:
        if request is not None and accepts_request:
            return formatter(obj, prop, request)

        return formatter(obj, prop)

    def validate_page_number(self, number: str | None, default: int) -> int:
        if not number:
            return default

        try:
            return int(number)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid page or pageSize parameter",
            ) from exc

    async def count(self, request: Request, stmt: Select | None = None) -> int:
        if stmt is None:
            stmt = self.count_query(request)
        rows = await self._run_query(stmt)
        return rows[0]

    async def list(self, request: Request) -> Pagination:
        page = self.validate_page_number(request.query_params.get("page"), 1)
        page_size = self.validate_page_number(
            request.query_params.get("pageSize"), self.page_size
        )
        page_size = min(page_size, max(self.page_size_options))
        if page_size < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid page or pageSize parameter",
            )
        search = request.query_params.get("search", None)

        stmt = self.list_query(request)
        stmt = stmt.options(*self._list_relation_loads)

        for filter_ in self.get_filters():
            filter_param_name = filter_.parameter_name
            filter_value = request.query_params.get(filter_param_name)
            default_value = getattr(filter_, "default_value", _UNSET)

            if filter_value or default_value is not _UNSET:
                if hasattr(filter_, "has_operator") and filter_.has_operator:
                    # Use operation-based filtering
                    operation_filter = typing_cast(OperationColumnFilter, filter_)
                    operation_param = request.query_params.get(
                        f"{filter_param_name}_op"
                    )
                    if operation_param:
                        stmt = await operation_filter.get_filtered_query(
                            stmt, operation_param, filter_value, self.model
                        )
                else:
                    # Use simple filtering for filters without operators
                    simple_filter = typing_cast(SimpleColumnFilter, filter_)
                    stmt = await simple_filter.get_filtered_query(
                        stmt, filter_value, self.model
                    )

        stmt = self.sort_query(stmt, request)

        if search:
            stmt = self.search_query(stmt=stmt, term=search)

        count = await self.count(
            request, select(func.count()).select_from(stmt.subquery())
        )

        # Clamp before the offset is built: an out-of-range page would otherwise
        # reach the driver as a huge or negative OFFSET.
        page = min(max(page, 1), Pagination.max_page(count, page_size))

        stmt = stmt.limit(page_size).offset((page - 1) * page_size)
        rows = await self._run_query(stmt)

        return Pagination(
            rows=rows,
            page=page,
            page_size=page_size,
            count=count,
        )

    async def get_model_objects(
        self, request: Request, limit: int | None = 0
    ) -> builtins.list[Any]:
        # For unlimited rows this should pass None
        limit = None if limit == 0 else limit
        stmt = self.list_query(request).limit(limit)

        stmt = stmt.options(*self._export_relation_loads)

        rows = await self._run_query(stmt)
        return rows

    async def _get_object_by_pk(self, stmt: Select) -> Any:
        rows = await self._run_query(stmt)
        return rows[0] if rows else None

    async def get_object_for_details(self, request: Request) -> Any:
        stmt = self.details_query(request)
        return await self._get_object_by_pk(stmt)

    async def get_object_for_edit(self, request: Request) -> Any:
        stmt = self.form_edit_query(request)
        return await self._get_object_by_pk(stmt)

    async def get_form_data_for_edit(self, obj: Any) -> dict[str, Any]:
        result = {}
        pk_value = get_object_identifier(obj)
        parent_stmt = self._stmt_by_identifier(str(pk_value))
        for name in self._form_prop_names:
            if name in self._ajax_relation_names:
                relation = self._mapper.relationships[name]
                target = relation.mapper.class_
                direction = get_direction(relation)
                if direction in ("ONETOMANY", "MANYTOMANY"):
                    whereclause = parent_stmt.whereclause
                    if whereclause is None:
                        continue
                    # Alias the target so the join stays valid when the
                    # relationship points back to the model's own table.
                    # No DISTINCT: _run_query dedupes entities via .unique(),
                    # and DISTINCT breaks on column types without equality
                    # (e.g. PostgreSQL json, #1168).
                    target_alias = aliased(target, flat=True)
                    stmt = (
                        select(target_alias)
                        .select_from(self.model)
                        .join(getattr(self.model, name).of_type(target_alias))
                        .where(whereclause)
                    )
                    result[name] = await self._run_query(stmt)
                else:
                    try:
                        fk_attr = get_attr_key_for_column(
                            self._mapper, relation.local_remote_pairs[0][0]
                        )
                    except UnmappedColumnError:
                        # e.g. a custom ``primaryjoin`` on a column left out
                        # with ``exclude_properties``: leave the field empty.
                        fk_value = None
                    else:
                        fk_value = getattr(obj, fk_attr, None)
                    if fk_value is not None:
                        target_pk = get_primary_keys(target)[0]
                        stmt = select(target).where(target_pk == fk_value)
                        rows = await self._run_query(stmt)
                        result[name] = rows[0] if rows else None
                    else:
                        result[name] = None
            else:
                value = getattr(obj, name, None)
                wtf_key = WTFORMS_ATTRS.get(name, name)
                result[wtf_key] = value
        return result

    async def get_object_for_delete(self, value: Any) -> Any:
        stmt = self._stmt_by_identifier(value)
        return await self._get_object_by_pk(stmt)

    async def get_object_filepath(self, identifier: str, column_name: str) -> Path:
        stmt = self._stmt_by_identifier(identifier)
        obj = await self._get_object_by_pk(stmt)

        if column_name not in self._mapper.columns:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Unknown column."
            )

        column_value = getattr(obj, column_name)
        from sqladmin.helpers import (
            get_column_storage_roots,
            is_http_url,
            resolve_storage_path,
            validate_servable_file_path,
        )

        path = resolve_storage_path(column_value)
        if path is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        if is_http_url(path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Remote URLs are not served.",
            )

        allowed_roots = get_column_storage_roots(self._mapper.columns[column_name])
        try:
            return validate_servable_file_path(path, allowed_roots)
        except ValueError as exc:
            message = str(exc)
            if message == "File not found":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND) from exc
            if message == "File path not allowed":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail=message
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=message
            ) from exc

    def _stmt_by_identifier(self, identifier: str) -> Select:
        stmt = select(self.model)
        pks = get_primary_keys(self.model)
        values = object_identifier_values(identifier, self.model)
        conditions = [pk == value for (pk, value) in zip(pks, values)]

        return stmt.where(*conditions)

    async def get_prop_value(self, obj: Any, prop: str) -> Any:
        for part in prop.split("."):
            try:
                obj = getattr(obj, part, None)
            except DetachedInstanceError:
                obj = await self._lazyload_prop(obj, part)

        if isinstance(obj, Enum) and not isinstance(obj, StrEnum):
            obj = obj.name

        return obj

    async def _lazyload_prop(self, obj: Any, prop: str) -> Any:
        if self.is_async:
            async with self.session_maker() as session:
                session.add(obj)
                return await session.run_sync(lambda sess: getattr(obj, prop))
        else:
            with self.session_maker() as session:
                session.add(obj)
                return await anyio.to_thread.run_sync(lambda: getattr(obj, prop))

    async def get_list_value(
        self, obj: Any, prop: str, request: Request | None = None
    ) -> tuple[Any, Any]:
        """Get tuple of (value, formatted_value) for the list view."""

        value = await self.get_prop_value(obj, prop)
        formatter = self._list_formatters.get(prop)
        formatted_value = (
            self._call_formatter(
                formatter,
                obj,
                prop,
                request,
                self._list_formatter_accepts_request.get(prop, False),
            )
            if formatter
            else self._default_formatter(value)
        )
        if inspect_module.isawaitable(formatted_value):
            formatted_value = await formatted_value
        return value, formatted_value

    async def get_detail_value(
        self, obj: Any, prop: str, request: Request | None = None
    ) -> tuple[Any, Any]:
        """Get tuple of (value, formatted_value) for the detail view."""

        value = await self.get_prop_value(obj, prop)
        formatter = self._detail_formatters.get(prop)
        formatted_value = (
            self._call_formatter(
                formatter,
                obj,
                prop,
                request,
                self._detail_formatter_accepts_request.get(prop, False),
            )
            if formatter
            else self._default_formatter_detail(value)
        )
        if inspect_module.isawaitable(formatted_value):
            formatted_value = await formatted_value
        return value, formatted_value

    def _build_column_list(
        self,
        defaults: builtins.list[str],
        include: str | Sequence[MODEL_ATTR] | None = None,
        exclude: str | Sequence[MODEL_ATTR] | None = None,
    ) -> builtins.list[str]:
        """This function generalizes constructing a list of columns
        for any sequence of inclusions or exclusions.
        """
        if include == "__all__":
            return self._prop_names

        if include:
            return [self._get_prop_name(item) for item in include]

        if exclude:
            exclude = [self._get_prop_name(item) for item in exclude]
            return [prop for prop in self._prop_names if prop not in exclude]

        return defaults

    def get_list_columns(self) -> builtins.list[str]:
        """Get list of properties to display in List page."""

        column_list = getattr(self, "column_list", None)
        column_exclude_list = getattr(self, "column_exclude_list", None)

        return self._build_column_list(
            include=column_list,
            exclude=column_exclude_list,
            defaults=list(self.pk_attr_names),
        )

    def get_details_columns(self) -> builtins.list[str]:
        """Get list of properties to display in Detail page."""

        column_details_list = getattr(self, "column_details_list", None)
        column_details_exclude_list = getattr(self, "column_details_exclude_list", None)

        return self._build_column_list(
            include=column_details_list,
            exclude=column_details_exclude_list,
            defaults=self._prop_names,
        )

    def get_form_columns(self) -> builtins.list[str]:
        """Get list of properties to display in the form."""

        form_columns = getattr(self, "form_columns", None)
        form_excluded_columns = getattr(self, "form_excluded_columns", None)

        return self._build_column_list(
            include=form_columns,
            exclude=form_excluded_columns,
            defaults=self._prop_names,
        )

    def get_export_columns(self) -> builtins.list[str]:
        """Get list of properties to export."""

        columns = getattr(self, "column_export_list", None)
        excluded_columns = getattr(self, "column_export_exclude_list", None)

        return self._build_column_list(
            include=columns,
            exclude=excluded_columns,
            defaults=self._list_prop_names,
        )

    def get_filters(self) -> builtins.list[ColumnFilter]:
        """Get list of filters."""

        filters = getattr(self, "column_filters", None)
        if not filters:
            return []

        return filters

    def get_import_columns(self) -> builtins.list[str]:
        """Get list of properties to import."""

        columns = getattr(self, "column_import_list", None)
        excluded_columns = getattr(self, "column_import_exclude_list", None)

        return self._build_column_list(
            include=columns,
            exclude=excluded_columns,
            defaults=self._list_prop_names,
        )

    async def on_model_change(
        self,
        data: dict,
        model: Any,
        is_created: bool,
        request: Request,
        session: Session | AsyncSession | None = None,
    ) -> None:
        """Perform some actions before a model is created or updated.
        By default does nothing.

        ``session`` is the SQLAlchemy session used for the change. Writes
        made through it are committed together with the model change.
        Overrides that do not declare a ``session`` parameter are called
        without it.

        Raise ``sqladmin.ModelValidationError`` here to reject the save and
        show messages on the form. Nothing is written to the database.
        """

    async def after_model_change(
        self,
        data: dict,
        model: Any,
        is_created: bool,
        request: Request,
        session: Session | AsyncSession | None = None,
    ) -> Response | None:
        """Perform some actions after a model was created
        or updated and committed to the database.

        ``session`` is the SQLAlchemy session used for the change. It has
        already been committed, so writes made through it need their own
        ``commit`` and are not atomic with the model change.

        The return value controls the HTTP response:

        * ``None`` (default) -- redirect as usual.
        * ``Response`` -- return a custom Starlette ``Response`` directly.

        Do not raise ``ModelValidationError`` here: the change is already
        committed, so it is turned into ``ImproperlyConfigured``.
        """

    async def list_context(self, request: Request) -> dict[str, Any]:
        """Extra template context for the list page.

        Return a mapping that is merged into the base context for the list
        template. Returns ``{}`` by default. Core keys (``model_view``,
        ``pagination``, ...) always take precedence, so this can only add keys.
        """
        return {}

    async def create_context(self, request: Request) -> dict[str, Any]:
        """Extra template context for the create page. See :meth:`list_context`."""
        return {}

    async def edit_context(self, request: Request) -> dict[str, Any]:
        """Extra template context for the edit page. See :meth:`list_context`."""
        return {}

    async def details_context(self, request: Request) -> dict[str, Any]:
        """Extra template context for the details page. See :meth:`list_context`."""
        return {}

    def _build_column_pairs(
        self,
        pair: dict[Any, Any],
    ) -> dict[str, Any]:
        pairs = {}
        for label, value in pair.items():
            pairs[self._get_prop_name(label)] = value
        return pairs

    async def delete_model(self, request: Request, pk: Any) -> None:
        await Query(self).delete(pk, request)
        await self._emit_audit(request, "delete", pk, None)

    async def _emit_audit(
        self,
        request: Request,
        action: str,
        pk: Any,
        changes: dict | None,
    ) -> None:
        """Send an :class:`~sqladmin.audit.AuditEntry` to the configured
        audit backend. Best-effort: a failing backend is logged, not raised,
        so a broken audit config cannot break an already-committed change."""
        backend = getattr(getattr(self, "_admin_ref", None), "audit_backend", None)
        if backend is None:
            return
        entry = AuditEntry(
            action=action,
            identity=self.identity,
            pk=str(pk) if pk is not None else None,
            changes=changes,
        )
        try:
            await backend.log(entry, request)
        except Exception:  # pragma: no cover - defensive
            logging.getLogger("sqladmin.audit").exception(
                "Audit backend failed to log %s on %s", action, self.identity
            )

    async def insert_model(self, request: Request, data: dict) -> Any:
        obj = await Query(self).insert(data, request)
        await self._emit_audit(request, "create", get_object_identifier(obj), data)
        return obj

    async def update_model(self, request: Request, pk: str, data: dict) -> Any:
        obj = await Query(self).update(pk, data, request)
        await self._emit_audit(request, "update", pk, data)
        return obj

    async def on_model_delete(
        self,
        model: Any,
        request: Request,
        session: Session | AsyncSession | None = None,
    ) -> None:
        """Perform some actions before a model is deleted.
        By default does nothing.

        ``session`` is the SQLAlchemy session used for the delete. Writes
        made through it are committed together with the delete.
        """

    async def after_model_delete(
        self,
        model: Any,
        request: Request,
        session: Session | AsyncSession | None = None,
    ) -> None:
        """Perform some actions after a model is deleted.
        By default do nothing.

        ``session`` has already been committed, so writes made through it
        need their own ``commit`` and are not atomic with the delete.
        """

    def _bind_hook(
        self, name: str, session: Session | AsyncSession
    ) -> Callable[..., Any]:
        """Return the lifecycle hook ``name``, with ``session`` bound if it takes it.

        The session is only passed to hooks that declare a parameter named
        ``session``, so overrides written before it was added keep working.
        A bare ``**kwargs`` does not count: a wrapper such as a decorator
        without ``functools.wraps`` would forward it to a hook that cannot
        take it.
        """
        hook = getattr(self, name)
        try:
            parameters = inspect_module.signature(hook).parameters
        except (TypeError, ValueError):
            return hook

        parameter = parameters.get("session")
        if parameter is not None and parameter.kind in {
            inspect_module.Parameter.POSITIONAL_OR_KEYWORD,
            inspect_module.Parameter.KEYWORD_ONLY,
        }:
            return partial(hook, session=session)
        return hook

    def _authorization_actions(self) -> Sequence[str]:
        # A grant for an action the view has switched off opens nothing.
        return (
            *(
                action
                for action, flag in _ACTION_FLAGS.items()
                if flag is None or getattr(self, flag)
            ),
            *(
                custom_action(slug)
                for slug in {
                    **self._custom_actions_in_list,
                    **self._custom_actions_in_detail,
                }
            ),
        )

    def _can_delete_any(self, request: Request) -> bool:
        # The bulk-delete menu and modal are not tied to one row, so they
        # cannot use ``check_can_delete``; the delete route still checks every
        # selected row with it.
        return self.can_delete and self.has_permission(request, Action.DELETE)

    def _visible_custom_actions(
        self, request: Request, in_detail: bool = False
    ) -> dict[str, str]:
        """Custom actions the current user is allowed to invoke.

        Each `@action` is checked against the authorization backend under
        ``action:<slug>``, so unauthorized buttons are not rendered at all --
        the endpoint itself rejects them either way.
        """

        actions = (
            self._custom_actions_in_detail
            if in_detail
            else self._custom_actions_in_list
        )
        return {
            slug: label
            for slug, label in actions.items()
            if self.has_permission(request, custom_action(slug))
        }

    async def check_can_list(self, request: Request) -> bool:
        """
        You can add a custom checker before listing.
        """
        return self.has_permission(request, Action.LIST)

    async def check_can_create(self, request: Request) -> bool:
        """
        You can add a custom checker before creation.
        The class variable `can_create` has higher priority than the result of
        the `check_can_create` method. In other words, if `check_can_create`
        returns `True` but `can_create` is set to `False`,
        creation will still be forbidden.
        """
        return self.can_create and self.has_permission(request, Action.CREATE)

    async def check_can_view_details(self, request: Request, model: Any) -> bool:
        """
        You can add a custom model attribute checker before view details.
        """
        return self.can_view_details and self.has_permission(
            request, Action.DETAILS, model
        )

    async def check_can_edit(self, request: Request, model: Any) -> bool:
        """
        You can add a custom model attribute checker before edit.
        """
        return self.can_edit and self.has_permission(request, Action.EDIT, model)

    async def check_can_delete(self, request: Request, model: Any) -> bool:
        """
        You can add a custom model attribute checker before delete.
        """
        return self.can_delete and self.has_permission(request, Action.DELETE, model)

    async def check_can_export(self, request: Request) -> bool:
        """
        You can add a custom checker before export.
        """
        return self.can_export and self.has_permission(request, Action.EXPORT)

    async def check_can_import(self, request: Request) -> bool:
        """
        You can add a custom model attribute checker before import.
        """
        return self.can_import and self.has_permission(request, Action.IMPORT)

    async def on_import_row(self, data: dict, model: Any, request: Request) -> None:
        """Perform some actions on a validated import row before it is persisted.
        By default does nothing.
        """

    async def scaffold_form(
        self, rules: Sequence[MODEL_ATTR] | None = None
    ) -> type[Form]:
        if self.form is not None:
            return self.form

        only = self._resolve_form_rules(rules)
        self._ajax_relation_names = set(self._form_ajax_refs.keys())

        form = await get_model_form(
            model=self.model,
            session_maker=self.session_maker,
            only=only,
            column_labels=self._column_labels,
            form_args=self.form_args,
            form_widget_args=self.form_widget_args,
            form_class=self.form_base_class,
            form_overrides=self._form_overrides,
            form_ajax_refs=self._form_ajax_refs,
            form_include_pk=self.form_include_pk,
            form_converter=self.form_converter,
        )
        return form

    def search_placeholder(self) -> str:
        """Return search placeholder text.

        ???+ example
            ```python
            class UserAdmin(ModelView, model=User):
                column_labels = dict(name="Name", email="Email")
                column_searchable_list = [User.name, User.email]

            # placeholder is: "Name, Email"
            ```
        """

        field_names = [
            self._column_labels.get(field, field) for field in self._search_fields
        ]
        return ", ".join(field_names)

    @cached_property
    def _join_targets(self) -> dict[str, Any]:
        """What to join for each to-one relationship path used to sort or search.

        This is the related model itself, unless its table is already in the
        query: a self-referential relationship leads back to the table being
        listed, and two foreign keys can lead to the same model. Those paths get
        an alias, since a table can only be joined once under its own name.

        The aliases are kept because ``sort_query`` and ``search_query`` have to
        use the same one for SQLAlchemy to recognise a join they have in common.
        """
        fields = [
            *self._sort_fields,
            *(self._get_prop_name(field) for field, _ in self._get_default_sort()),
            *self._search_fields,
        ]
        targets: dict[str, Any] = {}
        tables = set(self._mapper.tables)

        for field in fields:
            mapper = self._mapper
            path = ""
            for part in field.split(".")[:-1]:
                # Read from the class, as `mapper.relationships` has no synonyms.
                attr = getattr(mapper.class_, part, None)
                relationship = getattr(attr, "property", None)
                if (
                    not isinstance(relationship, RelationshipProperty)
                    or relationship.uselist
                ):
                    break
                mapper = relationship.mapper
                path = f"{path}.{part}" if path else part
                if path not in targets:
                    is_joined = not tables.isdisjoint(mapper.tables)
                    targets[path] = (
                        aliased(mapper.class_, flat=True)
                        if is_joined
                        else mapper.class_
                    )
                    tables.update(mapper.tables)

        return targets

    def _join_relationship_paths(
        self,
        stmt: Select,
        field_path: str,
        joined_paths: set[str],
    ) -> tuple[Select, Any]:
        """Join relationship paths and return the statement and target model.

        Navigates through a dotted relationship path (e.g. ``user.profile.role``)
        and outer-joins each segment via its relationship attribute, which lets
        SQLAlchemy pick the correct foreign key when a model has multiple
        relationships to the same target, and keeps rows without a related
        object. Paths are tracked to avoid duplicate joins within a single call;
        SQLAlchemy itself dedupes joins on the same relationship attribute
        and target across calls. The target is an alias when the path leads to a
        table that is already in the query (see ``_join_targets``).

        Only to-one paths should be joined here. Joining a collection, inner or
        outer, repeats the parent row once per child (an inner join also drops
        parents without children), so to-many paths are handled with EXISTS in
        ``search_query`` and with a correlated aggregate in ``sort_query``.
        """
        model = self.model
        parts = field_path.split(".")

        current_path = ""
        for part in parts[:-1]:
            current_path = f"{current_path}.{part}" if current_path else part
            target = self._join_targets[current_path]

            if current_path not in joined_paths:
                # A synonym of an alias has no `of_type`, so use the real name.
                key = getattr(model, part).property.key
                stmt = stmt.outerjoin(getattr(model, key).of_type(target))
                joined_paths.add(current_path)

            model = target

        return stmt, model

    @staticmethod
    def _is_to_one(relationship_attr: Any) -> bool:
        return not relationship_attr.property.uselist

    def _path_has_to_many(self, field_path: str) -> bool:
        """Return True if any relationship segment of the path is a collection."""
        model = self.model
        for part in field_path.split(".")[:-1]:
            relationship_attr = getattr(model, part)
            if not self._is_to_one(relationship_attr):
                return True
            model = relationship_attr.mapper.class_
        return False

    def _search_expression_any(
        self, model: Any, parts: builtins.list[str], term: str
    ) -> ColumnElement[bool]:
        """Build an EXISTS-based search predicate for a relationship path.

        Collections use ``rel.any(...)`` and to-one relationships use
        ``rel.has(...)``, so the parent row is neither dropped when it has no
        related object nor repeated once per matching child.
        """
        if len(parts) == 1:
            return cast(getattr(model, parts[0]), String).ilike(f"%{term}%")

        relationship_attr = getattr(model, parts[0])
        inner = self._search_expression_any(
            relationship_attr.mapper.class_, parts[1:], term
        )
        if not self._is_to_one(relationship_attr):
            return relationship_attr.any(inner)
        return relationship_attr.has(inner)

    def _sort_expression_aggregate(
        self, field_path: str, is_desc: bool
    ) -> ColumnElement[Any]:
        """Build a correlated MIN/MAX subquery for a path through a collection.

        Each parent row gets a single sort value (the smallest child value for
        ascending, the largest for descending), so the parent is neither
        dropped when it has no children nor repeated once per child.
        """
        parts = field_path.split(".")
        root = aliased(self.model)
        current: Any = root
        joins = []
        for part in parts[:-1]:
            relationship_attr = getattr(current, part)
            target = aliased(relationship_attr.mapper.class_)
            joins.append(relationship_attr.of_type(target))
            current = target

        aggregate = func.max if is_desc else func.min
        subquery = select(aggregate(getattr(current, parts[-1]))).select_from(root)
        for join in joins:
            subquery = subquery.join(join)

        mapper = inspect(self.model)
        for column in mapper.primary_key:
            key = mapper.get_property_by_column(column).key
            subquery = subquery.where(getattr(root, key) == getattr(self.model, key))

        return subquery.correlate(self.model).scalar_subquery()

    def search_query(self, stmt: Select, term: str) -> Select:
        """Specify the search query given the SQLAlchemy statement
        and term to search for.
        It can be used for doing more complex queries like JSON objects. For example:

        ```py
        return stmt.filter(MyModel.name == term)
        ```
        """

        expressions = []
        joined_paths: set[str] = set()

        for field in self._search_fields:
            parts = field.split(".")
            if self._path_has_to_many(field):
                expressions.append(self._search_expression_any(self.model, parts, term))
                continue

            stmt, model = self._join_relationship_paths(stmt, field, joined_paths)
            field_attr = getattr(model, parts[-1])
            expressions.append(cast(field_attr, String).ilike(f"%{term}%"))

        return stmt.filter(or_(false(), *expressions))

    def list_query(self, request: Request) -> Select:
        """
        The SQLAlchemy select expression used for the list page which can be customized.
        By default it will select all objects without any filters.
        """

        return select(self.model)

    def details_query(self, request: Request) -> Select:
        """
        The SQLAlchemy select expression used for the details page which can be
        customized. By default it will select all objects without any filters.
        """

        return self.form_details_query(request)

    def form_details_query(self, request: Request) -> Select:
        """
        The SQLAlchemy select expression used for the details page which can be
        customized. By default it will select the object by primary key(s) without any
        additional filters.
        """
        stmt = self._stmt_by_identifier(request.path_params["pk"])
        return stmt.options(*self._details_relation_loads)

    def edit_form_query(self, request: Request) -> Select:
        msg = (
            "Overriding 'edit_form_query' is deprecated. Use 'form_edit_query' instead."
        )
        warnings.warn(msg, DeprecationWarning, stacklevel=2)
        return self.form_edit_query(request)

    def form_edit_query(self, request: Request) -> Select:
        """
        The SQLAlchemy select expression used for the edit form page which can be
        customized. By default it will select the object by primary key(s) without any
        additional filters.
        """

        stmt = self._stmt_by_identifier(request.path_params["pk"])
        for relation in self._form_relations:
            name = relation.key
            if name not in self._ajax_relation_names:
                stmt = stmt.options(selectinload(relation))
        return stmt

    def count_query(self, request: Request) -> Select:
        """
        The SQLAlchemy select expression used for the count query
        which can be customized.
        By default it will select all objects without any filters.
        """

        return select(func.count(self.pk_columns[0])).select_from(self.model)

    def sort_query(self, stmt: Select, request: Request) -> Select:
        """
        A method that is called every time the fields are sorted
        and that can be customized.
        By default, sorting takes place by default fields.

        The 'sortBy' and 'sort' query parameters are available in this request context.
        """
        sort_by = request.query_params.get("sortBy", None)
        sort = request.query_params.get("sort", "asc")

        if sort_by:
            if sort_by not in self._sort_fields:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid sortBy parameter",
                )
            sort_fields = [(sort_by, sort == "desc")]
        else:
            sort_fields = self._get_default_sort()

        joined_paths: set[str] = set()

        for sort_field, is_desc in sort_fields:
            field_path = self._get_prop_name(sort_field)
            if self._path_has_to_many(field_path):
                expression = self._sort_expression_aggregate(field_path, is_desc)
            else:
                stmt, model = self._join_relationship_paths(
                    stmt, field_path, joined_paths
                )
                expression = getattr(model, field_path.split(".")[-1])

            stmt = stmt.order_by(desc(expression) if is_desc else asc(expression))

        return stmt

    def get_export_name(self, export_type: str) -> str:
        """The file name when exporting."""

        return f"{self.name}_{time.strftime('%Y-%m-%d_%H-%M-%S')}.{export_type}"

    async def export_data(
        self,
        data: builtins.list[Any],
        export_type: str = "csv",
        request: Request | None = None,
    ) -> StreamingResponse:
        if export_type == "csv":
            export_method = (
                PrettyExport.pretty_export_csv(self, data, request=request)
                if self.use_pretty_export
                else self._export_csv(data)
            )
            return await export_method

        if export_type == "json":
            return await self._export_json(data)

        raise NotImplementedError("Only export_type='csv' or 'json' is implemented.")

    async def _export_csv(
        self,
        data: builtins.list[Any],
    ) -> StreamingResponse:
        async def generate(writer: Writer) -> AsyncGenerator[Any, None]:
            # Append the column titles at the beginning
            yield writer.writerow(self._export_prop_names)

            for row in data:
                vals = [
                    str(await self.get_prop_value(row, name))
                    for name in self._export_prop_names
                ]
                yield writer.writerow(vals)

        # `get_export_name` can be subclassed.
        # So we want to keep the filename secure outside that method.
        filename = secure_filename(self.get_export_name(export_type="csv"))

        return StreamingResponse(
            content=stream_to_csv(generate),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment;filename={filename}"},
        )

    async def _export_json(
        self,
        data: builtins.list[Any],
        ensure_ascii: bool = False,
    ) -> StreamingResponse:
        async def generate() -> AsyncGenerator[str, None]:
            yield "["
            len_data = len(data)
            last_idx = len_data - 1
            separator = "," if len_data > 1 else ""

            for idx, row in enumerate(data):
                row_dict = {
                    name: await self.get_prop_value(row, name)
                    for name in self._export_prop_names
                }
                yield json.dumps(
                    row_dict,
                    default=default_encoder,
                    ensure_ascii=ensure_ascii,
                ) + (separator if idx < last_idx else "")

            yield "]"

        filename = secure_filename(self.get_export_name(export_type="json"))
        return StreamingResponse(
            content=generate(),
            media_type="application/json",
            headers={"Content-Disposition": f"attachment;filename={filename}"},
        )

    async def custom_export_cell(
        self,
        row: Any,
        name: str,
        value: Any,
    ) -> str | None:
        """
        Override to provide custom formatting for a specific cell in pretty export.

        Return a string to override the default formatting for the given field,
        or return None to fall back to `base_export_cell`.

        Only used when `use_pretty_export = True`.
        """
        return None

    def _refresh_form_rules_cache(self) -> None:
        if self.form_rules:
            self._form_create_rules = self.form_rules
            self._form_edit_rules = self.form_rules
        else:
            self._form_create_rules = self.form_create_rules
            self._form_edit_rules = self.form_edit_rules

    def _resolve_form_rules(
        self, rules: Sequence[MODEL_ATTR] | None
    ) -> builtins.list[str]:
        if not rules:
            return self._form_prop_names

        eligible = set(self._form_prop_names)
        normalized = (self._get_prop_name(rule) for rule in rules)
        only = [name for name in dict.fromkeys(normalized) if name in eligible]

        if not only:
            raise ImproperlyConfigured(
                f"{type(self).__name__} form rules do not match any eligible "
                f"form field. Configured rules: {list(rules)}. "
                f"Eligible fields: {self._form_prop_names}."
            )

        return only
