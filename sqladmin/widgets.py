# mypy: disable-error-code="override"

import base64
import json
import logging
import mimetypes
from typing import TYPE_CHECKING, Any

from markupsafe import Markup, escape
from wtforms import Field, SelectFieldBase, widgets
from wtforms.widgets import html_params

if TYPE_CHECKING:
    from sqladmin.fields import AjaxSelectField

__all__ = [
    "AjaxSelect2Widget",
    "DatePickerWidget",
    "DateTimePickerWidget",
    "Select2TagsWidget",
]

logger = logging.getLogger(__name__)


class DatePickerWidget(widgets.TextInput):
    """
    Date picker widget.
    """

    def __call__(self, field: Field, **kwargs: Any) -> str:
        kwargs.setdefault("data-role", "datepicker")
        return super().__call__(field, **kwargs)


class DateTimePickerWidget(widgets.TextInput):
    """
    Datetime picker widget.
    """

    def __call__(self, field: Field, **kwargs: Any) -> str:
        kwargs.setdefault("data-role", "datetimepicker")
        return super().__call__(field, **kwargs)


class AjaxSelect2Widget(widgets.Select):
    def __init__(self, multiple: bool = False):
        self.multiple = multiple
        self.lookup_url = ""

    async def __call__(self, field: "AjaxSelectField", **kwargs: Any) -> Markup:
        kwargs.setdefault("data-role", "select2-ajax")
        kwargs.setdefault("data-url", field.loader.model_admin.ajax_lookup_url)

        allow_blank = getattr(field, "allow_blank", False)
        if allow_blank and not self.multiple:
            kwargs.setdefault("data-allow-blank", "1")

        kwargs.setdefault("id", field.id)
        kwargs.setdefault("type", "hidden")

        if self.multiple:
            result = []
            for value in field.data:
                try:
                    result.append(field.loader.format(value))
                    continue
                except Exception:
                    logger.debug(
                        "Fallback to format_by_pk for ajax value=%r",
                        value,
                        exc_info=True,
                    )

                try:
                    result_value = await field.loader.format_by_pk(value)
                    if result_value == {}:
                        continue
                    else:
                        result.append(result_value)
                except Exception:
                    logger.debug(
                        "Unable to resolve ajax value by pk for field=%s value=%r",
                        field.name,
                        value,
                        exc_info=True,
                    )

            kwargs.setdefault("data-json", json.dumps(result))
            kwargs.setdefault("multiple", "1")

        else:
            try:
                data = field.loader.format(field.data)
            except Exception:
                logger.debug(
                    "Fallback to format_by_pk for ajax field=%s value=%r",
                    field.name,
                    field.data,
                    exc_info=True,
                )
                try:
                    data = await field.loader.format_by_pk(field.data)
                    if data == {}:
                        data = None
                except Exception:
                    logger.debug(
                        "Unable to resolve ajax single value by pk for "
                        "field=%s value=%r",
                        field.name,
                        field.data,
                        exc_info=True,
                    )
                    data = None

            if data:
                kwargs.setdefault("data-json", json.dumps([data]))

        return Markup(f"<select {html_params(name=field.name, **kwargs)}></select>")  # nosec: markupsafe_markup_xss


class Select2TagsWidget(widgets.Select):
    def __call__(self, field: SelectFieldBase, **kwargs: Any) -> str:
        kwargs.setdefault("data-role", "select2-tags")
        kwargs.setdefault("data-json", json.dumps(field.data))
        kwargs.setdefault("multiple", "multiple")
        return super().__call__(field, **kwargs)


