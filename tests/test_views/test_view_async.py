import enum
import json
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    Enum,
    ForeignKey,
    Integer,
    Select,
    String,
    event,
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import declarative_base, relationship, selectinload
from starlette.applications import Starlette
from starlette.requests import Request

from sqladmin import Admin, ModelView
from sqladmin.exceptions import ImproperlyConfigured, ModelValidationError
from tests.common import async_engine as engine

pytestmark = pytest.mark.anyio

Base = declarative_base()
session_maker = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False
)

app = Starlette()
admin = Admin(app=app, engine=engine)


class Status(enum.Enum):
    ACTIVE = "ACTIVE"
    DEACTIVE = "DEACTIVE"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String(length=16))
    email = Column(String, unique=True)
    date_of_birth = Column(Date)
    status = Column(Enum(Status), default=Status.ACTIVE)
    meta_data = Column(JSON)

    addresses = relationship("Address", back_populates="user")
    profile = relationship("Profile", back_populates="user", uselist=False)

    addresses_formattable = relationship("AddressFormattable", back_populates="user")
    profile_formattable = relationship(
        "ProfileFormattable", back_populates="user", uselist=False
    )

    def __str__(self) -> str:
        return f"User {self.id}"


class Address(Base):
    __tablename__ = "addresses"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))

    user = relationship("User", back_populates="addresses")

    def __str__(self) -> str:
        return f"Address {self.id}"


class Profile(Base):
    __tablename__ = "profiles"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True)
    data = Column(String, nullable=True)

    user = relationship("User", back_populates="profile")

    def __str__(self) -> str:
        return f"Profile {self.id}"


class AddressFormattable(Base):
    __tablename__ = "addresses_formattable"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))

    user = relationship("User", back_populates="addresses_formattable")

    def __str__(self) -> str:
        return f"Address {self.id}"


class ProfileFormattable(Base):
    __tablename__ = "profiles_formattable"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True)

    user = relationship("User", back_populates="profile_formattable")

    def __str__(self) -> str:
        return f"Profile {self.id}"


class Person(Base):
    __tablename__ = "person"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    worker = relationship("Worker", back_populates="person")


class Worker(Base):
    __tablename__ = "worker"
    id = Column(Integer, primary_key=True)
    person_id = Column(Integer, ForeignKey("person.id"))
    person = relationship(Person, back_populates="worker", lazy="immediate")

    @hybrid_property
    def person_name(self):
        return f"{self.person.name}Hybrid"

    @person_name.inplace.expression
    def _person_name_expression(cls):
        return (
            select(Person.name.op("||")(" inplace"))
            .where(Person.id == cls.person_id)
            .label("person_name")
        )

    def __str__(self):
        return f"{self.person_name}"


class Movie(Base):
    __tablename__ = "movies"

    id = Column(Integer, primary_key=True)


class Product(Base):
    __tablename__ = "product"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    price = Column(BigInteger)
    is_sold = Column(Boolean, nullable=False)


class EachRowAction(Base):
    __tablename__ = "each_row_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, default="Name")
    can_view_details = Column(Boolean, nullable=True, default=True)
    can_edit = Column(Boolean, nullable=True, default=True)
    can_delete = Column(Boolean, nullable=True, default=True)


class Action(Base):
    __tablename__ = "action"

    id = Column(Integer, primary_key=True, autoincrement=True)


class WithDefaults(Base):
    __tablename__ = "with_defaults"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, default="untitled")
    priority = Column(Integer, default=5)
    is_active = Column(Boolean, nullable=False, default=True)


class AsyncValidation(Base):
    __tablename__ = "async_validation"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    # Clashes with a WTForms attribute, so its form field is named "data_".
    data = Column(String)


