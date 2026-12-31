import enum
import threading
from collections.abc import Generator
from typing import Any
from uuid import UUID as PyUUID

import pytest
from jinja2 import TemplateNotFound
from markupsafe import Markup
from sqlalchemy import (
    Boolean,
    Column,
    Enum,
    ForeignKey,
    Integer,
    String,
    event,
    select,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import (
    Mapped,
    contains_eager,
    declarative_base,
    mapped_column,
    relationship,
    sessionmaker,
    synonym,
)
from sqlalchemy.sql.expression import Select
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.testclient import TestClient
from wtforms import Form, StringField

from sqladmin import Admin, ModelView, expose
from sqladmin.exceptions import ImproperlyConfigured, InvalidModelError
from sqladmin.filters import AllUniqueStringValuesFilter
from sqladmin.helpers import (
    get_column_python_type,
    get_object_identifier,
    object_identifier_values,
)
from tests.common import sync_engine as engine

pytestmark = pytest.mark.anyio

Base = declarative_base()
session_maker = sessionmaker(bind=engine)

app = Starlette()
admin = Admin(app=app, session_maker=session_maker)


class Status(enum.Enum):
    ACTIVE = "ACTIVE"
    DEACTIVE = "DEACTIVE"


class Role(int, enum.Enum):
    GUEST = 0
    ADMIN = 1
    USER = 2


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String)

    addresses = relationship("Address", back_populates="user")
    profile = relationship("Profile", back_populates="user", uselist=False)
    groups = relationship(
        "Group", back_populates="users", secondary="user_groups", lazy="raise_on_sql"
    )

    @property
    def name_with_id(self) -> str:
        return f"{self.name} - {self.id}"


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    users = relationship(
        "User", back_populates="groups", secondary="user_groups", lazy="raise_on_sql"
    )


class UserGroup(Base):
    __tablename__ = "user_groups"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id"), primary_key=True)


class Address(Base):
    __tablename__ = "addresses"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    user_id = Column(Integer, ForeignKey("users.id"))

    user = relationship("User", back_populates="addresses")


class Profile(Base):
    __tablename__ = "profiles"

    id = Column(Integer, primary_key=True)
    is_active = Column(Boolean)
    role = Column(Enum(Role))
    status = Column(Enum(Status))
    user_id = Column(Integer, ForeignKey("users.id"), unique=True)

    user = relationship("User", back_populates="profile")


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(Integer, primary_key=True)
    origin_address_id = Column(Integer, ForeignKey("addresses.id"))
    destination_address_id = Column(Integer, ForeignKey("addresses.id"))

    origin_address = relationship("Address", foreign_keys=[origin_address_id])
    destination_address = relationship("Address", foreign_keys=[destination_address_id])
    destination = synonym("destination_address")


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    parent_id = Column(Integer, ForeignKey("categories.id"))

    parent = relationship("Category", remote_side=[id])
    parent_category = synonym("parent")


class ReservedName(Base):
    __tablename__ = "reserved_names"

    id = Column(Integer, primary_key=True)
    name = Column(String)
    data = Column(String)


@pytest.fixture(autouse=True)
def prepare_database() -> Generator[None, None, None]:
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app=app, base_url="http://testserver") as c:
        yield c


def test_metadata_setup() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    assert UserAdmin.identity == "user"
    assert UserAdmin.name == "User"
    assert UserAdmin.name_plural == "Users"

    class TempModel(User):
        pass

    class TempAdmin(ModelView, model=TempModel):
        icon = "fa-solid fa-user"

    assert TempAdmin.icon == "fa-solid fa-user"
    assert TempAdmin.identity == "temp-model"
    assert TempAdmin.name == "Temp Model"
    assert TempAdmin.name_plural == "Temp Models"


def test_setup_with_invalid_sqlalchemy_model() -> None:
    with pytest.raises(InvalidModelError) as exc:

        class AddressAdmin(ModelView, model=Starlette):
            pass

    assert exc.match("Class Starlette is not a SQLAlchemy model.")


def test_column_list_default() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    assert UserAdmin().get_list_columns() == ["id"]


def test_column_list_by_model_columns() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name]

    assert UserAdmin().get_list_columns() == ["id", "name"]


def test_column_list_by_str_name() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_list = ["id", "user_id"]

    assert AddressAdmin().get_list_columns() == ["id", "user_id"]


def test_column_list_preserves_configured_order() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.name, User.id]

    assert UserAdmin().get_list_columns() == ["name", "id"]


def test_column_filters() -> None:
    filter = AllUniqueStringValuesFilter(User.name)

    class UserAdmin(ModelView, model=User):
        column_filters = [filter]

    all_filters = UserAdmin().get_filters()
    assert len(all_filters) == 1
    assert all_filters[0] == filter


def test_column_list_both_include_and_exclude() -> None:
    with pytest.raises(AssertionError) as exc:

        class InvalidAdmin(ModelView, model=User):
            column_list = ["id"]
            column_exclude_list = ["name"]

    assert exc.match("Cannot use column_list and column_exclude_list together.")


def test_column_exclude_list_by_str_name() -> None:
    class UserAdmin(ModelView, model=User):
        column_exclude_list = ["id"]

    assert UserAdmin().get_list_columns() == ["addresses", "profile", "groups", "name"]


def test_column_exclude_list_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        column_exclude_list = [User.id]

    assert UserAdmin().get_list_columns() == ["addresses", "profile", "groups", "name"]


@pytest.fixture
def mock_request() -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "path": "/admin/user/list",
            "raw_path": b"/admin/user/list",
            "headers": [],
            "query_string": b"",
            "path_params": {"identity": "user"},
        }
    )


async def test_column_list_formatters(mock_request: Request) -> None:
    class UserAdmin(ModelView, model=User):
        column_formatters = {
            "id": lambda *args: 2,
            User.name: lambda m, a: m.name[:1],
        }

    user = User(id=1, name="Long Name")

    assert await UserAdmin().get_list_value(user, "id", mock_request) == (1, 2)
    assert await UserAdmin().get_list_value(user, "name", mock_request) == (
        "Long Name",
        "L",
    )


