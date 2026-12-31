from collections.abc import Generator

import pytest
from sqlalchemy import Column, ForeignKey, Integer, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base, relationship
from starlette.applications import Starlette
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.testclient import TestClient

from sqladmin import Admin, BaseView, action, expose
from sqladmin.authentication import AuthenticationBackend, login_required
from sqladmin.models import ModelView
from tests.common import sync_engine as engine

Base = declarative_base()
session_maker = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False
)


class Movie(Base):
    __tablename__ = "movies"

    id = Column(Integer, primary_key=True)


class CustomBackend(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        form = await request.form()
        if form["username"] != "a":
            return False

        request.session.update({"token": "amin"})
        return True

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool | RedirectResponse:
        if "token" not in request.session:
            return RedirectResponse(request.url_for("admin:login"), status_code=302)
        return True


class CustomAdmin(BaseView):
    @expose("/custom", methods=["GET"])
    async def custom(self, request: Request):
        return JSONResponse({"status": "ok"})


class MovieAdmin(ModelView, model=Movie):
    @action(name="test")
    async def test_page(self, request: Request):
        return JSONResponse({"status": "ok"})


app = Starlette()
authentication_backend = CustomBackend(secret_key="sqladmin")
admin = Admin(app=app, engine=engine, authentication_backend=authentication_backend)
admin.add_base_view(CustomAdmin)
admin.add_model_view(MovieAdmin)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app=app, base_url="http://testserver") as c:
        yield c


def test_backend_without_secret_key_adds_no_middleware() -> None:
    backend = CustomBackend()

    assert backend.middlewares == []


def test_backend_rejects_session_kwargs_without_secret_key() -> None:
    with pytest.raises(TypeError):
        CustomBackend(session_cookie="session")


def test_application_and_admin_share_the_session() -> None:
    async def read_session(request: Request) -> JSONResponse:
        return JSONResponse(dict(request.session))

    app = Starlette()
    app.add_middleware(SessionMiddleware, secret_key="shared")
    app.router.add_route("/session", read_session)
    admin = Admin(app=app, engine=engine, authentication_backend=CustomBackend())
    admin.add_base_view(CustomAdmin)

    with TestClient(app=app, base_url="http://testserver") as client:
        login = client.post(
            "/admin/login",
            data={"username": "a", "password": "b"},
            follow_redirects=False,
        )
        # Only the application's session middleware sets a cookie.
        assert len(login.headers.get_list("set-cookie")) == 1
        # The session the admin wrote is visible to the application.
        assert client.get("/session").json() == {"token": "amin"}
        # And the admin still authenticates from that same session.
        response = client.get("/admin/custom")

    assert response.json() == {"status": "ok"}


def test_access_login_required_views(client: TestClient) -> None:
    response = client.get("/admin/")
    assert response.url == "http://testserver/admin/login"

    response = client.get("/admin/users/list")
    assert response.url == "http://testserver/admin/login"


def test_login_failure(client: TestClient) -> None:
    response = client.post("/admin/login", data={"username": "x", "password": "b"})

    assert response.status_code == 400
    assert response.url == "http://testserver/admin/login"


def test_login(client: TestClient) -> None:
    response = client.post("/admin/login", data={"username": "a", "password": "b"})

    assert len(client.cookies) == 1
    assert response.status_code == 200


def test_logout(client: TestClient) -> None:
    response = client.get("/admin/logout")

    assert len(client.cookies) == 0
    assert response.status_code == 200
    assert response.url == "http://testserver/admin/login"


def test_logout_failure_redirects_to_login() -> None:
    class LogoutFailureBackend(CustomBackend):
        async def logout(self, request: Request) -> bool:
            return False

    app = Starlette()
    backend = LogoutFailureBackend(secret_key="sqladmin")
    Admin(app=app, engine=engine, authentication_backend=backend)

    with TestClient(app=app, base_url="http://testserver") as client:
        response = client.get("/admin/logout")

    assert response.status_code == 200
    assert response.url == "http://testserver/admin/login"


