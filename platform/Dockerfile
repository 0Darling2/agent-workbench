# platform 部署镜像（部署形态 Docker 化，wiki/12 §10）。
# 职责：把 Spring Boot 主后端打成可独立运行的容器镜像。
# 为什么多阶段构建：第一段用 Maven+JDK 编译出 fat jar，第二段只带 JRE 运行——
#   成品镜像不含构建链与源码，体积小、攻击面小（部署形态的基本卫生）。
# 为什么先 COPY pom 单独拉依赖：Docker 按层缓存，改代码不改依赖时不重新下载
#   （Maven 依赖几百 MB，这层缓存是构建从 5 分钟变 30 秒的关键）。
# 为什么用阿里云镜像：Maven Central 境内直连不稳，aliyun 境内直达、构建不依赖代理。
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /build
COPY settings-docker.xml /root/.m2/settings.xml
COPY pom.xml .
# go-offline 允许失败（个别插件要源码才解析）：目的只是把依赖层缓存焐热，不作为构建门槛
RUN mvn -q -B dependency:go-offline || true
COPY src ./src
# -DskipTests：单测在 CI/本机跑（mvn test），镜像构建只关心产物；测试绿不绿由门禁把关，不在构建里重复
RUN mvn -q -B -DskipTests package

FROM eclipse-temurin:17-jre
WORKDIR /app
COPY --from=build /build/target/*.jar app.jar
# 交付物目录指到独立卷：容器重建不丢已发布产物（platform 落盘并重算 sha256，AGENTS §8）
ENV OPSINTEL_ARTIFACT_DIR=/data/artifacts
EXPOSE 8080
# 不在镜像里写 HEALTHCHECK：temurin JRE 镜像不带 curl/wget，健康检查放 compose 用 bash /dev/tcp 探端口
#   （Spring 内嵌 Tomcat 的端口在上下文刷新完成后才监听，TCP 可连≈应用就绪）。
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
