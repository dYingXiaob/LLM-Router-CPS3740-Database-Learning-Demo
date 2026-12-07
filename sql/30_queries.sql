-- Set the fixture day to the UTC day used by the database.
SET @demo_day = DATE('2026-12-07');

-- 01 IN
SELECT id, source, status, elapsed_ms
FROM router_access_logs
WHERE status IN ('timeout', 'upstream_error', 'disconnected')
ORDER BY id;

-- 02 BETWEEN
SELECT id, requested_at, status
FROM router_access_logs
WHERE requested_at BETWEEN @demo_day + INTERVAL 2 HOUR
                       AND @demo_day + INTERVAL 3 HOUR
ORDER BY requested_at, id;

-- 03 LIKE
SELECT slug, enabled, input_rate, output_rate
FROM router_models
WHERE slug LIKE 'gpt-5%'
ORDER BY slug;

-- 04 UNION
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
UNION
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 05 INTERSECT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
INTERSECT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 06 EXCEPT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
EXCEPT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 07 INNER JOIN
SELECT l.id, u.username, m.slug, l.status
FROM router_access_logs l
INNER JOIN router_users u ON u.id = l.user_id
INNER JOIN router_models m ON m.id = l.model_id
ORDER BY l.id;

-- 08 LEFT JOIN (all users)
SELECT u.username, l.id AS request, l.status
FROM router_users u
LEFT JOIN router_access_logs l ON l.user_id = u.id
ORDER BY u.username, l.id;

-- 09 LEFT JOIN (all models)
SELECT m.slug, l.id AS request, l.source
FROM router_models m
LEFT JOIN router_access_logs l ON l.model_id = m.id
ORDER BY m.slug, l.id;

-- 10 EXISTS
SELECT u.username
FROM router_users u
WHERE EXISTS (SELECT 1 FROM router_access_logs l WHERE l.user_id = u.id)
ORDER BY u.username;

-- 11 NOT EXISTS
SELECT l.id, l.status, l.input_tokens, l.output_tokens
FROM router_access_logs l
WHERE NOT EXISTS (SELECT 1 FROM router_bills b WHERE b.log_id = l.id)
ORDER BY l.id;

-- 12 Correlated subquery
SELECT l.id, l.model_id, l.elapsed_ms
FROM router_access_logs l
WHERE l.elapsed_ms > (
  SELECT AVG(peer.elapsed_ms) FROM router_access_logs peer WHERE peer.model_id = l.model_id
)
ORDER BY l.id;

-- 13 GROUP BY and HAVING (users)
SELECT u.username, COUNT(*) AS requests
FROM router_access_logs l JOIN router_users u ON u.id = l.user_id
GROUP BY u.id, u.username
HAVING COUNT(*) >= 2
ORDER BY requests DESC, u.username;

-- 14 GROUP BY and HAVING (models)
SELECT m.slug, SUM(l.input_tokens) AS input_tokens, SUM(l.output_tokens) AS output_tokens
FROM router_access_logs l JOIN router_models m ON m.id = l.model_id
GROUP BY m.id, m.slug
HAVING SUM(l.input_tokens) + SUM(l.output_tokens) >= 100
ORDER BY input_tokens DESC;

-- 15 View (calls)
SELECT id, key_prefix, model, source, status, input_tokens, output_tokens
FROM v_call_details ORDER BY id;

-- 16 View (billing)
SELECT id, model, source, input_tokens, output_tokens, amount
FROM v_bill_details ORDER BY id;

-- 17 Cursor procedure
CALL summarize_model_usage(@demo_day);

-- 18 Trigger (rolled back to keep the fixture reusable)
START TRANSACTION;
SET @fixture_key = (
  SELECT id FROM router_api_keys
  WHERE digest = SHA2('course fixture cps_demo_unused', 256)
);
SELECT id, status, revoked_at FROM router_api_keys WHERE id = @fixture_key;
UPDATE router_api_keys SET status = 'revoked' WHERE id = @fixture_key;
SELECT id, status, revoked_at FROM router_api_keys WHERE id = @fixture_key;
ROLLBACK;
