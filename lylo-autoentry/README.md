# Lylo AutoEntry · 网页订单录入 Excel

用专用 Chrome 窗口登录授权网站，读取订单或选取网页表格中的整行、整列。确认后可直接追加到本地 Excel，也可生成结果副本。两种模式都会在写入前备份工作簿。软件仅监听本机，模拟演示无需平台账号。

**验证范围**　随包提供虚构订单页和示例工作簿。真实 Klook 商户页面、登录流程和 Ops 工作簿仍待现场适配。请仅对平台和公司允许自动读取的页面使用，优先采用平台提供的授权接口或导出渠道。

## 安装与启动

先解压整个目录。安装桌面版 Google Chrome 和带 pip、venv 的 Python 3。建议 Python 3.11 或 3.12。首次启动需联网安装依赖，之后可在本地重复运行。保留启动窗口，按 Ctrl+C 退出。

### macOS

在项目文件夹打开终端，执行以下命令。若保留默认解压位置，可直接复制两行。

```sh
cd ~/Downloads/lylo-autoentry
sh start.command
```

### Windows

在解压后的项目文件夹双击 **start.bat**，或在 PowerShell 中执行以下命令。

```powershell
cd "$env:USERPROFILE\Downloads\lylo-autoentry"
.\start.bat
```

