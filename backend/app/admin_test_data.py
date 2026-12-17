"""Control Center DF-02 — the Test data page: accounts that look like test accounts, with why,
and the accounts and listings already marked. A person marks or unmarks each one (audited);
reports leave out everything that belongs to a marked account or listing."""

# ruff: noqa: E501  (inline HTML/CSS template lines)
from __future__ import annotations

import uuid

from jinja2 import Environment
from sqladmin import BaseView, expose
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from app.admin_listing import _STYLE, is_full_admin
from app.core.db import session_scope
from app.core.errors import AppError
from app.models import Property
from app.models.identity import User
from app.services import test_data_service

_env = Environment(autoescape=True)

_PAGE = _env.from_string(
    """<!doctype html><html><head><meta charset="utf-8"><title>Test data</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>"""
    + _STYLE
    + """ .scroll{overflow-x:auto} form.inline{display:inline}</style></head><body><div class="wrap">
<div class="top"><div><div class="muted"><a href="/admin/">&larr; Admin home</a></div><h1>Test data</h1>
<p class="lead">Accounts and listings marked here are test data: reports leave out everything they
did. Nothing is marked by itself: the list below only suggests accounts, with the reason.</p></div></div>
{% if message %}<div class="{{ 'err' if error else 'ok' }}">{{ message }}</div>{% endif %}
<div class="card scroll"><h2>Suggested accounts ({{ candidates|length }})</h2>
{% if candidates %}<table><tr><th>Account</th><th>Why</th><th>Joined</th><th></th></tr>
{% for c in candidates %}<tr><td><a href="/admin/user/details/{{ c.user_id }}">{{ c.email }}</a><div class="muted">{{ c.name or '' }}</div></td>
<td>{% for r in c.reasons %}<div>{{ r }}</div>{% endfor %}</td>
<td class="muted">{{ c.created_at.strftime('%Y-%m-%d') if c.created_at else '' }}</td>
<td><form class="inline" method="post"><input type="hidden" name="kind" value="user"><input type="hidden" name="id" value="{{ c.user_id }}">
<button type="submit" name="value" value="1" onclick="return confirm('Mark this account as a test account? Reports will leave out everything it did.')">Mark as test</button></form></td></tr>{% endfor %}</table>
{% else %}<p class="muted">No account looks like a test account.</p>{% endif %}</div>
<div class="card scroll"><h2>Suggested listings ({{ prop_candidates|length }})</h2>
{% if prop_candidates %}<table><tr><th>Listing</th><th>Why</th><th>Real members holding units</th><th></th></tr>
{% for p in prop_candidates %}<tr><td><a href="/admin/listing/{{ p.id }}">{{ p.title }}</a><div class="muted">{{ p.slug or '' }}</div></td>
<td>{% for r in p.reasons %}<div>{{ r }}</div>{% endfor %}</td>
<td>{% if p.members %}<strong>{{ p.members }}</strong> <span class="muted">their units on it would leave the reports</span>{% else %}<span class="muted">none</span>{% endif %}</td>
<td><form class="inline" method="post"><input type="hidden" name="kind" value="property"><input type="hidden" name="id" value="{{ p.id }}">
<button type="submit" name="value" value="1" onclick="return confirm('Mark this listing as a test listing? Reports will leave out everything on it.')">Mark as test</button></form></td></tr>{% endfor %}</table>
{% else %}<p class="muted">No listing looks like a demo.</p>{% endif %}</div>
<div class="card scroll"><h2>Test accounts ({{ users|length }})</h2>
{% if users %}<table>{% for u in users %}<tr><td><a href="/admin/user/details/{{ u.id }}">{{ u.email }}</a></td>
<td><form class="inline" method="post"><input type="hidden" name="kind" value="user"><input type="hidden" name="id" value="{{ u.id }}">
<button type="submit" name="value" value="0">Not test</button></form></td></tr>{% endfor %}</table>
{% else %}<p class="muted">None marked.</p>{% endif %}</div>
<div class="card scroll"><h2>Test listings ({{ props|length }})</h2>
{% if props %}<table>{% for p in props %}<tr><td><a href="/admin/listing/{{ p.id }}">{{ p.title }}</a>{% if p.sample %} <span class="badge draft">Sample listing</span>{% endif %}</td>
<td>{% if not p.sample %}<form class="inline" method="post"><input type="hidden" name="kind" value="property"><input type="hidden" name="id" value="{{ p.id }}">
<button type="submit" name="value" value="0">Not test</button></form>{% endif %}</td></tr>{% endfor %}</table>
{% else %}<p class="muted">None marked.</p>{% endif %}
<p class="muted">A sample listing is always test data. Mark another listing as test from its row in Properties (action "Mark as test data").</p></div>
</div></body></html>"""
)


def _actor(request: Request) -> uuid.UUID | None:
    actor = request.session.get("admin_id")
    return uuid.UUID(actor) if actor else None


async def set_flags(request: Request, *, kind: str, ids: list[str], value: bool) -> str | None:
    """Mark / unmark accounts or listings. Returns an error message, or None."""
    setter = {
        "user": test_data_service.set_user_test,
        "property": test_data_service.set_property_test,
    }.get(kind)
    if setter is None:
        return "Unknown kind."
    key = "user_id" if kind == "user" else "property_id"
    ip = request.client.host if request.client else None
    error = None
    for raw in ids:
        try:
            async with session_scope() as session:
                await setter(
                    session, **{key: uuid.UUID(raw)}, value=value, actor_id=_actor(request), ip=ip
                )
        except ValueError:
            error = "Not a valid id."
        except AppError as exc:
            error = exc.message
    return error


class TestDataView(BaseView):
    name = "Test data"
    icon = "fa-solid fa-flask"

    def is_visible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id")) and is_full_admin(request)

    def is_accessible(self, request: Request) -> bool:
        return bool(request.session.get("admin_id")) and is_full_admin(request)

    @expose("/test-data", methods=["GET", "POST"], identity="test-data")
    async def page(self, request: Request):
        if not request.session.get("admin_id"):
            return RedirectResponse("/admin/login", status_code=302)
        if not is_full_admin(request):
            return HTMLResponse("Forbidden", status_code=403)
        message, error = "", False
        if request.method == "POST":
            form = await request.form()
            value = str(form.get("value")) == "1"
            problem = await set_flags(
                request,
                kind=str(form.get("kind") or ""),
                ids=[str(form.get("id") or "")],
                value=value,
            )
            if problem:
                message, error = problem, True
            else:
                return RedirectResponse("/admin/test-data", status_code=303)
        async with session_scope() as session:
            candidates = await test_data_service.user_candidates(session)
            prop_candidates = await test_data_service.property_candidates(session)
            users = (
                await session.execute(
                    select(User.id, User.email).where(User.is_test.is_(True)).order_by(User.email)
                )
            ).all()
            props = [
                {
                    "id": p.id,
                    "title": p.title,
                    "sample": isinstance(p.content, dict) and p.content.get("sample") is True,
                }
                for p in (
                    await session.execute(
                        select(Property).where(Property.is_test.is_(True)).order_by(Property.title)
                    )
                ).scalars()
            ]
        html = _PAGE.render(
            candidates=candidates,
            prop_candidates=prop_candidates,
            users=users,
            props=props,
            message=message,
            error=error,
        )
        return HTMLResponse(html, status_code=400 if error else 200)


TEST_DATA_VIEWS = (TestDataView,)
