# Working with Files and Images

You can use [fastapi-storages](https://github.com/smithyhq/fastapi-storages) package
to make file management easy in `SQLAdmin`.

Right now `fastapi-storages` provides two storage backends:

- `FileSystemStorage` for storing files in local file system.
- `S3Storage` for storing files in Amazon S3 or S3-compatible storages.

It also includes custom SQLAlchemy types to make it easier to integrate into `SQLAdmin`:

- `FileType`
- `ImageType`

**Upload forms** for `FileType` / `ImageType` columns are wired automatically through the
model converter (`FileField`). **List/detail download and preview links** are opt-in via
`column_formatters`.

## Local files (upload + admin preview/download links)

```python
from fastapi import FastAPI
from sqladmin import Admin, ModelView
from sqladmin.fields import file_display_formatter
from sqlalchemy import Column, Integer, create_engine
from sqlalchemy.orm import declarative_base
from fastapi_storages import FileSystemStorage
from fastapi_storages.integrations.sqlalchemy import FileType


Base = declarative_base()
engine = create_engine("sqlite:///example.db")
app = FastAPI()
admin = Admin(app, engine)
storage = FileSystemStorage(path="/tmp")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    file = Column(FileType(storage=storage))


class UserAdmin(ModelView, model=User):
    column_list = [User.id, User.file]
    column_formatters = {User.file: file_display_formatter}
    column_formatters_detail = {User.file: file_display_formatter}


Base.metadata.create_all(engine)  # Create tables

admin.add_view(UserAdmin)
```

- **`FileField`** — used automatically on create/edit forms for `FileType` / `ImageType`.
- **`file_display_formatter`** — preview and download links on list and detail pages. It is an `async def` function, so a formatter of your own that calls it must `await` it.

On the edit page, a stored file of at most 256 KB is put into the file input, as if it
was picked, when the user may also view the record's details (`can_view_details` and
`check_can_view_details`). A larger file, one its storage cannot read, or one the user
may not view is shown by its path only. Either way, leaving the input as it is keeps
the stored file. Change the cap with `FileInputWidget.preload_max_size` (in bytes;
`0` turns preloading off).

The clear button next to the input empties it. On an optional field it also removes
the stored file when the form is saved, by sending `<field_name>_checkbox`.

Preview and download routes require the same permissions as the details view
(`can_view_details`, `is_accessible`, and optional `check_can_view_details`).

If you are using a `FileField` for a nullable string column, you need to explicitly handle
`<field_name>_checkbox` in `on_model_change` by setting the column to `None` when it is set.
The value isn't included in `data`, so read it from the request form. For example, for 
an `image` column:

```python
async def on_model_change(self, data, model, is_created, request):
    form = await request.form()
    if form.get("image_checkbox"):
        data["image"] = None
```

Otherwise, checking `upload.filename` alone means there is no reliable way to differentiate
between an untouched input and a cleared input.

## CDN or remote URLs

Store a URL string in the database and use **`CDNURLField`** for the form plus the same
display formatter:

```python
from sqlalchemy import Column, Integer, String
from sqladmin.fields import CDNURLField, file_display_formatter


class Asset(Base):
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True)
    url = Column(String, nullable=False)


class AssetAdmin(ModelView, model=Asset):
    column_list = [Asset.id, Asset.url]
    form_overrides = {Asset.url: CDNURLField}
    column_formatters = {Asset.url: file_display_formatter}
    column_formatters_detail = {Asset.url: file_display_formatter}
```

Remote `http://` / `https://` values are rendered as external links. Local filesystem paths use the admin `file_preview` / `file_download` routes and must stay within the configured storage directory. A column with no storage directory, such as a plain `String` column, has its local paths refused with `403`.

For complete features and API reference of the `fastapi-storages` you can visit the docs at [https://smithyhq.github.io/fastapi-storages](https://smithyhq.github.io/fastapi-storages).
