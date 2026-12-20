"""A repeated click on a request-sending button sends only one request."""

from __future__ import annotations

from playwright.sync_api import Locator, Page, expect

COUNT_SUBMITS = """
() => {
  window.__submits = 0;
  document.querySelector('form').addEventListener('submit', (event) => {
    event.preventDefault();
    window.__submits += 1;
  });
}
"""


def confirm_dialog(page: Page, name: str) -> Locator:
    """Open the delete dialog from a row and return it."""
    row = page.get_by_role("row").filter(
        has=page.get_by_role("cell", name=name, exact=True)
    )
    row.get_by_role("link", name="Delete").click()
    dialog = page.get_by_role("dialog").filter(has_text="Please confirm")
    expect(dialog).to_be_visible()
    return dialog


def test_double_click_on_save_submits_once(page: Page) -> None:
    page.goto("/admin/user/create")
    page.get_by_label("Name").fill("dave")
    page.evaluate(COUNT_SUBMITS)

    save = page.get_by_role("button", name="Save", exact=True)
    save.dblclick()

    expect(save).to_have_attribute("data-once-locked", "")
    assert page.evaluate("window.__submits") == 1


def test_save_button_is_unlocked_when_the_form_is_invalid(page: Page) -> None:
    # Make a field invalid so the browser cancels the submission, then check
    # the lock is released instead of leaving the button dead.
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

    save = page.get_by_role("button", name="Save", exact=True)
    save.click()

    expect(save).not_to_have_attribute("data-once-locked", "")


def test_delete_button_is_reusable_after_a_failed_delete(list_page: Page) -> None:
    dialog = confirm_dialog(list_page, "broken")
    dialog.get_by_role("button", name="Delete").click()
    expect(list_page.get_by_role("alert")).to_be_visible()

    dialog = confirm_dialog(list_page, "bob")
    dialog.get_by_role("button", name="Delete").click()

    expect(
        list_page.get_by_role("row").filter(
            has=list_page.get_by_role("cell", name="bob", exact=True)
        )
    ).to_have_count(0)
