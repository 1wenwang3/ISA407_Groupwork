# Bilibili DOM / Rendering Notes

本文件记录 Phase 1 / T1 的真实 Bilibili 页面 DOM 与渲染形态实测结果。  
本轮仅整理用户提供的 DevTools / Network 实测证据；**未开始 T1 业务代码实现**，未新增或修改 extension/backend 业务代码。

## 0. 范围与证据等级

### 当前测试范围
- 当前第一版只以 Bilibili 电视剧栏目中的《非自然死亡》作为实际测试案例。
- 当前测试页面：`https://www.bilibili.com/bangumi/play/ep204577`
- 当前不要求支持普通 BV 投稿视频；不为普通投稿视频扩大本轮范围。

### 证据等级说明
- **已实测确认**：用户提供的 DevTools / Network 实测结果中明确观察到。
- **初步观察**：在本次测试样本中观察到，但样本量或验证次数有限，后续实现应保留适配空间。
- **尚未验证**：本轮没有可靠实测证据，不得写成事实。
- **当前第一版暂不支持**：Phase 1 第一版明确不做或不能直接按支持处理的能力。

---

## 1. 测试环境与测试案例

| 项目 | 结果 | 证据等级 |
|---|---|---|
| 测试页面 URL | `https://www.bilibili.com/bangumi/play/ep204577` | 已实测确认 |
| 页面类型 | `bangumi` | 已实测确认 |
| 剧集标题 | 《非自然死亡》 | 已实测确认 |
| ep_id | `204577` | 已实测确认 |
| URL 中是否存在 BV 号 | 没有 | 已实测确认 |
| 是否按普通投稿视频处理 | 否；不能识别为普通 BV 投稿视频 | 已实测确认 |
| 播放进度 currentTime | 约 `1881.75` 秒 | 已实测确认 |
| 视频 duration | `3533` 秒 | 已实测确认 |
| video.paused | `false` | 已实测确认 |
| video.readyState | `4` | 已实测确认 |
| 评论组件 | `bili-comments` | 已实测确认 |
| 评论组件 data-params | `1,21818385` | 已实测确认 |

### Network 观察
观察到请求：

```text
/pbp/data?aid=21818385&cid=36003632&r=loader
```

| 项目 | 值 | 证据等级 | 说明 |
|---|---|---|---|
| aid 候选值 | `21818385` | 候选值 | 来自 Network 请求参数；后续需要动态核验 |
| cid 候选值 | `36003632` | 候选值 | 来自 Network 请求参数；**不得直接写死在程序中** |
| ep_id | `204577` | 已实测确认 | 来自当前测试页面 URL |

### 重要结论
- 当前测试页是 **bangumi** 页面，不是普通 BV 投稿视频页面。
- 本案例 URL 中没有 BV 号，因此不能通过 BV 号作为当前测试案例的主标识。
- `aid=21818385`、`cid=36003632` 只记录为候选值；后续代码实现必须通过当前播放集的实际播放信息或网络数据动态获取并核验，不能把候选值硬编码进程序。
- `p` 分 P 机制在本 bangumi 测试案例中未作为主标识验证；普通投稿视频分页不在当前第一版范围内。

---

## 2. 评论区 DOM 结构

### 2.1 评论外层结构

已实测确认的外层路径：

```text
#comment-module
  → #comment-body
    → bili-comments
```

`bili-comments` 存在 **open Shadow DOM**。  
注意：DevTools 中的 `#shadow-root` 只是开发者工具展示，不是可直接用 `document.querySelector('#shadow-root')` 选择的页面节点；后续代码需要通过 `element.shadowRoot` 访问。

### 2.2 主评论结构

已实测确认的结构：

```text
bili-comments
  #shadow-root
    #contents
      #feed
        bili-comment-thread-renderer
          bili-comment-renderer
            #shadow-root
              div#body
              a#user-avatar
              div#main
                div#header
                  bili-comment-user-info
                    open Shadow DOM
                      div#info
                        div#user-name
                          a
                            昵称文本
                div#content
                  bili-rich-text
                    open Shadow DOM
                      p#contents
                        span
                          普通评论正文
                div#footer
              div#tags
```

