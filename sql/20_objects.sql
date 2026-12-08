-- 创建或替换调用明细视图，连接访问日志、密钥和模型，展示密钥前缀及模型标识。
-- 两个视图都使用 SQL SECURITY INVOKER，以查询者的权限访问底层表。
CREATE OR REPLACE SQL SECURITY INVOKER VIEW v_call_details AS
SELECT l.id, l.request_id, l.user_id, k.prefix AS key_prefix, m.slug AS model,
       l.source, l.requested_at, l.status, l.elapsed_ms,
       l.input_tokens, l.output_tokens, l.cached_tokens
FROM router_access_logs l
JOIN router_api_keys k ON k.id = l.api_key_id
JOIN router_models m ON m.id = l.model_id;

-- 创建或替换账单明细视图，连接账单、访问日志和模型，展示费率、用量及结算金额。
CREATE OR REPLACE SQL SECURITY INVOKER VIEW v_bill_details AS
SELECT b.id, l.request_id, m.slug AS model, l.source, b.input_rate, b.output_rate,
       b.input_tokens, b.output_tokens, b.amount, b.settled_at
FROM router_bills b
JOIN router_access_logs l ON l.id = b.log_id
JOIN router_models m ON m.id = l.model_id;

-- 如果已有同名存储过程或触发器，先删除旧定义，再创建下方的定义。
DROP PROCEDURE IF EXISTS summarize_model_usage;
DROP TRIGGER IF EXISTS trg_api_key_revocation;

-- 临时将 MySQL 客户端的语句结束符改为 //，以保留过程和触发器内部的分号。
DELIMITER //

-- 接收一个日期，以调用者的权限统计该日每个模型的请求数和 Token 用量。
CREATE PROCEDURE summarize_model_usage(IN usage_day DATE)
SQL SECURITY INVOKER
BEGIN
  -- 游标按模型标识遍历模型表。取不到下一行时，处理器将 finished 设为 TRUE。
  DECLARE finished BOOLEAN DEFAULT FALSE;
  DECLARE model_pk BIGINT;
  DECLARE model_slug VARCHAR(100);
  DECLARE model_cursor CURSOR FOR SELECT id, slug FROM router_models ORDER BY slug;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished = TRUE;

  -- 重建当前会话的临时表，存放每个模型的一行统计结果。
  DROP TEMPORARY TABLE IF EXISTS session_model_usage;
  CREATE TEMPORARY TABLE session_model_usage (
    model VARCHAR(100) PRIMARY KEY,
    requests BIGINT NOT NULL,
    metered BIGINT NOT NULL,
    input_tokens BIGINT NOT NULL,
    output_tokens BIGINT NOT NULL
  );

  -- 每次取一个模型，统计从当天零点起到次日零点前的日志。
  -- requests 统计全部请求，metered 只统计同时有输入和输出 Token 的请求。
  -- 没有可求和的用量时，COALESCE 将 SUM 的 NULL 结果转成 0。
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
  -- 返回按模型标识排序的结果，再清理临时表。
  SELECT * FROM session_model_usage ORDER BY model;
  DROP TEMPORARY TABLE session_model_usage;
END//

-- 在更新密钥行前检查状态。从其他状态变为 revoked 时填入 UTC 撤销时间，
-- 若这次更新已经提供 revoked_at，则保留所提供的时间。
CREATE TRIGGER trg_api_key_revocation
BEFORE UPDATE ON router_api_keys FOR EACH ROW
BEGIN
  IF OLD.status <> 'revoked' AND NEW.status = 'revoked' THEN
    SET NEW.revoked_at = COALESCE(NEW.revoked_at, UTC_TIMESTAMP(6));
  END IF;
END//
-- 恢复 MySQL 客户端的默认语句结束符。
DELIMITER ;