async def test_column_list_formatter_can_receive_request() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/admin/user/list",
            "headers": [(b"host", b"testserver")],
        }
    )

    class UserAdmin(ModelView, model=User):
        column_formatters = {
            User.name: lambda m, a, r: f"{r.url.path}:{m.name[:1]}",
        }

    user = User(id=1, name="Long Name")

    assert await UserAdmin().get_list_value(user, "name", request) == (
        "Long Name",
        "/admin/user/list:L",
    )


async def test_column_list_formatter_request_support_is_cached() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/admin/user/list",
            "headers": [(b"host", b"testserver")],
        }
    )

    class UserAdmin(ModelView, model=User):
        column_formatters = {
            User.name: lambda m, a, r: f"{r.url.path}:{m.name[:1]}",
        }

    model_view = UserAdmin()
    user = User(id=1, name="Long Name")

    def fail_if_called(formatter):
        raise AssertionError("formatter request support should be cached")

    model_view._formatter_accepts_request = fail_if_called

    assert await model_view.get_list_value(user, "name", request) == (
        "Long Name",
        "/admin/user/list:L",
    )


async def test_column_formatters_detail(mock_request: Request) -> None:
    class UserAdmin(ModelView, model=User):
        column_formatters_detail = {
            "id": lambda *args: 2,
            User.name: lambda m, a: m.name[:1],
        }

    user = User(id=1, name="Long Name")

    assert await UserAdmin().get_detail_value(user, "id", mock_request) == (1, 2)
    assert await UserAdmin().get_detail_value(user, "name", mock_request) == (
        "Long Name",
        "L",
    )


async def test_column_detail_formatter_can_receive_request() -> None:
    request = Request(
        {
            "type": "http",
            "path": "/admin/user/details/1",
            "headers": [(b"host", b"testserver")],
        }
    )

    class UserAdmin(ModelView, model=User):
        column_formatters_detail = {
            User.name: lambda m, a, r: f"{r.url.path}:{m.name[:1]}",
        }

    user = User(id=1, name="Long Name")

    assert await UserAdmin().get_detail_value(user, "name", request) == (
        "Long Name",
        "/admin/user/details/1:L",
    )


async def test_column_formatters_default(mock_request: Request) -> None:
    class ProfileAdmin(ModelView, model=Profile): ...

    user = User(id=1, name="Long Name")
    profile = Profile(user=user, is_active=True)

    assert await ProfileAdmin().get_list_value(profile, "is_active", mock_request) == (
        True,
        Markup("<i class='fa fa-check text-success'></i>"),
    )
    assert await ProfileAdmin().get_detail_value(
        profile, "is_active", mock_request
    ) == (
        True,
        Markup("<i class='fa fa-check text-success'></i>"),
    )


def test_column_details_list_both_include_and_exclude() -> None:
    with pytest.raises(AssertionError) as exc:

        class InvalidAdmin(ModelView, model=User):
            column_details_list = ["id"]
            column_details_exclude_list = ["name"]

    assert exc.match(
        "Cannot use column_details_list and column_details_exclude_list together."
    )


def test_column_details_list_default() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    assert UserAdmin().get_details_columns() == [
        "addresses",
        "profile",
        "groups",
        "id",
        "name",
    ]


def test_column_details_list_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        column_details_list = [User.name, User.id]

    assert UserAdmin().get_details_columns() == ["name", "id"]


def test_column_details_exclude_list_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        column_details_exclude_list = [User.id]

    assert UserAdmin().get_details_columns() == [
        "addresses",
        "profile",
        "groups",
        "name",
    ]


def test_form_columns_default() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    assert UserAdmin().get_form_columns() == [
        "addresses",
        "profile",
        "groups",
        "id",
        "name",
    ]


def test_form_columns_by_model_columns() -> None:
    class UserAdmin(ModelView, model=User):
        form_columns = [User.id, User.profile, User.name, User.addresses]

    assert UserAdmin().get_form_columns() == ["id", "profile", "name", "addresses"]


def test_form_columns_by_str_name() -> None:
    class AddressAdmin(ModelView, model=Address):
        form_columns = ["id", "user_id"]

    assert AddressAdmin().get_form_columns() == ["id", "user_id"]


def test_form_columns_both_include_and_exclude() -> None:
    with pytest.raises(AssertionError) as exc:

        class InvalidAdmin(ModelView, model=User):
            form_columns = ["id"]
            form_excluded_columns = ["name"]

    assert exc.match("Cannot use form_columns and form_excluded_columns together.")


def test_form_excluded_columns_by_str_name() -> None:
    class UserAdmin(ModelView, model=User):
        form_excluded_columns = ["id"]

    assert UserAdmin().get_form_columns() == ["addresses", "profile", "groups", "name"]


def test_form_excluded_columns_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        form_excluded_columns = [User.id]

    assert UserAdmin().get_form_columns() == ["addresses", "profile", "groups", "name"]


async def test_form_rules_preserve_configured_order() -> None:
    class UserAdmin(ModelView, model=User):
        form_include_pk = True
        form_create_rules = ["name", "id"]
        form_edit_rules = ["id", "name"]

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    create_form = await model_view.scaffold_form(model_view._form_create_rules)
    edit_form = await model_view.scaffold_form(model_view._form_edit_rules)

    assert list(create_form()._fields) == ["name", "id"]
    assert list(edit_form()._fields) == ["id", "name"]


async def test_form_rules_respect_form_columns() -> None:
    class UserAdmin(ModelView, model=User):
        form_columns = ["name"]
        form_include_pk = True
        form_create_rules = ["id", "name"]

    model_view = UserAdmin()
    model_view.session_maker = session_maker
    form = await model_view.scaffold_form(model_view._form_create_rules)

    assert list(form()._fields) == ["name"]


async def test_form_without_rules_uses_default_order() -> None:
    class UserAdmin(ModelView, model=User):
        form_columns = [User.name, User.id]
        form_include_pk = True

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    for rules in (None, []):
        form = await model_view.scaffold_form(rules)
        assert list(form()._fields) == ["name", "id"]