class FileInputWidget(widgets.FileInput):
    """
    File input widget with a clear button.

    On the edit page a stored file of at most ``preload_max_size`` bytes is
    embedded in the page and put in the input, as if the user picked it,
    when the user may also view the record's details. The widget itself never
    opens the file: the edit endpoint reads it off the event loop with
    :meth:`read_preload` and sets the bytes on the bound field as
    ``field.preload_content``. A custom edit endpoint or template that renders
    this widget must set that attribute too, or nothing is preloaded and only
    the path is shown. (It is not passed through ``render_kw``, because that
    dict is shared by every form built from the same form class, so the bytes
    would leak into other requests.)
    A larger file, or one its storage cannot read, is shown by its path only.
    Either way, an input the user leaves as it is keeps the stored file.

    The clear button empties the input. On an optional field it also asks to
    remove the stored file, through the ``<field_name>_checkbox`` form value.
    """

    preload_max_size = 256 * 1024

    def __call__(self, field: Field, **kwargs: Any) -> Markup:
        container_attrs: dict[str, Any] = {
            "class": "file-input-container",
            "data-role": "file-input-container",
        }
        current_value = Markup()

        stored = field.data if isinstance(field.data, str) and field.data else None
        if stored is not None:
            # An empty input keeps the stored file, so it is never required.
            kwargs["required"] = False
            current_value = Markup(
                '<div class="form-text mt-0 mb-1" data-role="file-current-value">'
                "Currently: {}</div>"
            ).format(str(stored))

            content = getattr(field, "preload_content", None)
            if content is not None and getattr(stored, "name", None):
                filename = str(getattr(stored, "name", ""))
                container_attrs["data-base64"] = base64.b64encode(content).decode()
                container_attrs["data-filename"] = filename
                container_attrs["data-mimetype"] = (
                    mimetypes.guess_type(filename)[0] or "application/octet-stream"
                )

        clear_flag = Markup()
        if not field.flags.required:
            # autocomplete="off" stops browsers that restore form state on
            # reload (e.g. Firefox) from bringing back a clear the page no
            # longer shows.
            clear_flag = Markup(
                '<input type="hidden" id="{}_checkbox" name="{}_checkbox" value="" '
                'autocomplete="off" data-role="clear-file-flag">'
            ).format(field.id, field.name)

        clear_button = Markup(
            '<button type="button" class="btn btn-outline-secondary" '
            'data-role="clear-file-input" title="Clear" aria-label="Clear">'
            '<i class="fa-solid fa-xmark"></i>'
            "</button>"
        )

        return Markup(
            "<div {attrs}>{current_value}"
            '<div class="input-group">{input_html}{clear_button}</div>'
            "{clear_flag}</div>"
        ).format(
            attrs=Markup(html_params(**container_attrs)),  # nosec: markupsafe_markup_xss
            current_value=current_value,
            input_html=super().__call__(field, **kwargs),
            clear_button=clear_button,
            clear_flag=clear_flag,
        )

    def read_preload(self, stored: Any) -> bytes | None:
        """
        The stored file's content to put in the input, or None when it is
        larger than ``preload_max_size`` or its storage cannot read it.

        This does blocking I/O, so call it in a worker thread.
        """

        # A stored file of a storage column, e.g. fastapi-storages' StorageFile.
        # A plain path string is not read.
        if not isinstance(stored, str) or not stored:
            return None
        if not callable(getattr(stored, "open", None)) or self.preload_max_size <= 0:
            return None
        # Preloading is best-effort: any storage error, whatever its type,
        # leaves the input empty instead of failing the edit page.
        try:
            # Skip files known to be too large without opening them.
            size = getattr(stored, "size", None)
            if isinstance(size, int) and size > self.preload_max_size:
                return None
            with stored.open() as f:  # type: ignore[attr-defined]
                content = f.read(self.preload_max_size + 1)
        except Exception:
            logger.debug("Cannot preload stored file %r", stored, exc_info=True)
            return None
        if len(content) > self.preload_max_size:
            return None
        return content


class BooleanInputWidget(widgets.CheckboxInput):
    """
    Render a checkbox.

    The ``checked`` HTML attribute is set if the field's data is a non-false value.
    """

    def __call__(self, field: Field, **kwargs: Any) -> Markup:
        if field.data:
            kwargs.setdefault("checked", True)

        template = Markup(
            '<div class="form-switch d-flex align-items-center h-100">{text}</div>'
        )

        return template.format(text=super().__call__(field, **kwargs))


class TextAreaWidget(widgets.TextArea):
    """
    Render a textarea that automatically resizes on input.
    """

    validation_attrs = ["required", "disabled", "readonly", "maxlength", "minlength"]

    def __call__(self, field: Field, **kwargs: Any) -> Markup:
        kwargs.setdefault("id", field.id)
        flags = getattr(field, "flags", {})
        for k in dir(flags):
            if k in self.validation_attrs and k not in kwargs:
                kwargs[k] = getattr(flags, k)

        class_ = kwargs.get("class")
        if getattr(field, "enable_autoresize", True) is True:
            class_ = " ".join(filter(None, (class_, "autoresize-textarea")))
            kwargs.setdefault("rows", "1")

        if class_:
            kwargs["class"] = class_

        if hasattr(field, "_value") and callable(field._value):
            kwargs["value"] = field._value()

        if getattr(field, "show_chars_count", True) is True:
            chars_count = '<div class="chars-count-label pt-1"></div>'
        else:
            chars_count = ""

        value = kwargs.pop("value", "")

        return Markup(
            f"<textarea {html_params(name=field.name, **kwargs)}>"
            f"{escape(value)}</textarea>" + chars_count
        )  # nosec: markupsafe_markup_xss
