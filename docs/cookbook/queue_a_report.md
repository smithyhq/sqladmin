# Queue a report from a POST action

An operator opens a payment and clicks **Match invoices**. The search might
take a few minutes. Save the request, redirect to a status URL and let a
worker do the search. The operator can close the tab and check the same URL
later.

## Add the action to the details page

Use this mixin before `ModelView` on your existing read-only payment view.
This example assumes [authentication](../authentication.md), positive
integer user and payment IDs, and the default `admin` mount name. Keep the
app's CSRF protection on the POST.

Supply two async methods on the view. `save_match(payment)` saves a snapshot
of the approved amounts under a unique `(owner_id, payment_id)` key. A
second call with the same input returns the existing job. `read_match(payment)`
returns its JSON-compatible status or `None`. Reject a changed snapshot on
both paths. Here approved payments are immutable and a correction gets a
new ID.

```python
import re

from sqladmin import action, expose
from sqladmin.authentication import get_current_user_id
from sqladmin.authorization import custom_action
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse


class PaymentReports:
    async def payment_for_report(self, request, pk):
        owner = get_current_user_id(request)
        if type(owner) is not int or owner <= 0:
            raise HTTPException(403)
        if not re.fullmatch(r"[1-9][0-9]{0,18}", pk) or int(pk) >= 2**63:
            raise HTTPException(400)

        grant = custom_action("match")
        if not self.can_view_details or not self.has_permission(request, grant):
            raise HTTPException(403)

        # The details query expects pk in the path, even on the action route.
        params = dict(request.path_params, identity=self.identity, pk=pk)
        details = Request(dict(request.scope, path_params=params))
        row = await self.get_object_for_details(details)
        if (
            row is None
            or row.id != int(pk)
            or row.owner_id != owner
            or not await self.check_can_view_details(details, row)
            or not self.has_permission(request, grant, row)
        ):
            raise HTTPException(404)
        if not row.approved_revision:
            raise HTTPException(403)
        return row

    @action(name="match", label="Match invoices", method="POST", add_in_list=False)
    async def match_invoices(self, request):
        keys = request.query_params.getlist("pks")
        if len(keys) != 1:
            raise HTTPException(400)
        row = await self.payment_for_report(request, keys[0])
        await self.save_match(row)
        url = request.url_for(f"admin:view-{self.identity}-match_status", pk=keys[0])
        return RedirectResponse(url, status_code=303)

    @expose("/matches/{pk}")
    async def match_status(self, request):
        row = await self.payment_for_report(request, request.path_params["pk"])
        status = await self.read_match(row)
        if status is None:
            raise HTTPException(404)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})
```

The action receives `pks` in the query string even on POST. Hiding the list
button doesn't stop a caller sending several keys. The checks above reject
both `?pks=7,8` and `?pks=7&pks=8`. Loading the payment through the details
query preserves the view's row filters. Check [permissions](../authorization.md)
again on GET because a bookmarked URL can outlive the operator's access.

## Try it

Stop the worker, click twice and check for one queued report. Restart the app
and follow the same URL. Start the worker and refresh to see the result.
Revoke access to the payment and check that neither URL returns the report.

The [runnable FastAPI example](https://github.com/primitivesystemsdev/examples/tree/e36308087bb771b981ed885bad4a60ef27cb6a8e/python/sqladmin_reports)
includes a SQLite queue, a separate worker and a test for a lost redirect.
