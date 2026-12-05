"""engine 中间件包（阶段 4 / G4：模型侧容错）。

容错分工红线：业务故障归 Java Resilience4j（熔断/舱壁），模型故障归 Python middleware（fallback/重试/超时）。
本包放模型侧容错中间件，与 platform 的 Resilience4j 各管各的故障域。
"""