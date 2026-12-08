-- Set the fixture day to the UTC day used by the database.
-- 将样例日期存入当前连接的会话变量，供时间范围查询和每日用量统计使用。
SET @demo_day = DATE('2026-12-07');

-- 01 IN
-- 列出超时、上游报错或客户端断开的请求，以及来源和耗时。
SELECT id, source, status, elapsed_ms
FROM router_access_logs
WHERE status IN ('timeout', 'upstream_error', 'disconnected')
ORDER BY id;

-- 02 BETWEEN
-- 查询样例日 UTC 02:00:00 到 03:00:00 的请求。BETWEEN 包含两个端点。
SELECT id, requested_at, status
FROM router_access_logs
WHERE requested_at BETWEEN @demo_day + INTERVAL 2 HOUR
                       AND @demo_day + INTERVAL 3 HOUR
ORDER BY requested_at, id;

-- 03 LIKE
-- 查找标识以 gpt-5 开头的模型。% 匹配零个或多个字符。
SELECT slug, enabled, input_rate, output_rate
FROM router_models
WHERE slug LIKE 'gpt-5%'
ORDER BY slug;

-- 04 UNION
-- 合并使用过 OpenAI 或 ChatGPT 上游的用户与使用过模拟上游的用户，并对用户名去重。
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
UNION
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 05 INTERSECT
-- 取两个用户集合的交集，找出既有 OpenAI 或 ChatGPT 调用，也有模拟调用的用户。
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
INTERSECT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 06 EXCEPT
-- 从有 OpenAI 或 ChatGPT 调用的用户中，排除有模拟调用的用户。
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source IN ('openai', 'chatgpt')
EXCEPT
SELECT u.username FROM router_users u JOIN router_access_logs l ON l.user_id = u.id WHERE l.source = 'mock'
ORDER BY username;

-- 07 INNER JOIN
-- 给调用日志补上用户名和模型标识，只返回能关联到用户和模型的日志。
SELECT l.id, u.username, m.slug, l.status
FROM router_access_logs l
INNER JOIN router_users u ON u.id = l.user_id
INNER JOIN router_models m ON m.id = l.model_id
ORDER BY l.id;

-- 08 LEFT JOIN (all users)
-- 保留所有用户。没有调用的用户仍有一行，其日志 ID 和状态为 NULL。
SELECT u.username, l.id AS request, l.status
FROM router_users u
LEFT JOIN router_access_logs l ON l.user_id = u.id
ORDER BY u.username, l.id;

-- 09 LEFT JOIN (all models)
-- 保留所有模型。没有调用的模型仍有一行，其日志 ID 和来源为 NULL。
SELECT m.slug, l.id AS request, l.source
FROM router_models m
LEFT JOIN router_access_logs l ON l.model_id = m.id
ORDER BY m.slug, l.id;

-- 10 EXISTS
-- 找出至少有一条调用日志的用户。EXISTS 只检查子查询是否有匹配行。
SELECT u.username
FROM router_users u
WHERE EXISTS (SELECT 1 FROM router_access_logs l WHERE l.user_id = u.id)
ORDER BY u.username;

-- 11 NOT EXISTS
-- 找出没有关联账单的请求，并显示其状态和 Token 用量。
SELECT l.id, l.status, l.input_tokens, l.output_tokens
FROM router_access_logs l
WHERE NOT EXISTS (SELECT 1 FROM router_bills b WHERE b.log_id = l.id)
ORDER BY l.id;

-- 12 Correlated subquery
-- 找出耗时高于同模型平均耗时的请求。子查询用外层请求的 model_id 确定比较范围。
SELECT l.id, l.model_id, l.elapsed_ms
FROM router_access_logs l
WHERE l.elapsed_ms > (
  SELECT AVG(peer.elapsed_ms) FROM router_access_logs peer WHERE peer.model_id = l.model_id
)
ORDER BY l.id;

-- 13 GROUP BY and HAVING (users)
-- 按用户统计请求数，再用 HAVING 筛选至少有两条请求的用户。
SELECT u.username, COUNT(*) AS requests
FROM router_access_logs l JOIN router_users u ON u.id = l.user_id
GROUP BY u.id, u.username
HAVING COUNT(*) >= 2
ORDER BY requests DESC, u.username;

-- 14 GROUP BY and HAVING (models)
-- 按模型分别汇总输入和输出 Token，保留两项合计至少为 100 的模型。
-- SUM 会忽略 NULL。如果某项用量全为 NULL，该模型不会通过 HAVING 条件。
SELECT m.slug, SUM(l.input_tokens) AS input_tokens, SUM(l.output_tokens) AS output_tokens
FROM router_access_logs l JOIN router_models m ON m.id = l.model_id
GROUP BY m.id, m.slug
HAVING SUM(l.input_tokens) + SUM(l.output_tokens) >= 100
ORDER BY input_tokens DESC;

-- 15 View (calls)
-- 从调用明细视图读取密钥前缀、模型、来源、状态和 Token 用量。
SELECT id, key_prefix, model, source, status, input_tokens, output_tokens
FROM v_call_details ORDER BY id;

-- 16 View (billing)
-- 从账单明细视图读取各笔账单的模型、来源、Token 用量和模拟金额。
SELECT id, model, source, input_tokens, output_tokens, amount
FROM v_bill_details ORDER BY id;

-- 17 Cursor procedure
-- 调用存储过程，查看样例日各模型的请求数、有完整用量的请求数及 Token 合计。
CALL summarize_model_usage(@demo_day);

-- 18 Trigger (rolled back to keep the fixture reusable)
-- 在事务中演示撤销密钥。先根据固定的样例摘要找到 unused 用户的演示密钥。
START TRANSACTION;
SET @fixture_key = (
  SELECT id FROM router_api_keys
  WHERE digest = SHA2('course fixture cps_demo_unused', 256)
);
-- 对比更新前后的状态和撤销时间，观察触发器是否自动填入 revoked_at。
SELECT id, status, revoked_at FROM router_api_keys WHERE id = @fixture_key;
UPDATE router_api_keys SET status = 'revoked' WHERE id = @fixture_key;
SELECT id, status, revoked_at FROM router_api_keys WHERE id = @fixture_key;
-- 回滚密钥状态和撤销时间，使样例可重复演示。
ROLLBACK;
