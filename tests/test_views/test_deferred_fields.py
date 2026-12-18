"""Tests for editing models with deferred columns and column properties."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Column, Integer, String, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, declarative_base, deferred, sessionmaker
from sqlalchemy.sql.expression import Select
from starlette.applications import Starlette
from starlette.requests import Request

from sqladmin import Admin, ModelView
from tests.common import async_engine as engine

pytestmark = pytest.mark.anyio

Base = declarative_base()  # type: Any
session_maker = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class DeferredUser(Base):
    __tablename__ = "test_deferred_users"

    id = Column(Integer, primary_key=True)
    name = Column(String(length=50))
    bio = deferred(Column(String(length=200)))
    computed_email: Mapped[str] = deferred(
        select(text("'user@email.com'")).scalar_subquery()
    )


@pytest.fixture
async def prepare_database() -> AsyncGenerator[None, None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with session_maker() as session:
        session.add(DeferredUser(id=1, name="Alice", bio="initial bio"))
        await session.commit()
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


def _make_app(view_cls: type[ModelView]) -> Starlette:
    app = Starlette()
    admin = Admin(app=app, engine=engine, templates_dir="tests/templates")
    admin.add_view(view_cls)
    return app


async def test_edit_page_loads_and_saves_deferred_column(
    prepare_database: Any,
) -> None:
    class UserAdmin(ModelView, model=DeferredUser):
        pass

    app = _make_app(UserAdmin)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/admin/deferred-user/edit/1")
        assert res.status_code == 200
        assert "Alice" in res.text
        assert "initial bio" in res.text

        post_res = await client.post(
            "/admin/deferred-user/edit/1",
            data={"name": "Alice Updated", "bio": "updated bio"},
            follow_redirects=False,
        )
        assert post_res.status_code == 302

        res_after = await client.get("/admin/deferred-user/edit/1")
        assert res_after.status_code == 200
        assert "Alice Updated" in res_after.text
        assert "updated bio" in res_after.text


async def test_edit_page_with_form_edit_rules_excluding_deferred_field(
    prepare_database: Any,
) -> None:
    class UserAdmin(ModelView, model=DeferredUser):
        form_edit_rules = [DeferredUser.id, DeferredUser.name]

    app = _make_app(UserAdmin)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/admin/deferred-user/edit/1")
        assert res.status_code == 200
        assert "Alice" in res.text


async def test_edit_page_with_form_excluded_columns_for_deferred_field(
    prepare_database: Any,
) -> None:
    class UserAdmin(ModelView, model=DeferredUser):
        form_excluded_columns = [DeferredUser.bio, DeferredUser.computed_email]

    app = _make_app(UserAdmin)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/admin/deferred-user/edit/1")
        assert res.status_code == 200
        assert "Alice" in res.text


async def test_edit_page_with_custom_form_edit_query_leaving_field_deferred(
    prepare_database: Any,
) -> None:
    class UserAdmin(ModelView, model=DeferredUser):
        def form_edit_query(self, request: Request) -> Select:
            return self._stmt_by_identifier(request.path_params["pk"])

    app = _make_app(UserAdmin)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/admin/deferred-user/edit/1")
        assert res.status_code == 200
        assert "Alice" in res.text
