# Changelog

本项目从 `MaiBot-SnowLuma-Adapter` 1.1.8 派生，上游历史见 `UPSTREAM-CHANGELOG.md`。

## 4.11.2

### 变更

- **`react_emoji` 的工具描述补上「什么时候该用」**。原先只写「能给消息贴表情」，
  模型不知道该在什么场景主动贴，实际表现是宁可往正文里塞小表情也不调这个工具。
  现在写明：想表达态度但懒得单独发一句时（赞同/笑到了/无语/看戏/道喜）直接贴，
  并提醒同一条消息只贴一次。

## 4.11.1

### 变更

- **贴表情的白名单从「查表」改成「查表 ∪ 码位可解析」**。字符/符号类表情的回应 ID
  就是它的 Unicode 十进制码位（㊗ = U+3297 = 12951），手抄表永远追不上：😀 `128512`、
  ✅ `9989`、㊙ `12953` 都不在 `QQ_FACE_DESCRIPTIONS` 里，此前一律被判「不在已知表情表中」。
  - 新判据三条：十进制整数、`>= 0x2000`、`unicodedata.category(chr(id)) == "So"`；
    CJK 字母（`Lo`，如「赞」U+8D5E）、未分配码位（`Cn`）、代理区、越界 ID 继续拒；
  - 名字直接用字符本身（😀），描述取 Unicode 官方名（`Grinning Face（U+1F600）`），不编中文含义；
  - `react_emoji` / `emoji_search` 支持直接传 emoji 字符本身（含 `㊗️` 这种带变体选择符的写法），
    工具侧按码位换算，省掉「先检索再贴」的往返。

## 4.11.0

### 新增

- **表情回应「能不能贴」和「能不能搜」现在看同一张表**。此前 `react_emoji` /
  `emoji_search` 只认权威表情表 `QQ_FACE_DESCRIPTIONS`，而「祝」(12951) 这类只出现在
  消息回应里的 ID 不在那张表里：模型按 ID 贴会被判「不在已知表情表中」直接拒掉，
  按「祝」去搜也搜不到，只能退而发别的表情或图片。
  - 新增 `REACTION_EXTRA_SEMANTICS`（12951 祝、424 续标识、478 对的对的、
    479 不对不对），与聊天表情语义合并成 `ALL_SEMANTICS`，语义检索、
    `is_known_emoji`、`describe_emoji` 统一走它；
  - 展示名优先取权威表，回应专用 ID 退回语义表自带的 `name`；
  - `379` 的冲突已实测裁决：贴出去后客户端显示「企鹅流泪」，对端合并表的「点赞」是错的，
    本仓 `QQ_FACE_DESCRIPTIONS` 无误，故不收录进回应专用表。
  - 规律：字符类表情（㊗ 之类）的回应 ID 就是它的 Unicode 十进制码位 ——
    ㊗ 是 U+3297 = 12951。以后遇到「未知表情<五位数>」先按码位反查字符，别急着加映射。

### 变更

- **机器人自己贴的表情回应回显，改写成第一人称「我」**。协议端会把机器人自己的
  `set_msg_emoji_like` 也推一条 `group_msg_emoji_like`，此前被渲染成
  「小虎鲸 对消息(ID:x)表达了 [赞]」——模型会当成别人在贴，容易重复贴或接自己的话。
- **表情回应通知可选附一句表情描述**（`notice.enable_emoji_like_description`，默认开），
  形如 `…表达了 [祝]（「㊗」日文的祝贺按钮，红底白字；用来道喜、起哄…）`。

### 修复

- **昵称 / 群名片 / 群名一律清洗后再拼进通知文本**（`text_safety.sanitize_display_name`）：
  去 C0/C1 控制符、零宽字符与双向控制符，压缩空白，按 64 字符截断。此前一个带换行的
  群名片就能在 prompt 里伪造一行事件，超长昵称能直接吃满上下文。清洗点放在
  `QQNoticeEntityResolver`（所有通知的唯一出口），入站消息体的 sender 名同样受益。

## 4.10.1

### 修复

