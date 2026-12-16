# wiki/10 · 阶段 6 沙箱交付（G6）

> 门禁：一条研究任务端到端结束于**可下载、过校验、经批准发布**的报告。
> 设计文档：[docs/design/阶段6设计.md](../design/阶段6设计.md)（含三项用户裁决与诚实边界）。

---

## 1. 链路

```
用户"出一份华东仓 SKU-001 分析报告，要 Excel 和 PDF"
  → agent 取数 query_value / query_turnover        ← 数值必须来自工具
  → build_report(spec_json)                        engine/app/deliverables/tools.py
      → validate_spec                              engine/app/sandbox/spec.py（体量/类型上限）
      → runner.run                                 engine/app/sandbox/runner.py
          子进程 python -I build_report.py         engine/app/sandbox/build_report.py
            openpyxl → report.xlsx
            reportlab(CID STSong-Light) → report.pdf
          收产物：白名单 + magic bytes + sha256 + 20MB 上限
      → POST platform /api/artifacts (multipart, X-Contract-Version: 1)
          ArtifactService.receive                  独立重算 sha256、独立查文件头
          落盘 var/artifacts/<id>.<ext>
          artifact 表 status=verified              ← 元数据回写
      ← report_group（此时**不可下载**）
  → publish_artifact(report_group)                 L2 对外发布
      → POST /api/artifacts/{group}/publish
          无 decision_id → ApprovalService.requestApproval → APPROVAL_REQUIRED
  → 人工 POST /api/decisions/{id}/approve
  → publish_artifact(report_group, decision_id)
      → getToken + verifyAndConsume（通行证永不出平台）
      → status=published + 签名下载链接
  → GET /api/artifacts/{id}/download?token=...
      四道闸：格式 → HMAC 签名 → 过期 → 绑定对象；再查 status=published；落盘后再算一次 sha256
```

---

## 2. 承重决策（面试要能讲）

| # | 决策 | 为什么 | 代价 |
|---|---|---|---|
| 1 | **模型不写代码，只提供数据** | 让模型写任意代码再执行＝把提示注入升级成任意代码执行；固定脚本+schema 校验把攻击面从代码缩到数据 | 不能演示"agent 自由写分析脚本" |
| 2 | **校验放平台，不放 engine** | engine 是被模型驱动的一侧，让它自己宣布"我校验过了"没有意义；平台独立重算才构成证据 | 多一次上传 |
| 3 | **生成与发布拆成两个工具** | 把不可逆动作单独暴露，模型必须显式走一次审批，无法"顺手"发出去 | 多一轮对话 |
| 4 | **下载 token 可重复使用，审批通行证一次性** | 发布后的产物就是要给人反复下载；审批是一次性授权，两者语义不同 | 下载链接泄露即可下载（故设 1h 有效期） |
| 5 | **下载密钥与审批密钥分开** | 泄露下载密钥不该导致能伪造审批通行证（权限最小化） | 多一个配置项 |
| 6 | **后台 deep_research 只给 build_report，不给 publish** | 后台无人盯着，不可逆对外动作必须回到前台由人批准 | 后台报告需前台接手发布 |
| 7 | **一次报告两文件共享 report_group，按组批准** | 避免"Excel 批了 PDF 没批"的半发布状态 | 多一列 |
| 8 | **校验含最低内容要求**（≥1 小节；Excel 必须带数据表） | 只校验格式会让空壳报告一路绿灯发布（真实发生过，见 §5.5） | 纯文字型报告也要给一张表 |

---

## 3. 沙箱到底隔离了什么（逐条可验证）

| 措施 | 实现 | 挡什么 |
|---|---|---|
| 独立临时目录 | `engine/.sandbox/<run_id>/`，跑完即删 | 产物污染仓库、跨任务串数据 |
| 超时强杀 | `subprocess.run(timeout=30)` | 死循环拖垮 engine |
| 环境白名单 | 只给 `PYTHONUTF8`/`PYTHONIOENCODING`/`TEMP`/`SystemRoot`，**不给任何密钥** | 沙箱内偷密钥外发 |
| 解释器隔离 | `python -I` | 意外加载用户 site 环境 |
| 输出截断 | stdout/stderr 各 4000 字符 | 日志炸内存 |
| 产物白名单 | 只收 `.xlsx`/`.pdf` + magic bytes（`PK\x03\x04` / `%PDF-`） | 伪装产物 |
| 体量上限 | 8 小节 / 200 行 / 10 列 / 单元格 200 字符 / 单文件 20MB | 打爆磁盘 |

