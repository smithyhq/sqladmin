from collections.abc import Generator
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Integer, String, select
from sqlalchemy.orm import declarative_base, foreign, relationship, sessionmaker
from starlette.applications import Starlette
from starlette.testclient import TestClient

from sqladmin import Admin, ModelView
from sqladmin.filters import ForeignKeyFilter
from tests.common import sync_engine as engine

Base = declarative_base()
session_maker = sessionmaker(bind=engine)

app = Starlette()
admin = Admin(app=app, engine=engine)


class Owner(Base):
    __tablename__ = "pk_attr_owners"

    id_ = Column("id", Integer, primary_key=True)
    name = Column(String(32))

    pets = relationship("Pet", back_populates="owner")

    def __str__(self) -> str:
        return f"Owner {self.name}"


class Pet(Base):
    __tablename__ = "pk_attr_pets"

    id_ = Column("id", Integer, primary_key=True)
    name = Column(String(32))
    owner_id_ = Column("owner_id", Integer, ForeignKey("pk_attr_owners.id"))

    owner = relationship("Owner", back_populates="pets")


class Tag(Base):
    """``owner_id`` is left unmapped, so the relationship's local column
    has no attribute on the model."""

    __tablename__ = "pk_attr_tags"
    __mapper_args__ = {"exclude_properties": ["owner_id"]}

    id_ = Column("id", Integer, primary_key=True)
    name = Column(String(32))
    owner_id = Column(Integer, ForeignKey("pk_attr_owners.id"))


Tag.owner = relationship(  # type: ignore[attr-defined]
    Owner,
    primaryjoin=foreign(Tag.__table__.c.owner_id) == Owner.id_,
    viewonly=True,
)


class OwnerAdmin(ModelView, model=Owner):
    column_list = [Owner.id_, Owner.name]


class PetAdmin(ModelView, model=Pet):
    column_list = [Pet.id_, Pet.name, Pet.owner]
    form_columns = [Pet.name, Pet.owner]
    column_filters = [ForeignKeyFilter(Pet.owner_id_, Owner.name)]


class PetAjaxAdmin(ModelView, model=Pet):
    identity = "pet-ajax"
    form_columns = [Pet.name, Pet.owner]
    form_ajax_refs = {"owner": {"fields": ("name",)}}


class TagAjaxAdmin(ModelView, model=Tag):
    form_columns = [Tag.name, "owner"]
    form_ajax_refs = {"owner": {"fields": ("name",)}}


admin.add_view(OwnerAdmin)
admin.add_view(PetAdmin)
admin.add_view(PetAjaxAdmin)


@pytest.fixture(autouse=True)
def ids() -> Generator[dict[str, Any], None, None]:
    # Let the database assign ids: explicit ids would not advance the
    # PostgreSQL sequence, and the create test would then collide with them.
    Base.metadata.create_all(engine)
    with session_maker() as session:
        alice = Owner(name="alice")
        bob = Owner(name="bob")
        rex = Pet(name="rex", owner=alice)
        session.add_all([alice, bob, rex])
        session.commit()
        ids = {"alice": alice.id_, "bob": bob.id_, "rex": rex.id_}
    yield ids
    Base.metadata.drop_all(engine)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app=app, base_url="http://testserver") as c:
        yield c


def test_list_page_with_foreign_key_filter(client: TestClient) -> None:
    response = client.get("/admin/pet/list")

    assert response.status_code == 200
    assert "alice" in response.text
    assert "bob" in response.text


def test_create_sets_many_to_one_by_attribute_key(
    client: TestClient, ids: dict[str, Any]
) -> None:
    response = client.post(
        "/admin/pet/create",
        data={"name": "tom", "owner": str(ids["bob"])},
        follow_redirects=False,
    )

    assert response.status_code == 302
    with session_maker() as session:
        pet = session.scalars(select(Pet).where(Pet.name == "tom")).one()
        assert pet.owner_id_ == ids["bob"]


def test_edit_updates_many_to_one_by_attribute_key(
    client: TestClient, ids: dict[str, Any]
) -> None:
    response = client.post(
        f"/admin/pet/edit/{ids['rex']}",
        data={"name": "rex", "owner": str(ids["bob"])},
        follow_redirects=False,
    )

    assert response.status_code == 302
    with session_maker() as session:
        assert session.get(Pet, ids["rex"]).owner_id_ == ids["bob"]


@pytest.mark.anyio
async def test_ajax_edit_form_data_uses_fk_attribute_key(ids: dict[str, Any]) -> None:
    with session_maker() as session:
        pet = session.get(Pet, ids["rex"])
        data = await PetAjaxAdmin().get_form_data_for_edit(pet)

    assert data["owner"] is not None
    assert data["owner"].id_ == ids["alice"]


@pytest.mark.anyio
async def test_ajax_edit_form_data_unmapped_fk_column_is_empty(
    ids: dict[str, Any],
) -> None:
    model_view = TagAjaxAdmin()
    model_view.session_maker = session_maker
    with session_maker() as session:
        tag = Tag(name="t")
        session.add(tag)
        session.commit()
        data = await model_view.get_form_data_for_edit(tag)

    assert data["owner"] is None


def test_details_page_title_uses_attribute_name(
    client: TestClient, ids: dict[str, Any]
) -> None:
    response = client.get(f"/admin/pet/details/{ids['rex']}")

    assert response.status_code == 200
    assert f"Id_: {ids['rex']}" in response.text
    assert "rex" in response.text


def test_delete(client: TestClient, ids: dict[str, Any]) -> None:
    response = client.delete(f"/admin/pet/delete?pks={ids['rex']}")

    assert response.status_code == 200
    with session_maker() as session:
        assert session.get(Pet, ids["rex"]) is None
