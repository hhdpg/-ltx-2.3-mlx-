# 提示词优化 · 用途基准（Golden Cases）

「AI 优化」四个用途（t2v / i2v / extend / retake）的团队约定参考。
**换模型、改 system prompt、调强度档位之后，先用本文四个 case 跑一遍对比，风格偏离即视为回归。**

- 对应代码：`backend/app/services/prompt_service.py` 的 `MODE_CONSTRAINTS` / `SYSTEM_PROMPT`
- 基准生成时间：2026-12-03
- 基准模型：`glm-4-flash-250414`（`GLM_MODEL`，temperature 0.8）
- 基准参数：`styles=["cinematic"]`，`strength=standard`，`language="en"`

> 基准输出是**样式锚点，不是字符串等值断言**。模型有随机性，验收看「结构与约束」，不看逐字一致。

## 使用流程（两步，不可合并）

1. **优化**：`POST /api/prompt/optimize`，默认 `language="zh"`，产出中文提示词。用户在页面上**直接编辑**这段中文，直到满意。
2. **翻译**：`POST /api/prompt/translate`，把用户**审核后**的中文原样译成英文，交给 LTX。

> 关键约定：第二步的输入是**审核后的中文**，不是用户原始描述。
> 如果直接拿原文优化成英文，用户的中文审核就失去意义 —— 这是明确的设计红线，不要「为了省一次调用」把两步合成一步。

## 输出语言

- 优化步骤固定输出中文（`language="zh"`），供审核。
- 翻译步骤只做忠实翻译：不得增删、重写或「优化」内容，术语需标准化（镜头跟随 = tracking shot，浅景深 = shallow depth of field）。
- 本文件下方的英文基准输出，等价于「审核后的优质中文」经翻译步骤得到的结果形态；调整模型后两条路径都要回归。
- 回归时两种语言各跑一遍：中文验无英文残留，英文验信息一一对应、无新增细节。

---

## 通用验收规则（四个用途都必须满足）

| 项 | 要求 |
| --- | --- |
| 语言 | 纯英文，不含任何中文字符 |
| 形态 | 一条连续句子，逗号串联分句；**不是**关键词堆砌（`woman, store, night`） |
| 长度 | 25~60 词；≤ `MAX_PROMPT_LENGTH`（4000 字符） |
| 必含 | 主体、动作/变化、镜头运动、光线、环境、风格质感 |
| 禁止 | JSON、markdown 围栏、`<PROMPT>` 标签、解释性文字、引号包裹 |
| 禁止 | 字幕、水印、logo、屏幕 UI、导演名、影片名、品牌名 |
| 标点 | 单行输出，无换行残留 |

**常见回归信号**：返回 `{"optimized": ...}`、出现 `subject/action/camera` 字段拆分、夹杂中文、退化成关键词列表。

---

## 1. t2v · 文生视频

**定义**：没有任何视觉输入，提示词承担全部画面信息。

| | |
| --- | --- |
| 输入 | `一个女人在雨夜走进便利店，镜头跟着她，她停下来看向货架` |
| 基准输出 | `A woman walks into a convenience store on a rainy night, the camera dollies behind her, neon lights reflect on the wet pavement, she halts and peers at the cluttered shelves, shallow depth of field, film grain, moody cinematic lighting.` |

**约定**
- 允许且应当补齐主体外观、场景布局、光线来源——画面从零开始，信息越完整越好。
- 镜头必须明确（dolly / tracking / close-up 等），不能只写「镜头跟着」。
- 判据：脱离原始输入也能想象出画面；每个画面要素都能落到镜头里。

## 2. i2v · 图生视频

**定义**：参考图已决定主体与构图，提示词只描述「接下来发生什么」。

| | |
| --- | --- |
| 输入 | `参考图里女生坐在窗边看书，轻轻翻页，窗外在下雨` |
| 基准输出 | `A woman sits by the window reading, her fingers gently turning the page, rain streaks down the glass, the camera slowly pulls back, soft indoor lighting contrasts with the blurry rainy street outside, shallow depth of field, warm tones, cinematic grain, film noir style.` |

**约定**
- **禁止重新设定主体外观**（发型、衣着、年龄、脸型），这些由图决定。
- 只写：动作、表情、镜头运动、环境变化（如雨势、光线漂移）。
- 判据：把整句和参考图一起看，没有冲突描述；删掉参考图后主体信息明显不足——这就是正确的欠缺。

## 3. extend · 视频续写

**定义**：上一段视频已确立主体、场景、风格，提示词只写后续走向。

| | |
| --- | --- |
| 输入 | `承接上一段：她合上书，抬头看向窗外的雨` |
| 基准输出 | `She closes the book, glances up at the rain-streaked window, the camera pulls back slowly, soft diffused light filters through the clouds, wet pavement glistens outside, shallow depth of field, film grain, cinematic grade.` |

**约定**
- 主语可用代词（She / He / It），**复述主体外观属于错误**。
- 只描述增量：新动作、镜头如何推进、光线/天气的变化。
- 不要出现「继续」「接下来」等衔接词——LTX 不接受叙事指令。
- 判据：句子读起来像「镜头还没停」，而不是「一段新故事的开始」。

## 4. retake · 局部重拍

**定义**：只改写视频中指定区间，其余帧保持原样。

| | |
| --- | --- |
| 输入 | `把中间这段改成她突然放下书站起来，其余不变` |
| 基准输出 | `A woman suddenly sets down her book and stands up, the camera dollys in closely from the side, dramatic shadows fall across her face, the scene glows with warm ambient light, shallow depth of field, film grain, cinematic grade.` |

**约定**
- 只写「区间内发生的变化」，**不得改写背景布局、主体身份、场景风格**。
- 可以写该区间内的镜头与光线，但应是从既有画面延续下来的。
- 不要写「其余不变」「保持原样」这类指令词，直接只描述变化部分。
- 判据：把区间前后帧拼起来，变化部分自然衔接，没被描述的部分不会被动到。

---

## 回归方法

```bash
# 后端已启动时逐条对拍，mode 依次替换为 t2v / i2v / extend / retake
curl -s -X POST http://127.0.0.1:8000/api/prompt/optimize \
  -H 'Content-Type: application/json' \
  -d '{"text":"一个女人在雨夜走进便利店，镜头跟着她，她停下来看向货架","mode":"t2v","styles":["cinematic"],"strength":"standard"}'
```

**通过标准**：四条都满足「通用验收规则」，且各自不违反本节约定；输出与基准的句式结构、要素齐全度相当（允许措辞差异）。

**不通过时**：先看是否为模型侧格式退化（见 `_normalize_response` 的降级链），再调整 `SYSTEM_PROMPT` 里的示例句；改完把新的基准输出回填到本文。
