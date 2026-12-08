# Reproducing the browser and billing checks

The replay uses a local MySQL-backed console with the sample data loaded, an administrator account, and the **Mock** upstream selected with the **Success** scenario. It registers one new learner, issues a key, and makes one JSON and one streaming request. Use a fresh learner name and a new local output directory for each run. [Local setup](../README.md#english-classroom-quick-start)

Install Node.js and Playwright in a separate tools directory. Point `PW_LIB` to the Playwright package if it is outside Node’s module path. Set `PW_BROWSER` to an installed Chrome executable or install Playwright Chromium. Run the following in Bash from the repository root.

```bash
export CPS3740_DEMO_URL=http://127.0.0.1:8000
read -rp 'Local administrator username: ' CPS3740_ADMIN
read -rsp 'Local administrator password: ' CPS3740_ADMIN_PASSWORD
echo
export CPS3740_ADMIN CPS3740_ADMIN_PASSWORD
export CPS3740_EVIDENCE_DIR=../classroom-replay
export CPS3740_LEARNER=classroom_replay
node evidence/gui/capture.cjs
unset CPS3740_ADMIN_PASSWORD
```

The output directory contains screenshots, selected response headers, JSON and SSE bodies, and the browser test log. It can identify local accounts and requests. Keep the captures on your machine.

In a Django shell configured for the same local database, use the same `CPS3740_EVIDENCE_DIR` to reconcile the two fresh requests with the saved rate snapshots and bills. Use an absolute directory if the two shells have different working directories. The default output directory for both tools is `classroom-capture` in the project root.

```bash
python manage.py shell -c "from pathlib import Path; exec(Path('evidence/api/verify_mock.py').read_text())"
```

The shareable schema exports contain table metadata. The inventory script queries the current database and counts fixture rows. [Columns](mysql/columns.tsv) · [Foreign keys](mysql/foreign-keys.tsv) · [Inventory SQL](mysql/inventory.sql)