def test_expose_access_login_required_views(client: TestClient) -> None:
    response = client.get("/admin/custom")
    assert response.url == "http://testserver/admin/login"

    response = client.post("/admin/login", data={"username": "a", "password": "b"})

    response = client.get("/admin/custom")
    assert {"status": "ok"} == response.json()


def test_action_access_login_required_views(client: TestClient) -> None:
    response = client.get("/admin/movie/action/test")
    assert response.url == "http://testserver/admin/login"

    response = client.post("/admin/login", data={"username": "a", "password": "b"})

    response = client.get("/admin/movie/action/test")
    assert {"status": "ok"} == response.json()


class Artist(Base):
    __tablename__ = "artists_auth"

    id = Column(Integer, primary_key=True)
    name = Column(String(50))

    songs = relationship("SongAuth", back_populates="artist")

    def __str__(self) -> str:
        return f"Artist {self.id}"


class SongAuth(Base):
    __tablename__ = "songs_auth"

    id = Column(Integer, primary_key=True)
    artist_id = Column(Integer, ForeignKey("artists_auth.id"))

    artist = relationship("Artist", back_populates="songs")


class ArtistAdmin(ModelView, model=Artist):
    pass


class SongAuthAdmin(ModelView, model=SongAuth):
    form_ajax_refs = {
        "artist": {
            "fields": ("name",),
            "order_by": "name",
        }
    }


class RestrictedModel(Base):
    __tablename__ = "restricted_model_auth"

    id = Column(Integer, primary_key=True)


class RestrictedModelAdmin(ModelView, model=RestrictedModel):
    def is_accessible(self, request: Request) -> bool:
        return False

    @action(name="restricted-action", add_in_list=False, add_in_detail=False)
    async def restricted_action(self, request: Request) -> Response:
        return Response("action ran")

    @expose("/restricted-view", methods=["GET", "POST"])
    async def restricted_view(self, request: Request) -> Response:
        return Response("view ran")


class RestrictedBaseView(BaseView):
    name = "Restricted Base View"

    def is_accessible(self, request: Request) -> bool:
        return False

    @expose("/restricted-base-view", identity="restricted-base-view")
    async def restricted_base_view(self, request: Request) -> Response:
        return Response("base view ran")


admin.add_view(ArtistAdmin)
admin.add_view(SongAuthAdmin)
admin.add_view(RestrictedModelAdmin)
admin.add_base_view(RestrictedBaseView)


@pytest.fixture(autouse=False)
def prepare_ajax_tables() -> Generator[None, None, None]:
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_ajax_lookup_unauthenticated_redirects_to_login(
    client: TestClient,
) -> None:
    response = client.get("/admin/song-auth/ajax/lookup?name=artist&term=test")
    assert response.url == "http://testserver/admin/login"


def test_ajax_lookup_authenticated_returns_200(
    client: TestClient,
    prepare_ajax_tables: None,
) -> None:
    client.post(
        "/admin/login",
        data={"username": "a", "password": "b"},
    )

    response = client.get("/admin/song-auth/ajax/lookup?name=artist&term=test")
    assert response.status_code == 200
    assert "results" in response.json()


def test_ajax_lookup_after_logout_redirects_to_login(
    client: TestClient,
) -> None:
    client.post(
        "/admin/login",
        data={"username": "a", "password": "b"},
    )
    client.get("/admin/logout")

    response = client.get("/admin/song-auth/ajax/lookup?name=artist&term=test")
    assert response.url == "http://testserver/admin/login"


def test_custom_session_cookie_name_is_set() -> None:
    backend = CustomBackend(
        secret_key="test",
        session_cookie="my_cookie",
    )
    middleware = backend.middlewares[0]
    assert middleware.kwargs["session_cookie"] == "my_cookie"


def test_login_with_custom_session_cookie() -> None:
    app = Starlette()
    backend = CustomBackend(
        secret_key="test",
        session_cookie="my_cookie",
    )
    Admin(app=app, engine=engine, authentication_backend=backend)

    with TestClient(app=app, base_url="http://testserver") as c:
        response = c.post("/admin/login", data={"username": "a", "password": "b"})
        assert response.status_code == 200
        assert "my_cookie" in c.cookies
        assert "session" not in c.cookies


