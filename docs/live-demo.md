# Local classroom demonstration

Start the isolated classroom database and local web service using the English quick start. Have the administrator login and one ordinary-user browser profile available. Use the same Bash shell for the SQL steps so the `demo_mysql` helper is defined. [Setup and credentials](../README.md#english-classroom-quick-start)

1. **Switch to English.** Open the login page and choose **English**. On the registration page, briefly show the password help and the two language buttons.
2. **Sign in as administrator.** Use the administrator created in the isolated database. The console opens **Access logs** directly.
3. **Show the Main Form.** Point out the current upstream, request totals and filters. Filter by **Mock** and **Success**. Switch to **简体中文**, then back to **English**. The filter values and page number stay in the URL.
4. **Browse the six tables.** Open **Access logs**, **Simulated bills**, **Users**, **Models**, **Upstream accounts** and **API keys**. In **Models**, open **Edit** on a row to show the Continuous Form. Use **Cancel** when finished.
5. **Open a Single Form.** Use **Details** on a model or user. Show the record fields and the linked usage breakdown. **Back** returns to the originating console page.
6. **Make a successful Mock request.** In **Upstream accounts**, check that the selected account has type **Mock**, is enabled and uses **Success**. On a fresh classroom seed its stored name is 本地模拟. In the second browser profile, register an ordinary user, sign in, choose **API keys → Issue a key**, then copy the one-time value into the local shell prompt below.
7. **Match the request and bill.** Copy the response header `X-Request-ID`. On **Access logs**, locate that request by the user, source, status and time. Open **Details** to compare the full UUID and tokens. Choose **View matching bill** and show the saved rates and simulated amount. Each JSON or streaming call has its own request ID.
8. **Show both reports.** As administrator open **User Usage** and **Model Usage** from the sidebar. The first groups by user. The second groups by model and separates input and output fees. Follow a row to its underlying user or model.
9. **Run the advanced SQL.** Execute `demo_mysql --table --verbose < evidence/mysql/inventory.sql`, then `demo_mysql --table --verbose < sql/30_queries.sql`. Use sections 01–16 for retrieval, sets, joins, subqueries, aggregates and views. The two outer joins retain an idle user and an idle model from the seed.
10. **Show the cursor and trigger.** Section 17 calls `summarize_model_usage` for the seed date. Section 18 prints the active fixture key, updates its status through SQL, displays the populated revocation timestamp and rolls back. The same classroom fixture can be demonstrated again.

## Local request for step 6

Use Bash. The prompt accepts the key without echo, and the response contains the request ID in the headers.

```bash
read -rsp 'Classroom router key: ' ROUTER_API_KEY
echo
curl -si http://127.0.0.1:8000/v1/responses \
  -H "Authorization: Bearer $ROUTER_API_KEY" -H 'Content-Type: application/json' \
  --data '{"model":"gpt-5.2","input":"Say hello for the classroom demo.","stream":false}'
```

For a second, streaming request, change `stream` to `true` and use `curl -siN`. The client receives SSE deltas and a completion event. Run `unset ROUTER_API_KEY` when finished. Run the optional browser replay to record a new local trace and verify its two bills. [Browser and billing replay](../evidence/README.md)