- **QZone 只读接口的业务失败不再被记成插件异常**。对方空间保密时 QQ 返回
  `-10031`，适配器此前一律 `raise RuntimeError`，宿主插件运行时随即为每一次隐私
  拦截打一条 `[ERRO] ... 执行异常` + traceback —— 调用方（如 `pyre-z.qzone` 的
  定时读说说）其实早已把它归类为「空间保密」并跳过，日志纯属噪音。
  - `QQActionService.call_action` 新增 `raise_on_failure`（默认 `True`，行为不变）；
    为 `False` 时把对端失败响应原样交回调用方判定；
  - `get_qzone_msg_list` / `get_qzone_feeds` / `get_qzone_msg_detail` 改为软失败，
    返回 `status=failed` 的原始响应；
  - `like_qzone` / `unlike_qzone` / `comment_qzone` 同样走软失败：说说被删
    （`-10052`）或权限收紧时返回失败响应，由调用方记录并继续；
  - 发布（`send_qzone_msg`）与删除（`delete_qzone_msg`）仍抛异常，不允许出现
    「以为发了 / 删了」的成功假象；
  - 传输层故障（对端未连接、超时）在软模式下照常抛出，不会被吞成业务失败。

## 4.10.0

### 新增

- **`post_type=request` 事件（好友申请 / 入群申请）注入 Host**。此前路由器只处理
  `message` / `notice` / `meta_event`，申请事件在读循环里入队后就被静默丢弃 ——
  日志里能看到对端推了「好友请求」，Host 侧却什么都收不到。
  - `router.py` 新增 `request` 分派与 `handle_request_event` / `route_request_payload`，
    复用通知的 `route_message` 通道，不新造注入路径；
  - 新增 `protocol/request` 编解码，输出结构与通知一致（`is_notify=True`），
    `additional_config` 用 `napcat_request_*` 前缀与通知键隔离，并原样保留审批所需的 `flag`；
  - 申请文本区分「申请加好友 / 申请加群 / 被邀请加入 / 他人互邀」四种语义；
  - `[notice]` 新增 `enable_friend_request` / `enable_group_request`，默认开启；
  - 新增 `approve_request` 工具（默认关闭）：按 `retcode` 判定成败，失败如实上报；
  - 去重键优先用 `flag`，重复推送（重连回灌 / 多消费者）只处理一次。

### 修复

- 昵称查询失败时不再渲染成「123（123）」这种重复展示。

## 4.9.0

### 新增

- **群临时会话（非好友私聊）完整支持**。此前临时会话的回复永远送不出去：上游只读顶层
  `group_id`，而 OneBot v11 的来源群在 `sender.group_id`，来源群在进入 MaiBot 前就丢了，
  出站退化成好友私聊并被 QQ 以 `result=16 请先添加对方为好友` 拒绝。
  - 入站从 `sender.group_id` 读来源群；只有 `private` + `sub_type=group` 判定为临时会话，
    好友私聊不受影响；
  - 出站私聊分支带 `group_id`，`send_msg` 与 `send_private_msg` 两种画像都支持；
  - `send_service.after_build_message` Hook 补回来源群，内存无记录时回退查消息库，
    插件重载后依然能发；
  - `maisaka.planner.before_request` 注入临时会话说明：来源群、说话人、是否已是好友；
  - `chat.receive.after_process` 把聊天流名改成 `[临时]昵称（来自群名）`；
  - 昵称优先级与核心一致（群名片 > QQ 昵称 > QQ 号）。推送不带昵称时向来源群
    `get_group_member_info` 补查，5 分钟缓存 —— 否则临时会话的昵称会退化成 QQ 号。
  - 新增 `[temp_session]` 配置节：开关、提示词模板、好友/非好友文案、流名模板均可调。
  - 默认提示词写明两个做不到的互动动作（不能贴表情回应、不能戳一戳），
    避免模型反复尝试；戳一戳带来源群号还会变成在群里戳人。

### 修复

- **临时会话「实际已送达却报失败」导致重复回复**。为临时会话补上 `group_id` 后，
  群消息投递确认逻辑把「带 `group_id` 的 `send_msg`」当成了群消息，去 `get_msg` 索取
  群序号而必然失败，上层据此重发，对方收到多条相同内容。
  改为按 `message_type` 区分：`private` 跳过群序号校验，真群消息的校验保持不变。

