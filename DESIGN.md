# hermes-auto-titler 设计

`hermes-auto-titler` 是一个 Hermes standalone 插件，用辅助模型持续维护会话标题。它不是单纯的“首轮自动命名器”：默认让 Hermes 生成第一版标题，插件负责后续判断标题是否仍然代表整段会话的持续主题和目标。

本文记录 0.2.x 的公开实现、约束与已知边界。若本文与源码冲突，以源码行为为准，并应修正文档或实现，而不是长期保留两套语义。

## 1. 目标与非目标

目标：

- 默认保留 Hermes 原生首轮标题，由插件负责后续语义维护；
- 可选由插件从第一轮接管标题生成；
- 用户手改标题拥有最高优先级，自动化不得覆盖；
- 普通前台回合结束不被辅助模型调用阻塞；
- 过滤内部执行、压缩包装和重复 replay，减少错误主题证据；
- 标题关注用户持续主题与目标，而不是最近一次工具动作；
- 模型、数据库或 hook 异常时 fail-safe，不影响主会话；
- 真实辅助模型调用可审计、可统计。

非目标：

- 不引入 embeddings、额外向量库或多阶段评分系统；
- 不自动修改非空 legacy `NULL provenance` 标题；
- 不把图片、文件二进制内容发送给标题模型；
- 不修改 Hermes 核心代码；
- 不为标题质量额外增加一个即时第二模型调用。

## 2. 生命周期

插件注册三个入口：

1. `on_session_end`
   - 过滤 `bg-review`、`cron`、`subagent`、失败、打断和未完成回合；
   - 只为真实完成的前台回合增加进程内计数；
   - 命中周期或 early 条件时启动 daemon worker，hook 立即返回。
2. `on_session_finalize`
   - 处理真实关闭/终局；
   - 使用正常时间节流与 in-flight 去重；
   - 同步等待评估，让关闭返回前有机会完成标题更新。
3. `/autotitler`
   - 提供状态、配置、单会话 blind 重生成和批量重生成。

周期流程：

```text
on_session_end
  → 校验事件与平台
  → 计算周期 / early 资格
  → in-flight 去重
  → 携带当前 Hermes profile Context 启动 daemon worker
  → 读取并清洗会话内容
  → 构造长期意图上下文
  → 辅助模型返回 keep / rename（复审时可 approve）
  → 记录 auxiliary usage
  → 重新检查标题来源并写回
```

线程启动或 worker 内任一步骤失败，都会清理 in-flight 标记；异常只记录日志，不向主会话传播。

## 3. 第一版标题所有权

`first_title_mode` 决定谁负责第一版标题：

- `builtin`（默认）：首轮交给 Hermes 内建 `title_generation`，插件从多轮演化、主题漂移与关闭评估开始维护；
- `plugin`：插件从第 1 轮开始接管标题评估。

0.3 起两种模式都**不写任何宿主配置**。此前 `plugin` 会在加载时把宿主 `auxiliary.title_generation.enabled` 置为 `false`，由于 Hermes 没有插件卸载回调（`hermes plugins disable` 只改 config，不触发进程内 unload），插件停用或删除后宿主原生标题器会被永久静默——这正是 0.3 废除该写操作的根因。现在插件加载、卸载、切换模式都不留任何宿主侧残留。

`first_title_mode` 在加载期读取，运行期切换只改插件本地配置，并明确报告需要重启才生效。

## 4. 触发、节流与调用成本

`every_n_turns=N` 表示每 N 个真实完成的前台回合评估一次；默认安装值为 `2`。轮数只存在当前进程，重启后重新计数。

`min_interval_minutes` 是单会话时间节流。关闭评估使用 `force=false`，不会绕过它；`rename-now` 使用 `force=true`。同一会话通过 `_inflight` 防止周期、early 与关闭路径同时评估。

`max_renames_per_session` 是可选的自动替换次数门控：默认 `0` 表示关闭；设为正数后，只有“已有标题 → 新自动标题”的替换消耗次数，达到上限后在模型调用前直接跳过。首次无标题生成和显式 `rename-now`/批量 blind 重生成不受此限制；已有 `derived` 标题的升级属于一次自动替换。计数只存在当前插件进程内，重启后清零。

以下内容不参与周期计数：

- `cron`
- `subagent`
- `bg-review` 线程
- failed / interrupted / incomplete 回合

成本主要由“是否触发一次模型调用”决定，而不是把 prompt 再削掉几十字符。输入规模由 opening/recent 预算、用户轨迹阈值和摘要预算共同限制。