### 2.3 回复区域结构

已实测确认的结构：

```text
bili-comment-renderer
  #replies
    #reply-container
      bili-comment-replies-renderer
        open Shadow DOM
          div#expander
          div#expander-contents
            bili-comment-reply-renderer
              open Shadow DOM
                div#body
                div#main
                  bili-comment-user-info
                  bili-rich-text
                    open Shadow DOM
                      p#contents
                div#footer
```

补充说明：
- 主评论昵称的实际文本节点已确认：`bili-comment-user-info` 的 open Shadow DOM 中 `div#info > div#user-name > a`。
- 回复昵称的实际文本节点**尚未单独验证**。
- `bili-rich-text` 的 open Shadow DOM 中 `p#contents` 已确认。
- `span` 中观察到普通评论正文；但 `p#contents` 中同时观察到 `img`，因此**不能假设评论正文永远是 span 纯文本**。

### 2.4 评论懒加载与动态更新

| 观察项 | 结果 | 证据等级 |
|---|---|---|
| 向下滚动评论区 | 新评论会加载 | 已实测确认 |
| 原有评论节点 | 观察到保留 | 已实测确认 |
| 新评论追加位置 | 追加在旧节点后 | 已实测确认 |
| 第二条评论结构 | 初步一致 | 初步观察 |

后续实现注意：
- 需要处理懒加载新增节点。
- 需要处理节点替换、删除、重新渲染。
- 评论数据必须保留与原始 DOM 节点的关联，以支持后续单条局部遮盖。
- 节点失效时应清理旧关联；评论重新出现时应重新建立关联。
- 不得修改评论区整体 DOM 结构。

### 2.5 富文本内容处理约束

已观察到：
- `bili-rich-text` open Shadow DOM 中存在 `p#contents`。
- 普通评论正文中观察到 `span`。
- `p#contents` 中观察到 `img`。

结论：
- 后续评论采集应保留富文本结构信息，不能只取 `textContent` 后丢弃 DOM 结构。
- 对图片、表情和其他富文本内容，如果第一版不能可靠解析，应标记为 **unsupported**。
- `unsupported` 不能被当作“非剧透”；后续判定逻辑应保证未知内容不会自动生成错误的屏蔽结论。

---

## 3. 普通弹幕 DOM 结构

### 3.1 播放器与弹幕外层

已实测确认的相关外层选择器：

```text
.bpx-player-video-area
.bpx-player-video-wrap > video
.bpx-player-render-dm-wrap
.bpx-player-bas-dm-wrap
.bpx-player-cmd-dm-wrap
.bpx-player-subtitle-wrap
.bpx-player-control-wrap
```

### 3.2 普通弹幕结构

已实测确认的普通弹幕结构：

```text
.bpx-player-render-dm-wrap
  .bpx-player-dm-svg-mask-wrap
  .bpx-player-dm-mask-wrap
    .bpx-player-adv-dm-wrap
    .bpx-player-row-dm-wrap
      .bili-danmaku-x-dm-rotate
      .bili-danmaku-x-dm
      .bili-danmaku-x-roll
      .bili-danmaku-x-center
```

### 3.3 单条弹幕节点

已实测确认：
- 普通弹幕使用 **HTML DOM** 渲染。
- 单条弹幕节点：`.bili-danmaku-x-dm`
- 滚动弹幕 class：`.bili-danmaku-x-roll`
- 居中弹幕 class：`.bili-danmaku-x-center`
- 观察到部分节点包含：
  - `aria-live="polite"`
  - `role="comment"`
- style 中观察到动画/布局相关属性：
  - `--top`
  - `--duration`
  - `--translateX`
  - `--offset`
  - `--opacity`
  - `--fontSize`