### 文档

- README 新增「6. 群临时会话」章节（链路、配置、限制），并重排后续编号；
- 补充「10.1 群消息发送确认」中临时会话与群消息的区分说明；
- 更新测试规模（202 → 221），版本号在 `_manifest.json` / `pyproject.toml` /
  `snowluma_reverse/__init__.py` 三处统一为 4.9.0（此前长期不一致）。

### 验证

- 新增 `tests/test_temp_session.py` 18 条；全量 **221 passed / 1 skipped**；
- 真机两账号实发验证：入站来源群回填正确、出站走临时会话通道送达、
  流名显示 `[临时]群名片（来自群名）`、单条消息只回一次且无重发。

## 4.8.0

### 新增

- **JSON / 小程序卡片出站**（对齐上游 issue #26）：支持 `ctx.send.custom("json", ...)`
  发送 QQ 小程序卡片。以前会被编成 `[unsupported:json]` 占位文本，调用方还会把占位文本
  的成功回执误认为卡片发送成功。
  - 支持三种输入：SDK 的 `DictComponent(data={"type":"json","data":<卡片>})`、
    顶层 `{"type":"json","data":{"data":<卡片>}}`、`{"type":"json","data":<卡片>}`；
  - 卡片可为 dict 或已序列化 JSON 字符串，统一归一化成字符串
    （`ensure_ascii=False`，中文不转义，签名等字段原样保留）；
  - 输出标准 OneBot 段 `{"type":"json","data":{"data":<json_str>}}`；
  - **无效卡片发送前抛 `ValueError`**：空值、非法 JSON、数组/标量、空对象、
    缺少 `app`/`meta`。不再静默发占位文本；
  - 可与文本混发，顺序不变。

### 文档

- README 补充徽章区（版本/许可/Python/OneBot/传输方向/宿主平台/测试数/最近提交/星标 +
  两个访问量统计），所有徽章 URL 实测可加载。
- README 新增「9. 出站扩展能力」章节，交付 JSON 卡片的用法、编码规则与错误行为。
- 修正 README 章节编号重复（原有两个「8.」），并更新过期的测试数量（68 → 202）。

### 未实现

- **断线历史消息自动补录**（上游 issue #27）：经核查，当前 MaiBot 入站链路没有
  「只存库、不触发回复」的语义 —— `host.route_message` 经
  `PlatformIOManager.accept_inbound` 后无条件投递 `chat_bot.receive_message`，
  最终进入 Maisaka 的 `preprocess()` 决策流程；`route_metadata` 只做附加元数据，
  不抑制回复。旧消息重放会让机器人对着几小时前的消息发言。
  在 Host 提供专门的「历史归档」入站语义之前不实现，已在 README「已知限制」中写明原因。

### 验证

- 新增 `tests/test_json_card.py` 18 条测试；全量 **202 passed / 1 skipped**
  （跳过项需 `pysilk` 原生库）；容器内 v4.8.0 加载成功无 error。

## 4.7.2

### 修复（对齐上游 issue #32）

- **私聊 poke 回声导致自激刷戳**：NapCat 私聊 poke 事件的 `user_id` 恒等于对端好友，
  真正的发起者在 `sender_id`。此前 `_build_poke_notice_text()` 只用 `user_id == self_id`
  判断「是不是自己戳的」，导致机器人自己戳好友后回灌的**回声通知拦不住**：它会被渲染成
  「好友戳了你」注入上下文，模型据此再戳一次，形成「戳 → 回声 → 假消息 → 再戳」的
  自激循环（上游报告单日 126 次 `send_poke`、115 条 poke 通知里 114 条是自己制造的）。
  现在优先按 `sender_id` 判定发起者，私聊回声正确丢弃；展示名也改用真实发起者，
  避免把戳一戳写成对方发起的。
- 无 `sender_id` 的旧载荷回退到 `user_id` 判断，行为不变。

## 4.7.1

### 修复（对齐上游 1.1.13 / 1.3.2 / 1.3.3）