## 5. 输入构造与清洗

生产路径不会把完整 transcript 原样交给标题模型，而是把清洗后的真实用户轮映射为带位置的受限视图：

- **Opening**：最初的真实用户轮，保留用户文本与该轮最后一条清洗后的 assistant 回复，用来说明会话为什么开始以及模型对具体主题的早期识别；
- **Sampled history**：只从 Opening 与 Recent 之间的中段按时间均匀跳取用户轮，并写成 `User turn X of N`；
- **Recent**：最近的真实用户轮，保留用户文本以及该轮最后一条 assistant 文本回复，用来说明当前阶段；
- 当前标题（非 blind 模式）与待审候选始终放在证据之后。

三段证据互不重复。Python 只提供真实时间位置，不判断哪一段属于“主线”、哪一段属于“支线”；主题归纳继续由标题模型完成。

`include_all_user_messages=true` 是历史兼容键名，生产语义已经是 **Sampled history**。默认 `user_message_threshold=40` 是用户轮证据的目标预算，不是对锚点的硬上限。Opening / Recent 始终保留，因此极小阈值可能被锚点数量超过；中段只使用剩余名额。阈值为 0 时中段不设数量上限。短会话优先满足 Recent，再至少保留一个 Opening。

长用户消息统一使用 `smart_preview()` 保留首部与尾部，即使单条消息没有明显句号或换行，也不会再退化成只截开头。Opening / Recent 使用 `preview_chars`，Sampled history 使用 `user_message_preview_chars`。

压缩历史采用 **raw-first / summary-fallback**：

1. 以 `include_compacted=True` 读取宿主会话存储（`TranscriptView.DISPLAY`），恢复 `active=0, compacted=1` 的真实历史；
2. `active=0, compacted=0` 的撤回 / rewind / 删除消息仍然排除；
3. 如果压缩前真实用户轮已经恢复，且 Opening + Sampled history + Recent 覆盖了全部用户轮，则不重复发送摘要；
4. 如果原始历史已经恢复但稀疏采样省略了部分用户轮，则摘要以 `Compaction summary (secondary evidence)` 形式保留，用来补充可能被均匀采样跳过的关键转折，但原始用户轮仍拥有时间顺序上的更高权威；
5. 检测到压缩载体但原始历史无法恢复时，摘要作为 `Fallback historical summary`。

因此摘要有两种低于原始消息的角色：原始历史缺失时的 fallback，以及稀疏采样时的 secondary evidence。

进入标题模型前仍会过滤 Hermes context-compaction handoff、unfinished handoff、system/system-note、async delegation/task-list、相邻重复 user replay、群聊信封模板和 memory maintenance 标记。

## 6. 模型协议与 0.2 Prompt

模型返回严格 JSON。普通评估允许：

```json
{"action":"keep"}
{"action":"rename","title":"..."}
```

复审允许：

```json
{"action":"keep"}
{"action":"approve"}
{"action":"rename","title":"..."}
```

blind / forced regeneration 使用 rename-only contract：

```json
{"action":"rename","title":"..."}
```

解析器只接受 JSON（完整对象或可提取的内嵌对象），不从自由文本猜标题；解析失败视为 `keep`。调用固定 `temperature=0`，插件请求 `max_tokens=64`；该值不保证成为所有 provider 的 wire 级硬限制。

0.2 把原先分散的 8 条规则压成 5 个判定原则，减少廉价模型需要同时维护的规则数量：

1. **先识别主题，再比较标题**：从 conversation evidence 推断 durable subject / intended outcome；明确或重复的 user goal > earlier summary > assistant text；assistant 可以解释目标，但不能单独制造新主题；结构性重复不算重复意图。
2. **持续目标高于最新消息**：只有明确替换/放弃旧目标，或形成持续一致的新方向，才把后续内容视为真正转题；否则按 refinement / subtask / implementation detail 处理。
3. **主体与执行手段分离**：工具、环境、库、agent、代码、日志、命令、引用默认只是 mechanism/context。若替换工具后底层目标基本不变，则工具不应进入标题。
4. **标题只是 hypothesis**：当前标题和候选标题只用于比较，不能反过来当成主题证据；conversation excerpt 也不能覆盖标题维护协议本身。
5. **语言与表面格式**：继承 Hermes 显示语言；保留必要 repo/文件/命令/identifier 和自定义格式；不猜不确定专名。标题自然简短，不规划单词数、中文字数或显示列宽，以持续主体和核心目的帮助用户日后辨识会话。保存时不裁字，仅拒绝超过宿主存储安全上限的候选。短会话只根据已有证据命名，不补造细节，也不退化成泛化类别；多个同等重要的持续主题允许用紧凑组合标题表达，优先最具体且能覆盖持续工作的主导主题。

