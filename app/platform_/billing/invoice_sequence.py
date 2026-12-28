"""``platform.next_invoice_seq_value(year)``: invoice numbers without runtime DDL.

Invoice numbers come from one Postgres sequence per year
(``platform.invoice_seq_YYYY``), created the first time a year is used. The
app's DB role cannot create objects, so the create-if-missing + ``nextval``
lives in this ``SECURITY DEFINER`` function, which runs with the rights of
its owner (the role that ran platform migration 017). Installed by that
migration and by the test schema setup in ``tests/conftest.py``.

Hardening: Postgres searches the caller's ``pg_temp`` FIRST for types and
relations unless ``pg_temp`` is named in ``search_path``. A caller could
otherwise plant ``pg_temp.text`` (a domain with a hostile CHECK) that would run
as the owner. So ``pg_temp`` is listed explicitly last, and every type in the
body is schema-qualified (tests/security/test_db_roles.py pins this).
"""
from __future__ import annotations

from typing import Final

from app.core.db_roles import APP_ROLE

_CREATE = """
CREATE OR REPLACE FUNCTION platform.next_invoice_seq_value(p_year integer)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, platform, pg_temp
AS $$
DECLARE
    seq pg_catalog.text;
BEGIN
    IF p_year IS NULL OR p_year < 2000 OR p_year > 9999 THEN
        RAISE EXCEPTION 'invoice year out of range: %', p_year USING ERRCODE = '22023';
    END IF;
    seq := 'invoice_seq_' || p_year;
    EXECUTE format('CREATE SEQUENCE IF NOT EXISTS platform.%I', seq);
    RETURN nextval(format('platform.%I', seq)::pg_catalog.regclass);
END;
$$
"""

# APP_ROLE is a code constant, not input.
_GRANT_APP = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT EXECUTE ON FUNCTION platform.next_invoice_seq_value(integer) TO {APP_ROLE};
    END IF;
END
$$
"""  # noqa: S608

# One statement per item: asyncpg (the test schema setup) runs prepared
# statements, which cannot hold several commands.
INSTALL_STATEMENTS: Final[tuple[str, ...]] = (
    _CREATE,
    "REVOKE ALL ON FUNCTION platform.next_invoice_seq_value(integer) FROM PUBLIC",
    _GRANT_APP,
)

DROP_FUNCTION_SQL: Final = "DROP FUNCTION IF EXISTS platform.next_invoice_seq_value(integer)"