async def test_form_rules_override_specific_rules() -> None:
    class UserAdmin(ModelView, model=User):
        form_include_pk = True
        form_rules = ["name", "id"]
        form_create_rules = ["id", "name"]
        form_edit_rules = ["id", "name"]

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    create_form = await model_view.scaffold_form(model_view._form_create_rules)
    edit_form = await model_view.scaffold_form(model_view._form_edit_rules)

    assert list(create_form()._fields) == ["name", "id"]
    assert list(edit_form()._fields) == ["name", "id"]


async def test_empty_form_rules_use_specific_rules() -> None:
    class UserAdmin(ModelView, model=User):
        form_include_pk = True
        form_rules = []
        form_create_rules = ["name", "id"]
        form_edit_rules = ["id", "name"]

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    create_form = await model_view.scaffold_form(model_view._form_create_rules)
    edit_form = await model_view.scaffold_form(model_view._form_edit_rules)

    assert list(create_form()._fields) == ["name", "id"]
    assert list(edit_form()._fields) == ["id", "name"]


async def test_duplicate_and_unknown_form_rules_are_ignored() -> None:
    class UserAdmin(ModelView, model=User):
        form_include_pk = True
        form_create_rules = [User.name, "missing", "name", User.id]

    model_view = UserAdmin()
    model_view.session_maker = session_maker
    form = await model_view.scaffold_form(model_view._form_create_rules)

    assert list(form()._fields) == ["name", "id"]


async def test_form_rules_accept_model_attributes() -> None:
    class UserAdmin(ModelView, model=User):
        form_include_pk = True
        form_create_rules = [User.name, User.id]
        form_edit_rules = [User.id, User.name]

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    create_form = await model_view.scaffold_form(model_view._form_create_rules)
    edit_form = await model_view.scaffold_form(model_view._form_edit_rules)

    assert list(create_form()._fields) == ["name", "id"]
    assert list(edit_form()._fields) == ["id", "name"]


async def test_form_rules_with_no_eligible_fields_raise() -> None:
    class UserAdmin(ModelView, model=User):
        form_create_rules = ["missing"]

    with pytest.raises(ImproperlyConfigured, match="do not match any eligible"):
        UserAdmin()


async def test_form_rules_outside_form_columns_raise() -> None:
    class UserAdmin(ModelView, model=User):
        form_columns = ["name"]
        form_create_rules = ["id"]

    with pytest.raises(ImproperlyConfigured, match="do not match any eligible"):
        UserAdmin()


async def test_form_rules_attribute_key_not_on_model_raises() -> None:
    class UserAdmin(ModelView, model=User):
        form_create_rules = [Address.user_id]

    with pytest.raises(ImproperlyConfigured, match="do not match any eligible"):
        UserAdmin()


async def test_form_edit_rules_with_no_eligible_fields_raise() -> None:
    class UserAdmin(ModelView, model=User):
        form_edit_rules = ["missing"]

    with pytest.raises(ImproperlyConfigured, match="do not match any eligible"):
        UserAdmin()


async def test_scaffold_form_rejects_invalid_direct_rules() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    model_view = UserAdmin()
    model_view.session_maker = session_maker

    with pytest.raises(ImproperlyConfigured, match="do not match any eligible"):
        await model_view.scaffold_form(["missing"])


async def test_form_rules_keep_wtforms_reserved_names() -> None:
    class ReservedNameAdmin(ModelView, model=ReservedName):
        form_create_rules = ["name", "data"]

    model_view = ReservedNameAdmin()
    model_view.session_maker = session_maker
    form = await model_view.scaffold_form(model_view._form_create_rules)

    assert list(form()._fields) == ["name", "data_"]


async def test_custom_form_is_not_affected_by_rules() -> None:
    class CustomForm(Form):
        name = StringField()

    class UserAdmin(ModelView, model=User):
        form = CustomForm
        form_create_rules = ["missing"]

    model_view = UserAdmin()
    model_view.session_maker = session_maker
    form = await model_view.scaffold_form(model_view._form_create_rules)

    assert form is CustomForm


def test_export_columns_default() -> None:
    class UserAdmin(ModelView, model=User):
        pass

    assert UserAdmin().get_export_columns() == ["id"]


def test_export_columns_default_to_list_columns() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name]

    assert UserAdmin().get_export_columns() == ["id", "name"]

    class UserAdmin2(ModelView, model=User):
        column_list = [User.id]

    assert UserAdmin2().get_export_columns() == ["id"]


def test_export_columns_by_model_columns() -> None:
    class UserAdmin(ModelView, model=User):
        column_export_list = [User.id, User.name]

    assert UserAdmin().get_export_columns() == ["id", "name"]


def test_export_columns_by_str_name() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_export_list = ["id", "user_id"]

    assert AddressAdmin().get_export_columns() == ["id", "user_id"]


def test_export_columns_both_include_and_exclude() -> None:
    with pytest.raises(AssertionError) as exc:

        class InvalidAdmin(ModelView, model=User):
            column_export_list = ["id"]
            column_export_exclude_list = ["name"]

    assert exc.match(
        "Cannot use column_export_list and column_export_exclude_list together."
    )


def test_export_excluded_columns_by_str_name() -> None:
    class UserAdmin(ModelView, model=User):
        column_export_exclude_list = ["id"]

    assert UserAdmin().get_export_columns() == [
        "addresses",
        "profile",
        "groups",
        "name",
    ]


def test_export_excluded_columns_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        column_export_exclude_list = [User.id]

    assert UserAdmin().get_export_columns() == [
        "addresses",
        "profile",
        "groups",
        "name",
    ]


def test_import_columns_by_model_columns() -> None:
    class UserAdmin(ModelView, model=User):
        column_import_list = [User.id, User.name]

    assert UserAdmin().get_import_columns() == ["id", "name"]


def test_import_columns_by_str_name() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_import_list = ["id", "user_id"]

    assert AddressAdmin().get_import_columns() == ["id", "user_id"]


def test_import_columns_both_include_and_exclude() -> None:
    with pytest.raises(AssertionError) as exc:

        class InvalidAdmin(ModelView, model=User):
            column_import_list = ["id"]
            column_import_exclude_list = ["name"]

    assert exc.match(
        "Cannot use column_import_list and column_import_exclude_list together."
    )


