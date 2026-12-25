from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import nullcontext
from typing import Any, NamedTuple

import anyio
from sqlalchemy import func as sa_func
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from starlette import status
from starlette.datastructures import MultiDict, UploadFile
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from wtforms import Form

from sqladmin._queries import Query
from sqladmin.helpers import (
    build_import_form_row,
    coerce_column_value,
    merge_import_row_data,
    parse_csv,
)
from sqladmin.models import ModelView

logger = logging.getLogger(__name__)


class ImportUploadResult(NamedTuple):
    content: bytes | None
    continue_on_error: bool
    error: str | None = None
    status_code: int = status.HTTP_400_BAD_REQUEST


def import_error_response(
    message: str, status_code: int = status.HTTP_400_BAD_REQUEST
) -> Response:
    return Response(
        content=message,
        status_code=status_code,
        media_type="text/plain; charset=utf-8",
    )


async def handle_import_upload(
    request: Request,
    model_view: ModelView,
) -> ImportUploadResult:
    async with request.form(max_files=1) as form:
        continue_on_error = str(form.get("continue_on_error", "")).lower() in {
            "1",
            "true",
            "on",
            "yes",
        }
        csv_file = form.get("csvfile")

        if not isinstance(csv_file, UploadFile):
            return ImportUploadResult(
                None,
                continue_on_error,
                "Invalid file upload. Expected a CSV file.",
            )

        if (
            not csv_file
            or not csv_file.filename
            or not csv_file.filename.lower().endswith(".csv")
        ):
            return ImportUploadResult(None, continue_on_error)

        allowed_content_types = {
            None,
            "",
            "text/csv",
            "application/csv",
            "text/plain",
            "application/vnd.ms-excel",
        }
        if csv_file.content_type not in allowed_content_types:
            return ImportUploadResult(
                None,
                continue_on_error,
                "Invalid CSV file type.",
            )

        csv_content = await csv_file.read()
        if len(csv_content) > model_view.max_import_file_size:
            return ImportUploadResult(
                None,
                continue_on_error,
                "CSV file is too large.",
                status.HTTP_413_CONTENT_TOO_LARGE,
            )
    return ImportUploadResult(csv_content, continue_on_error)


def validate_import_row(
    row: MultiDict,
    import_columns: list[str],
    model: Any,
    form_class: type[Form],
    denormalize_wtform_data: Callable[[dict, Any], dict],
) -> tuple[dict[str, Any], dict[str, list[str]], dict[str, Any]]:
    """Coerce CSV values, then run WTForms validation on coerced form input."""
    row_data = {col: row.get(col) for col in import_columns}

    # Relationship fields are not mapper columns, so they are not coerced or
    # re-validated below: an unresolvable value is denormalized to None and would
    # silently pass. Only those fields need the extra validation pass, so skip it
    # entirely when every import column is a mapper column.
    mapper = sa_inspect(model)
    non_mapper_columns = [
        col for col in import_columns if mapper.columns.get(col) is None
    ]

    fallback_form = form_class(row)
    fallback_valid = fallback_form.validate() if non_mapper_columns else True
    fallback_data = denormalize_wtform_data(fallback_form.data, model)

    merged_import_data, row_errors = merge_import_row_data(
        model,
        import_columns,
        row_data,
        fallback_data,
    )

    if not fallback_valid:
        # Keep the errors WTForms already reported for the non-mapper columns.
        for field_name in non_mapper_columns:
            # An empty cell is not a bad value: the pass below already reports it
            # when the field is required, so do not double up here.
            if row_data.get(field_name) in (None, ""):
                continue
            field_errors = fallback_form.errors.get(field_name)
            if field_errors:
                row_errors.setdefault(field_name, []).extend(field_errors)

    validation_form = form_class(
        build_import_form_row(row, merged_import_data, import_columns, model)
    )
    if not validation_form.validate():
        for field_name, field_errors in validation_form.errors.items():
            existing = row_errors.setdefault(field_name, [])
            seen = set(existing)
            for error in field_errors:
                if error not in seen:
                    existing.append(error)
                    seen.add(error)

    return merged_import_data, row_errors, row_data