def test_authenticated_request_with_custom_session_cookie() -> None:
    app = Starlette()
    backend = CustomBackend(
        secret_key="test",
        session_cookie="my_cookie",
    )
    Admin(app=app, engine=engine, authentication_backend=backend)

    with TestClient(app=app, base_url="http://testserver") as c:
        c.post("/admin/login", data={"username": "a", "password": "b"})
        response = c.get("/admin/")
        assert response.status_code == 200


def test_default_session_cookie_unchanged() -> None:
    backend = CustomBackend(secret_key="test")
    middleware = backend.middlewares[0]
    assert "session_cookie" not in middleware.kwargs


def test_extra_session_kwargs_passed_to_middleware() -> None:
    backend = CustomBackend(
        secret_key="test",
        session_cookie="my_cookie",
        max_age=3600,
        https_only=True,
    )
    middleware = backend.middlewares[0]
    assert middleware.kwargs["session_cookie"] == "my_cookie"
    assert middleware.kwargs["max_age"] == 3600
    assert middleware.kwargs["https_only"] is True


def test_action_endpoint_requires_is_accessible(client: TestClient) -> None:
    client.post("/admin/login", data={"username": "a", "password": "b"})

    response = client.get("/admin/restricted-model/action/restricted-action")
    assert response.status_code == 403


def test_expose_endpoint_requires_is_accessible(client: TestClient) -> None:
    client.post("/admin/login", data={"username": "a", "password": "b"})

    response = client.get("/admin/restricted-model/restricted-view")
    assert response.status_code == 403

    response = client.post("/admin/restricted-model/restricted-view")
    assert response.status_code == 403


def test_expose_on_base_view_requires_is_accessible(client: TestClient) -> None:
    client.post("/admin/login", data={"username": "a", "password": "b"})

    response = client.get("/admin/restricted-base-view")
    assert response.status_code == 403


def test_action_endpoint_unauthenticated_redirects_to_login(
    client: TestClient,
) -> None:
    response = client.get("/admin/restricted-model/action/restricted-action")
    assert response.url == "http://testserver/admin/login"


