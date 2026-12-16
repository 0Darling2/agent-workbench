package com.opsintel.platform.web;

import java.util.Locale;
import java.util.Set;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import org.springframework.web.server.ResponseStatusException;

import com.fasterxml.jackson.databind.JsonNode;
import com.opsintel.platform.auth.AuthInterceptor;
import com.opsintel.platform.engine.EngineClient;

import jakarta.servlet.http.HttpServletRequest;

/**
 * 文档上传出口（阶段 2 / G2；阶段 8 扩多格式）。职责：浏览器/脚本上传语料文档的唯一入口，转 engine 内部入库链。
 * 架构红线：engine 不对外——上传必须经 platform。
 * JWT 收口（裁决 m09983）：上传是"身份承载口"（owner 写进隔离两元），userId 改从令牌 claims 取；
 * multipart 里的 userId 字段仅 auth 开关关闭时作旧行为回退（与 ChatController 同一纪律）。
 * 阶段 8 多格式（裁决 m11005 选 A）：支持 md/txt/pdf/pptx/docx（学生传老师课件做语料）；
 * platform 只做扩展名白名单 + 转发原始字节（base64），解析判型在 engine（magic bytes）——
 * 旧版把一切字节当 UTF-8 硬解，传 PPTX 会乱码入库（沉默故障），现已堵死。
 * 为什么 multipart 而不是让前端发 base64 JSON：文件语义天然 multipart，10MB 上限在 yml 配（防误传打爆内存）。
 */
@RestController
@RequestMapping("/api/docs")
public class DocController {

    /** 扩展名白名单：收什么格式是产品决策，写在门口（engine 还有一道 magic bytes 实物验证，两层防线）。 */
    private static final Set<String> ALLOWED_EXT = Set.of("md", "txt", "pdf", "pptx", "docx");

    /** 上传限流（P4，裁决 m11641）：每用户每分钟 10 篇。为什么按用户不按 IP：上传必须带令牌
     *  （拦截器已验），身份比 IP 更稳（NAT 出口多用户共享 IP 会误伤）；10=正常批量灌库节奏
     *  （ingest_corpus 30 篇也带 rebuild=false 节流），脚本爆破式上传当场 429。 */
    static final int UPLOAD_LIMIT_PER_MINUTE = 10;

    private final EngineClient engine;
    private final com.opsintel.platform.auth.RateLimiter rateLimiter;

    public DocController(EngineClient engine, com.opsintel.platform.auth.RateLimiter rateLimiter) {
        this.engine = engine;
        this.rateLimiter = rateLimiter;
    }

