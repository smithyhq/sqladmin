"""Sorting, paging and filtering the list page."""

from __future__ import annotations

import re
import time

from playwright.sync_api import Locator, Page, Route, expect

from .helpers import confirm, expect_rows, open_bulk_delete, row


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
    page.get_by_role("link", name=f"{size} / Page", exact=True).click()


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
    expect(list_page.get_by_text("Showing 1 to 2 of 5 items")).to_be_visible()


def test_go_through_the_pages(list_page: Page) -> None:
    set_page_size(list_page, 2)

    pagination(list_page).get_by_role("link", name="next").click()
    expect(list_page).to_have_url(re.compile(r"page=2"))
    expect_names(list_page, ["carol", "protected"])

    pagination(list_page).get_by_role("link", name="3", exact=True).click()
    expect_names(list_page, ["broken"])
    expect(list_page.get_by_text("Showing 5 to 5 of 5 items")).to_be_visible()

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


def test_sort_without_network_shows_the_browser_error(list_page: Page) -> None:
    list_page.route("**/admin/user/list?sortBy=*", lambda route: route.abort())

    sort_by_name(list_page)

    # Like any failed page load, not a list that silently stays the same.
    expect(list_page.get_by_role("table")).to_have_count(0)


def test_last_of_two_quick_clicks_wins(list_page: Page) -> None:
    set_page_size(list_page, 2)
    expect_names(list_page, ["alice", "bob"])

    def slow_page_2(route: Route) -> None:
        time.sleep(0.5)
        route.continue_()

    list_page.route("**/admin/user/list?*page=2*", slow_page_2)
    pagination(list_page).get_by_role("link", name="2", exact=True).click()
    pagination(list_page).get_by_role("link", name="3", exact=True).click()

    expect_names(list_page, ["broken"])
    list_page.wait_for_timeout(700)
    expect_names(list_page, ["broken"])
    expect(list_page).to_have_url(re.compile(r"page=3"))
