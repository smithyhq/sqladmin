from logging import getLogger

from wtforms import Form

logger = getLogger(__name__)


class SQLAdminException(Exception):
    pass


class InvalidModelError(SQLAdminException):
    pass


class NoConverterFound(SQLAdminException):
    pass


class ModelValidationError(SQLAdminException):
    """Reject a create or edit from ``ModelView.on_model_change``.

    Raise it from ``on_model_change`` to stop the save and show the messages
    on the re-rendered form, which is returned with status 400.

    Positional arguments are form-level messages, shown above the form.
    Keyword arguments map a model attribute name to a message shown under
    that field. A keyword that matches no field on the form is shown as a
    form-level ``"name: message"`` instead, so no message is lost. With no
    arguments, a generic ``"Validation error"`` is shown.

    Usage::

        ModelValidationError("Form-wide error message")
        ModelValidationError(name="Field-level error message")
        ModelValidationError("Form error", name="Name error", email="Email error")

    Do not confuse it with ``wtforms.ValidationError``, which is meant for
    form field validators and is not handled by this hook.

    Only meaningful in ``on_model_change``: it runs before the database
    commit. ``after_model_change`` runs after the commit, so raising it there
    still shows the messages, but the row is already saved.
    """

    def __init__(self, *form_errors: str, **field_errors: str) -> None:
        super().__init__(
            *form_errors,
            *(f"{name}: {error}" for name, error in field_errors.items()),
        )
        self.form_errors = form_errors
        self.field_errors = field_errors

    def enrich_form(self, form: Form) -> None:
        """Add the stored messages to ``form``.

        Field-level messages go to the matching field's ``errors``. Model
        attribute names that WTForms reserves (``data``, ``errors`` and so on)
        are looked up under their renamed form field (``data_``). Messages for
        names that match no field are added to ``form.form_errors``.
        """
        # Imported here: sqladmin.forms imports from this module.
        from sqladmin.forms import WTFORMS_ATTRS

        form_errors = list(self.form_errors)
        for field_name, error in self.field_errors.items():
            form_field_name = WTFORMS_ATTRS.get(field_name, field_name)
            if form_field_name not in form:
                logger.warning(
                    "ModelValidationError: no form field named %r", field_name
                )
                form_errors.append(f"{field_name}: {error}")
                continue
            field = form[form_field_name]
            field.errors = [*field.errors, error]

        if not form_errors and not self.field_errors:
            form_errors.append("Validation error")

        form.form_errors = [*form.form_errors, *form_errors]


class ImproperlyConfigured(SQLAdminException, ValueError):
    """SQLAdmin was set up in a way that cannot work.

    Raised as soon as the mistake can be detected: usually when the view or
    backend is created, or on the first admin request when it depends on how
    the `Admin` was configured. Also a `ValueError`, so existing
    ``except ValueError`` handlers still work.
    """


class NewUploadRequired(SQLAdminException):
    """Save as new cannot copy a stored file, so that field needs a new upload.

    Raised when the column's storage cannot open the stored file or cannot
    name a copy of it. The edit form shows the message, and it is logged
    without a stack trace.
    """


class InvalidRelationshipError(ImproperlyConfigured):
    """A model has no relationship under the name SQLAdmin was told to use.

    Raised at startup when an RBAC model or view is misconfigured, e.g. when
    `DBAuthorizationBackend(groups_attr=...)` names a missing relationship.
    """


class PermissionEscalationError(SQLAdminException, PermissionError):
    """A group editor tried to grant a permission they may not grant.

    See `GroupAdmin.can_grant`.
    """
