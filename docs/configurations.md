SQLAdmin configuration options are heavily inspired by the Flask-Admin project.

This page will give you a basic introduction and for all the details
you can visit [API Reference](./api_reference/model_view.md).

Let's say you've defined your SQLAlchemy models like this:

```python
from sqlalchemy import Column, Boolean, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, relationship


Base = declarative_base()
engine = create_engine(
    "sqlite:///example.db",
    connect_args={"check_same_thread": False},
)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    email = Column(String)
    password = Column(String)
    address = relationship("Address", uselist=False, back_populates="user")

class Address(Base):
    __tablename__ = "address"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, primary_key=True)
    user = relationship("User", back_populates="address")
    street = Column(String)
    city = Column(String)
    state = Column(String)
    zip = Column(Integer)
    is_admin = Column(Boolean, default=False)


Base.metadata.create_all(engine)  # Create tables
```

If you want to integrate SQLAdmin into FastAPI application:

```python
from fastapi import FastAPI
from sqladmin import Admin, ModelView


app = FastAPI()
admin = Admin(app, engine)


class UserAdmin(ModelView, model=User):
    column_list = [User.id, User.name]


admin.add_view(UserAdmin)
```

As you can see the `UserAdmin` class inherits from `ModelView` and accepts some configurations.

## Permissions

You can configure a few general permissions for this model.
The following options are available:

- `can_create`: If the model can create new instances via SQLAdmin. Default value is `True`.
- `can_edit`: If the model instances can be edited via SQLAdmin. Default value is `True`.
- `can_delete`: If the model instances can be deleted via SQLAdmin. Default value is `True`.
- `can_view_details`: If the model instance details can be viewed via SQLAdmin. Default value is `True`.
- `can_export`: If the model data can be exported in the list page. Default value is `True`.
- `can_import`: If the model data can be imported from a CSV file in the list page. Default value is `False`.

These are static, per-model settings that apply to everyone. For permissions
that depend on who is logged in, see [Authorization](./authorization.md); the
`can_*` flags above act as a ceiling over whatever an authorization backend
grants.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        can_create = True
        can_edit = True
        can_delete = False
        can_view_details = True
    ```

## Metadata

The metadata for the model. The options are:

- `name`: Display name for this model. Default value is the class name.
- `name_plural`: Display plural name for this model. Default value is class name + `s`.
- `icon`: Icon to be displayed for this model in the admin. Only FontAwesome and Tabler names are supported.
- `category`: Category name to display group of `ModelView` classes together in dropdown.
- `category_icon`: Category icon to display.

Category groups start collapsed. Expanding or collapsing one group leaves the
others untouched, and the state is remembered per admin instance in the
browser's `localStorage`, so it survives navigating between pages.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        name = "User"
        name_plural = "Users"
        icon = "fa-solid fa-user"
        category = "accounts"
        category_icon = "fa-solid fa-user"
    ```

## List page

These options allow configurations in the list page, in the case of this example
where you can view list of User records.

The options available are:

- `column_list`: List of columns or column names to be displayed in the list page.
- `column_exclude_list`: List of columns or column names to be excluded in the list page.
- `column_formatters`: Dictionary of column formatters in the list page.
- `column_searchable_list`: List of columns or column names to be searchable in the list page.
- `search_auto_submit`: Enable or disable automatic search submit while typing in the list page search input. Default is `True`.
- `column_sortable_list`: List of columns or column names to be sortable in the list page.
- `column_default_sort`: Default sorting if no sorting is applied, tuple of (column, is_descending)
  or list of the tuple for multiple columns.
