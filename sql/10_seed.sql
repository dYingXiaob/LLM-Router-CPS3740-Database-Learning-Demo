-- Classroom fixtures. Run after 00_config.sql. All usernames are non-login fixtures.
-- 在 00_config.sql 之后导入课堂样例。使用 utf8mb4 读取中文字符串，将样例写入同一个事务。
-- 各 INSERT 遇到重复的唯一键时对该键自赋值，避免重复插入或覆盖已有样例。
SET NAMES utf8mb4;
START TRANSACTION;

-- 添加四个停用的演示用户。unused 用户没有样例调用，用于演示外连接和密钥撤销。
INSERT INTO router_users (username, password, role, is_active, created_at) VALUES
  ('cps_demo_alex', '!fixture', 'user', 0, '2026-12-07 02:00:00'),
  ('cps_demo_blair', '!fixture', 'user', 0, '2026-12-07 02:00:00'),
  ('cps_demo_casey', '!fixture', 'user', 0, '2026-12-07 02:00:00'),
  ('cps_demo_unused', '!fixture', 'user', 0, '2026-12-07 02:00:00')
ON DUPLICATE KEY UPDATE username = router_users.username;

-- 添加一个停用且没有样例调用的模型，用于演示 LEFT JOIN 保留未使用模型。
INSERT INTO router_models (slug, enabled, input_rate, output_rate)
VALUES ('gpt-5-nano', 0, 0.050000, 0.400000)
ON DUPLICATE KEY UPDATE slug = router_models.slug;

-- 添加已启用的备用模拟上游，作为超时样例日志关联的上游记录。
INSERT INTO router_upstreams (name, kind, enabled, selected, credential_env, scenario)
VALUES ('课堂备用模拟', 'mock', 1, NULL, '', 'success')
ON DUPLICATE KEY UPDATE name = router_upstreams.name;

-- 按用户名找到用户 ID，为每个演示用户插入一条密钥记录。
-- 用用户名末四个字符生成显示前缀，用 SHA2 生成可由后续脚本复算的样例摘要。
INSERT INTO router_api_keys (user_id, name, prefix, digest, status, created_at)
SELECT id, 'Classroom fixture', CONCAT('sample_', RIGHT(username, 4)),
       SHA2(CONCAT('course fixture ', username), 256), 'active', '2026-12-07 02:00:00'
FROM router_users
WHERE username IN ('cps_demo_alex', 'cps_demo_blair', 'cps_demo_casey', 'cps_demo_unused')
ON DUPLICATE KEY UPDATE digest = router_api_keys.digest;

-- 用 UNION ALL 拼出六条调用样例，覆盖成功、超时、上游报错和客户端断开。
-- JOIN 将样例中的用户名、密钥摘要、模型标识和上游名称映射为外键，再写入访问日志。
-- 三条失败或断开的样例都用 NULL 表示没有收到 Token 用量。
INSERT INTO router_access_logs (
  request_id, user_id, api_key_id, model_id, upstream_id, source, requested_at,
  status, elapsed_ms, input_tokens, output_tokens, cached_tokens
)
SELECT fixture.request_id, u.id, k.id, m.id, upstream.id, fixture.source, fixture.requested_at,
       fixture.status, fixture.elapsed_ms, fixture.input_tokens, fixture.output_tokens, fixture.cached_tokens
FROM (
  SELECT '00000000000040008000000000000001' AS request_id, 'cps_demo_alex' AS username,
         'gpt-5.2' AS model, 'OpenAI' AS upstream_name, 'openai' AS source,
         '2026-12-07 02:10:00' AS requested_at, 'success' AS status,
         240 AS elapsed_ms, 320 AS input_tokens, 120 AS output_tokens, 60 AS cached_tokens
  UNION ALL SELECT '00000000000040008000000000000002', 'cps_demo_alex', 'gpt-5.2', '本地模拟',
                   'mock', '2026-12-07 02:15:00', 'success', 125, 24, 9, 4
  UNION ALL SELECT '00000000000040008000000000000003', 'cps_demo_blair', 'gpt-5-mini', 'OpenAI',
                   'openai', '2026-12-07 02:20:00', 'success', 480, 150, 67, 0
  UNION ALL SELECT '00000000000040008000000000000004', 'cps_demo_casey', 'gpt-5-mini', '课堂备用模拟',
                   'mock', '2026-12-07 02:25:00', 'timeout', 700, NULL, NULL, NULL
  UNION ALL SELECT '00000000000040008000000000000005', 'cps_demo_casey', 'gpt-5.2', '本地模拟',
                   'mock', '2026-12-07 02:30:00', 'upstream_error', 80, NULL, NULL, NULL
  UNION ALL SELECT '00000000000040008000000000000006', 'cps_demo_alex', 'gpt-5.2', '本地模拟',
                   'mock', '2026-12-07 02:35:00', 'disconnected', 270, NULL, NULL, NULL
) AS fixture
JOIN router_users u ON u.username = fixture.username
JOIN router_api_keys k ON k.user_id = u.id AND k.digest = SHA2(CONCAT('course fixture ', u.username), 256)
JOIN router_models m ON m.slug = fixture.model
JOIN router_upstreams upstream ON upstream.name = fixture.upstream_name
ON DUPLICATE KEY UPDATE request_id = router_access_logs.request_id;

-- 按请求编号为三条成功日志添加模拟账单，保存各自的费率和 Token 数。
-- 金额 = (输入 Token × 输入费率 + 输出 Token × 输出费率) / 1,000,000。
-- 将结算时间设为请求时间后一秒。
INSERT INTO router_bills (log_id, input_rate, output_rate, input_tokens, output_tokens, amount, settled_at)
SELECT l.id, fixture.input_rate, fixture.output_rate, l.input_tokens, l.output_tokens,
       (l.input_tokens * fixture.input_rate + l.output_tokens * fixture.output_rate)
       / CAST(1000000 AS DECIMAL(18, 8)), l.requested_at + INTERVAL 1 SECOND
FROM (
  SELECT '00000000000040008000000000000001' AS request_id, 2.000000 AS input_rate, 14.000000 AS output_rate
  UNION ALL SELECT '00000000000040008000000000000002', 2.000000, 14.000000
  UNION ALL SELECT '00000000000040008000000000000003', 0.250000, 2.000000
) AS fixture
JOIN router_access_logs l ON l.request_id = fixture.request_id
ON DUPLICATE KEY UPDATE log_id = router_bills.log_id;

-- 提交课堂样例。
COMMIT;
