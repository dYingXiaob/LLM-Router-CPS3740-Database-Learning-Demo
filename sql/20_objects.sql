CREATE OR REPLACE SQL SECURITY INVOKER VIEW v_call_details AS
SELECT l.id, l.request_id, l.user_id, k.prefix AS key_prefix, m.slug AS model,
       l.source, l.requested_at, l.status, l.elapsed_ms,
       l.input_tokens, l.output_tokens, l.cached_tokens
FROM router_access_logs l
JOIN router_api_keys k ON k.id = l.api_key_id
JOIN router_models m ON m.id = l.model_id;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW v_bill_details AS
SELECT b.id, l.request_id, m.slug AS model, l.source, b.input_rate, b.output_rate,
       b.input_tokens, b.output_tokens, b.amount, b.settled_at
FROM router_bills b
JOIN router_access_logs l ON l.id = b.log_id
JOIN router_models m ON m.id = l.model_id;

DROP PROCEDURE IF EXISTS summarize_model_usage;
DROP TRIGGER IF EXISTS trg_api_key_revocation;

DELIMITER //
CREATE PROCEDURE summarize_model_usage(IN usage_day DATE)
SQL SECURITY INVOKER
BEGIN
  DECLARE finished BOOLEAN DEFAULT FALSE;
  DECLARE model_pk BIGINT;
  DECLARE model_slug VARCHAR(100);
  DECLARE model_cursor CURSOR FOR SELECT id, slug FROM router_models ORDER BY slug;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished = TRUE;

  DROP TEMPORARY TABLE IF EXISTS session_model_usage;
  CREATE TEMPORARY TABLE session_model_usage (
    model VARCHAR(100) PRIMARY KEY,
    requests BIGINT NOT NULL,
    metered BIGINT NOT NULL,
    input_tokens BIGINT NOT NULL,
    output_tokens BIGINT NOT NULL
  );

  OPEN model_cursor;
  read_models: LOOP
    FETCH model_cursor INTO model_pk, model_slug;
    IF finished THEN
      LEAVE read_models;
    END IF;
    INSERT INTO session_model_usage
    SELECT model_slug, COUNT(*),
           COUNT(CASE WHEN input_tokens IS NOT NULL AND output_tokens IS NOT NULL THEN 1 END),
           COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0)
    FROM router_access_logs
    WHERE model_id = model_pk AND requested_at >= usage_day
      AND requested_at < usage_day + INTERVAL 1 DAY;
  END LOOP;
  CLOSE model_cursor;
  SELECT * FROM session_model_usage ORDER BY model;
  DROP TEMPORARY TABLE session_model_usage;
END//

CREATE TRIGGER trg_api_key_revocation
BEFORE UPDATE ON router_api_keys FOR EACH ROW
BEGIN
  IF OLD.status <> 'revoked' AND NEW.status = 'revoked' THEN
    SET NEW.revoked_at = COALESCE(NEW.revoked_at, UTC_TIMESTAMP(6));
  END IF;
END//
DELIMITER ;
