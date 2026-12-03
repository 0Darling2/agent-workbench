package com.opsintel.platform;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * platform 启动类（阶段 1 / G1）。
 * 职责：OpsIntel 对外唯一入口。浏览器只连 platform(:8080)，engine(:2024) 不对外。
 * 为什么这样分：认证/计费/审批/注册中心这些"平台治理"放 Java（你的优势区），
 * agent 编排/检索/沙箱放 Python（生态成熟区）——方案 B 的核心决策。
 *教材仓库参照：它把治理与编排混在一个 Python 服务里；我们刻意拆成两层。
 */
@SpringBootApplication
public class PlatformApplication {

    public static void main(String[] args) {
        SpringApplication.run(PlatformApplication.class, args);
    }
}