- `list_query`: A method with the signature of `(request) -> stmt` which can customize the list query.
- `count_query`: A method with the signature of `(request) -> stmt` which can customize the count query.
- `search_query`: A method with the signature of `(stmt, term) -> stmt` which can customize the search query.
- `column_filters`: A list of objects that implement the `ColumnFilter` protocol to be displayed in the list page. See example below.
- `details_query`: A method with the signature of `(request) -> stmt` which can customize the details query.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name, "address.zip_code"]
        column_searchable_list = [User.name]
        search_auto_submit = False
        column_sortable_list = [User.id]
        column_formatters = {User.name: lambda m, a: m.name[:10]}
        column_default_sort = [(User.email, True), (User.name, False)]
        column_filterable_list = [User.is_admin]
    ```

    Formatters may accept either `(model, attribute)` or `(model, attribute, request)`.

    ```python
    class UserAdmin(ModelView, model=User):
        column_formatters = {
            User.name: lambda m, a, r: r.url_for(
                "admin:details", identity="user", pk=m.id
            )
        }
    ```

!!! tip

    You can use the special keyword `"__all__"` in `column_list` or `column_details_list`
    if you don't want to specify all the columns manually. For example: `column_list = "__all__"`

### ColumnFilter
A ColumnFilter is a class that defines a filter for a column. A few standard filters are
implemented in the `sqladmin.filters` module. Below is an example of a generic ColumnFilter. Note
that the fields `title` and `parameter_name`, and the methods `lookups` and `get_filtered_query`
are all required in a filter class.

```python
class IsAdminFilter:
    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Is Admin"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "is_admin"

    def lookups(self, request, model, run_query) -> list[tuple[str, str]]:
        """
        Returns a list of tuples with the filter key and the human-readable label.
        """
        return [
            ("all", "All"),
            ("true", "Yes"),
            ("false", "No"),
        ]

    def get_filtered_query(self, query, value, model):
        """
        Returns a filtered query based on the filter value.
        """
        if value == "true":
            return query.filter(model.is_admin == True)
        elif value == "false":
            return query.filter(model.is_admin == False)
        else:
            return query
```

### Built in Column Filters

The following built in column filters are available. All filters have a default value of "all" which allows the user to not filter the column

* BooleanFilter - A filter for boolean columns, with the values of Yes (true) and No (false)
* AllUniqueStringValuesFilter - A filter for string columns, with the values of all unique values in the column
* StaticValuesFilter - A filter for string columns, with the values of a static list of values. This is similar to AllUniqueStringValuesFilter, but instead of getting the list of possible values from the database, you can provide a static list of values.
* ForeignKeyFilter - A filter for foreign key columns, with the values of all unique values in the foreign key column. To make this filter readable, you need to provide the field name from the foreign model that you want to display as the name of the filter.
* OperationColumnFilter - A flexible filter that automatically detects column types and provides appropriate operations.
    - For string columns, it offers Contains, Equals, StartsWith, and EndsWith operations.
    - For numeric columns (integer, float), it offers Equals, GreaterThan, and LessThan operations.
    - For date columns (Date, DateTime), it offers Equals, GreaterThan, and LessThan operations.
    - For UUID columns (SQLAlchemy 2.0+), it offers Contains, Equals, and StartsWith operations.

Here is an example of how to use BooleanFilter, AllUniqueStringValuesFilter, ForeignKeyFilter, and OperationColumnFilter:

```python
from sqladmin.filters import BooleanFilter, AllUniqueStringValuesFilter, ForeignKeyFilter, OperationColumnFilter

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False, index=True, unique=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    site_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("sites.id"), nullable=True, default=None)
    age: Mapped[int] = mapped_column(Integer, nullable=False)
    salary: Mapped[float] = mapped_column(Float, nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=True)
    site: Mapped[Optional["Site"]] = relationship(back_populates="users")
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

class Site(Base):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    users: Mapped[list["User"]] = relationship(back_populates="site")


