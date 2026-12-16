-- V9：登录认证用户表（阶段7 加餐，裁决 m09983：手写 HS256 JWT + 真登录，不引 Spring Security）。
-- 为什么新增表而不复用任何已有表：身份体系此前只有"业务身份串"（u_ops_alice 等）散落在
--   checkpoint metadata / 文档 owner / 工单 owner 里，从来没有"账号"实体；认证需要
--   登录名→业务身份→口令哈希的映射，这是新职责，按"不改已有表"纪律（m09950）单开一张。
-- 数据归属：platform 库（用户/注册/业务归 platform，红线 AGENTS §3）；engine 永远见不到口令。

CREATE TABLE IF NOT EXISTS app_user (
    username      TEXT PRIMARY KEY,               -- 登录名（人敲的短名：alice/bob/carol/admin）
    user_id       TEXT NOT NULL UNIQUE,           -- 映射到既有业务身份串（config.configurable.user_id 用它）
    password_hash TEXT NOT NULL,                  -- 格式 pbkdf2$迭代数$盐B64$哈希B64（JDK PBKDF2WithHmacSHA256）
    role          TEXT NOT NULL DEFAULT 'user',   -- user=门户业务身份；admin=管理端（本期未启用，二期留位）
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- dev 种子账号（裁决 m09983 第④条：明示弱密码，仅本地演示；生产形态换强口令+env 注入，见 wiki/13）。
-- 哈希由一次性脚本生成（PBKDF2WithHmacSHA256 / 210000 轮 / 16B 随机盐 / 32B 派生），与
-- platform PasswordUtil 参数一致；ON CONFLICT DO NOTHING 保证重复执行幂等。
INSERT INTO app_user (username, user_id, password_hash, role) VALUES
    ('alice', 'u_ops_alice', 'pbkdf2$210000$dFqvLmsHOr2lCKyw1dDv5w==$WyMpRD35A5cj3p2t+RUUMbE/4jH3dA2OvHeIWZwbM44=', 'user'),   -- 密码 alice123
    ('bob',   'u_wh_bob',    'pbkdf2$210000$r7CPVEQS/3tja55Eum37cQ==$z5bRhS2yvZllu1QYT/riecps4ViiXXBgf3MZwAxOqCk=', 'user'),   -- 密码 bob123
    ('carol', 'u_fin_carol', 'pbkdf2$210000$pjQDIz2MpLKic8PeWCOEVA==$ld/i2oVl5RhG1VaA82SSRSEHNNwAAY+RJ9DlxCUxfCc=', 'user'),   -- 密码 carol123
    ('admin', 'u_admin',     'pbkdf2$210000$tDMhbk3bupkT52a0Ge4how==$k8cOlmUBIttfxZbR6UtU1UgpvaHynQHpd6U+JsGh2ro=', 'admin')   -- 密码 admin123（本期管理端仍 dev 开放，账号留位）
ON CONFLICT (username) DO NOTHING;