def test_import_excluded_columns_by_str_name() -> None:
    class UserAdmin(ModelView, model=User):
        column_import_exclude_list = ["id", "groups"]

    assert UserAdmin().get_import_columns() == ["addresses", "profile", "name"]


def test_import_excluded_columns_by_model_column() -> None:
    class UserAdmin(ModelView, model=User):
        column_import_exclude_list = [User.id, User.groups]

    assert UserAdmin().get_import_columns() == ["addresses", "profile", "name"]


@pytest.mark.skipif(engine.name != "postgresql", reason="PostgreSQL only")
def test_get_python_type_postgresql() -> None:
    class PostgresModel(Base):
        __tablename__ = "postgres_model"

        uuid = Column(UUID, primary_key=True)

    get_column_python_type(PostgresModel.uuid) is str


@pytest.mark.skipif(engine.name != "postgresql", reason="PostgreSQL only")
def test_get_python_annotated_type_postgresql() -> None:
    class PostgresModel(Base):
        __tablename__ = "postgres_model2"

        uuid: Mapped[PyUUID] = mapped_column(primary_key=True)

    get_column_python_type(PostgresModel.uuid) is str


def test_model_default_sort() -> None:
    class UserAdmin(ModelView, model=User): ...

    assert UserAdmin()._get_default_sort() == [("id", False)]

    class UserAdmin(ModelView, model=User):
        column_default_sort = "name"

    assert UserAdmin()._get_default_sort() == [("name", False)]

    class UserAdmin(ModelView, model=User):
        column_default_sort = ("name", True)

    assert UserAdmin()._get_default_sort() == [("name", True)]

    class UserAdmin(ModelView, model=User):
        column_default_sort = [("name", True), ("id", False)]

    assert UserAdmin()._get_default_sort() == [("name", True), ("id", False)]


async def test_get_model_objects_uses_list_query() -> None:
    session = session_maker()
    batman = User(name="batman")
    session.add(batman)
    session.commit()

    class UserAdmin(ModelView, model=User):
        async_engine = False
        session_maker = session_maker

        def list_query(self, request: Request) -> Select:
            return super().list_query(request).filter(User.name.endswith("man"))

    view = UserAdmin()
    request = Request({"type": "http"})

    assert len(await view.get_model_objects(request)) == 1


async def test_filter_lookups_run_sync_queries_in_thread() -> None:
    session = session_maker()
    session.add(User(name="batman"))
    session.commit()

    class UserAdmin(ModelView, model=User):
        session_maker = session_maker

    view = UserAdmin()
    request = Request({"type": "http"})
    threads = []

    def record_thread(*args: object) -> None:
        threads.append(threading.get_ident())

    event.listen(engine, "before_cursor_execute", record_thread)
    try:
        lookups = await AllUniqueStringValuesFilter(User.name).lookups(
            request, User, view._run_arbitrary_query
        )
    finally:
        event.remove(engine, "before_cursor_execute", record_thread)

    assert lookups == [("__all", "All"), ("batman", "batman")]
    assert threads
    assert threading.get_ident() not in threads


async def test_get_details_query() -> None:
    session = session_maker()
    batman = User(id=123, name="batman")
    gotham = Group(users=[batman], name="gotham city")
    dc = Group(users=[batman], name="dc")
    session.add(batman)
    session.add(gotham)
    session.add(dc)
    session.commit()

    class UserAdmin(ModelView, model=User):
        async_engine = False
        session_maker = session_maker

    view = UserAdmin()
    request = Request({"type": "http", "path_params": {"pk": 123}})
    user = await view.get_object_for_details(request)
    assert len(user.groups) == 2


async def test_form_edit_query() -> None:
    session = session_maker()
    batman = User(id=123, name="batman")
    batcave = Address(user=batman, name="bat cave")
    wayne_manor = Address(user=batman, name="wayne manor")
    session.add(batman)
    session.add(batcave)
    session.add(wayne_manor)
    session.commit()

    class UserAdmin(ModelView, model=User):
        async_engine = False
        session_maker = session_maker

        def form_edit_query(self, request: Request) -> Select:
            return (
                select(self.model)
                .join(Address)
                .options(contains_eager(User.addresses))
                .filter(Address.name == "bat cave")
            )

    view = UserAdmin()

    class RequestObject:
        pass

    request_object = RequestObject()
    request_object.path_params = {"pk": 123}
    user_obj = await view.get_object_for_edit(request_object)

    assert len(user_obj.addresses) == 1


def test_model_columns_all_keyword() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_list = "__all__"
        column_details_list = "__all__"

    assert AddressAdmin().get_list_columns() == ["user", "id", "name", "user_id"]
    assert AddressAdmin().get_details_columns() == ["user", "id", "name", "user_id"]


async def test_get_prop_value() -> None:
    class ProfileAdmin(ModelView, model=Profile):
        session_maker = session_maker

    with session_maker() as session:
        user = User(name="admin")
        address = Address(user=user)
        profile = Profile(role=Role.ADMIN, status=Status.ACTIVE, user=user)
        session.add_all([user, address, profile])
        session.commit()

    assert await ProfileAdmin().get_prop_value(profile, "role") == "ADMIN"
    assert await ProfileAdmin().get_prop_value(profile, "status") == "ACTIVE"
    assert await ProfileAdmin().get_prop_value(profile, "user.name") == "admin"


async def test_get_prop_value_falsy_enum() -> None:
    class ProfileAdmin(ModelView, model=Profile):
        pass

    profile = Profile(role=Role.GUEST)
    assert await ProfileAdmin().get_prop_value(profile, "role") == "GUEST"

    profile = Profile(role=None)
    assert await ProfileAdmin().get_prop_value(profile, "role") is None


async def test_model_property_in_columns() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = ["id", "name", "name_with_id"]

    user = User(id=1, name="batman")

    assert UserAdmin().get_list_columns() == ["id", "name", "name_with_id"]
    assert UserAdmin().get_details_columns() == [
        "addresses",
        "profile",
        "groups",
        "id",
        "name",
    ]
    assert await UserAdmin().get_prop_value(user, "name_with_id") == "batman - 1"


