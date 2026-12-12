from collections.abc import Generator

import pytest
from sqlalchemy import Column, ForeignKey, Integer, String, select
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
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


admin.add_view(OwnerAdmin)
admin.add_view(PetAdmin)
admin.add_view(PetAjaxAdmin)


@pytest.fixture(autouse=True)
def prepare_database() -> Generator[None, None, None]:
    Base.metadata.create_all(engine)
    with session_maker() as session:
        session.add_all(
            [
                Owner(id_=1, name="alice"),
                Owner(id_=2, name="bob"),
                Pet(id_=1, name="rex", owner_id_=1),
            ]
        )
        session.commit()
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app=app, base_url="http://testserver") as c:
        yield c


def _pet_owner_id(pet_id: int) -> int | None:
    with session_maker() as session:
        return session.scalar(select(Pet.owner_id_).where(Pet.id_ == pet_id))


def test_list_page_with_foreign_key_filter(client: TestClient) -> None:
    response = client.get("/admin/pet/list")

    assert response.status_code == 200
    assert "alice" in response.text
    assert "bob" in response.text


def test_create_sets_many_to_one_by_attribute_key(client: TestClient) -> None:
    client.post("/admin/pet/create", data={"name": "tom", "owner": "2"})

    with session_maker() as session:
        pet = session.scalars(select(Pet).where(Pet.name == "tom")).one()
        assert pet.owner_id_ == 2


def test_edit_updates_many_to_one_by_attribute_key(client: TestClient) -> None:
    client.post("/admin/pet/edit/1", data={"name": "rex", "owner": "2"})

    assert _pet_owner_id(1) == 2


@pytest.mark.anyio
async def test_ajax_edit_form_data_uses_fk_attribute_key() -> None:
    with session_maker() as session:
        pet = session.get(Pet, 1)
        data = await PetAjaxAdmin().get_form_data_for_edit(pet)

    assert data["owner"] is not None
    assert data["owner"].id_ == 1


def test_details_page(client: TestClient) -> None:
    response = client.get("/admin/pet/details/1")

    assert response.status_code == 200
    assert "rex" in response.text


def test_delete(client: TestClient) -> None:
    response = client.delete("/admin/pet/delete?pks=1")

    assert response.status_code == 200
    with session_maker() as session:
        assert session.get(Pet, 1) is None