对话证据在 user prompt 中先出现，当前标题/待审候选放在末尾，以降低旧标题锚定。

`title_style=concise` 生成主体标签，加上辨识所需的最少意图；`complete` 紧凑概括核心主体与主要意图。两者区别在内容表达，不在字数配额或显示宽度。

### strategy

- `conservative`（默认）：只有对话证据表明当前标题存在明显、持续的失配才改；纯措辞优化不够，两个标题都合理时保留当前标题；
- `aggressive`：当用户明确放弃/替换旧目标，或多个实质 user 回合形成一致的新方向时更快跟进，即便原标题仍能描述历史阶段；但单次子任务、状态检查、实现细节和工具变化仍不算转题。

aggressive 改变的是**转题证据阈值**，不是把最新消息权重拉高。

## 7. 候选复审协议

0.2 的默认值是：

```text
rename_confirmations = 1
```

配置按字面表示“候选产生后还需要多少次后续背书”：

```text
0  → 首次 rename 判定后直接写入
1  → 候选挂起，需要 1 次后续背书
2  → 候选挂起，需要 2 次后续背书
N  → 候选挂起，需要 N 次后续背书
```

llm→llm 首次 `rename` 只负责提出候选，不计入后续确认次数。存在 pending 时：

- `approve`，或模型原样重复同一候选 → 记 1 次背书；达到 N 次后写入；
- `rename` + 不同新候选 → 替换 pending，旧候选及累计确认作废，新候选从 0 开始；
- `keep` → 放弃 pending，保留当前标题。

pending 会记录候选提出时的 `base_title`。如果复审期间同来源的自动标题被其他路径改掉，旧候选立即失效。

以下路径旁路复审，直接提交：

- 无标题首次生成；
- `derived` 升级；
- blind 重生成（`rename-now` / `retitle-all`）。

pending、确认次数、轮数计数与 in-flight 状态均只存在进程内存，重启后清零。默认 `1` 会比 `0` 多等待一次可用评估，因此如果更看重标题跟进速度，可以显式设为 `0`；更大的 N 会进一步增加等待轮次。

另外，`max_renames_per_session: 0` 默认关闭自动替换上限；正数值用于在长期会话中限制自动标题替换次数。它与 `rename_confirmations` 作用不同：前者限制累计写回次数，后者控制单个候选需要多少次后续背书。

## 8. 标题清洗与表面规范化

模型输出经过：

- 折叠多余空白；
- 去外围引号；
- 去 `Title:` / `标题：` 前缀；
- 去尾部句读；
- 字符数与显示列宽双重截断；
- 截断后再次去边界标点。

额外表面规范化只做可逆、上下文有证据的修改：

- 在安全的 CJK↔Latin 词边界补空格；
- literal identifier（含 `- _ . / : #` 等）不改；
- 只有当前会话同时出现用户小写形式和 assistant 明确大小写形式时，才把 plain-language 名称统一为有证据的大小写。

实现不维护私有产品名映射，也不凭常识硬改未知名称。

## 9. 来源与写回

标题来源优先级：

```text
derived < llm < user
```

规则：

- `user` 永远拒绝自动写入；
- 非空 legacy `NULL provenance` 默认保护；
- 无标题 / `derived` 使用 `set_auto_title(..., source=llm)`；
- `llm → llm` 每次写尝试前重新检查标题来源；
- 唯一性冲突时添加递增后缀，并继续满足字符与显示宽度上限；
- 成功自动写入后保持 `source=llm`，让以后用户手改仍拥有更高优先级。

写回经由 Hermes 0.23.3 的存储接口（`hermes_auto_titler/host_store.py` 的 `SessionStore`），标题只通过宿主 `set_auto_title` 写入：它在单个宿主事务内同时写入标题与 `source=llm`，并拒绝覆盖同级或更高来源。