def test_pk_attribute_name_differs_from_column_name() -> None:
    class Item(Base):
        __tablename__ = "items_pk_attr"

        id_ = Column("id", Integer, primary_key=True)

    class ItemAdmin(ModelView, model=Item): ...

    assert ItemAdmin()._get_default_sort() == [("id_", False)]
    assert ItemAdmin().get_list_columns() == ["id_"]
    assert get_object_identifier(Item(id_=1)) == 1

    request = Request({"type": "http", "query_string": b""})
    stmt = ItemAdmin().sort_query(select(Item), request)
    assert "ORDER BY items_pk_attr.id ASC" in str(stmt)


def test_composite_pk_attribute_names_differ_from_column_names() -> None:
    class Pair(Base):
        __tablename__ = "pairs_pk_attr"

        a_ = Column("a", Integer, primary_key=True)
        b_ = Column("b", String, primary_key=True)

    class PairAdmin(ModelView, model=Pair): ...

    assert PairAdmin.pk_attr_names == ("a_", "b_")
    assert PairAdmin()._get_default_sort() == [("a_", False), ("b_", False)]
    assert PairAdmin().get_list_columns() == ["a_", "b_"]

    # Values come out in primary key order, ";"-joined and escaped, and
    # round-trip through object_identifier_values in the same order.
    identifier = get_object_identifier(Pair(a_=1, b_="x;y"))
    assert identifier == "1;x\\;y"
    assert object_identifier_values(identifier, Pair) == (1, "x;y")

    request = Request({"type": "http", "query_string": b""})
    stmt = PairAdmin().sort_query(select(Pair), request)
    assert "ORDER BY pairs_pk_attr.a ASC, pairs_pk_attr.b ASC" in str(stmt)


def test_sort_query() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_sortable_list = ["id", "user.name", "user.profile.role"]

    query = select(Address)

    request = Request({"type": "http", "query_string": "sortBy=id&sort=asc"})
    stmt = AddressAdmin().sort_query(query, request)
    assert "ORDER BY addresses.id ASC" in str(stmt)

    request = Request({"type": "http", "query_string": b"sortBy=user.name&sort=desc"})
    stmt = AddressAdmin().sort_query(query, request)
    assert "ORDER BY users.name DESC" in str(stmt)

    request = Request({"type": "http", "query_string": b"sortBy=user.profile.role"})
    stmt = AddressAdmin().sort_query(query, request)
    assert "ORDER BY profiles.role ASC" in str(stmt)


def test_sort_query_rejects_field_not_in_sortable_list() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_list = [Address.id]
        column_sortable_list = [Address.id]

    admin = AddressAdmin()
    assert admin._sort_fields == ["id"]

    query = select(Address)

    request = Request({"type": "http", "query_string": b"sortBy=name&sort=asc"})
    with pytest.raises(HTTPException) as exc_info:
        admin.sort_query(query, request)
    assert exc_info.value.status_code == 400

    request = Request({"type": "http", "query_string": b"sortBy=user.name&sort=desc"})
    with pytest.raises(HTTPException) as exc_info:
        admin.sort_query(query, request)
    assert exc_info.value.status_code == 400


def test_sort_query_rejects_invalid_field() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_sortable_list = [Address.id]

    admin = AddressAdmin()
    query = select(Address)

    request = Request(
        {"type": "http", "query_string": b"sortBy=does_not_exist&sort=asc"}
    )
    with pytest.raises(HTTPException) as exc_info:
        admin.sort_query(query, request)
    assert exc_info.value.status_code == 400

    request = Request({"type": "http", "query_string": b"sortBy=name.x&sort=asc"})
    with pytest.raises(HTTPException) as exc_info:
        admin.sort_query(query, request)
    assert exc_info.value.status_code == 400


def test_count_query() -> None:
    class AddressAdmin(ModelView, model=Address): ...

    request = Request({"type": "http"})
    stmt = AddressAdmin().count_query(request)
    assert "SELECT count(addresses.id) AS count_1" in str(stmt)


async def test_count_multi_bind() -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import declarative_base

    OtherBase = declarative_base()
    other_engine = create_engine("sqlite:///:memory:")

    multi_bind_session_maker = sessionmaker(
        binds={Base: engine, OtherBase: other_engine}
    )

    class AddressAdmin(ModelView, model=Address):
        session_maker = multi_bind_session_maker

    request = Request({"type": "http"})
    count = await AddressAdmin().count(request)
    assert count == 0


def test_search_query() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_searchable_list = ["user.name", "user.profile.role"]

    stmt = AddressAdmin().search_query(select(Address), "example")
    assert "lower(CAST(users.name AS VARCHAR))" in str(stmt)
    assert "lower(CAST(profiles.role AS VARCHAR))" in str(stmt)


def test_sort_multi_fields_no_duplicate_joins() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_sortable_list = [Address.id, "user.id", "user.name"]

    query = select(Address)
    request = Request({"type": "http", "query_string": b"sortBy=user.id&sort=asc"})
    stmt = AddressAdmin().sort_query(query, request)

    stmt_str = str(stmt)
    assert "ORDER BY users.id ASC" in stmt_str
    assert stmt_str.count("JOIN") == 1


def test_search_multi_fields_no_duplicate_joins() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_searchable_list = ["user.name", "user.id"]

    stmt = AddressAdmin().search_query(select(Address), "example")
    assert str(stmt).count("JOIN") == 1


def test_sort_then_search_no_duplicate_joins() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_searchable_list = ["user.name"]
        column_sortable_list = ["user.id"]

    query = select(Address)
    request = Request({"type": "http", "query_string": b"sortBy=user.id&sort=asc"})

    stmt = AddressAdmin().sort_query(query, request)
    stmt_after_sort = str(stmt)
    assert stmt_after_sort.count("JOIN") == 1

    stmt = AddressAdmin().search_query(stmt, "test")
    stmt_after_search = str(stmt)
    assert stmt_after_search.count("JOIN") == 1


