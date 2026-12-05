package com.opsintel.platform.business;

import org.springframework.stereotype.Component;

import java.util.concurrent.atomic.AtomicReference;

/**
 * 故障注入器（阶段 4 / G4，用户裁决"模拟故障开关" m03700）。
 *
 * <p>职责：持有一个可运行时切换的故障模式，让取数方法"假装" DB 挂了或慢查询，
 * 从而可控地演示 Resilience4j 熔断/慢调用/舱壁，而不必真杀共享的 PostgreSQL。
 *
 * <p>三种模式：
 * <ul>
 *   <li>NONE：正常（默认）。</li>
 *   <li>DB_DOWN：取数抛 {@link BusinessDbException}，模拟数据库连不上 → 熔断器计失败 → 开熔断。</li>
 *   <li>SLOW：取数前 sleep slowMs，模拟慢查询 → 超过 slowCallDurationThreshold 记慢调用 → 慢调用率开熔断。</li>
 * </ul>
 *
 * <p>为什么用 AtomicReference：模式由调试端点(另一线程)写、取数线程读，原子引用保证可见性，无需锁。
 * 为什么是"模拟"而非真杀 DB（用户裁决）：PG 是业务+评测共享库，真杀全停、重启麻烦；
 *   模拟开关干净可控，熔断开/关/恢复都能反复演示，G4 数字表可复现。
 */
@Component
public class FaultInjector {

    /** 故障模式枚举。 */
    public enum Mode { NONE, DB_DOWN, SLOW }

    private final AtomicReference<Mode> mode = new AtomicReference<>(Mode.NONE);
    private volatile long slowMs = 2000;   // SLOW 模式的休眠时长，默认 2s（> 1s 慢调用阈值）

    /** 调试端点调用：切换故障模式。slowMs 仅 SLOW 模式有意义。 */
    public void set(Mode newMode, Long slowMillis) {
        mode.set(newMode == null ? Mode.NONE : newMode);
        if (slowMillis != null && slowMillis > 0) {
            this.slowMs = slowMillis;
        }
    }

    public Mode getMode() {
        return mode.get();
    }

    public long getSlowMs() {
        return slowMs;
    }

    /**
     * 取数方法在访问 DB 前调用的"故障闸"。
     * DB_DOWN → 抛 BusinessDbException；SLOW → sleep；NONE → 直接放行。
     * 为什么放在取数最前面：让故障命中每一次 DB 访问，熔断器才能统计到失败/慢调用。
     */
    public void guard() {
        Mode m = mode.get();
        if (m == Mode.DB_DOWN) {
            throw new BusinessDbException("注入故障：业务库不可用（DB_DOWN 模拟）");
        }
        if (m == Mode.SLOW) {
            try {
                Thread.sleep(slowMs);   // 模拟慢查询：拖长单次调用，触发慢调用统计
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new BusinessDbException("注入故障：慢查询被中断");
            }
        }
    }
}