"""The admin pages on phone and tablet sized screens."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

PHONE = {"width": 390, "height": 844}
#: Wider than Bootstrap's ``sm`` breakpoint, narrower than ``md``.
LARGE_PHONE = {"width": 700, "height": 900}
TABLET = {"width": 900, "height": 1200}
#: Bootstrap's ``lg`` breakpoint. Filters stay open from here up.
LG = {"width": 992, "height": 900}


def page_overflows(page: Page) -> bool:
    """Whether the page scrolls sideways."""
    return page.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    )


@pytest.mark.parametrize("size", [PHONE, LARGE_PHONE], ids=["phone", "large-phone"])
def test_menu_is_collapsed_behind_a_toggle(page: Page, size: dict[str, int]) -> None:
    page.set_viewport_size(size)
    page.goto("/admin/user/list")
    menu_link = page.get_by_role("navigation").get_by_role("link", name="Users")

    expect(menu_link).to_be_hidden()
    assert not page_overflows(page)

    page.get_by_role("button", name="Toggle navigation").click()
    expect(menu_link).to_be_visible()
    assert not page_overflows(page)


@pytest.mark.parametrize(
    ("size", "min_table_width"),
    [(PHONE, 300), (TABLET, 500)],
    ids=["phone", "tablet"],
)
def test_filters_do_not_squeeze_the_table(
    page: Page, size: dict[str, int], min_table_width: int
) -> None:
    page.set_viewport_size(size)
    page.goto("/admin/user/list")
    filters = page.get_by_role("heading", name="Filters")
    table = page.get_by_role("table")
    expect(filters).to_be_visible()

    filters_box = filters.bounding_box()
    table_box = table.bounding_box()
    assert filters_box is not None and table_box is not None
    # The filters sit above the table instead of taking width from it.
    assert filters_box["y"] < table_box["y"]
    assert table_box["width"] > min_table_width
    assert not page_overflows(page)


def test_filters_collapse_below_lg(page: Page) -> None:
    page.set_viewport_size(PHONE)
    page.goto("/admin/user/list")
    filters = page.locator("#filter-sidebar-body")
    expect(filters).to_be_hidden()

    page.get_by_role("button", name="Filters").click()
    expect(filters).to_be_visible()

    page.set_viewport_size(LG)
    page.goto("/admin/user/list")
    expect(page.locator("#filter-sidebar-body")).to_be_visible()


def test_several_pages_keep_the_table_on_screen(page: Page, many_users: None) -> None:
    page.set_viewport_size(PHONE)
    page.goto("/admin/user/list")
    table = page.get_by_role("table")
    table_box = table.bounding_box()
    assert table_box is not None
    # The table starts on screen instead of below the filter card.
    assert 0 <= table_box["y"] < PHONE["height"]
    expect(
        page.locator(".pagination").get_by_role("link", name="4", exact=True)
    ).to_be_visible()
    assert not page_overflows(page)
