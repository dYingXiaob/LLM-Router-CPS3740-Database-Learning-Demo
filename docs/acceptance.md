# Regression and database verification

## Console and API

Run the Django suite with the commands in the English quick start. The 23 tests cover the existing gateway behavior and the bilingual console. The original Chinese assertions explicitly request Simplified Chinese. [Test commands](../README.md#tests-and-sql-demonstration) · [Language tests](../router/test_i18n.py) · [Gateway and console tests](../router/tests.py)

| Area | What to verify |
| --- | --- |
| Language selection | English fallback, Chinese browser preference, both switch directions, HTML language, one-year cookie and CSRF protection. Unsupported language codes and unsafe redirect targets are rejected. |
| Same-page navigation | Filters, dates, pagination and the originating list or report survive a switch. The preference survives refresh, logout and subsequent login. |
| Roles and forms | Both roles see the correct navigation, validation, choices and status labels in both languages. Personal keys, logs and bills stay scoped to their owner. |
| Record forms and reports | All six lists and detail pages have translated headings. User Usage and Model Usage open independently and retain their original URLs. |
| One-time keys | The receipt retains the key while switching the live page. A refresh shows its prefix. |
| API behavior | Both original slash variants accept the documented requests. JSON properties, SSE event names, authentication errors, upstream ownership and simulated billing remain covered. |
| Browser layout | The optional local replay exercises desktop and mobile widths, the visible language selector, detail navigation and language persistence. [Replay instructions](../evidence/README.md) |

## Schema and billing

The ERD includes the physical columns and types, primary and foreign keys, unique constraints and participation for all six tables. Each bill requires one unique access log. A log may have zero or one bill. Rebuild the editable SVG with `python docs/erd/build_erd.py` using the saved MySQL metadata. [Editable ERD](erd/schema.svg) · [PNG export](erd/schema.png) · [Columns](../evidence/mysql/columns.tsv) · [Foreign keys](../evidence/mysql/foreign-keys.tsv)

Migration 0003 updates Django’s display metadata with an empty list of database operations. The classroom MySQL check compared populated tables before and after the migration. All six table definitions and row sets matched. To inspect the operation locally, run `python manage.py sqlmigrate router 0003`. [Migration](../router/migrations/0003_translated_display_metadata.py)

A successful Mock JSON request and a successful Mock stream each produce their own access log and simulated bill. The replay compares the header request ID, model, usage source, token counts, saved rates and amount using the local database. Cached tokens are included in total input. [Reconciliation script](../evidence/api/verify_mock.py)

## MySQL demonstration

Run the original four SQL scripts on an isolated MySQL 8.4 instance in the order in the quick start. The 18 numbered sections cover IN, BETWEEN and LIKE, three set operators, an inner join and two outer joins, three subqueries, two grouped queries with HAVING, two views, the cursor procedure and the revocation trigger. Its final transaction shows both key states and rolls back. [Query script](../sql/30_queries.sql) · [Schema and fixture inventory](../evidence/mysql/inventory.sql)
