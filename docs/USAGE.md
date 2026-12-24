# CLI 与 GitHub Actions

```text
kite-watch --version
kite-watch quote URL [--network mainnet|testnet] [--timeout SECONDS] [--json]
kite-watch snapshot URL [--network mainnet|testnet] [--baseline FILE] [--timeout SECONDS] [--json]
kite-watch check [--baseline FILE] [--candidate-url URL] [--timeout SECONDS] [--json]
kite-watch check-many FILE [FILE ...] [--jobs N] [--timeout SECONDS] [--json]
kite-watch check-many --directory DIR [--jobs N] [--timeout SECONDS] [--json]
kite-watch inspect [--baseline FILE] [--json]
kite-watch diff CANDIDATE [--allow-url-change] [--baseline FILE] [--json]
```

默认基准路径为 `kite-baseline.json`。超时默认 5 秒，可设为大于 0、至多 60 的秒数。它传给网络连接的阻塞操作；CI 可额外设置整个作业的时限。使用可信的 HTTPS GET 地址，避免把凭证放进 URL 或提交到基准中。`check` 不修改基准，也不跟随重定向。

基准文件使用 UTF-8 JSON。读取时兼容文件开头的 UTF-8 BOM，`snapshot` 仍写入普通 UTF-8。

迁移接口时，`check --candidate-url URL` 可以读取新地址的实时报价，并与原基准比较。地址不同会出现在 `changes.url` 中并退出 1，原基准仍可继续使用。

`quote` 通过一次 GET 读取当前报价，无需基准文件。文本和 JSON 都显示原子金额及可读价格。传入 `--network mainnet` 或 `--network testnet` 可验证报价网络，网络不匹配时退出 2。确认要保留报价时，再用 `snapshot` 另存基准。

创建基准时可传 `snapshot --network mainnet` 或 `--network testnet`。如果报价宣告的网络不匹配，命令退出 2，且不会保存文件。省略此选项时允许两个 Kite 网络。

`inspect` 离线显示基准中保存的 URL、网络、代币、金额和收款地址，并把已知 Kite 代币的原子金额换算为可读价格。它不会请求卖家或改写文件；要看当前报价是否变化，请用 `check`。

如果部署依赖多个付费接口，把已批准的基准路径逐个列出即可：

```sh
kite-watch check-many watch/search.json watch/weather.json --jobs 2 --json
```

如果基准集中存放在一个目录里，可以用 `kite-watch check-many --directory watch/approved --jobs 2 --json`。该命令按文件名顺序检查目录中的 `.json` 文件，跳过子目录。没有符合条件的文件时退出 2。目录选项与逐个指定文件路径互斥。

默认依次检查每个文件。用 `--jobs N` 可以同时检查最多 N 个文件，N 可取 1 到 16。超时参数分别作用于每次请求。即使某个文件无效或卖家不可达，其余基准仍会检查。文本和 JSON 结果都按输入顺序输出。全部一致时退出码为 0，出现变化时为 1，只要有一项无法检查就为 2。

要审核新报价，可以先把它保存为 `watch/candidate.json`，再离线比较：

```sh
kite-watch diff watch/candidate.json --baseline watch/approved.json
```

默认要求两份基准保存相同的 URL。迁移接口时，可加上 `--allow-url-change` 比较新旧地址。不同的地址会出现在 `changes.url` 中，并返回变化退出码 1，即使报价条件完全相同。报告顶层的 `url` 仍是原基准的地址。比较在离线进行，确认变化后再手动替换已批准的基准。

| 退出码 | 含义 | `--json` 中的 `status` |
| --- | --- | --- |
| `0` | 已读取报价、保存或查看基准，或比较结果一致 | `quoted` / `saved` / `inspected` / `unchanged` |
| `1` | 支付条件变化，或比较允许迁移的基准时发现地址变化 | `changed` |
| `2` | 无法比较，例如超时、503、响应不支持、基准无效 | `error` |

`changed` 的 `changes` 按变化字段给出 `before` 和 `after`。当原子金额、代币合约或网络变化时，报告另外提供 `price.before` 和 `price.after`。这两个字符串适合展示，程序比较时可继续使用原始 `changes` 字段。批量检查会在每条结果中提供同样的字段。`error` 的 `error` 给出原因。命令语法不合法时，参数解析会以 `2` 退出并在标准错误输出用法。

例如，检查发现 `1 USDC.e` 变成了 `2 USDC.e`：

```json
{"status":"changed","url":"https://api.example.com/paid","changes":{"amount":{"before":"1000000","after":"2000000"}},"price":{"before":"1 USDC.e","after":"2 USDC.e"}}
```

在调用方仓库使用 [工作流示例](../examples/github-actions/kite-quote-watch.yml)：

1. 把工作流复制到 `.github/workflows/kite-quote-watch.yml`。单接口检查读取 `watch/approved.json`，批量检查读取 `watch/approved/` 下所有 `.json` 文件。请把经人工审核的基准放在对应位置。
2. 在仓库 **Settings → Secrets and variables → Actions → Variables** 中，把 `KITE_WATCH_REV` 设置为已经审核的 `kite-x402-watch` Git 提交的完整 SHA。这个值不含密钥。
3. 在 **Actions → Watch Kite x402 payment terms → Run workflow** 选择 `single` 或 `batch`。批量模式最多同时检查 4 个接口，需使用包含 `check-many --jobs` 的版本。任一报价变化或无法检查都会让作业失败。
4. 打开运行详情，在 **Summary** 查看报价一致、变化和无法检查的数量，在 **Artifacts → kite-quote-report** 下载 JSON 明细。只要命令生成了报告，即使检查失败也会显示摘要并上传明细。报告会保留 7 天，包含端点 URL，请使用不含密钥的 URL。

添加 `schedule` 触发器时，工作流默认使用单接口模式。如需定时运行批量检查，把工作流中 `WATCH_SCOPE` 的默认值改为 `batch`。

先在自己的测试端点验证工作流，再把同一个比较命令接到部署前检查中。只使用可信分支上审核过的基准。
