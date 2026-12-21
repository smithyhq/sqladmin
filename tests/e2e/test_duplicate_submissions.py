"""A repeated submission of the same form sends only one request."""

from __future__ import annotations

from playwright.sync_api import Page, expect


def count_create_posts(page: Page) -> list[str]:
    """Count real POST requests to the create endpoint from now on."""
    posts: list[str] = []

    def on_request(request) -> None:  # type: ignore[no-untyped-def]
        if request.method == "POST" and "/admin/user/create" in request.url:
            posts.append(request.url)

    page.on("request", on_request)
    return posts


def dave_rows(page: Page):
    return page.get_by_role("row").filter(
        has=page.get_by_role("cell", name="dave", exact=True)
    )


def test_double_click_on_save_submits_once(page: Page) -> None:
    page.goto("/admin/user/create")
    page.get_by_label("Name").fill("dave")
    posts = count_create_posts(page)

    page.get_by_role("button", name="Save", exact=True).dblclick()

    # A successful create lands on the list page with exactly one new row.
    expect(dave_rows(page)).to_have_count(1)
    page.wait_for_load_state("networkidle")
    assert len(posts) == 1


def test_clicking_two_save_buttons_submits_once(page: Page) -> None:
    page.goto("/admin/user/create")
    page.get_by_label("Name").fill("dave")
    posts = count_create_posts(page)

    # Click both buttons back to back, before the first submission navigates
    # away: the form lock must make the second click a no-op.
    page.evaluate(
        """
        () => {
          const buttons = document.querySelectorAll('input[type="submit"]');
          const byValue = (value) =>
            [...buttons].find((button) => button.value === value);
          byValue('Save').click();
          byValue('Save and add another').click();
        }
        """
    )

    expect(dave_rows(page)).to_have_count(1)
    page.wait_for_load_state("networkidle")
    assert len(posts) == 1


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