# Define User Admin View
class UserAdmin(ModelView, model=User):
    column_list = ["id", "name", "email", "is_admin", "age", "created_at"]
    column_filters = [
        BooleanFilter(User.is_admin),
        AllUniqueStringValuesFilter(User.name),
        ForeignKeyFilter(User.site_id, Site.name, title="Site"),
        # OperationColumnFilter provides dropdown UI with multiple operations
        OperationColumnFilter(User.email),        # String operations: Contains, Equals, Starts with, Ends with
        OperationColumnFilter(User.age),          # Numeric operations: Equals, Greater than, Less than
        OperationColumnFilter(User.created_at),   # DateTime operations: Equals, Greater than, Less than
    ]
    can_create = True
    can_edit = True
    can_delete = True
    can_view_details = True
    name = "User"
    name_plural = "Users"
    icon = "fa-solid fa-user"
    identity = "user"
```

OperationColumnFilter automatically detects the column type and provides appropriate filtering operations:

- **String columns** (name, email, description): Users can select from Contains, Equals, Starts with, and Ends with operations via a dropdown menu
- **Numeric columns** (age, salary): Users can select from Equals, Greater than, and Less than operations via a dropdown menu
- **UUID columns** (SQLAlchemy 2.0+): Users can select from Contains, Equals, and Starts with operations via a dropdown menu

The filter UI provides a dropdown for operation selection and a text input for the filter value, making it user-friendly and intuitive.

!!! tip "OperationColumnFilter vs Other Filters"

    OperationColumnFilter provides a more flexible interface compared to other filter types:

    - **AllUniqueStringValuesFilter/StaticValuesFilter/ForeignKeyFilter**: Shows all possible values as links (good for columns with few unique values)
    - **OperationColumnFilter**: Provides operation dropdown + text input (good for columns with many possible values or numeric/date operations)

    Choose OperationColumnFilter when you want users to type custom search terms with operation flexibility, and AllUniqueStringValuesFilter when you want to show all available options as clickable links.


## Details page

These options allow configurations in the details page, in the case of this example
where you can view details of a single User.

The options available are:

- `column_details_list`: List of columns or column names to be displayed in the details page.
- `column_details_exclude_list`: List of columns or column names to be excluded in the details page.
- `column_formatters_detail`: Dictionary of column formatters in the details page.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        column_details_list = [User.id, User.name, "address.zip_code"]
        column_formatters_detail = {User.name: lambda m, a: m.name[:10]}
    ```

    Formatters may accept either `(model, attribute)` or `(model, attribute, request)`.

!!! tip

    You can show related model's attributes by using a string value. For example
    "address.zip_code" shows the `zip_code` of each row's `address`. The relationships on
    such a path are loaded with the rows (`selectinload`), on the list, details and export
    pages, so they do not cost a query per row.

## Pagination options

The pagination options in the list page can be configured. The available options include:

- `page_size`: Default page size in pagination. Default is `10`.
- `page_size_options`: Pagination selector options. Default is `[10, 25, 50, 100]`.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        page_size = 50
        page_size_options = [25, 50, 100, 200]
    ```

## General options

There are a few options which apply to both List and Detail pages. They include:

- `column_labels`: A mapping of column labels, used to map column names to new names in all places.
- `save_as`: A boolean to enable "save as new" option when editing an object.
- `save_as_continue`: A boolean to control the redirect URL if `save_as` is enabled.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        def date_format(value):
            return value.strftime("%d.%m.%Y")

        column_labels = {User.mail: "Email"}
        column_type_formatters = dict(ModelView.column_type_formatters, date=date_format)
        save_as = True
    ```

## Type formatters

You can create formatters for data types without specifying field names in both `column_formatters` and `column_formatters_detail`. The following options are suitable for this:

- `column_type_formatters`: Mapping type keys to callable values for formatting on list pages.
- `column_type_formatters_detail`: A mapping of type keys and callable values to format in details pages.

!!! example
    ```python
    class UserAdmin(ModelView, model=User):
        column_type_formatters = {
            type(None): lambda x: 'Empty',
            str: lambda x: x[:10]
        }
        column_type_formatters_detail = {
            type(None): lambda x: 'Null',
            str: lambda x: x.title()
        }
    ```

!!! tip

    If `column_type_formatters_detail` is not explicitly specified, the `column_type_formatters` mapping is used for the detail page.