结论：
- 当前测试案例中，普通弹幕是 DOM 渲染，具备探测文本和对应节点的可行性。
- 后续实现只能针对已确认的 `.bili-danmaku-x-dm` 节点做普通 DOM 弹幕采集；不得扩展到未验证的弹幕容器。

### 3.4 弹幕节点复用与动态更新

已实测确认的一次快照对比：

| 项目 | 结果 |
|---|---:|
| 初始快照弹幕节点数 | 349 |
| 10 秒后弹幕节点数 | 349 |
| 文本发生变化的节点 | 349 |
| class 发生变化的节点 | 84 |
| style 发生变化的节点 | 306 |

重要结论：
- 节点总数未变，但所有节点文本发生变化，说明存在**节点复用**。
- 后续实现不能只处理“新增节点”，也必须处理已有节点文本变化。
- class/style 大量变化与动画相关，不能每次 class/style 变化都触发后端检测。

### 3.5 MutationObserver 实测

#### 观察窗口 A
- 一次观察报告：`totalMutations = 3042`
- 该数据与后续观察窗口配置不同，不应混为一谈。

#### 观察窗口 B
- 时长：5 秒
- 监听配置：仅 `attributes` 和 `childList`
- 统计：
  - `total = 740`
  - `attributes = 604`
  - `childList = 136`

childList 样例中实际捕获到的弹幕文字：

```text
马路牙子笑死
其实正确的翻译应该是馬場道子
上知网搜搜马场的论文
马场头子
＋1
你猜你自己猜呗我们不想知道
```

注意：
- `3042` 和 `740` 来自不同观察窗口、不同监听配置，不能直接比较。
- 后一次监听只监听 `attributes` 和 `childList`，因此**不能证明 characterData 在所有情况下都不会发生**。
- 属性变化中大量是动画和样式变化，不能将每次 MutationObserver 触发都转化为后端检测请求。
- 后续实现应关注 `.bili-danmaku-x-dm` 节点实际文本变化，采用去重、节流和批量处理。

---

## 4. 其他弹幕容器检查结果

本次检查了以下容器：

```text
.bpx-player-adv-dm-wrap
.bpx-player-bas-dm-wrap
.bas-danmaku
.bpx-player-cmd-dm-wrap
.bpx-player-cmd-dm-inside
```

| 容器 | 实测结果 | 证据等级 |
|---|---|---|
| `.bpx-player-adv-dm-wrap` | 容器存在，但 childCount 为 0 | 已实测确认 |
| `.bpx-player-bas-dm-wrap` | 容器存在 | 已实测确认 |
| `.bas-danmaku` | childCount 为 0 | 已实测确认 |
| `.bpx-player-cmd-dm-wrap` | 容器存在 | 已实测确认 |
| `.bpx-player-cmd-dm-inside` | childCount 为 0 | 已实测确认 |
| 上述容器内部 Canvas / SVG / Shadow DOM | 本次未发现 | 已实测确认（仅限本次测试） |

结论：
- 这些结果只能说明**本次测试时容器为空、未发现相关节点**。
- 不能据此宣称 BAS、CMD、高级弹幕永远不使用 Canvas、SVG、Shadow DOM 或其他渲染方式。
- 第一版只确认支持普通 HTML DOM 弹幕。
- 高级弹幕、BAS、CMD、Canvas、WebGL 或其他渲染方式均标记为：**尚未验证 / 当前第一版暂不支持**。

---

## 5. 已确认的 CSS selector 清单

### 5.1 评论区 selector

