from collections.abc import Generator

import pytest
from sqlalchemy import Column, ForeignKey, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from sqladmin import Admin, BaseView, ModelView, expose
from sqladmin.authentication import AuthenticationBackend
from tests.common import sync_engine as engine

Base = declarative_base()


class Customer(Base):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True)
    name = Column(String(32))


class Supplier(Base):
    __tablename__ = "suppliers"

    id = Column(Integer, primary_key=True)
    name = Column(String(32))


class CustomerAdmin(ModelView, model=Customer):
    column_list = [Customer.id, Customer.name]


class SupplierAdmin(ModelView, model=Supplier):
    column_list = [Supplier.id, Supplier.name]


@pytest.fixture(autouse=True)
def prepare_database() -> Generator[None, None, None]:
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def app() -> Starlette:
    app = Starlette()

    first = Admin(app=app, engine=engine, base_url="/first")
    first.add_view(CustomerAdmin)

    second = Admin(app=app, engine=engine, base_url="/second", name="second")
    second.add_view(SupplierAdmin)

    async def outside(request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(request.url_for("admin:index")))

    app.add_route("/outside", outside)
    return app


def test_second_admin_links_point_to_its_own_base_url(app: Starlette) -> None:
    with TestClient(app) as client:
        response = client.get("/second/")

    assert response.status_code == 200
    assert 'href="http://testserver/second/supplier/list"' in response.text
    assert "http://testserver/second/statics/" in response.text
    assert "/first/" not in response.text


def test_second_admin_redirects_stay_on_its_own_base_url(app: Starlette) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/second/supplier/create",
            data={"name": "ACME", "save": "Save"},
            follow_redirects=False,
        )

    assert response.status_code == 302
    assert response.headers["location"] == "http://testserver/second/supplier/list"


def test_first_admin_is_unaffected(app: Starlette) -> None:
    with TestClient(app) as client:
        response = client.get("/first/")
        outside = client.get("/outside")

    assert response.status_code == 200
    assert 'href="http://testserver/first/customer/list"' in response.text
    assert "/second/" not in response.text
    assert outside.text == "http://testserver/first/"


def test_second_admin_name_is_the_mount_name(app: Starlette) -> None:
    with TestClient(app) as client:
        response = client.get("/second/")

    assert response.status_code == 200
    mounts = {getattr(route, "name", None) for route in app.routes}
    assert {"admin", "second"} <= mounts


def test_duplicate_admin_name_fails_loudly(app: Starlette) -> None:
    with pytest.raises(ValueError, match="admin"):
        Admin(app=app, engine=engine, base_url="/third")