??? example "Example with build-in formatters"

    ```python
    import enum
    import datetime
    import uuid

    from enum import StrEnum
    # from sqladmin._types import StrEnum # for python <3.11
    from sqladmin.formatters import (
        str_enum_formatter,
        datetime_formatter,
        copy_to_clipboard_formatter,
    )


    custom_column_type_formatters_detail = ModelView.column_type_formatters_detail.copy()
    custom_column_type_formatters_detail.update(
        {
            StrEnum: str_enum_formatter,
            datetime.datetime: datetime_formatter,
            uuid.UUID: copy_to_clipboard_formatter,
        }
    )


    class UserAdmin(ModelView, model=User):
        column_type_formatters_detail = custom_column_type_formatters_detail
    ```

## Form options

SQLAdmin allows customizing how forms work with your models.
The forms are based on `WTForms` package and include the following options:

- `form`: Default form to be used for creating or editing the model. Default value is `None` and form is created dynamically.
- `form_base_class`: Default base class for creating forms. Default value is `wtforms.Form`.
- `form_args`: Dictionary of form field arguments supported by WTForms.
- `form_widget_args`: Dictionary of form widget rendering arguments supported by WTForms.
- `form_columns`: List of model columns to be included in the form. Default is all model columns.
- `form_excluded_columns`: List of model columns to be excluded from the form.
- `form_overrides`: Dictionary of form fields to override when creating the form.
- `form_include_pk`: Control if primary key column should be included in create/edit forms. Default is `False`.
- `form_ajax_refs`: Use Ajax with Select2 for loading relationship models async. This is use ful when the related model has a lot of records.
- `form_converter`: Allow adding custom converters to support additional column types.
- `form_edit_query`: A method with the signature of `(request) -> stmt` which can customize the edit form data.
- `form_rules`: Shared list of model fields controlling visibility and order in both create and edit forms. When non-empty, takes precedence over `form_create_rules` and `form_edit_rules`.
- `form_create_rules`: List of model fields controlling visibility and order in the create form. Ignored when `form_rules` is non-empty.
- `form_edit_rules`: List of model fields controlling visibility and order in the edit form. Ignored when `form_rules` is non-empty.

Form rules accept model field names as strings or SQLAlchemy attributes
(`User.name`). Their order determines the rendering order. Fields must also be
part of the form columns, i.e. included in `form_columns` if set and not
excluded by `form_excluded_columns`. Unknown names are ignored, duplicate names
render a field once, and empty rules preserve the existing default ordering,
determined by `form_columns` when configured, otherwise by the model's default
field order. If none of the configured rules match an eligible field, an
`ImproperlyConfigured` error is raised when the view is initialized.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        form_columns = [User.name]
        form_args = dict(name=dict(label="Full name"))
        form_widget_args = dict(email=dict(readonly=True))
        form_overrides = dict(email=wtforms.EmailField)
        form_include_pk = True
        form_ajax_refs = {
            "address": {
                "fields": ("zip_code", "street"),
                "order_by": ("id",),
            }
        }
        form_create_rules = ["name", "password"]
        form_edit_rules = ["name"]
    ```

### Timezone-aware datetime columns

The date picker has no notion of timezones, so columns declared with
`DateTime(timezone=True)` use `TimezoneAwareDateTimeField`. Values are shown and
entered as wall-clock times in a single timezone, which is shown under the input:

- Stored values are converted to that timezone before they are displayed.
- Submitted values are interpreted in that timezone and saved as timezone-aware
  `datetime` objects, so the stored instant does not depend on the database driver
  or on the server's local timezone.

The timezone defaults to UTC. You can change it per column with `form_args`:

!!! example

    ```python
    from zoneinfo import ZoneInfo


    class EventAdmin(ModelView, model=Event):
        form_args = {
            "starts_at": {"display_timezone": ZoneInfo("Europe/Berlin")},
        }
    ```

Columns declared with plain `DateTime` are not affected.

### Related models

To define how related model is displayed in the dropdown, `__str__` method must be defined in the related model.

## Export options

SQLAdmin supports exporting data in the list page. Currently only CSV export is supported.
The export options can be set per model and includes the following options:

- `can_export`: If the model can be exported. Default value is `True`.
- `column_export_list`: List of columns to include in the export data. Default is all model columns.
- `column_export_exclude_list`: List of columns to exclude in the export data.
- `export_max_rows`: Maximum number of rows to be exported. Default value is `0` which means unlimited.
- `export_types`: List of export types to be enabled. Default value is `["csv","json"]`.

## Pretty CSV Export
- `ModelView.use_pretty_export`: Default value is `False`

Enables exporting CSV files with user-friendly column labels and formatted cell values matching the UI list view.
When enabled, exports utilize the `column_formatters` and `column_labels` defined in the admin view,
improving readability and ensuring consistency between the UI and exported data.

Custom cell formatting can be implemented in the ModelView class by overriding the async method custom_export_cell`, otherwise basic cell formatting is used by default.

