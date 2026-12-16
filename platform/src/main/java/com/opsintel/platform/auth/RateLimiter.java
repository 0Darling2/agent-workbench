package com.opsintel.platform.auth;

import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;

import org.springframework.stereotype.Component;

/**
 * 内存固定窗口限流器（并发加固 P4，裁决 m11641 选 A1+A2）。
 *
 * 职责：给"登录防爆破"与"上传防滥用"两个口子提供 tryAcquire(key, 限额/分钟) 判定，
 *   超额返回 false，调用方自己决定 429 话术（AuthController / DocController）。
 *
 * 为什么是固定窗口而不是滑动窗口/令牌桶：
 *   本项目边界=单副本 dev/部署演示（AGENTS §3 无多副本），固定窗口 40 行、无依赖、
 *   可被单测钉死；滑动窗口的精度收益在"防脚本爆破"这个量级上不存在。
 *   临界双倍突发（窗口交界处最多 2×限额）是已知代价，如实记录（wiki/14）。
 * 为什么不用 Redis：AGENTS §3 旧条目"Redis 登录态限流"是设计期设想，全仓 grep 证实
 *   Redis 零代码引用——与其为限流引入一个新中间件（部署面+1、故障面+1），
 *   不如内存实现与"单副本"边界自洽。多副本真上线时再换 Redis INCR+EXPIRE（迁移面就这一个类）。
 *
 * 并发正确性：ConcurrentHashMap.compute 对同 key 原子——"判窗口翻转+建窗"不会竞态双建；
 *   计数用 AtomicInteger.incrementAndGet，多线程同窗口各自拿到唯一序号，判定无锁。
 * 内存卫生：key 含客户端 IP（登录）会随扫描流量增长；超过 SWEEP_THRESHOLD 时顺手清扫
 *   过期窗口（懒清扫，不起后台线程——单副本演示形态不值得养定时器）。
 */
@Component
public class RateLimiter {

    /** 窗口宽度固定 1 分钟（毫秒）。为什么写死不配置：限额可配、窗口可配=配置面翻倍，没有需求支撑。 */
    private static final long WINDOW_MILLIS = 60_000L;

    /** 桶数量超过此值时触发一次懒清扫（防恶意换 IP 打爆内存；正常演示流量远到不了）。 */
    private static final int SWEEP_THRESHOLD = 10_000;

    /** 一个 key 的当前窗口：所属分钟桶 + 计数。minute 用"epoch 分钟数"表示，翻转=桶号变了。 */
    private static final class Window {
        final long minute;
        final java.util.concurrent.atomic.AtomicInteger count = new java.util.concurrent.atomic.AtomicInteger();

        Window(long minute) {
            this.minute = minute;
        }
    }

    private final ConcurrentHashMap<String, Window> buckets = new ConcurrentHashMap<>();

    /** 时钟注入点：生产=System::currentTimeMillis；单测注入假时钟钉"窗口翻转"行为（不用真等 60s）。 */
    private final LongSupplier clock;

    public RateLimiter() {
        this(System::currentTimeMillis);
    }

    /** 测试构造器（包内可见即可——测试同包）。 */
    RateLimiter(LongSupplier clock) {
        this.clock = clock;
    }

    /**
     * 判定并计数：key 在当前分钟窗口内的第 N 次请求，N<=limitPerMinute 放行。
     * 入参：key=业务命名空间+主体（如 "login:127.0.0.1"、"upload:u_ops_alice"）；limitPerMinute=窗口限额。
     * 出参：true=放行，false=超额（调用方转 429）。
     * 为什么先计数后判定（而不是先查后加）：查/加两步之间有竞态窗口，
     *   incrementAndGet 一步拿到唯一序号，天然原子。
     */
    public boolean tryAcquire(String key, int limitPerMinute) {
        long now = clock.getAsLong();
        long minute = now / WINDOW_MILLIS;
        Window w = buckets.compute(key, (k, old) -> (old == null || old.minute != minute)
                ? new Window(minute)
                : old);
        if (buckets.size() > SWEEP_THRESHOLD) {
            sweepExpired(minute);
        }
        return w.count.incrementAndGet() <= limitPerMinute;
    }

    /**
     * 距当前窗口重置还有几秒（向上取整，至少 1）：给 429 的 Retry-After 与中文话术用。
     * 为什么话术要带秒数：本项目错误话术纪律="说清原因+下一步动作"，光说"太频繁"用户不知道等多久。
     */
    public long secondsUntilReset() {
        long elapsedInWindow = clock.getAsLong() % WINDOW_MILLIS;
        long remainMillis = WINDOW_MILLIS - elapsedInWindow;
        return Math.max(1, (remainMillis + 999) / 1000);
    }

    /** 懒清扫：删掉所有不属于当前分钟桶的窗口（它们已永不命中，纯占内存）。 */
    private void sweepExpired(long currentMinute) {
        buckets.entrySet().removeIf(e -> e.getValue().minute != currentMinute);
    }
}
