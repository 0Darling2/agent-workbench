package com.opsintel.platform.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.ViewControllerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * Web 层小修补：让管理端目录地址 /admin/ 也能打开（阶段 7 管理端，AGENTS §9）。
 *
 * 为什么需要：管理端是纯静态三件套（static/admin/ 下 index.html + app.js + vue.global.prod.js），
 * Spring Boot 的"欢迎页"机制只认**根目录**的 index.html；子目录 /admin/ 不会自动映射到
 * /admin/index.html，实测直接 404（Whitelabel Error Page），必须写全文件名才能开。
 * 文档与口头约定都写 /admin/，故在此补两条重定向，让约定地址真能开（2026-12-15 用户实测 404 后补）。
 *
 * 入参：Spring 容器回调 registry；出参：无（注册两条 302 重定向规则）。
 * 为什么用重定向而不是转发：静态资源走浏览器地址栏可见的真地址，刷新/收藏/相对路径资源加载都正常。
 */
@Configuration
public class WebConfig implements WebMvcConfigurer {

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
}
