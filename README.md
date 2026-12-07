# APP渠道投放词核验



面向华为应用市场、小米 GetApps、OPPO 应用市场和 vivo 应用商店的内网真机并发检查。工程通过 Appium UiAutomator2 驱动设备；设备可由本机 Appium、Selenium Grid，或 [Zebrunner MCloud](https://github.com/zebrunner/mcloud) 提供。

它不模拟或伪造应用商店结果，也不绕过登录、地区或风控。每台真机上的页面选择器由 `config/stores.yaml` 管理，因为 OEM 市场会随 ROM、市场版本和地区变化。

## 目录结构

```text
.
├── verify.sh                 日常入口：调用 verify
├── pyproject.toml            包名、依赖，以及 store-farm 命令
├── README.md
├── config/                   设备、商店选择器、用例、邮件和 OAID
├── src/store_farm/           程序包
├── tests/                    pytest 测试
├── page-sources/             各品牌应用市场页面 XML
└── artifacts/                每次运行的产物，不入库
```

`config/` 放运行时要改的规则，不放流程代码。

| 文件 | 作用 |
| --- | --- |
| `devices.yaml` | 真机清单：id、品牌、UDID、Appium 地址、Android 版本、并发数。从 `devices.example.yaml` 复制后填写，本文件不入库。 |
| `stores.yaml` | 各厂商应用市场的包名和页面选择器。 |
| `cases.yaml` | 投放验证：安装包名、关键词、预期应用、名次上限。 |
| `mail.yaml` | 结果邮件的 SMTP 和收件人。从 `mail.example.yaml` 复制后填写，本文件不入库。 |
| `oaid.yaml` | 各厂商 OAID 重置页和读取方式。 |

`src/store_farm/` 是唯一的程序包。

| 模块 | 作用 |
| --- | --- |
| `cli.py` | 命令行入口，分发下面各条子命令。 |
| `campaign.py` | `verify` 的设备流程：连接、按安装状态搜索、安装或卸载、汇总、发信。 |
| `runner.py` | 单次商店搜索，以及在商店里安装应用。 |
| `config.py` | 读取 `config/` 里的 YAML。 |
| `models.py` | 设备、用例、搜索结果等数据结构。 |
| `validation.py` | 用用例规则判断搜索结果是否通过。 |
| `device_ops.py` | 通过 adb 检查连接、卸载和恢复出厂。 |
| `install_ui.py` | 在页面 XML 里定位安装按钮。 |
| `ui_xml.py` | 读取和解析界面 XML。 |
| `vision.py` | 控件没读出来时，用截图判断应用是否出现。 |
| `watermark.py` | 给截图加水印，并缩小后放进邮件。 |
| `mail.py` | 生成结果邮件并发送。 |
| `report.py` | 写出 `summary.json` 和 `report.html`。 |
| `oaid.py` | 从系统设置页重置 OAID，并核对重置前后的值。 |

`tests/` 按上述模块拆开，用 pytest 覆盖流程、邮件、搜索判定和设备操作。`page-sources/` 按品牌存放从真机导出的市场页面 XML，用来对照选择器，不参与当次运行。`artifacts/<YYYYMMDD-HHMMSS>/` 是一次运行的输出：根上有 `campaign.json`、`summary.json`、`report.html`、`mail-report.md`；每台设备下有安装记录，以及各阶段的截图、页面 XML 和 `result.json`。`run` 和 `verify` 结束后会删除 `artifacts/` 里早于 30 天的运行目录和其他文件，刚写完的这次结果会保留。

## 入口

程序入口是 `src/store_farm/cli.py` 的 `main`。`pyproject.toml` 把它注册为命令 `store-farm`。未安装时也可以直接跑模块：

```bash
PYTHONPATH=src python -m store_farm.cli --help
```

日常在项目目录执行 `./verify.sh`。它使用 `.venv` 里的 Python，固定带上 `config/` 里的设备和规则，结果写到 `artifacts/`，末尾多余参数会传给 `verify`。

| 命令 | 作用 |
| --- | --- |
| `store-farm verify` | 完整投放验证：搜索、安装或卸载、再搜索，然后发结果邮件。`./verify.sh` 走的就是这条。 |
| `store-farm run` | 只按用例搜索，不安装、不发信。 |
| `store-farm uninstall` | 通过 Appium 卸载指定包名。 |
| `store-farm oaid` | 单独重置 OAID，必须加 `--confirm`。 |
| `store-farm reset` | 对实验机做恢复出厂，必须加 `--confirm`，并指定 `--id` 或 `--all`。 |

## 快速开始

1. 为每台真机开启 USB 调试，接入内网设备农场，并在节点启动 Appium UiAutomator2。
2. 复制 `config/devices.example.yaml` 为 `config/devices.yaml`，填入每台设备的 Appium 地址、UDID、品牌与 Android 版本。
3. 在各品牌真机上打开市场并导出页面 XML，补充 `config/stores.yaml` 里的搜索框、搜索按钮和结果卡片选择器。
4. 在 `config/cases.yaml` 配置关键词、预期应用、开发者、最低结果数和最大排名。
5. 安装并运行：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
store-farm run --devices config/devices.yaml --stores config/stores.yaml --cases config/cases.yaml --output artifacts
```

结果写入 `artifacts/<run-id>/`：每个设备/用例都有截图、页面 XML、结构化 JSON；根目录有 `summary.json` 与 `report.html`。

## 渠道投放验证

`verify` 对每台设备按顺序做完这两轮，再发结果邮件。OAID 重置已暂时注释，`./verify.sh` 不会重置，也不会发 OAID 结果邮件：

1. 运行前先用 `adb devices` 核对已连接手机和 `config/devices.yaml`。配置里有、但当前没连上的设备只记录后跳过，不执行搜索或安装；邮件里写「未接入」，不记成失败或错误。已经连上、但不在配置里的设备也只记录后跳过。只跑配置中并且已经连上的设备。连上后再用 `pm path` 看手机里有没有搜狐视频。已经安装时，先搜索「关注流」做已安装验证，再卸载，然后做未安装验证。尚未安装时，先做未安装验证，再在商店安装，安装成功后再做已安装验证。运行中途掉线时，两条结果仍写「手机连接失败，请手动连接手机后测试」，不写成「不在首页」。
2. 未安装时，搜狐视频必须在首页（`max_rank` 以内）才算通过。已安装时，在首页记通过；不在首页也记通过，邮件里这一行用橙色。当前页面不是该厂商商店时记为「未打开应用市场」，不记成「不在首页」。控件没读出来、但截图已保存时，把截图交给图片模型判断是否包含搜狐视频；模型看到应用则记通过，模型没有给出结论时记「截图未能判定」。截图缩放到宽 401，顶部加水印 `设备 id · 未安装搜狐视频APP · 日期` 或 `设备 id · 已安装搜狐视频APP · 日期`。安装或卸载没完成时，邮件写明对应场景没有继续测，不记成「不在首页」。搜索、安装、卸载失败都会再试 2 次；三次都失败时，结果写明「重试2次，均失败」。已安装后确认不在首页不再重试。
3. 全部设备结束后，给 `config/mail.yaml` 里的收件人发一封结果邮件。标题是 `日期渠道“关注流”测试结果`。正文按实际测试顺序列出每个渠道的未安装、已安装结果，失败行用红字，已安装但不在首页用橙色。截图缩小后排进正文，一行 2 到 4 张，并带边框。把 `config/mail.example.yaml` 复制为 `config/mail.yaml` 后填写 SMTP。
4. OAID 重置暂不执行。需要时仍可单独跑下面的 `oaid` 命令：走系统设置里的官方重置页。小米读 `content://com.miui.idprovider/oaid` 的 `uniform_id`，vivo 读 `content://com.vivo.vms.IdProvider/IdentifierId/OAID`。只有值发生变化才算成功。OPPO、华为还没有在真机上核对入口，命令会直接失败并写明公开路径，不会猜页面去点。

在项目目录执行：

```bash
./verify.sh
```

`verify.sh` 会设置 `PYTHONPATH=src`，并使用 `config/devices.yaml`、`config/stores.yaml`、`config/cases.yaml`、`config/oaid.yaml`、`config/mail.yaml`，结果写到 `artifacts`。额外参数会原样传给 `verify`，例如只跑一台设备：`./verify.sh --id xiaomi`。

单独重置一台已解锁的实验室设备：

```bash
store-farm oaid --devices config/devices.yaml --oaid config/oaid.yaml --id xiaomi --confirm
```

手机锁屏时重置会失败，因为设置页打不开。卸载也可以不经过 Appium：`verify` 使用 `adb uninstall`。原来的 `store-farm uninstall` 仍然走 Appium。

## 验收语义

每条用例支持：

- `min_results`：至少出现多少个自然结果卡片。
- `expected_apps`：按标题精确或包含匹配；可附带开发者和最大排名。
- `allow_sponsored`：是否允许推广位满足期望。默认不允许。

选择器和预期应用是产品规则，不应写死在代码中。首次上线先在每个 ROM/市场版本录制基线，再将选择器和期望提交评审。

## 与设备农场的连接

每台设备一个 Appium endpoint。5–10 台真机建议通过 MCloud 管理分配、锁定和回收设备；调度器只对获分配设备建立会话。也可直接使用 Appium 节点。工程按 `max_workers` 限制并发，避免同一设备同时执行两个会话。

不建议用通用 Android 虚拟机替代此测试：它无法代表华为、小米、OPPO、vivo 的预装市场、ROM 和地区策略。