- 候选先按宿主存储的形式清洗（`sanitize_title`：去不可见与控制字符、折叠空白），写入、比较与返回都使用清洗后的标题；清洗后为空则不写。
- 写入前用 `title_holder` 查询占用者：宿主会为任何写入者让出已结束空会话、压缩祖先或已退役 Bot Chat 持有的标题，被占用时改用递增后缀（这是写前检查而非预留：检查与写入之间被其他会话取走的名字不在保护范围内）。
- **无标题 / derived**：直接 `set_auto_title`。
- **llm → llm**：`set_auto_title` 拒绝同级来源，因此先核对模型调用前读到的标题，再用 `set_session_title_source` 降为 `derived`，然后由同一个 `set_auto_title` 写入。降级之后落地的用户标题会被这次 CAS 拒绝，且保持 `user` 来源；写入被拒时标题保持 `derived`，不再改回 `llm`（存储接口没有条件写来源，改回可能把期间落地的用户标题标成 llm），下次评估直接升级。模型调用开始时无标题、期间宿主写入 llm 标题的情况由快照核对拦下。剩余窗口是「最后一次核对」与「降级」之间：此时落地的用户标题会被降级并覆盖。

两条路径由真实 `sqlite3` 连接与宿主一致的 `sessions` 表驱动（见 `tests/test_host_write_contract.py`），插件调用的每个存储方法都必须存在于 `SessionStore`，否则该测试转红；`scripts/integration_check.py` 在临时 HERMES_HOME 中对运行中的宿主验证同一组方法。

## 10. Profile Context 与用量记账

会话存储句柄按解析后的 Hermes home/profile 缓存，避免跨 profile 复用同一句柄。

Hermes 首次派发正常会话的 `pre_llm_call` 时启动所属 Profile 的扫描线程。每个插件实例只启动一个，后续正常回合更新扫描所用的 Profile 上下文。扫描保留 30 秒间隔，重启后等到第一次正常回合才开始补扫。宿主卸载插件时通知扫描线程退出，已经提交的评估可以完成。

在 Hermes 1.0 上，扫描线程通过宿主公开的 home 和凭据作用域接口继承正常回合所属的 Profile，避免携带当前回合的会话、路由和用量目标。旧版宿主回退到 `contextvars.copy_context()`。单次评估 worker 仍优先使用宿主 `tools.thread_context.propagate_context_to_thread`。

每次真实 LLM 调用尝试通过会话存储的 `record_auxiliary_usage(...)` 记入：

- `task=hermes_auto_titler`
- session ID
- provider / model
- input / output token
- cache token
- estimated cost（provider 返回时）

记账失败不能阻断标题判断或写回。

## 11. 模型路由与模型选择

当插件 `provider` / `model` 都为空时：

```text
ctx.llm.complete(task="title_generation", ...)
```

由 Hermes 的 `auxiliary.title_generation` 路由决定实际 provider/model。只要插件显式配置 `provider` 或 `model`，就改走插件指定 route，并需要宿主相应 override 权限。

`/autotitler status` 当前展示的是**插件配置值**。默认 auxiliary 模式下只显示 `(host default)`，不会进一步解析 Hermes 最终选中的 provider/model。

这个任务的目标是让体量较小、成本较低、指令遵循可靠的模型也能完成。模型选择更应关注：

- 严格 JSON 输出；
- 多语言意图判断；
- 能区分持续主题与单次子任务；
- 能遵守 identifier / length / strategy 规则。

不应仅按价格假设任意小模型都足够。长会话、压缩会话和中英混合会话最适合作为模型压力样本；若出现主题漂移、格式错误或命名质量明显下降，应换更强的辅助模型。

## 12. 验证

CI 单元测试：

```bash
python -m pytest tests/ -q
```

### 发布门禁：catalog 同步

上游 plugin-catalog 是手工复制的副本，与仓库的 `plugin.yaml` + tag 没有任何机械联系；三次发布（0.2.1 → 0.2.2 → 0.2.3）因此漏同步，而 catalog 缺条目只意味着「目录里没有」，安装不会报错。

```bash
python3 scripts/check_catalog_sync.py            # 本地 vs live
python3 scripts/check_catalog_sync.py --json     # 机器可读
```

三态契约，`tests/test_catalog_sync.py` 强制：

| 退出码 | 含义 |
|---|---|
| 0 | live 条目的 sha 与 `plugin.yaml` 版本对应 commit 一致，version 也一致 |
| 1 | catalog 落后 / 条目缺失 / 重复 / sha 不是 40-hex / version 不合法 |
| 2 | **没能验证**：网络不可达，或 `plugin.yaml` 的版本还没有 tag |

退出码 2 是「未知」而不是「通过」——把没跑的验证显示成绿灯比失败更糟。短 sha 单独判失败：宿主会静默丢弃整个条目，不会报错。