@pytest.fixture(autouse=True)
async def prepare_database() -> AsyncGenerator[None, None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


_FORM_CONTROL_ID = re.compile(r'<(?:input|select|textarea)\b[^>]*\bid="([^"]+)"')


def _rendered_form_field_ids(html: str) -> list[str]:
    marker = '<fieldset class="form-fieldset">'
    assert marker in html, "expected form fieldset was not rendered"

    fieldset = html.split(marker, 1)[1]
    assert "</fieldset>" in fieldset, "form fieldset was not closed"

    fieldset = fieldset.split("</fieldset>", 1)[0]
    return _FORM_CONTROL_ID.findall(fieldset)


class UserAdmin(ModelView, model=User):
    column_list = [
        User.id,
        User.name,
        User.email,
        User.addresses,
        User.profile,
        User.addresses_formattable,
        User.profile_formattable,
        User.status,
    ]
    column_labels = {User.email: "Email"}
    column_searchable_list = [User.name, User.status]
    column_sortable_list = [User.id, User.name]
    column_export_list = [User.name, User.status]
    column_import_list = [User.name, User.status]
    column_formatters = {
        User.addresses_formattable: lambda m, a: [
            f"Formatted {a}" for a in m.addresses_formattable
        ],
        User.profile_formattable: lambda m, a: f"Formatted {m.profile_formattable}",
    }
    column_formatters_detail = {
        User.addresses_formattable: lambda m, a: [
            f"Formatted {a}" for a in m.addresses_formattable
        ],
        User.profile_formattable: lambda m, a: f"Formatted {m.profile_formattable}",
    }
    non_link_related_fields = [User.addresses_formattable, User.profile_formattable]
    form_args = {
        "profile": {
            "allow_blank": True,
        },
    }
    save_as = True
    can_import = True
    form_create_rules = [
        "name",
        "email",
        "addresses",
        "profile",
        "date_of_birth",
        "status",
    ]
    form_edit_rules = [
        "name",
        "email",
        "addresses",
        "profile",
        "date_of_birth",
    ]


class AddressAdmin(ModelView, model=Address):
    column_list = ["id", "user_id", "user", "user.profile.id"]
    column_searchable_list = [Address.id]
    search_auto_submit = False
    name_plural = "Addresses"
    export_max_rows = 3


class ProfileAdmin(ModelView, model=Profile):
    column_list = ["id", "user_id", "user"]


class MovieAdmin(ModelView, model=Movie):
    can_edit = False
    can_delete = False
    can_view_details = False

    def is_accessible(self, request: Request) -> bool:
        return False

    def is_visible(self, request: Request) -> bool:
        return False


class EachRowActionAdmin(ModelView, model=EachRowAction):
    column_list = [
        "name",
        "can_view_details",
        "can_edit",
        "can_delete",
    ]

    async def check_can_create(self, request: Request) -> bool:
        return True

    async def check_can_view_details(
        self, request: Request, model: EachRowAction
    ) -> bool:
        return model.can_view_details

    async def check_can_edit(self, request: Request, model: EachRowAction) -> bool:
        return model.can_edit

    async def check_can_delete(self, request: Request, model: EachRowAction) -> bool:
        return model.can_delete


class ProductAdmin(ModelView, model=Product):
    pass


class PersonAdmin(ModelView, model=Person):
    form_columns = [Person.name]


class WorkerAdmin(ModelView, model=Worker):
    column_details_list = [Worker.id, Worker.person_name]
    column_list = [Worker.id, Worker.person_name]

    def list_query(self, request: Request) -> Select:
        stmt = select(self.model, self.model.person_name)
        return stmt


class WithDefaultsAdmin(ModelView, model=WithDefaults):
    pass


class AsyncValidationAdmin(ModelView, model=AsyncValidation):
    column_list = [AsyncValidation.name]

    async def on_model_change(
        self, data: dict, model: Any, is_created: bool, request: Request
    ) -> None:
        name = data.get("name")
        if name == "invalid":
            raise ModelValidationError(name="This name is forbidden")
        if name == "formlevel":
            raise ModelValidationError("Cross-field check failed")
        if name == "anything":
            raise ModelValidationError()
        if name == "mixed":
            raise ModelValidationError(
                "Cross-field check failed", name="This name is forbidden"
            )
        if name == "datacol":
            raise ModelValidationError(data="Data is invalid")
        if name == "unknown":
            raise ModelValidationError(nope="Unknown field message")
        if name == "multi":
            raise ModelValidationError("First problem", "Second problem")

    async def after_model_change(
        self, data: dict, model: Any, is_created: bool, request: Request
    ) -> None:
        if data.get("name") == "after":
            raise ModelValidationError("Raised after commit")


admin.add_view(UserAdmin)
admin.add_view(AddressAdmin)
admin.add_view(ProfileAdmin)
admin.add_view(MovieAdmin)
admin.add_view(EachRowActionAdmin)
admin.add_view(ProductAdmin)
admin.add_view(PersonAdmin)
admin.add_view(WithDefaultsAdmin)
admin.add_view(AsyncValidationAdmin)
admin.add_view(WorkerAdmin)


def _parse_ndjson_events(content: str) -> list[dict]:
    events = []
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events


async def test_root_view(client: AsyncClient) -> None:
    response = await client.get("/admin/")

    assert response.status_code == 200
    assert '<span class="nav-link-title">Users</span>' in response.text
    assert '<span class="nav-link-title">Addresses</span>' in response.text


async def test_invalid_list_page(client: AsyncClient) -> None:
    response = await client.get("/admin/example/list")

    assert response.status_code == 404


async def test_list_view_single_page(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(5):
            user = User(name="John Doe")
            session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")
    assert response.status_code == 200

    # Showing active navigation link
    assert (
        '<a class="nav-link active" href="http://testserver/admin/user/list"'
        in response.text
    )

    # Next/Previous disabled
    assert response.text.count('<li class="page-item disabled">') == 2


async def test_list_view_with_relations(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(5):
            user = User(name="John Doe")
            user.addresses.append(Address())
            user.profile = Profile()
            session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")

    assert response.status_code == 200

    # Show values of relationships
    assert (
        '<a href="http://testserver/admin/address/details/1">(<bdi>Address 1</bdi>)</a>'
        in response.text
    )
    assert (
        '<a href="http://testserver/admin/profile/details/1"><bdi>Profile 1</bdi></a>'
        in response.text
    )


async def test_list_view_with_formatted_relations(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(5):
            user = User(name="John Doe")
            user.addresses_formattable.append(AddressFormattable())
            user.profile_formattable = ProfileFormattable()
            session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")

    assert response.status_code == 200

    # Show values of relationships
    assert "(<bdi>Formatted Address 1</bdi>)" in response.text
    assert "<td><bdi>Formatted Profile 1</bdi></td>" in response.text


async def test_list_page_with_non_link_related_fields(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(5):
            user = User(name="John Doe")
            user.addresses.append(Address())
            user.addresses_formattable.append(AddressFormattable())
            user.profile = Profile()
            user.profile_formattable = ProfileFormattable()
            session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")

    assert response.status_code == 200
    assert (
        '<a href="http://testserver/admin/address/details/1">(<bdi>Address 1</bdi>)</a>'
        in response.text
    )
    assert (
        '<a href="http://testserver/admin/profile/details/1"><bdi>Profile 1</bdi></a>'
        in response.text
    )
    assert "(<bdi>Formatted Address 1</bdi>)</a>" not in response.text
    assert "<bdi>Formatted Profile 1</bdi></a>" not in response.text


async def test_list_view_multi_page(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(45):
            user = User(name="John Doe")
            session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")
    assert response.status_code == 200

    # Previous disabled
    assert response.text.count('<li class="page-item disabled">') == 1
    assert response.text.count('<li class="page-item ">') == 5

    response = await client.get("/admin/user/list?page=3")
    assert response.status_code == 200
    assert response.text.count('<li class="page-item ">') == 6

    response = await client.get("/admin/user/list?page=5")
    assert response.status_code == 200

    # Next disabled
    assert response.text.count('<li class="page-item disabled">') == 1
    assert response.text.count('<li class="page-item ">') == 5


async def test_list_page_permission_actions(client: AsyncClient) -> None:
    async with session_maker() as session:
        for _ in range(10):
            user = User(name="John Doe")
            session.add(user)
            await session.flush()

            address = Address(user_id=user.id)
            session.add(address)

        await session.commit()

    response = await client.get("/admin/user/list")

    assert response.status_code == 200
    assert response.text.count('<i class="fa-solid fa-eye"></i>') == 10
    assert response.text.count('<i class="fa-solid fa-trash"></i>') == 10

    response = await client.get("/admin/address/list")

    assert response.status_code == 200
    assert response.text.count('<i class="fa-solid fa-eye"></i>') == 10
    assert response.text.count('<i class="fa-solid fa-pencil"></i>') == 0
    assert response.text.count('<i class="fa-solid fa-trash"></i>') == 10


async def test_unauthorized_detail_page(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/details/1")

    assert response.status_code == 403


async def test_not_found_detail_page(client: AsyncClient) -> None:
    response = await client.get("/admin/user/details/1")

    assert response.status_code == 404


async def test_detail_page(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Amin Alaee")
        session.add(user)
        await session.flush()

        for _ in range(2):
            address = Address(user_id=user.id)
            session.add(address)
            address_formattable = AddressFormattable(user_id=user.id)
            session.add(address_formattable)
        profile = Profile(user_id=user.id)
        session.add(profile)
        profile_formattable = ProfileFormattable(user=user)
        session.add(profile_formattable)
        await session.commit()

    response = await client.get("/admin/user/details/1")

    assert response.status_code == 200
    assert '<th class="w-1">Column</th>' in response.text
    assert '<th class="w-1">Value</th>' in response.text
    assert "<td>id</td>" in response.text
    assert "<td><bdi>1</bdi></td>" in response.text
    assert "<td>name</td>" in response.text
    assert "<td><bdi>Amin Alaee</bdi></td>" in response.text
    assert "<td>addresses</td>" in response.text
    assert (
        '<a href="http://testserver/admin/address/details/1">(<bdi>Address 1</bdi>)</a>'
        in response.text
    )
    assert "<td>profile</td>" in response.text
    assert (
        '<a href="http://testserver/admin/profile/details/1"><bdi>Profile 1</bdi></a>'
        in response.text
    )
    assert "<td>addresses_formattable</td>" in response.text
    assert "(<bdi>Formatted Address 1</bdi>)" in response.text
    assert "<td>profile_formattable</td>" in response.text
    assert "Formatted Profile 1" in response.text

    # Action Buttons
    assert response.text.count("http://testserver/admin/user/list") == 2
    assert response.text.count("Go Back") == 1

    # Delete modal
    assert response.text.count("Cancel") == 1
    assert response.text.count("Delete") == 2


async def test_detail_page_with_non_link_related_fields(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Amin Alaee")
        session.add(user)
        await session.flush()

        for _ in range(2):
            address = Address(user_id=user.id)
            session.add(address)
            address_formattable = AddressFormattable(user_id=user.id)
            session.add(address_formattable)
        profile = Profile(user_id=user.id)
        session.add(profile)
        profile_formattable = ProfileFormattable(user=user)
        session.add(profile_formattable)
        await session.commit()

    response = await client.get("/admin/user/details/1")

    assert response.status_code == 200
    # link fields
    assert (
        '<a href="http://testserver/admin/address/details/1">(<bdi>Address 1</bdi>)</a>'
        in response.text
    )
    assert (
        '<a href="http://testserver/admin/profile/details/1"><bdi>Profile 1</bdi></a>'
        in response.text
    )
    # non-link fields
    assert "(<bdi>Formatted Address 1</bdi>)</a>" not in response.text
    assert "<bdi>Formatted Profile 1</bdi></a>" not in response.text


async def test_column_labels(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Foo")
        session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")

    assert response.status_code == 200
    assert "Email" in response.text

    response = await client.get("/admin/user/details/1")

    assert response.status_code == 200
    assert "Email" in response.text


async def test_delete_endpoint_unauthorized_response(client: AsyncClient) -> None:
    response = await client.delete("/admin/movie/delete")

    assert response.status_code == 403


async def test_delete_endpoint_not_found_response(client: AsyncClient) -> None:
    response = await client.delete("/admin/user/delete?pks=1")

    assert response.status_code == 200
    assert "error=404%3A+Object+not+found" in response.text
    assert response.headers["HX-Redirect"] == response.text

    stmt = select(func.count(User.id))
    async with session_maker() as s:
        result = await s.execute(stmt)

    assert result.scalar_one() == 0


async def test_delete_endpoint(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Bar")
        session.add(user)
        await session.commit()

    stmt = select(func.count(User.id))

    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 1

    response = await client.delete("/admin/user/delete?pks=1")

    assert response.status_code == 200
    assert response.text == "http://testserver/admin/user/list"
    assert response.headers["HX-Redirect"] == response.text

    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 0


async def test_create_endpoint_unauthorized_response(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/create")

    assert response.status_code == 403


async def test_create_endpoint_get_form(client: AsyncClient) -> None:
    response = await client.get("/admin/user/create")

    assert response.status_code == 200
    assert (
        '<select class="form-control" id="addresses" multiple name="addresses">'
        in response.text
    )
    assert '<select class="form-control" id="profile" name="profile">' in response.text
    assert (
        '<input class="form-control" id="name" maxlength="16" name="name"'
        in response.text
    )
    assert (
        '<input class="form-control" id="email" name="email" type="text" value="">'
        in response.text
    )


async def test_create_endpoint_with_required_fields(client: AsyncClient) -> None:
    response = await client.get("/admin/product/create")

    assert response.status_code == 200
    assert (
        '<label class="form-label col-sm-2 col-form-label required-label" for="name" '
        'title="This is a required field">Name</label>' in response.text
    )
    assert (
        '<label class="form-label col-sm-2 col-form-label" for="price">Price</label>'
        in response.text
    )


async def test_create_endpoint_renders_column_defaults(client: AsyncClient) -> None:
    response = await client.get("/admin/with-defaults/create")

    assert response.status_code == 200
    assert (
        '<input class="form-control" id="name" name="name" type="text"'
        ' value="untitled">' in response.text
    )
    assert (
        '<input class="form-control" id="priority" name="priority" type="number"'
        ' value="5">' in response.text
    )
    assert (
        '<input checked class="form-check-input" id="is_active" name="is_active"'
        ' type="checkbox" value="y">' in response.text
    )


async def test_create_endpoint_post_unchecked_overrides_default(
    client: AsyncClient,
) -> None:
    data = {"name": "foo", "priority": "3"}
    response = await client.post(
        "/admin/with-defaults/create", data=data, follow_redirects=False
    )

    assert response.status_code == 302

    async with session_maker() as session:
        result = await session.execute(select(WithDefaults))
        row = result.scalars().one()
    assert row.is_active is False
    assert row.name == "foo"
    assert row.priority == 3


async def test_check_can_view_details(client: AsyncClient) -> None:
    async with session_maker() as session:
        session.add_all(
            [
                EachRowAction(
                    name="Cannot view details",
                    can_view_details=False,
                ),
                EachRowAction(
                    name="Cannot edit",
                    can_edit=False,
                ),
                EachRowAction(
                    name="Cannot delete",
                    can_delete=False,
                ),
            ]
        )
        await session.commit()

    stmt = select(func.count(EachRowAction.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 3

    response = await client.get("admin/each-row-action/list")

    assert 'href="http://testserver/admin/each-row-action/create"' in response.text

    assert 'href="http://testserver/admin/each-row-action/edit/1"' in response.text
    assert (
        'data-url="http://testserver/admin/each-row-action/delete?pks=1"'
        in response.text
    )

    assert 'href="http://testserver/admin/each-row-action/details/2"' in response.text
    assert (
        'data-url="http://testserver/admin/each-row-action/delete?pks=2"'
        in response.text
    )

    assert 'href="http://testserver/admin/each-row-action/details/3"' in response.text
    assert 'href="http://testserver/admin/each-row-action/edit/3"' in response.text

    assert response.status_code == 200

    response = await client.get("admin/each-row-action/details/1")
    assert response.status_code == 403

    response = await client.get("admin/each-row-action/edit/2")
    assert response.status_code == 403

    response = await client.delete("admin/each-row-action/delete?pks=3")
    assert response.status_code == 403

    with pytest.raises(ValueError, match='pks not found in request.query_params ""'):
        await client.delete("admin/each-row-action/delete")


async def test_check_can_create(client: AsyncClient) -> None:
    class ActionAdmin(ModelView, model=Action):
        async def check_can_create(self, request: Request) -> bool:
            return False

    admin.add_view(ActionAdmin)

    response = await client.get("admin/action/list")

    assert 'href="http://testserver/admin/action/create"' not in response.text

    response = await client.post("/admin/action/create", data={})
    assert response.status_code == 403

    response = await client.get("/admin/action/create")
    assert response.status_code == 403


@pytest.mark.anyio
async def test_update_endpoint_with_checkbox_widget(client: AsyncClient) -> None:
    async with session_maker() as session:
        session.add_all(
            [
                Product(
                    id=1,
                    name="RAM",
                    price=99_999,
                    is_sold=False,
                ),
                Product(
                    id=2,
                    name="RAM second",
                    price=12421,
                    is_sold=True,
                ),
            ]
        )
        await session.commit()

    stmt = select(func.count(Product.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 2

    response = await client.get("/admin/product/edit/1")

    assert response.status_code == 200

    assert '<div class="form-switch d-flex align-items-center h-100">' in response.text
    assert f'id="{Product.is_sold.key}"' in response.text
    assert f'name="{Product.is_sold.key}"' in response.text
    assert 'type="checkbox"' in response.text
    assert "checked" not in response.text

    response = await client.get("/admin/product/edit/2")

    assert response.status_code == 200

    assert '<div class="form-switch d-flex align-items-center h-100">' in response.text
    assert f'id="{Product.is_sold.key}"' in response.text
    assert f'name="{Product.is_sold.key}"' in response.text
    assert 'type="checkbox"' in response.text
    assert "checked" in response.text


async def test_create_endpoint_post_form(client: AsyncClient) -> None:
    data = {"date_of_birth": "Wrong Date Format"}
    response = await client.post("/admin/user/create", data=data)

    assert response.status_code == 400
    assert (
        '<div class="invalid-feedback">Not a valid date value.</div>' in response.text
    )

    data = {"name": "SQLAlchemy", "email": "amin"}
    response = await client.post("/admin/user/create", data=data)

    stmt = select(func.count(User.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 1

    stmt = (
        select(User)
        .limit(1)
        .options(selectinload(User.addresses))
        .options(selectinload(User.profile))
    )
    async with session_maker() as s:
        result = await s.execute(stmt)
    user = result.scalar_one()
    assert user.name == "SQLAlchemy"
    assert user.email == "amin"
    assert user.addresses == []
    assert user.profile is None

    data = {"user": user.id}
    response = await client.post("/admin/address/create", data=data)

    stmt = select(func.count(Address.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 1

    stmt = select(Address).limit(1).options(selectinload(Address.user))
    async with session_maker() as s:
        result = await s.execute(stmt)
    address = result.scalar_one()
    assert address.user.id == user.id
    assert address.user_id == user.id

    data = {"user": user.id}
    response = await client.post("/admin/profile/create", data=data)

    stmt = select(func.count(Profile.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 1

    stmt = select(Profile).limit(1).options(selectinload(Profile.user))
    async with session_maker() as s:
        result = await s.execute(stmt)
    profile = result.scalar_one()
    assert profile.user.id == user.id

    data = {
        "name": "SQLAdmin",
        "addresses": [address.id],
        "profile": profile.id,
    }
    response = await client.post("/admin/user/create", data=data)

    stmt = select(func.count(User.id))
    async with session_maker() as s:
        result = await s.execute(stmt)
    assert result.scalar_one() == 2

    stmt = (
        select(User)
        .offset(1)
        .limit(1)
        .options(selectinload(User.addresses))
        .options(selectinload(User.profile))
    )
    async with session_maker() as s:
        result = await s.execute(stmt)
    user = result.scalar_one()
    assert user.name == "SQLAdmin"
    assert user.addresses[0].id == address.id
    assert user.profile.id == profile.id

    data = {"name": "SQLAlchemy", "email": "amin"}
    response = await client.post("/admin/user/create", data=data)
    assert response.status_code == 400
    assert "alert alert-danger" in response.text


async def test_list_view_page_size_options(client: AsyncClient) -> None:
    response = await client.get("/admin/user/list")

    assert response.status_code == 200
    assert "http://testserver/admin/user/list?pageSize=10" in response.text
    assert "http://testserver/admin/user/list?pageSize=25" in response.text
    assert "http://testserver/admin/user/list?pageSize=50" in response.text
    assert "http://testserver/admin/user/list?pageSize=100" in response.text


async def test_is_accessible_method(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/list")

    assert response.status_code == 403


async def test_is_visible_method(client: AsyncClient) -> None:
    response = await client.get("/admin/")

    assert response.status_code == 200
    assert '<span class="nav-link-title">Users</span>' in response.text
    assert '<span class="nav-link-title">Addresses</span>' in response.text
    assert "Movie" not in response.text


async def test_edit_endpoint_unauthorized_response(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/edit/1")

    assert response.status_code == 403


async def test_not_found_edit_page(client: AsyncClient) -> None:
    response = await client.get("/admin/user/edit/1")

    assert response.status_code == 404


async def test_update_get_page(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Joe", meta_data={"A": "B"})
        session.add(user)
        await session.flush()

        address = Address(user=user)
        session.add(address)
        profile = Profile(user=user)
        session.add(profile)
        await session.commit()

    response = await client.get("/admin/user/edit/1")

    assert response.status_code == 200
    assert (
        '<select class="form-control" id="addresses" multiple name="addresses">'
        in response.text
    )
    assert '<option selected value="1">Address 1</option>' in response.text
    assert '<select class="form-control" id="profile" name="profile">' in response.text
    assert '<option selected value="1">Profile 1</option>' in response.text
    assert (
        'id="name" maxlength="16" name="name" type="text" value="Joe">' in response.text
    )

    response = await client.get("/admin/address/edit/1")

    assert '<select class="form-control" id="user" name="user">' in response.text
    assert '<option value="__None"></option>' in response.text
    assert '<option selected value="1">User 1</option>' in response.text

    response = await client.get("/admin/profile/edit/1")

    assert '<select class="form-control" id="user" name="user">' in response.text
    assert '<option value="__None"></option>' in response.text
    assert '<option selected value="1">User 1</option>' in response.text


async def test_form_field_order_follows_configured_rules(
    client: AsyncClient,
) -> None:
    response = await client.get("/admin/user/create")

    assert response.status_code == 200
    expected_create = [
        "name",
        "email",
        "addresses",
        "profile",
        "date_of_birth",
        "status",
    ]
    field_ids = _rendered_form_field_ids(response.text)
    ids = [name for name in field_ids if name in expected_create]
    assert ids == expected_create
    assert "meta_data" not in field_ids

    async with session_maker() as session:
        user = User(name="Joe")
        session.add(user)
        await session.flush()
        user_id = user.id
        await session.commit()

    response = await client.get(f"/admin/user/edit/{user_id}")

    assert response.status_code == 200
    expected_edit = [
        "name",
        "email",
        "addresses",
        "profile",
        "date_of_birth",
    ]
    field_ids = _rendered_form_field_ids(response.text)
    ids = [name for name in field_ids if name in expected_edit]
    assert ids == expected_edit
    assert "meta_data" not in field_ids
    assert "status" not in field_ids


async def test_update_submit_form(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Joe")
        session.add(user)
        await session.flush()

        address = Address(user=user)
        session.add(address)
        address_2 = Address(id=2)
        session.add(address_2)
        profile = Profile(user=user)
        session.add(profile)
        await session.commit()

    data = {"name": "Jack", "email": "amin"}
    response = await client.post("/admin/user/edit/1", data=data)

    stmt = (
        select(User)
        .limit(1)
        .options(selectinload(User.addresses))
        .options(selectinload(User.profile))
    )
    async with session_maker() as s:
        result = await s.execute(stmt)
    user = result.scalar_one()
    assert user.name == "Jack"
    assert user.addresses == []
    assert user.profile is None
    assert user.email == "amin"

    data = {"name": "Jack", "addresses": "1", "profile": "1"}
    response = await client.post("/admin/user/edit/1", data=data)

    stmt = select(Address).filter(Address.id == 1).limit(1)
    async with session_maker() as s:
        result = await s.execute(stmt)
    address = result.scalar_one()
    assert address.user_id == 1

    stmt = select(Profile).limit(1)
    async with session_maker() as s:
        result = await s.execute(stmt)
    profile = result.scalar_one()
    assert profile.user_id == 1

    data = {"name": "Jack" * 10}
    response = await client.post("/admin/user/edit/1", data=data)

    assert response.status_code == 400

    data = {"user": user.id}
    response = await client.post("/admin/address/edit/1", data=data)

    stmt = select(Address).filter(Address.id == 1).limit(1)
    async with session_maker() as s:
        result = await s.execute(stmt)
    address = result.scalar_one()
    assert address.user_id == 1

    data = {"name": "Jack", "email": "", "save": "Save as new"}
    response = await client.post("/admin/user/edit/1", data=data, follow_redirects=True)
    assert response.url == "http://testserver/admin/user/edit/2"

    data = {"name": "Jack", "email": "amin"}
    await client.post("/admin/user/edit/1", data=data)
    response = await client.post("/admin/user/edit/2", data=data)
    assert response.status_code == 400
    assert "alert alert-danger" in response.text

    data = {"name": "Jack", "addresses": ["1", "2"], "profile": "1"}
    response = await client.post("/admin/user/edit/1", data=data)

    stmt = select(Address).limit(1)
    async with session_maker() as s:
        result = await s.execute(stmt)
    for address in result:
        assert address[0].user_id == 1


async def test_update_wtforms_reserved_filed_names(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Joe")
        session.add(user)
        await session.flush()

        profile = Profile(user=user)
        session.add(profile)
        await session.commit()

    data = {"data": "new_data"}
    response = await client.post("/admin/profile/edit/1", data=data)

    assert response.status_code == 302

    stmt = select(Profile).limit(1)
    async with session_maker() as s:
        result = await s.execute(stmt)
    profile = result.scalar_one()
    assert profile.data == "new_data"


async def test_searchable_list(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Ross")
        session.add(user)
        user = User(name="Boss")
        session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list")
    assert "Search: name" in response.text
    assert 'data-search-auto-submit="true"' in response.text
    assert "/admin/user/details/1" in response.text

    response = await client.get("/admin/address/list")
    assert 'data-search-auto-submit="false"' in response.text

    response = await client.get("/admin/user/list?search=ro")
    assert "/admin/user/details/1" in response.text

    response = await client.get("/admin/user/list?search=rose")
    assert "/admin/user/details/1" not in response.text


async def test_sortable_list(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Lisa")
        session.add(user)
        await session.commit()

    response = await client.get("/admin/user/list?sortBy=id&sort=asc")

    assert "http://testserver/admin/user/list?sortBy=id&amp;sort=desc" in response.text

    response = await client.get("/admin/user/list?sortBy=id&sort=desc")

    assert "http://testserver/admin/user/list?sortBy=id&amp;sort=asc" in response.text


async def test_export_csv(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Daniel", status="ACTIVE")
        session.add(user)
        await session.commit()

    response = await client.get("/admin/user/export/csv")
    assert response.text == "name,status\r\nDaniel,ACTIVE\r\n"


async def test_export_csv_row_count(client: AsyncClient) -> None:
    def row_count(resp) -> int:
        return resp.text.count("\r\n") - 1

    async with session_maker() as session:
        for _ in range(20):
            user = User(name="Raymond")
            session.add(user)
            await session.flush()

            address = Address(user_id=user.id)
            session.add(address)

        await session.commit()

    response = await client.get("/admin/user/export/csv")
    assert row_count(response) == 20

    response = await client.get("/admin/address/export/csv")
    assert row_count(response) == 3


async def test_export_csv_utf8(client: AsyncClient) -> None:
    async with session_maker() as session:
        user_1 = User(name="Daniel", status="ACTIVE")
        user_2 = User(name="دانيال", status="ACTIVE")
        user_3 = User(name="積極的", status="ACTIVE")
        user_4 = User(name="Даниэль", status="ACTIVE")
        session.add(user_1)
        session.add(user_2)
        session.add(user_3)
        session.add(user_4)
        await session.commit()

    response = await client.get("/admin/user/export/csv")
    assert response.text == (
        "name,status\r\nDaniel,ACTIVE\r\nدانيال,ACTIVE\r\n"
        "積極的,ACTIVE\r\nДаниэль,ACTIVE\r\n"
    )


async def test_export_json(client: AsyncClient) -> None:
    async with session_maker() as session:
        user = User(name="Daniel", status="ACTIVE")
        session.add(user)
        await session.commit()

    response = await client.get("/admin/user/export/json")
    assert response.text == '[{"name": "Daniel", "status": "ACTIVE"}]'


async def test_export_json_utf8(client: AsyncClient) -> None:
    async with session_maker() as session:
        user_1 = User(name="Daniel", status="ACTIVE")
        user_2 = User(name="دانيال", status="ACTIVE")
        user_3 = User(name="積極的", status="ACTIVE")
        user_4 = User(name="Даниэль", status="ACTIVE")
        session.add(user_1)
        session.add(user_2)
        session.add(user_3)
        session.add(user_4)
        await session.commit()

    response = await client.get("/admin/user/export/json")
    assert response.text == (
        '[{"name": "Daniel", "status": "ACTIVE"},'
        '{"name": "دانيال", "status": "ACTIVE"},'
        '{"name": "積極的", "status": "ACTIVE"},'
        '{"name": "Даниэль", "status": "ACTIVE"}]'
    )


async def _statements_during(func: Callable[[], Awaitable[object]]) -> list[str]:
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        await func()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    return statements


async def _add_addresses(count: int) -> None:
    async with session_maker() as session:
        for _ in range(count):
            user = User(name="John Doe", profile=Profile())
            session.add(user)
            await session.flush()
            session.add(Address(user_id=user.id))
        await session.commit()


async def test_dotted_list_column_is_loaded_with_the_rows(client: AsyncClient) -> None:
    # AddressAdmin lists "user.profile.id": the profiles must be loaded with
    # the page, not once per row.
    async def list_page() -> None:
        (await client.get("/admin/address/list")).raise_for_status()

    async def export_csv() -> None:
        (await client.get("/admin/address/export/csv")).raise_for_status()

    await _add_addresses(1)
    response = await client.get("/admin/address/export/csv")
    assert response.text == "id,user_id,user,user.profile.id\r\n1,1,User 1,1\r\n"
    list_statements = len(await _statements_during(list_page))
    export_statements = len(await _statements_during(export_csv))

    await _add_addresses(2)
    assert len(await _statements_during(list_page)) == list_statements
    assert len(await _statements_during(export_csv)) == export_statements


async def test_dotted_export_column_is_loaded_with_the_rows() -> None:
    # column_export_list, not column_list, decides what the export loads
    class AddressExportAdmin(ModelView, model=Address):
        column_list = ["id"]
        column_export_list = ["id", "user.profile.id"]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AddressExportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:

        async def export_csv() -> None:
            (await client.get("/admin/address/export/csv")).raise_for_status()

        await _add_addresses(1)
        response = await client.get("/admin/address/export/csv")
        assert response.text == "id,user.profile.id\r\n1,1\r\n"
        statements = len(await _statements_during(export_csv))

        await _add_addresses(2)
        assert len(await _statements_during(export_csv)) == statements


async def test_export_bad_type_is_404(client: AsyncClient) -> None:
    response = await client.get("/admin/user/export/bad_type")
    assert response.status_code == 404


async def test_export_permission_csv(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/export/csv")
    assert response.status_code == 403


async def test_export_permission_json(client: AsyncClient) -> None:
    response = await client.get("/admin/movie/export/json")
    assert response.status_code == 403


async def test_import_csv_file(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nUSER_1,ACTIVE\r\nUSER_2,DEACTIVE\r\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")

    events = _parse_ndjson_events(response.text)
    assert events[0]["type"] == "progress"
    assert events[-1]["type"] == "result"
    assert events[-1]["ok"] is True
    assert events[-1]["imported"] == 2

    async with session_maker() as s:
        result = await s.execute(select(User).order_by(User.id))
        users = list(result.scalars())
    assert users[0].name == "USER_1"
    assert users[0].id == 1
    assert users[0].status == Status.ACTIVE
    assert users[1].name == "USER_2"
    assert users[1].id == 2
    assert users[1].status == Status.DEACTIVE


@pytest.mark.parametrize("relationship_name", ["profile", "addresses"])
async def test_import_csv_reports_invalid_relationship_value(
    relationship_name: str,
) -> None:
    class RelationshipImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = ["name", relationship_name]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(RelationshipImportAdmin)
    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            files={
                "csvfile": (
                    "user.csv",
                    f"name,{relationship_name}\r\nUSER_1,missing\r\n".encode(),
                    "text/csv",
                )
            },
        )

    assert response.status_code == 200
    result = _parse_ndjson_events(response.text)[-1]
    assert result["type"] == "result"
    assert result["ok"] is False
    assert result["aborted"] is True
    assert result["missed_rows"][0]["errors"] == {
        relationship_name: ["Not a valid choice"]
    }

    async with session_maker() as session:
        assert (
            await session.execute(select(User).where(User.name == "USER_1"))
        ).scalar_one_or_none() is None


@pytest.mark.parametrize("relationship_name", ["profile", "addresses"])
async def test_import_csv_accepts_valid_relationship_value(
    relationship_name: str,
) -> None:
    """A resolvable relationship value must import and be associated.

    The companion to the test above: rejecting bad values is only half the
    contract. Accepting good ones exercises the round trip through
    ``build_import_form_row`` -- a to-many selection is re-emitted as repeated
    form values, and ``str()``-ing the list instead would fail the second
    validation pass with "Not a valid choice" even though the value is valid.
    """

    class RelationshipImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = ["name", relationship_name]

    async with session_maker() as session:
        session.add(Profile(id=1) if relationship_name == "profile" else Address(id=1))
        await session.commit()

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(RelationshipImportAdmin)
    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            files={
                "csvfile": (
                    "user.csv",
                    f"name,{relationship_name}\r\nUSER_1,1\r\n".encode(),
                    "text/csv",
                )
            },
        )

    assert response.status_code == 200
    result = _parse_ndjson_events(response.text)[-1]
    assert result["type"] == "result"
    assert result["ok"] is True, result["missed_rows"]

    async with session_maker() as session:
        user = (
            await session.execute(
                select(User)
                .where(User.name == "USER_1")
                .options(selectinload(getattr(User, relationship_name)))
            )
        ).scalar_one()
        related = getattr(user, relationship_name)
        related_ids = (
            [related.id] if relationship_name == "profile" else [a.id for a in related]
        )
        # Validation accepting the value and insert_model persisting the
        # association are separate steps; assert the second one.
        assert related_ids == [1]


async def test_import_csv_button(client: AsyncClient) -> None:
    response = await client.get("/admin/user/list")
    assert response.status_code == 200
    assert (
        '<input id="csvfile" name="csvfile" type="file" accept="text/csv"'
        ' class="import-csv-file-input" />'
    ) in response.text


async def test_import_csv_permission_check_can_import(client: AsyncClient) -> None:
    class UserSelectiveImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]

        async def check_can_import(self, request: Request) -> bool:
            return request.headers.get("x-allow-import") == "1"

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(UserSelectiveImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        denied_list = await local_client.get("/admin/user/list")
        allowed_list = await local_client.get(
            "/admin/user/list", headers={"x-allow-import": "1"}
        )
        denied_import = await local_client.post(
            "/admin/user/import",
            files={
                "csvfile": (
                    "user.csv",
                    b"name,status\r\nUSER_1,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )
        allowed_import = await local_client.post(
            "/admin/user/import",
            headers={"x-allow-import": "1"},
            files={
                "csvfile": (
                    "user.csv",
                    b"name,status\r\nUSER_1,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )

    assert denied_list.status_code == 200
    assert "Import CSV" not in denied_list.text
    assert allowed_list.status_code == 200
    assert "Import CSV" in allowed_list.text
    assert denied_import.status_code == 403
    assert allowed_import.status_code == 200


@pytest.mark.parametrize(
    "call_number, expected_text",
    [
        # Disconnect inside the validation loop, before the row is counted.
        (1, '"processed": 0'),
        # Disconnect after validation finished, before the persist phase starts.
        (2, '"phase": "validating", "processed": 1'),
        # Disconnect inside the persist loop.
        (3, "Import canceled. No rows were imported"),
    ],
)
async def test_import_csv_request_disconnect(
    monkeypatch, call_number, expected_text
) -> None:
    """
    If this test has failed, it means that somewhere the is_disconnected function is
    being called. You need to check the response of the new is_disconnected call in its
    proper order.
    """
    async with session_maker() as s:
        s.add_all(
            [
                User(id=1),
                User(id=2),
            ]
        )
        await s.commit()

    class AddressWithRelationshipImportAdmin(ModelView, model=Address):
        can_import = True
        column_import_list = [Address.id, Address.user]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AddressWithRelationshipImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        call_counter = 0

        async def is_disconnected(self) -> bool:
            nonlocal call_counter
            call_counter += 1
            return call_counter == call_number

        monkeypatch.setattr(Request, "is_disconnected", is_disconnected)

        response = await local_client.post(
            "/admin/address/import",
            files={
                "csvfile": (
                    "address.csv",
                    b"id,user\r\n1,1\r\n",
                    "text/csv",
                )
            },
        )

        assert expected_text in response.text
        # Disconnecting before the persist phase truncates the NDJSON stream, so no
        # result event is emitted at all; only the persist-loop case reports one.
        assert ('"type": "result"' in response.text) is (call_number == 3)


async def test_import_csv_on_import_row_error() -> None:
    class UserSelectiveImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]

        async def on_import_row(self, data: dict, model: Any, request: Request) -> None:
            raise ValueError("error!")

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(UserSelectiveImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            data={"continue_on_error": "no"},
            headers={"x-allow-import": "1"},
            files={
                "csvfile": (
                    "user.csv",
                    b"name,status\r\nUSER_1,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )

    assert response.status_code == 200
    assert "error!" in response.text


async def test_import_csv_bad_type_is_404(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/notfound/import",
        files={
            "csvfile": (
                "notfound.csv",
                b"id\r\n1\r\n2\r\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 404


async def test_import_csv_empty_payload_error(client: AsyncClient) -> None:
    response = await client.post("/admin/user/import")
    assert response.status_code == 400
    assert "Invalid file upload. Expected a CSV file." in response.text


async def test_import_csv_permission(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/movie/import",
        files={
            "csvfile": (
                "movie.csv",
                b"id\r\n1\r\n2\r\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 403


async def test_import_csv_invalid_extension(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.txt",
                b"name,status\r\nUSER_1,ACTIVE\r\n",
                "text/csv",
            )
        },
    )

    assert response.status_code == 400
    assert response.text == (
        "No CSV file uploaded or file does not have a .csv extension."
    )


async def test_import_csv_database_error(client: AsyncClient, monkeypatch) -> None:
    async def commit(self) -> None:
        raise Exception("Error!")

    monkeypatch.setattr(AsyncSession, "commit", commit)

    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nUSER_1,ACTIVE\r\n",
                "text/csv",
            )
        },
    )

    assert response.status_code == 200
    assert (
        "Import failed during database commit. No rows were imported (rolled back)"
        in response.text
    )


async def test_import_csv_parse_error(client: AsyncClient, monkeypatch) -> None:
    def mock_parse_csv(csv_content: bytes, columns: list[str], delimiter: str = ","):
        raise Exception("Error!")

    monkeypatch.setattr("sqladmin._import.parse_csv", mock_parse_csv)

    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nUSER_1,ACTIVE\r\n",
                "text/csv",
            )
        },
    )

    assert response.status_code == 400
    assert "Failed to parse CSV file." in response.text


async def test_import_csv_invalid_content_type(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nUSER_1,ACTIVE\r\n",
                "application/json",
            )
        },
    )

    assert response.status_code == 400
    assert response.text == "Invalid CSV file type."


async def test_import_csv_file_too_large(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"a" * (UserAdmin.max_import_file_size + 1),
                "text/csv",
            )
        },
    )

    assert response.status_code == 413
    assert response.text == "CSV file is too large."
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"\xff\xfe\xfd",
                "text/csv",
            )
        },
    )

    assert response.status_code == 400
    assert response.text == "CSV file must be UTF-8 encoded."


async def test_import_csv_continue_on_error_modes(client: AsyncClient) -> None:
    response_abort = await client.post(
        "/admin/user/import",
        data={"continue_on_error": "0"},
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nGOOD,ACTIVE\r\nBAD,NOT_A_STATUS\r\n",
                "text/csv",
            )
        },
    )
    events_abort = _parse_ndjson_events(response_abort.text)
    result_abort = events_abort[-1]

    assert response_abort.status_code == 200
    assert result_abort["type"] == "result"
    assert result_abort["ok"] is False
    assert result_abort["aborted"] is True
    assert result_abort["imported"] == 0
    assert result_abort["skipped"] == 1

    async with session_maker() as s:
        result = await s.execute(select(User))
        users_after_abort = list(result.scalars())
    assert len(users_after_abort) == 0

    response_continue = await client.post(
        "/admin/user/import",
        data={"continue_on_error": "1"},
        files={
            "csvfile": (
                "user.csv",
                b"name,status\r\nGOOD,ACTIVE\r\nBAD,NOT_A_STATUS\r\n",
                "text/csv",
            )
        },
    )
    events_continue = _parse_ndjson_events(response_continue.text)
    result_continue = events_continue[-1]

    assert response_continue.status_code == 200
    assert result_continue["type"] == "result"
    assert result_continue["ok"] is True
    assert result_continue["imported"] == 1
    assert result_continue["skipped"] == 1

    async with session_maker() as s:
        result = await s.execute(select(User))
        users_after_continue = list(result.scalars())
    assert len(users_after_continue) == 1
    assert users_after_continue[0].name == "GOOD"


async def test_import_csv_reports_line_after_multiline_cell(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/admin/user/import",
        data={"continue_on_error": "1"},
        files={
            "csvfile": (
                "user.csv",
                b'name,status\r\n"A\nB\r\nC",ACTIVE\r\n\r\nBAD,NOT_A_STATUS\r\n',
                "text/csv",
            )
        },
    )
    result = _parse_ndjson_events(response.text)[-1]

    assert result["skipped"] == 1
    assert [row["line"] for row in result["missed_rows"]] == [6]


async def test_import_csv_missed_rows_cap(client: AsyncClient) -> None:
    class UserImportCapAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]
        max_reported_missed_rows = 1

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(UserImportCapAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            data={"continue_on_error": "1"},
            files={
                "csvfile": (
                    "user.csv",
                    (
                        b"name,status\r\n"
                        b"OK,ACTIVE\r\n"
                        b"BAD1,NOT_A_STATUS\r\n"
                        b"BAD2,NOT_A_STATUS\r\n"
                    ),
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]

    assert response.status_code == 200
    assert result["type"] == "result"
    assert result["ok"] is True
    assert result["imported"] == 1
    assert result["skipped"] == 2
    assert len(result["missed_rows"]) == 1
    assert result["missed_rows_omitted_count"] == 1


async def test_import_csv_foreign_key_validation(client: AsyncClient) -> None:
    class AddressImportAdmin(ModelView, model=Address):
        can_import = True
        column_import_list = [Address.user_id]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AddressImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/address/import",
            data={"continue_on_error": "1"},
            files={
                "csvfile": (
                    "address.csv",
                    b"user_id\r\n999999\r\n",
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]

    assert response.status_code == 200
    assert result["type"] == "result"
    assert result["ok"] is True
    assert result["imported"] == 0
    assert result["skipped"] == 1
    assert len(result["missed_rows"]) == 1
    assert "user_id" in result["missed_rows"][0]["errors"]

    async with session_maker() as s:
        result = await s.execute(select(Address))
        addresses = list(result.scalars())
    assert len(addresses) == 0


async def test_import_csv_foreign_key_valid_value(client: AsyncClient) -> None:
    async with session_maker() as s:
        user = User(name="FK Owner", status=Status.ACTIVE)
        s.add(user)
        await s.commit()
        user_id = user.id

    class AddressImportAdmin(ModelView, model=Address):
        can_import = True
        column_import_list = [Address.user_id]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AddressImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/address/import",
            files={
                "csvfile": (
                    "address.csv",
                    f"user_id\r\n{user_id}\r\n".encode(),
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]

    assert response.status_code == 200
    assert result["imported"] == 1

    async with session_maker() as s:
        result = await s.execute(select(Address))
        address = result.scalar_one()
    assert address.user_id == user_id
    assert isinstance(address.user_id, int)


async def test_import_csv_foreign_key_invalid_type(client: AsyncClient) -> None:
    class AddressImportAdmin(ModelView, model=Address):
        can_import = True
        column_import_list = [Address.user_id]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AddressImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/address/import",
            data={"continue_on_error": "1"},
            files={
                "csvfile": (
                    "address.csv",
                    b"user_id\r\nnot-an-integer\r\n",
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]

    assert response.status_code == 200
    assert result["imported"] == 0
    assert "Invalid value" in result["missed_rows"][0]["errors"]["user_id"][0]


async def test_import_csv_missing_required_column_header(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"name\r\nAlice\r\n",
                "text/csv",
            )
        },
    )

    assert response.status_code == 400
    assert "missing required column" in response.text


async def test_import_csv_utf8_bom(client: AsyncClient) -> None:
    response = await client.post(
        "/admin/user/import",
        files={
            "csvfile": (
                "user.csv",
                b"\xef\xbb\xbfname,status\r\nBOM_USER,ACTIVE\r\n",
                "text/csv",
            )
        },
    )

    result = _parse_ndjson_events(response.text)[-1]
    assert response.status_code == 200
    assert result["imported"] == 1

    async with session_maker() as s:
        user = (
            await s.execute(select(User).where(User.name == "BOM_USER"))
        ).scalar_one()
    assert user.status == Status.ACTIVE


async def test_import_csv_max_rows_exceeded(client: AsyncClient) -> None:
    class LimitedImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]
        import_max_rows = 1

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(LimitedImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            files={
                "csvfile": (
                    "user.csv",
                    b"name,status\r\nONE,ACTIVE\r\nTWO,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )

    assert response.status_code == 400
    assert "maximum of 1 data row" in response.text


async def test_import_csv_export_round_trip(client: AsyncClient) -> None:
    async with session_maker() as s:
        s.add(User(name="RoundTrip", status=Status.ACTIVE))
        await s.commit()

    export_response = await client.get("/admin/user/export/csv")
    csv_bytes = export_response.text.encode("utf-8")

    async with session_maker() as s:
        for user in (await s.execute(select(User))).scalars():
            await s.delete(user)
        await s.commit()

    import_response = await client.post(
        "/admin/user/import",
        files={"csvfile": ("user.csv", csv_bytes, "text/csv")},
    )
    result = _parse_ndjson_events(import_response.text)[-1]

    assert import_response.status_code == 200
    assert result["imported"] == 1

    async with session_maker() as s:
        user = (
            await s.execute(select(User).where(User.name == "RoundTrip"))
        ).scalar_one()
    assert user.status == Status.ACTIVE


async def test_import_csv_boolean_export_round_trip(client: AsyncClient) -> None:
    async with session_maker() as s:
        s.add(
            Product(
                name="Unsold Item",
                price=100,
                is_sold=False,
            )
        )
        s.add(
            Product(
                name="Sold Item",
                price=200,
                is_sold=True,
            )
        )
        await s.commit()

    class ProductImportAdmin(ModelView, model=Product):
        can_import = True
        can_export = True
        column_import_list = [Product.name, Product.price, Product.is_sold]
        column_export_list = [Product.name, Product.price, Product.is_sold]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(ProductImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        export_response = await local_client.get("/admin/product/export/csv")
        csv_bytes = export_response.text.encode("utf-8")

        async with session_maker() as s:
            result = await s.execute(select(Product))
            for product in result.scalars():
                await s.delete(product)
            await s.commit()

        import_response = await local_client.post(
            "/admin/product/import",
            files={"csvfile": ("product.csv", csv_bytes, "text/csv")},
        )

    result = _parse_ndjson_events(import_response.text)[-1]

    assert import_response.status_code == 200
    assert result["imported"] == 2

    async with session_maker() as s:
        result = await s.execute(select(Product))
        products = {product.name: product for product in result.scalars()}

    assert products["Unsold Item"].is_sold is False
    assert products["Sold Item"].is_sold is True


async def test_import_csv_persist_continue_on_error_unique_violation(
    client: AsyncClient,
) -> None:
    class UserEmailImportAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.email, User.status]

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(UserEmailImportAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            data={"continue_on_error": "1"},
            files={
                "csvfile": (
                    "user.csv",
                    b"name,email,status\r\n"
                    b"First,first@example.com,ACTIVE\r\n"
                    b"Second,first@example.com,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]

    assert response.status_code == 200
    assert result["imported"] == 1
    assert result["skipped"] == 1
    assert "__all__" in result["missed_rows"][0]["errors"]

    async with session_maker() as s:
        users = list((await s.execute(select(User))).scalars())
    assert len(users) == 1
    assert users[0].name == "First"


async def test_import_csv_on_import_row_hook(client: AsyncClient) -> None:
    hook_calls: list[str] = []

    class TrackingUserAdmin(ModelView, model=User):
        can_import = True
        column_import_list = [User.name, User.status]

        async def on_import_row(
            self, data: dict, model: User, request: Request
        ) -> None:
            hook_calls.append(data["name"])
            data["name"] = f"{data['name']}_imported"

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(TrackingUserAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as local_client:
        response = await local_client.post(
            "/admin/user/import",
            files={
                "csvfile": (
                    "user.csv",
                    b"name,status\r\nHooked,ACTIVE\r\n",
                    "text/csv",
                )
            },
        )

    result = _parse_ndjson_events(response.text)[-1]
    assert response.status_code == 200
    assert result["imported"] == 1
    assert hook_calls == ["Hooked"]

    async with session_maker() as s:
        user = (
            await s.execute(select(User).where(User.name == "Hooked_imported"))
        ).scalar_one()
    assert user.status == Status.ACTIVE


async def test_hybrid_property_display_in_related_admin(client: AsyncClient) -> None:
    async with session_maker() as session:
        person = Person(name="Daniel")
        session.add(person)
        await session.flush()
        worker = Worker(person_id=person.id)
        session.add(worker)
        await session.commit()

    response = await client.get("/admin/person/details/1")
    assert response.status_code == 200
    assert "Hybrid" in response.text


async def test_hybrid_property_display_in_admin_list(client: AsyncClient) -> None:
    async with session_maker() as session:
        person = Person(name="Daniel")
        session.add(person)
        await session.flush()
        worker = Worker(person_id=person.id)
        session.add(worker)
        await session.commit()

    response = await client.get("/admin/worker/list")
    assert response.status_code == 200
    assert "Hybrid" in response.text


async def test_hybrid_property_sql_expression() -> None:
    async with session_maker() as session:
        person = Person(name="Daniel")
        session.add(person)
        await session.flush()
        session.add(Worker(person_id=person.id))
        await session.commit()

    async with session_maker() as session:
        result = await session.execute(select(Worker.person_name))
        value = result.scalar_one()

    # Class-level access goes through _person_name_expression, which appends
    # " inplace"; the instance getter appends "Hybrid" instead.
    assert value == "Daniel inplace"


async def test_model_hooks_receive_session() -> None:
    calls: list[tuple[str, Any, bool]] = []

    class SessionHookProductAdmin(ModelView, model=Product):
        async def on_model_change(
            self,
            data: dict,
            model: Any,
            is_created: bool,
            request: Request,
            session: AsyncSession | None = None,
        ) -> None:
            calls.append(("on_change", session, model in session))
            # Written through the hook session: committed with the main change.
            session.add(Movie())

        async def after_model_change(
            self, data: dict, model: Any, is_created: bool, request: Request
        ) -> None:
            calls.append(("after_change", None, is_created))

        async def on_model_delete(
            self, model: Any, request: Request, *, session: AsyncSession | None = None
        ) -> None:
            calls.append(("on_delete", session, model in session))
            session.add(Movie())

        async def after_model_delete(self, model: Any, request: Request) -> None:
            calls.append(("after_delete", None, True))

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(SessionHookProductAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as local_client:
        response = await local_client.post(
            "/admin/product/create",
            data={"name": "RAM", "price": "1", "is_sold": "y"},
        )
        assert response.status_code == 302

        response = await local_client.post(
            "/admin/product/edit/1",
            data={"name": "RAM edited", "price": "2", "is_sold": "y"},
        )
        assert response.status_code == 302

        response = await local_client.delete("/admin/product/delete?pks=1")
        assert response.status_code == 200

    assert [name for name, _, _ in calls] == [
        "on_change",
        "after_change",
        "on_change",
        "after_change",
        "on_delete",
        "after_delete",
    ]
    assert all(
        isinstance(s, AsyncSession) for name, s, _ in calls if name.startswith("on")
    )
    # On create the hook runs before ``session.add(obj)``, so the new object
    # is not in the session yet. On edit and delete the loaded object is.
    assert calls[0][2] is False
    assert calls[2][2] is True
    assert calls[4][2] is True

    async with session_maker() as s:
        assert (await s.execute(select(func.count(Movie.id)))).scalar_one() == 3
        assert (await s.execute(select(func.count(Product.id)))).scalar_one() == 0


async def test_after_model_hooks_receive_committed_session() -> None:
    calls: list[str] = []

    class AfterSessionProductAdmin(ModelView, model=Product):
        async def on_model_change(
            self, data: dict, model: Any, is_created: bool, request: Request
        ) -> None:
            calls.append("on_change")

        async def after_model_change(
            self,
            data: dict,
            model: Any,
            is_created: bool,
            request: Request,
            session: AsyncSession | None = None,
        ) -> None:
            assert isinstance(session, AsyncSession)
            calls.append("after_change")
            # The main change is already committed; this write needs its own.
            session.add(Movie())
            await session.commit()

        async def on_model_delete(self, model: Any, request: Request) -> None:
            calls.append("on_delete")

        async def after_model_delete(
            self, model: Any, request: Request, session: AsyncSession | None = None
        ) -> None:
            assert isinstance(session, AsyncSession)
            calls.append("after_delete")
            session.add(Movie())
            await session.commit()

    local_app = Starlette()
    local_admin = Admin(app=local_app, engine=engine)
    local_admin.add_view(AfterSessionProductAdmin)

    transport = ASGITransport(app=local_app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as local_client:
        response = await local_client.post(
            "/admin/product/create",
            data={"name": "RAM", "price": "1", "is_sold": "y"},
        )
        assert response.status_code == 302

        response = await local_client.delete("/admin/product/delete?pks=1")
        assert response.status_code == 200

    assert calls == ["on_change", "after_change", "on_delete", "after_delete"]
    async with session_maker() as s:
        assert (await s.execute(select(func.count(Movie.id)))).scalar_one() == 2


async def test_validation_error(client: AsyncClient):
    # Test creation with invalid data (field error)
    response = await client.post(
        "/admin/async-validation/create",
        data={"name": "invalid"},
    )

    assert response.status_code == 400, response.content
    assert b"This name is forbidden" in response.content

    # Nothing was saved
    async with session_maker() as session:
        rejected = (
            await session.execute(
                select(AsyncValidation).where(AsyncValidation.name == "invalid")
            )
        ).scalar_one_or_none()
    assert rejected is None

    # Test creation with valid data
    response = await client.post(
        "/admin/async-validation/create",
        data={"name": "valid"},
    )

    # Redirect after success
    assert response.status_code == 302, response.content

    # Test edit with field error
    async with session_maker() as session:
        obj = AsyncValidation(id=9999, name="original")
        session.add(obj)
        await session.commit()

    response = await client.post(
        "/admin/async-validation/edit/9999",
        data={"name": "invalid"},
    )

    assert response.status_code == 400, response.content
    assert b"This name is forbidden" in response.content

    # The row is unchanged
    async with session_maker() as session:
        unchanged = (
            await session.execute(
                select(AsyncValidation).where(AsyncValidation.id == 9999)
            )
        ).scalar_one()
    assert unchanged.name == "original"

    # Test edit with valid data
    response = await client.post(
        "/admin/async-validation/edit/9999",
        data={"name": "updated"},
    )

    assert response.status_code == 302, response.content


async def test_validation_error_form_level(client: AsyncClient) -> None:
    """Test that form-level validation errors are displayed on the page."""
    # Create a record to edit
    async with session_maker() as session:
        obj = AsyncValidation(id=9998, name="test")
        session.add(obj)
        await session.commit()

    # Test create with form-level error
    response = await client.post(
        "/admin/async-validation/create",
        data={"name": "formlevel"},
    )

    assert response.status_code == 400, response.content
    assert b"Cross-field check failed" in response.content

    # Test edit with form-level error
    response = await client.post(
        "/admin/async-validation/edit/9998",
        data={"name": "formlevel"},
    )

    assert response.status_code == 400, response.content
    assert b"Cross-field check failed" in response.content

    # Test create with bare form-level error
    response = await client.post(
        "/admin/async-validation/create",
        data={"name": "anything"},
    )

    assert response.status_code == 400, response.content
    assert b"Validation error" in response.content

    # Test create with bare form-level error
    response = await client.post(
        "/admin/async-validation/edit/9998",
        data={"name": "anything"},
    )

    assert response.status_code == 400, response.content
    assert b"Validation error" in response.content


MODEL_VALIDATION_CASES = [
    pytest.param(
        "mixed",
        [
            b'alert-preline" role="alert">Cross-field check failed<',
            b'<div class="invalid-feedback">This name is forbidden</div>',
        ],
        id="form-and-field",
    ),
    pytest.param(
        "invalid",
        [
            b"Please correct the errors below.",
            b'<div class="invalid-feedback">This name is forbidden</div>',
        ],
        id="field-only-summary",
    ),
    pytest.param(
        "datacol",
        [b'<div class="invalid-feedback">Data is invalid</div>'],
        id="reserved-column-name",
    ),
    pytest.param(
        "unknown",
        [b"nope: Unknown field message"],
        id="unknown-field-only",
    ),
    pytest.param(
        "multi",
        [b"First problem\nSecond problem"],
        id="multiple-form-errors",
    ),
]


@pytest.mark.parametrize("name, expected", MODEL_VALIDATION_CASES)
async def test_model_validation_error_cases(
    client: AsyncClient, name: str, expected: list[bytes]
) -> None:
    async with session_maker() as session:
        session.add(AsyncValidation(id=9997, name="original"))
        await session.commit()

    for url in ("/admin/async-validation/create", "/admin/async-validation/edit/9997"):
        response = await client.post(url, data={"name": name})

        assert response.status_code == 400, response.content
        for message in expected:
            assert message in response.content, (url, message)


async def test_model_validation_error_after_model_change(client: AsyncClient) -> None:
    """Raised after the commit: a programming error, and the row stays saved."""
    with pytest.raises(ImproperlyConfigured, match="Raised after commit"):
        await client.post("/admin/async-validation/create", data={"name": "after"})

    async with session_maker() as session:
        obj = (
            await session.execute(
                select(AsyncValidation).where(AsyncValidation.name == "after")
            )
        ).scalar_one_or_none()
    assert obj is not None