| selector | 位置 | 状态 |
|---|---|---|
| `#comment-module` | 页面 DOM | 已实测确认 |
| `#comment-body` | 页面 DOM | 已实测确认 |
| `bili-comments` | 页面 DOM，open Shadow DOM host | 已实测确认 |
| `#contents` | `bili-comments.shadowRoot` 内 | 已实测确认 |
| `#feed` | `bili-comments.shadowRoot` 内 | 已实测确认 |
| `bili-comment-thread-renderer` | `#feed` 内 | 已实测确认 |
| `bili-comment-renderer` | thread renderer 内 | 已实测确认 |
| `div#body` | `bili-comment-renderer.shadowRoot` 内 | 已实测确认 |
| `a#user-avatar` | `bili-comment-renderer.shadowRoot` 内 | 已实测确认 |
| `div#main` | `bili-comment-renderer.shadowRoot` 内 | 已实测确认 |
| `div#header` | `div#main` 内 | 已实测确认 |
| `bili-comment-user-info` | `div#header` 内，open Shadow DOM host | 已实测确认 |
| `div#info` | `bili-comment-user-info.shadowRoot` 内 | 已实测确认 |
| `div#user-name` | `div#info` 内 | 已实测确认 |
| `a` | `div#user-name` 内，主评论昵称文本 | 已实测确认 |
| `div#content` | `div#main` 内 | 已实测确认 |
| `bili-rich-text` | `div#content` 内，open Shadow DOM host | 已实测确认 |
| `p#contents` | `bili-rich-text.shadowRoot` 内 | 已实测确认 |
| `span` | `p#contents` 内，观察为普通正文 | 已实测确认 |
| `img` | `p#contents` 内观察到 | 已实测确认 |
| `div#footer` | `div#main` 内 | 已实测确认 |
| `div#tags` | `bili-comment-renderer.shadowRoot` 内 | 已实测确认 |
| `#replies` | 回复区域 | 已实测确认 |
| `#reply-container` | 回复区域 | 已实测确认 |
| `bili-comment-replies-renderer` | open Shadow DOM host | 已实测确认 |
| `div#expander` | `bili-comment-replies-renderer.shadowRoot` 内 | 已实测确认 |
| `div#expander-contents` | replies renderer shadowRoot 内 | 已实测确认 |
| `bili-comment-reply-renderer` | open Shadow DOM host | 已实测确认 |
| `div#body` / `div#main` / `div#footer` | reply renderer shadowRoot 内 | 已实测确认 |

注意：
- `bili-comments[data-params="1,21818385"]` 只在当前测试案例中观察到；`data-params` 的具体格式和稳定性**尚未验证**，不得作为长期硬编码条件。
- Shadow DOM 内的 selector 不能直接用 `document.querySelector` 获取，需要先取 host，再通过 `shadowRoot` 查询。

### 5.2 播放器与弹幕 selector

| selector | 状态 |
|---|---|
| `.bpx-player-video-area` | 已实测确认 |
| `.bpx-player-video-wrap > video` | 已实测确认 |
| `.bpx-player-render-dm-wrap` | 已实测确认 |
| `.bpx-player-dm-svg-mask-wrap` | 已实测确认 |
| `.bpx-player-dm-mask-wrap` | 已实测确认 |
| `.bpx-player-adv-dm-wrap` | 已实测确认存在；本次 childCount 0 |
| `.bpx-player-row-dm-wrap` | 已实测确认 |
| `.bili-danmaku-x-dm-rotate` | 已实测确认 |
| `.bili-danmaku-x-dm` | 已实测确认，普通弹幕单条节点 |
| `.bili-danmaku-x-roll` | 已实测确认，滚动弹幕 class |
| `.bili-danmaku-x-center` | 已实测确认，居中弹幕 class |
| `.bpx-player-bas-dm-wrap` | 已实测确认存在；本次 childCount 0 |
| `.bas-danmaku` | 本次 childCount 0 |
| `.bpx-player-cmd-dm-wrap` | 已实测确认存在；本次 childCount 0 |
| `.bpx-player-cmd-dm-inside` | 本次 childCount 0 |
| `.bpx-player-subtitle-wrap` | 已实测确认 |
| `.bpx-player-control-wrap` | 已实测确认 |

---

## 6. 尚未验证 / 当前第一版暂不支持

