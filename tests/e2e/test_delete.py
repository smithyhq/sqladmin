"""Deleting records from the list and details pages."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

from playwright.sync_api import Locator, Page, expect

from .conftest import USERS


def row(page: Page, name: str) -> Locator:
    return page.get_by_role("row").filter(
        has=page.get_by_role("cell", name=name, exact=True)
    )


def expect_rows(page: Page, names: list[str]) -> None:
    """Check that the list shows exactly these users."""
    for name in USERS:
        expect(row(page, name)).to_have_count(1 if name in names else 0)


def confirm_dialog(page: Page) -> Locator:
    return page.get_by_role("dialog").filter(has_text="Please confirm")


def open_delete(page: Page, name: str) -> Locator:
    """Open the confirm dialog from a row's delete link."""
    row(page, name).get_by_role("link", name="Delete").click()
    dialog = confirm_dialog(page)
    expect(dialog).to_be_visible()
    return dialog


def open_bulk_delete(page: Page, names: list[str]) -> Locator:
    """Select rows and open the confirm dialog for "Delete selected items"."""
    for name in names:
        row(page, name).get_by_role("checkbox").check()
    page.get_by_role("button", name="Actions").click()
    page.get_by_role("link", name="Delete selected items").click()
    dialog = confirm_dialog(page)
    expect(dialog).to_be_visible()
    return dialog


def cancel(dialog: Locator) -> None:
    dialog.get_by_role("link", name="Cancel").click()
    expect(dialog).to_be_hidden()


def confirm(dialog: Locator) -> None:
    dialog.get_by_role("button", name="Delete").click()


@contextmanager
def browser_alerts(page: Page) -> Iterator[list[str]]:
    """Collect the messages of browser alerts shown inside the block."""
    messages: list[str] = []

    def accept(alert):  # type: ignore[no-untyped-def]
        messages.append(alert.message)
        alert.accept()

    page.on("dialog", accept)
    try:
        yield messages
    finally:
        page.remove_listener("dialog", accept)


def wait_for_alerts(page: Page, alerts: list[str], count: int) -> None:
    """Wait until ``count`` browser alerts were collected."""
    for _ in range(100):
        if len(alerts) >= count:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"Expected {count} alert(s), got {alerts!r}")


def test_delete_one_row_from_the_list(list_page: Page) -> None:
    dialog = open_delete(list_page, "bob")
    expect(dialog).to_contain_text("This will permanently delete User 2?")
    confirm(dialog)

    expect_rows(list_page, ["alice", "carol", "protected", "broken"])


def test_cancel_keeps_the_row(list_page: Page) -> None:
    cancel(open_delete(list_page, "bob"))

    list_page.reload()
    expect(row(list_page, "bob")).to_be_visible()


def test_dialog_deletes_the_row_it_was_last_opened_for(list_page: Page) -> None:
    cancel(open_delete(list_page, "bob"))
    dialog = open_delete(list_page, "carol")
    expect(dialog).to_contain_text("This will permanently delete User 3?")
    confirm(dialog)

    expect_rows(list_page, ["alice", "bob", "protected", "broken"])


def test_delete_selected_rows(list_page: Page) -> None:
    dialog = open_bulk_delete(list_page, ["alice", "carol"])
    expect(dialog).to_contain_text("This will permanently delete User 1,3?")
    confirm(dialog)

    expect_rows(list_page, ["bob", "protected", "broken"])


def test_bulk_delete_after_cancelled_bulk_delete(list_page: Page) -> None:
    cancel(open_bulk_delete(list_page, ["alice", "carol"]))
    dialog = open_bulk_delete(list_page, ["bob"])
    expect(dialog).to_contain_text("This will permanently delete User 1,2,3?")
    confirm(dialog)

    expect_rows(list_page, ["protected", "broken"])


def test_single_delete_after_cancelled_bulk_delete(list_page: Page) -> None:
    cancel(open_bulk_delete(list_page, ["alice", "carol"]))
    confirm(open_delete(list_page, "bob"))

    expect_rows(list_page, ["alice", "carol", "protected", "broken"])


def test_delete_from_the_details_page(page: Page, users: dict[str, int]) -> None:
    page.goto(f"/admin/user/details/{users['carol']}")
    page.get_by_role("link", name="Delete").click()
    confirm(confirm_dialog(page))

    expect(page).to_have_url(re.compile(r"/admin/user/list$"))
    expect_rows(page, ["alice", "bob", "protected", "broken"])


def test_double_click_deletes_once_without_an_error(list_page: Page) -> None:
    # Whether a second delete shows an error depends on timing, so also count
    # the delete requests: a double click must send only one.
    deletes: list[str] = []
    list_page.on(
        "request",
        lambda request: (
            deletes.append(request.url) if request.method == "DELETE" else None
        ),
    )
    dialog = open_delete(list_page, "bob")
    dialog.get_by_role("button", name="Delete").dblclick()

    expect_rows(list_page, ["alice", "carol", "protected", "broken"])
    list_page.wait_for_load_state("networkidle")
    assert len(deletes) == 1
    expect(list_page).not_to_have_url(re.compile(r"error="))
    expect(list_page.get_by_role("alert")).to_have_count(0)


def test_failed_delete_shows_the_error_on_the_list(list_page: Page) -> None:
    confirm(open_delete(list_page, "broken"))

    expect(list_page.get_by_role("alert")).to_have_text(
        "The database refused to delete this row"
    )
    expect(row(list_page, "broken")).to_be_visible()


def test_forbidden_delete_shows_the_error_page(list_page: Page) -> None:
    # The row has no delete link, but it can still be selected for bulk delete.
    expect(
        row(list_page, "protected").get_by_role("link", name="Delete")
    ).to_have_count(0)

    with browser_alerts(list_page) as alerts:
        confirm(open_bulk_delete(list_page, ["alice", "protected"]))

        expect(list_page.get_by_text("Forbidden", exact=True)).to_be_visible()
        expect(list_page.get_by_role("table")).to_have_count(0)
    assert alerts == []

    list_page.goto("/admin/user/list")
    expect_rows(list_page, USERS)


def test_plain_text_error_is_shown_in_an_alert(list_page: Page) -> None:
    list_page.route(
        "**/admin/user/delete?*",
        lambda route: route.fulfill(
            status=500, content_type="text/plain", body="Something broke"
        ),
    )

    with browser_alerts(list_page) as alerts:
        confirm(open_delete(list_page, "bob"))
        wait_for_alerts(list_page, alerts, 1)
    assert alerts == ["Something broke"]

    list_page.reload()
    expect_rows(list_page, USERS)


def test_network_failure_is_shown_in_an_alert(list_page: Page) -> None:
    list_page.route("**/admin/user/delete?*", lambda route: route.abort())

    with browser_alerts(list_page) as alerts:
        confirm(open_delete(list_page, "bob"))
        wait_for_alerts(list_page, alerts, 1)
    assert len(alerts) == 1

    list_page.reload()
    expect_rows(list_page, USERS)