class _DenyAll(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        return False

    async def logout(self, request: Request) -> bool:
        return True

    async def authenticate(self, request: Request) -> bool:
        return False


def test_second_admin_unauthenticated_redirects_to_its_login() -> None:
    app = Starlette()
    Admin(app=app, engine=engine, base_url="/first")
    Admin(
        app=app,
        engine=engine,
        base_url="/second",
        name="second",
        authentication_backend=_DenyAll(secret_key="x"),
    )

    with TestClient(app) as client:
        response = client.get("/second/", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "http://testserver/second/login"


class LinkView(BaseView):
    name = "Link"

    @expose("/link", identity="link")
    async def link(self, request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(request.url_for("admin:index")))


def test_custom_view_in_second_admin_can_link_to_first_admin() -> None:
    app = Starlette()
    Admin(app=app, engine=engine, base_url="/first")
    second = Admin(app=app, engine=engine, base_url="/second", name="second")
    second.add_view(LinkView)

    with TestClient(app) as client:
        response = client.get("/second/link")

    assert response.status_code == 200
    assert response.text == "http://testserver/first/"


def test_single_admin_with_unrelated_route_named_admin() -> None:
    app = Starlette()

    async def home(request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(request.url_for("admin:index")))

    app.add_route("/home", home, name="admin")
    Admin(app=app, engine=engine)

    with TestClient(app) as client:
        response = client.get("/home")
        index = client.get("/admin/")

    assert response.status_code == 200
    assert response.text == "http://testserver/admin/"
    assert index.status_code == 200


def test_fastapi_app_with_two_admins() -> None:
    fastapi = pytest.importorskip("fastapi")
    app = fastapi.FastAPI()

    @app.get("/home")
    def admin() -> str:
        return "home"

    Admin(app=app, engine=engine, base_url="/admin")
    second = Admin(app=app, engine=engine, base_url="/second", name="second")
    second.add_view(SupplierAdmin)

    with TestClient(app) as client:
        response = client.get("/second/")
        first = client.get("/admin/")

    assert response.status_code == 200
    assert 'href="http://testserver/second/supplier/list"' in response.text
    assert first.status_code == 200


def test_same_view_in_two_admins_uses_each_admins_engine(tmp_path) -> None:
    first_engine = create_engine(f"sqlite:///{tmp_path / 'first.db'}")
    second_engine = create_engine(f"sqlite:///{tmp_path / 'second.db'}")
    Base.metadata.create_all(first_engine)
    Base.metadata.create_all(second_engine)

    app = Starlette()
    first = Admin(app=app, engine=first_engine, base_url="/first")
    first.add_view(CustomerAdmin)
    second = Admin(app=app, engine=second_engine, base_url="/second", name="second")
    second.add_view(CustomerAdmin)

    with TestClient(app) as client:
        client.post("/first/customer/create", data={"name": "Only in first"})
        first_list = client.get("/first/customer/list")
        second_list = client.get("/second/customer/list")

    assert "Only in first" in first_list.text
    assert "Only in first" not in second_list.text

    first_view, second_view = first.views[0], second.views[0]
    assert first_view.session_maker.kw["bind"] is first_engine
    assert second_view.session_maker.kw["bind"] is second_engine
    assert first_view.ajax_lookup_url.startswith("/first/")
    assert second_view.ajax_lookup_url.startswith("/second/")
    # As before, the class itself holds the settings of the last Admin.
    assert CustomerAdmin.session_maker.kw["bind"] is second_engine

    first_engine.dispose()
    second_engine.dispose()


def test_same_base_view_in_two_admins_renders_with_each_admins_templates() -> None:
    app = Starlette()
    first = Admin(app=app, engine=engine, base_url="/first", title="First")
    first.add_view(LinkView)
    second = Admin(app=app, engine=engine, base_url="/second", name="second")
    second.add_view(LinkView)

    assert first.views[0].templates is first.templates
    assert second.views[0].templates is second.templates
    assert first.views[0]._admin_ref is first
    assert second.views[0]._admin_ref is second


def test_same_view_with_ajax_refs_in_two_admins_uses_each_admins_url_and_engine(
    tmp_path,
) -> None:
    ajax_base = declarative_base()

    class Country(ajax_base):  # type: ignore[valid-type,misc]
        __tablename__ = "ajax_countries"

        id = Column(Integer, primary_key=True)
        name = Column(String(32))

        def __str__(self) -> str:
            return str(self.name)

    class City(ajax_base):  # type: ignore[valid-type,misc]
        __tablename__ = "ajax_cities"

        id = Column(Integer, primary_key=True)
        name = Column(String(32))
        country_id = Column(ForeignKey("ajax_countries.id"))
        country = relationship(Country)

    class CountryAdmin(ModelView, model=Country):
        pass

    class CityAdmin(ModelView, model=City):
        form_ajax_refs = {"country": {"fields": ("name",)}}

    first_engine = create_engine(f"sqlite:///{tmp_path / 'first.db'}")
    second_engine = create_engine(f"sqlite:///{tmp_path / 'second.db'}")
    for bind, country in ((first_engine, "Norway"), (second_engine, "Peru")):
        ajax_base.metadata.create_all(bind)
        with sessionmaker(bind)() as session:
            session.add(Country(name=country))
            session.commit()

    app = Starlette()
    first = Admin(app=app, engine=first_engine, base_url="/first")
    second = Admin(app=app, engine=second_engine, base_url="/second", name="second")
    for admin in (first, second):
        admin.add_view(CountryAdmin)
        admin.add_view(CityAdmin)

    with TestClient(app) as client:
        first_form = client.get("/first/city/create")
        second_form = client.get("/second/city/create")
        first_found = client.get("/first/city/ajax/lookup?name=country&term=o")
        second_found = client.get("/second/city/ajax/lookup?name=country&term=e")
        first_miss = client.get("/first/city/ajax/lookup?name=country&term=e")

    assert 'data-url="http://testserver/first/city/ajax/lookup"' in first_form.text
    assert 'data-url="http://testserver/second/city/ajax/lookup"' in second_form.text
    assert [r["text"] for r in first_found.json()["results"]] == ["Norway"]
    assert [r["text"] for r in second_found.json()["results"]] == ["Peru"]
    assert first_miss.json()["results"] == []

    first_engine.dispose()
    second_engine.dispose()
