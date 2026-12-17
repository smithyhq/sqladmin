"""Steps shared by the browser tests."""

from __future__ import annotations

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


def confirm(dialog: Locator) -> None:
    dialog.get_by_role("button", name="Delete").click()
