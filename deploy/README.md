# 部署配置

日常开发在[仓库根目录](../README.md)运行 `docker compose up --build --wait`。Compose 会自动找到 [compose.yaml](../compose.yaml)，无需进入此目录。

| 文件 | 用途 |
|---|---|
| [Dockerfile](Dockerfile) | 主服务、资源服务和后台任务共用的镜像构建步骤 |
| [Dockerfile.dockerignore](Dockerfile.dockerignore) | 从构建上下文排除本地环境、数据库和缓存 |
| [.env.example](.env.example) | 本机配置示例，实际的 `.env` 留在仓库根目录 |
| [compose.staging.yaml](compose.staging.yaml) | 组内测试环境的端口与配置 |
| [compose.prod.yaml](compose.prod.yaml) | 生产环境配置，关闭演示数据和本地收件箱 |

如需单独构建镜像，在仓库根目录执行 `docker build -f deploy/Dockerfile .`。仅检查测试环境的合并配置可用 `docker compose -f compose.yaml -f deploy/compose.staging.yaml config --quiet`。

[部署与回退说明](../docs/04-delivery-and-ethics/deployment.md) · [自动检查和发布流程](../.github/workflows/) · [验证与维护脚本](../scripts/README.md)