- **合并转发占位号污染人物画像**：QQ 合并转发会用同一个占位号 `1094950020`
  代指不同原作者。此前直接把它当真实 QQ 号写入转发节点，多作者转发（如转发一篇文章）
  会被 Host 记成同一个人说的话，污染人物画像与长期记忆。现在新增
  `normalize_forward_author_id()` 剔除占位号，节点仍保留昵称与正文，只是不绑定身份。
  入站解析的两处作者取值都已改走该函数。
- **跨会话合并转发不落库**：此前 `forward_messages` 直接调底层
  `action_service.call_action("send_forward_msg")`，绕过 Host 的发送链路，
  导致目标群/私聊的聊天记录里查不到这条转发、机器人上下文也没有。现在改为
  `ctx.chat.open_session()` 取目标 `stream_id` 后走 `ctx.send.forward()`，
  并显式带上 `storage_message=True` 与 `sync_to_maisaka_history=True`，
  与上游 1.3.3 的处理一致。
- **通知事件不检查用户黑名单**：此前 `is_notice_event_allowed()` 只看事件类型开关，
  被拉黑的人戳一戳、撤回消息仍会进入上下文。现在会检查通知涉及的
  `user_id`/`operator_id`/`target_id`/`sender_id`/`sub_id` 任一命中 `ban_user_id` 即丢弃。
  签名新增可选参数，旧的 3 参数调用保持可用。

### 变更

- `tool_forward_messages` 打开目标会话时显式传入 `account_id` 与
  `scope=settings.server.connection_id`，便于多账号路由。
- 通知被过滤时的日志从「未启用」改为「未启用或涉及黑名单用户」，避免误导排查。

### 验证

- 新增 `tests/test_upstream_sync_fixes.py` 27 条测试，覆盖占位号剔除、跨会话转发
  走 Host API（并断言底层 `call_action` 不再被调用）、黑名单命中五种参与者字段、
  旧调用兼容；全量 180 passed / 1 skipped（`pysilk` 原生库缺失属环境问题）。

## 4.7.0

### 新增

- **表情语义检索**：新增 `emoji_search` 工具与 182 条 QQ 表情的中文描述/情绪标签
  （`data/face_semantics.py`，209 个关键词）。想贴表情但不确定 ID 时先查再贴，
  不再依赖模型记住或用描述里硬编码的那几个。
- `react_emoji` 的 `emoji_id` 参数类型从 INTEGER 改为 STRING，**支持两种写法**：
  传中文情绪词（如「无语」「吃瓜」）时只做检索并返回候选，不贴表情；传数字 ID 才真贴。
  旧调用（纯数字）行为不变。
- `react_emoji` 返回新增 `emoji_description`，成功消息里附带该表情的一句话说明。

### 变更

- `react_emoji` 工具描述重写：补充「先查再贴、别凭印象编 ID」的引导，并给出
  174=无奈、357=裂开、271=吃瓜、46=猪头 等常用语义 ID。
- 未知数字 ID 现在会在本地拦下并返回候选提示，而不是直接下发到协议端。

### 数据说明

- 描述与标签取自 `cateye_set_msg_emoji_like_api_modify` 的 `qq_face_merged.json`（MIT），
  **只采纳与本插件 `QQ_FACE_DESCRIPTIONS` 名称完全一致的条目**，避免上游 SnowLuma 表
  的历史 ID 错位污染；名称冲突的 1/18/19 三条按 NapCat 权威名称手工补写。
- 排序规则：表情名精确命中 > 情绪标签精确 > 名称包含 > 标签包含 > 描述包含，
  同档按 ID 升序。所以「吃瓜」返回 271=吃瓜（名称命中）在前、89=西瓜（标签命中）在后。

## 4.6.1

### 变更

- `slot_idle_timeout_sec` 默认值从 300 改为 **0（不回收）**：默认行为回到「连上就长期复用」，
  避免未被选中的 `Api` 槽位每 5 分钟被关一次、SnowLuma 再重连一次的日志噪音
  （`sticky` 下只有部分会话会落到某条槽位，闲置很常见）。需要限制长期空闲连接时显式设置秒数，
  事件槽位始终不受回收影响。
- 配置项 hint/描述同步为「默认 0」，中英日三语文案一起改。

## 4.6.0

### 新增

