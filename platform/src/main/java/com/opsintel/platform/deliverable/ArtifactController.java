package com.opsintel.platform.deliverable;

import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 交付物 REST（阶段 6 / G6）。两扇门分工与工单域一致：
 *   - /api/artifacts（上传）给 **engine 机器**调：沙箱生成完立刻上传，带契约版本头；
 *   - /publish 给 **engine 机器**调，但真正的批准动作 /api/decisions/{id}/approve 给 **人**；
 *   - /download 给 **人**（浏览器）：凭签名链接下载已发布产物。
 * 为什么上传不用 JSON base64：产物是二进制，multipart 少一次编解码、少 33% 体积，
 *   且 Spring 的 multipart 上限配置能直接当第一道体量闸。
 */
@RestController
@RequestMapping("/api/artifacts")
public class ArtifactController {

    private final ArtifactService artifacts;

    public ArtifactController(ArtifactService artifacts) {
        this.artifacts = artifacts;
    }

    /** engine 上传一组产物。入参 multipart：title/threadId/createdBy + files[]；出参校验结果与组号。 */
    @PostMapping(consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public ResponseEntity<?> upload(@RequestHeader(value = "X-Contract-Version", required = false) String version,
                                    @RequestParam("title") String title,
                                    @RequestParam(value = "threadId", required = false) String threadId,
                                    @RequestParam("createdBy") String createdBy,
                                    @RequestParam("files") MultipartFile[] files) {
        if (!"1".equals(version)) {
            return ResponseEntity.badRequest().body(Map.of("error", "契约版本不符，需要 X-Contract-Version: 1"));
        }
        try {
            List<Map<String, Object>> payload = new ArrayList<>();
            for (MultipartFile f : files) {
                String name = f.getOriginalFilename() == null ? "" : f.getOriginalFilename();
                int dot = name.lastIndexOf('.');
                String kind = dot < 0 ? "" : name.substring(dot + 1).toLowerCase();
                payload.add(Map.of("kind", kind, "data", f.getBytes()));
            }
            return ResponseEntity.ok(artifacts.receive(title, threadId, createdBy, payload));
        } catch (IllegalArgumentException e) {
            // 校验不过 = 数据问题，返 400 结构化错误（engine 会转成模型可见消息）
            return ResponseEntity.badRequest().body(Map.of("status", "REJECTED", "message", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.internalServerError().body(Map.of("status", "ERROR", "message", e.getMessage()));
        }
    }

    /** 台账查询（审计视图）。 */
    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(value = "group", required = false) String group) {
        return artifacts.list(group);
    }

    /**
     * 发布一组产物（L2）。无 decision_id → 建审批单；有 → 验签核销后置 published 并返下载链接。
     * 失败一律返 DENIED 而不是 500：发布被拒是**业务结果**，要让 engine 如实转述给用户。
     */
    @PostMapping("/{group}/publish")
    public ResponseEntity<?> publish(@PathVariable String group, @RequestBody Map<String, Object> body) {
        String requestedBy = String.valueOf(body.getOrDefault("requested_by", "unknown"));
        Object did = body.get("decision_id");
        try {
            return ResponseEntity.ok(artifacts.publish(group, requestedBy, did == null ? null : String.valueOf(did)));
        } catch (RuntimeException e) {
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("status", "DENIED");
            out.put("message", e.getMessage());
            return ResponseEntity.status(403).body(out);
        }
    }

    /** 凭签名链接下载已发布产物。任何校验失败都返 403，不泄露"存在但未发布"之外的信息。 */
    @GetMapping("/{id}/download")
    public ResponseEntity<?> download(@PathVariable String id,
                                      @RequestParam(value = "token", required = false) String token) {
        try {
            Map<String, Object> file = artifacts.download(id, token);
            String kind = String.valueOf(file.get("kind"));
            byte[] data = (byte[]) file.get("data");
            MediaType type = "pdf".equals(kind) ? MediaType.APPLICATION_PDF
                    : MediaType.parseMediaType("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
            return ResponseEntity.ok()
                    .contentType(type)
                    .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"report-" + id + "." + kind + "\"")
                    .body(data);
        } catch (SecurityException e) {
            return ResponseEntity.status(403).body(Map.of("status", "DENIED", "message", e.getMessage()));
        } catch (Exception e) {
            return ResponseEntity.status(404).body(Map.of("status", "NOT_FOUND", "message", e.getMessage()));
        }
    }

    /**
     * 人用取下载令牌（门户「交付物」页签，裁决 m09369）：返回 {download_url}，浏览器新开页签即下载。
     * 为什么安全边界没变：令牌本身不含权限，download() 仍校验「status=published + 签名 + 未过期 +
     *   落盘 sha256 复算」四道闸；dev 门户本就无鉴权（AGENTS §9），此端点只是把"发布那一刻返回链接"
     *   变成"随时可取链接"，未发布产物拿到令牌也下载不了（download 拒）。
     */
    @PostMapping("/{id}/download-token")
    public Map<String, Object> downloadToken(@PathVariable String id) {
        String token = artifacts.issueDownloadToken(id);
        return Map.of("download_url", "/api/artifacts/" + id + "/download?token=" + token);
    }
}