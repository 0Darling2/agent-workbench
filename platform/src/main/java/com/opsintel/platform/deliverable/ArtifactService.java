package com.opsintel.platform.deliverable;

import com.opsintel.platform.gate.ApprovalService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * 交付物服务（阶段 6 / G6）：校验 → 落盘 → 元数据 → 发布审批 → 签名下载。
 *
 * 职责边界：engine 沙箱只"生成字节"，本服务负责"这批字节能不能被信任、能不能给人下载"。
 * 为什么校验放平台而非 engine：engine 是被模型驱动的一侧，让被驱动方自己宣布"我校验过了"没有意义；
 *   平台独立重算 sha256、独立查文件头，才构成可信证据（G6 断言1 的硬证据来源）。
 *
 * 发布为什么走 L2：交付物对外发布是不可逆的对外动作（AGENTS.md 决策纪律），
 *   必须人工批准；这里复用 ApprovalService 的一次性通行证，且**通行证永不出平台**
 *   （与 replan 的 /gate 同一套做法：平台既是审批方又是执行方，验签在内部完成）。
 *
 * 下载 token 与审批通行证的**故意差别**：审批通行证一次性核销；下载 token 在有效期内可重复使用——
 *   产物发布后就是要给人反复下载的，一次性会让"发个链接给同事"直接失效。
 */
@Service
public class ArtifactService {

    /** 产物白名单与文件头：扩展名可伪造，文件头不行。与 engine 沙箱侧同一套常量，两侧各验一次。 */
    private static final Map<String, byte[]> MAGIC = Map.of(
            "xlsx", new byte[]{'P', 'K', 0x03, 0x04},
            "pdf", "%PDF-".getBytes(StandardCharsets.US_ASCII));

    private static final long MAX_BYTES = 20L * 1024 * 1024;   // 与沙箱上限一致：报告不该更大

    private final JdbcTemplate jdbc;
    private final ApprovalService approval;
    private final Path storageDir;
    private final String downloadSecret;
    private final long downloadTtlSeconds;

    public ArtifactService(JdbcTemplate jdbc,
                           ApprovalService approval,
                           @Value("${opsintel.artifacts.dir:../var/artifacts}") String dir,
                           @Value("${opsintel.artifacts.download-secret:dev-only-opsintel-download-secret-change-me}") String secret,
                           @Value("${opsintel.artifacts.download-ttl-seconds:3600}") long ttl) {
        this.jdbc = jdbc;
        this.approval = approval;
        this.storageDir = Path.of(dir).toAbsolutePath().normalize();
        this.downloadSecret = secret;
        this.downloadTtlSeconds = ttl;
    }