- **多连接分流（slot 连接池）**：反向 WS 路径支持 `/onebot/v11/ws/{slot}`，每条连接拥有独立的
  发送锁与 echo 等待表。大表情/大图片只阻塞自己那条链路，不再把「正在输入」和文字消息一起卡到
  30 秒超时。snow 侧用 `Role=Api` 的连接承载发送，`Universal`/`Event` 连接保持唯一事件通道。
- 新增配置 `[server].slot_idle_timeout_sec`（默认 300 秒，0 关闭）、`max_slots`（默认 8，0 不限）、
  `slot_routing`（`sticky` / `round_robin`）。
- `/healthz` 增加 `slot_count` 与 `slots` 明细（需带 token）。

### 修复

- 同一条连接上的大帧传输会占住发送锁，导致后续动作排队到 30 秒超时的连带故障。

## 4.5.2

### 修复

- **禁言状态写进插件源码目录**：`ban_state_store` 之前用 `Path(__file__).parents[2] / "data"` 定位文件，
  状态落在插件源码目录下，插件升级或重装会一并丢失，宿主运行时还会持续告警「旧式数据目录」。
  现在由 `ctx.paths.data_dir` 注入统一持久目录（`/data/plugins/<插件 ID>`），
  旧文件存在时首次加载自动迁移并立即落盘；旧版 SDK 不提供 `paths` 时仍回落到源码目录 `data/`。

## 4.5.1

### 修复

- **语音转文字全量失败（网关 `invalid wav file`）**：SnowLuma 画像下 silk 语音此前被转成 **MP3**，
  而 MaiBot 的语音识别工具把上传文件硬编码命名为 `audio.wav`，网关按 WAV 头计算时长，
  内容不是 WAV 时直接 500（`error getting audio duration: invalid wav file`），
  消息降级成 `[语音消息，转录失败]`。
  现在 `media/voice.py` 统一产出**合法 WAV**：silk 走 pysilk 解 PCM 后用 `wave` 套 RIFF 头
  （不依赖 ffmpeg）；其他非 WAV 编码走 ffmpeg 落临时文件再读回（管道输出无法回填 RIFF 长度字段）。
  `_build_record_segment` 的判定条件从「是 silk 才转」改为「不是 WAV 就转」，兜住服务端返回 mp3 的情况。

### 说明

- 配置结构版本不变，`config.toml` 无需迁移。

## 4.5.0

### 变更

- **结构调整，行为零变更**：`config/sections.py`（1056 行、7 个配置类）拆成 `config/sections/` 包
  （`plugin_options` / `server` / `notice` / `filters` / `debug` / `mute` 等按配置段分文件）；
  `apis/group.py`（930 行、52 个方法）拆成 `apis/group/` 包（`QQGroupBanMixin` / `QQGroupMemberMixin` /
  `QQGroupNoticeMixin` / `QQGroupInfoMixin` / `QQGroupManageMixin`），由 `QQGroupApiMixin` 组合导出，
  `from snowluma_reverse.apis import QQGroupApiMixin` 与旧路径仍是同一个对象。
- `pyproject.toml` 版本号从 `2.1.0` 修正为 `4.5.0`，与 `_manifest.json` 对齐（此前长期漂移）。

### 说明

- 配置结构版本不变，仍为 4.4.0；`config.toml` 无需迁移，字段名、顺序、`label` / `hint` / `i18n` 全部保持原样。
- 升级时需**删除**旧的 `snowluma_reverse/config/sections.py` 与 `snowluma_reverse/apis/group.py`，
  否则旧模块会与同名包并存。

## 4.4.0

### 新增

- **去掉结尾句号/冒号**（`[plugin].enable_trailing_punctuation_strip`，默认开启）：发送前删除正文末尾**单个**
  `。`、`：`（含半角 `:`），符合聊天口语。`好的。` → `好的`、`我总结一下：` → `我总结一下`。
  连续标点（`真的。。。`、`好吧。。`）视为刻意强调，原样保留；只处理整条消息最后一个文本段的结尾，
  句中标点、`？`、`！` 一律不动；删成空串时保留原文。
  主因是模型习惯把每条回复写成收尾完整的书面句，气泡末尾的句号和冒号很出戏。

### 说明

