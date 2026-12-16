package com.opsintel.platform.web;

import java.nio.charset.StandardCharsets;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import com.fasterxml.jackson.databind.JsonNode;
import com.opsintel.platform.auth.AuthInterceptor;
import com.opsintel.platform.engine.EngineClient;

import jakarta.servlet.http.HttpServletRequest;

/**
 * 文档上传出口（阶段 2 / G2）。职责：浏览器/脚本上传制度文档的唯一入口，转 engine 内部入库链。
 * 架构红线：engine 不对外——上传必须经 platform。
 * JWT 收口（裁决 m09983）：上传是"身份承载口"（owner 写进隔离两元），userId 改从令牌 claims 取；
 * multipart 里的 userId 字段仅 auth 开关关闭时作旧行为回退（与 ChatController 同一纪律）。
 * 为什么 multipart 而不是 base64 JSON：文件语义天然 multipart，5MB 上限在 yml 配（防误传打爆内存）。
 */
@RestController
@RequestMapping("/api/docs")
public class DocController {

    private final EngineClient engine;

    public DocController(EngineClient engine) {
        this.engine = engine;
    }

    /** 上传一份 md/txt 制度文档；documentId 缺省用文件名去后缀（DOC-001.md → DOC-001）。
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
        String filename = file.getOriginalFilename() == null ? "doc.md" : file.getOriginalFilename();
        String docId = documentId != null ? documentId
                : filename.replaceAll("\\.[^.]+$", "");
        String content = new String(file.getBytes(), StandardCharsets.UTF_8);  // 语料约定 UTF-8
        return engine.ingestDocument(userId, threadId, docId, filename, content, rebuild).block();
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
}