"""A repeated submission of the same form sends only one request."""

from __future__ import annotations

from playwright.sync_api import Page, expect
from sqlalchemy.orm import sessionmaker

from .conftest import User


def count_create_posts(page: Page) -> list[str]:
    """Count real POST requests to the create endpoint from now on."""
    posts: list[str] = []

    def on_request(request) -> None:  # type: ignore[no-untyped-def]
        if request.method == "POST" and "/admin/user/create" in request.url:
            posts.append(request.url)

    page.on("request", on_request)
    return posts


def rows_named(page: Page, name: str):
    return page.get_by_role("row").filter(
        has=page.get_by_role("cell", name=name, exact=True)
    )


def saved_rows(session_maker: sessionmaker, name: str) -> int:
    with session_maker() as session:
        return session.query(User).filter(User.name == name).count()


def click_twice(page: Page, first_value: str, second_value: str, delay_ms: int) -> None:
    """Click one submit button, then another one while the first is in flight."""
    page.evaluate(
        """
        ([firstValue, secondValue, delay]) => {
          const buttons = document.querySelectorAll('input[type="submit"]');
          const byValue = (value) =>
            [...buttons].find((button) => button.value === value);
          byValue(firstValue).click();
          setTimeout(() => byValue(secondValue).click(), delay);
        }
        """,
        [first_value, second_value, delay_ms],
    )


def test_double_click_on_save_submits_once(
    page: Page, session_maker: sessionmaker
) -> None:
    page.goto("/admin/user/create")
    page.get_by_label("Name").fill("slow")
    posts = count_create_posts(page)

    # The server needs ~1s to insert, so the second click arrives while the
    # first request is still running.
    click_twice(page, "Save", "Save", 300)

    # A successful create lands on the list page with exactly one new row.
    expect(rows_named(page, "slow")).to_have_count(1)
    page.wait_for_load_state("networkidle")
    assert len(posts) == 1
    assert saved_rows(session_maker, "slow") == 1


def test_clicking_two_save_buttons_submits_once(
    page: Page, session_maker: sessionmaker
) -> None:
    page.goto("/admin/user/create")
    page.get_by_label("Name").fill("slow")
    posts = count_create_posts(page)

    # Click a second save button after 300 ms, while the slow insert is still
    # running: the form lock must cancel that submission.
    click_twice(page, "Save", "Save and add another", 300)

    expect(rows_named(page, "slow")).to_have_count(1)
    page.wait_for_load_state("networkidle")
    assert len(posts) == 1
    assert saved_rows(session_maker, "slow") == 1


def test_form_is_not_locked_when_the_form_is_invalid(page: Page) -> None:
    # Make a field invalid so the browser cancels the submission before the
    # submit event fires, then check the form was never locked.
    page.goto("/admin/user/create")
    page.evaluate(
        """
        () => {
          const input = document.querySelector('input[name="name"]');
          input.required = true;
          input.value = '';
        }
        """
    )

    page.get_by_role("button", name="Save", exact=True).click()

    form = page.locator("form[data-once]")
    expect(form).not_to_have_attribute("data-once-locked", "")
