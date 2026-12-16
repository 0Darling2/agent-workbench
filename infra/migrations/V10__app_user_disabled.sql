-- V10：app_user 加停用位（阶段7 加餐：管理端「用户管理」页，裁决 m10281）。
-- 为什么用"停用"软开关而不是 DELETE：账号牵扯 checkpoint metadata / 文档 owner / 工单 owner /
--   计费流水等历史数据，物理删人会让这些数据指向"查无此人"的身份串；停用=登录被拒但历史完好，
--   且可逆（误停一键恢复）。与"不改已有表"纪律（m09950）不冲突：这是给 V9 新表补自己的列，
--   幂等 IF NOT EXISTS，重复执行无害。
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS disabled BOOLEAN NOT NULL DEFAULT FALSE;