- 配置结构版本 4.3.0 → 4.4.0。

## 4.3.0

### 新增

- **盘古之白**（`[plugin].enable_pangu_spacing`，默认开启）：出站文本在中文与英文字母／数字之间补一个空格
  （`这是Flash吧` → `这是 Flash 吧`）。幂等，已带空格的不会再加；保护 `[小表情#ID]`、方括号短词
  （`[思考]`、`[图片]`）、URL、反引号内联代码与 `/表情名`。只动中英边界，不碰标点。
- `[plugin].enable_pangu_spacing_digits`（默认开启）：数字是否参与（`说了5个人` → `说了 5 个人`）；关闭后只处理字母。
- `[plugin].enable_private_at_strip`（默认开启）：私聊剥离 `at` 段改为可控开关，关闭后保持 4.2.1 之前的行为
  （at 原样下发，QQ 会整条拒收）。

### 说明

- 配置结构版本 4.2.0 → 4.3.0。

## 4.2.1

### 修复

- 私聊出站丢弃 `at` 段：QQ 对私聊消息里的 `at` 元素直接整条拒收
  （`message element "at" cannot be sent in a private chat`），模型给 `reply` 带 `attach_at` 时
  正文会一起丢掉。现在私聊场景剥离 `at`、正文照常发送；群聊行为不变；剥完为空时退回空文本段。

### 说明

- 配置结构版本不变（仍 4.2.0），无需改 `config.toml`。

## 4.2.0

### 新增

- 出站表情名兜底：文本里的 `[汗]`、`[吃瓜]` 这类中文表情名转换为 QQ 原生小表情，开关
  `[plugin].enable_text_face_name_token`（默认开启）。只匹配表情表里真实存在的名字（最长优先），
  `[图片]`、`[注]`、`[表情包]` 等普通方括号文本保持原文。
- 起因：模型常把 QQ 表情写成旧式 `[汗]` 而不是 `[小表情#ID]`，此前这类内容会原样发成字面文本。

### 说明

- 配置结构版本 4.1.0 → 4.2.0；该开关与 `enable_text_face_token` 独立，可按需关闭。
- 入站锚点 `[小表情·幽灵#187]` 与 `[小表情#ID]` 的解析行为不变。

## 4.1.0

### 新增

- 出站小表情 token：文本里的 `[小表情#187]` 转换为 QQ 原生小表情，开关
  `[plugin].enable_text_face_token`（默认开启）。混排、多个 token、群聊/私聊/合并转发均生效。
- 只有数字且已收录的 ID 会转换；未收录 ID、非数字 ID、空 ID 保留原文。
- 与入站锚点 `[小表情·幽灵#187]` 严格区分：模型引用消息原文不会被误转成真表情。

### 说明

- `enable_text_face_conversion`（`/表情名` 写法）默认关闭，与 token 开关独立；
  QQ 表情名存在重名（`发呆` → 3 / 453），精确指定请用 ID 写法。
- 配置结构版本 4.0.0 → 4.1.0。

## 4.0.0

### 破坏性变更

- **QQ 表情视觉描述整体移出**：删除 `media/face_vision_{assets,worker,store}.py`、`data/face_vision.py`、
  `data/face_vision.json`（537 条）、`scripts/build_face_vision.py` 与 `[face_vision]` 配置段；
  VLM 调用、素材下载、运行时补算改由独立插件 `pyre-z.emoticon-vision` 负责。
- `qq_face_parse_mode` 只剩 `description` / `emoji` 两个取值；旧配置里的 `vision` 自动回落到 `description`。
- `description` 模式的输出从 `[幽灵]` 改为锚点 `[小表情·幽灵#187]`（未收录为 `[小表情·未知表情#ID]`），
  由 `emoticon-vision` 插件在 `chat.receive.after_process` 里替换成
  `[小表情·幽灵：外观描述|发呆|无语]`。
- 配置结构版本 3.0.0 → 4.0.0。

## 3.0.0

### 破坏性变更

- 移除正向 WebSocket 客户端（`transport/forward_client.py` 与 `transport/factory.py`），
  适配器只保留反向 WS 服务端：SnowLuma / NapCat 连入，适配器监听。