async def validate_foreign_key_values(
    model_view: ModelView,
    row_data: dict[str, Any],
    fk_error_cache: dict[tuple[str, str, str], str],
) -> dict[str, list[str]]:
    mapper = sa_inspect(model_view.model)
    foreign_key_errors: dict[str, list[str]] = {}

    # Iterate by mapped attribute key: ``row_data`` is keyed by attribute
    # names, which can differ from ``column.key`` (the database column name).
    for attr_key, column in mapper.columns.items():
        if not column.foreign_keys:
            continue

        value = row_data.get(attr_key)
        if value in (None, ""):
            continue

        for foreign_key in column.foreign_keys:
            target_column = foreign_key.column
            cache_key = (
                attr_key,
                str(value),
                foreign_key.target_fullname,
            )

            cached_error = fk_error_cache.get(cache_key)
            if cached_error is None:
                error_message = await foreign_key_error_message(
                    model_view=model_view,
                    target_column=target_column,
                    value=value,
                    column_key=attr_key,
                    target_fullname=foreign_key.target_fullname,
                )
                fk_error_cache[cache_key] = error_message or ""
                cached_error = fk_error_cache[cache_key]

            if cached_error:
                foreign_key_errors.setdefault(attr_key, []).append(cached_error)

    return foreign_key_errors


async def foreign_key_error_message(
    model_view: ModelView,
    target_column: Any,
    value: Any,
    column_key: str,
    target_fullname: str,
) -> str | None:
    try:
        coerced_value = coerce_column_value(target_column, value)
    except (TypeError, ValueError):
        return f"Invalid value {value!r} for column {column_key}."

    stmt = (
        select(sa_func.count())
        .select_from(target_column.table)
        .where(target_column == coerced_value)
    )

    if model_view.is_async:
        async with model_view._get_session_maker()(expire_on_commit=False) as session:
            count = int(await session.scalar(stmt) or 0)
    else:

        def run_sync() -> int:
            with model_view._get_session_maker()(expire_on_commit=False) as session:
                return int(session.execute(stmt).scalar_one() or 0)

        count = await anyio.to_thread.run_sync(run_sync)

    if count > 0:
        return None

    return f"Referenced value does not exist for {target_fullname}."


def sqlite_needs_explicit_begin(connection: Connection) -> bool:
    """Return whether SAVEPOINTs on this connection would run without a BEGIN.

    In its default (legacy) transaction mode, sqlite3 only emits BEGIN before
    DML, never before SAVEPOINT. A SAVEPOINT outside a transaction opens one of
    its own, so RELEASE commits the row and a later rollback() cannot undo it.
    """
    if connection.dialect.name != "sqlite":
        return False
    # Imported lazily so `import sqladmin` works on Python builds without sqlite3.
    import sqlite3

    driver_connection = connection.connection.driver_connection
    legacy = getattr(sqlite3, "LEGACY_TRANSACTION_CONTROL", -1)
    if getattr(driver_connection, "autocommit", legacy) != legacy:
        # Python 3.12+ autocommit=False: sqlite3 keeps a transaction open itself.
        # autocommit=True: commit()/rollback() are no-ops, so an explicit BEGIN
        # would never be committed; atomic imports aren't possible there.
        return False
    return getattr(driver_connection, "in_transaction", True) is False


async def begin_import_transaction_async(
    session: AsyncSession, model_view: ModelView
) -> None:
    connection = await session.connection(bind_arguments={"mapper": model_view.model})
    if await connection.run_sync(sqlite_needs_explicit_begin):
        await connection.exec_driver_sql("BEGIN")


def begin_import_transaction_sync(session: Session, model_view: ModelView) -> None:
    connection = session.connection(bind_arguments={"mapper": model_view.model})
    if sqlite_needs_explicit_begin(connection):
        connection.exec_driver_sql("BEGIN")


async def persist_import_row_async(
    query: Query,
    session: AsyncSession,
    model_view: ModelView,
    request: Request,
    row_entry: dict[str, Any],
    use_savepoint: bool = True,
) -> Any:
    row = row_entry["model"]
    # Strict mode skips per-row savepoints: any failure rolls back the whole
    # import, so each row is flushed straight into the outer transaction.
    # Both modes rely on begin_import_transaction_*() having opened that outer
    # transaction: pysqlite emits no BEGIN before a SAVEPOINT (RELEASE would
    # commit the row), and none at all in autocommit mode.
    async with session.begin_nested() if use_savepoint else nullcontext():
        obj = query._get_model_object(row)
        await model_view.on_import_row(row, obj, request)
        obj = await query._set_attributes_async(session, obj, row)
        session.add(obj)
        await session.flush()
    return obj


def persist_import_row_sync(
    query: Query,
    session: Session,
    model_view: ModelView,
    request: Request,
    row_entry: dict[str, Any],
    use_savepoint: bool = True,
) -> Any:
    row = row_entry["model"]
    # See persist_import_row_async() for why strict mode skips the savepoint.
    with session.begin_nested() if use_savepoint else nullcontext():
        obj = query._get_model_object(row)
        anyio.from_thread.run(model_view.on_import_row, row, obj, request)
        obj = query._set_attributes_sync(session, obj, row)
        session.add(obj)
        session.flush()
    return obj


