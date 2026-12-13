import asyncio
import json

import anyio
import pytest
from sqlalchemy import Column, Integer, String, create_engine, event, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.testclient import TestClient

from sqladmin import Admin, ModelView
from sqladmin._import import persist_import_models_with_count_check

Base = declarative_base()


class TransactionUser(Base):
    __tablename__ = "transaction_user"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)


TRANSACTION_MODES = ["default", "begin_recipe", "autocommit"]


def make_import_engine(database, is_async: bool, transaction_mode: str):
    """Build the engine under test for one SQLite transaction setup.

    - default: pysqlite/aiosqlite legacy mode (implicit BEGIN before DML only).
    - begin_recipe: SQLAlchemy's documented pysqlite recipe; BEGIN is emitted on
      every SQLAlchemy begin, so the import must not issue a second one.
    - autocommit: isolation_level="AUTOCOMMIT"; no BEGIN is ever implicit.
    """
    url = f"sqlite+aiosqlite:///{database}" if is_async else f"sqlite:///{database}"
    kwargs = (
        {"isolation_level": "AUTOCOMMIT"} if transaction_mode == "autocommit" else {}
    )
    engine = (
        create_async_engine(url, **kwargs) if is_async else create_engine(url, **kwargs)
    )

    if transaction_mode == "begin_recipe":
        sync_engine = engine.sync_engine if is_async else engine

        @event.listens_for(sync_engine, "connect")
        def do_connect(dbapi_connection, connection_record):
            dbapi_connection.isolation_level = None

        @event.listens_for(sync_engine, "begin")
        def do_begin(conn):
            conn.exec_driver_sql("BEGIN")

    return engine


@pytest.mark.parametrize("transaction_mode", TRANSACTION_MODES)
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("failure", ["constraint", "hook"])
@pytest.mark.parametrize("continue_on_error", [False, True], ids=["strict", "continue"])
def test_import_failure_preserves_transaction_contract(
    tmp_path,
    is_async: bool,
    failure: str,
    continue_on_error: bool,
    transaction_mode: str,
) -> None:
    database = tmp_path / "import-test.db"
    sync_engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(sync_engine)
    sessions = sessionmaker(bind=sync_engine)
    with sessions() as session:
        session.add(TransactionUser(name="Existing", email="existing@example.com"))
        session.commit()

    engine = make_import_engine(database, is_async, transaction_mode)

    class TransactionUserAdmin(ModelView, model=TransactionUser):
        can_import = True
        column_import_list = [TransactionUser.name, TransactionUser.email]

        async def on_import_row(self, data: dict, model, request: Request) -> None:
            if failure == "hook" and data["name"] == "Rejected":
                raise ValueError("Rejected by import hook")

    app = Starlette()
    admin = Admin(app, engine)
    admin.add_view(TransactionUserAdmin)
    # In the hook case the rejected row has a unique email, so the hook is the
    # only reason it fails; in the constraint case it duplicates "First".
    rejected_email = (
        b"rejected@example.com" if failure == "hook" else b"first@example.com"
    )
    csv_content = (
        b"name,email\r\n"
        b"First,first@example.com\r\n"
        b"Rejected," + rejected_email + b"\r\n"
        b"Last,last@example.com\r\n"
    )

    try:
        with TestClient(app) as client:
            response = client.post(
                "/admin/transaction-user/import",
                data={"continue_on_error": "1" if continue_on_error else "0"},
                files={"csvfile": ("users.csv", csv_content, "text/csv")},
            )
        assert response.status_code == 200
        result = json.loads(response.text.splitlines()[-1])
        assert result["ok"] is continue_on_error
        assert result["imported"] == (2 if continue_on_error else 0)
        assert result["missed_rows"][0]["line"] == 3
        with sessions() as session:
            names = session.scalars(
                select(TransactionUser.name).order_by(TransactionUser.id)
            ).all()
        assert names == (
            ["Existing", "First", "Last"] if continue_on_error else ["Existing"]
        )
    finally:
        if is_async:
            asyncio.run(engine.dispose())
        else:
            engine.dispose()
        sync_engine.dispose()


class DisconnectingRequest:
    def __init__(self, disconnect_before_row: int) -> None:
        self.disconnect_before_row = disconnect_before_row
        self.checks = 0

    async def is_disconnected(self) -> bool:
        self.checks += 1
        return self.checks >= self.disconnect_before_row


@pytest.mark.parametrize("transaction_mode", TRANSACTION_MODES)
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("continue_on_error", [False, True], ids=["strict", "continue"])
def test_import_cancel_rolls_back_persisted_rows(
    tmp_path, is_async: bool, continue_on_error: bool, transaction_mode: str
) -> None:
    database = tmp_path / "import-cancel.db"
    sync_engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(sync_engine)
    sessions = sessionmaker(bind=sync_engine)
    with sessions() as session:
        session.add(TransactionUser(name="Existing", email="existing@example.com"))
        session.commit()

    engine = make_import_engine(database, is_async, transaction_mode)

    class TransactionUserAdmin(ModelView, model=TransactionUser):
        can_import = True
        column_import_list = [TransactionUser.name, TransactionUser.email]

    admin = Admin(Starlette(), engine)
    admin.add_view(TransactionUserAdmin)
    model_view = admin.views[0]
    import_models = [
        {
            "line": line,
            "data": {"name": f"r{index}"},
            "model": {"name": f"r{index}", "email": f"r{index}@example.com"},
        }
        for index, line in enumerate(range(2, 6))
    ]

    try:
        result = anyio.run(
            persist_import_models_with_count_check,
            model_view,
            DisconnectingRequest(disconnect_before_row=3),
            import_models,
            continue_on_error,
        )
        assert result == (False, 0, "Import canceled. No rows were imported.", [])
        with sessions() as session:
            names = session.scalars(
                select(TransactionUser.name).order_by(TransactionUser.id)
            ).all()
        assert names == ["Existing"]
    finally:
        if is_async:
            asyncio.run(engine.dispose())
        else:
            engine.dispose()
        sync_engine.dispose()
