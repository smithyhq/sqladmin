"""Sorting, paging and filtering the list page."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from .helpers import confirm, expect_rows, open_bulk_delete, row

# Firefox keeps the old page when a page load fails, on main too, so the
# browser's error page these tests expect never shows there.
FIREFOX_KEEPS_THE_PAGE = pytest.mark.skip_browser("firefox")


def data_rows(page: Page) -> Locator:
    return page.get_by_role("row").filter(has=page.get_by_role("cell"))


def expect_names(page: Page, names: list[str]) -> None:
    """Check that the list shows these users, in this order."""
    expect(data_rows(page)).to_have_text(
        [re.compile(rf"\b{name}\s*$") for name in names]
    )


def sort_by_name(page: Page) -> None:
    page.get_by_role("columnheader").get_by_role("link", name="Name").click()


def set_page_size(page: Page, size: int) -> None:
    page.get_by_role("link", name=re.compile(r"^\d+ \/ Page$")).first.click()
    # The menu item, not the button that shows the current size.
    page.get_by_role("link", name=f"{size} / Page", exact=True).last.click()


@contextmanager
def new_list(page: Page) -> Iterator[None]:
    """Wait until the list shown before the block is replaced.

    For clicks that show the same rows again, so the rows can't tell.
    """
    page.get_by_role("table").evaluate("table => { window.oldTable = table; }")
    yield
    # A full page load starts a new window, without oldTable.
    page.wait_for_function("() => !window.oldTable?.isConnected")


def pagination(page: Page) -> Locator:
    return page.get_by_role("list").filter(has=page.get_by_role("link", name="next"))


def test_sort_by_a_column(list_page: Page) -> None:
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=asc"))
    expect_names(list_page, ["alice", "bob", "broken", "carol", "protected"])

    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=desc"))
    expect_names(list_page, ["protected", "carol", "broken", "bob", "alice"])


def test_change_the_page_size(list_page: Page) -> None:
    set_page_size(list_page, 2)

    expect(list_page).to_have_url(re.compile(r"pageSize=2"))
    expect_names(list_page, ["alice", "bob"])
    footer = list_page.get_by_role("paragraph").filter(has_text="Showing 1 to 2")
    expect(footer).to_have_text("Showing 1 to 2 of 5 items")


def test_go_through_the_pages(list_page: Page) -> None:
    set_page_size(list_page, 2)

    pagination(list_page).get_by_role("link", name="next").click()
    expect(list_page).to_have_url(re.compile(r"page=2"))
    expect_names(list_page, ["carol", "protected"])

    pagination(list_page).get_by_role("link", name="3", exact=True).click()
    expect_names(list_page, ["broken"])
    footer = list_page.get_by_role("paragraph").filter(has_text="Showing 5 to 5")
    expect(footer).to_have_text("Showing 5 to 5 of 5 items")

    pagination(list_page).get_by_role("link", name="prev").click()
    expect_names(list_page, ["carol", "protected"])


def test_back_button_shows_the_previous_page(list_page: Page) -> None:
    set_page_size(list_page, 2)
    expect_names(list_page, ["alice", "bob"])
    pagination(list_page).get_by_role("link", name="next").click()
    expect_names(list_page, ["carol", "protected"])

    list_page.go_back()
    expect(list_page).not_to_have_url(re.compile(r"page=2"))
    expect_names(list_page, ["alice", "bob"])

    list_page.go_forward()
    expect_names(list_page, ["carol", "protected"])


def test_paging_keeps_the_sort(list_page: Page) -> None:
    sort_by_name(list_page)
    sort_by_name(list_page)
    set_page_size(list_page, 2)
    expect_names(list_page, ["protected", "carol"])

    pagination(list_page).get_by_role("link", name="next").click()
    expect_names(list_page, ["broken", "bob"])


def test_filter_keeps_the_sort(list_page: Page) -> None:
    sort_by_name(list_page)
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sort=desc"))

    list_page.get_by_role("link", name="Only bob").click()

    expect_names(list_page, ["bob"])
    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=desc"))


def test_edit_link_keeps_the_list_state(list_page: Page) -> None:
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sort=asc"))

    row(list_page, "bob").get_by_role("link", name="Edit").click()

    expect(list_page).to_have_url(re.compile(r"/edit/2\?sortBy=name&sort=asc"))


def test_row_tooltips_after_sorting(list_page: Page) -> None:
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sort=asc"))

    row(list_page, "bob").get_by_role("link", name="View").hover()
    expect(list_page.get_by_role("tooltip")).to_have_text("View")


def test_select_all_after_changing_the_page(list_page: Page) -> None:
    set_page_size(list_page, 2)
    pagination(list_page).get_by_role("link", name="next").click()
    expect_names(list_page, ["carol", "protected"])

    list_page.get_by_role("checkbox", name="Select all").check()

    for name in ["carol", "protected"]:
        expect(row(list_page, name).get_by_role("checkbox")).to_be_checked()


def test_delete_selected_rows_after_sorting(list_page: Page) -> None:
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sort=asc"))

    dialog = open_bulk_delete(list_page, ["alice", "carol"])
    expect(dialog).to_contain_text("This will permanently delete User 1,3?")
    confirm(dialog)

    expect_rows(list_page, ["bob", "protected", "broken"])


def test_language_switch_keeps_the_sort(list_page: Page) -> None:
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sort=asc"))

    list_page.get_by_role("link", name="English", exact=True).click()
    list_page.get_by_role("link", name="Deutsch").click()

    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=asc&lang=de"))
    expect_names(list_page, ["alice", "bob", "broken", "carol", "protected"])


def test_failed_sort_shows_the_error_page(list_page: Page) -> None:
    list_page.route(
        "**/admin/user/list?sortBy=*",
        lambda route: route.fulfill(
            status=500, content_type="text/html", body="<h1>Server broke</h1>"
        ),
    )

    sort_by_name(list_page)

    expect(list_page.get_by_role("heading", name="Server broke")).to_be_visible()
    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=asc"))


@FIREFOX_KEEPS_THE_PAGE
def test_sort_without_network_shows_the_browser_error(list_page: Page) -> None:
    list_page.route("**/admin/user/list?sortBy=*", lambda route: route.abort())

    sort_by_name(list_page)

    # Like any failed page load, not a list that silently stays the same.
    expect(list_page.get_by_role("table")).to_have_count(0)


def hold_requests(page: Page, url: str | re.Pattern[str]) -> list[Route]:
    """Keep requests to ``url`` waiting until the test lets them go."""
    held: list[Route] = []
    page.route(url, lambda route: held.append(route))
    return held


def wait_for_held(page: Page, held: list[Route], count: int) -> None:
    for _ in range(250):
        if len(held) >= count:
            return
        page.wait_for_timeout(20)
    raise AssertionError(f"expected {count} held requests, got {len(held)}")


@FIREFOX_KEEPS_THE_PAGE
def test_sort_without_network_after_an_export(list_page: Page) -> None:
    list_page.get_by_role("link", name="Export").click()
    with list_page.expect_download():
        list_page.get_by_role("link", name="CSV", exact=True).click()
    list_page.route("**/admin/user/list?sortBy=*", lambda route: route.abort())

    sort_by_name(list_page)

    expect(list_page.get_by_role("table")).to_have_count(0)


@FIREFOX_KEEPS_THE_PAGE
def test_sort_failing_after_an_export_during_it(list_page: Page) -> None:
    sort_requests: list[Route] = []

    def hold_the_first(route: Route) -> None:
        if sort_requests:
            route.abort()  # The fallback page load fails too.
        else:
            sort_requests.append(route)

    list_page.route("**/admin/user/list?sortBy=*", hold_the_first)
    sort_by_name(list_page)
    wait_for_held(list_page, sort_requests, 1)
    list_page.get_by_role("link", name="Export").click()
    with list_page.expect_download():
        list_page.get_by_role("link", name="CSV", exact=True).click()
    list_page.wait_for_timeout(1500)

    sort_requests[0].abort()

    expect(list_page.get_by_role("table")).to_have_count(0)


def test_last_of_two_quick_clicks_wins(list_page: Page) -> None:
    set_page_size(list_page, 2)
    expect_names(list_page, ["alice", "bob"])

    held = hold_requests(list_page, re.compile(r"page=[23]"))
    pagination(list_page).get_by_role("link", name="2", exact=True).click()
    wait_for_held(list_page, held, 1)
    pagination(list_page).get_by_role("link", name="3", exact=True).click()
    wait_for_held(list_page, held, 2)

    # Release page 2 first: without hx-sync it would answer first, replace the
    # list that page 3 targets, and win. With it, page 2 is already cancelled.
    for route in held:
        route.continue_()
        list_page.wait_for_timeout(300)

    expect_names(list_page, ["broken"])
    expect(list_page).to_have_url(re.compile(r"page=3"))


def test_edit_link_while_a_sort_is_loading(list_page: Page) -> None:
    held = hold_requests(list_page, "**/admin/user/list?sortBy=*")
    sort_by_name(list_page)
    wait_for_held(list_page, held, 1)

    row(list_page, "bob").get_by_role("link", name="Edit").click()

    expect(list_page).to_have_url(re.compile(r"/edit/2"))
    list_page.wait_for_timeout(500)
    expect(list_page).to_have_url(re.compile(r"/edit/2"))


def test_search_typed_just_before_a_sort_is_dropped(list_page: Page) -> None:
    list_page.get_by_role("textbox", name=re.compile(r"^Search")).press_sequentially(
        "bo"
    )
    sort_by_name(list_page)
    expect(list_page).to_have_url(re.compile(r"sortBy=name&sort=asc"))
    expect_names(list_page, ["alice", "bob", "broken", "carol", "protected"])

    # The search would have run one second after the last key.
    list_page.wait_for_timeout(1500)
    expect(list_page).not_to_have_url(re.compile(r"search="))
    expect_names(list_page, ["alice", "bob", "broken", "carol", "protected"])


def test_clicking_the_current_page_adds_no_history_entry(list_page: Page) -> None:
    set_page_size(list_page, 2)
    pagination(list_page).get_by_role("link", name="next").click()
    expect(list_page).to_have_url(re.compile(r"page=2"))

    for _ in range(2):
        with new_list(list_page):
            pagination(list_page).get_by_role("link", name="2", exact=True).click()
    # The current page size, too.
    with new_list(list_page):
        set_page_size(list_page, 2)
    expect_names(list_page, ["carol", "protected"])

    list_page.go_back()
    expect(list_page).not_to_have_url(re.compile(r"page=2"))
    expect_names(list_page, ["alice", "bob"])


def test_keyboard_focus_stays_on_the_clicked_link(list_page: Page) -> None:
    set_page_size(list_page, 2)
    expect_names(list_page, ["alice", "bob"])

    next_link = pagination(list_page).get_by_role("link", name="next")
    next_link.focus()
    list_page.keyboard.press("Enter")
    expect_names(list_page, ["carol", "protected"])
    expect(next_link).to_be_focused()

    name_link = list_page.get_by_role("columnheader").get_by_role("link", name="Name")
    name_link.focus()
    list_page.keyboard.press("Enter")
    expect(list_page).to_have_url(re.compile(r"sortBy=name"))
    expect(name_link).to_be_focused()


def test_screen_readers_hear_about_a_page_change(list_page: Page) -> None:
    set_page_size(list_page, 2)
    expect(list_page.get_by_role("status")).to_have_text("Showing 1 to 2 of 5 items")

    pagination(list_page).get_by_role("link", name="next").click()

    expect(list_page.get_by_role("status")).to_have_text("Showing 3 to 4 of 5 items")