async def persist_import_models_with_count_check(
    model_view: ModelView,
    request: Request,
    import_models: list[dict[str, Any]],
    continue_on_error: bool,
) -> tuple[bool, int, str | None, list[dict[str, Any]]]:
    if model_view.is_async:
        return await persist_import_models_with_count_check_async(
            model_view,
            request,
            import_models,
            continue_on_error,
        )

    return await anyio.to_thread.run_sync(
        persist_import_models_with_count_check_sync,
        model_view,
        request,
        import_models,
        continue_on_error,
    )


async def persist_import_models_with_count_check_async(
    model_view: ModelView,
    request: Request,
    import_models: list[dict[str, Any]],
    continue_on_error: bool,
) -> tuple[bool, int, str | None, list[dict[str, Any]]]:
    query = Query(model_view)
    failed_rows: list[dict[str, Any]] = []
    session: AsyncSession
    try:
        async with model_view._get_session_maker()(expire_on_commit=False) as session:
            persisted_count = 0
            await begin_import_transaction_async(session, model_view)

            for row_entry in import_models:
                line_number = int(row_entry["line"])
                source_data = row_entry["data"]

                if await request.is_disconnected():
                    await session.rollback()
                    return False, 0, "Import canceled. No rows were imported.", []

                try:
                    await persist_import_row_async(
                        query,
                        session,
                        model_view,
                        request,
                        row_entry,
                        use_savepoint=continue_on_error,
                    )
                    persisted_count += 1
                except Exception as exc:
                    failed_rows.append(
                        {
                            "line": line_number,
                            "data": source_data,
                            "errors": {"__all__": [str(exc)]},
                        }
                    )
                    if not continue_on_error:
                        await session.rollback()
                        return (
                            False,
                            0,
                            (
                                "Import aborted on invalid row "
                                f"{line_number}. No rows were imported."
                            ),
                            failed_rows,
                        )

            await session.commit()

            return True, persisted_count, None, failed_rows
    except Exception as exc:
        logger.exception(exc)
        return (
            False,
            0,
            (
                "Import failed during database commit. "
                "No rows were imported (rolled back)."
            ),
            failed_rows,
        )


def persist_import_models_with_count_check_sync(
    model_view: ModelView,
    request: Request,
    import_models: list[dict[str, Any]],
    continue_on_error: bool,
) -> tuple[bool, int, str | None, list[dict[str, Any]]]:
    query = Query(model_view)
    failed_rows: list[dict[str, Any]] = []
    session: Session
    try:
        with model_view._get_session_maker()(expire_on_commit=False) as session:
            persisted_count = 0
            begin_import_transaction_sync(session, model_view)

            for row_entry in import_models:
                line_number = int(row_entry["line"])
                source_data = row_entry["data"]

                if anyio.from_thread.run(request.is_disconnected):
                    session.rollback()
                    return False, 0, "Import canceled. No rows were imported.", []

                try:
                    persist_import_row_sync(
                        query,
                        session,
                        model_view,
                        request,
                        row_entry,
                        use_savepoint=continue_on_error,
                    )
                    persisted_count += 1
                except Exception as exc:
                    failed_rows.append(
                        {
                            "line": line_number,
                            "data": source_data,
                            "errors": {"__all__": [str(exc)]},
                        }
                    )
                    if not continue_on_error:
                        session.rollback()
                        return (
                            False,
                            0,
                            (
                                "Import aborted on invalid row "
                                f"{line_number}. No rows were imported."
                            ),
                            failed_rows,
                        )

            session.commit()

            return True, persisted_count, None, failed_rows
    except Exception as exc:
        logger.exception(exc)
        return (
            False,
            0,
            (
                "Import failed during database commit. "
                "No rows were imported (rolled back)."
            ),
            failed_rows,
        )


