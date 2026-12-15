package com.opsintel.platform.web;

import java.nio.charset.StandardCharsets;

import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import com.fasterxml.jackson.databind.JsonNode;
import com.opsintel.platform.engine.EngineClient;

/**
 * 文档上传出口（阶段 2 / G2）。职责：浏览器/脚本上传制度文档的唯一入口，转 engine 内部入库链。
 * 架构红线：engine 不对外——上传必须经 platform；隔离三元组在这里声明（阶段 3 换认证注入）。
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
                           @RequestParam("userId") String userId,
                           @RequestParam("threadId") String threadId,
                           @RequestParam(value = "documentId", required = false) String documentId,
                           @RequestParam(value = "rebuild", defaultValue = "true") boolean rebuild)
            throws Exception {
        String filename = file.getOriginalFilename() == null ? "doc.md" : file.getOriginalFilename();
        String docId = documentId != null ? documentId
                : filename.replaceAll("\\.[^.]+$", "");
        String content = new String(file.getBytes(), StandardCharsets.UTF_8);  // 语料约定 UTF-8
        return engine.ingestDocument(userId, threadId, docId, filename, content, rebuild).block();
    }

    /** 批末统一重建 BM25：批量上传（rebuild=false）结束后调一次，避免逐篇全量重建（O(N²)→O(N)）。 */
    @PostMapping("/rebuild")
    public JsonNode rebuild() {
        return engine.rebuildIndex().block();
    }

    /** 我的文档清单（门户「我的文档」页签，裁决 m09369）：按身份列 document_id+chunk 数。
     *  隔离在 engine 侧按 user 腿过滤（裁决 m02936 两元），这里只传身份不传别的过滤条件。 */
    @GetMapping
    public JsonNode list(@RequestParam("userId") String userId) {
        return engine.listDocuments(userId).block();
    }
}