    /**
     * 接收一批产物（同一次报告的 xlsx + pdf）。
     * 入参：标题/来源会话/创建者/文件列表（kind + 字节）。出参：report_group 与每个文件的校验结果。
     * 任一文件校验失败即整组拒收——半组产物没有交付价值，还会让发布状态含混。
     */
    public Map<String, Object> receive(String title, String threadId, String createdBy,
                                       List<Map<String, Object>> files) throws IOException {
        if (files == null || files.isEmpty()) {
            throw new IllegalArgumentException("没有产物");
        }
        Files.createDirectories(storageDir);
        UUID group = UUID.randomUUID();
        List<Map<String, Object>> saved = new ArrayList<>();

        // 先全部校验再落盘：避免"第一个写成功第二个失败"留下孤儿文件
        List<byte[]> payloads = new ArrayList<>();
        for (Map<String, Object> f : files) {
            String kind = String.valueOf(f.get("kind"));
            byte[] data = (byte[]) f.get("data");
            byte[] magic = MAGIC.get(kind);
            if (magic == null) {
                throw new IllegalArgumentException("不支持的产物类型: " + kind);
            }
            if (data == null || data.length == 0) {
                throw new IllegalArgumentException(kind + " 内容为空");
            }
            if (data.length > MAX_BYTES) {
                throw new IllegalArgumentException(kind + " 超过大小上限 " + MAX_BYTES);
            }
            if (!startsWith(data, magic)) {
                throw new IllegalArgumentException(kind + " 文件头校验失败（内容与扩展名不符）");
            }
            payloads.add(data);
        }

        for (int i = 0; i < files.size(); i++) {
            String kind = String.valueOf(files.get(i).get("kind"));
            byte[] data = payloads.get(i);
            UUID id = UUID.randomUUID();
            Path path = storageDir.resolve(id + "." + kind);
            Files.write(path, data);
            String sha = sha256Hex(data);   // 服务端自算，不信 engine 上报的值
            jdbc.update("""
                    INSERT INTO artifact (artifact_id, report_group, title, kind, storage_path,
                                          bytes, sha256, status, thread_id, created_by)
                    VALUES (?::uuid, ?::uuid, ?, ?, ?, ?, ?, 'verified', ?, ?)
                    """, id.toString(), group.toString(), title, kind, path.toString(),
                    (long) data.length, sha, threadId, createdBy);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("artifact_id", id.toString());
            row.put("kind", kind);
            row.put("bytes", data.length);
            row.put("sha256", sha);
            row.put("status", "verified");
            saved.add(row);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", "VERIFIED");
        out.put("report_group", group.toString());
        out.put("files", saved);
        out.put("message", "产物已过校验并入库；尚未发布，此时不可下载。对外发布需人工批准（L2）。");
        return out;
    }

    /**
     * 发布一组产物（L2）。入参：组号、请求者、审批单号（可空）。
     * 无单号 → 建审批单返 APPROVAL_REQUIRED；有单号 → 取通行证+验签核销 → 置 published 并发下载链接。
     * 为什么把"申请"和"执行"放同一个方法：与 DecisionController.gate 同构，
     *   通行证只在平台内部流转，模型上下文里永远只有 decision_id。
     */
    public Map<String, Object> publish(String reportGroup, String requestedBy, String decisionId) {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT artifact_id, kind, status FROM artifact WHERE report_group = ?::uuid", reportGroup);
        if (rows.isEmpty()) {
            throw new IllegalArgumentException("产物组不存在: " + reportGroup);
        }
        Map<String, Object> args = new LinkedHashMap<>();
        args.put("report_group", reportGroup);

        if (decisionId == null || decisionId.isBlank()) {
            return approval.requestApproval("publish_artifact", args, requestedBy);
        }
        UUID did = UUID.fromString(decisionId);
        String token = approval.getToken(did);
        if (token == null) {
            throw new SecurityException("审批单未批准/已使用/已过期，不能发布");
        }
        // 验签绑定：工具名 + 参数摘要（改了组号就通不过），并核销一次性通行证
        approval.verifyAndConsume(token, "publish_artifact", approval.computeArgsDigest(args));

        jdbc.update("""
                UPDATE artifact SET status = 'published', published_at = now(), decision_id = ?::uuid
                WHERE report_group = ?::uuid AND status = 'verified'
                """, decisionId, reportGroup);

        List<Map<String, Object>> links = new ArrayList<>();
        for (Map<String, Object> r : rows) {
            String aid = String.valueOf(r.get("artifact_id"));
            links.add(Map.of("artifact_id", aid, "kind", String.valueOf(r.get("kind")),
                    "download_url", "/api/artifacts/" + aid + "/download?token=" + issueDownloadToken(aid)));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", "PUBLISHED");
        out.put("report_group", reportGroup);
        out.put("decision_id", decisionId);
        out.put("downloads", links);
        out.put("message", "已批准发布，下载链接在有效期内可重复使用。");
        return out;
    }

    /** 签发下载 token：payload = artifactId|过期时间戳，签名 = HmacSHA256(payload)。 */
    public String issueDownloadToken(String artifactId) {
        long exp = Instant.now().getEpochSecond() + downloadTtlSeconds;
        String payload = artifactId + "|" + exp;
        return b64(payload.getBytes(StandardCharsets.UTF_8)) + "." + b64(hmac(payload));
    }

    /**
     * 校验下载 token 并取文件字节。入参：产物 id、token。出参：kind + 字节。
     * 四道闸：格式 → 签名（常数时间比） → 过期 → 绑定对象；再查库要求 status=published。
     * 为什么"未发布"也拒：G6 断言2——过校验 ≠ 可下载，发布是独立的人工决定。
     */
    public Map<String, Object> download(String artifactId, String token) throws IOException {
        if (token == null || !token.contains(".")) {
            throw new SecurityException("下载令牌格式非法");
        }
        String[] parts = token.split("\\.", 2);
        byte[] payloadBytes;
        byte[] sig;
        try {
            payloadBytes = Base64.getUrlDecoder().decode(parts[0]);
            sig = Base64.getUrlDecoder().decode(parts[1]);
        } catch (IllegalArgumentException e) {
            throw new SecurityException("下载令牌编码非法");
        }
        String payload = new String(payloadBytes, StandardCharsets.UTF_8);
        if (!MessageDigest.isEqual(hmac(payload), sig)) {   // 常数时间比较，防时序侧信道
            throw new SecurityException("下载令牌签名非法");
        }
        String[] fields = payload.split("\\|");
        if (fields.length != 2 || !fields[0].equals(artifactId)) {
            throw new SecurityException("下载令牌与产物不匹配");
        }
        long exp;
        try {
            exp = Long.parseLong(fields[1]);
        } catch (NumberFormatException e) {
            throw new SecurityException("下载令牌过期字段非法");
        }
        if (Instant.now().getEpochSecond() > exp) {
            throw new SecurityException("下载令牌已过期");
        }
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT kind, storage_path, status, sha256 FROM artifact WHERE artifact_id = ?::uuid", artifactId);
        if (rows.isEmpty()) {
            throw new IllegalArgumentException("产物不存在");
        }
        Map<String, Object> row = rows.get(0);
        if (!"published".equals(row.get("status"))) {
            throw new SecurityException("产物尚未发布，不可下载（对外发布需人工批准）");
        }
        byte[] data = Files.readAllBytes(Path.of(String.valueOf(row.get("storage_path"))));
        // 落盘后再算一次：磁盘文件被替换/损坏也能发现（交付物完整性）
        if (!sha256Hex(data).equals(row.get("sha256"))) {
            throw new SecurityException("产物完整性校验失败（磁盘内容与入库摘要不一致）");
        }
        return Map.of("kind", String.valueOf(row.get("kind")), "data", data);
    }

    /** 台账查询（给人看的审计视图；阶段7 会做成 UI）。 */
    public List<Map<String, Object>> list(String group) {
        if (group == null || group.isBlank()) {
            return jdbc.queryForList("""
                    SELECT artifact_id, report_group, title, kind, bytes, sha256, status,
                           thread_id, created_by, decision_id, created_at, published_at
                    FROM artifact ORDER BY created_at DESC LIMIT 50
                    """);
        }
        return jdbc.queryForList("""
                SELECT artifact_id, report_group, title, kind, bytes, sha256, status,
                       thread_id, created_by, decision_id, created_at, published_at
                FROM artifact WHERE report_group = ?::uuid ORDER BY kind
                """, group);
    }

    // ---- 内部工具 ----

    private static boolean startsWith(byte[] data, byte[] prefix) {
        if (data.length < prefix.length) {
            return false;
        }
        for (int i = 0; i < prefix.length; i++) {
            if (data[i] != prefix[i]) {
                return false;
            }
        }
        return true;
    }

    private static String sha256Hex(byte[] data) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
            StringBuilder sb = new StringBuilder();
            for (byte b : digest) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 不可用", e);
        }
    }

    private byte[] hmac(String payload) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(downloadSecret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return mac.doFinal(payload.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new IllegalStateException("HMAC 计算失败", e);
        }
    }

    private static String b64(byte[] data) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(data);
    }
}