def test_search_two_fks_to_same_model() -> None:
    class ShipmentAdmin(ModelView, model=Shipment):
        column_searchable_list = ["origin_address.name", "destination_address.name"]

    stmt = ShipmentAdmin().search_query(select(Shipment), "example")
    stmt_str = str(stmt)
    assert stmt_str.count("JOIN") == 2
    assert "origin_address_id" in stmt_str
    assert "destination_address_id" in stmt_str


def _list_request(query_string: bytes) -> Request:
    return Request({"type": "http", "query_string": query_string})


async def test_to_one_sort_and_search_keep_rows_without_related_object() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_searchable_list = [Address.name, "user.name"]
        column_sortable_list = [Address.id, "user.name"]

    admin.add_view(AddressAdmin)

    with session_maker() as session:
        batman = User(name="batman")
        alfred = User(name="alfred")
        session.add_all(
            [
                Address(name="home", user=batman),
                Address(name="office", user=alfred),
                Address(name="studio"),
            ]
        )
        session.commit()

    # Match that comes only from the related user's name.
    pagination = await AddressAdmin().list(_list_request(b"search=bat"))
    assert pagination.count == 1
    assert [row.name for row in pagination.rows] == ["home"]

    # Match on the address's own name keeps the address without a user.
    pagination = await AddressAdmin().list(_list_request(b"search=o"))
    assert pagination.count == 3
    assert sorted(row.name for row in pagination.rows) == ["home", "office", "studio"]

    for query_string, expected in (
        (b"sortBy=user.name", ["office", "home"]),
        (b"sortBy=user.name&sort=desc", ["home", "office"]),
    ):
        pagination = await AddressAdmin().list(_list_request(query_string))
        names = [row.name for row in pagination.rows]
        assert pagination.count == 3
        assert sorted(names) == ["home", "office", "studio"]
        assert [name for name in names if name != "studio"] == expected


async def test_to_one_default_sort_keeps_rows_without_related_object() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_default_sort = ("user.name", True)

    admin.add_view(AddressAdmin)

    with session_maker() as session:
        session.add_all(
            [
                Address(name="home", user=User(name="batman")),
                Address(name="office", user=User(name="alfred")),
                Address(name="studio"),
            ]
        )
        session.commit()

    pagination = await AddressAdmin().list(_list_request(b""))
    names = [row.name for row in pagination.rows]
    assert pagination.count == 3
    assert sorted(names) == ["home", "office", "studio"]
    assert [name for name in names if name != "studio"] == ["home", "office"]


async def test_to_many_search_does_not_duplicate_parent_rows() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name]
        column_searchable_list = [User.name, "addresses.name"]
        column_sortable_list = [User.id]
        column_default_sort = "id"
        page_size = 2

    admin.add_view(UserAdmin)

    with session_maker() as session:
        session.add_all(
            [
                User(
                    name="batman",
                    addresses=[
                        Address(name="home"),
                        Address(name="office"),
                        Address(name="studio"),
                    ],
                ),
                User(name="robin", addresses=[Address(name="tower")]),
                User(name="alfred"),
            ]
        )
        session.commit()

    for query_string, expected_count, expected_names in (
        # Name matches; alfred has no addresses and must still be returned.
        (b"search=a", 2, ["batman", "alfred"]),
        (b"search=batman", 1, ["batman"]),
        # Every one of batman's addresses matches, batman is counted once.
        (b"search=o", 2, ["batman", "robin"]),
        # Match that comes only from a child row.
        (b"search=tower", 1, ["robin"]),
    ):
        pagination = await UserAdmin().list(_list_request(query_string))
        assert pagination.count == expected_count
        assert [row.name for row in pagination.rows] == expected_names

    sql = str(UserAdmin().search_query(select(User), "o"))
    assert "EXISTS" in sql
    assert "JOIN addresses" not in sql


async def test_to_one_sort_and_search_on_same_path() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_searchable_list = [Address.name, "user.name"]
        column_sortable_list = ["user.name"]

    admin.add_view(AddressAdmin)

    with session_maker() as session:
        session.add_all(
            [
                Address(name="home", user=User(name="batman")),
                Address(name="office", user=User(name="alfred")),
                Address(name="studio"),
            ]
        )
        session.commit()

    request = _list_request(b"sortBy=user.name&search=bat")
    pagination = await AddressAdmin().list(request)
    assert pagination.count == 1
    assert [row.name for row in pagination.rows] == ["home"]

    stmt = AddressAdmin().sort_query(select(Address), request)
    stmt = AddressAdmin().search_query(stmt, "bat")
    assert str(stmt).count("JOIN") == 1


async def test_two_fks_to_same_model_sort_and_search() -> None:
    class ShipmentAdmin(ModelView, model=Shipment):
        column_searchable_list = ["origin_address.name", "destination_address.name"]
        column_sortable_list = ["origin_address.name", "destination_address.name"]

    admin.add_view(ShipmentAdmin)

    with session_maker() as session:
        london = Address(name="london")
        paris = Address(name="paris")
        rome = Address(name="rome")
        session.add_all(
            [
                Shipment(id=1, origin_address=london, destination_address=rome),
                Shipment(id=2, origin_address=rome, destination_address=paris),
                Shipment(id=3, origin_address=paris, destination_address=london),
                Shipment(id=4, origin_address=paris),
            ]
        )
        session.commit()

    view = ShipmentAdmin()
    for query_string, expected in (
        # Either address can match, and each one is compared on its own.
        (b"search=rome", [1, 2]),
        (b"search=london&sortBy=destination_address.name", [3, 1]),
        (b"search=london&sortBy=origin_address.name", [1, 3]),
        (b"search=paris&sortBy=origin_address.name&sort=desc", [2, 3, 4]),
    ):
        pagination = await view.list(_list_request(query_string))
        ids = [row.id for row in pagination.rows]
        assert pagination.count == len(expected)
        assert sorted(ids) == sorted(expected)
        if b"sortBy" in query_string:
            assert ids[0] == expected[0]

    # The sorted column is searched too, so its join is not repeated.
    request = _list_request(b"sortBy=destination_address.name")
    stmt = view.sort_query(select(Shipment), request)
    stmt = view.search_query(stmt, "rome")
    assert str(stmt).count("JOIN") == 2