两个启动脚本都会创建项目专用的 `.venv` 并安装依赖。打开 [本地工作台](http://127.0.0.1:8765/)。默认浏览器会自动打开该地址，也可以复制到 Chrome。端口被占用时，在启动命令后加 `--port 8766`，以终端显示的网址为准。

### 手动安装或选择 Chromium

以下命令在项目根目录执行，适用于需要逐项排查安装的情况。

| 操作 | macOS | Windows PowerShell |
| --- | --- | --- |
| 创建环境 | `python3 -m venv .venv` | `py -3 -m venv .venv` |
| 安装 | `.venv/bin/python -m pip install -r requirements.txt` | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` |
| 启动 | `.venv/bin/python run.py` | `.\.venv\Scripts\python.exe run.py` |
| 可选安装 Chromium | `.venv/bin/python -m playwright install chromium` | `.\.venv\Scripts\python.exe -m playwright install chromium` |

使用 Chromium 时，在工作台切换浏览器后再连接。可给启动命令增加 `--no-open` 关闭自动打开工作台，或用 `--data "目录路径"` 指定本机数据目录。每个数据目录同时运行一个实例。

## 快捷录入整行或整列

1. 在网站采集页打开浏览器，手动登录并停在有表格的页面。演示时点模拟登录。
2. 回工作台点 **识别当前网页表格**。如果有多个表格，用下拉框切换。核对首行是否为表头。
3. 选整行或整列，点预览中的一个单元格，绿色区域就是选区。点 **一键写入 Excel**。结果写入已连接的原文件，或生成可下载的副本。
4. 默认每次新增一张工作表。要写入自己的文件，先到 **Excel 映射** 连接或上传工作簿，再重新识别。要追加到已有表，选表名和起始列，例如 D。数据按原顺序写到该表最后一行下方，勾选的表头会跳过。

快捷模式读取当前主页面已加载的普通 HTML 表格，按文本复制，包括操作列的可见文字。翻页或数据变化后重新识别。合并单元格、虚拟表格和跨页汇总需另行处理。快捷模式按位置复制，不执行订单查重。需要按字段映射和 Booking ID 查重时使用下面的批量流程。

## 第一次试用

1. 在 **网站采集** 保留默认模拟网址，点 **打开浏览器**。在弹出的专用窗口点 **模拟登录**。如果已显示列表，确认从第 1 页开始。
2. 回工作台点 **开始采集**。保持列表页打开，等待 2 页、6 条记录全部读取。下方可搜索网页原始数据。要重跑全部订单，先点 **打开浏览器** 回到起始网址。
3. 在 **Excel 映射** 使用预载的 `demo/orders.xlsx`。如果要试用直接写回，先从侧栏下载示例工作簿，再点 **连接本地 .xlsx** 选择下载的文件。确认工作表为 Orders，表头在第 3 行，查重列为 Booking ID。网页 Contact Number 对应 Excel Phone Number。点 **生成预览**。
4. 预期有 **3 条可写入、2 条重复、1 条异常**。LY-1001 已在工作簿中，LY-1003 在第 2 页再次出现，LY-1005 缺乘客姓名。可筛选异常，在 Customer Name 填入测试用的“模拟乘客戊”，点 **重新校验**。处理真实订单时按已核实的信息更正，无法确认的记录可跳过。
5. 点 **确认写入原文件** 或 **确认写入副本**，并核对数量。按上述更正后写入 4 条，Orders 第 4 至 8 行应各有一个 LY-1001 至 LY-1005。保留缺失姓名时只写入 3 条。可下载副本及原始备份，也可直接打开结果目录。Summary 的统计公式由 Excel 打开时计算。
6. 同一会话会沿用最新结果查重。用已写入 4 条的工作簿再次预览同批订单，预期新增为 0。重开工作台后，请重新连接本地工作簿或上传最近的结果副本。

模拟网站只有一个独立 HTML 文件，可单独用浏览器查看。要独立通过 HTTP 提供它，在项目根目录运行 `python3 -m http.server 9000 --bind 127.0.0.1 --directory demo`（Windows 使用 `py -3` 替换 `python3`），采集网址填写 `http://127.0.0.1:9000/index.html`。

## 配置实际业务网站

### 连接与选择器

在 **网站采集** 填写已授权的订单列表网址，打开专用浏览器并亲自登录。登录、验证码和多因素认证均由操作员在网站上完成。登录后回到原标签和原站点的列表，先用网站自身筛选日期和订单状态。浏览器会在专用配置目录内保留站点允许持久化的会话。常见验证提示会触发暂停，处理后点继续。若网站拒绝访问或出现无法识别的验证，请停止并联系平台。

展开 **网页选择器与提取字段**。首次适配需要了解真实网页结构的同事用 Chrome 检查元素，填写稳定的 CSS 或 XPath。之后 Ops 可直接复用配置。下面的选择器仅适用于随包演示。

| 配置 | 演示值 | 作用 |
| --- | --- | --- |
| 订单行 | `tbody tr.order` | 每个匹配元素是一条订单 |
| 列表中的 Booking ID | `.id` 或 `.//td[@class='id']` | 相对当前行定位，XPath 建议使用相对路径 |
| 行内详情链接 | `a.detail` | 每行一个带 href 的同源链接，在同一会话的新标签读取 |
| 详情中的 Contact Number | `[data-field="phone"]` | 相对详情页定位 |
| 下一页 | `#next` | 同一标签中翻页，按钮消失、禁用或到达上限时结束 |

属性留空读取文本，也可填 `value`、`href` 或 `data-*` 的实际属性名。缺失值留空。每个字段在其范围内最多匹配一个元素。仅有列表时删除详情字段并清空详情链接。单个详情页面也可将 `body` 设为唯一订单行，全部字段选择列表。动态列表需在等待时间内出现。异步逐步加载的字段请核对完整性。

先设最多 1 条验证，再设最多 1 页核对列，最后按授权范围增加页数。最多条数为 0 时受页数上限约束。根据平台允许的频率调整请求间隔。采集中可暂停、继续或停止，控制在浏览器操作之间生效。出现超时、页面结构变化或中断时，检查登录及规则，回起始页重新运行。失败批次不会自动写入。

### Excel 与模板

- 使用普通的 `.xlsx`。文件上限为 25 MiB，解压后上限为 100 MiB。
- 直接写回时，在电脑上用 Chrome 打开工作台，点 **连接本地 .xlsx**。首次写入时允许 Chrome 保存到所选文件。操作前在 Excel 保存并关闭该文件。如果文件已经更新，请重新连接，再生成预览。Chrome 无法写回时，工作台会显示错误并保留可下载的结果副本。
- 只需要下载结果时，点 **上传 .xlsx 生成副本**。程序使用上传时的快照。若其他同事更新了源文件，请重新上传最新版。
- 选择工作表并读取表头。填 0 时在前 50 行中按订单号、文字列数等推断，也可手填实际行号。空标题列忽略，重名标题需先改名。核对自动匹配，可改为其他来源、固定值或空白时使用的默认值。
- Booking ID 使用文本且必填。查重忽略两端空格、大小写及常见全半角差异。本批保留首条合格且未勾选跳过的记录。若要使用后面的记录，跳过前一条再校验。已有编号一律跳过。避免用公式或科学计数法存储订单号。
- 日期接受年/月/日或年-月-日，时间为 24 小时的 HH:MM 或 HH:MM:SS。整数最多 15 位。电话保留开头的 +，去掉空格、括号、点和短横线后检查 6–15 位数字。文本按文字写入，避免网页中的等号内容被当成公式。
- 搜索、筛选和排序只改变显示。要排除某条记录，勾选跳过并重新校验。每次确认针对整批合格行。再次生成预览会从采集原文重新映射。
- 在 **配置模板** 命名保存，另取名称可复制。模板可切换、删除和导入导出 JSON。复用时重新选择对应工作簿并检查工作表、表头和映射。模板含网址、选择器、映射及默认值，请移除临时令牌、个人信息和密钥。仅导入可信配置，尤其要核对翻页按钮。
- 如填写每单人工录入分钟数，界面据此估算人工时间。实际耗时和节省情况需现场计量。

## 文件、日志与恢复

默认数据目录是 macOS 的 `~/.lylo-autoentry` 或 Windows 的 `%USERPROFILE%\.lylo-autoentry`。

| 位置 | 内容 |
| --- | --- |
| `outputs/*_backup.xlsx` | 本次输入的逐字节备份 |
| `outputs/*_orders.xlsx` | 同一前缀的结果副本，保存并重新打开检查后发布 |
| `history.sqlite3` | 本地模板和事件，界面展示最近 100 条，包含时间、任务编号、数量和操作结果 |
| `browser/` | Playwright 专用浏览器配置及可能仍有效的登录会话 |

备份与副本包含业务数据。按公司要求控制目录权限、保留期限和共享范围。上传快照在本机临时目录，正常退出时清理。预览和任务进度保存在内存中，刷新页面、更换配置或切换工作簿会清除未写入的预览修改。下载链接在当前服务运行期间有效。若写入时连接中断，先查执行日志和输出目录，确认是否已生成结果。只有备份时可用备份重试。需要清除登录状态时，先退出目标网站，关闭程序后再清理专用浏览器目录。

## 范围与限制

- 本版按目标表最后有内容的行及合并区域之后追加。保留常规单元格、样式、既有公式和其他工作表。空白新单元格可继承上一数据行的格式。公式向下填充、Excel 结构化表范围扩展、更新已有订单和指定单元格覆盖均未实现。
- openpyxl 保存时可能移除公式缓存、特殊绘图、签名或不支持的扩展。含复杂对象、外部链接或预填公式的模板须先在副本上核对。加密、宏和受保护目标表超出适用范围。
- 浏览器支持主文档、同源详情链接和同标签翻页。弹窗详情、iframe、虚拟滚动、跨域详情及特定平台验证流程需另行适配。缺少下一页按钮时会结束，务必核对网站总数。登录检测依赖常见页面特征。
- 暂停只在当前进程有效。跨重启断点续跑、定时调度、点击元素生成选择器、自定义合并拆分、官方 API 和 AI 识别属于后续扩展。日期范围可先在网站上筛选。

## 源码与测试

自动化测试使用模拟订单网站和示例工作簿，覆盖登录、读取详情、翻页、快捷选区、字段映射、校验、查重、备份、写回和并发确认。使用 `.venv/bin/python -m unittest discover -v` 运行。Windows 启动脚本已提供，尚待 Windows 实机验证。

Python 单进程配合 FastAPI 提供本机 HTTP 接口，原生 HTML、CSS 和 JavaScript 提供中文界面，无需安装 Node 或数据库服务。Playwright 负责操作独立浏览器，openpyxl 直接读写现有工作簿，SQLite 只持久化模板和事件。应用按单人、单工作台设计，写入前会重新查重，同一个预览凭证只能成功使用一次。

| 文件 | 负责内容 |
| --- | --- |
| `run.py`、`autoentry/server.py` | 启动、同源限制、工作簿快照、预览与下载 |
| `autoentry/browser.py`、`jobs.py` | 浏览器会话、选择器、导航、等待及任务控制 |
| `autoentry/config.py`、`excel.py` | 配置、字段映射、转换、校验、查重和写入 |
| `autoentry/storage.py` | 模板与日志 |
| `static/`、`demo/`、`tests/` | 工作台、演示资料及自动化测试 |

安装后在项目目录执行测试。测试自建临时数据目录和本机端口，默认使用已安装的 Google Chrome。只安装 Chromium 时先将环境变量 `AUTOENTRY_TEST_CHANNEL` 设为 `chromium`。希望看到界面测试窗口时将 `AUTOENTRY_TEST_HEADED` 设为 `1`。

```sh
# macOS
.venv/bin/python -m unittest discover -v
```

```powershell
# Windows
.\.venv\Scripts\python.exe -m unittest discover -v
```

## Concierge Trips 运营仪表盘

启动工作台后，从左侧「运营分析 → Concierge Trips」进入，也可以直接打开 [Trips 仪表盘](http://127.0.0.1:8765/#trips)。也可以直接打开[生产视图](http://127.0.0.1:8765/?env=prod#trips)。首次选择环境后点击「打开 Concierge 登录窗口」，用有 Trips 查看权限的账号登录并停留在该环境的 Trips 页，再回工作台刷新。UAT 和生产各有独立的页面和缓存。

默认查询新加坡时间最近 30 个完整自然日，包含 SWAT。项目名称按后台项目筛选，服务类型使用后台选项的 ID。总数按顶层列表的 Trip ID 去重，拼车子行程不再展开。完成率和取消率的分母是全部去重行程。历史未关闭限于所选区间、Trip Date 早于新加坡今天、状态为已知非终态的行程。未知状态计入总数，在项目分布单列。图中的状态为本次同步时的状态。生产列表 API 按开始时间的原始日期前缀筛选。仪表盘补查前后各一天，再按新加坡当地开始日期截取，所以含跨日 UTC 时间的查询可能与后台日期筛选总数不同。

打开仪表盘时每 300 秒更新，启动前设置环境变量 `LYLO_TRIPS_REFRESH_SECONDS` 可以调整间隔。手动刷新重新读取所选窗口的全部分页，并校验完整性。缓存仅保存在当前工作台进程内，按环境、授权会话、Business ID、日期和筛选条件分开。同步失败时显示同一范围上次成功的数据与时间。没有成功快照时显示查询失败，权限失效时提示重新登录。

生产需在专用窗口使用生产账号登录，使用对应业务范围和 Trips 查看权限，并能访问生产 Admin API。工作台沿用本机单人运行方式。

## Morpheus 乘客通知 / Passenger notifications

打开[乘客通知模块](http://127.0.0.1:8765/#morpheus)，点「打开 Morpheus 登录窗口」。在专用 Chrome 窗口登录后，回到工作台选择「所有乘客」或「指定乘客」进行扫描。指定名单支持 Employee ID 或完整姓名，每行一位。出现重名或未找到时会提示修正。发送前在「打开 WhatsApp Web 扫码」窗口连接 Ops 账号，预览并勾选需要通知的行程。两个专用窗口的会话分别保存在本机工作台的数据目录。浏览器流程无需配置 SWAT API 或安装扩展。

### Morpheus 项目设置

从你已有权限的 Morpheus 乘客页面网址取得 `projectId` 和 `organizationId`。启动工作台前，把它们设为 `MORPHEUS_PROJECT_ID` 和 `MORPHEUS_ORGANIZATION_ID`。其他工作台模块可以直接启动。

macOS 在项目目录运行

```sh
export MORPHEUS_PROJECT_ID="你的项目 UUID"
export MORPHEUS_ORGANIZATION_ID="你的组织 UUID"
sh start.command
```

Windows 在项目目录用 PowerShell 运行

```powershell
$env:MORPHEUS_PROJECT_ID = "你的项目 UUID"
$env:MORPHEUS_ORGANIZATION_ID = "你的组织 UUID"
.\start.bat
```

如果使用可选的 `morpheus-extension` 扩展，在解压后的本机副本中打开 `morpheus-extension/worker.js`，填写文件开头的 `projectId` 和 `organizationId`，然后在 Chrome 扩展页重新加载扩展。

### 可选的 SWAT API 脚本配置

在启动工作台的进程环境中配置下列变量，然后重启工作台。脚本会列出缺少的变量名。凭据仅供后端调用 HTTPS 接口。

| 变量 | 由项目管理员提供的值 |
| --- | --- |
| SWAT_BASE_URL | 为 Lylo 分配的 Integration API HTTPS origin，不带路径 |
| SWAT_USERNAME、SWAT_PASSWORD | 具有所需读取权限的 HTTP Basic 账号 |
| SWAT_PROJECT_ID | 对应当前 Morpheus 项目的 Integration API 数字 ID |
| SWAT_ORGANIZATION_CODE | 对应当前 Morpheus 组织的 API organization_code |
| SWAT_PASSENGER_JOIN_FIELD | 经项目确认，与 booking.customer_id 对应的 passenger 字段。支持 id、employee_id、username 或 user |

**首次项目对账**：用已知有未来行程的乘客，核对 Employee ID、完整手机号、计划接车日期时间、车牌。确认项目的已分配行程以 assigned 或 sent_offer 表示，且 planned_pickup_time 与 Morpheus Offered → Pickup 一致。若项目使用其他状态、关联键或接口协议，需先调整映射。Morpheus 页面上的项目与组织 UUID 需要由 SWAT 对应到上述项目配置。

**扫描和复核**：读取 passenger.phone，在该项目未结束的非模板 simulation 中读取 booking。对未来行程，通过同一 simulation 下的车辆 pickup 节点（booking_uid）核对车辆分配，读取 vehicle.registration_number。凭据必须可读 passenger、simulation、booking、vehicle 和 assigned_nodes。缺完整号码或车牌的行程进入待核对清单。发送前再次读取 API；电话、计划时间、车牌或状态发生变化需重新扫描。发送记录和明确失败的号码保存在本机。WhatsApp 一勾标记已发送，两勾标记已送达；结果不明的记录留待人工核对。

接口依据见 [SWAT Integration API](https://dev.swatmobility.com/docs/api_integration/swat-integration-api)、[分页说明](https://dev.swatmobility.com/docs/manuals/howto/api_iteractions/paginated_data) 和[车辆未完成停靠点](https://dev.swatmobility.com/docs/api_integration/get-api-v-2-vehicle-vehicle-id-assigned-nodes)。
