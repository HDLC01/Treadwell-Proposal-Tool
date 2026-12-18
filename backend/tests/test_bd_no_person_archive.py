"""No BD module reads a PERSON's archive any more (#1017, spec #1009; GLOSSARY.md "Archived account").

Archive is the company's since migration 028 (companies.archived_at); contacts.archived_at is inert, and a
reader of it on the table would treat everyone as live. The contact summary view's archived_at reads the
company's, so `cs.archived_at` (the view) and `co.archived_at` (companies) are the only ways in.

The scan reads every string literal of every BD module (a SQL fragment joined with + is several literals,
so each is checked on its own and as the run it makes with its neighbours) and fails on archived_at:
  * qualified by an alias of the contacts TABLE (c, c2, c3, ...; `contacts.`), or
  * unqualified in SQL that reads the contacts table (FROM / JOIN / UPDATE contacts, not contacts_summary).
The migrations and the cut-over copy (bd/ops/cutover.py, which carries the old app's per-person archive
both ways) are the two places allowed to name it.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

BD = Path(__file__).resolve().parents[1] / "bd"
ALLOWED = {BD / "ops" / "cutover.py"}

PERSON_ALIAS = re.compile(r"(?<![\w.])(?:c\d*|contacts)\.archived_at\b")
READS_CONTACTS = re.compile(r"\b(?:from|join|update)\s+contacts\b(?!_summary)(?!\s+(?:as\s+)?(?:cs|co)\b)", re.I)
UNQUALIFIED = re.compile(r"(?<![\w.\"'])archived_at\b(?!\s*[=:]\s*%)")


def _strings(tree) -> list:
    """Every string literal, and every run of literals joined by + (one SQL statement built in pieces)."""
    out = []

    def flat(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            a, b = flat(node.left), flat(node.right)
            return (a or "") + " " + (b or "") if (a is not None or b is not None) else None
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
        elif isinstance(node, ast.BinOp):
            s = flat(node)
            if s:
                out.append(s)
    return out


def _offences(path: Path) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = []
    for s in _strings(tree):
        if PERSON_ALIAS.search(s):
            bad.append(s.strip()[:120])
        elif READS_CONTACTS.search(s) and UNQUALIFIED.search(s):
            bad.append(s.strip()[:120])
    return bad


def test_no_bd_module_reads_a_persons_archive():
    found = {}
    for path in sorted(BD.rglob("*.py")):
        if path in ALLOWED or "migrations" in path.parts:
            continue
        bad = _offences(path)
        if bad:
            found[str(path.relative_to(BD))] = bad
    assert found == {}, "these read contacts.archived_at; read the company's (co.archived_at or the view): %r" % found


def test_the_scan_catches_a_person_archive_read():
    """The scan itself: each way of reading the person's archive is caught; the view's and the company's are not."""
    def caught(src):
        return bool(_offences_of(src))
    assert caught('q = "select c.id from contacts c where c.archived_at is null"')
    assert caught('q = "select 1 from contacts c2 where " + "c2.archived_at is null"')
    assert caught('q = "select id, archived_at from contacts where company_id = %s"')
    assert caught('q = ("select count(*) from contacts where company_id = %s" " and archived_at is null")')
    assert caught('q = "update contacts set company_id = %s where company_id = %s returning id, archived_at"')
    assert not caught('q = "select cs.id from contacts_summary cs where cs.archived_at is null"')
    assert not caught('q = "select c.id from contacts c join companies co on co.id = c.company_id where co.archived_at is null"')
    assert not caught('q = "select * from contacts_summary where owner_id = %s and archived_at is null"')


def _offences_of(src: str) -> list:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "m.py"
        p.write_text(src, encoding="utf-8")
        return _offences(p)