async def test_two_fks_to_same_model_default_sort() -> None:
    class ShipmentAdmin(ModelView, model=Shipment):
        column_default_sort = [
            ("origin_address.name", False),
            ("destination_address.name", True),
        ]

    admin.add_view(ShipmentAdmin)

    with session_maker() as session:
        london = Address(name="london")
        paris = Address(name="paris")
        rome = Address(name="rome")
        session.add_all(
            [
                Shipment(id=1, origin_address=paris, destination_address=london),
                Shipment(id=2, origin_address=london, destination_address=paris),
                Shipment(id=3, origin_address=paris, destination_address=rome),
                Shipment(id=4, origin_address=london, destination_address=rome),
            ]
        )
        session.commit()

    pagination = await ShipmentAdmin().list(_list_request(b""))
    assert [row.id for row in pagination.rows] == [4, 2, 3, 1]


async def test_nested_path_below_aliased_relationship() -> None:
    class ShipmentAdmin(ModelView, model=Shipment):
        column_searchable_list = [
            "origin_address.user.name",
            "destination_address.user.name",
        ]
        column_sortable_list = [
            "origin_address.user.name",
            "destination_address.user.name",
        ]

    admin.add_view(ShipmentAdmin)

    with session_maker() as session:
        amy = Address(name="london", user=User(name="amy"))
        bob = Address(name="paris", user=User(name="bob"))
        cat = Address(name="rome", user=User(name="cat"))
        session.add_all(
            [
                Shipment(id=1, origin_address=amy, destination_address=cat),
                Shipment(id=2, origin_address=bob, destination_address=amy),
                Shipment(id=3, origin_address=cat, destination_address=bob),
            ]
        )
        session.commit()

    view = ShipmentAdmin()
    for query_string, expected in (
        (b"sortBy=origin_address.user.name", [1, 2, 3]),
        (b"sortBy=destination_address.user.name", [2, 3, 1]),
        (b"search=amy&sortBy=destination_address.user.name", [2, 1]),
        (b"search=bob&sortBy=origin_address.user.name&sort=desc", [3, 2]),
    ):
        pagination = await view.list(_list_request(query_string))
        assert [row.id for row in pagination.rows] == expected
        assert pagination.count == len(expected)


async def test_relationship_synonym_sort_and_search() -> None:
    class ShipmentAdmin(ModelView, model=Shipment):
        column_searchable_list = ["origin_address.name", "destination.name"]
        column_sortable_list = ["origin_address.name", "destination.name"]

    admin.add_view(ShipmentAdmin)

    with session_maker() as session:
        london = Address(name="london")
        paris = Address(name="paris")
        rome = Address(name="rome")
        session.add_all(
            [
                Shipment(id=1, origin_address=london, destination_address=rome),
                Shipment(id=2, origin_address=rome, destination_address=paris),
                Shipment(id=3, origin_address=paris, destination_address=london),
            ]
        )
        session.commit()

    view = ShipmentAdmin()
    for query_string, expected in (
        (b"sortBy=destination.name", [3, 2, 1]),
        (b"search=rome&sortBy=destination.name", [2, 1]),
        (b"search=paris&sortBy=origin_address.name", [3, 2]),
    ):
        pagination = await view.list(_list_request(query_string))
        assert [row.id for row in pagination.rows] == expected
        assert pagination.count == len(expected)


async def test_relationship_synonym_below_aliased_relationship() -> None:
    class CategoryAdmin(ModelView, model=Category):
        column_searchable_list = ["parent_category.parent_category.name"]
        column_sortable_list = ["parent_category.parent_category.name"]

    admin.add_view(CategoryAdmin)

    with session_maker() as session:
        food = Category(name="food")
        fruit = Category(name="fruit", parent=food)
        session.add_all([food, fruit, Category(name="apple", parent=fruit)])
        session.commit()

    view = CategoryAdmin()
    request = _list_request(b"search=food&sortBy=parent_category.parent_category.name")
    pagination = await view.list(request)
    assert [row.name for row in pagination.rows] == ["apple"]


async def test_self_referential_sort_and_search() -> None:
    class CategoryAdmin(ModelView, model=Category):
        column_searchable_list = ["parent.name", "parent.parent.name"]
        column_sortable_list = ["parent.name", "parent.parent.name"]

    admin.add_view(CategoryAdmin)

    with session_maker() as session:
        food = Category(name="food")
        fruit = Category(name="fruit", parent=food)
        bread = Category(name="bread", parent=food)
        apple = Category(name="apple", parent=fruit)
        session.add_all([food, fruit, bread, apple])
        session.commit()

    view = CategoryAdmin()
    for query_string, expected in (
        # Matches the parent's name, not the category's own.
        (b"search=fruit", ["apple"]),
        # Matches the parent for two rows and the grandparent for the third.
        (b"search=food", ["apple", "bread", "fruit"]),
        (b"search=food&sortBy=parent.name", ["apple", "bread", "fruit"]),
        # Categories without a parent are kept.
        (b"sortBy=parent.name", ["apple", "bread", "food", "fruit"]),
        (b"sortBy=parent.parent.name", ["apple", "bread", "food", "fruit"]),
    ):
        pagination = await view.list(_list_request(query_string))
        assert pagination.count == len(expected)
        assert sorted(row.name for row in pagination.rows) == expected

    # "food" sorts before "fruit", so apple comes last among those with a parent.
    pagination = await view.list(_list_request(b"sortBy=parent.name"))
    names = [row.name for row in pagination.rows if row.parent_id]
    assert names[-1] == "apple"


def test_join_paths_ignore_unknown_relationship_of_another_field() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_sortable_list = ["missing.name", "user.name"]

    request = _list_request(b"sortBy=user.name")
    stmt = AddressAdmin().sort_query(select(Address), request)
    assert "ORDER BY users.name ASC" in str(stmt)