Example of usage:
```python
class ExamResultAdmin(ModelView, model=ExamResult):
    use_pretty_export = True  # Enable pretty export

    column_list = ["score", "instructors", "course.title", "course.instructors", "created_at"]
    column_labels = {
        "score": "Score",
        "instructors": "Exam Instructors",
        "course.title": "Course Title",
        "course.instructors": "Course Instructors",
        "created_at": "Exam Time",
    }
    column_formatters = {
        "score": lambda obj, _: f"{obj.score} / 100" if obj.score else "",
        "instructors": lambda obj, _: [instructor.full_name for instructor in obj.instructors],
        "course.title": lambda obj, _: obj.course.title if obj.course else "",
        "course.instructors": lambda obj, _: [instructor.full_name for instructor in obj.course.instructors],
        "created_at": lambda obj, _: obj.created_at.strftime("%m/%d/%Y %H:%M"),
    }

    # custom cell formatter on ModelView layer
    async def custom_export_cell(
        self,
        row: Any,
        name: str,
        value: Any,
    ) -> Optional[str]:
        if name == "course.instructors" and value:
            course_instructors_list =  [f"{instructor.id}: {instructor.full_name}" for instructor in value]
            return ",".join(course_instructors_list)
        return None
```

## Import options

SQLAdmin supports importing data from a UTF-8 CSV file on the list page.
The import endpoint streams progress as **NDJSON** (`application/x-ndjson`): each line is a
JSON object with `type` of `progress` or `result`.

CSV headers must use **model property names** (for example `name`, `user_id`), not
`column_labels` or pretty-export headers. When using `use_pretty_export=True` for export,
re-import requires matching property names in the CSV header or a custom `column_import_list`.

The file must use a `.csv` extension. A UTF-8 byte-order mark (BOM) at the start of the file
is accepted and stripped automatically.

The import options can be set per model:

* `can_import`: If the model can be imported. Default value is `False`.
* `column_import_list`: List of columns to include in the import data. When unset, defaults to the list page columns (`column_list`), or the model's primary key column(s) if `column_list` is not configured. Set this explicitly for production imports.
* `column_import_exclude_list`: List of columns to exclude in the import data.
* `max_import_file_size`: Maximum accepted CSV file size in bytes. Default is `5 * 1024 * 1024`.
* `import_max_rows`: Maximum number of data rows allowed per import. `0` means unlimited (default).
* `max_reported_missed_rows`: Maximum number of missed rows included in the import result payload. Default is `100`.

Override `check_can_import(request)` to gate the import button and endpoint dynamically.

Override `on_import_row(data, model, request)` to customize each validated row before it is
persisted. `on_model_change` and `after_model_change` are not called during CSV import.