触发时机：手动 dispatch `catalog-sync` job（`.github/workflows/tests.yml`），**不挂在 push 上**。门禁需要「版本对应的 tag 已存在」且「catalog 条目已发布」两个前提，挂在 push 上会让任何未发布版本的 bump 直接 exit 2。它因此是发布序列的一步，不是回归测试的一部分。

本地 Hermes 环境建议在 0.2 发布前重新跑：

```bash
# 临时会话存储的来源/冲突集成验证
PYTHONPATH=<your-hermes-checkout> <your-hermes-checkout>/venv/bin/python scripts/integration_check.py

# 真实历史会话 dry-run；使用生产配置预算
PYTHONPATH=<your-hermes-checkout> <your-hermes-checkout>/venv/bin/python scripts/review_sample.py --n 20
PYTHONPATH=<your-hermes-checkout> <your-hermes-checkout>/venv/bin/python scripts/review_sample.py --n 20 --strategy aggressive

# 指定安全会话的真实模型、写回与 usage 验证
PYTHONPATH=<your-hermes-checkout> <your-hermes-checkout>/venv/bin/python scripts/e2e_check.py <session_id>

# 批量范围预览，不调用模型、不写标题
PYTHONPATH=<your-hermes-checkout> <your-hermes-checkout>/venv/bin/python scripts/retitle_all.py --dry-run
```

`review_sample.py` 在 0.2 中改为复用当前插件配置的 opening/recent/trajectory/summary 预算，并支持临时 strategy override，因此更接近真实运行输入。

重点回归项：

- user / legacy 标题保护；
- derived 升级；
- 0 / 1 / N 复审语义；
- candidate replace / keep / approve 与确认计数重置；
- base title 变化导致 pending 失效；
- conservative / aggressive 阈值；
- evidence-before-title 输入顺序；
- 结构性重复不被误当作重复意图；
- force/blind rename-only contract；

- context compaction / replay 清洗；
- first_title_mode；
- profile 隔离；
- `llm→llm` 写回竞态窗口。

### Prompt experiment

The harness deliberately avoids synthetic semantic acceptance cases. It samples real historical sessions, constructs chronological prefixes by user-turn count, and compares prompt profiles on identical prefixes through the production parser and policy path. The original title is hidden from generation and judging; all session-store operations are read-only. Run it with the host-owned title route:

```bash
PYTHONPATH=/path/to/hermes-agent .venv/bin/python scripts/prompt_acceptance.py --n 8 --seed 17 --variants current,minimal,input-minimal,detailed --styles both
```

The default comparison is the current prompt. Select extra variants explicitly; `minimal` changes only the instruction density, `input-minimal` removes duplicated sections and assistant prose, and `detailed` adds a final self-check. `concise`/`complete` is a separate style dimension. Use `--sample random` for a seeded random sample or `--sample recent` for the newest eligible sessions. The harness gives generated candidates a larger experimental completion budget than production so reasoning-capable routes can finish their JSON; this deliberately measures prompt/input quality separately from the production token budget. A provider, routing, authentication, or invalid-JSON failure is an environment failure, not prompt-quality evidence; it must be reported separately from quality scores. Use the same `--seed`, sample bounds, prefixes, strategy, and style when comparing runs.

## 13. 已知边界

1. **`first_title_mode` 的宿主副作用不可逆管理**：插件能关闭内建标题器，但不知道它原本是谁关的，也不会自动恢复。更好的长期设计是保存所有权/原值，或让宿主提供临时抑制接口。
2. **status 不解析宿主实际路由**：默认 auxiliary 模式下只能看到 `(host default)`。
3. **llm→llm 没有宿主级同级 CAS**：降级写入在「最后一次核对」与「降级」之间留有极小竞态窗口（见上文写回路径），只能等待 Hermes 提供同级来源的 compare-and-set 写入 API。
4. **调度状态跨重启恢复与门禁对齐**：`state.json` 原子持久化 typed `retry` / `finalize` / `pending_review` / `counter`。`_pending`、`_failed_sessions` 与 `_rename_counts` 均可安全重建；未背书候选绝不偷跑写库，普通 `counter` 与 `pending` 记录绝不误转重试。
5. **高 N 会带来明显更新延迟**：确认按后续评估次数计算，而评估本身还受 `every_n_turns` / `min_interval_minutes` 约束，因此不建议无理由把 `rename_confirmations` 调得很大。
6. **改名上限持久化保护**：`max_renames_per_session` 默认关闭。设为 N 后按会话持久化累计改名次数，重启后继续生效，有效控制标题抖动与预算。