- 移除 `[plugin].transport_mode` 与整个 `[client]` 配置段；`client_type` 迁至 `[plugin].client_type`，
  其余连接参数（server / port / token / reconnect_delay_sec / build_ws_url）随正向客户端一并删除。
- `transport_config()` 不再按模式分派，运行时状态上报改用 `[server]` 的 `connection_id` 与
  `endpoint_url()`。
- 配置结构版本升到 `3.0.0`，旧配置由迁移器自动改写：`[client].client_type` 搬到 `[plugin]`，
  其它 `[client]` 内容与旧版 `luma_client` / `napcat_server` / `connection` 段落直接丢弃并打 warning。

## 2.1.0

### 新特性

- `qq_face_parse_mode` 新增 `vision`：把 QQ 内置表情渲染成离线生成的视觉描述
  （`[QQ小表情·幽灵｜白色圆润的小幽灵上下漂浮眨眼…]`），补上「模型只拿到名字、误以为图片没加载」的语义缺口。
- 新增 `scripts/build_face_vision.py`：离线批量生成描述表。QFace 128px 静态图与 qzone 24px 动作帧条
  **同一次调用**送入 VLM（静态定形象、动作帧定动作），产物 `snowluma_reverse/data/face_vision.json`；
  幂等、可增量、缺表自动回退 `emoji` → `[中文名]`。

### 修复

- `.gitignore` 的 `data/` 会连带忽略 `snowluma_reverse/data/`，导致 `faces.py` / `emoji.py` 等
  必需模块从未进入仓库（新克隆无法运行）；改为 `/data/` 仅忽略根目录运行时数据。

## 2.0.0

### 结构重构

- 迁入 `snowluma_reverse/` flat 包，根目录 `plugin.py` 仅作为 `create_plugin()` 加载入口。
- 使用 uv、pytest 和可选依赖组管理开发及运行环境。
- 拆分配置、传输、协议、媒体、数据及运行时目录，新增架构说明和 GPL-3.0 LICENSE。

### 缺陷修复

- D1：反向握手校验 `expect_self_id`，缺少或不匹配时以 1008 拒绝。
- D2：记录传输模式，热切换时停止旧连接并通过传输工厂重建运行时。
- D3：活动传输的 `connection_id` 与 `heartbeat_interval` 统一从 `transport_config()` 获取。
- D4：`/healthz` 默认不暴露 `self_id`，正确令牌可查看。
- D5：修正文档监听地址说明并补齐 GPL-3.0 全文。
- D6：manifest 升至 2.0.0，Host 最大版本放宽至 999.999.999，SDK 范围保持不变。
- D7：动作服务使用 `Transport` 抽象接口。
- D8：提交 uv.lock，保留运行时配置与虚拟环境忽略规则。

## 1.0.0

### 新增

- 反向 WebSocket 传输层 `transport_server.py`：适配器监听端口，SnowLuma 以 OneBot v11
  反向 WS 客户端身份连入，事件与 action 复用同一条双工连接。
- `[plugin].transport_mode`：`client`（上游行为，默认）/ `server`（反向模式）。
- `[server]` 配置节：监听地址/端口/路径、token、来源 IP 白名单（支持 CIDR）、
  限定机器人账号、心跳、动作超时、最大消息长度。
- `GET /healthz`：返回监听与连接状态，便于容器探活与反代监控。
- 鉴权：`Authorization` 头与 `access_token` 参数双通道，`hmac.compare_digest` 比较；
  未配置 token 且未配置 IP 白名单时拒绝启动。
- 连接管理：同账号重连替换旧连接（1001），不同 `X-Self-ID` 并发拒绝（1008）。
- 就绪前事件排队：等网关激活后再注入，避免 `E_METHOD_NOT_ALLOWED`。
- `tests/test_transport_server.py`：不依赖 SDK 的端到端传输层测试。

### 修复（相对直接改造上游时会踩到的点）

- 连接建立回调与读循环并发执行，避免探测动作的 echo 无人接收而死锁。
- `WebSocketResponse` 显式 `receive_timeout=None`，避免 aiohttp 默认 10 秒空闲断连。
- 配置迁移白名单纳入 `[server]`，否则该节会被静默丢弃。