    /** 上传一份语料文档（md/txt/pdf/pptx/docx）；documentId 缺省用文件名去后缀（第1讲.pptx → 第1讲）。
     *  rebuild 默认 true（单篇即时重建 BM25）；批量灌库传 false 只写 Chroma，批末调 /api/docs/rebuild 一次。 */
    @PostMapping(consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public JsonNode upload(@RequestParam("file") MultipartFile file,
                           @RequestParam(value = "userId", required = false) String userIdParam,
                           @RequestParam("threadId") String threadId,
                           @RequestParam(value = "documentId", required = false) String documentId,
                           @RequestParam(value = "rebuild", defaultValue = "true") boolean rebuild,
                           HttpServletRequest servletRequest)
            throws Exception {
        String userId = resolveUserId(userIdParam, servletRequest);
        // P4 限流闸：先于白名单校验——被限的请求连文件字节都不读（省内存省 CPU，爆破成本转嫁等待）
        if (!rateLimiter.tryAcquire("upload:" + userId, UPLOAD_LIMIT_PER_MINUTE)) {
            throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS,
                    "上传过于频繁（每用户每分钟最多 " + UPLOAD_LIMIT_PER_MINUTE + " 篇），请 "
                            + rateLimiter.secondsUntilReset() + " 秒后再试");
        }
        String filename = file.getOriginalFilename() == null ? "doc.md" : file.getOriginalFilename();
        if (!isAllowed(filename)) {
            // fail-loud 第一道闸：白名单外当场说清收了什么、拒了什么（不落到 engine 才报）
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "不支持的文件格式：" + extOf(filename) + "（只收 md/txt/pdf/pptx/docx；Excel/图片等如实拒绝，扫描版 PDF 无文字也会拒）");
        }
        String docId = documentId != null ? documentId
                : filename.replaceAll("\\.[^.]+$", "");
        try {
            // 原始字节直接转发：platform 不解码不解析（判型解析在 engine extract.py，职责分层）
            return engine.ingestDocument(userId, threadId, docId, filename, file.getBytes(), rebuild).block();
        } catch (WebClientResponseException e) {
            // engine 的状态码原样透传不吞成 500：400（坏文件/扫描版/超上限）话术前缀"被拒"；
            // 429（engine 并发闸满）/503（向量化依赖故障）前缀"暂不可行"——"拒"与"忙"是两种事实，
            // 话术混用会让用户把依赖故障误读成自己文件有问题
            int code = e.getStatusCode().value();
            String prefix = (code == 429 || code == 503) ? "文档入库暂不可行：" : "文档入库被拒：";
            throw new ResponseStatusException(HttpStatus.valueOf(code),
                    prefix + e.getResponseBodyAsString(), e);
        }
    }

    /** 批末统一重建 BM25：批量上传（rebuild=false）结束后调一次，避免逐篇全量重建（O(N²)→O(N)）。
     *  身份无关（重建是全量索引操作），但仍在 /api/docs/** 保护名单内：要有合法令牌才能碰。 */
    @PostMapping("/rebuild")
    public JsonNode rebuild() {
        return engine.rebuildIndex().block();
    }

    /** 我的文档清单（门户「我的文档」页签，裁决 m09369）：按身份列 document_id+chunk 数。
     *  隔离在 engine 侧按 user 腿过滤（裁决 m02936 两元）；JWT 上线后"我的"=令牌里的人，
     *  查询参数 userId 不能越权看别人的清单（服务端直接无视它，除非 auth 开关关闭）。 */
    @GetMapping
    public JsonNode list(@RequestParam(value = "userId", required = false) String userIdParam,
                         HttpServletRequest servletRequest) {
        return engine.listDocuments(resolveUserId(userIdParam, servletRequest)).block();
    }

    /**
     * 身份解析唯一落点：attribute（令牌验签产物）优先，参数仅回退。
     * 为什么回退链末端抛 400 而不是缺省 u_ops_alice：auth 关着又不传 userId=调用方 bug，
     *   静默缺省会把文档灌到 alice 名下造成"数据串门"假象（对话可以缺省演示身份，入库不行）。
     */
    private String resolveUserId(String userIdParam, HttpServletRequest servletRequest) {
        Object attrUserId = servletRequest.getAttribute(AuthInterceptor.ATTR_USER_ID);
        if (attrUserId != null) {
            return (String) attrUserId;
        }
        if (userIdParam != null && !userIdParam.isBlank()) {
            return userIdParam; // opsintel.auth.enabled=false 的旧行为兼容（评测/调试逃生门）
        }
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "缺少身份：请带 JWT 令牌或 userId 参数");
    }

    /** 取小写扩展名（无点/尾点都归空串=必拒）。static 包私有：DocControllerExtTest 直接钉行为。 */
    static String extOf(String filename) {
        int dot = filename.lastIndexOf('.');
        return dot < 0 || dot == filename.length() - 1
                ? ""
                : filename.substring(dot + 1).toLowerCase(Locale.ROOT);
    }

    /** 白名单判定。为什么用 Locale.ROOT：土耳其语 locale 下 "I".toLowerCase() 会变 "ı"——
     *  扩展名比较必须与运行机器语言无关（经典 i18n 坑，一次写对）。 */
    static boolean isAllowed(String filename) {
        return ALLOWED_EXT.contains(extOf(filename));
    }
}