class AlwaysBoolBackend(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        form = await request.form()
        if form.get("username") != "success":
            return False

        request.session.update({"token": "valid_token"})
        return True

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool | RedirectResponse:
        if request.session.get("token") == "valid_token":
            return True
        else:
            return await self.login(request)


def test_authenticate_func_always_return_bool():
    app_ = Starlette()
    admin_ = Admin(
        app=app_,
        engine=engine,
        authentication_backend=AlwaysBoolBackend(secret_key="sqladmin"),
    )
    admin_.add_view(CustomAdmin)
    admin_.add_view(MovieAdmin)

    with TestClient(app=app_, base_url="http://default_login_redirect") as client:
        response = client.get("/admin/")
        assert response.url == "http://default_login_redirect/admin/login"

        client.post("/admin/login", data={"username": "success"})

        response = client.get("/admin/")
        assert response.status_code == 200

        response = client.get("/admin/logout")
        assert response.status_code == 200

        response = client.get("/admin/")
        assert response.url == "http://default_login_redirect/admin/login"


class AlwaysResponseBackend(AuthenticationBackend):
    async def login(self, request: Request) -> JSONResponse:
        form = await request.form()
        if form.get("username") != "success":
            return JSONResponse({"success": False})

        request.session.update({"token": "valid_token"})
        return JSONResponse({"success": True})

    async def logout(self, request: Request) -> JSONResponse:
        request.session.clear()
        return JSONResponse({"success": True})

    async def authenticate(self, request: Request) -> JSONResponse:
        if request.session.get("token") == "valid_token":
            return JSONResponse({"success": True})
        else:
            return await self.login(request)


def test_authenticate_func_always_return_response():
    app_ = Starlette()
    admin_ = Admin(
        app=app_,
        engine=engine,
        authentication_backend=AlwaysResponseBackend(secret_key="sqladmin"),
    )
    admin_.add_view(CustomAdmin)
    admin_.add_view(MovieAdmin)

    with TestClient(app=app_, base_url="http://always_return_response") as client:
        response = client.get("/admin/")
        assert response.status_code == 200
        assert response.text == '{"success":false}'

        response = client.post("/admin/login", data={"username": "fail"})
        assert response.status_code == 200
        assert response.text == '{"success":false}'

        response = client.post("/admin/login", data={"username": "success"})
        assert response.status_code == 200
        assert response.text == '{"success":true}'

        response = client.get("/admin/")
        assert response.status_code == 200

        response = client.get("/admin/logout")
        assert response.status_code == 200
        assert response.text == '{"success":true}'

        response = client.get("/admin/")
        assert response.status_code == 200
        assert response.text == '{"success":false}'


def test_sync_function_under_login_required_decorator():
    app_ = Starlette()

    class CustomAdmin(Admin):
        @login_required
        def index(self, request):
            return JSONResponse({"status": "ok"})

    CustomAdmin(
        app=app_,
        engine=engine,
        authentication_backend=AlwaysBoolBackend(secret_key="sqladmin"),
    )

    with TestClient(app_) as client:
        response = client.get("/admin/")
        assert str(response.url) == "http://testserver/admin/login"

        client.post("/admin/login", data={"username": "success"})
        response = client.get("/admin/")
        assert response.status_code == 200
        assert response.text == '{"status":"ok"}'


def test_htmx_request_without_session_gets_hx_redirect(client: TestClient) -> None:
    response = client.delete(
        "/admin/movie/delete?pks=1",
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == "http://testserver/admin/login"


def test_htmx_request_when_authenticate_returns_false() -> None:
    class FalseBackend(CustomBackend):
        async def authenticate(self, request: Request) -> bool:
            return "token" in request.session

    app = Starlette()
    admin = Admin(
        app=app, engine=engine, authentication_backend=FalseBackend("sqladmin")
    )
    admin.add_model_view(MovieAdmin)

    with TestClient(app=app, base_url="http://testserver") as client:
        response = client.delete(
            "/admin/movie/delete?pks=1",
            headers={"HX-Request": "true"},
            follow_redirects=False,
        )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == "http://testserver/admin/login"


def test_request_without_htmx_header_still_gets_302(client: TestClient) -> None:
    response = client.delete("/admin/movie/delete?pks=1", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "http://testserver/admin/login"
    assert "HX-Redirect" not in response.headers


def test_htmx_redirect_keeps_the_backend_response_headers() -> None:
    class CookieBackend(CustomBackend):
        async def authenticate(self, request: Request) -> RedirectResponse:
            response = RedirectResponse(request.url_for("admin:login"), 302)
            response.set_cookie("oauth_state", "abc")
            return response

    app = Starlette()
    admin = Admin(
        app=app, engine=engine, authentication_backend=CookieBackend("sqladmin")
    )
    admin.add_model_view(MovieAdmin)

    with TestClient(app=app, base_url="http://testserver") as client:
        response = client.delete(
            "/admin/movie/delete?pks=1",
            headers={"HX-Request": "true"},
            follow_redirects=False,
        )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == "http://testserver/admin/login"
    assert "location" not in response.headers
    assert response.cookies["oauth_state"] == "abc"


def test_unauthenticated_post_action_redirects_to_login_with_get() -> None:
    class PostActionAdmin(ModelView, model=Movie):
        @action(name="post", method="POST")
        async def post_action(self, request: Request):
            return JSONResponse({"status": "ok"})  # pragma: no cover

    app_ = Starlette()
    admin_ = Admin(
        app=app_,
        engine=engine,
        authentication_backend=CustomBackend(secret_key="sqladmin"),
    )
    admin_.add_view(PostActionAdmin)

    with TestClient(app=app_, base_url="http://testserver") as client:
        response = client.post("/admin/movie/action/post", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "http://testserver/admin/login"
