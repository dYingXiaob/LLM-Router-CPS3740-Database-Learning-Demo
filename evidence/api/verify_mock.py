from decimal import Decimal
import json
import os
from pathlib import Path

from django.conf import settings
from router.models import AccessLog

evidence = Path(os.getenv("CPS3740_EVIDENCE_DIR", settings.BASE_DIR / "classroom-capture")) / "api"
session = json.loads((evidence / "mock-http.json").read_text())
for request in session["requests"]:
    body = (evidence / request["body_file"]).read_text()
    if request["request"]["stream"]:
        events = [json.loads(line.removeprefix("data: ")) for line in body.splitlines()
                  if line.startswith("data: {")]
        response = next(e["response"] for e in events if e["type"] == "response.completed")
    else:
        response = json.loads(body)
    usage = response["usage"]
    log = AccessLog.objects.select_related("model", "user", "upstream", "bill").get(request_id=request["request_id"])
    bill = log.bill
    assert request["http_status"] == 200 and response["status"] == "completed"
    assert log.model.slug == response["model"] == request["request"]["model"]
    assert log.user.username == session["account"]
    assert log.source == log.upstream.kind == "mock" and log.status == "success"
    assert usage["input_tokens"] == log.input_tokens == bill.input_tokens
    assert usage["output_tokens"] == log.output_tokens == bill.output_tokens
    assert usage["input_tokens_details"]["cached_tokens"] == log.cached_tokens
    amount = (bill.input_rate * bill.input_tokens + bill.output_rate * bill.output_tokens) / Decimal(1_000_000)
    assert amount == bill.amount
    print(f"{request['body_file']} | request {log.request_id} | log {log.pk} | bill {bill.pk}")
    print(f"Model {log.model.slug} | source {log.source} | {log.status} | latency {log.elapsed_ms} ms")
    print(f"{bill.input_tokens} in / {bill.output_tokens} out / {log.cached_tokens} cached input")
    print(f"Historical USD per million: {bill.input_rate} in, {bill.output_rate} out | settled USD {bill.amount}")
    print(f"Accepted {log.requested_at.isoformat()} | settled {bill.settled_at.isoformat()}")
