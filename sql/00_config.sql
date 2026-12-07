-- Run after Django migrate. Configures the shared router without creating sample calls.
START TRANSACTION;

INSERT INTO router_models (slug, enabled, input_rate, output_rate) VALUES
  ('gpt-5.2', 1, 2.000000, 14.000000),
  ('gpt-5-mini', 1, 0.250000, 2.000000)
ON DUPLICATE KEY UPDATE slug = router_models.slug;

INSERT INTO router_upstreams (name, kind, enabled, selected, credential_env, scenario) VALUES
  ('OpenAI', 'openai', 1, NULL, 'OPENAI_API_KEY', 'success'),
  ('本地模拟', 'mock', 1, NULL, '', 'success'),
  ('个人 ChatGPT 订阅', 'chatgpt', 0, NULL, '', 'success')
ON DUPLICATE KEY UPDATE name = router_upstreams.name;

SET @router_has_selected = (SELECT COUNT(*) FROM router_upstreams WHERE selected = 1);
UPDATE router_upstreams SET selected = 1
WHERE name = '本地模拟' AND enabled = 1 AND @router_has_selected = 0;

COMMIT;