async def test_many_to_many_search_does_not_duplicate_parent_rows() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name]
        column_searchable_list = [User.name, "groups.name"]
        column_default_sort = "id"

    admin.add_view(UserAdmin)

    with session_maker() as session:
        session.add_all(
            [
                User(
                    name="batman",
                    groups=[Group(name="justice"), Group(name="justice league")],
                ),
                User(name="robin", groups=[Group(name="titans")]),
                User(name="alfred"),
            ]
        )
        session.commit()

    for query_string, expected_count, expected_names in (
        (b"search=justice", 1, ["batman"]),
        (b"search=titans", 1, ["robin"]),
        (b"search=alfred", 1, ["alfred"]),
    ):
        pagination = await UserAdmin().list(_list_request(query_string))
        assert pagination.count == expected_count
        assert [row.name for row in pagination.rows] == expected_names


async def test_to_many_sort_keeps_parents_without_children_once() -> None:
    class UserAdmin(ModelView, model=User):
        column_list = [User.id, User.name]
        column_sortable_list = [User.id, "addresses.name"]

    admin.add_view(UserAdmin)

    with session_maker() as session:
        session.add_all(
            [
                User(
                    name="batman",
                    addresses=[Address(name="home"), Address(name="office")],
                ),
                User(name="robin", addresses=[Address(name="tower")]),
                User(name="alfred"),
            ]
        )
        session.commit()

    # ASC sorts by each user's smallest address, DESC by the largest.
    for query_string, expected in (
        (b"sortBy=addresses.name", ["batman", "robin"]),
        (b"sortBy=addresses.name&sort=desc", ["robin", "batman"]),
    ):
        pagination = await UserAdmin().list(_list_request(query_string))
        names = [row.name for row in pagination.rows]
        assert pagination.count == 3
        assert sorted(names) == ["alfred", "batman", "robin"]
        assert [name for name in names if name != "alfred"] == expected


async def test_sort_through_to_one_then_to_many_keeps_rows() -> None:
    class AddressAdmin(ModelView, model=Address):
        column_list = [Address.id, Address.name]
        column_sortable_list = ["user.groups.name"]

    admin.add_view(AddressAdmin)

    with session_maker() as session:
        session.add_all(
            [
                Address(
                    name="home",
                    user=User(name="batman", groups=[Group(name="b"), Group(name="c")]),
                ),
                Address(
                    name="office", user=User(name="alfred", groups=[Group(name="a")])
                ),
                Address(name="studio"),
            ]
        )
        session.commit()

    pagination = await AddressAdmin().list(_list_request(b"sortBy=user.groups.name"))
    names = [row.name for row in pagination.rows]
    assert pagination.count == 3
    assert sorted(names) == ["home", "office", "studio"]
    assert [name for name in names if name != "studio"] == ["office", "home"]


def test_expose_decorator(client: TestClient) -> None:
    class UserAdmin(ModelView, model=User):
        @expose("/profile/{pk}")
        async def profile(self, request: Request):
            user: User = await self.get_object_for_edit(request)
            return await self.templates.TemplateResponse(
                request, "user.html", {"user": user}
            )

    admin.add_view(UserAdmin)

    with pytest.raises(TemplateNotFound, match="user.html"):
        client.get("/admin/user/profile/1")


async def test_page_context_hooks_default_empty() -> None:
    # #942: each page context hook returns {} by default.
    class PlainAdmin(ModelView, model=User):
        pass

    view = PlainAdmin()
    request = Request({"type": "http"})
    assert await view.list_context(request) == {}
    assert await view.create_context(request) == {}
    assert await view.edit_context(request) == {}
    assert await view.details_context(request) == {}


async def test_page_context_hook_merged_into_template() -> None:
    # #942: an overridden page context hook is merged into that page's
    # template context. The create GET page renders without touching the DB.
    local_app = Starlette()
    local_admin = Admin(
        app=local_app,
        session_maker=session_maker,
        templates_dir="tests/templates",
    )

    class ProbeAdmin(ModelView, model=User):
        create_template = "context_probe.html"

        async def create_context(self, request: Request) -> dict:
            return {"probe": "PROBE_VALUE"}

    local_admin.add_view(ProbeAdmin)

    with TestClient(local_app) as client:
        response = client.get("/admin/user/create")

    assert response.status_code == 200
    assert "PROBE_VALUE" in response.text


async def test_page_context_hook_cannot_override_core_keys() -> None:
    # Core keys (e.g. model_view) always win over hook-provided values.
    local_app = Starlette()
    local_admin = Admin(
        app=local_app,
        session_maker=session_maker,
        templates_dir="tests/templates",
    )

    class ProbeAdmin(ModelView, model=User):
        create_template = "context_probe.html"

        async def create_context(self, request: Request) -> dict:
            return {"model_view": "HIJACKED", "probe": "ok"}

    local_admin.add_view(ProbeAdmin)

    with TestClient(local_app) as client:
        response = client.get("/admin/user/create")

    assert response.status_code == 200
    # The real model_view survived (its name rendered); the hook value lost.
    assert "User" in response.text
    assert "HIJACKED" not in response.text


def test_bind_hook_passes_session_only_when_declared_by_name() -> None:
    def untouched_wrapper(func: Any) -> Any:
        # A decorator without functools.wraps: its signature is (*args, **kwargs).
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            return await func(*args, **kwargs)

        return wrapper

    class LegacyUserAdmin(ModelView, model=User):
        async def on_model_change(self, data, model, is_created, request) -> None: ...

        @untouched_wrapper
        async def on_model_delete(self, model, request) -> None: ...

    class SessionUserAdmin(ModelView, model=User):
        async def on_model_delete(self, model, request, *, session=None) -> None: ...

    session = object()
    legacy = LegacyUserAdmin()
    assert legacy._bind_hook("on_model_change", session) == legacy.on_model_change  # type: ignore[arg-type]
    # ``**kwargs`` alone is not treated as accepting ``session``.
    assert legacy._bind_hook("on_model_delete", session) == legacy.on_model_delete  # type: ignore[arg-type]

    bound = SessionUserAdmin()._bind_hook("on_model_delete", session)  # type: ignore[arg-type]
    assert bound.keywords == {"session": session}  # type: ignore[attr-defined]
    # The default hooks declare ``session``.
    bound = legacy._bind_hook("after_model_change", session)  # type: ignore[arg-type]
    assert bound.keywords == {"session": session}  # type: ignore[attr-defined]
