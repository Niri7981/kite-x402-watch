# 测试与部署

保存报价基准时，`snapshot` 先写完临时文件，再通过硬链接一次性发布。两次保存同时使用同一路径时只有一次成功。对于不支持硬链接的文件系统，命令以独占创建方式复制内容，复制出错时清理本次创建的文件。请等待命令成功退出后读取基准。

需要 Python 3.10+，在仓库根目录运行：

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m unittest discover -s tests -v
WHEEL_DIR=$(mktemp -d)
python -m pip wheel --no-deps . -w "$WHEEL_DIR"
python -m pip install --force-reinstall "$WHEEL_DIR"/*.whl
python examples/demo.py
```

源码测试覆盖字段变化、基准不覆盖、HTTP 503、断开连接、响应超时、无效或多选报价，以及主网和测试网金额显示。演示在临时目录运行已安装的命令，检查退出码 `0`、`1` 和 `2`，并验证原基准保持不变。项目 CI 在 Python 3.10 和 3.12 上运行同样的源码测试、wheel 构建和安装演示。测试使用本地模拟，没有真实付款。

部署时将 wheel 安装到 CI 或应用的 Python 环境，提供已审核的基准文件。CLI 本身不读取 `.env`；如果你的启动脚本用环境变量传参，可以参考 [`.env.example`](../.env.example)：

```sh
. ./.env.example
kite-watch check --baseline "$KITE_WATCH_BASELINE" --timeout "$KITE_WATCH_TIMEOUT" --json
```

| 现象 | 排查方式 |
| --- | --- |
| HTTP 200 | 确认用的是需要付款的 GET 路径。 |
| HTTP 3xx | 核对最终 URL 后重新创建并审核基准。 |
| HTTP 503 / 连接失败 | 检查卖家服务、DNS、端口及 CI 的网络访问。 |
| `endpoint request timed out` | 检查卖家响应时间；确认正常但慢时再调整 `--timeout`。 |
| 缺少报价头或格式不支持 | 确认卖家提供一个 x402 v2 `exact` EVM 报价，并通过 `PAYMENT-REQUIRED` 返回。 |
| `changed` | 核对变化字段与卖家公告；批准后才更新基准。 |

## 在本地复核调价

安装 CLI 后，在仓库根目录启动模拟卖家。

```sh
DEMO_DIR=$(mktemp -d)
cp examples/terms.json "$DEMO_DIR/terms.json"
echo "$DEMO_DIR"
python examples/seller.py "$DEMO_DIR/terms.json"
```

在另一个终端，把下方的 `DEMO_DIR` 设为上一步打印的路径。先保存原报价，再修改演示卖家的原子金额。

```sh
DEMO_DIR=/path/to/printed/directory
URL=http://127.0.0.1:8408/quote
kite-watch snapshot "$URL" --baseline "$DEMO_DIR/approved.json"
python - "$DEMO_DIR/terms.json" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
terms = json.loads(path.read_text())
terms["amount"] = "2000"
path.write_text(json.dumps(terms))
PY
kite-watch snapshot "$URL" --baseline "$DEMO_DIR/candidate.json"
kite-watch diff "$DEMO_DIR/candidate.json" --baseline "$DEMO_DIR/approved.json" --json
```

最后一条命令应退出 1，并报告金额从 1000 变为 2000 个原子单位。两份基准都可在卖家停机后复核。完成后在卖家终端按 Ctrl+C。

## 复现 Kite FastAPI 报价

兼容性测试读取 [FastAPI 报价样本](../tests/fixtures/fastapi_challenges.json)，覆盖主网 USDC.e 的 6 位精度和测试网 pieUSD 的 18 位精度。这两个 `PAYMENT-REQUIRED` 响应头由 [kite-x402-fastapi 的离线测试服务](https://github.com/Niri7981/kite-x402-fastapi/blob/f75c9c4692df35e50fc12a7279b8c235714b8af6/src/kite_x402_fastapi/evaluation.py) 和 x402 Python SDK 2.23.0 生成。采集脚本向进程内的测试客户端发送一次未付款 GET，上游和 facilitator 使用本地模拟。日常运行 Watch 的测试只需要 Python 标准库。

要独立复核样本，在 Watch 仓库根目录运行以下命令。它会把指定版本的报价服务安装到临时环境，再逐字节比较两份输出。

```sh
FIXTURE_ENV=$(mktemp -d)
python3.12 -m venv "$FIXTURE_ENV/venv"
"$FIXTURE_ENV/venv/bin/python" -m pip install \
  "kite-x402-fastapi @ git+https://github.com/Niri7981/kite-x402-fastapi.git@f75c9c4692df35e50fc12a7279b8c235714b8af6"
"$FIXTURE_ENV/venv/bin/python" tests/fixtures/capture_fastapi_challenges.py > "$FIXTURE_ENV/challenges.json"
diff -u tests/fixtures/fastapi_challenges.json "$FIXTURE_ENV/challenges.json"
```
