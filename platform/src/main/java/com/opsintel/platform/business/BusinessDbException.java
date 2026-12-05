package com.opsintel.platform.business;

/**
 * 模拟业务库故障异常（阶段 4 / G4，故障注入用）。
 *
 * <p>职责：当 FaultInjector 处于 DB_DOWN 模式时，取数方法抛出它，模拟"数据库连不上/查询失败"。
 * 为什么自定义异常而非直接抛 SQLException：① 语义清晰（这是注入的故障，不是真 SQL 写错）；
 *   ② Resilience4j 的 recordExceptions/retryExceptions 按类型精确匹配它，不误伤别的异常。
 * 它被 CircuitBreaker 计为失败、被 Retry 重试，与真实 JDBC 故障走同一条容错路径。
 */
public class BusinessDbException extends RuntimeException {
    public BusinessDbException(String message) {
        super(message);
    }
}