async def stream_import_response(
    request: Request,
    model_view: ModelView,
    data: list[MultiDict],
    form_class: type[Form],
    continue_on_error: bool,
    denormalize_wtform_data: Callable[[dict, Any], dict],
) -> StreamingResponse:
    async def import_events() -> AsyncGenerator[bytes, None]:
        total = len(data)
        processed = 0
        validated = 0
        skipped = 0
        import_models: list[dict[str, Any]] = []
        missed_rows: list[dict[str, Any]] = []
        missed_rows_omitted_count = 0
        fk_error_cache: dict[tuple[str, str, str], str] = {}

        def append_missed_row(row_report: dict[str, Any]) -> None:
            nonlocal missed_rows_omitted_count
            if len(missed_rows) < model_view.max_reported_missed_rows:
                missed_rows.append(row_report)
            else:
                missed_rows_omitted_count += 1

        def emit(payload: dict[str, Any]) -> bytes:
            return (json.dumps(payload, default=str) + "\n").encode("utf-8")

        yield emit(
            {
                "type": "progress",
                "phase": "validating",
                "processed": processed,
                "total": total,
                "imported": validated,
                "skipped": skipped,
            }
        )

        for index, row in enumerate(data):
            line_number = getattr(row, "line", index + 2)
            await anyio.sleep(0)
            if await request.is_disconnected():
                return

            processed += 1
            merged_import_data, row_errors, row_data = validate_import_row(
                row,
                model_view._import_prop_names,
                model_view.model,
                form_class,
                denormalize_wtform_data,
            )

            foreign_key_errors = await validate_foreign_key_values(
                model_view=model_view,
                row_data=merged_import_data,
                fk_error_cache=fk_error_cache,
            )
            for field_name, field_errors in foreign_key_errors.items():
                row_errors.setdefault(field_name, []).extend(field_errors)

            if row_errors:
                skipped += 1

                row_report = {
                    "line": line_number,
                    "data": row_data,
                    "errors": row_errors,
                }
                append_missed_row(row_report)

                if not continue_on_error:
                    yield emit(
                        {
                            "type": "result",
                            "ok": False,
                            "aborted": True,
                            "rolled_back": True,
                            "processed": processed,
                            "total": total,
                            "imported": 0,
                            "skipped": skipped,
                            "missed_rows": missed_rows,
                            "missed_rows_omitted_count": missed_rows_omitted_count,
                            "summary": (
                                "Import aborted on invalid row "
                                f"{line_number}. No rows were imported."
                            ),
                        }
                    )
                    return
            else:
                import_models.append(
                    {
                        "line": line_number,
                        "data": row_data,
                        "model": merged_import_data,
                    }
                )
                validated += 1

            if processed % 20 == 0 or processed == total:
                yield emit(
                    {
                        "type": "progress",
                        "phase": "validating",
                        "processed": processed,
                        "total": total,
                        "imported": validated,
                        "skipped": skipped,
                    }
                )

        if await request.is_disconnected():
            return

        yield emit(
            {
                "type": "progress",
                "phase": "persisting",
                "processed": processed,
                "total": total,
                "imported": validated,
                "skipped": skipped,
            }
        )

        if import_models:
            (
                success,
                persisted_count,
                failure_summary,
                persistence_failed_rows,
            ) = await persist_import_models_with_count_check(
                model_view,
                request,
                import_models,
                continue_on_error,
            )
        else:
            success, persisted_count, failure_summary, persistence_failed_rows = (
                True,
                0,
                None,
                [],
            )

        for failed_row in persistence_failed_rows:
            skipped += 1
            append_missed_row(failed_row)

        if not success:
            yield emit(
                {
                    "type": "result",
                    "ok": False,
                    "aborted": True,
                    "rolled_back": True,
                    "processed": processed,
                    "total": total,
                    "imported": 0,
                    "skipped": skipped,
                    "missed_rows": missed_rows,
                    "missed_rows_omitted_count": missed_rows_omitted_count,
                    "summary": failure_summary,
                }
            )
            return

        summary = (
            f"Imported {persisted_count} out of {total} row(s). "
            f"Skipped {skipped} row(s)."
        )

        yield emit(
            {
                "type": "result",
                "ok": True,
                "aborted": False,
                "processed": total,
                "total": total,
                "imported": persisted_count,
                "skipped": skipped,
                "missed_rows": missed_rows,
                "missed_rows_omitted_count": missed_rows_omitted_count,
                "summary": summary,
            }
        )

    return StreamingResponse(import_events(), media_type="application/x-ndjson")


async def import_csv(
    request: Request,
    model_view: ModelView,
    csv_content: bytes,
    continue_on_error: bool,
    denormalize_wtform_data: Callable[[dict, Any], dict],
) -> Response:
    try:
        data = parse_csv(csv_content, model_view._import_prop_names)
    except ValueError as exc:
        return import_error_response(str(exc))
    except Exception as exc:
        logger.exception(exc)
        return import_error_response("Failed to parse CSV file.")

    if model_view.import_max_rows > 0 and len(data) > model_view.import_max_rows:
        return import_error_response(
            f"CSV file exceeds the maximum of {model_view.import_max_rows} data "
            "row(s) for this model."
        )

    form_class = await model_view.scaffold_form(model_view._form_create_rules)
    return await stream_import_response(
        request,
        model_view,
        data,
        form_class,
        continue_on_error,
        denormalize_wtform_data,
    )
