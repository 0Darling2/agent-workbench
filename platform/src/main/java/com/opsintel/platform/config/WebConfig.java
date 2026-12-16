package com.opsintel.platform.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.ViewControllerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

import com.opsintel.platform.auth.AuthInterceptor;

/**
 * Web 层配置：①目录地址重定向（阶段 7 管理端/门户）②JWT 拦截器注册（阶段 7 加餐，裁决 m09983）。
 *
 * 为什么需要重定向：管理端与门户是纯静态目录（static/admin/、static/portal/），
 * Spring Boot 的"欢迎页"机制只认**根目录**的 index.html；子目录 /admin/ 不会自动映射到
 * /admin/index.html，实测直接 404（Whitelabel Error Page），必须写全文件名才能开。
 * 文档与口头约定都写 /admin/，故在此补重定向，让约定地址真能开（2026-12-15 用户实测 404 后补）。
 *
 * 为什么用重定向而不是转发：静态资源走浏览器地址栏可见的真地址，刷新/收藏/相对路径资源加载都正常。
 *
 * 拦截器保护名单（addInterceptors）：只保护"身份承载"端点——
 *   /api/chat（对话，身份进 configurable.user_id）与 /api/docs、/api/docs/**（上传/清单/重建，身份进隔离两元）；
 *   /api/admin/**（用户管理，裁决 m10281）也在名单——拦截器管认证（401），
 *   控制器内再验 role=admin 管授权（403），两级分工见 UserAdminController 类头。
 * 为什么用白名单式 addPathPatterns 而不是拦所有再排除：本项目端点分两类（人用=要令牌；
 *   engine 内部通道=/mcp、/api/decisions/gate、/api/artifacts/{id}/publish=走契约头+HMAC 各有验法），
 *   保护名单短且稳定，正向列举比"全拦+长排除表"漏面小（wiki/13 有完整端点名单与理由）。
 */
@Configuration
public class WebConfig implements WebMvcConfigurer {

    private final AuthInterceptor authInterceptor;

    public WebConfig(AuthInterceptor authInterceptor) {
        this.authInterceptor = authInterceptor;
    }

    @Override
    public void addViewControllers(ViewControllerRegistry registry) {
        // 带斜杠与不带斜杠两种输入都接住（Boot 3 默认不再自动补尾斜杠匹配）
        registry.addRedirectViewController("/admin/", "/admin/index.html");
        registry.addRedirectViewController("/admin", "/admin/index.html");
        // 用户端工作台（裁决 m09369 四页签门户，2026-12-15 由单聊天页升级；static/portal/）
        registry.addRedirectViewController("/portal/", "/portal/index.html");
        registry.addRedirectViewController("/portal", "/portal/index.html");
        // 旧地址 /chat 继续可用：重定向到门户，收藏过旧链接的人不迷路
        registry.addRedirectViewController("/chat/", "/portal/index.html");
        registry.addRedirectViewController("/chat", "/portal/index.html");
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        // JWT 验签：进门先核令牌，身份写 request attribute；验不过 401 直接挡回（AuthInterceptor 类头）
        registry.addInterceptor(authInterceptor)
                .addPathPatterns("/api/chat", "/api/docs", "/api/docs/**", "/api/admin/**");
    }
}