**没做（如实说）**：文件系统 jail、网络禁用、cgroup 资源限制、用户降权。
这些要容器或 seccomp；本机无 Docker（用户裁决），**不声称容器级隔离**。

---

## 4. 关键文件

| 侧 | 文件 | 职责 |
|---|---|---|
| engine | `app/sandbox/spec.py` | 规格校验（SpecError 与执行失败严格区分） |
| engine | `app/sandbox/build_report.py` | 沙箱内固定生成器（openpyxl / reportlab） |
| engine | `app/sandbox/runner.py` | 隔离执行 + 收产物 + 故障注入 |
| engine | `app/deliverables/tools.py` | build_report / publish_artifact |
| platform | `deliverable/ArtifactService.java` | 校验/落盘/发布/签名下载 |
| platform | `deliverable/ArtifactController.java` | 上传/台账/发布/下载四端点 |
| infra | `migrations/V8__artifact.sql` | artifact 表（verified→published） |

---

## 5. 踩坑

1. **中文 PDF 不依赖系统字体**：reportlab 用内置 CID 字体 `STSong-Light`，
   避免"换台机器中文变方块"。HTML→PDF 那条路要 weasyprint/GTK，Windows 上装不稳，放弃。
2. **Excel 数值保持数值类型**：全存成文本会让下游没法求和/排序，交付物就不"可用"了。
   实测读回 `[1, 'SKU-030', 'WH-EAST', 39.3]` 类型为 `int/str/str/float`。
3. **故障状态是进程内的**：G6 断言5 首跑假失败——harness 在本进程 `set_fault`，
   而 engine 是另一个进程，开关根本没生效（1.0s 就"成功"生成了）。
   修法：HTTP 打开服务端开关 → **走真实对话**触发 → 看工具是否报 `SANDBOX_TIMEOUT`。
4. **健康检查要绕系统代理**：`Invoke-WebRequest` 默认走 IE 代理（127.0.0.1:7897），
   检查 127.0.0.1 会失败；设 `NO_PROXY=127.0.0.1,localhost` 后正常。
5. **"过校验"不等于"能用"（本阶段最值得讲的坑）**：首版 G6 五条断言全绿——
   文件生成了、文件头对了、审批走了、下载字节一致——但把下载到的 Excel 打开，
   只有"报告标题 / 参考日"两行，**摘要空、没有数据表**。模型给了一个只有 title 的 spec，
   而校验只查"格式合法 + 体量不超"，于是空壳一路绿灯发布给了用户。
   两处修补：
   - `spec.py` 加最低内容要求：至少一个小节；要 Excel 就必须至少有一张带数据行的表格（硬拒，不静默放过）。
   - G6 加断言 5：解析**真正下载到的字节**，要求有数据表且含取数工具返回的真值（331）。
   教训与阶段 5 记忆假 PASS 同源：**断言要断在"用户拿到的东西"上，不是断在"流程走完了"上。**

---

## 6. G6 验收（6/6 PASS）

报告：`eval/reports/g6-20261208-125159.json`；样本产物：`docs/samples/sample-report.{xlsx,pdf}`。

| # | 断言 | 真证据 |
|---|---|---|
| 1 | 一条真实请求产出 xlsx+pdf 并过平台校验 | group=7a7363ac，kinds=[pdf,xlsx]，status 均 verified，前台 22.9s |
| 2 | 未发布不可下载 / 伪造令牌被拒 | 无令牌 403、伪造令牌 403 |
| 3 | 发布必须经人工批准 | status=APPROVAL_REQUIRED，decision=9541b2cb |
| 4 | 批准后真能下载且字节一致 | status=PUBLISHED，下载 sha256 与库中一致，PDF 3226B |
| 5 | **交付物内容可用（不是空壳）** | 下载到的 xlsx sheets=[概览, 关键指标]，含工具真值 **331 件 / 16.1 天** |
| 6 | 沙箱超时强杀且引擎不崩 | 注入 timeout 后真实对话 62.8s，工具报 SANDBOX_TIMEOUT，engine /ok 仍 true |

断言 5 是**补上去的**：首版五条全绿，但下载下来的 Excel 只有"标题+参考日"两行——
流水线通了、报告是空的。详见 §5 踩坑 5。

复跑：

```powershell
.\scripts\run-postgres.ps1     # 常驻
.\scripts\run-platform.ps1     # 常驻
.\scripts\run-engine.ps1       # 常驻
.\scripts\run-g6.ps1
```

---

## 7. 边界

- 本地目录存储：无跨机分发能力；换对象存储只需替换 `ArtifactService` 的落盘与签名两段。
- 进程级沙箱：非容器隔离，见 §3。
- 发布后台报告需前台接手（设计如此，不是缺陷）。