The form field `continue_on_error` (`1` / `0`) controls whether invalid rows are skipped or
abort the import.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]
        max_import_file_size = 20 * 1024 * 1024
        import_max_rows = 10_000
        max_reported_missed_rows = 500

        async def check_can_import(self, request: Request) -> bool:
            return self.can_import

        async def on_import_row(self, data, model, request: Request) -> None:
            if "name" in data:
                data["name"] = data["name"].strip()
    ```

### CSV format

* First row must be a header containing every column listed in `column_import_list` (or the default import columns).
* Extra columns in the file are ignored.
* Allowed upload content types include `text/csv`, `application/csv`, `text/plain`, and `application/vnd.ms-excel`.

Upload validation failures (missing file, invalid extension, content type, encoding, row limit, or missing
headers) return a plain-text response with HTTP `400` or `413`, not NDJSON.

Row-level validation errors (form validation, foreign keys, and database constraints) are reported in the
final NDJSON `result` payload. Foreign key values are coerced to the referenced column type before lookup;
invalid types and missing references produce distinct error messages.

### Reported missed rows vs total skipped rows

During import, SQLAdmin can skip invalid rows (for example with "Skip invalid rows and continue").

- `skipped`: Total number of rows skipped during import.
- `missed_rows`: Detailed row reports (line, data, errors) included in the result payload.

`missed_rows` is intentionally capped by `max_reported_missed_rows` to keep payloads and browser rendering responsive on large imports.

When skipped rows exceed the cap:

- `skipped` still shows the full total skipped count.
- `missed_rows` contains only the first `max_reported_missed_rows` detailed entries.
- `missed_rows_omitted_count` contains how many additional detailed missed rows were not included.

In short: totals are complete, detailed preview may be truncated by design.

## Templates

The template files are built using Jinja2 and can be completely overridden in the configurations.
The pages available are:

- `list_template`: Template to use for models list page. Default is `sqladmin/list.html`.
- `create_template`: Template to use for model creation page. Default is `sqladmin/create.html`.
- `details_template`: Template to use for model details page. Default is `sqladmin/details.html`.
- `edit_template`: Template to use for model edit page. Default is `sqladmin/edit.html`.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        list_template = "custom_list.html"
    ```

For more information about working with template see [Working with Templates](./working_with_templates.md).

## Template configurations

The following options are available to configure the templates:

* `show_compact_lists`: If `False`, the list of objects will be displayed in a separate line for each object. Default is `True`.
* `non_link_related_fields`: Relationship fields to render as plain text (no link) in list and details pages.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        non_link_related_fields = [User.profile, "addresses"]
    ```

## Events

There might be some cases which you want to do some actions
before or after a model was created, updated or deleted.

There are four methods you can override to achieve this:

- `on_model_change`: Called before a model was created or updated.
- `after_model_change`: Called after a model was created or updated.
- `on_model_delete`: Called before a model was deleted.
- `after_model_delete`: Called after a model was deleted.

By default these methods do nothing.

### Using the database session in hooks

Each hook can also take a `session` keyword argument. It is the SQLAlchemy
session that sqladmin uses for the change. It is only passed to hooks that
declare a parameter named `session`, so existing overrides keep working.

- In `on_model_change` and `on_model_delete` the session has not been committed
  yet. Writes made through it are committed in the same transaction as the
  main change.
- `after_model_change` and `after_model_delete` run after the commit. Writes
  made there need their own `commit()` and are not atomic with the main change.

Use this session rather than opening a new one from `session_maker`. Objects
that are already loaded in this session, such as `model` or its relationships,
cannot be changed from a different session. On create, `model` is added to the
session only after `on_model_change` returns.

The session type depends on the engine:

- With an async engine it is an `AsyncSession`, so queries are awaited:
  `await session.execute(...)`.
- With a sync engine it is a plain `Session`, called without `await`:
  `session.execute(...)`.

!!! warning

    With a sync engine the hooks are still `async def` and run on the event
    loop thread. Any I/O through the sync session inside a hook (a query, a
    `flush()`, or the `commit()` in `after_*` hooks) blocks the event loop
    while it runs. Keep that work short.

!!! example

    ```python
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session


    class UserAdmin(ModelView, model=User):
        async def on_model_change(
            self,
            data,
            model,
            is_created,
            request,
            session: Session | AsyncSession | None = None,
        ):
            # sqladmin always passes the session (an AsyncSession with an async
            # engine), so this never fires; it narrows the type for mypy.
            # With a sync engine, assert isinstance(session, Session) instead.
            assert isinstance(session, AsyncSession)
            # Same transaction as the create/update of `model`
            session.add(AuditLog(action="change", user_name=data["name"]))
    ```

### Controlling the response with `after_model_change`

`after_model_change` can optionally return a value to control the HTTP response
after a successful create or edit:

- **`None`** (default) – the normal redirect happens.
- **`Response`** – a custom Starlette `Response` is returned directly.

!!! example

    ```python
    class UserAdmin(ModelView, model=User):
        async def on_model_change(self, data, model, is_created, request):
            # Perform some other action
            ...

        async def on_model_delete(self, model, request):
            # Perform some other action
            ...
    ```

!!! tip

    See the [Displaying one-time secrets](cookbook/displaying_one_time_secrets.md)
    cookbook for a practical example of returning a custom `Response` to show a
    secret on the create page after generating a token.

### Rejecting a save with `ModelValidationError`

Raise `sqladmin.ModelValidationError` from `on_model_change` to stop a
create or edit and show messages on the form. The form is shown again with the
submitted values and status 400, and nothing is saved.

- Positional arguments are form-level messages, shown above the form, one per line.
- Keyword arguments map a model attribute name to a message shown under that field.
  When only field messages are given, a short "Please correct the errors below."
  is shown above the form.
  A name that matches no form field is shown above the form as `name: message`.
- With no arguments, a generic `Validation error` is shown.

!!! example

    ```python
    from sqladmin import ModelValidationError, ModelView


    class UserAdmin(ModelView, model=User):
        async def on_model_change(self, data, model, is_created, request):
            # Field-level: shown under the "email" field
            if not data["email"].endswith("@example.com"):
                raise ModelValidationError(email="Use your company address.")

            # Form-level: shown above the form
            if data["start"] > data["end"]:
                raise ModelValidationError("Start must be before end.")

            # Both at once
            if data["name"] == "admin":
                raise ModelValidationError(
                    "This user cannot be saved.", name="This name is reserved."
                )

            # Bare: shows "Validation error"
            if data.get("locked"):
                raise ModelValidationError()
    ```

!!! warning

    Raise it from `on_model_change` only. `after_model_change` runs after the
    database commit, so raising it there is treated as a programming error: it
    is re-raised as `ImproperlyConfigured` and the request fails with a server
    error. The change is not rolled back.

!!! note

    This is not `wtforms.ValidationError`, which is for form field validators.
    Raising the WTForms one from `on_model_change` shows only a generic error
    with no field mapping.

## Custom Action

To add custom action on models to the Admin, you can use the `action` decorator.

!!! example

    ```python
    from sqladmin import BaseView, action, Flash
    from starlette.responses import RedirectResponse

    class UserAdmin(ModelView, model=User):
        @action(
            name="approve_users",
            label="Approve",
            confirmation_message="Are you sure?",
            add_in_detail=True,
            add_in_list=True,
            method="POST",
        )
        async def approve_users(self, request: Request):
            pks = request.query_params.get("pks", "").split(",")
            for pk in pks:
                ...

            referer = request.headers.get("Referer")
            Flash.success(request, "Users approved successfully")
            if referer:
                return RedirectResponse(referer)
            else:
                return RedirectResponse(request.url_for("admin:list", identity=self.identity))

    admin.add_view(UserAdmin)
    ```

The available options for `action` are:

- `name`: A string name to be used in URL for this action.
- `label`: A string for describing this action.
- `add_in_list`: A boolean indicating if this action should be available in list page.
- `add_in_detail`: A boolean indicating if this action should be available in detail page.
- `confirmation_message`: A string message that if defined, will open a modal to ask for confirmation before calling the action method.
- `method`: The HTTP method of the action: `"GET"` (default) or `"POST"`. The selected PKs are passed in the `pks` query parameter for both methods.

!!! warning

    Use `"POST"` for actions that change data. A `GET` action can be triggered by a link on another site (CSRF).

    This protection relies on the session cookie being `SameSite=Lax` or `Strict` (the Starlette `SessionMiddleware` default). SQLAdmin does not add a CSRF token, so it does not protect apps that use `SameSite=None` cookies or requests from sibling subdomains.

Redirects from `POST` actions are sent as `303 See Other`, so the browser loads the target page with `GET`.

!!! note

    If you have copied `list.html`, `details.html` or the action confirmation modals into your own templates, update the copies before you use `"POST"` actions. An older copy still sends `GET`, and the action answers with `405 Method Not Allowed`. The list page needs the `data-action-method` attribute on the action links, and the details page needs a `<form method="post">` in place of the link. Both pages must also pass `method` to the confirmation modal that they include.

### Toast Notifications

You can display toast notifications after a custom action completes using
either the `Flash` utility class or the low-level `flash()` function.

#### Using the `Flash` class (recommended)

`Flash` provides convenience class methods that set the severity level automatically.
Import it directly from `sqladmin`:

```python
from sqladmin import BaseView, action, Flash
from starlette.responses import RedirectResponse

