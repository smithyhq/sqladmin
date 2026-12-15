"""What a user sees when their session ends while they use the list."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect


@pytest.fixture
def logged_in_list(page: Page, login_base_url: str) -> Page:
    page.goto(f"{login_base_url}/admin/user/list")
    page.get_by_role("textbox", name="Enter username").fill("admin")
    page.get_by_placeholder("Password").fill("secret")
    page.get_by_role("button", name="Login").click()
    page.goto(f"{login_base_url}/admin/user/list")
    expect(page.get_by_role("columnheader", name="Name")).to_be_visible()
    return page


def expect_login_page(page: Page) -> None:
    expect(page).to_have_url(re.compile(r"/admin/login$"))
    expect(page.get_by_role("button", name="Login")).to_be_visible()
    expect(page.get_by_role("table")).to_have_count(0)


def test_sort_after_the_session_expired_opens_the_login_page(
    logged_in_list: Page,
) -> None:
    logged_in_list.context.clear_cookies()

    logged_in_list.get_by_role("columnheader").get_by_role("link", name="Name").click()

    expect_login_page(logged_in_list)


def test_redirect_from_outside_the_admin_opens_the_login_page(
    logged_in_list: Page, login_base_url: str
) -> None:
    # A proxy or middleware in front of the admin answers with a redirect.
    logged_in_list.route(
        "**/admin/user/list?sortBy=*",
        lambda route: route.fulfill(
            status=302, headers={"Location": f"{login_base_url}/admin/login"}
        ),
    )

    logged_in_list.get_by_role("columnheader").get_by_role("link", name="Name").click()

    expect_login_page(logged_in_list)


def test_backend_page_after_a_sort_is_shown_as_a_page(
    logged_in_list: Page, login_base_url: str
) -> None:
    # A custom authenticate() that answers with its own page, not a redirect.
    logged_in_list.context.add_cookies(
        [{"name": "locked", "value": "1", "url": login_base_url}]
    )

    logged_in_list.get_by_role("columnheader").get_by_role("link", name="Name").click()

    expect(
        logged_in_list.get_by_role("heading", name="Your account is locked")
    ).to_be_visible()
    expect(logged_in_list).to_have_url(re.compile(r"sortBy=name&sort=asc"))
