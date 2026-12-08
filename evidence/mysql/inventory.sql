-- Run in the isolated course database after loading the fixtures.
WITH constraints_by_table AS (
    SELECT table_name,
           SUM(constraint_type = 'UNIQUE') AS unique_keys,
           SUM(constraint_type = 'CHECK') AS checks
    FROM information_schema.table_constraints
    WHERE table_schema = DATABASE()
    GROUP BY table_name
)
SELECT c.table_name, SUM(c.is_nullable = 'NO') AS required_cols,
       k.unique_keys, k.checks
FROM information_schema.columns c
JOIN constraints_by_table k ON k.table_name = c.table_name
WHERE c.table_schema = DATABASE() AND LEFT(c.table_name, 7) = 'router_'
GROUP BY c.table_name, k.unique_keys, k.checks
ORDER BY c.table_name;

SELECT 'router_users' AS business_table, COUNT(*) AS records FROM router_users
UNION ALL SELECT 'router_models', COUNT(*) FROM router_models
UNION ALL SELECT 'router_upstreams', COUNT(*) FROM router_upstreams
UNION ALL SELECT 'router_api_keys', COUNT(*) FROM router_api_keys
UNION ALL SELECT 'router_access_logs', COUNT(*) FROM router_access_logs
UNION ALL SELECT 'router_bills', COUNT(*) FROM router_bills;
