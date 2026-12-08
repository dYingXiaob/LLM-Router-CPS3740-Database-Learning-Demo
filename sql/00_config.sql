-- Run after Django migrate. Configures the shared router without creating sample calls.
-- Django 迁移建表后执行。将默认配置的写入放在同一个事务里。
START TRANSACTION;

-- 初始化两个启用的模型，输入和输出费率均按每百万 Token 计。
-- 模型标识已存在时对 slug 自赋值，保留已有的启用状态和费率。
INSERT INTO router_models (slug, enabled, input_rate, output_rate) VALUES
  ('gpt-5.2', 1, 2.000000, 14.000000),
  ('gpt-5-mini', 1, 0.250000, 2.000000)
ON DUPLICATE KEY UPDATE slug = router_models.slug;

-- 初始化 OpenAI、本地模拟和个人 ChatGPT 订阅三个上游。selected 为 NULL 表示未选为当前上游。
-- OpenAI 行保存凭证环境变量名。上游名称已存在时保留原配置。
INSERT INTO router_upstreams (name, kind, enabled, selected, credential_env, scenario) VALUES
  ('OpenAI', 'openai', 1, NULL, 'OPENAI_API_KEY', 'success'),
  ('本地模拟', 'mock', 1, NULL, '', 'success'),
  ('个人 ChatGPT 订阅', 'chatgpt', 0, NULL, '', 'success')
ON DUPLICATE KEY UPDATE name = router_upstreams.name;

-- 将当前上游的数量存入会话变量。只有尚未选中任何上游且本地模拟已启用时，才选中本地模拟。
SET @router_has_selected = (SELECT COUNT(*) FROM router_upstreams WHERE selected = 1);
UPDATE router_upstreams SET selected = 1
WHERE name = '本地模拟' AND enabled = 1 AND @router_has_selected = 0;

-- 提交初始化配置。
COMMIT;
