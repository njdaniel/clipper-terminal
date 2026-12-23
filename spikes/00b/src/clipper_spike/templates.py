"""D37 prototype (draft issue E2, part): chart templates, named sets of indicators and their styles.

A template is workspace state like a chart: saved, listed and deleted by any window, the CLI or an agent, each with
its own revision (a stale change is a `conflict`). Applying one is an ordinary chart change (indicators and styles
together) under the chart's own revision, so it is done by the caller, not here. Changes append to the workspace
change log under the key `templates`, so open windows refresh their menus. Throwaway prototype (informs Epic 07).
"""
from __future__ import annotations

import json
import re
import time

from . import workspace
from .workspace import WorkspaceError

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}")
MAX_TEMPLATES = 100
LOG_KEY = "templates"


def init_db(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS ws_templates(
        name TEXT PRIMARY KEY, indicators TEXT NOT NULL, styles TEXT NOT NULL, revision INTEGER NOT NULL,
        updated REAL NOT NULL, updated_by TEXT NOT NULL)""")


def check_name(name) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise WorkspaceError(400, "bad_template_name",
                             detail="1-40 letters, digits, space, _ . - (starting with a letter or digit)")
    return name


def _row(r) -> dict:
    return {"name": r[0], "indicators": json.loads(r[1]), "styles": json.loads(r[2]), "revision": r[3],
            "updated": r[4], "updated_by": r[5]}


def _log(c, revision: int, actor: str, fields: dict, at: float) -> int:
    return c.execute("INSERT INTO ws_changes(chart_id, revision, actor, fields, at) VALUES (?,?,?,?,?)",
                     (LOG_KEY, revision, actor, json.dumps(fields), at)).lastrowid


def _tx(c, fn):
    c.execute("BEGIN IMMEDIATE")
    try:
        out = fn()
        c.execute("COMMIT")
        return out
    except BaseException:
        c.execute("ROLLBACK")
        raise


def _content(indicators, styles) -> tuple[list[str], dict]:
    v = workspace.validate({"indicators": indicators if indicators is not None else [],
                            "styles": styles if styles is not None else {}})
    inds = v["indicators"]
    if not inds:
        raise WorkspaceError(400, "bad_template", detail="a template needs at least one indicator")
    # styles for indicators the template does not have would never show: refuse rather than keep them silently
    extra = sorted(set(v["styles"]) - set(inds))
    if extra:
        raise WorkspaceError(400, "bad_styles", detail=f"styles for indicators not in the template: {extra}")
    return inds, v["styles"]


def list_all(c) -> dict:
    rows = c.execute("SELECT name, indicators, styles, revision, updated, updated_by FROM ws_templates "
                     "ORDER BY name COLLATE NOCASE").fetchall()
    return {"templates": [_row(r) for r in rows]}


def get(c, name: str) -> dict:
    check_name(name)
    r = c.execute("SELECT name, indicators, styles, revision, updated, updated_by FROM ws_templates WHERE name=?",
                  (name,)).fetchone()
    if r is None:
        raise WorkspaceError(404, "unknown_template", name=name)
    return _row(r)


def save(c, name, indicators, styles, expected_revision, actor: str) -> dict:
    """Create (expected_revision None) or replace (the revision it has now) a template."""
    check_name(name)
    inds, sty = _content(indicators, styles)

    def run():
        r = c.execute("SELECT name, indicators, styles, revision, updated, updated_by FROM ws_templates WHERE name=?",
                      (name,)).fetchone()
        now = time.time()
        if r is None:
            if expected_revision is not None:
                raise WorkspaceError(404, "unknown_template", name=name)
            if c.execute("SELECT COUNT(*) FROM ws_templates").fetchone()[0] >= MAX_TEMPLATES:
                raise WorkspaceError(400, "too_many_templates", limit=MAX_TEMPLATES)
            c.execute("INSERT INTO ws_templates VALUES (?,?,?,?,?,?)",
                      (name, json.dumps(inds), json.dumps(sty), 1, now, actor))
            rev = 1
        else:
            cur = _row(r)
            if expected_revision != cur["revision"]:
                raise WorkspaceError(409, "conflict", current=cur,
                                     detail="exists: pass its revision to replace it" if expected_revision is None
                                     else "changed since you read it")
            rev = cur["revision"] + 1
            c.execute("UPDATE ws_templates SET indicators=?, styles=?, revision=?, updated=?, updated_by=? WHERE name=?",
                      (json.dumps(inds), json.dumps(sty), rev, now, actor, name))
        _log(c, rev, actor, {"template": name}, now)
        return get(c, name)
    return _tx(c, run)


def delete(c, name, expected_revision, actor: str) -> dict:
    check_name(name)

    def run():
        cur = get(c, name)
        if expected_revision != cur["revision"]:
            raise WorkspaceError(409, "conflict", current=cur)
        c.execute("DELETE FROM ws_templates WHERE name=?", (name,))
        _log(c, cur["revision"] + 1, actor, {"template": name, "deleted": True}, time.time())
        return {"name": name, "deleted": True}
    return _tx(c, run)
