<h1 align="center">MaiBot SnowLuma Reverse Adapter</h1>

<p align="center">
  <img src="https://widget.pyre-z.me/counter/badge/snowluma-reverse-adapter?label=views&style=flat-square" alt="views">
  <img src="https://widget.pyre-z.me/badge/version-4.10.0-ff69b4?style=flat-square" alt="version">
  <img src="https://widget.pyre-z.me/badge/license-GPL--3.0-007ec6?style=flat-square" alt="license">
  <img src="https://widget.pyre-z.me/badge/OneBot-v11-00A3E0?style=flat-square" alt="OneBot v11">
</p>

<p align="center">让 <b>SnowLuma 主动连入 MaiBot</b> 的 QQ 适配器插件。</p>

上游 `MaiBot-SnowLuma-Adapter` 只能以 OneBot v11 **正向 WebSocket 客户端**身份连接对端
（适配器拨号 → SnowLuma 监听）。本项目把方向反过来：**适配器监听端口，SnowLuma 以
OneBot v11 反向 WebSocket 客户端身份连入**，适合 MaiBot 在容器/内网、SnowLuma 在另一台
机器且需要主动出站连通的部署。

## 1. 与上游的差异

| 维度 | 上游 | 本项目 |
| --- | --- | --- |
| 传输方向 | 仅正向 WS 客户端 | 仅反向 WS 服务端 |
| 连接发起方 | 适配器 | SnowLuma |
| TLS | 不支持（URL 硬编码 `ws://`） | 由反向代理终止，容器内保持明文 |
| 鉴权 | 出站携带 token | 入站校验 token + 来源 IP 白名单 |
| 健康检查 | 无 | `GET /healthz` 返回监听与连接状态 |
| 群临时会话 | 丢来源群，回复被 QQ 拒绝 | 完整支持（见 [§6](#6-群临时会话)） |
| 群消息投递确认 | 无 | 校验真实群序号，且不误判临时会话 |
| JSON 卡片 | 发 `[unsupported:json]` 占位文本 | 编成标准 `json` 段，无效卡片直接报错 |
| 合并转发落库 | 跨会话转发不存记录 | 走 Host `send.forward`，目标会话可见 |
| 通知黑名单 | 仅按事件类型过滤 | 参与者（发起/操作/目标）任一命中即丢弃 |
| 表情语义 | 工具描述硬编码 8 个 ID | 182 条中文描述 + `emoji_search` 关键词检索 |
| 群文件 / 私聊文件 | 拍平成一行文本，宿主无法登记 | 结构化 `file` 段 + `adapter.files.resolve` 回源（见 [§7](#7-群文件与附件)） |
| 入站表情锚点回发 | — | `[小表情·名字#ID]` 出站直接转原生表情（见 [§11.3.1](#1131-入站锚点也能直接回发)） |

消息编解码、事件通知、LLM 工具（主动私聊、撤回、禁言、表情表态、合并转发）、QZone 等
业务能力全部沿用上游实现，并在上述若干处做了修复与扩展。

已对齐的上游修复：转发占位号 `1094950020` 剔除（1.3.2）、跨会话转发送达即落库（1.3.3）、
私聊 poke 回声按 `sender_id` 判定（issue #32）。

## 2. 拓扑

```
QQ 客户端
   │
   ▼
SnowLuma（WS 客户端，role=Universal）
   │  wss://bot.example.com/onebot/v11/ws   ← 出站连接，可穿越 NAT
   ▼
OpenResty / Caddy（终止 TLS，Upgrade 反代）
   │  ws://127.0.0.1:18002/onebot/v11/ws
   ▼
MaiBot 容器内的本插件（WS 服务端，监听 0.0.0.0:6727）
   │
   ▼
MaiBot Core
```

## 3. 部署

### 3.1 放置插件

把本仓库目录放到 MaiBot 的插件目录（Docker 部署通常挂载到 `/MaiMBot/plugins`）：

```bash
cp -r MaiBot-SnowLuma-Reverse-Adapter /path/to/MaiBot/data/MaiMBot/plugins/
```

### 3.2 暴露端口

在 MaiBot 的 `docker-compose.yml` 的 core 服务里加一条映射（只绑回环，对外走反代）：

```yaml
    ports:
      - "127.0.0.1:18001:8001"     # WebUI
      - "127.0.0.1:18002:6727"     # 本插件的反向 WS 监听
```

### 3.3 反向代理（OpenResty）

```nginx
location /onebot/v11/ws {
    proxy_pass http://127.0.0.1:18002;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
}
```

`proxy_read_timeout` 必须放大：WebSocket 空闲超过默认 60 秒会被反代断开。

> 若反代与容器不在同一网络，`127.0.0.1` 需换成宿主机地址或容器名；此时
> `[server].allowed_ips` 看到的是反代地址而不是 SnowLuma 的真实 IP，建议改用 token 鉴权。

### 3.4 插件配置

WebUI → 插件 → 本适配器：

```toml
[plugin]
enabled = true
client_type = "auto"        # 对端实现：auto 自动探测，也可固定 napcat / snowluma

[server]
listen_host = "0.0.0.0"
listen_port = 6727
listen_path = "/onebot/v11/ws"
token = "换成足够长的随机串"        # 与 SnowLuma 侧一致
allowed_ips = []                    # 可选：填 SnowLuma 出口 IP 或 CIDR
expect_self_id = ""                 # 可选：限定机器人 QQ 号
heartbeat_interval = 30
action_timeout_sec = 30
max_message_size = 16777216
```

`token` 与 `allowed_ips` **至少配置一项**，两者都为空时插件拒绝启动监听。

> 从 2.x 升级：配置结构升到 `3.0.0`，`[plugin].transport_mode` 与 `[client]` 段已移除。
> 插件自动迁移（`client_type` 搬到 `[plugin]`，其余连接参数丢弃），无需手工改文件。

#### QQ 表情解析（`qq_face_parse_mode`）

| 取值 | 输出形态 | 说明 |
| --- | --- | --- |
| `description`（默认） | `[小表情·幽灵#187]` | 带中文名与表情 ID 的锚点，交给 `emoticon-vision` 插件替换成视觉描述 |
| `emoji` | `👻` / `[小表情·幽灵#187]` | 能对上 Unicode 的用真 emoji，否则回退同样的锚点 |

锚点格式是 `[小表情·<中文名>#<表情 ID>]`，未收录的表情渲染为 `[小表情·未知表情#<ID>]`。
配套插件 `pyre-z.emoticon-vision` 会把它替换成
`[小表情·幽灵：一只白色小幽灵上下漂浮、双眼发直|发呆|无语]`（全角冒号分段、半角竖线分情绪标签）。
**没装那个插件也不会坏**：模型看到的就是带名字和 ID 的锚点。

这种锚点在出站时可以直接回发成原生表情（模型「把刚收到的表情还回去」就是这么用的），
见 [§11.3.1](#1131-入站锚点也能直接回发)。

视觉描述的索引、素材抓取与 VLM 生成都在 `emoticon-vision` 插件里（含离线全量构建与运行时补算），
本适配器不再持有任何 VLM 配置或描述表。

### 3.5 SnowLuma 侧

在 SnowLuma WebUI 的 OneBot 连接里新建 **WebSocket 客户端（反向 WS）**：

- URL：`wss://bot.example.com/onebot/v11/ws`
- Access Token：与 `[server].token` 一致
- Role：`Universal`（收发都要；选 `Event` 只收不发）
- 重连间隔：默认 5 秒即可

SnowLuma 握手时携带 `X-Self-ID`（机器人 QQ 号）与 `Authorization`，插件据此识别账号。

### 3.6 多连接分流（slot）

默认一条连接既收事件又发动作。想让大文件（表情包、图片）不拖慢文字消息，可以再加几条
**只发不收**的连接，路径后面带上 slot：

| 用途 | URL | Role |
| --- | --- | --- |
| 事件 + 通用发送 | `wss://bot.example.com/onebot/v11/ws` | `Universal` |
| 发送分流 1 | `wss://bot.example.com/onebot/v11/ws/1` | `Api` |
| 发送分流 2 | `wss://bot.example.com/onebot/v11/ws/2` | `Api` |

- 路径不带 slot 时按 slot `0` 处理，行为与旧版完全一致；
- 每个 slot 有自己的发送锁与 echo 等待表，一条连接上的大消息只阻塞它自己；
- `Role=Api` 的连接不会收到事件；`Event` 连接只收不发；
- 事件通道始终唯一：新的事件连接接管旧的事件连接（旧的收到 1001），避免事件重复投递；
- 选路由 `[server].slot_routing` 控制：`sticky`（默认，按群号/QQ 号固定槽位、保证先后顺序）
  或 `round_robin`（负载优先）；
- 空闲回收默认关闭（`[server].slot_idle_timeout_sec = 0`）：连上就一直复用，不会自己断开；
  需要限制长期空闲的连接时再设成 `300` 这类秒数，超时未被用于发送的槽位会被关闭，
  事件槽位始终豁免；`max_slots`（默认 8）限制槽位总数，`0` 表示不限制。

## 4. 工作方式

1. SnowLuma 连入，握手通过后插件触发一次连接建立回调（画像探测、运行时状态初始化）。
2. QQ 消息到达 SnowLuma → 通过事件连接推送事件 → 插件转成 MaiBot 消息。
3. MaiBot 要发消息 → 插件从连接池挑一条可用连接发送 `{"action": …, "params": …, "echo": …}`
   → SnowLuma 回带同名 `echo` 的响应；响应只在发起请求的那条连接上被接收。

同槽位重连会替换旧连接（旧连接收到 1001）；不同 `X-Self-ID` 的并发连接会被拒绝（1008）。
本适配器沿用上游的单账号模型，一个插件实例只服务一个 QQ 号，多 slot 共享同一账号。

## 5. 安全

- 宿主侧端口映射只绑回环地址，容器内监听 `0.0.0.0` 由容器网络隔离；公网入口交给反代；
- token 用 `hmac.compare_digest` 比较，避免时序侧信道；
- `allowed_ips` 支持单 IP 与 CIDR；
- 未配置任何鉴权手段时拒绝启动，不会静默裸奔。

## 6. 群临时会话

QQ 的**群临时会话**允许非好友从群里点开私聊。它是一个受限通道，不是普通好友私聊：

- 入站：`message_type=private` + `sub_type=group`，**来源群在 `sender.group_id`**，顶层没有 `group_id`；
- 出站：必须带来源群 `group_id`，否则 QQ 按好友私聊处理，返回
  `result=16 发送失败，请先添加对方为好友`。

上游只读顶层 `group_id`，临时会话的来源群在进入 MaiBot 前就丢了，于是回复永远被 QQ 拒绝。
本项目在适配器一侧补齐整条链路，**不需要改动 MaiBot 核心**。

### 6.1 链路处理

| 环节 | 做法 |
| --- | --- |
| 入站识别 | 从 `sender.group_id` 读来源群；只有 `private` + 有来源群才判定为临时会话，好友私聊不受影响 |
| 出站路由 | 私聊分支带 `group_id`，`send_msg` 与 `send_private_msg` 两种画像都支持 |
| 跨进程保持 | `send_service.after_build_message` Hook 补回来源群；内存无记录时回退查消息库，插件重载后依然能发 |
| 提示词 | `maisaka.planner.before_request` 注入一条系统说明：来源群、说话人、是否已是好友 |
| 聊天流命名 | `chat.receive.after_process` 改写 `user_cardname`，WebUI 显示 `[临时]昵称（来自群名）` |
| 昵称补全 | 推送不带昵称时向来源群 `get_group_member_info` 补查，5 分钟缓存 |

**昵称优先级与核心一致**：群名片 > QQ 昵称 > QQ 号
（对齐 `src/maisaka/context/planner_messages.py` 的 `user_cardname or user_nickname or user_id`）。
临时会话的推送里 `sender.nickname` 常常是空串 —— QQ 没下发 `memberName`，对方又不是好友，
SnowLuma 查好友表也补不上 —— 所以必须向来源群补查，否则昵称会退化成 QQ 号。

### 6.2 配置

```toml
[temp_session]
enabled = true                # 关闭后回复退回好友私聊通道，非好友会被 QQ 拒绝
inject_prompt = true          # 是否注入临时会话说明
rename_stream = true          # 是否把聊天流名改成 [临时]昵称（来自群名）
prompt_template = "…"         # 可用 {nickname} {user_id} {group_id} {group_name} {friend_state}
friend_state_text = "（你和他还不是好友，这是群临时会话通道）"
friend_state_text_known = "（你们已经是好友，这条只是从群里点开的临时会话）"
stream_name_template = "[临时]{nickname}（来自{group_name}）"
```

好友判断依赖 `get_friend_list` 结果（缓存 5 分钟）；取不到时按**非好友**处理，宁严勿宽。

默认提示词除了说明来源群与好友状态，还写明了两个做不到的互动动作，避免模型反复尝试：

- **不能贴表情回应** —— QQ 私聊消息不支持，`set_msg_emoji_like` 会直接报
  `emoji reactions are not supported on private messages`；
- **不能戳一戳** —— poke 只对好友生效；若带上来源群号，会变成在**群里**戳人、惊动整个群。

### 6.3 限制

- **只能回，不能主动发起**。SnowLuma 的临时会话记录是纯内存的，窗口是「最后一次入站起 7 天」，
  重启后要对方再发一条才恢复。对方关闭临时会话时同样发不出去
  （`no such temp session`）。
- 群消息投递确认逻辑（见 [§11.2](#112-群消息发送确认)）会把带 `group_id` 的私聊误判成群消息，
  本项目已按 `message_type` 区分，临时会话不再出现「实际已送达却报失败」→ 模型重发刷屏。

## 7. 群文件与附件

QQ 的群文件卡片（以及私聊文件）在协议上是 `file` 段。**拍平成一行文本就等于把文件弄丢**：
MaiBot 的附件登记只认 `FileComponent`，纯文本段会被直接跳过，于是模型看得到文件名、
却既列不出来也读不出内容。

### 7.1 入站

`file` 段会被转成结构化段，保留定位字段：

```json
{"type": "file", "data": {"file": "说明书.md", "name": "说明书.md",
                          "file_id": "/abc123", "size": "6910", "file_size": "6910",
                          "url": "...", "file_hash": "..."}}
```

- 缺 `file_id` 时（对端没给标识）才降级成 `[文件: 名字，大小]` 纯文本，至少不丢文件名；
- 正文文本的格式与宿主 `FileComponent.to_plain_text()` 完全一致
  （`[文件] 名字，大小: N`）。宿主登记附件后会用该文本替换原文，格式不同会残留一行重复文件名。

### 7.2 回源下载（`adapter.files.resolve`）

宿主把文件真正读进本地前，会回调适配器要下载直链：

| 场景 | 调用动作 | 参数 |
| --- | --- | --- |
| 群文件 | `get_group_file_url` | `group_id` / `file_id` / `busid` |
| 私聊文件 | `get_private_file_url` | `file_id` / `user_id` / `file_hash` |

- `busid` 缺省为 0 时**不下发**：对端会把「合法非负整数」当真实值用，反而盖掉自己的规范默认值 102；
- 拿不到直链直接抛错，**不返回空串**——返回空串会让宿主下载出一个空文件，比明确报错更难查。

## 8. 开发与测试

项目使用 uv 管理依赖，开发环境与测试命令：

```bash
uv sync --extra dev
uv run pytest -q
uv run ruff check .
```

实现位于根目录 flat 包 `snowluma_reverse/`，根目录 `plugin.py` 保持 MaiBot 插件包加载入口。
更详细的模块职责和连接流程见 [docs/architecture.md](docs/architecture.md)。

## 9. 已验证行为

`uv run pytest -q` 使用 aiohttp 模拟反向客户端，并覆盖：

- 错误 token → 401；
- 事件上行到达 `on_payload`；
- `call_action` 下行并在同连接收到 echo 响应；
- 空闲 12 秒（超过 aiohttp 默认 10 秒回读超时）连接仍存活；
- 不同 `X-Self-ID` 并发 → 1008 拒绝；
- 同账号重连替换旧连接；
- 断线后 `call_action` 抛 `RuntimeError`；
- 同账号被新连接替换后，旧连接上挂起的 `call_action` 以 `RuntimeError("连接已中断")` 结束；
- bootstrap 回调抛错（如 `get_version_info` 失败）时事件按正常路径暴露错误，下一次连接可重新 bootstrap；
- 非法 CIDR 不导致启动失败，且不会误放行；
- 空消息、空段数组、`group_id=0`、非法 JSON 与非字典载荷不会使队列或读循环崩溃。

还覆盖双通道 token、IP/CIDR 白名单、`expect_self_id` 和 `/healthz` 信息保护，以及配置迁移。

当前测试规模：**250 passed / 1 skipped**（跳过项需要 `pysilk` 原生库）。数量以
`uv run pytest -q` 实时输出为准。

新增能力的专项覆盖：

- **群临时会话**（`tests/test_temp_session.py`，18 条）：`sender.group_id` 来源群解析、
  好友私聊不被误判、出站带群号、内存缺失时回退消息库、流名改写、提示词注入与同轮去重、
  好友/非好友两种文案、昵称向来源群补查与缓存、查询失败退回 QQ 号，
  以及「临时会话不被群消息确认误判」与「真群消息的序号校验仍生效」；
- **群文件与附件**（`tests/test_file_resolve_api.py` 5 条 + `tests/test_segments.py` 中的段结构用例）：
  结构化段保留 `file_id`/`file_hash`、缺标识降级为可读文本、正文格式与宿主 `to_plain_text()` 一致、
  群/私聊分流调用 `get_group_file_url` 与 `get_private_file_url`、`busid=0` 不下发、
  无直链时抛错而非返回空串；
- **小表情出站**（`tests/test_segments.py`）：token 与入站锚点两种写法都能转、带 `emoticon-vision`
  视觉描述的长锚点也能转、未收录 ID 与非数字 ID 保持原文、开关关闭时不转、盘古之白保护整段锚点；
- **JSON 卡片**（`tests/test_json_card.py`，18 条）：SDK 包装、dict/字符串两种载荷、
  顶层 `json` 段、签名等字段原样保留、11 种无效卡片全部抛 `ValueError`、
  与文本混发时顺序不变；
- **表情语义**（`tests/test_emoji_semantics.py`，24 条）：182 条描述与权威表 ID 一致性、
  关键词检索排序（名称命中优先于标签）、未知 ID 本地拦截、关键词分支不触发贴表情；
- **上游同步修复**（`tests/test_upstream_sync_fixes.py`，31 条）：转发占位号剔除、
  跨会话转发走 Host API 且底层 `call_action` 不再被调用、通知黑名单命中五种参与者字段、
  私聊 poke 回声按 `sender_id` 丢弃。

真实宿主端到端（MaiBot v1.4.9 / SDK 2.23 / aiohttp 3.14）：模拟客户端连入容器内监听，
依次触发 `get_version_info` → `get_login_info` → `get_group_info`，随后推送的群消息在
`mai_messages` 中落库（`platform=qq`），证明「SnowLuma → 适配器 → MaiBot」整条链路可用。

群临时会话另做过真机验证（两账号实发）：入站来源群正确回填、出站走临时会话通道送达、
聊天流显示 `[临时]群名片（来自群名）`，且单条消息只回复一次、无重发。

## 10. 已知限制

- 仅支持 WebSocket，不支持 OneBot HTTP 上报；
- 单账号；多 QQ 号需要多个 MaiBot 实例或后续做连接隔离；
- TLS 需由反向代理终止，插件自身不监听 `wss://`；
- 只提供反向 WS 服务端：上游的正向 WS 客户端已移除，旧 `[client]` 配置段不再生效
  （升级时仅迁移其中的 `client_type`，其余连接参数丢弃）。
- **临时会话不能主动发起**，且受 7 天窗口与非好友限制（详见 [§6.3](#63-限制)）。
- **文件回源依赖对端在线**。`adapter.files.resolve` 只是把 `file_id` 换成直链，链接由 QQ 侧签发、
  有时效；附件尚未下载到本地时对端掉线，这次读取就会失败，需要稍后重试。
- **不做断线历史补录**。当前 MaiBot 的入站链路没有「只存库、不触发回复」的语义：
  `host.route_message` → `PlatformIOManager.accept_inbound` 之后会无条件投递到
  `chat_bot.receive_message`，最终进入 Maisaka 的 `preprocess()` 决策流程。因此把断线期间的
  旧消息重放进普通入站流程，会让机器人对几小时前的消息发起回复。在 Host 提供专门的
  「历史归档」入站语义之前，本项目不实现自动补录（详见上游 issue #27 的同类讨论）。

## 11. 出站扩展能力

### 11.1 JSON / 小程序卡片

支持通过 SDK 的 `ctx.send.custom("json", ...)` 发送 QQ 小程序卡片（对齐上游 issue #26）。

```python
import json

card = {
    "app": "com.tencent.miniapp_01",
    "meta": {"detail_1": {"title": "标题", "desc": "描述", "qqdocurl": "https://..."}},
}
await self.ctx.send.custom("json", json.dumps(card, ensure_ascii=False), stream_id)
```

编码规则：

| Host 侧输入 | 出站 OneBot 段 |
| --- | --- |
| `DictComponent(data={"type": "json", "data": <卡片>})` | `{"type": "json", "data": {"data": <JSON 字符串>}}` |
| `{"type": "json", "data": {"data": <卡片>}}` | 同上 |
| `{"type": "json", "data": <卡片>}` | 同上 |

卡片可以是 dict 或已序列化的 JSON 字符串，统一归一化成字符串（`ensure_ascii=False`，
中文不转义，签名等字段原样保留）。

**无效卡片会在发送前抛 `ValueError`**，不再像上游 v1.1.13 那样发出
`[unsupported:json]` 占位文本却回报发送成功。拦截的情况包括：空值、非法 JSON、
数组或标量、空对象、缺少 `app`/`meta` 字段。

卡片可与文本混发，顺序保持不变（例如先发卡片、再发文字感想）。

### 11.2 群消息发送确认

连接 SnowLuma 时，群消息及合并转发在动作返回后还会查询对应消息，只有消息 ID、目标群和
正数群消息序号均匹配，才向 MaiBot 报告发送成功。本地合成记录（序号为 0）、仅受理的异步
动作或查询失败会报告失败；“投递未确认”表示尚无真实群消息回执，适配器不会自动重发。

🔴 **临时会话的 `send_msg` 也带 `group_id`，但它是私聊，没有群序号可验**。若按「带 `group_id`
就是群消息」判定，会去 `get_msg` 索取 `message_seq` 而必然失败，结果是**消息已经送达却报失败**，
上层模型据此重发，对方收到重复内容。本项目按 `message_type` 区分：`private` 跳过群序号校验，
真群消息的校验保持不变（有测试锁住两侧行为）。

### 11.3 小表情 token（推荐）

`[plugin].enable_text_face_token = true`（默认开启）。发送文本里的 `[小表情#187]` 会转换为
QQ 原生小表情，混排、多个 token、群聊/私聊/合并转发都生效；token 由 `emoticon-vision`
插件的 `pick_qq_face` 工具产出，模型原样写进回复即可。

只有**数字且已收录**的 ID 会被转换：`[小表情#99999]`（未收录）、`[小表情#☀]`（非数字）、
`[小表情#]`（空 ID）一律保留原文。

同一个开关也接受**入站锚点写法** `[小表情·幽灵#187]`，见 [§11.3.1](#1131-入站锚点也能直接回发)。

#### 11.3.1 入站锚点也能直接回发

入站收到的 QQ 小表情会被渲染成带名字的锚点 `[小表情·名字#ID]`；装了 `emoticon-vision`
还会追加视觉描述，形如 `[小表情·幽灵：白色小幽灵|发呆|无语#187]`。模型想把刚收到的表情
「还回去」时，最自然的动作就是原样抄这个锚点——所以出站必须认它。

早先的设计是让锚点保持原文，「避免模型引用消息原文时误转成表情」。实际跑下来这个顾虑站不住：
模型引用表情原文的场景极少，而一旦真去引用，发出去的就是一串内部字符串，比误转难看得多。

- 名字段**不参与校验**，只有 `#ID` 必须在表情表内：`[小表情·未知表情#99999]`、
  `[小表情·乱码#abc]` 保持原文，不会把乱码当表情发出去；
- 受 `enable_text_face_token` 控制，关掉开关后所有写法（含锚点）一律保留原文；
- 盘古之白会整段保护锚点，长视觉描述不会被插空格拆开。

### 11.4 表情名兜底（`[汗]` 这类旧写法）

`[plugin].enable_text_face_name_token = true`（默认开启，与 token 开关独立）。
模型有时会按旧式 QQ 习惯写 `[汗]`、`[吃瓜]`，不再写成 `[小表情#ID]`；开启后这些名字会查表情表
转成原生小表情（同名取首个收录 ID，最长名字优先匹配）。

只有**表情表里真实存在**的名字才转换：`[图片]`、`[注]`、`[表情包]`、`[汗汗]` 一律保持原文，
不会误吃正常方括号文本。token 写法不受影响；带名字的锚点走
[§11.3.1](#1131-入站锚点也能直接回发)（要求带 `#ID`，不按名字查表）。

### 11.5 文本转 QQ 表情（`/表情名`）

`[plugin].enable_text_face_conversion = true`（默认关闭，与上面的 token 独立）。
发送时 `/捂脸 /捂脸 /捂脸` 或 `/捂脸/捂脸` 会转换为对应 QQ 原生表情；名称必须完整匹配，
`/捂脸不存在` 不会被部分转换。⚠️ QQ 的表情名存在重名（如 `发呆` 同时对应 3 和 453），
名字写法只能命中其中一个，需要精确指定时用 `[小表情#453]`。

### 11.6 私聊不出 @

QQ 拒收私聊消息里的 `at` 元素（`message element "at" cannot be sent in a private chat`），
整条消息会发送失败。适配器在私聊出站时剥离 `at` 段、保留正文并记一条 warning；
群聊行为不变。起因是模型给 `reply` 工具带了 `attach_at` 参数。

开关 `[plugin].enable_private_at_strip`（默认开启）；关掉就回到「at 原样下发」的旧行为。
临时会话同属私聊，同样适用此规则。

### 11.7 去掉结尾句号/冒号

`[plugin].enable_trailing_punctuation_strip = true`（默认开启）。聊天里气泡末尾的 `。`、`：` 太像书面语，
发送前直接删掉：

- `好的。` → `好的`
- `我总结一下：` → `我总结一下`
- `真的。。。` → 原样（连续标点是刻意的强调，不清）
- `第一。第二，懂了吗？` → 原样（句中标点、问号都不动）

只处理整条消息**最后一个文本段**、且结尾**只有一个** `。` / `：` 的情况；
万一删成空串会保留原文，不会发出空消息。末尾跟表情时（`好的。[小表情#271]`），文本段同样清理。

### 11.8 盘古之白（中英之间加空格）

`[plugin].enable_pangu_spacing = true`（默认开启）。发送前在中文与英文字母／数字之间补一个空格：
`这是Flash吧` → `这是 Flash 吧`、`输出68元` → `输出 68 元`。

- **幂等**：已经带空格的文本原样通过，不会越加越多；
- **只动中英边界**：不碰标点，不做「中文 ，」这类全角标点规整；
- **保护片段**：`[小表情#187]`、方括号短词（`[思考]`、`[图片]`）、`https://…`、反引号内联代码、`/表情名`；
- `[plugin].enable_pangu_spacing_digits`（默认开启）控制数字是否参与；关闭后只处理英文字母。

⚠️ 改的是「实际发出的文本」，MaiBot 历史里存的仍是模型原文（不带空格）。

### 11.9 文本转 @

「插件设置」开启「启用文本转@」（默认关闭），对应 `[plugin].enable_text_at_conversion = true`。
群聊发送文本中的 `@QQ号`、`@群名片`、`@昵称` 必须完整、唯一匹配当前群成员才转换为实际 @；
未知名称、重名、邮箱及查询失败时保持原样，不自动转换 @全体成员。

### 11.10 其他插件调用 API

通过 SDK 的 `ctx.api.call` 调用，两种前缀均使用 `version="1"`：

```python
member = await self.ctx.api.call(
    "adapter.snowluma.group.get_group_member_info",
    version="1",
    group_id=123456,
    user_id=654321,
)
# 将 adapter.snowluma. 替换为 adapter.napcat.，调用行为完全相同。

data = await self.ctx.api.call(
    "adapter.snowluma.action.call_data",
    version="1",
    action_name="get_group_info",
    params={"group_id": 123456},
)
```

### 11.11 能力差异参考

| 维度 | napcat 画像 | snowluma 画像 |
| --- | --- | --- |
| 发送动作 | `send_group_msg` / `send_private_msg` | 通用 `send_msg` + `message_type` |
| 出站文件 | 内联 `file` 段 | 拆独立 `upload_group_file` / `upload_private_file` |
| 合并转发参数键 | `message` | `messages` |
| 语音 `get_record` 格式 | `wav` | `mp3`（silk 自动转码兜底） |
| QZone API | 不支持（显式报错） | 支持 |

## 12. 来源与许可

本项目是 [`Mai-with-u/MaiBot-SnowLuma-Adapter`](https://github.com/Mai-with-u/MaiBot-SnowLuma-Adapter)
的衍生作品：业务层代码来自上游，传输层与配置为新增实现。遵循上游 **GPL-3.0-or-later**，
上游版权归 MaiBot Team 所有。