class UserAdmin(ModelView, model=User):
    @action(name="approve_users", label="Approve", add_in_list=True)
    async def approve_users(self, request: Request):
        pks = request.query_params.get("pks", "").split(",")
        if pks:
            for pk in pks:
                model: User = await self.get_object_for_edit(pk)
                ...

        Flash.success(request, "Users approved successfully")
        referer = request.headers.get("Referer")
        if referer:
            return RedirectResponse(referer)
        else:
            return RedirectResponse(request.url_for("admin:list", identity=self.identity))
```

The available convenience methods are:

* `Flash.info(request, message, title="")` — informational message (blue)
* `Flash.success(request, message, title="")` — success message (green)
* `Flash.warning(request, message, title="")` — warning message (yellow)
* `Flash.error(request, message, title="")` — error message (red)

For custom levels use `Flash.flash()` with an explicit `FlashLevel`:

```python
from sqladmin import Flash, FlashLevel

Flash.flash(request, "Server process started.", FlashLevel.warning, "System Alert")
```

#### Using the `flash()` function

For cases where you want to pass a raw Bootstrap color class string directly,
use the low-level `flash()` function from `sqladmin.flash`:

```python
from sqladmin.flash import flash

flash(request, "Operation completed.", category="success", title="Done")
flash(request, "Something went wrong.", category="danger")
flash(request, "Process started.")  # defaults to "primary" (blue)
```

!!! note
    Flash messages are stored in the session and displayed as Bootstrap toast
    notifications on the next page render. They are automatically cleared after
    being displayed. If no session is available, messages are silently ignored.

## Multiple Admins

Several `Admin` instances can share one app. Give each one its own `base_url` and a
unique `name`; the name is the mount name and the prefix of the route names:

```python
admin = Admin(app, engine)  # name="admin", routes are "admin:index", ...
reports = Admin(app, engine, base_url="/reports", name="reports")  # "reports:index", ...
```

SQLAdmin's own links, redirects and login redirects always use the name of the `Admin`
handling the request. Your own `request.url_for("admin:...")` calls are never rewritten:
they always point to the `Admin` named `admin`. Use `"reports:..."` to link to the other
one. Mounting two Admins with the same name raises a `ValueError`.

The same view class can be added to more than one `Admin`. Each `Admin` uses its own
engine or session maker, templates and URLs for it.

The `Admin` must be mounted on an app whose routes are reachable by name from the root
router. If you mount a sub-application under a named `Mount` and put the `Admin` on it,
`url_for` cannot find the admin routes; mount that sub-application without a name, or
add the `Admin` to the root app. This is the same as before multiple Admins were supported.
