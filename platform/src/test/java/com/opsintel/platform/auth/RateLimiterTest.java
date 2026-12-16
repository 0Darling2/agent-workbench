package com.opsintel.platform.auth;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import org.junit.jupiter.api.Test;

/**
 * RateLimiter 单测（并发加固 P4，裁决 m11641）。
 *
 * 钉的是四类沉默故障：
 *   1. 窗口内超额不拒（限流形同虚设，爆破零成本）；
 *   2. 窗口翻转不重置（正常用户一分钟后仍被拒=误伤，比不限流更糟）；
 *   3. 并发竞态多放行（查/加两步之间的缝被钻）——固定时钟下 8 线程轰 3×限额，放行数必须恰=限额；
 *   4. secondsUntilReset 算错（429 话术让用户等错时间）。
 * 时钟注入假时钟：窗口翻转行为不用真等 60 秒（测试跑毫秒级，语义钉死）。
 */
class RateLimiterTest {

    /** 假时钟：测试手动拨表。 */
    private static final class FakeClock {
        final AtomicLong millis = new AtomicLong(1_700_000_000_000L);
    }

    private RateLimiter limiterWith(FakeClock clock) {
        return new RateLimiter(clock.millis::get);
    }

    @Test
    void allowsUpToLimitThenRejects() {
        FakeClock clock = new FakeClock();
        RateLimiter rl = limiterWith(clock);
        // 窗口内前 5 次放行
        for (int i = 1; i <= 5; i++) {
            assertTrue(rl.tryAcquire("login:1.2.3.4", 5), "第 " + i + " 次应放行");
        }
        // 第 6 次拒（这就是防爆破的那道墙）
        assertFalse(rl.tryAcquire("login:1.2.3.4", 5));
    }

    @Test
    void windowRolloverResetsCount() {
        FakeClock clock = new FakeClock();
        RateLimiter rl = limiterWith(clock);
        for (int i = 0; i < 5; i++) {
            rl.tryAcquire("login:1.2.3.4", 5);
        }
        assertFalse(rl.tryAcquire("login:1.2.3.4", 5));
        // 拨表跨过窗口边界（+60s 必进下一分钟桶）
        clock.millis.addAndGet(60_000L);
        assertTrue(rl.tryAcquire("login:1.2.3.4", 5), "新窗口应重新计数（否则误伤正常用户）");
    }

    @Test
    void keysAreIndependent() {
        FakeClock clock = new FakeClock();
        RateLimiter rl = limiterWith(clock);
        for (int i = 0; i < 5; i++) {
            rl.tryAcquire("login:1.1.1.1", 5);
        }
        assertFalse(rl.tryAcquire("login:1.1.1.1", 5));
        // 另一个 IP、另一类业务（upload）都不受牵连——限的是"谁在干什么"，不是全局限速
        assertTrue(rl.tryAcquire("login:2.2.2.2", 5));
        assertTrue(rl.tryAcquire("upload:u_ops_alice", 10));
    }

    @Test
    void concurrentHammeringNeverExceedsLimit() throws Exception {
        FakeClock clock = new FakeClock();   // 时钟冻结：窗口不翻转，放行总数必须恰=限额
        RateLimiter rl = limiterWith(clock);
        int threads = 8;
        int perThread = 15;                  // 总轰 120 次，限额 5
        AtomicInteger allowed = new AtomicInteger();
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch done = new CountDownLatch(threads);
        for (int t = 0; t < threads; t++) {
            new Thread(() -> {
                try {
                    start.await();
                    for (int i = 0; i < perThread; i++) {
                        if (rl.tryAcquire("login:9.9.9.9", 5)) {
                            allowed.incrementAndGet();
                        }
                    }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    done.countDown();
                }
            }).start();
        }
        start.countDown();
        done.await();
        // compute 原子建窗 + incrementAndGet 原子计数：多放一个都是竞态 bug
        assertEquals(5, allowed.get(), "并发下放行数必须恰等于限额");
    }

    @Test
    void secondsUntilResetIsCeilingOfRemainingWindow() {
        FakeClock clock = new FakeClock();
        // 把时钟拨到某分钟窗口的第 0 毫秒：剩整 60s
        clock.millis.set(60_000L * 28_333_333L);
        RateLimiter rl = limiterWith(clock);
        assertEquals(60, rl.secondsUntilReset());
        // 窗口过去 30.5s：剩 29.5s，向上取整=30（让用户多等 1s 也比早到再撞 429 好）
        clock.millis.addAndGet(30_500L);
        assertEquals(30, rl.secondsUntilReset());
        // 窗口最后一毫秒：至少给 1（给 0 的话 Retry-After: 0 等于让人立刻再撞墙）
        clock.millis.addAndGet(29_499L);
        assertEquals(1, rl.secondsUntilReset());
    }
}
