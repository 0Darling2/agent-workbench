package com.opsintel.platform.auth;

/**
 * 认证失败统一异常（阶段 7 加餐：JWT 登录认证，裁决 m09983）。
 *
 * 职责：AuthService/AuthController/AuthInterceptor 共用的"认证不过"信号载体。
 * 为什么单独一个异常类而不复用 IllegalArgumentException：
 *   认证失败要映射成 HTTP 401 + 对外统一话术（"用户名或密码错误"，防枚举），
 *   而 IllegalArgument 在项目里另有语义（参数校验 400）；分开后 Controller 只需 catch 这一种。
 * 为什么不带错误码枚举：dev 阶段只有一种对外结果（401），细节（用户不存在/密码错/过期）
 *   全部收敛为同一话术，枚举反而给攻击者递信息——这是刻意的信息隐藏，不是偷懒。
 */
public class AuthException extends RuntimeException {

    /**
     * @param message 面向调用方的中文错误话术（会原样进 401 响应体 error 字段）
     */
    public AuthException(String message) {
        super(message);
    }
}