### 尚未验证
- `aid`、`cid` 的稳定动态获取方式；当前只有 Network 参数中的候选值。
- `bili-comments` 的 `data-params` 格式稳定性。
- 评论 ID / rpid 的稳定提取方式。
- 回复昵称的实际文本节点。
- 评论节点被删除、替换、重新渲染后的完整行为。
- `p#contents` 中图片、表情和其他富文本内容的统一解析策略。
- 普通弹幕节点文本变化是否一定通过 `characterData` 传播；本次 5 秒观察没有监听 `characterData`，不能下结论。
- 高级弹幕在真实出现时的渲染方式。
- BAS 弹幕在真实出现时的渲染方式。
- CMD 弹幕在真实出现时的渲染方式。
- Canvas / WebGL / 其他自绘弹幕渲染形态。
- 刷新页面、切换剧集、切换清晰度或播放器重建后的 selector 稳定性。
- 其他 bangumi 剧集或其他 Bilibili 页面类型是否复用同样结构。

### 当前第一版暂不支持
- 普通 BV 投稿视频。
- 纯图片评论的语义判定。
- 富文本评论的完整语义理解。
- Canvas 弹幕逐条文本读取。
- Canvas 弹幕逐条精准遮盖。
- WebGL 或其他未知渲染弹幕的逐条处理。
- 高级弹幕、BAS、CMD 弹幕的专门适配。
- 回复昵称的稳定采集。

---

## 7. 对 T1 实现的技术建议

> 本节仅作为后续实现建议；本轮未编写业务代码。

### 7.1 视频上下文
- 当前案例是 bangumi 页面，第一版应优先实现 **bangumi / ep_id** 上下文识别。
- `ep_id=204577` 已确认；`aid=21818385`、`cid=36003632` 只能作为候选值，用于后续对照。
- 后续实现不得硬编码候选 `cid`；应从当前播放集实际播放信息或网络数据中动态获取并核验。
- 当前测试页没有 BV 号，不能按普通 BV 投稿视频处理。

### 7.2 播放进度
- 已确认播放元素候选为 `.bpx-player-video-wrap > video`。
- 可从该 `video` 读取 `currentTime`、`duration`、`paused`、`readyState`。
- 后续实现应监听播放进度变化，并做节流；不得依赖动画 style 变化推断播放进度。

### 7.3 评论采集
- 起始容器使用已确认路径：`#comment-module → #comment-body → bili-comments`。
- 必须穿透 open Shadow DOM；Shadow DOM 内的节点不能直接从 `document` 查询。
- 主评论节点应以 `bili-comment-thread-renderer > bili-comment-renderer` 为入口。
- 正文应关注 `bili-rich-text.shadowRoot` 中的 `p#contents`，同时保留富文本结构信息。
- 对图片、表情、未知富文本节点应标记 unsupported，不能简单当作非剧透。
- 评论数据与原始 DOM 节点之间应建立可清理的关联；节点删除、替换、重新渲染时要清理旧关联，重新出现时重新建立。
- 不得修改评论区整体 DOM 结构。

### 7.4 普通 DOM 弹幕采集
- 第一版只针对已确认的 `.bili-danmaku-x-dm` 节点。
- 需要处理节点复用：同一节点文本会被替换为不同弹幕内容。
- MutationObserver 不应只监听新增节点；应覆盖文本变化，同时过滤纯 class/style 动画变化。
- 必须对弹幕文本做去重、节流和批量处理，不能每次 mutation 都请求后端。
- 对 `.bili-danmaku-x-roll`、`.bili-danmaku-x-center` 等 class 可作为弹幕类型信息记录，但不能把 class 变化本身当作新剧透内容。

### 7.5 停止条件
- 如果 `#comment-module`、`#comment-body`、`bili-comments` 等已确认入口不存在，应停止评论采集并报告，不得退化成抓取页面任意文本。
- 如果 `.bpx-player-render-dm-wrap` 或 `.bili-danmaku-x-dm` 不存在，应停止普通 DOM 弹幕采集并报告，不得猜测其他容器。
- 如果遇到 Canvas / WebGL / 未知渲染弹幕，应记录为未验证或暂不支持，不得声称可以逐条读取或遮盖。
