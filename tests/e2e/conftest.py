"""Browser tests, driven by Playwright.

They describe what a user sees and does, not how the page does it, so they
must keep passing whatever the front-end uses (jQuery, htmx or anything else).

Run them with ``make test-e2e``. They are not part of the default test run.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytest_playwright")

import uvicorn  # noqa: E402
from playwright.sync_api import Page, expect  # noqa: E402
from sqlalchemy import Column, Integer, String, create_engine, delete  # noqa: E402
from sqlalchemy.orm import declarative_base, sessionmaker  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.requests import Request  # noqa: E402

from sqladmin import Admin, ModelView  # noqa: E402
from sqladmin.filters import OperationColumnFilter  # noqa: E402

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    name = Column(String(length=32))


#: Rows every test starts with. ``protected`` may not be deleted and
#: ``broken`` fails while it is deleted.
USERS = ["alice", "bob", "carol", "protected", "broken"]


class UserAdmin(ModelView, model=User):
    column_list = [User.id, User.name]
    column_filters = [OperationColumnFilter(User.name)]

    async def check_can_delete(self, request: Request, model: Any) -> bool:
        return model.name != "protected"

    async def delete_model(self, request: Request, pk: Any) -> None:
        model = await self.get_object_for_delete(pk)
        if model.name == "broken":
            raise RuntimeError("The database refused to delete this row")
        await super().delete_model(request, pk)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session", autouse=True)
def _expect_timeout() -> None:
    expect.set_options(timeout=5_000)


@pytest.fixture(scope="session")
def session_maker(tmp_path_factory: pytest.TempPathFactory) -> sessionmaker:
    path = Path(tmp_path_factory.mktemp("e2e")) / "e2e.db"
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture(scope="session")
def base_url(session_maker: sessionmaker) -> Iterator[str]:
    """Serve an admin on a free port for the whole session."""
    app = Starlette()
    admin = Admin(app, session_maker=session_maker)
    admin.add_view(UserAdmin)

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    errors: list[BaseException] = []

    def run() -> None:
        # uvicorn exits with SystemExit on startup errors, such as a port that
        # is already taken; keep it so the fixture can report the real cause.
        try:
            server.run()
        except BaseException as error:  # pragma: no cover
            errors.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if errors or not thread.is_alive():  # pragma: no cover
            raise RuntimeError("The test server failed to start") from (
                errors[0] if errors else None
            )
        if time.monotonic() > deadline:  # pragma: no cover
            raise RuntimeError("The test server did not start in 10 seconds")
        time.sleep(0.05)

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(autouse=True)
def users(session_maker: sessionmaker) -> dict[str, int]:
    """Reset the table to ``USERS`` and return each name's primary key."""
    with session_maker() as session:
        session.execute(delete(User))
        rows = [User(id=pk, name=name) for pk, name in enumerate(USERS, start=1)]
        session.add_all(rows)
        session.commit()
        return {row.name: row.id for row in rows}


@pytest.fixture
def many_users(session_maker: sessionmaker, users: dict[str, int]) -> None:
    """Add enough rows for the list to span several pages."""
    with session_maker() as session:
        start = max(users.values()) + 1
        session.add_all(
            User(id=pk, name=f"user-{pk}") for pk in range(start, start + 75)
        )
        session.commit()


@pytest.fixture
def list_page(page: Page) -> Page:
    page.goto("/admin/user/list")
    return page
